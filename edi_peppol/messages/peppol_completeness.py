# -*- coding: utf-8 -*-
"""Peppol BIS 3 — inbound side of the transactions that were missing.

| Transaction                  | URN                                                 | Root element          |
|------------------------------|-----------------------------------------------------|-----------------------|
| Order Response Advanced T116 | urn:fdc:peppol.eu:poacc:trns:order_response_advanced:3 | OrderResponse     |
| Order Change T114            | ...:trns:order_change:3                             | OrderChange           |
| Order Agreement T110         | ...:trns:order_agreement:3                          | OrderResponse         |
| Order Cancellation T115      | ...:trns:order_cancellation:3                       | OrderCancellation     |
| Invoice Response T111        | ...:trns:invoice_response:3                         | ApplicationResponse   |
| Message Level Response T71   | ...:trns:mlr:3                                      | ApplicationResponse   |
| Catalogue Response T58       | ...:trns:catalogue_response:3                       | ApplicationResponse   |

Invoice Response and Message Level Response are *responses about* a document
we already sent: they attach an `edi.envelope.event` to the envelope that
carries the referenced invoice (`invoice_response_accepted` /
`invoice_response_rejected` / `invoice_response_paid`, or
`recipient_acknowledged` / `recipient_rejected` for MLR). The event kind is
normalised; the provider code is kept verbatim in `event.raw` (D3).
"""

import logging

from odoo import _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

TRNS = 'urn:fdc:peppol.eu:poacc:trns:'

# Peppol order response code (UNCL4343 subset) → purchase.order.line.edi_state
LINE_CODE_TO_STATE = {
    'AB': 'pending',   # acknowledged
    'AC': 'accepted',
    'CA': 'changed',
    'RE': 'rejected',
}

# Invoice Response code (UNCL4343 subset) → event kind
INVOICE_RESPONSE_KIND = {
    'AB': 'invoice_response_accepted',
    'AP': 'invoice_response_accepted',
    'CA': 'invoice_response_accepted',
    'UQ': 'invoice_response_accepted',
    'IP': 'invoice_response_accepted',
    'RE': 'invoice_response_rejected',
    'PD': 'invoice_response_paid',
}

# Message Level Response code (UNCL4343 subset) → event kind
MLR_KIND = {
    'AB': 'recipient_acknowledged',
    'AP': 'recipient_acknowledged',
    'CA': 'recipient_acknowledged',
    'IP': 'confirmed_pending',
    'UQ': 'confirmed_pending',
    'RE': 'recipient_rejected',
    'PD': 'payment_received',
}


class EdiMessagePeppolCompleteness(models.Model):
    _inherit = 'edi.message'

    def _process_peppol_message(self, payload):
        name = self.message_format_id.name or ''
        if name == TRNS + 'order_response_advanced:3':
            return self._process_order_response_advanced(payload)
        if name == TRNS + 'order_change:3':
            return self._process_order_change(payload)
        if name == TRNS + 'order_agreement:3':
            return self._process_order_agreement(payload)
        if name == TRNS + 'order_cancellation:3':
            return self._process_order_cancellation(payload)
        if name == TRNS + 'invoice_response:3':
            return self._process_invoice_response(payload)
        if name == TRNS + 'mlr:3':
            return self._process_mlr(payload)
        if name == TRNS + 'catalogue_response:3':
            return self._process_catalogue_response(payload)
        return super()._process_peppol_message(payload)

    # ── helpers ─────────────────────────────────────────────────────────

    def _find_order(self, payload):
        """Order reference is OrderReference/ID or the top level ID."""
        ref = (payload.get('OrderReference') or {}).get('ID')
        if not ref:
            ref = payload.get('ID')
        if not ref:
            return self.env['purchase.order']
        order = self.env['purchase.order'].search(
            [('peppol_order_reference', '=', ref)], limit=1)
        if order:
            return order
        return self.env['purchase.order'].search(
            ['|', ('name', '=', ref), ('partner_ref', '=', ref)], limit=1)

    def _link_order(self, order, response_code=None):
        self.write({
            'res_model': 'purchase.order',
            'res_id': order.id,
        })
        if response_code:
            order.peppol_response_code = response_code
        return order

    def _apply_line_status(self, order, payload):
        """Set edi_state per order line from LineStatusCode."""
        line_items = (payload.get('OrderLine')
                      or payload.get('OrderLineReference') or [])
        if isinstance(line_items, dict):
            line_items = [line_items]
        states = []
        for item in line_items:
            line_item = item.get('LineItem') or item
            code = line_item.get('LineStatusCode')
            state = LINE_CODE_TO_STATE.get(code)
            if state:
                states.append(state)
        if states and order.order_line:
            for idx, order_line in enumerate(order.order_line):
                if idx < len(states):
                    order_line.edi_state = states[idx]

    # ── order responses ────────────────────────────────────────────────

    def _process_order_response_advanced(self, payload):
        order = self._find_order(payload)
        if not order:
            raise UserError(
                _("No order found for the Order Response Advanced reference."))
        self._link_order(order, payload.get('OrderResponseCode'))
        self._apply_line_status(order, payload)
        return order

    def _process_order_response(self, payload):
        """Simple Order Response (T76) — same shape as the advanced one."""
        order = self._find_order(payload)
        if not order:
            raise UserError(
                _("No order found for the Order Response reference."))
        self._link_order(order, payload.get('OrderResponseCode'))
        return order

    def _process_order_change(self, payload):
        order = self._find_order(payload)
        if not order:
            raise UserError(
                _("No order found for the Order Change reference."))
        self._link_order(order)
        if payload.get('SequenceNumberID'):
            order.edi_change_sequence = int(
                payload.get('SequenceNumberID') or 1)
        self._apply_line_status(order, payload)
        return order

    def _process_order_agreement(self, payload):
        order = self._find_order(payload)
        if not order:
            raise UserError(
                _("No order found for the Order Agreement reference."))
        self._link_order(order, 'AP')
        self._apply_line_status(order, payload)
        return order

    def _process_order_cancellation(self, payload):
        order = self._find_order(payload)
        if not order:
            raise UserError(
                _("No order found for the Order Cancellation reference."))
        self._link_order(order, 'RE')
        order.order_line.write({'edi_state': 'rejected'})
        return order

    # ── responses about documents we sent ──────────────────────────────

    @api.model
    def _as_list(self, value):
        if not value:
            return []
        return value if isinstance(value, list) else [value]

    def _invoice_reference(self, payload):
        """The invoice identifier a response refers to."""
        for resp in self._as_list(payload.get('DocumentResponse')):
            for ref in self._as_list(resp.get('DocumentReference')):
                if ref.get('ID'):
                    return ref['ID']
        return payload.get('ID')

    def _response_code(self, payload):
        for resp in self._as_list(payload.get('DocumentResponse')):
            code = (resp.get('Response') or {}).get('ResponseCode')
            if code:
                return code
        return None

    def _record_response_event(self, kind_map, payload):
        code = self._response_code(payload)
        kind = kind_map.get(code or '', 'unknown')
        ref = self._invoice_reference(payload)
        envelope = self.env['edi.envelope']
        if ref:
            moves = self.env['account.move'].search(
                [('name', '=', ref)], limit=1)
            if moves:
                envelope = self.env['edi.envelope'].search([
                    ('res_model', '=', 'account.move'),
                    ('res_id', '=', moves.id),
                ], order='id desc', limit=1)
                self.write({'res_model': 'account.move',
                            'res_id': moves.id})
        if not envelope and self.envelope_id:
            envelope = self.envelope_id
        if envelope:
            envelope._add_event(
                kind, 'receipt',
                raw={'response_code': code, 'invoice_reference': ref,
                     'message': self.name},
                error_text=None if kind not in (
                    'invoice_response_rejected', 'recipient_rejected')
                else 'response code %s' % code)
        else:
            _logger.info(
                "Response %s (%s) for %s had no envelope to record on",
                self.name, kind, ref)
        return envelope

    def _process_invoice_response(self, payload):
        return self._record_response_event(INVOICE_RESPONSE_KIND, payload)

    def _process_mlr(self, payload):
        return self._record_response_event(MLR_KIND, payload)

    def _process_catalogue_response(self, payload):
        """Catalogue Response (T58) — record on the envelope, link nothing
        else. The catalogue itself is a `product.catalogue.peppol`."""
        code = self._response_code(payload)
        envelope = self.envelope_id
        if envelope:
            envelope._add_event(
                'recipient_acknowledged' if code in ('AP', 'AB', 'CA')
                else 'recipient_rejected' if code == 'RE'
                else 'unknown', 'receipt',
                raw={'response_code': code, 'message': self.name})
        return envelope
