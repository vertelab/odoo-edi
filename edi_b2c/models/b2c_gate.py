# -*- coding: utf-8 -*-
"""The capability gate (b2c_invoicing, neutral).

The gate answers **what the recipient can receive and on which channel** —
in our terms: internet bank (eFaktura), digital mailbox, email, paper.

The gate is a neutral component with pluggable sources in priority order:

    1. the customer's own flags
    2. a central register (CAR) when it exists
    3. the provider's lookup API (if it covers the recipient's country)
    4. unknown -> "cannot receive digitally"

**Rule:** a gate that cannot be answered is always **no** — never "send
anyway". The gate never asks the provider module for a provider name in its
terms; the provider is a *source*, not the gate.
"""

import logging
from datetime import datetime

from odoo import _, fields, models

_logger = logging.getLogger(__name__)

# The source order. `register` is reserved for CAR (not built here).
SOURCE_ORDER = ['flags', 'register', 'lookup', 'unknown']


class ResPartnerGate(models.Model):
    _inherit = 'res.partner'

    def _b2c_gate(self, company=None, provider=None, use_lookup=True):
        """Answer what this partner can receive (the gate).

        Returns a dict:
        `{channel, source, reachable, answered_at, reason}`.

        Priority: own flags -> CAR (reserved) -> provider lookup ->
        unknown. The lookup is only a source when the provider covers the
        recipient's country; a lookup for another country is not an answer
        about this recipient.
        """
        self.ensure_one()
        company = company or self.env.company
        provider = provider or company._b2c_effective_provider(self)

        # 1. The customer's own flags.
        channel = self._b2c_own_flags()
        if channel:
            return {
                'channel': channel,
                'source': 'flag',
                'reachable': True,
                'answered_at': self.b2c_own_answer_at or fields.Datetime.now(),
                'reason': None,
            }

        # 2. Central register (CAR) — reserved, not built here.

        # 3. The provider's lookup API, when it covers the recipient's
        #    country. Only then is it an answer about this recipient.
        if use_lookup and provider and provider.has_lookup:
            country = (self.country_id.code or '').upper()
            covered = [c.strip().upper() for c in
                       (provider.lookup_countries or '').split(',') if c.strip()]
            if country and country not in covered:
                _logger.info(
                    "Provider %s lookup does not cover %s — not a source",
                    provider.name, country)
            else:
                answer = provider._b2c_lookup(self)
                if answer:
                    # save source + time on the partner (and later the
                    # dispatch), never without a timestamp
                    self.sudo().write({
                        'b2c_lookup_channel': answer.get('channel'),
                        'b2c_lookup_source': 'lookup',
                        'b2c_lookup_at': answer.get(
                            'answered_at', fields.Datetime.now()),
                    })
                    return {
                        'channel': answer.get('channel'),
                        'source': 'lookup',
                        'reachable': bool(answer.get('channel')),
                        'answered_at': answer.get(
                            'answered_at', fields.Datetime.now()),
                        'reason': answer.get('reason'),
                    }
                # A lookup that does not answer is "cannot receive
                # digitally" — never "can receive".
                return {
                    'channel': False, 'source': 'lookup',
                    'reachable': False,
                    'answered_at': fields.Datetime.now(),
                    'reason': 'lookup_no_answer',
                }

        # 4. Unknown -> cannot receive digitally.
        return {
            'channel': False, 'source': 'unknown', 'reachable': False,
            'answered_at': fields.Datetime.now(), 'reason': 'unknown',
        }

    def _b2c_fallback_order(self, company=None):
        """The fallback order: internet bank -> mailbox -> email -> paper.

        Steps disabled by the company are left out. Returns a list of
        channel keys in order.
        """
        self.ensure_one()
        company = company or self.env.company
        disabled = {c.strip() for c in
                    (company.b2c_fallback_disabled or '').split(',')
                    if c.strip()}
        order = ['einvoice', 'mailbox', 'email', 'paper']
        return [c for c in order if c not in disabled]
