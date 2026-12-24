# -*- coding: utf-8 -*-
"""One consumer dispatch per invoice (b2c.send).

The dispatch is where the channel choice, the gate answer, the provider's
result and the fallback history are visible. The invoice itself is not
changed — the provider is configuration, not invoice content.
"""

import logging
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

B2C_STATES = [
    ('draft', 'Draft'),
    ('blocked', 'Blocked (terms)'),
    ('sent', 'Sent'),
    ('delivered', 'Delivered'),
    ('failed', 'Failed'),
    ('fallback', 'Fallback'),
]

CHANNEL_SELECTION = [
    ('einvoice', 'Internet bank (eFaktura)'),
    ('mailbox', 'Digital mailbox'),
    ('email', 'Email'),
    ('paper', 'Paper'),
]


class B2cSend(models.Model):
    """The dispatch: gate answer, channel, provider result, status."""

    _name = 'b2c.send'
    _description = 'B2C Consumer Dispatch'
    _order = 'id desc'

    name = fields.Char(string="Name", compute='_compute_name', store=True)
    invoice_id = fields.Many2one(
        'account.move', string="Invoice", required=True, index=True,
        ondelete='cascade')
    partner_id = fields.Many2one(
        related='invoice_id.partner_id', store=True, string="Recipient")
    company_id = fields.Many2one(
        related='invoice_id.company_id', store=True, string="Company")
    provider_id = fields.Many2one(
        'b2c.provider', string="Provider", index=True,
        help="The provider used for this dispatch (logged on the dispatch).")
    channel = fields.Selection(CHANNEL_SELECTION, string="Channel")
    state = fields.Selection(B2C_STATES, string="State", default='draft',
                             index=True)
    gate_channel = fields.Selection(
        CHANNEL_SELECTION, string="Gate Channel")
    gate_source = fields.Selection(
        [('flag', 'Partner flag'), ('register', 'Central register (CAR)'),
         ('lookup', 'Provider lookup'), ('unknown', 'Unknown')],
        string="Gate Source")
    gate_at = fields.Datetime(string="Gate Answered At")
    gate_reason = fields.Char(string="Gate Reason")

    provider_ref = fields.Char(string="Provider Reference", index=True)
    batch_id = fields.Char(string="Batch ID")
    document_id = fields.Char(string="Document ID")
    status_at = fields.Datetime(string="Status At")
    last_error = fields.Text(string="Last Error")
    error_code = fields.Char(string="Error Code")

    history = fields.Text(
        string="History",
        help="Append-only trace: gate, channel, fallback steps and why.")

    @api.depends('invoice_id.name', 'provider_id.name')
    def _compute_name(self):
        for rec in self:
            rec.name = '%s / %s' % (
                rec.invoice_id.name or '?',
                rec.provider_id.name or '?')

    def _log(self, message):
        self.ensure_one()
        line = '%s %s' % (fields.Datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
                          message)
        self.history = ((self.history or '') + '\n' + line).strip()
        return True

    # ── terms ─────────────────────────────────────────────────────────

    def _check_terms(self):
        """Check the consumer-channel terms; returns (ok, reason_code).

        Terms broken mean the invoice must NOT go through the consumer
        channel — reason saved, fallback used.
        """
        self.ensure_one()
        invoice = self.invoice_id
        company = invoice.company_id
        provider = self.provider_id

        if invoice.move_type == 'out_refund' and not company.b2c_credit_note_allowed:
            return False, 'credit_note_not_allowed'
        if company.b2c_min_lead_days:
            due = invoice.invoice_date_due
            if due and invoice.invoice_date and (
                    (due - invoice.invoice_date).days < company.b2c_min_lead_days):
                return False, 'lead_time_too_short'
        if not company.company_registry:
            return False, 'no_swedish_org_number'
        if not self.partner_id._b2c_valid_ssn():
            return False, 'no_valid_ssn'
        if not company.b2c_account_ocr:
            return False, 'payment_account_not_ocr'
        if provider:
            return_value = provider._b2c_check_terms(invoice)
            if return_value:
                return False, return_value[0][0]
        return True, None

    # ── the dispatch ─────────────────────────────────────────────────

    def _b2c_dispatch(self):
        """Run one dispatch: gate -> terms -> provider send.

        Records the gate answer (channel, source, time), the provider and
        the channel. Terms broken -> state `blocked` with the reason and
        the fallback channel; never silently sent in another channel.
        """
        for rec in self:
            invoice = rec.invoice_id
            company = invoice.company_id
            partner = invoice.partner_id

            provider = company._b2c_effective_provider(partner)
            rec.provider_id = provider

            if not provider or not company._b2c_provider_ready():
                rec.state = 'blocked'
                rec.gate_reason = 'no_provider' if not provider else 'terms_not_verified'
                rec._log('no usable provider (%s)' % rec.gate_reason)
                continue

            # 1. The gate (capability), with source + time.
            answer = partner._b2c_gate(company=company, provider=provider)
            rec.write({
                'gate_channel': answer.get('channel') or False,
                'gate_source': answer.get('source'),
                'gate_at': answer.get('answered_at'),
                'gate_reason': answer.get('reason'),
            })
            rec._log('gate: %s (%s)' % (answer.get('channel'),
                                        answer.get('source')))

            # 2. The terms.
            ok, reason = rec._check_terms()
            if not ok:
                rec.state = 'blocked'
                rec.gate_reason = reason
                rec._log('terms: %s' % reason)
                continue

            # 3. The channel from the gate, else the fallback order.
            channel = answer.get('channel')
            if not channel:
                order = partner._b2c_fallback_order(company)
                if not order:
                    rec.state = 'blocked'
                    rec.gate_reason = 'no_channel_allowed'
                    rec._log('no channel allowed')
                    continue
                channel = order[0]
                rec._log('fallback: %s' % channel)
            rec.channel = channel

            # 4. Send through the provider.
            try:
                result = provider._b2c_send(invoice, channel)
            except UserError as exc:
                rec.write({'state': 'failed', 'last_error': str(exc),
                           'status_at': fields.Datetime.now()})
                rec._log('send failed: %s' % exc)
                continue
            rec.write({
                'state': 'sent',
                'provider_ref': result.get('provider_ref'),
                'batch_id': result.get('batch_id'),
                'document_id': result.get('document_id'),
                'channel': result.get('channel') or channel,
                'status_at': fields.Datetime.now(),
            })
            rec._log('sent: %s (%s)' % (
                result.get('provider_ref'), result.get('channel') or channel))
        return True

    def _b2c_apply_fallback(self):
        """Move a failed dispatch to the next enabled fallback channel."""
        for rec in self:
            order = rec.partner_id._b2c_fallback_order(rec.company_id)
            if rec.channel not in order:
                continue
            idx = order.index(rec.channel)
            if idx + 1 >= len(order):
                rec.state = 'failed'
                rec._log('fallback exhausted')
                continue
            nxt = order[idx + 1]
            rec.channel = nxt
            rec.state = 'fallback'
            rec._log('fallback -> %s' % nxt)
        return True

    def _b2c_text(self):
        pass


class AccountMoveB2c(models.Model):
    _inherit = 'account.move'

    b2c_send_ids = fields.One2many(
        'b2c.send', 'invoice_id', string="B2C Dispatches")
    b2c_send_count = fields.Integer(compute='_compute_b2c_send_count')

    def _compute_b2c_send_count(self):
        for move in self:
            move.b2c_send_count = len(move.b2c_send_ids)

    def action_b2c_dispatch(self):
        """Start a consumer dispatch for this invoice (gate -> provider)."""
        for move in self:
            dispatch = self.env['b2c.send'].create({'invoice_id': move.id})
            dispatch._b2c_dispatch()
        return True

    def action_open_b2c_dispatches(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id(
            'edi_b2c.action_b2c_send_view')
        action['domain'] = [('invoice_id', '=', self.id)]
        return action
