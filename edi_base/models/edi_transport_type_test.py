# -*- coding: utf-8 -*-

import json
import logging
import uuid

from odoo import _, models

from .edi_delivery_error import EdiDeliveryError

_logger = logging.getLogger(__name__)


class EdiTransportTypeTest(models.AbstractModel):
    """Test transport (D12 / 6.4) — logs instead of sending.

    `pack` makes JSON of the messages; `send` returns a `submitted` event and
    a `provider_accepted` event; `resolve` reports the recipient reachable.
    The context key `edi_test_transport_mode` drives the failure paths:
    `503` (technical, retryable) and `400` (application, stops the envelope).
    """

    _name = 'edi.transport.type.test'
    _inherit = 'edi.transport.type'
    _description = 'EDI Test Transport Type'

    def resolve(self, transport, partner, message_types=None):
        return {
            'channel': transport.channel_id.code or False,
            'recipient_key': partner.email or partner.name,
            'reachable': True,
            'detail': 'test transport always reaches the recipient',
        }

    def pack(self, transport, messages):
        payload = json.dumps([
            {
                'name': message.name,
                'type': message.message_type,
                'charset': message.charset,
                'payload': (message.payload or b'').decode()
                if isinstance(message.payload, bytes) else message.payload,
            }
            for message in messages
        ]).encode()
        return {
            'payload': payload,
            'filename': 'envelope_%s.json' % (messages[:1].name or uuid.uuid4()),
            'mimetype': 'application/json',
        }

    def send(self, transport, envelope):
        mode = self.env.context.get('edi_test_transport_mode')
        if mode == '503':
            raise EdiDeliveryError(
                _("test transport: 503 service unavailable"),
                status=503, code='TEST_503')
        if mode == '400':
            raise EdiDeliveryError(
                _("test transport: 400 invalid input"),
                status=400, code='TEST_400')
        _logger.info('test transport: would send envelope %s', envelope.id)
        return {
            'provider_ref': 'TEST-%s' % envelope.idempotency_key,
            'events': [
                {'kind': 'submitted',
                 'raw': {'smtp': '250 OK',
                         'provider_ref': 'TEST-%s' % envelope.idempotency_key}},
                {'kind': 'provider_accepted',
                 'raw': {'provider_ref': 'TEST-%s' % envelope.idempotency_key}},
            ],
        }
