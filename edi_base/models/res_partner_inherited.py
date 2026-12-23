# -*- coding: utf-8 -*-

from odoo import _, models, fields, api
from odoo.exceptions import UserError


class ResPartner(models.Model):
    _inherit = 'res.partner'

    route_id = fields.Many2one("edi.route", string="Edi Route")

    # Delivery capabilities (D6): (channel, key) pairs. The channel selector
    # reads these — never a hardcoded if-chain.
    delivery_capability_ids = fields.One2many(
        'res.partner.delivery.capability', 'partner_id',
        string="Delivery Capabilities")

    def _edi_delivery_candidates(self):
        """Channels this partner can receive on, in company priority order.

        Returns a list of `(channel_record, capability_record)`.
        """
        self.ensure_one()
        company = self.env.company
        caps = self.sudo().delivery_capability_ids.filtered(
            lambda c: c.channel_id.active and c.verified)
        priority = company.delivery_channel_priority
        ranks = {}
        if priority:
            for index, code in enumerate(
                    part.strip() for part in priority.split(',') if part.strip()):
                ranks[code] = index
        return sorted(
            ((cap.channel_id, cap) for cap in caps),
            key=lambda pair: (ranks.get(pair[0].code, len(ranks)),
                              pair[0].sequence, pair[0].id))


class ResCompany(models.Model):
    _inherit = 'res.company'

    # Sender gate (D8): a channel with `requires_public_actor` is closed to a
    # private company.
    is_public_actor = fields.Boolean(string="Is Public Actor")
    # Channel priority per company (D6): comma-separated channel codes.
    delivery_channel_priority = fields.Char(
        string="Delivery Channel Priority",
        help="Comma-separated channel codes, highest priority first "
             "(e.g. 'peppol,kivra,email').")
