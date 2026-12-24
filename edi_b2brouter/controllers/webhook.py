# -*- coding: utf-8 -*-
"""B2Brouter webhook route (the implementation is in the controller)."""

import hashlib
import hmac
import logging
import time

from odoo import http
from odoo.http import request

_logger = logging.getLogger(__name__)


class B2brouterWebhookController(http.Controller):

    @http.route('/edi_b2brouter/webhook/<string:token>', type='http',
                auth='public', methods=['POST'], csrf=False)
    def webhook(self, token, **kwargs):
        transport = request.env['edi.transport'].sudo().search([
            ('type', '=', 'b2brouter'),
            ('b2brouter_webhook_token', '=', token)], limit=1)
        if not transport:
            _logger.warning("B2Brouter webhook: unknown token")
            return request.make_response('not found', status=404)
        raw = request.httprequest.get_data() or b''
        header = request.httprequest.headers.get('X-B2Brouter-Signature', '')
        if not self._verify(transport, raw, header):
            _logger.warning("B2Brouter webhook: invalid signature")
            return request.make_response('invalid signature', status=401)
        # Only wake the cron — never process the payload here.
        request.env['edi.transport'].sudo()._b2brouter_trigger_poll()
        return request.make_response('', status=204)

    @staticmethod
    def _verify(transport, raw, header):
        """Verify `t=<unix>,s=<hmac>` against the raw body (6.3)."""
        conf = transport._b2brouter_get_conf()
        secret = conf.get('signing_secret')
        if not secret or not header:
            return False
        parts = dict(p.split('=', 1) for p in header.split(',') if '=' in p)
        timestamp = parts.get('t')
        signature = parts.get('s')
        if not timestamp or not signature:
            return False
        try:
            if abs(int(timestamp) - int(time.time())) > 300:
                return False
        except ValueError:
            return False
        data = ('%s.%s' % (timestamp, raw.decode('utf-8', 'replace'))).encode('utf-8')
        expected = hmac.new(secret.encode('utf-8'), data, hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, signature)
