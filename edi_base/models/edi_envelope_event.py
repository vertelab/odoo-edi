# -*- coding: utf-8 -*-

import logging

from odoo import models, fields, api, _
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

# Normalised event kinds (D3). Provider codes are translated by the adapter
# but the raw data is always kept in `raw`.
KINDS = [
    ('queued', 'Queued'),
    ('packed', 'Packed'),
    ('submitted', 'Submitted'),
    ('provider_accepted', 'Provider accepted'),
    ('confirmed_pending', 'Confirmed pending'),
    ('confirmed_delivered', 'Confirmed delivered'),
    ('confirmed_failed', 'Confirmed failed'),
    ('recipient_acknowledged', 'Recipient acknowledged'),
    ('recipient_rejected', 'Recipient rejected'),
    ('invoice_response_accepted', 'Invoice response accepted'),
    ('invoice_response_rejected', 'Invoice response rejected'),
    ('invoice_response_paid', 'Invoice response paid'),
    ('payment_received', 'Payment received'),
    ('expired', 'Expired'),
    ('cancelled', 'Cancelled'),
    ('unknown', 'Unknown'),
]

SOURCES = [
    ('call', 'Call'),
    ('receipt', 'Receipt'),
    ('webhook', 'Webhook'),
    ('poll', 'Poll'),
    ('manual', 'Manual'),
]


class EdiEnvelopeEvent(models.Model):
    _name = 'edi.envelope.event'
    _description = 'EDI Envelope Event'
    _order = 'occurred_at desc, id desc'
    _rec_name = 'kind'

    envelope_id = fields.Many2one(
        'edi.envelope', string="Envelope", required=True, index=True,
        ondelete='cascade')
    kind = fields.Selection(KINDS, string="Kind", required=True, index=True)
    occurred_at = fields.Datetime(
        string="Occurred At", required=True, default=fields.Datetime.now,
        index=True)
    source = fields.Selection(
        SOURCES, string="Source", required=True, default='call')
    raw = fields.Text(string="Raw Data")
    error_code = fields.Char(string="Error Code")
    error_text = fields.Text(string="Error Text")
    call_id = fields.Char(string="Call ID")

    @api.model
    def _add(self, envelope, kind, source='call', raw=None, error_code=None,
             error_text=None, call_id=None, occurred_at=None):
        """Append one event. The ONLY way to write events (append-only)."""
        vals = {
            'envelope_id': envelope.id,
            'kind': kind,
            'source': source,
            'error_code': error_code,
            'error_text': error_text,
            'call_id': call_id,
        }
        if occurred_at:
            vals['occurred_at'] = occurred_at
        if raw is not None:
            vals['raw'] = raw if isinstance(raw, str) else repr(raw)
        return self.create(vals)

    def write(self, vals):
        raise UserError(_("EDI envelope events are append-only and cannot be "
                          "changed."))

    def unlink(self):
        raise UserError(_("EDI envelope events are append-only and cannot be "
                          "deleted."))
