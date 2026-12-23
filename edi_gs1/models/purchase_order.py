# -*- coding: utf-8 -*-
from odoo import fields, models


class PurchaseOrder(models.Model):
    _inherit = 'purchase.order'

    edi_order_state = fields.Selection([
        ('pending', 'Pending'),
        ('acknowledged', 'Acknowledged'),
        ('confirmed', 'Confirmed'),
        ('confirmed_changed', 'Confirmed with changes'),
        ('rejected', 'Rejected'),
    ], string="EDI Order State", default='pending', tracking=True)

    edi_order_reference = fields.Char(string="EDI Order Reference",
                                      index=True)


class StockPicking(models.Model):
    _inherit = 'stock.picking'

    edi_sscc = fields.Char(string="EDI SSCC",
                           help="SSCC of the logistic units from the "
                                "despatch advice (EDIFACT GIN/RFF+SI)")
    edi_order_reference = fields.Char(string="EDI Order Reference",
                                      index=True)
