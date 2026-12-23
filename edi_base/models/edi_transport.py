# -*- coding: utf-8 -*-

from odoo import models, fields, api, _
from odoo.exceptions import UserError


class EdiTransport(models.Model):
    _name = 'edi.transport'
    _description = 'Edi Transport'

    name = fields.Char(name="Name")
    type = fields.Selection([('none', 'None')])
    channel_id = fields.Many2one(
        'edi.channel', string="Channel",
        help="The destination channel this transport delivers to (D6). "
             "Channel and transport are two fields — they may differ.")
    transport_type = fields.Selection(
        [('base', 'Base (no driver)'),
         ('test', 'Test (logs, does not send)'),
         ('email', 'Email (mail.mail)')],
        string="Transport Type", default='base', required=True,
        help="Which edi.transport.type implementation runs this transport.")
    envelope_limit = fields.Integer(
        string="Envelope Limit", default=1,
        help="1 = one message per envelope; 0 = unlimited (collect messages "
             "to the same recipient and channel in one envelope).")
    format_ids = fields.One2many(
        'edi.transport.format', 'transport_id', string="Format Declarations")

    def _get_transport_type(self):
        self.ensure_one()
        name = 'edi.transport.type.%s' % (self.transport_type or 'base')
        if name in self.env:
            return self.env[name]
        return self.env['edi.transport.type']

    # ── Format declaration (D7) ─────────────────────────────────────────

    def _get_format_for(self, message_type):
        """The declaration for `message_type`, or an empty recordset."""
        self.ensure_one()
        return self.format_ids.filtered(
            lambda f: f.message_type == message_type)[:1]

    def _check_format(self, message_type):
        """Reject a message type without a declaration — before packing (D7)."""
        self.ensure_one()
        if not message_type or not self._get_format_for(message_type):
            raise UserError(_(
                "The transport '%(transport)s' declares no format for the "
                "message type '%(message_type)s'. Declare it before packing.",
                transport=self.name or self.transport_type,
                message_type=message_type or _("(empty)")))
        return True

    # ── Contract delegation (D12/D13) ──────────────────────────────────

    def resolve(self, partner, message_types=None):
        return self._get_transport_type().resolve(self, partner, message_types)

    def pack(self, messages):
        self.ensure_one()
        for message in messages:
            self._check_format(message.message_type)
        return self._get_transport_type().pack(self, messages)

    def parse_receipt(self, raw):
        return self._get_transport_type().parse_receipt(self, raw)

    def poll(self, envelopes=None):
        return self._get_transport_type().poll(self, envelopes)

    def send_envelope(self, envelope=None):
        """Send the envelope through this transport.

        Standard implementation in the base: drivers (edi_sftp, ...) override
        it and call `super().send_envelope()`. Returns a dict with the result,
        or raises. The base returns None (nothing sent) so a driver's
        `super()` call never crashes.
        """
        if envelope is None:
            return None
        return self._get_transport_type().send(self, envelope)

    def recieve_envelope(self):
        """Receive envelopes from this transport (overridden by drivers)."""
        return self.poll()
