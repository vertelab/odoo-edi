# -*- coding: utf-8 -*-
"""EDIFACT DESADV (ESAP 20.1.5) — Despatch advice, incoming.

Links the despatch advice to the incoming stock.picking through the order
reference (RFF+ON) and stores the SSCC of each logistic unit (RFF+SI / GIN).
Same pattern as the Peppol DespatchAdvice handler
(`edi_peppol/messages/despatch_advice.py`).
"""

import base64
import logging

from odoo import _, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)


class EdiMessageDesadv(models.Model):
    _inherit = 'edi.message'

    def _process_desadv(self):
        """Process an incoming DESADV: link to picking, store SSCC."""
        self.ensure_one()
        data = self._parse_desadv_data()
        order_ref = data.get('order_reference')
        if not order_ref:
            raise UserError(_("DESADV %s has no order reference (RFF+ON).")
                            % self.name)

        order = self.env['purchase.order'].search(
            ['|', ('partner_ref', '=', order_ref), ('name', '=', order_ref)],
            limit=1)
        if not order:
            raise UserError(_(
                "No purchase order found for DESADV %s (ref %s).")
                % (self.name, order_ref))

        picking = order.picking_ids.filtered(
            lambda p: p.picking_type_id.code == 'incoming'
            and p.state in ('assigned', 'confirmed', 'waiting'))[:1]
        if not picking:
            raise UserError(_(
                "No incoming picking found for DESADV %s (order %s).")
                % (self.name, order.name))

        sscc = data.get('sscc') or []
        picking.write({'edi_sscc': ', '.join(sscc) if sscc else False})
        self.write({
            'res_model': 'stock.picking',
            'res_id': picking.id,
        })
        _logger.info("DESADV %s linked to picking %s (SSCC %s)",
                     self.name, picking.name, sscc)
        return picking

    def _parse_desadv_data(self):
        """Parse DESADV: order reference and SSCC of the logistic units."""
        content = base64.b64decode(self.payload).decode('utf-8')
        order_ref = False
        sscc = []
        for raw in content.split('\n'):
            raw = raw.strip().rstrip("'").strip()
            if not raw:
                continue
            el = raw.split('+')
            tag = el[0][:3]
            if tag == 'RFF' and len(el) > 1:
                parts = el[1].split(':')
                if len(parts) > 1:
                    if parts[0] == 'ON':
                        order_ref = parts[1]
                    elif parts[0] == 'SI':
                        # SSCC is stated as RFF+SI:<sscc>
                        sscc.append(parts[1])
            elif tag == 'GIN' and len(el) > 2:
                # GIN+ML+<sscc>
                parts = el[2].split(':')
                if parts and parts[0]:
                    sscc.append(parts[0])
        return {'order_reference': order_ref, 'sscc': sscc}
