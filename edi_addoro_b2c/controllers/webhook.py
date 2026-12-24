# -*- coding: utf-8 -*-
"""The Addoro webhook — it wakes, it does not process (design 4).

    POST /edi_addoro_b2c/webhook/<token>
      ├─ verify the signature against the RAW body
      ├─ answer 2xx short
      └─ cron.sudo()._trigger()          ← all work happens in the cron

The controller reads the raw body only to verify the signature. It does
not parse or act on the payload; the cron fetches the status from the API.
"""

import hashlib
import hmac
import json
import logging

from odoo import http
from odoo.http import request

_logger = logging.getLogger(__name__)


class AddoroWebhook(http.Controller):

    @http.route('/edi_addoro_b2c/webhook/<string:token>', type='http',
                auth='public', methods=['POST'], csrf=False)
    def webhook(self, token, **kwargs):
        """Verify the token + signature, answer short, wake the cron."""
        provider = request.env['b2c.provider'].sudo().search([
            ('code', '=', 'addoro_b2c'),
            ('addoro_webhook_token', '=', token)], limit=1)
        if not provider:
            return request.make_response('not found', status=404)

        raw = request.httprequest.get_data() or b''
        signature = request.httprequest.headers.get('X-Addoro-Signature', '')
        secret = self._webhook_secret(provider)
        if not secret or not signature or not self._verify(secret, raw,
                                                          signature):
            _logger.warning("Addoro webhook: invalid signature (token %s)",
                            token)
            return request.make_response('invalid signature', status=401)

        # Short answer; the payload is not processed here.
        self._trigger_cron()
        return request.make_response(
            json.dumps({'status': 'accepted'}),
            headers=[('Content-Type', 'application/json')], status=200)

    @staticmethod
    def _webhook_secret(provider):
        """The webhook secret from the Salt-rendered pillar file."""
        path = provider.addoro_pillar_file
        if not path:
            return None
        try:
            with open(path, 'r') as handle:
                return (json.load(handle) or {}).get('webhook_secret')
        except Exception as exc:
            _logger.warning("Addoro webhook secret unreadable: %s", exc)
            return None

    @staticmethod
    def _verify(secret, raw, signature):
        """HMAC-SHA256 of the RAW body, compared in constant time."""
        digest = hmac.new(secret.encode('utf-8'), raw, hashlib.sha256).hexdigest()
        return hmac.compare_digest(digest, signature.strip())

    @staticmethod
    def _trigger_cron():
        """Wake the cron.task row; never run the work in the request."""
        try:
            task = request.env['cron.task'].sudo()._find_by_technical_name(
                'addoro_b2c_status')
            if task and hasattr(task, '_trigger'):
                task._trigger()
            elif task:
                request.env['b2c.send'].sudo()._cron_addoro_status()
        except Exception as exc:
            _logger.warning("Addoro webhook could not trigger the cron: %s",
                            exc)
        return True
