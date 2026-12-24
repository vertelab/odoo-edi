# -*- coding: utf-8 -*-

from odoo import _, fields, models
from odoo.exceptions import UserError


XLS_ORDER_DIRECTIONS = [
    ('purchase', 'Purchase (the customer is the vendor)'),
    ('sale', 'Sale (the customer is the buyer)'),
]


class EdiEnvelope(models.Model):
    _inherit = 'edi.envelope'

    company_id = fields.Many2one(
        'res.company', string="Company", index=True,
        default=lambda self: self.env.company)
    xls_order_direction = fields.Selection(
        XLS_ORDER_DIRECTIONS, string="XLS Order Direction",
        default='purchase', required=True,
        help="Which order an imported XLS file creates: a purchase order "
             "(the sender is the vendor) or a sale order (the sender is the "
             "buyer).")

    # ── Unfold (tasks 3.2/3.3) ────────────────────────────────────────

    def _xls_order_message_format(self):
        """The `xls:order` format row (created as data by this module)."""
        fmt = self.env['edi.message.format'].search(
            [('name', '=', 'xls:order')], limit=1)
        if not fmt:
            fmt = self.env['edi.message.format'].create({
                'name': 'xls:order',
                'description': 'XLS purchase order (own format, version 1)'})
        return fmt

    def _xls_order_message(self):
        """The `edi.message` carrying this envelope's payload (D1)."""
        self.ensure_one()
        message = self.env['edi.message'].search(
            [('envelope_id', '=', self.id)], limit=1)
        if message:
            return message
        return self.env['edi.message'].create({
            'name': self.name or _("XLS order"),
            'message_format_id': self._xls_order_message_format().id,
            'envelope_id': self.id,
            'payload': self.payload,
            'payload_filename': self.payload_filename,
            'sender': self.sender.id or False,
            'receiver': self.receiver.id or False,
        })

    def _xls_order_unfold(self, fail_silently=True):
        """Unfold an XLS envelope: message → `unpack()` → purchase.order (D1).

        On a format or data error the envelope is set to `error` and the
        failure is logged as an event. The email path passes
        `fail_silently=True` so a bad attachment never crashes the mail
        gateway; the wizard lets the error reach the user.
        """
        self.ensure_one()
        message = self._xls_order_message()
        try:
            order = message.unpack()
        except UserError as exc:
            self.write({'state': 'error'})
            self._add_event('confirmed_failed', 'call',
                            raw={'error': str(exc)},
                            error_text=str(exc))
            if fail_silently:
                return self.env['purchase.order']
            raise
        self.write({'state': 'received'})
        self._add_event(
            'recipient_acknowledged', 'call',
            raw={'stage': 'unpacked',
                 'order': order.name if order else None,
                 'order_id': order.id if order else None,
                 'rows': len(order.order_line) if order else 0})
        return order

    def unfold(self):
        """Process the envelope. Called by drivers (email, wizard, GS1)."""
        result = super().unfold()
        for envelope in self.filtered(lambda e: e.type == 'xls'):
            envelope._xls_order_unfold()
        return result


class EdiTransport(models.Model):
    _inherit = 'edi.transport'

    type = fields.Selection(
        selection_add=[('email', 'Email (incoming)')])


class EdiRoute(models.Model):
    _inherit = 'edi.route'

    route_type = fields.Selection(
        selection_add=[('xls_order_in', 'XLS Order Incoming')],
        ondelete={'xls_order_in': 'set default'})
