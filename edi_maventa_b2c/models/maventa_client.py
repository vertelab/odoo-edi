# -*- coding: utf-8 -*-
"""Maventa AutoInvoice API client — OAuth2 client_credentials.

Verified against Swagger (AutoInvoice API 0.85.764, `ax-stage.maventa.com`):

| Operation | Endpoint |
|---|---|
| Token | `POST /oauth2/token`, OAuth2 `client_credentials`, 60 min |
| B2CSE agreement | `POST|GET /v1/services/b2cse/agreement` [EXPERIMENTAL] |
| Send invoice | `POST /v1/invoices` — multipart: file + format + recipient_type |
| Status | `GET /v1/invoices/{id}/actions` — type, channel, key, happened_at |
| Reroute | `PUT /v1/invoices/{id}/reroute/{einvoice,email,print}` |

Error model: `{code, message, details[]}`, 400/401/404/5xx; 401 = no access
or token invalid.

The client is an abstraction so tests can replace `_request` with a mock:
the B2C-SE route does not exist in Maventa's test environment.
"""

import json
import logging
import time
import urllib.error
import urllib.parse
import urllib.request

from odoo import _, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

TOKEN_URL = 'https://api.maventa.com/oauth2/token'
API_BASE = 'https://api.maventa.com'
TOKEN_TTL = 60 * 60          # 60 minutes, per Swagger
TOKEN_REFRESH_MARGIN = 120   # refresh 2 min before expiry


class MaventaClient(models.AbstractModel):
    """The HTTP client for Maventa. Override `_request` in tests."""

    _name = 'maventa.client'
    _description = 'Maventa API Client'

    # Per-connection token cache (class-level, keyed by connection). Never
    # shared between companies; never written to the database.
    _token_cache = {}

    # ── credentials (Salt pillar) ─────────────────────────────────────

    @staticmethod
    def _get_conf(provider, company=None):
        """Credentials from Salt pillar, or a clear configuration error.

        The Salt state renders the pillar to a file outside the database
        (`provider.pillar_file`, e.g. `/etc/odoo/edi/maventa_b2c.json`,
        mode 640 owner odoo). Nothing is stored in the database, and no
        secret is in the code. Missing file or missing keys -> a clear
        configuration error.
        """
        path = getattr(provider, 'pillar_file', False)
        if not path:
            raise UserError(_(
                "Maventa credentials are missing: no pillar file is "
                "configured on the provider. Set the Salt pillar key "
                "`maventa_b2c` and render it to the provider's pillar file."))
        try:
            with open(path, 'r') as handle:
                params = json.load(handle)
        except Exception as exc:
            raise UserError(_(
                "Maventa credentials could not be read from the pillar file "
                "'%(path)s': %(error)s", path=path, error=exc)) from exc
        if not params.get('client_id') or not params.get('client_secret'):
            raise UserError(_(
                "Maventa credentials are incomplete in the pillar file "
                "'%(path)s': `client_id` and `client_secret` are required.",
                path=path))
        return params

    # ── OAuth2 token ──────────────────────────────────────────────────

    def _get_token(self, provider, force=False):
        """The access token for `company`, cached until it expires.

        Cached per connection (company), not globally; refreshed
        `TOKEN_REFRESH_MARGIN` seconds before expiry.
        """
        key = provider.id
        now = time.time()
        cached = self._token_cache.get(key)
        if cached and not force and cached['expires'] - TOKEN_REFRESH_MARGIN > now:
            return cached['token']
        conf = self._get_conf(provider)
        body = urllib.parse.urlencode({
            'client_id': conf['client_id'],
            'client_secret': conf['client_secret'],
            'grant_type': 'client_credentials',
            'scope': conf.get('scope', 'invoice:send company:read'),
            'vendor_api_key': conf.get('vendor_api_key', ''),
            'license_data': conf.get('license_data', ''),
        }).encode('utf-8')
        status, data = self._request(
            provider, 'POST', TOKEN_URL, data=body,
            content_type='application/x-www-form-urlencoded',
            auth=False)
        if status != 200 or not data.get('access_token'):
            raise UserError(_(
                "Maventa token request failed (HTTP %(status)s): "
                "%(detail)s", status=status,
                detail=data.get('message') or data.get('error') or data))
        self._token_cache[key] = {
            'token': data['access_token'],
            'expires': now + int(data.get('expires_in', TOKEN_TTL)),
        }
        return data['access_token']

    def _call(self, provider, method, path, payload=None, content_type=None,
              retry=True):
        """Call the API; on 401 refresh the token and retry ONCE."""
        token = self._get_token(provider)
        status, data = self._request(
            provider, method, API_BASE + path, data=payload,
            content_type=content_type, token=token)
        if status == 401 and retry:
            token = self._get_token(provider, force=True)
            status, data = self._request(
                provider, method, API_BASE + path, data=payload,
                content_type=content_type, token=token)
        return status, data

    # ── HTTP (replaceable in tests) ───────────────────────────────────

    def _request(self, provider, method, url, data=None, content_type=None,
                 token=None, auth=True):
        """Perform one HTTP request. Returns `(status, parsed_json)`.

        Tests replace this method with a mock built on the documented
        response contracts (`b2c_provider_maventa` tests).
        """
        headers = {'Accept': 'application/json'}
        if content_type:
            headers['Content-Type'] = content_type
        if token and auth:
            headers['Authorization'] = 'Bearer %s' % token
        req = urllib.request.Request(url, data=data, headers=headers,
                                     method=method)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                body = resp.read() or b'{}'
                try:
                    return resp.status, json.loads(body.decode('utf-8'))
                except ValueError:
                    return resp.status, {'raw': body.decode('utf-8', 'replace')}
        except urllib.error.HTTPError as exc:
            body = exc.read() or b'{}'
            try:
                return exc.code, json.loads(body.decode('utf-8'))
            except ValueError:
                return exc.code, {'raw': body.decode('utf-8', 'replace')}
        except Exception as exc:
            raise UserError(_(
                "Maventa request failed: %(error)s", error=exc)) from exc

    # ── operations ────────────────────────────────────────────────────

    def _maventa_agreement(self, company, payload=None, provider=None):
        """POST/GET /v1/services/b2cse/agreement [EXPERIMENTAL]."""
        provider = provider or self.env['b2c.provider'].search(
            [('code', '=', 'maventa_b2c')], limit=1)
        if payload:
            return self._call(
                provider, 'POST', '/v1/services/b2cse/agreement',
                payload=json.dumps(payload).encode('utf-8'),
                content_type='application/json')
        return self._call(provider, 'GET', '/v1/services/b2cse/agreement')

    def _maventa_send(self, company, xml_bytes, filename, fmt='PEPPOLBIS30',
                      recipient_type='consumer', disabled_routes=None,
                      provider=None):
        """POST /v1/invoices — multipart: file + format + recipient_type."""
        boundary = '----maventa-b2c-boundary'
        parts = []
        for name, value in (('format', fmt),
                            ('recipient_type', recipient_type)):
            parts.append(
                '--%s\r\nContent-Disposition: form-data; name="%s"\r\n\r\n%s\r\n'
                % (boundary, name, value))
        if disabled_routes:
            parts.append(
                '--%s\r\nContent-Disposition: form-data; name="disabled_routes"\r\n\r\n%s\r\n'
                % (boundary, disabled_routes))
        parts.append(
            '--%s\r\nContent-Disposition: form-data; name="file"; '
            'filename="%s"\r\nContent-Type: application/xml\r\n\r\n'
            % (boundary, filename))
        body = b''.join(p.encode('utf-8') if isinstance(p, str) else p
                        for p in parts) + xml_bytes + (
            '\r\n--%s--\r\n' % boundary).encode('utf-8')
        provider = provider or self.env['b2c.provider'].search(
            [('code', '=', 'maventa_b2c')], limit=1)
        return self._call(
            provider, 'POST', '/v1/invoices', payload=body,
            content_type='multipart/form-data; boundary=%s' % boundary)

    def _maventa_actions(self, company, invoice_id, provider=None):
        """GET /v1/invoices/{id}/actions — the status source."""
        provider = provider or self.env['b2c.provider'].search(
            [('code', '=', 'maventa_b2c')], limit=1)
        return self._call(
            provider, 'GET', '/v1/invoices/%s/actions' % invoice_id)

    def _maventa_invoice(self, company, invoice_id, provider=None):
        provider = provider or self.env['b2c.provider'].search(
            [('code', '=', 'maventa_b2c')], limit=1)
        return self._call(provider, 'GET', '/v1/invoices/%s' % invoice_id)

    def _maventa_reroute(self, company, invoice_id, channel, payload,
                         provider=None):
        provider = provider or self.env['b2c.provider'].search(
            [('code', '=', 'maventa_b2c')], limit=1)
        return self._call(
            provider, 'PUT', '/v1/invoices/%s/reroute/%s' % (invoice_id, channel),
            payload=json.dumps(payload).encode('utf-8'),
            content_type='application/json')
