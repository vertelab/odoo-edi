# -*- coding: utf-8 -*-

from odoo import models, fields


class EdiTransportFormat(models.Model):
    """A transport's format declaration per message type (D7).

    The declaration names the (message_type → format, mimetype, max_size)
    the transport accepts. Without a declaration for a message type the
    shipment is rejected before packing.
    """

    _name = 'edi.transport.format'
    _description = 'EDI Transport Format Declaration'
    _order = 'transport_id, message_type'

    transport_id = fields.Many2one(
        'edi.transport', string="Transport", required=True, index=True,
        ondelete='cascade')
    message_type = fields.Char(
        string="Message Type", required=True,
        help="Message type the declaration covers (e.g. 'invoice').")
    format = fields.Char(string="Format", required=True,
                         help="Format code (e.g. 'peppol-bis-3', 'pdf').")
    mimetype = fields.Char(string="Mime Type", default='application/octet-stream')
    max_size = fields.Integer(string="Max Size (bytes)", default=0,
                              help="0 = no limit.")
    allowed_channel_ids = fields.Many2many(
        'edi.channel', string="Allowed Channels")

    _sql_constraints = [
        ('transport_message_type_uniq',
         'UNIQUE(transport_id, message_type)',
         'A transport declares one format per message type.'),
    ]
