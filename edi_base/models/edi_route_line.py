# -*- coding: utf-8 -*-

from odoo import models, fields


class EdiRouteLine(models.Model):
    _name = 'edi.route.line'
    _description = 'Edi Route Line'

    message_format_id = fields.Many2one("edi.message.format", string="Edi Messages Formats")
    route_id = fields.Many2one("edi.route", string="Route")
    transport_id = fields.Many2one("edi.transport")
    domain = fields.Char(string="Domain")
    direction = fields.Selection(
        [('out', 'Outgoing'), ('in', 'Incoming')],
        string="Direction",
        help="Empty = applies to the route's direction (both). Set to limit "
             "the line to one direction (D1).")
    grammar_id = fields.Many2one(
        'edi.grammar', string="Grammar",
        help="Optional grammar (D3/D3b): the payload is validated against it "
             "before the translation unpacks/packs.")
    translation_id = fields.Many2one(
        'edi.message.format', string="Translation",
        help="The message format that packs/unpacks (D3).")
