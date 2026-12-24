# -*- coding: utf-8 -*-

from odoo import fields, models


class EdiEnvelope(models.Model):
    _inherit = 'edi.envelope'

    # `purchase_order.send_peppol_outgoing_message()` sets type='peppol';
    # without the selection value the write raises ValueError (edi-route-grammar 4.1).
    type = fields.Selection(selection_add=[('peppol', 'Peppol')])
