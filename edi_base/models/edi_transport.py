# -*- coding: utf-8 -*-

from odoo import models, fields, api, _


class EdiTransport(models.Model):
    _name = 'edi.transport'
    _description = 'Edi Transport'
    
    name = fields.Char(name="Name")
    type = fields.Selection([('none', 'None')])

    def send_envelope(self):
        """Send the envelope through this transport.

        Standard implementation in the base: drivers (edi_sftp, ...) override
        it and call `super().send_envelope()`. Returns a dict with the result,
        or raises. The base returns None (nothing sent) so a driver's
        `super()` call never crashes.
        """
        return None

    def recieve_envelope(self):
        """Receive envelopes from this transport (overridden by drivers)."""
        return False
