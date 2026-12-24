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


class PurchaseOrderLine(models.Model):
    """Traceability of an imported XLS order line (D5/D6)."""

    _inherit = 'purchase.order.line'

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


class PurchaseOrder(models.Model):
    _inherit = 'purchase.order'

    def _xls_order_duplicate_domain(self, partner, company, reference):
        """The duplicate key: customer + company + customer reference (D7).

        Matches the active states (draft, sent, to approve, purchase) — the
        cancelled/locked ones do not block a new import.
        """
        return [
            ('partner_id', '=', partner.id),
            ('company_id', '=', company.id),
            ('partner_ref', '=', reference),
            ('state', 'in', ('draft', 'sent', 'to approve', 'purchase')),
        ]

    def _xls_order_find_duplicate(self, partner, company, reference):
        if not (partner and reference):
            return self.browse()
        return self.search(self._xls_order_duplicate_domain(
            partner, company, reference), order='id desc', limit=1)

    def _xls_order_apply_prices(self, rows=None):
        """Compare each line's Odoo price with the customer's PO price (D6).

        Odoo's price is the computed line price after discount; the customer's
        price is per pack converted to a per-unit price. When the customer
        stated a price the default choice is `po`; choosing `po` replaces the
        unit price and clears the line discount. The wizard passes chosen
        prices per SKU in the context key `xls_order_price_choices`.
        """
        self.ensure_one()
        choices = self.env.context.get('xls_order_price_choices') or {}
        for line in self.order_line:
            odoo_price = line.price_unit * (1.0 - (line.discount or 0.0) / 100.0)
            line.xls_odoo_price = odoo_price
            pack = line.xls_pack_size or 1.0
            po_price = line.xls_po_price
            line.xls_price_diff_pack = (
                (po_price - odoo_price) * pack if po_price else 0.0)
            choice = choices.get(line.xls_sku)
            if not choice:
                choice = 'po' if po_price else 'odoo'
            line.xls_price_choice = choice
            if choice == 'po' and po_price:
                line.price_unit = po_price
                line.discount = 0.0
