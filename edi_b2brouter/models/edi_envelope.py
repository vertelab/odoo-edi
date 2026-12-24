# -*- coding: utf-8 -*-
"""B2Brouter fields on edi.envelope + idempotence keys."""

from odoo import fields, models


class EdiEnvelope(models.Model):
    _inherit = 'edi.envelope'

    b2brouter_invoice_id = fields.Char(string="B2Brouter Invoice ID", index=True)
    b2brouter_account_id = fields.Char(string="B2Brouter Account ID")
    b2brouter_document_type = fields.Char(string="B2Brouter Document Type")
    b2brouter_source = fields.Selection(
        [('webhook', 'Webhook'), ('poll', 'Poll'), ('manual', 'Manual')],
        string="B2Brouter Source")
    b2brouter_order_id = fields.Char(string="B2Brouter Order ID", index=True)


class EdiEnvelopeB2brouterIdempotence(models.Model):
    """Idempotence: one incoming document per (account_id, external id)."""

    _name = 'b2brouter.idempotence'
    _description = 'B2Brouter Incoming Document Idempotence'
    _order = 'create_date desc'

    account_id = fields.Char(string="Account ID", required=True, index=True)
    external_id = fields.Char(string="External ID", required=True, index=True)
    kind = fields.Selection(
        [('invoice', 'Invoice'), ('order', 'Order'),
         ('response', 'Response')], string="Kind", default='invoice')
    envelope_id = fields.Many2one('edi.envelope', string="Envelope",
                                  ondelete='set null')
    processed = fields.Boolean(string="Processed", default=False)

    _sql_constraints = [
        ('account_external_kind_uniq',
         'UNIQUE(account_id, external_id, kind)',
         'One incoming document per (account, external id, kind).'),
    ]
