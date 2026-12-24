# -*- coding: utf-8 -*-

import base64

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from ..models import xls_order_parser as parser
from ..models.edi_envelope import XLS_ORDER_DIRECTIONS


class XlsOrderUploadWizard(models.TransientModel):
    """Upload an XLS order file, preview it, then create the draft PO (D8).

    The preview never creates an order. "Create Draft" builds the same
    `edi.message` the email path builds and calls the same `unpack()`.
    """

    _name = 'xls.order.upload.wizard'
    _description = 'Upload XLS Order'

    file_data = fields.Binary(string="Order File", required=True)
    file_name = fields.Char(string="File Name")
    partner_id = fields.Many2one(
        'res.partner', string="Vendor", required=True,
        help="The vendor the order is from (the sender of the email).")
    company_id = fields.Many2one(
        'res.company', string="Company", required=True,
        default=lambda self: self.env.company)
    direction = fields.Selection(
        XLS_ORDER_DIRECTIONS, string="Direction", required=True,
        default='purchase',
        help="Purchase: the customer is the vendor (a purchase order). "
             "Sale: the customer is the buyer (a sale order).")
    state = fields.Selection(
        [('draft', 'Upload'), ('preview', 'Preview')],
        string="Step", default='draft', required=True)
    line_ids = fields.One2many(
        'xls.order.upload.line', 'wizard_id', string="Order Lines")
    unmatched_count = fields.Integer(
        string="Unmatched Rows", compute='_compute_counts')
    warning_text = fields.Char(
        string="Warnings", compute='_compute_counts')
    header_text = fields.Char(
        string="Header", compute='_compute_counts')

    @api.depends('line_ids.needs_choice')
    def _compute_counts(self):
        for wizard in self:
            wizard.unmatched_count = len(
                wizard.line_ids.filtered('needs_choice'))
            warnings = wizard.line_ids.mapped('pack_warning')
            wizard.warning_text = ' | '.join(
                [w for w in warnings if w]) if warnings else ''
            wizard.header_text = ''

    # ── Preview (task 5.1) ────────────────────────────────────────────

    def _xls_order_message(self):
        """A transient `edi.message` carrying the uploaded payload."""
        self.ensure_one()
        return self.env['edi.message'].new({
            'name': self.file_name or _("XLS order"),
            'payload': self.file_data,
            'payload_filename': self.file_name or 'order.xlsx',
            'sender': self.partner_id.id,
        })

    def action_preview(self):
        self.ensure_one()
        message = self._xls_order_message()
        try:
            analysis = message._xls_order_analyse(
                self.partner_id, company=self.company_id,
                direction=self.direction)
        except UserError as exc:
            raise UserError(str(exc)) from exc
        lines = [(5, 0, 0)]
        for row in analysis['rows']:
            lines.append((0, 0, {
                'row': row['row'],
                'sku': row['sku'],
                'product_id': row['product_id'],
                'match': row['match'] or 'manual',
                'needs_choice': row['needs_choice'],
                'qty': row['qty'],
                'unit': row['unit'],
                'pack_size': row['pack_size'],
                'qty_units': row['qty_units'],
                'pack_warning': row['pack_warning'] or False,
                'price': row['price'] or 0.0,
                'po_price_unit': row['po_price_unit'] or 0.0,
                'odoo_price_unit': row['odoo_price_unit'],
                'price_diff_pack': row['price_diff_pack'],
                'price_choice': 'po' if row['po_price_unit'] else 'odoo',
                'description': row['description'],
                'delivery_date': row['delivery_date'],
            }))
        self.write({
            'state': 'preview',
            'line_ids': lines,
            'header_text': ' / '.join(
                [v for v in (analysis['header'].get('customer_reference'),
                             analysis['header'].get('currency')) if v]),
        })
        return self._reopen()

    def _reopen(self):
        return {
            'type': 'ir.actions.act_window',
            'name': _('Upload XLS Order'),
            'res_model': self._name,
            'res_id': self.id,
            'view_mode': 'form',
            'target': 'new',
        }

    def action_back(self):
        self.write({'state': 'draft', 'line_ids': [(5, 0, 0)]})
        return self._reopen()

    # ── Create draft PO via the shared unpack() (task 5.2) ────────────

    def action_create_draft(self):
        self.ensure_one()
        missing = self.line_ids.filtered(
            lambda l: l.needs_choice and not l.product_id)
        if missing:
            raise UserError(_(
                "Row %(rows)s has no product: choose a product for every "
                "unmatched SKU before creating the order.",
                rows=', '.join(str(l.row) for l in missing)))
        choices = {l.sku: l.product_id.id for l in self.line_ids
                   if l.product_id}
        prices = {l.sku: l.price_choice for l in self.line_ids if l.sku}
        envelope = self.env['edi.envelope'].create({
            'name': self.file_name or _("XLS order"),
            'type': 'xls',
            'state': 'received',
            'sender': self.partner_id.id,
            'company_id': self.company_id.id,
            'payload': self.file_data,
            'payload_filename': self.file_name or 'order.xlsx',
            'message_type': 'purchase_order',
            'xls_order_direction': self.direction,
        })
        message = envelope._xls_order_message()
        order = message.with_context(
            xls_order_product_choices=choices,
            xls_order_price_choices=prices).unpack()
        envelope._add_event(
            'recipient_acknowledged', 'call',
            raw={'stage': 'unpacked',
                 'order': order.name if order else None,
                 'order_id': order.id if order else None})
        return {
            'type': 'ir.actions.act_window',
            'name': _('Sale Order') if self.direction == 'sale'
            else _('Purchase Order'),
            'res_model': order._name if order else 'purchase.order',
            'res_id': order.id if order else False,
            'view_mode': 'form',
            'target': 'current',
        }


class XlsOrderUploadLine(models.TransientModel):
    _name = 'xls.order.upload.line'
    _description = 'XLS Order Preview Line'
    _order = 'row, id'

    wizard_id = fields.Many2one(
        'xls.order.upload.wizard', required=True, ondelete='cascade')
    row = fields.Integer(string="Row")
    sku = fields.Char(string="SKU")
    product_id = fields.Many2one(
        'product.product', string="Product",
        domain=[('purchase_ok', '=', True)])
    match = fields.Selection([
        ('mapping', 'Customer mapping'),
        ('default_code', 'Internal reference'),
        ('manual', 'Chosen manually'),
    ], string="Match")
    needs_choice = fields.Boolean(string="Needs Choice")
    qty = fields.Float(string="Qty (packs)")
    unit = fields.Char(string="Unit")
    pack_size = fields.Float(string="Units per Pack")
    qty_units = fields.Float(string="Qty (units)")
    pack_warning = fields.Char(string="Pack Warning")
    price = fields.Float(string="PO Price per Pack")
    po_price_unit = fields.Float(string="PO Price per Unit")
    odoo_price_unit = fields.Float(string="Odoo Price per Unit")
    price_diff_pack = fields.Float(string="Diff per Pack")
    price_choice = fields.Selection([
        ('odoo', 'Odoo price'),
        ('po', 'Customer PO price'),
    ], string="Price Choice", default='odoo')
    description = fields.Char(string="Description")
    delivery_date = fields.Char(string="Delivery Date")
