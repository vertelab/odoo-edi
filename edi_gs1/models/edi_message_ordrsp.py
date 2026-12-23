# -*- coding: utf-8 -*-
"""EDIFACT ORDRSP (ESAP 20.1) — order acknowledgement and order confirmation.

ESAP 20.1 has two ORDRSP variants with different meaning:
  20.1.3  Order acknowledgement — technical validation (accepted/rejected)
  20.1.4  Order confirmation    — delivery capability (confirm / confirm with
                                  changes / reject the whole order)

They are packed by the same builder with a `variant` flag; the variant is
stored in the BGM doc code and kept in the payload for the receiver.
"""

import base64
import logging
from datetime import datetime

from odoo import _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

# BGM document code per ORDRSP variant / answer
BGM_ACK_ACCEPTED = '231'    # acknowledgement accepted
BGM_ACK_REJECTED = '232'    # acknowledgement rejected
BGM_CONF_CONFIRM = '220'    # order confirmation
BGM_CONF_CHANGED = '221'    # confirmation with changes
BGM_CONF_REJECT = '256'     # rejection


class EdiMessageOrdrsp(models.Model):
    _inherit = 'edi.message'

    # ── Pack helpers (out) ──────────────────────────────────────────────

    @api.model
    def _ordrsp_content(self, order, bgm_code, notes=None,
                        changed_lines=None):
        """Build ORDRSP EDIFACT content for a purchase order."""
        segments = [
            "UNA:+.? '",
            "UNH+1+ORDRSP:D:96A:UN'",
            f"BGM+{bgm_code}+{order.name}+9'",
            "DTM+137:%s:102'" % datetime.now().strftime('%Y%m%d'),
            "RFF+ON:%s'" % (order.partner_ref or order.name),
        ]
        # NAD+BY = the buyer (the one we are answering)
        buyer = order.partner_id
        if buyer and buyer.edi_code:
            segments.append(
                "NAD+BY+%s::9++%s'" % (buyer.edi_code,
                                       self._orders_clean(buyer.name)))
        # NAD+SU = our company
        company = self.env.company.partner_id
        if company and company.edi_code:
            segments.append("NAD+SU+%s::9++%s'"
                            % (company.edi_code,
                               self._orders_clean(company.name)))
        # Lines — one per order line for confirmation variants
        for idx, line in enumerate(order.order_line.filtered(
                lambda l: l.product_qty), start=1):
            code = line.product_id.default_code or str(line.product_id.id)
            segments.append("LIN+%s++%s:SA'" % (idx, code))
            changed = (changed_lines or {}).get(line.id)
            if changed is not None:
                segments.append("QTY+21:%s:EA'" % changed)
            else:
                segments.append("QTY+21:%s:EA'" % line.product_qty)
            segments.append("PRI+AAA:%s:::1:EA'" % line.price_unit)
            if changed is not None:
                # ESAP 20.1: a changed quantity/date is stated in a note
                segments.append("FTX+AAI+++%s'"
                                % self._orders_clean('changed'))
        if notes:
            segments.append("FTX+AAI+++%s'" % self._orders_clean(notes))
        segments.append("UNT+%s+1'" % (len(segments) + 1))
        return '\n'.join(segments)

    def _orders_clean(self, text):
        """Strip characters that break EDIFACT separators."""
        if not text:
            return ''
        text = str(text)
        for ch in ("'", '+', ':', '?'):
            text = text.replace(ch, '')
        return text.replace('\n', ' ').replace('\r', '')[:70]

    @api.model
    def _create_ordrsp_message(self, order, bgm_code, variant,
                               notes=None, changed_lines=None):
        """Create an `edi.message` ORDRSP for a purchase order."""
        fmt = self.env['edi.message.format'].search(
            [('name', '=', 'ORDRSP:D:96A')], limit=1)
        if not fmt:
            fmt = self.env['edi.message.format'].create({
                'name': 'ORDRSP:D:96A',
                'description': 'EDIFACT Order Response'})
        msg = self.env['edi.message'].create({
            'name': f"ORDRSP {variant} {order.name}",
            'message_format_id': fmt.id,
            'res_model': 'purchase.order',
            'res_id': order.id,
            'sender': self.env.company.partner_id.id,
            'receiver': order.partner_id.id,
        })
        content = self._ordrsp_content(order, bgm_code, notes=notes,
                                      changed_lines=changed_lines)
        msg.write({
            'payload': base64.b64encode(content.encode('utf-8')),
            'payload_filename': f"ordrsp_{order.name}.edi",
        })
        order.write({'edi_order_reference': order.partner_ref or order.name})
        return msg

    @api.model
    def pack_order_acknowledgement(self, order, accepted=True):
        """ESAP 20.1.3 — order acknowledgement (technical validation)."""
        bgm = BGM_ACK_ACCEPTED if accepted else BGM_ACK_REJECTED
        msg = self._create_ordrsp_message(order, bgm, 'acknowledgement')
        order.write({'edi_order_state': 'acknowledged' if accepted
                     else 'rejected'})
        return msg

    @api.model
    def pack_order_confirmation(self, order, status='confirmed',
                                notes=None, changed_lines=None):
        """ESAP 20.1.4 — order confirmation.

        status: confirmed | changed | rejected
        """
        if status == 'confirmed':
            bgm = BGM_CONF_CONFIRM
        elif status == 'changed':
            bgm = BGM_CONF_CHANGED
        elif status == 'rejected':
            bgm = BGM_CONF_REJECT
        else:
            raise UserError(_("Unknown confirmation status: %s") % status)
        msg = self._create_ordrsp_message(
            order, bgm, 'confirmation', notes=notes,
            changed_lines=changed_lines)
        order.write({
            'edi_order_state': {
                'confirmed': 'confirmed',
                'changed': 'confirmed_changed',
                'rejected': 'rejected',
            }[status]})
        return msg

    # ── Incoming ORDRSP ─────────────────────────────────────────────────

    def _process_ordrsp(self):
        """Handle an incoming ORDRSP and update the purchase order."""
        self.ensure_one()
        order_ref, bgm_code, line_qty = self._parse_ordrsp_data()
        if not order_ref:
            raise UserError(_("ORDRSP %s has no order reference (RFF+ON).")
                            % self.name)
        order = self.env['purchase.order'].search(
            ['|', ('partner_ref', '=', order_ref), ('name', '=', order_ref)],
            limit=1)
        if not order:
            raise UserError(_(
                "No purchase order found for ORDRSP %s (ref %s).")
                % (self.name, order_ref))

        state = {
            BGM_ACK_ACCEPTED: 'acknowledged',
            BGM_ACK_REJECTED: 'rejected',
            BGM_CONF_CONFIRM: 'confirmed',
            BGM_CONF_CHANGED: 'confirmed_changed',
            BGM_CONF_REJECT: 'rejected',
        }.get(bgm_code, 'acknowledged')

        order.write({'edi_order_state': state,
                     'edi_order_reference': order_ref})
        # Update line quantities if the response changed them.
        # `line_qty` is keyed by product default_code from LIN.
        for code, qty in (line_qty or {}).items():
            for line in order.order_line:
                if line.product_id.default_code == code:
                    line.write({'product_qty': qty})
        self.write({'res_model': 'purchase.order', 'res_id': order.id})
        return order

    def _parse_ordrsp_data(self):
        """Parse ORDRSP: order reference, BGM code and line quantities."""
        content = base64.b64decode(self.payload).decode('utf-8')
        order_ref, bgm_code = False, False
        line_qty = {}
        current_line = None
        lines = []
        for raw in content.split('\n'):
            raw = raw.strip().rstrip("'").strip()
            if not raw:
                continue
            el = raw.split('+')
            tag = el[0][:3]
            if tag == 'BGM' and len(el) > 2:
                bgm_code = el[1]
            elif tag == 'RFF' and len(el) > 1:
                parts = el[1].split(':')
                if len(parts) > 1 and parts[0] == 'ON':
                    order_ref = parts[1]
            elif tag == 'LIN' and len(el) > 3:
                current_line = {'code': el[3].split(':')[0],
                                'qty': None}
                lines.append(current_line)
            elif tag == 'QTY' and current_line is not None and len(el) > 1:
                parts = el[1].split(':')
                if len(parts) > 1:
                    try:
                        current_line['qty'] = float(parts[1])
                    except ValueError:
                        pass
        for item in lines:
            if item['qty'] is not None:
                line_qty[item['code']] = item['qty']
        # Resolve product codes to order lines later in the caller
        return order_ref, bgm_code, line_qty
