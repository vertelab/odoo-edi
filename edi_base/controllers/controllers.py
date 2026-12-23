# -*- coding: utf-8 -*-

import json
import logging

from odoo import http
from odoo.http import request

_logger = logging.getLogger(__name__)


class EdiWebhookController(http.Controller):
    """Event source for provider webhooks (5.5).

    `auth='none'` and `csrf=False` because the caller is a provider, not a
    logged-in user; the endpoint ALWAYS answers HTTP 200 — a sender that
    receives 4xx/5xx retries forever. Unknown payloads are stored as
    `unknown` with the raw body kept.
    """

    @http.route('/edi/envelope/webhook/<int:envelope_id>', type='http',
                auth='none', methods=['POST'], csrf=False)
    def envelope_webhook(self, envelope_id, **kwargs):
        payload = request.httprequest.get_data(as_text=True)
        raw = payload
        kind = 'unknown'
        source = 'webhook'
        try:
            data = json.loads(payload) if payload else {}
        except ValueError:
            data = {}
        if isinstance(data, dict):
            kind = self._webhook_kind(data)
        envelope = request.env['edi.envelope'].sudo().browse(envelope_id).exists()
        if envelope:
            envelope._add_event(kind, source, raw=raw)
        else:
            _logger.warning('edi webhook: unknown envelope %s', envelope_id)
        return '{"status": "ok"}'

    @staticmethod
    def _webhook_kind(data):
        """Map a provider's own code to a normalised kind (D3)."""
        known = {
            'AB': 'provider_accepted',
            'IP': 'confirmed_pending',
            'CA': 'confirmed_delivered',
            'RE': 'recipient_rejected',
            'AP': 'provider_accepted',
            'PD': 'payment_received',
            'delivered': 'confirmed_delivered',
            'failed': 'confirmed_failed',
            'declined': 'recipient_rejected',
        }
        code = data.get('code') or data.get('status')
        return known.get(code, 'unknown')
