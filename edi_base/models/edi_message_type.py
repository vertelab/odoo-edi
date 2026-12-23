# -*- coding: utf-8 -*-
"""The shared message-type taxonomy (D7).

One row per **business event** (order, order_acknowledgement, invoice ...),
with the code on each track: `edifact_code` (ORDERS/ORDRSP/DESADV/INVOIC/
APERAK/CONTRL) and `peppol_urn` (the Peppol CustomizationID). The code picks
the track from the partner's route/transport — never from a hardcoded string.
"""

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

# The business events of the order-to-invoice chain. `order_response` and
# `order_acknowledgement` are kept apart: an acknowledgement (BGM 231 / AB) is
# not the same thing as a confirmation (BGM 232 / AP).
BUSINESS_EVENTS = [
    ('order', 'Order'),
    ('order_acknowledgement', 'Order acknowledgement'),
    ('order_confirmation', 'Order confirmation'),
    ('order_response', 'Order response'),
    ('order_change', 'Order change'),
    ('order_cancellation', 'Order cancellation'),
    ('order_agreement', 'Order agreement'),
    ('catalogue', 'Catalogue'),
    ('catalogue_response', 'Catalogue response'),
    ('despatch_advice', 'Despatch advice'),
    ('invoice', 'Invoice'),
    ('credit_note', 'Credit note'),
    ('invoice_response', 'Invoice response'),
    ('message_level_response', 'Message level response'),
    ('punch_out', 'Punch out'),
    ('reminder', 'Reminder'),
]


class EdiMessageType(models.Model):
    _name = 'edi.message.type'
    _description = 'EDI Message Type (business event)'
    _order = 'business_event, id'

    name = fields.Char(string="Name", required=True, translate=True)
    business_event = fields.Selection(
        BUSINESS_EVENTS, string="Business Event", required=True,
        index=True)
    edifact_code = fields.Char(
        string="EDIFACT Code",
        help="EDIFACT message type: ORDERS, ORDRSP, DESADV, INVOIC, "
             "APERAK, CONTRL.")
    edifact_version = fields.Char(
        string="EDIFACT Version",
        help="D96A, D01B, D03A ...")
    peppol_urn = fields.Char(
        string="Peppol URN",
        help="The Peppol CustomizationID, e.g. "
             "urn:fdc:peppol.eu:poacc:trns:order:3")
    direction = fields.Selection(
        [('in', 'In'), ('out', 'Out'), ('both', 'Both')],
        string="Direction", default='both', required=True)
    active = fields.Boolean(default=True)
    note = fields.Text(string="Note")

    _sql_constraints = [
        ('business_event_uniq', 'UNIQUE(business_event)',
         'One message type per business event.'),
    ]

    @api.constrains('business_event', 'edifact_code', 'peppol_urn')
    def _check_at_least_one_track(self):
        for rec in self:
            if not rec.edifact_code and not rec.peppol_urn:
                raise ValidationError(_(
                    "Message type '%(event)s' needs at least one track: "
                    "EDIFACT code or Peppol URN.", event=rec.business_event))

    @api.model
    def _get_by_event(self, business_event):
        return self.search([('business_event', '=', business_event)], limit=1)

    @api.model
    def _from_format_name(self, format_name):
        """Find the message type from an `edi.message.format.name`.

        EDIFACT formats are named `INVOIC:D:96A`; Peppol formats carry the
        full URN. The fallback lets `edi.message` work without a
        `message_type_id` set (open question 1 → optional, fallback on the
        format name).
        """
        if not format_name:
            return self.browse()
        head = (format_name or '').split(':')[0]
        # Peppol URN: urn:fdc:peppol.eu:poacc:trns:<name>:3
        rec = self.search([('peppol_urn', '=', format_name)], limit=1)
        if rec:
            return rec
        if head and head.isupper() and len(head) <= 8:
            # Both `invoice` and `credit_note` carry INVOIC. A plain
            # `INVOIC:D:96A` format name is the invoice — the credit note
            # is a signed invoice in EDIFACT, chosen by the caller.
            candidates = self.search([('edifact_code', '=', head)])
            for preferred in ('invoice',):
                hit = candidates.filtered(
                    lambda c: c.business_event == preferred)
                if hit:
                    return hit[:1]
            return candidates[:1]
        return self.browse()

    def _matches_format(self, format_name):
        """Is `format_name` this business event on some track?"""
        self.ensure_one()
        name = format_name or ''
        if self.edifact_code and name.split(':')[0] == self.edifact_code:
            return True
        return bool(self.peppol_urn and name == self.peppol_urn)

    def _route_line(self, route):
        """The route line that carries this event on `route` (3.2).

        The track (EDIFACT or Peppol) is decided by the partner's route —
        not by a hardcoded string. Returns an empty recordset when the route
        does not carry the event.
        """
        self.ensure_one()
        if not route:
            return self.env['edi.route.line']
        for line in route.route_line_ids:
            if self._matches_format(
                    line.message_format_id.name if line.message_format_id
                    else ''):
                return line
        return self.env['edi.route.line']

    def _format_for(self, route):
        """The `edi.message.format` this event takes on `route`."""
        return self._route_line(route).message_format_id
