# -*- coding: utf-8 -*-

from odoo import api, fields, models
from odoo.exceptions import ValidationError


class ResPartnerXlsOrderSku(models.Model):
    """A customer's article number mapped to our product (D2).

    One row per (partner, sku) — the customer's SKU means different things
    for different customers.
    """

    _name = 'res.partner.xls.order.sku'
    _description = 'Customer XLS Order SKU Mapping'
    _order = 'partner_id, sku, id'

    partner_id = fields.Many2one(
        'res.partner', string="Customer", required=True, index=True,
        ondelete='cascade')
    sku = fields.Char(string="Customer SKU", required=True)
    product_id = fields.Many2one(
        'product.product', string="Product", required=True,
        domain=[('purchase_ok', '=', True)])
    pack_size = fields.Float(
        string="Units per Pack", default=1.0,
        help="Number of product units in one of the customer's packs.")
    unit = fields.Char(
        string="Unit", help="The customer's packaging unit, e.g. kartong.")
    description = fields.Char(string="Description")

    _sql_constraints = [
        ('partner_sku_uniq', 'UNIQUE(partner_id, sku)',
         'A customer can only map one SKU per article number.'),
    ]

    @api.constrains('pack_size')
    def _check_pack_size(self):
        for row in self:
            if row.pack_size is not None and row.pack_size <= 0:
                raise ValidationError(
                    "Units per pack must be greater than zero.")


class ResPartner(models.Model):
    _inherit = 'res.partner'

    xls_order_sku_ids = fields.One2many(
        'res.partner.xls.order.sku', 'partner_id',
        string="XLS Order SKUs")
    xls_order_sku_count = fields.Integer(
        string="XLS Order SKU Count", compute='_compute_xls_order_sku_count')

    def _compute_xls_order_sku_count(self):
        for partner in self:
            partner.xls_order_sku_count = len(partner.xls_order_sku_ids)
