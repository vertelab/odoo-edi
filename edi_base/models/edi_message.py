# -*- coding: utf-8 -*-

from odoo import models, fields, api, _
from odoo.exceptions import UserError


class EdiMessage(models.Model):
    _name = 'edi.message'
    _description = 'Edi Message'

    name = fields.Char(string="Name")
    message_format_id = fields.Many2one("edi.message.format", string="Message Format", ondelete="cascade")
    payload = fields.Binary(string="Payload")
    payload_filename = fields.Char(string="Payload filename")
    mimetype = fields.Char(string="Mime Type")
    charset = fields.Char(string="Charset", default='utf-8')
    message_type = fields.Char(string="Message Type",
                               help="Message type the format declaration uses (D7), e.g. 'invoice'.")
    message_type_id = fields.Many2one(
        'edi.message.type', string="Message Type (event)",
        help="The shared business event (D7). Optional: without it the type "
             "is resolved from `message_format_id.name`.")

    def _get_message_type(self):
        """The `edi.message.type` for this message (D7 fallback)."""
        self.ensure_one()
        if self.message_type_id:
            return self.message_type_id
        return self.env['edi.message.type']._from_format_name(
            self.message_format_id.name if self.message_format_id else '')
    consignor = fields.Many2one("res.partner", string="Consignor")
    consignee = fields.Many2one("res.partner", string="Consignee")
    sender = fields.Many2one("res.partner", string="Sender")
    receiver = fields.Many2one("res.partner", string="Receiver")
    envelope_id = fields.Many2one("edi.envelope", string="Envelope")
    res_id = fields.Integer(string='Record ID',
                            help="Database ID of record to open in form view, when ``view_mode`` is set to 'form' only")
    res_model = fields.Char(string='Destination Model',
                            help="Model name of the object to open in the view window")
    @api.model
    def _selection_target_model(self):
        return [(model.model, model.name) for model in self.env['ir.model'].sudo().search([])]

    @api.depends('res_id', 'res_model')
    def _compute_rec_reference(self):
        for rec in self:
            if rec.res_id and rec.res_model:
                rec.reference = f"{rec.res_model},{rec.res_id}"
            else:
                rec.reference = False

    reference = fields.Reference(string='Reference', selection='_selection_target_model', compute=_compute_rec_reference)

    # ── Grammar validation (D4 of edi-route-grammar) ───────────────────

    def _get_route_grammar(self):
        """The grammar on the route line for this message, if any (D3).

        Looks up the route line(s) of the message's partner (its `route_id`
        or routes bound to it) that carry the same translation/message
        format. No grammar → empty recordset (behaviour unchanged).
        """
        self.ensure_one()
        partner = self.receiver or self.sender
        if not partner:
            return self.env['edi.grammar']
        routes = partner.route_id | self.env['edi.route'].search(
            [('partner_id', '=', partner.id)])
        if not routes:
            return self.env['edi.grammar']
        lines = self.env['edi.route.line'].search([
            ('route_id', 'in', routes.ids),
            ('grammar_id', '!=', False),
        ])
        lines = lines.filtered(
            lambda l: (l.translation_id and l.translation_id == self.message_format_id)
            or l.message_format_id == self.message_format_id)
        return lines[:1].grammar_id

    def _check_grammar(self):
        """Validate the payload against the route grammar before parsing."""
        self.ensure_one()
        grammar = self._get_route_grammar()
        if not grammar:
            return True
        errors = grammar.validate(self.payload)
        if not errors:
            return True
        first = errors[0]
        text = _("Grammar %(grammar)s: row %(row)s, column %(column)s: %(error)s",
                 grammar=grammar.name, row=first.get('row'),
                 column=first.get('column', ''), error=first.get('error'))
        if self.envelope_id:
            self.envelope_id.write({'state': 'error'})
            self.envelope_id._add_event(
                'confirmed_failed', 'call', raw={'grammar_errors': errors},
                error_text=text)
        raise UserError(text)

    def pack(self):
        self._check_grammar()

    def unpack(self):
        self._check_grammar()

    
