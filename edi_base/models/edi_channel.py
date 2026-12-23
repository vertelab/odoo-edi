# -*- coding: utf-8 -*-

from odoo import _, api, fields, models
from odoo.exceptions import UserError


class EdiChannel(models.Model):
    """A destination channel (D6): kivra, mina_meddelanden, peppol, gs1, bgc,
    email, post.

    `requires_public_actor` is the sender gate (D8) — it is a legal demand,
    not a technical one.
    """

    _name = 'edi.channel'
    _description = 'EDI Delivery Channel'
    _order = 'sequence, code'

    code = fields.Char(string="Code", required=True, index=True)
    name = fields.Char(string="Name", required=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    requires_public_actor = fields.Boolean(string="Requires Public Actor")

    _sql_constraints = [
        ('code_uniq', 'UNIQUE(code)', 'The channel code must be unique.'),
    ]

    def _check_sender(self, company):
        """Sender gate (D8). A channel that requires a public actor is closed
        to a private company — with a legal, not a technical, error."""
        self.ensure_one()
        if self.requires_public_actor and not company.is_public_actor:
            raise UserError(_(
                "The channel '%(channel)s' is only open to a public actor "
                "(legally required). Mark the company as a public actor or "
                "choose another channel.",
                channel=self.name))
        return True


class ResPartnerDeliveryCapability(models.Model):
    """One way a partner can receive documents (D6): a channel + a key
    (email address, Peppol endpoint, EDI code, postal address ...)."""

    _name = 'res.partner.delivery.capability'
    _description = 'Partner Delivery Capability'
    _order = 'sequence, id'

    partner_id = fields.Many2one(
        'res.partner', string="Partner", required=True, index=True,
        ondelete='cascade')
    channel_id = fields.Many2one(
        'edi.channel', string="Channel", required=True, index=True)
    key = fields.Char(
        string="Key", required=True,
        help="Channel address: email address, Peppol endpoint, EDI code, "
             "postal address.")
    verified = fields.Boolean(string="Verified", default=True)
    sequence = fields.Integer(default=10)

    _sql_constraints = [
        ('partner_channel_uniq',
         'UNIQUE(partner_id, channel_id)',
         'A partner has at most one capability per channel.'),
    ]
