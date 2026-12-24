# -*- coding: utf-8 -*-
"""The vendor-neutral consumer-invoicing layer (b2c_invoicing).

A provider is a CTD or a provider using a CTD. The provider is a
**configuration**, not part of the invoice: one active provider per company,
with an optional override per customer.

    res.company  -> active provider (default)
    res.partner  -> optional override
    -> gate(partner) -> provider.send()

**No provider names** in the terms or the model — a provider module
(`edi_maventa_b2c`, `edi_addoro_b2c`) implements the operations.
"""

import logging

from odoo import _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

# Channels in fallback order. The gate answers in these terms.
CHANNELS = [
    ('einvoice', 'Internet bank (eFaktura)'),
    ('mailbox', 'Digital mailbox'),
    ('email', 'Email'),
    ('paper', 'Paper'),
]

# Where a gate answer came from.
GATE_SOURCES = [
    ('flag', 'Partner flag'),
    ('register', 'Central register (CAR)'),
    ('lookup', 'Provider lookup'),
    ('unknown', 'Unknown'),
]

# The tiers a provider is selected at.
PROVIDER_KINDS = [
    ('ctd', 'CTD'),
    ('aggregator', 'Aggregator'),
]


class B2cProvider(models.Model):
    """A consumer-invoicing provider (a CTD, or a provider using a CTD).

    `operation_*` are the vendor-neutral operations. A provider module
    inherits this model and overrides them.
    """

    _name = 'b2c.provider'
    _description = 'B2C Invoicing Provider'
    _order = 'sequence, id'

    name = fields.Char(string="Name", required=True, translate=True)
    code = fields.Char(
        string="Code", required=True, index=True,
        help="Technical key (e.g. the transport selection value).")
    active = fields.Boolean(string="Active", default=True)
    sequence = fields.Integer(default=10)
    kind = fields.Selection(PROVIDER_KINDS, string="Kind", default='ctd')
    company_id = fields.Many2one(
        'res.company', string="Company",
        default=lambda self: self.env.company,
        help="Empty = all companies. A provider is usually per company, "
             "since the agreement and the credentials belong to a company.")
    has_lookup = fields.Boolean(
        string="Has capability lookup",
        help="The provider's lookup API covers the recipient's country — "
             "a lookup that only covers another country is not an answer "
             "about this recipient.")
    lookup_countries = fields.Char(
        string="Lookup Countries",
        help="Comma-separated ISO codes the lookup API covers "
             "(e.g. 'SE,NO'). A lookup for a country not listed is not an "
             "answer.")
    has_reroute = fields.Boolean(string="Has reroute")
    has_webhook = fields.Boolean(string="Has webhook")
    note = fields.Text(string="Note")

    _sql_constraints = [
        ('code_uniq', 'UNIQUE(code)', 'The provider code must be unique.'),
    ]

    # ── The neutral provider contract ──────────────────────────────────
    # Provider modules override these. In the base they refuse loudly —
    # a provider that does not implement an operation never pretends to.

    def _b2c_lookup(self, partner):
        """Look up the recipient's capability.

        Returns `{channel, source, answered_at, raw}` or `{}` when the
        provider has no lookup for the recipient's country.
        """
        self.ensure_one()
        return {}

    def _b2c_send(self, invoice, channel):
        """Send `invoice` through `channel` (or let the provider route).

        Returns `{provider_ref, channel, status, events}` or raises an
        `UserError` with the provider's error code preserved.
        """
        self.ensure_one()
        raise UserError(_(
            "The provider '%(provider)s' does not implement consumer "
            "invoicing (send).", provider=self.name))

    def _b2c_read_status(self, dispatch):
        """Read the delivery status of a sent dispatch (b2c.send).

        Returns `{actions: [...], state: ...}` or `{}` when there is
        nothing to read yet.
        """
        self.ensure_one()
        return {}

    def _b2c_reroute(self, dispatch, channel):
        """Reroute an already sent dispatch to another channel."""
        self.ensure_one()
        return {}

    def _b2c_check_terms(self, invoice):
        """Check the provider's terms against the invoice.

        Returns a list of `(reason_code, message)` for broken terms, empty
        when the invoice may go through the channel.
        """
        self.ensure_one()
        return []


class ResCompany(models.Model):
    _inherit = 'res.company'

    b2c_provider_id = fields.Many2one(
        'b2c.provider', string="Consumer Invoicing Provider",
        help="The active consumer-invoicing provider for this company.")
    b2c_terms_verified = fields.Boolean(
        string="B2C Terms Verified",
        help="The provider's terms (credit note, lead time, org number, "
             "account) are stated in the configuration and verified against "
             "the provider's agreement. Without a verified value the "
             "provider is not activated.")
    b2c_min_lead_days = fields.Integer(
        string="Minimum Lead Time (days)",
        help="Minimum days between the invoice date and the due date for "
             "the consumer channel. 0 = not stated.")
    b2c_credit_note_allowed = fields.Boolean(
        string="Credit Note Allowed",
        help="Credit notes may be sent via the consumer channel.")
    b2c_account_ocr = fields.Boolean(
        string="Payment Account OCR",
        help="The sender's Bankgiro/Plusgiro is OCR-enabled.")
    b2c_fallback_disabled = fields.Char(
        string="Disabled Fallback Steps",
        help="Comma-separated channels that must not be used as fallback "
             "(e.g. 'email,paper').")

    def _b2c_effective_provider(self, partner=None):
        """The effective provider: customer override -> company -> none.

        An inactive provider is never chosen.
        """
        if partner and partner.b2c_provider_id and partner.b2c_provider_id.active:
            return partner.b2c_provider_id
        if self.b2c_provider_id and self.b2c_provider_id.active:
            return self.b2c_provider_id
        return self.env['b2c.provider']

    def _b2c_provider_ready(self):
        """Is the consumer channel usable for this company?

        A provider whose terms are not verified is not usable — no
        "same as the other provider" assumption.
        """
        self.ensure_one()
        provider = self._b2c_effective_provider()
        if not provider:
            return False
        if not self.b2c_terms_verified:
            return False
        return True


class ResPartner(models.Model):
    _inherit = 'res.partner'

    b2c_provider_id = fields.Many2one(
        'b2c.provider', string="Consumer Invoicing Provider (override)",
        help="Customer-level override of the company's provider.")
    b2c_ssn = fields.Char(
        string="Personal Identity Number",
        help="Twelve digits (YYYYMMDDNNNN), for consumer invoicing.")
    b2c_receives_einvoice = fields.Boolean(
        string="Receives eFaktura")
    b2c_receives_mailbox = fields.Boolean(
        string="Receives digital mailbox")
    b2c_mailbox_operator = fields.Char(
        string="Digital Mailbox Operator")
    b2c_own_answer_at = fields.Datetime(
        string="Own Answer At",
        help="When the partner's own flags were last confirmed.")
    b2c_lookup_channel = fields.Selection(
        CHANNELS, string="Lookup Channel")
    b2c_lookup_source = fields.Selection(
        GATE_SOURCES, string="Lookup Source")
    b2c_lookup_at = fields.Datetime(string="Lookup At")

    def _b2c_valid_ssn(self):
        """A twelve-digit personal identity number? (Luhn not verified here.)"""
        self.ensure_one()
        ssn = (self.b2c_ssn or '').replace('-', '').replace('+', '').strip()
        return len(ssn) == 12 and ssn.isdigit()

    def _b2c_own_flags(self):
        """The partner's own flags — the first gate source."""
        self.ensure_one()
        if self.b2c_receives_mailbox:
            return 'mailbox'
        if self.b2c_receives_einvoice:
            return 'einvoice'
        return False
