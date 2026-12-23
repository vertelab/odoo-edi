# -*- coding: utf-8 -*-
"""Acknowledgement rules — the Bots `confirmrule` pattern (D8, D23).

A rule says *when* an acknowledgement is asked for or sent: by
`confirmtype` (what is confirmed), `ruletype` (which selector applies) and a
`negativerule` flag. Positive rules run first, negative rules last — so a
rule can include everything and a later rule exclude one partner.

The agreement (`edi.exchange.agreement`, D10) is the *agreed truth* for a
partner; these rules are the general template. The agreement wins when both
say something.
"""

from odoo import api, fields, models, _

CONFIRMTYPE = [
    ('ask-email-mdn', 'Ask email MDN when sending'),
    ('send-email-mdn', 'Send email MDN when receiving'),
    ('ask-edifact-contrl', 'Ask EDIFACT CONTRL when sending'),
    ('send-edifact-contrl', 'Send EDIFACT CONTRL when receiving'),
    ('ask-edifact-aperak', 'Ask EDIFACT APERAK when sending'),
    ('send-edifact-aperak', 'Send EDIFACT APERAK when receiving'),
    ('ask-peppol-mlr', 'Ask Peppol Message Level Response when sending'),
    ('send-peppol-mlr', 'Send Peppol Message Level Response when receiving'),
    ('send-order-response', 'Send Peppol Order Response on receiving an order'),
    ('ask-order-response', 'Ask for Order Response when sending an order'),
    ('send-invoice-response', 'Send Invoice Response on receiving an invoice'),
    ('ask-invoice-response', 'Ask for Invoice Response when sending'),
]

RULETYPE = [
    ('all', 'Confirm all'),
    ('route', 'Route'),
    ('channel', 'Channel'),
    ('frompartner', 'From partner'),
    ('topartner', 'To partner'),
    ('messagetype', 'Message type'),
]


class EdiConfirmRule(models.Model):
    _name = 'edi.confirm.rule'
    _description = 'EDI Acknowledgement Rule'
    _order = 'negativerule, confirmtype, sequence, id'

    name = fields.Char(string="Name")
    active = fields.Boolean(default=True)
    sequence = fields.Integer(default=10)
    confirmtype = fields.Selection(
        CONFIRMTYPE, string="Confirm Type", required=True, index=True)
    ruletype = fields.Selection(
        RULETYPE, string="Rule Type", required=True, default='all')
    negativerule = fields.Boolean(
        string="Negative Rule",
        help="Use to exclude. Positive rules are checked first, then "
             "negative rules. E.g. include a channel, exclude partner X.")
    route_id = fields.Many2one('edi.route', string="Route")
    channel_id = fields.Many2one('edi.channel', string="Channel")
    frompartner_id = fields.Many2one('res.partner', string="From Partner")
    topartner_id = fields.Many2one('res.partner', string="To Partner")
    message_type = fields.Char(string="Message Type")

    @api.model
    def check_confirmrules(self, confirmtype, route_id=None, channel_id=None,
                           frompartner_id=None, topartner_id=None,
                           message_type=None):
        """Should an acknowledgement be asked/sent? (Bots semantics.)

        Evaluated one rule at a time, positive rules before negative ones.
        A matching negative rule turns the answer off; a later positive rule
        can turn it on again — `negativerule` sorts the negative rows last.
        """
        confirm = False
        rules = self.search([('confirmtype', '=', confirmtype),
                             ('active', '=', True)])
        for rule in rules:
            matched = False
            if rule.ruletype == 'all':
                matched = True
            elif rule.ruletype == 'route' and route_id:
                matched = rule.route_id.id == route_id
            elif rule.ruletype == 'channel' and channel_id:
                matched = rule.channel_id.id == channel_id
            elif rule.ruletype == 'frompartner' and frompartner_id:
                matched = rule.frompartner_id.id == frompartner_id
            elif rule.ruletype == 'topartner' and topartner_id:
                matched = rule.topartner_id.id == topartner_id
            elif rule.ruletype == 'messagetype' and message_type:
                matched = (rule.message_type or '') == message_type
            if matched:
                confirm = not rule.negativerule
        return confirm
