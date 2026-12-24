# -*- coding: utf-8 -*-

from odoo import api, fields, models
from odoo.tools import email_normalize


class ResCompany(models.Model):
    _inherit = 'res.company'

    xls_order_allowed_emails = fields.Char(
        string="XLS Order Allowed Senders",
        help="Comma-separated sender addresses allowed to email orders to "
             "this company. Empty = every known partner is accepted.")
    xls_order_alias_id = fields.Many2one(
        'edi.mail.alias', string="XLS Order Mailbox",
        help="The mailbox that receives customer XLS purchase orders.")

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
