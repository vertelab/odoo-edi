# -*- coding: utf-8 -*-
"""The Maventa B2C transport type (selection_add on edi.transport.type)."""

from odoo import models, fields


class EdiTransport(models.Model):
    _inherit = 'edi.transport'

    type = fields.Selection(
        selection_add=[('maventa_b2c', 'Maventa B2CSE')])
