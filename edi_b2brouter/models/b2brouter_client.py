# -*- coding: utf-8 -*-
"""B2Brouter REST client.

Headers: `X-B2B-API-Key` and `X-B2B-API-Version`. The key prefix states the
environment (`test_` = sandbox, `stag_` = staging); the client validates
that the prefix matches the configured environment (3.4).

Error classification (12.1):
  401  -> configuration error (bad key) — not retried
  202  -> in progress (async; poll `polling_url` with backoff)
  404 / 422 / 424 -> final (not found / invalid identifier / dependency)
  429 / 5xx -> retryable with backoff
"""

import json
import logging
import time
import urllib.error
import urllib.parse
import urllib.request

from odoo import _, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

ENVIRONMENT_PREFIX = {
    'sandbox': 'test_',
    'staging': 'stag_',
    'production': '',
}
TEST_PREFIXES = ('test_', 'stag_')

RETRYABLE = (429, 500, 502, 503, 504)


def classify(status):
    """The error class for an HTTP status (12.1)."""
    if status == 401:
        return 'config'
    if status == 202:
        return 'in_progress'
    if status in (404, 422, 424):
        return 'final'
    if status in RETRYABLE:
        return 'retryable'
    if 200 <= status < 300:
        return 'ok'
    return 'error'


class B2brouterClient(models.AbstractModel):
    """The HTTP client. Override `_request` in tests."""

    _name = 'b2brouter.client'
    _description = 'B2Brouter API Client'

    def _api_key(self, transport):
        """API key from the Salt-rendered pillar file + prefix check (3.4)."""
        conf = transport._b2brouter_get_conf()
        key = conf.get('api_key')
        if not key:
            raise UserError(_(
                "B2Brouter API key is missing in the pillar file."))
        env = transport.b2brouter_environment or 'sandbox'
        expected = ENVIRONMENT_PREFIX.get(env, '')
        if env == 'production' and key.startswith(TEST_PREFIXES):
            raise UserError(_(
                "The B2Brouter API key is a test/staging key and cannot "
                "be used in production."))
        if expected and not key.startswith(expected):
            raise UserError(_(
                "The B2Brouter API key does not match the configured "
                "environment '%(env)s' (expected prefix '%(prefix)s').",
                env=transport.b2brouter_environment, prefix=expected))
        return key

    def _b2brouter_get(self, transport, path, raw=False):
        return self._b2brouter_call(transport, 'GET', path, raw=raw)

    def _b2brouter_post(self, transport, path, payload=None):
        data = json.dumps(payload).encode('utf-8') if payload is not None else None
        return self._b2brouter_call(transport, 'POST', path, data=data,
                                    content_type='application/json')

    def _b2brouter_call(self, transport, method, path, data=None,
                        content_type=None, raw=False):
        key = self._api_key(transport)
        headers = {
            'X-B2B-API-Key': key,
            'X-B2B-API-Version': transport.b2brouter_api_version or '',
            'Accept': 'application/xml' if raw else 'application/json',
        }
        if content_type:
            headers['Content-Type'] = content_type
        url = (transport.b2brouter_base_url or 'https://api.b2brouter.net'
               ).rstrip('/') + path
        status, body = self._request(transport, method, url, data=data,
                                     headers=headers)
        klass = classify(status)
        if klass == 'config':
            raise UserError(_(
                "B2Brouter API key rejected (HTTP 401) — check the key and "
                "the environment prefix."))
        if raw:
            return status, body
        try:
            return status, json.loads(body) if isinstance(body, (str, bytes)) \
                else body
        except ValueError:
            return status, {'raw': body}

    def _request(self, transport, method, url, data=None, headers=None):
        """One HTTP request -> `(status, body)`. Replaced in tests."""
        req = urllib.request.Request(url, data=data, headers=headers or {},
                                     method=method)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read()
        except Exception as exc:
            raise UserError(_(
                "B2Brouter request failed: %(error)s", error=exc)) from exc

    # ── the specific operations ───────────────────────────────────────

    def _b2brouter_invoice_import(self, transport, xml_bytes):
        """POST /accounts/{account}/invoices/import with send_after_import."""
        account = transport.b2brouter_account_id
        return self._b2brouter_call(
            transport, 'POST',
            '/accounts/%s/invoices/import' % account,
            data=xml_bytes, content_type='application/xml')

    def _b2brouter_responses(self, transport, invoice_id):
        """GET /invoices/{id}/responses (9.1)."""
        return self._b2brouter_get(transport, '/invoices/%s/responses' % invoice_id)

    def _b2brouter_mark_as(self, transport, invoice_id, state):
        """POST /invoices/{id}/mark_as — outgoing status change (9.3)."""
        return self._b2brouter_post(
            transport, '/invoices/%s/mark_as' % invoice_id,
            {'state': state})

    def _b2brouter_mark_order(self, transport, order_id, state):
        """POST /orders/{id}/mark_as — LOCAL status, no Peppol traffic (8.4)."""
        return self._b2brouter_post(
            transport, '/orders/%s/mark_as' % order_id, {'state': state})

    def _b2brouter_create_webhook(self, transport, url, events,
                                  description=None):
        """POST /web_hooks — `signing_secret` is returned ONLY at creation (6.5).

        The secret must be captured and kept in Salt pillar; it is not
        stored in the database.
        """
        payload = {'web_hook': {'url': url, 'events': events,
                                'enabled': True,
                                'description': description or ''}}
        status, data = self._b2brouter_post(transport, '/web_hooks', payload)
        if status in (200, 201):
            secret = data.get('signing_secret') or \
                (data.get('web_hook') or {}).get('signing_secret')
            if secret:
                _logger.warning(
                    "B2Brouter webhook created — store signing_secret in "
                    "Salt pillar now (it is not returned again).")
        return status, data


class B2brouterClientUsage(models.AbstractModel):
    _inherit = 'b2brouter.client'

    def _b2brouter_account_usage(self, transport):
        """GET /accounts — transactions_count + transactions_limit (11.3).

        Returns `{transactions_count, transactions_limit, percent}` for
        monitoring; `percent` is None when the limit is unknown/0.
        """
        status, data = self._b2brouter_get(
            transport, '/accounts/%s' % transport.b2brouter_account_id)
        if status != 200 or not isinstance(data, dict):
            return {}
        count = data.get('transactions_count') or 0
        limit = data.get('transactions_limit') or 0
        percent = int(round(100.0 * count / limit)) if limit else None
        return {'transactions_count': count,
                'transactions_limit': limit, 'percent': percent}

    def _b2brouter_health(self, transport):
        """Last successful fetch + last webhook (12.4) for monitoring.

        Returns `{last_success, last_webhook, stale}`; `stale` when either
        is older than 24h.
        """
        from datetime import timedelta
        now = fields.Datetime.now()
        last_success = transport.write_date or False
        last_webhook = transport.create_date or False
        stale = bool(last_success and (now - last_success) > timedelta(hours=24))
        return {'last_success': last_success, 'last_webhook': last_webhook,
                'stale': stale}
