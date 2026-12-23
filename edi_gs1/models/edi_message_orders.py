# -*- coding: utf-8 -*-
"""EDIFACT ORDERS (GS1/EANCOM) — incoming order → draft purchase.order.

Same pattern as the INVOIC parser in `edi_message.py`: a segment-handler
registry per segment tag, one `_parse_*_data` method, one `_create_*`.
"""

import base64
import logging
from datetime import datetime

from odoo import _, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)


class EdiMessageOrders(models.Model):
    _inherit = 'edi.message'

    # ── ORDERS parsing ──────────────────────────────────────────────────

    def _process_orders(self):
        """Process an incoming ORDERS message and create a draft PO."""
        self.ensure_one()
        _logger.info("Processing ORDERS message: %s", self.name)
        order_data = self._parse_orders_data()
        order = self._create_purchase_order(order_data)
        _logger.info("Created purchase order: %s", order.name)
        return order

    def _parse_orders_data(self):
        """Parse the ORDERS payload into a dict."""
        content = base64.b64decode(self.payload).decode('utf-8')
        order_data = {
            'document_number': '',
            'date': None,
            'partner': None,
            'currency': None,
            'references': {},
            'line_items': [],
        }
        current_line = None

        handlers = {
            'BGM': self._orders_handle_bgm,
            'DTM': self._orders_handle_dtm,
            'NAD': self._orders_handle_nad,
            'CUX': self._orders_handle_cux,
            'LIN': self._orders_handle_lin,
            'IMD': self._orders_handle_imd,
            'QTY': self._orders_handle_qty,
            'PRI': self._orders_handle_pri,
            'RFF': self._orders_handle_rff,
        }

        for line in content.split('\n'):
            line = line.strip().rstrip("'").strip()
            if not line:
                continue
            elements = line.split('+')
            tag = elements[0][:3]
            handler = handlers.get(tag)
            if handler:
                current_line = handler(elements, order_data, current_line)

        if current_line:
            order_data['line_items'].append(current_line)
        return order_data

    def _orders_handle_bgm(self, elements, order_data, current_line):
        """BGM+220+ORDER123+9"""
        if len(elements) > 2:
            order_data['document_number'] = elements[2]
        return current_line

    def _orders_handle_dtm(self, elements, order_data, current_line):
        """DTM+137:20260115:102 (order date)"""
        if len(elements) > 1:
            parts = elements[1].split(':')
            if len(parts) > 1 and parts[0] == '137':
                date_str = parts[1]
                if len(date_str) == 8:
                    try:
                        order_data['date'] = datetime.strptime(
                            date_str, '%Y%m%d').date()
                    except ValueError:
                        _logger.warning("Invalid ORDERS date: %s", date_str)
        return current_line

    def _orders_handle_nad(self, elements, order_data, current_line):
        """NAD+BY+<edi_code>::9 (buyer) — the partner we order from.

        The supplier (SU) is our own company and is not needed; the
        buyer in a purchase order context is the seller we send it to.
        """
        if len(elements) > 2 and elements[1] in ('BY', 'SE'):
            edi_code = elements[2].split(':')[0] if elements[2] else False
            if edi_code:
                partner = self.env['res.partner'].search(
                    [('edi_code', '=', edi_code)], limit=1)
                if not partner:
                    raise UserError(
                        _("No partner with EDI code %s for ORDERS %s. "
                          "Create the partner first.")
                        % (edi_code, self.name))
                order_data['partner'] = partner
        return current_line

    def _orders_handle_cux(self, elements, order_data, current_line):
        """CUX+2:EUR:4"""
        if len(elements) > 1:
            parts = elements[1].split(':')
            if len(parts) > 1:
                currency = self.env['res.currency'].search(
                    [('name', '=', parts[1])], limit=1)
                if currency:
                    order_data['currency'] = currency
        return current_line

    def _orders_handle_lin(self, elements, order_data, current_line):
        """LIN+5++<product>:SA"""
        if current_line:
            order_data['line_items'].append(current_line)
        current_line = {
            'product_code': '',
            'description': '',
            'quantity': 1.0,
            'price': 0.0,
        }
        if len(elements) > 3 and elements[3]:
            current_line['product_code'] = elements[3].split(':')[0]
        return current_line

    def _orders_handle_imd(self, elements, order_data, current_line):
        """IMD+A++:::<description>"""
        if current_line and len(elements) > 3:
            desc = elements[3].split(':')
            if len(desc) > 3:
                current_line['description'] = desc[3]
        return current_line

    def _orders_handle_qty(self, elements, order_data, current_line):
        """QTY+21:10:EA"""
        if current_line and len(elements) > 1:
            parts = elements[1].split(':')
            if len(parts) > 1:
                try:
                    current_line['quantity'] = float(parts[1])
                except ValueError:
                    _logger.warning("Invalid ORDERS quantity: %s", parts[1])
        return current_line

    def _orders_handle_pri(self, elements, order_data, current_line):
        """PRI+AAA:25.00:::1:EA"""
        if current_line and len(elements) > 1:
            parts = elements[1].split(':')
            if len(parts) > 1:
                try:
                    current_line['price'] = float(parts[1])
                except ValueError:
                    _logger.warning("Invalid ORDERS price: %s", parts[1])
        return current_line

    def _orders_handle_rff(self, elements, order_data, current_line):
        """RFF+ON:<order ref> / RFF+CT:<contract ref>"""
        if len(elements) > 1:
            parts = elements[1].split(':')
            if len(parts) > 1:
                order_data['references'][parts[0]] = parts[1]
        return current_line

    # ── purchase.order creation ─────────────────────────────────────────

    def _create_purchase_order(self, order_data):
        """Create a draft purchase.order from parsed ORDERS data."""
        partner = order_data.get('partner')
        if not partner:
            raise UserError(
                _("No buyer (NAD+BY with a known edi_code) in ORDERS %s.")
                % self.name)

        currency = order_data.get('currency') or self.env.company.currency_id
        order_vals = {
            'partner_id': partner.id,
            'date_order': (datetime.combine(order_data['date'],
                                            datetime.min.time())
                           if order_data.get('date') else fields.Datetime.now()),
            'currency_id': currency.id,
            'order_line': [],
        }
        if order_data.get('document_number'):
            order_vals['partner_ref'] = order_data['document_number']

        for line in order_data['line_items']:
            if line['quantity'] <= 0:
                continue
            product = self._orders_find_or_create_product(line)
            order_vals['order_line'].append((0, 0, {
                'product_id': product.id if product else False,
                'name': line['description'] or 'EDI Order Line',
                'product_qty': line['quantity'],
                'price_unit': line['price'],
            }))

        if not order_vals['order_line']:
            raise UserError(
                _("No valid order lines in ORDERS %s.") % self.name)

        order = self.env['purchase.order'].create(order_vals)
        self.write({'res_model': 'purchase.order', 'res_id': order.id})
        return order

    def _orders_find_or_create_product(self, line):
        """Match by default_code, otherwise create a purchase product."""
        code = line.get('product_code')
        if not code:
            return None
        product = self.env['product.product'].search(
            [('default_code', '=', code)], limit=1)
        if product:
            return product
        return self.env['product.product'].create({
            'name': line.get('description') or f'EDI Product {code}',
            'default_code': code,
            'type': 'consu',
            'purchase_ok': True,
        })
