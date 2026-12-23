# -*- coding: utf-8 -*-

from odoo import models, fields, api, _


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

    def pack(self):
        pass

    def unpack(self):
        pass

    
