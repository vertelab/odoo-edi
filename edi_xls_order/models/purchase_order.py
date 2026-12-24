# -*- coding: utf-8 -*-

from odoo import fields, models

XLS_MATCH_TYPES = [
    ('mapping', 'Matched on customer mapping'),
    ('default_code', 'Matched on internal reference'),
    ('manual', 'Chosen manually'),
]

XLS_PRICE_CHOICES = [
    ('odoo', 'Odoo price'),
    ('po', 'Customer PO price'),
]


class XlsOrderLineMixin(models.AbstractModel):
    """The traceability fields shared by both directions (D3).

    `purchase.order.line` (customer is the vendor) and `sale.order.line`
    (customer is the buyer) carry the same XLS fields, so the same wizard
    and the same price comparison work in both directions.
    """

    _name = 'xls.order.line.mixin'
    _description = 'XLS Order Line Mixin'

    xls_sku = fields.Char(
        string="Customer SKU", copy=False,
        help="The SKU the customer sent (the line's source row).")
    xls_match_type = fields.Selection(
        XLS_MATCH_TYPES, string="XLS Match", copy=False)
    xls_pack_qty = fields.Float(
        string="XLS Pack Qty", copy=False,
        help="Number of packs the customer ordered.")
    xls_pack_size = fields.Float(
        string="XLS Pack Size", copy=False,
        help="Product units per pack (e.g. 12).")
    xls_pack_unit = fields.Char(
        string="XLS Pack Unit", copy=False,
        help="The customer's packaging unit (kartong, paket, pall).")
    xls_pack_warning = fields.Char(
        string="XLS Pack Warning", copy=False)
    xls_price_choice = fields.Selection(
        XLS_PRICE_CHOICES, string="XLS Price Choice", copy=False,
        help="Which price was kept: Odoo's or the customer's PO price.")
    xls_po_price = fields.Float(
        string="PO Price per Unit", copy=False,
        help="The customer's price converted to a per-unit price.")
    xls_odoo_price = fields.Float(
        string="Odoo Price per Unit", copy=False,
        help="Odoo's effective unit price (after discount).")
    xls_price_diff_pack = fields.Float(
        string="XLS Price Diff per Pack", copy=False,
        help="Difference between the customer price per pack and Odoo's "
             "effective price per pack.")
    xls_delivery_date = fields.Char(
        string="XLS Delivery Date", copy=False,
        help="The delivery date text from the order row.")

    def _xls_order_apply_price(self, odoo_price, po_price, choice):
        """Store the comparison and apply the chosen price (D4).

        `odoo_price` is Odoo's price per unit; `po_price` the customer's
        price per unit (per pack divided by the pack size). Choosing `po`
        replaces the unit price and clears the discount.
        """
        self.ensure_one()
        self.xls_odoo_price = odoo_price
        pack = self.xls_pack_size or 1.0
        self.xls_price_diff_pack = (
            (po_price - odoo_price) * pack if po_price else 0.0)
        if not choice:
            choice = 'po' if po_price else 'odoo'
        self.xls_price_choice = choice
        if choice == 'po' and po_price:
            self.price_unit = po_price
            self.discount = 0.0

    def _xls_order_base_price(self):
        """Odoo's effective unit price: `price_unit` after the line discount.

        Both `purchase.order.line` and `sale.order.line` call the price
        field `price_unit` and the discount field `discount`.
        """
        self.ensure_one()
        return self.price_unit * (1.0 - (self.discount or 0.0) / 100.0)


class PurchaseOrderLine(models.Model):
    """Traceability of an imported XLS order line (D5/D6)."""

    _name = 'purchase.order.line'
    _inherit = ['purchase.order.line', 'xls.order.line.mixin']


class SaleOrderLine(models.Model):
    """The sale direction: the customer is the buyer (D2)."""

    _name = 'sale.order.line'
    _inherit = ['sale.order.line', 'xls.order.line.mixin']


class XlsOrderDuplicateMixin(models.AbstractModel):
    """Duplicate control per direction (D5)."""

    _name = 'xls.order.duplicate.mixin'
    _description = 'XLS Order Duplicate Mixin'

    _xls_order_ref_field = 'partner_ref'
    _xls_order_states = ('draft', 'sent', 'to approve', 'purchase')

    def _xls_order_duplicate_domain(self, partner, company, reference):
        return [
            ('partner_id', '=', partner.id),
            ('company_id', '=', company.id),
            (self._xls_order_ref_field, '=', reference),
            ('state', 'in', self._xls_order_states),
        ]

    def _xls_order_find_duplicate(self, partner, company, reference):
        if not (partner and reference):
            return self.browse()
        return self.search(self._xls_order_duplicate_domain(
            partner, company, reference), order='id desc', limit=1)

    def _xls_order_apply_prices(self, rows=None):
        """Compare each line's Odoo price with the customer's PO price (D4).

        The wizard passes chosen prices per SKU in the context key
        `xls_order_price_choices`; a line without a choice defaults to `po`
        when the customer stated a price, otherwise `odoo`.
        """
        self.ensure_one()
        choices = self.env.context.get('xls_order_price_choices') or {}
        for line in self.order_line:
            odoo_price = line._xls_order_base_price()
            line._xls_order_apply_price(
                odoo_price, line.xls_po_price,
                choices.get(line.xls_sku))


class PurchaseOrder(models.Model):
    """The purchase direction: the customer is the vendor (D1)."""

    _name = 'purchase.order'
    _inherit = ['purchase.order', 'xls.order.duplicate.mixin']

    _xls_order_ref_field = 'partner_ref'


class SaleOrder(models.Model):
    """The sale direction: we are the seller receiving the customer's PO."""

    _name = 'sale.order'
    _inherit = ['sale.order', 'xls.order.duplicate.mixin']

    _xls_order_ref_field = 'client_order_ref'
    _xls_order_states = ('draft', 'sent')
