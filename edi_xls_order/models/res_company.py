# -*- coding: utf-8 -*-

from odoo import api, fields, models
from odoo.tools import email_normalize


class ResCompany(models.Model):
    _inherit = 'res.company'

    xls_order_allowed_emails = fields.Char(
        string="XLS Order Allowed Senders",
        help="Comma-separated sender addresses allowed to email orders to "
             "this company. Empty = every known partner is accepted.")
    xls_order_purchase_email = fields.Char(
        string="XLS Order Incoming Address", compute='_compute_xls_order_emails',
        help="The mailbox that receives customer XLS purchase orders "
             "(the sender is the vendor).")
    xls_order_sale_email = fields.Char(
        string="XLS Order Outgoing Address (customers)", compute='_compute_xls_order_emails',
        help="The mailbox where customers send their purchase orders "
             "(the sender is the buyer).")

    @api.depends('alias_domain_id')
    def _compute_xls_order_emails(self):
        mailbox_model = self.env['edi.mail.alias']
        for company in self:
            purchase = mailbox_model._xls_order_mailbox(company, 'purchase')
            sale = mailbox_model._xls_order_mailbox(company, 'sale')
            company.xls_order_purchase_email = purchase.alias_email or False
            company.xls_order_sale_email = sale.alias_email or False

    def _xls_order_sender_allowed(self, email_from):
        """Allowlist per company (task 4.3).

        A non-empty allowlist means the address must be on it; an empty list
        means the sender must be a known partner (customer or vendor).
        """
        self.ensure_one()
        normalized = (email_normalize(email_from) or '').lower()
        if not normalized:
            return False
        allowed = [email_normalize(e) or e.strip().lower()
                   for e in (self.xls_order_allowed_emails or '').split(',')
                   if e.strip()]
        if allowed:
            return normalized in allowed
        return bool(self.env['res.partner'].sudo().search_count(
            [('email_normalized', '=', normalized)], limit=1))
