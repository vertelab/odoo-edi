# -*- coding: utf-8 -*-
"""Addoro API client — login -> session id, batch model.

Documented surface (Addoro API v2.1, May 2020 — read at research; the PDF is
not in the repo):

| Operation | Endpoint |
|---|---|
| Login | `POST /login` (user, password) -> session id (`JSESSIONID`) |
| Init batch | `initBatchUpload` -> batch id |
| Upload | `uploadBatch` — multipart with the XML file |
| Batch status | `getBatchStatus` -> status per document |
| Lookup | recipient capability lookup (eFaktura B2B/B2C, digital mailboxes) |

The client is an abstraction so tests replace `_request` with a mock: the
test server (`test.addoro.com`) is not required for the automatic tests.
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

SESSION_TTL = 30 * 60   # fallback when the server does not state one


class AddoroClient(models.AbstractModel):
    """The HTTP client for Addoro. Override `_request` in tests."""

    _name = 'addoro.client'
    _description = 'Addoro API Client'

    # Session per connection (provider id) — never global, never shared
    # between tenants, never written to the database.
    _session_cache = {}

    # ── credentials (Salt pillar) ─────────────────────────────────────

    @staticmethod
    def _get_conf(provider):
        """Credentials from the Salt-rendered pillar file, or a clear error."""
        path = (getattr(provider, 'addoro_pillar_file', False)
                or getattr(provider, 'pillar_file', False))
        if not path:
            raise UserError(_(
                "Addoro credentials are missing: no pillar file is "
                "configured on the provider. Set the Salt pillar key "
                "`addoro_b2c` and render it to the provider's pillar file."))
        try:
            with open(path, 'r') as handle:
                params = json.load(handle)
        except Exception as exc:
            raise UserError(_(
                "Addoro credentials could not be read from the pillar file "
                "'%(path)s': %(error)s", path=path, error=exc)) from exc
        if not params.get('username') or not params.get('password'):
            raise UserError(_(
                "Addoro credentials are incomplete in the pillar file "
                "'%(path)s': `username` and `password` are required.",
                path=path))
        return params

    # ── session ───────────────────────────────────────────────────────

    def _get_session(self, provider, force=False):
        """The session id for `provider`, cached until it expires.

        Per connection (provider id), never global. On expiry the session is
        renewed and the call is retried ONCE.
        """
        key = provider.id
        now = time.time()
        cached = self._session_cache.get(key)
        if cached and not force and cached['expires'] > now:
            return cached['session']
        conf = self._get_conf(provider)
        body = urllib.parse.urlencode({
            'username': conf['username'],
            'password': conf['password'],
        }).encode('utf-8')
        status, data = self._request(
            provider, 'POST', '/login', data=body,
            content_type='application/x-www-form-urlencoded', auth=False)
        if status not in (200, 204) or not (data.get('session_id')
                                             or data.get('sessionId')):
            raise UserError(_(
                "Addoro login failed (HTTP %(status)s): %(detail)s",
                status=status,
                detail=data.get('message') or data))
        session = data.get('session_id') or data.get('sessionId')
        ttl = int(data.get('expires_in') or SESSION_TTL)
        self._session_cache[key] = {'session': session,
                                    'expires': now + ttl}
        return session

    def _call(self, provider, method, path, payload=None, content_type=None,
              retry=True):
        """Call the API with the session; on 401 re-login and retry ONCE."""
        session = self._get_session(provider)
        status, data = self._request(
            provider, method, path, data=payload,
            content_type=content_type, session=session)
        if status == 401 and retry:
            session = self._get_session(provider, force=True)
            status, data = self._request(
                provider, method, path, data=payload,
                content_type=content_type, session=session)
        return status, data

    # ── HTTP (replaceable in tests) ───────────────────────────────────

    def _request(self, provider, method, url, data=None, content_type=None,
                 session=None, auth=True):
        """Perform one HTTP request. Returns `(status, parsed_json)`.

        Tests replace this method with a mock built on the documented
        response contracts.
        """
        base = getattr(provider, 'base_url', False) or \
            'https://test.addoro.com'
        full = url if url.startswith('http') else base.rstrip('/') + url
        headers = {'Accept': 'application/json'}
        if content_type:
            headers['Content-Type'] = content_type
        if session and auth:
            headers['Cookie'] = 'JSESSIONID=%s' % session
        req = urllib.request.Request(full, data=data, headers=headers,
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
                "Addoro request failed: %(error)s", error=exc)) from exc

    # ── operations ────────────────────────────────────────────────────

    def _addoro_lookup(self, provider, ssn=None, email=None, phone=None,
                       name=None):
        """The Look-up API — recipient capability (eFaktura B2B/B2C, mailboxes).

        Returns `{channel, raw}` or `{}` when the lookup has no answer.
        """
        query = {k: v for k, v in (('ssn', ssn), ('email', email),
                                   ('phone', phone), ('name', name)) if v}
        status, data = self._call(
            provider, 'GET',
            '/lookup?' + urllib.parse.urlencode(query), retry=True)
        if status != 200 or not data:
            return {}
        return data

    def _addoro_init_batch(self, provider, batch_type='3L'):
        """initBatchUpload — create an empty batch, get its id."""
        status, data = self._call(
            provider, 'POST', '/batch/initBatchUpload',
            payload=json.dumps({'batchType': batch_type}).encode('utf-8'),
            content_type='application/json')
        if status not in (200, 201) or not (data.get('batchId')
                                            or data.get('batch_id')):
            raise UserError(_(
                "Addoro initBatchUpload failed (HTTP %(status)s): "
                "%(detail)s", status=status,
                detail=data.get('message') or data))
        return data.get('batchId') or data.get('batch_id')

    def _addoro_upload_batch(self, provider, batch_id, xml_bytes,
                             filename):
        """uploadBatch — POST multipart with the XML file."""
        boundary = '----addoro-batch-boundary'
        head = (
            '--%s\r\nContent-Disposition: form-data; name="batchId"\r\n\r\n%s\r\n'
            '--%s\r\nContent-Disposition: form-data; name="file"; '
            'filename="%s"\r\nContent-Type: application/xml\r\n\r\n'
            % (boundary, batch_id, boundary, filename)
        ).encode('utf-8')
        body = head + xml_bytes + ('\r\n--%s--\r\n' % boundary).encode('utf-8')
        return self._call(
            provider, 'POST', '/batch/uploadBatch', payload=body,
            content_type='multipart/form-data; boundary=%s' % boundary)

    def _addoro_batch_status(self, provider, batch_id):
        """getBatchStatus — the batch status (and per-document outcomes)."""
        return self._call(
            provider, 'GET',
            '/batch/getBatchStatus?batchId=%s' % urllib.parse.quote(str(batch_id)))


class AddoroLookupMixin(models.AbstractModel):
    """Common conversion of a lookup answer to our channel terms."""

    _name = 'addoro.lookup.mixin'
    _description = 'Addoro lookup answer -> channel'

    @staticmethod
    def _channel_from_lookup(data):
        """Map the lookup answer to our channel (einvoice/mailbox/False).

        The Look-up API answers eFaktura B2B, eFaktura B2C and digital
        mailboxes. `einvoice` = internet bank (eFaktura); `mailbox` =
        digital mailbox. An answer without a channel is not an answer.
        """
        if not data:
            return False
        if data.get('eFaktura') or data.get('einvoice') \
                or data.get('e_faktura'):
            return 'einvoice'
        if data.get('mailbox') or data.get('digitalMailbox') \
                or data.get('kivra') or data.get('billo'):
            return 'mailbox'
        return False
