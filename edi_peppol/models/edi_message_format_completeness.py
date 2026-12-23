# -*- coding: utf-8 -*-
"""Peppol BIS 3 — the transactions that were missing on the outbound side.

Verified against the Peppol BIS 3 (November 2025) syntax trees:

| Transaction                    | URN (CustomizationID)                                   | ProfileID                                  | Root element        |
|--------------------------------|---------------------------------------------------------|--------------------------------------------|---------------------|
| Order Response Advanced (T116) | urn:fdc:peppol.eu:poacc:trns:order_response_advanced:3 | ...:bis:advanced_ordering:3                | OrderResponse       |
| Order Change (T114)            | ...:trns:order_change:3                                 | ...:bis:advanced_ordering:3                | OrderChange         |
| Order Agreement (T110)         | ...:trns:order_agreement:3                              | ...:bis:order_agreement:3                  | OrderResponse       |
| Order Cancellation (115)       | ...:trns:order_cancellation:3                           | ...:bis:advanced_ordering:3                | OrderCancellation   |
| Catalogue (T19)                | ...:trns:catalogue:3                                    | ...:bis:catalogue_wo_response:3            | Catalogue           |
| Despatch Advice (T16)          | ...:trns:despatch_advice:3                              | ...:bis:despatch_advice:3                  | DespatchAdvice      |
| Punch Out (T77)                | ...:trns:punch_out:3                                    | ...:bis:punch_out:3                        | Catalogue           |

The `ApplicationResponse` family (Invoice Response T111, Message Level
Response T71) is inbound only and lives in
`messages/peppol_completeness.py`.
"""

import base64
import logging
from datetime import datetime
from xml.sax.saxutils import escape

from odoo import _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

PEPPOL_NS = (
    'xmlns="urn:oasis:names:specification:ubl:schema:xsd:{root}-2" '
    'xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:'
    'CommonAggregateComponents-2" '
    'xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:'
    'CommonBasicComponents-2"'
)

BIS = 'urn:fdc:peppol.eu:poacc:bis:'
TRNS = 'urn:fdc:peppol.eu:poacc:trns:'


class EdiMessageFormatCompleteness(models.Model):
    _inherit = 'edi.message.format'

    PACKABLE = {
        TRNS + 'order_response_advanced:3': '_pack_order_response_advanced',
        TRNS + 'order_change:3': '_pack_order_change',
        TRNS + 'order_agreement:3': '_pack_order_agreement',
        TRNS + 'order_cancellation:3': '_pack_order_cancellation',
        TRNS + 'catalogue:3': '_pack_catalogue',
        TRNS + 'despatch_advice:3': '_pack_despatch_advice',
        TRNS + 'punch_out:3': '_pack_punch_out',
    }

    def pack(self, record, edi_session_line):
        method = self.PACKABLE.get(self.name or '')
        if method:
            return getattr(self, method)(record, edi_session_line)
        return super().pack(record, edi_session_line)

    # ── helpers ─────────────────────────────────────────────────────────

    def _xml_doc(self, root, customization_id, profile_id, body):
        return (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<{root} {ns}>\n'
            '  <cbc:CustomizationID>{custom}</cbc:CustomizationID>\n'
            '  <cbc:ProfileID>{profile}</cbc:ProfileID>\n'
            '{body}\n'
            '</{root}>'.format(
                root=root,
                ns=PEPPOL_NS.format(root=root),
                custom=escape(customization_id),
                profile=escape(profile_id),
                body=body))

    def _party(self, tag, partner):
        eas = partner.peppol_eas or (partner.country_id.code and '0184') or ''
        endpoint = (partner.peppol_endpoint or partner.company_registry
                    or partner.vat or '')
        return (
            '  <cac:{tag}><cac:Party>\n'
            '    <cbc:EndpointID schemeID="{eas}">{ep}</cbc:EndpointID>\n'
            '    <cac:PartyIdentification><cbc:ID schemeID="{eas}">{ep}'
            '</cbc:ID></cac:PartyIdentification>\n'
            '    <cac:PartyLegalEntity>'
            '<cbc:RegistrationName>{name}</cbc:RegistrationName>'
            '</cac:PartyLegalEntity>\n'
            '  </cac:Party></cac:{tag}>'.format(
                tag=tag, eas=escape(str(eas)),
                ep=escape(str(endpoint or '')),
                name=escape(partner.name or '')))

    def _lines(self, order):
        out = []
        for idx, line in enumerate(order.order_line, 1):
            out.append(
                '  <cac:OrderLine><cac:LineItem>\n'
                '    <cbc:ID>{idx}</cbc:ID>\n'
                '    <cbc:Quantity unitCode="C62">{qty}</cbc:Quantity>\n'
                '    <cbc:LineExtensionAmount currencyID="{cur}">{amt}'
                '</cbc:LineExtensionAmount>\n'
                '    <cac:Price><cbc:PriceAmount currencyID="{cur}">{pu}'
                '</cbc:PriceAmount></cac:Price>\n'
                '    <cac:Item><cbc:Name>{name}</cbc:Name></cac:Item>\n'
                '  </cac:LineItem></cac:OrderLine>'.format(
                    idx=idx, qty=line.product_qty,
                    cur=escape(order.currency_id.name or 'EUR'),
                    amt=line.price_total, pu=line.price_unit,
                    name=escape((line.product_id.display_name or '')[:200])))
        return '\n'.join(out)

    def _new_message(self, record, name, xml, sender, receiver, line=None):
        msg = self.env['edi.message'].create({
            'name': name,
            'message_format_id': self.id,
            'payload': base64.b64encode(xml.encode('utf-8')),
            'payload_filename': '%s.xml' % name.replace(' ', '_'),
            'mimetype': 'application/xml',
            'consignor': sender.id if sender else False,
            'consignee': receiver.id if receiver else False,
            'sender': sender.id if sender else False,
            'receiver': receiver.id if receiver else False,
            'res_model': record._name if record else False,
            'res_id': record.id if record else False,
        })
        if line:
            line.message_id = msg
        return msg

    # ── Order Response Advanced (T116) ──────────────────────────────────

    def _pack_order_response_advanced(self, order, line=None):
        """OrderResponse with a line status per order line.

        `order_response_code`: AP (accepted), CA (accepted with change),
        RE (rejected), AB (acknowledged). Line status per line is taken
        from `purchase.order.line.edi_state`.
        """
        codes = {'pending': 'AB', 'accepted': 'AC', 'changed': 'CA',
                 'rejected': 'RE'}
        overall = 'AP'
        lines = []
        for idx, oline in enumerate(order.order_line, 1):
            code = codes.get(oline.edi_state or 'pending', 'AB')
            if code in ('CA', 'RE'):
                overall = code if code == 'RE' else overall
            lines.append(
                '  <cac:OrderLine><cac:LineItem>\n'
                '    <cbc:ID>{idx}</cbc:ID>\n'
                '    <cbc:LineStatusCode>{code}</cbc:LineStatusCode>\n'
                '    <cbc:Quantity unitCode="C62">{qty}</cbc:Quantity>\n'
                '    <cac:Price><cbc:PriceAmount currencyID="{cur}">{pu}'
                '</cbc:PriceAmount></cac:Price>\n'
                '    <cac:Item><cbc:Name>{name}</cbc:Name></cac:Item>\n'
                '  </cac:LineItem></cac:OrderLine>'.format(
                    idx=idx, code=code, qty=oline.product_qty,
                    cur=escape(order.currency_id.name or 'EUR'),
                    pu=oline.price_unit,
                    name=escape((oline.product_id.display_name or '')[:200])))
        body = (
            '  <cbc:ID>{id}</cbc:ID>\n'
            '  <cbc:IssueDate>{date}</cbc:IssueDate>\n'
            '  <cbc:IssueTime>{time}</cbc:IssueTime>\n'
            '  <cbc:OrderResponseCode>{code}</cbc:OrderResponseCode>\n'
            '  <cbc:DocumentCurrencyCode>{cur}</cbc:DocumentCurrencyCode>\n'
            '  <cac:OrderReference><cbc:ID>{ref}</cbc:ID></cac:OrderReference>\n'
            '{seller}\n{buyer}\n{lines}'.format(
                id=escape(order.name or ''),
                date=datetime.now().strftime('%Y-%m-%d'),
                time=datetime.now().strftime('%H:%M:%S'),
                code=overall,
                cur=escape(order.currency_id.name or 'EUR'),
                ref=escape(order.partner_ref or order.name or ''),
                seller=self._party('SellerSupplierParty', order.partner_id),
                buyer=self._party('BuyerCustomerParty', order.company_id.partner_id),
                lines='\n'.join(lines)))
        xml = self._xml_doc(
            'OrderResponse', TRNS + 'order_response_advanced:3',
            BIS + 'advanced_ordering:3', body)
        return self._new_message(
            order, 'OrderResponseAdvanced %s' % order.name, xml,
            order.partner_id, order.company_id.partner_id, line)

    # ── Order Change (T114) ────────────────────────────────────────────

    def _pack_order_change(self, order, line=None):
        body = (
            '  <cbc:ID>{id}</cbc:ID>\n'
            '  <cbc:IssueDate>{date}</cbc:IssueDate>\n'
            '  <cbc:SequenceNumberID>{seq}</cbc:SequenceNumberID>\n'
            '  <cbc:DocumentCurrencyCode>{cur}</cbc:DocumentCurrencyCode>\n'
            '{buyer}\n{seller}\n{lines}'.format(
                id=escape(order.name or ''),
                date=datetime.now().strftime('%Y-%m-%d'),
                seq=(order.edi_change_sequence or 1),
                cur=escape(order.currency_id.name or 'EUR'),
                buyer=self._party('BuyerCustomerParty', order.company_id.partner_id),
                seller=self._party('SellerSupplierParty', order.partner_id),
                lines=self._lines(order)))
        xml = self._xml_doc(
            'OrderChange', TRNS + 'order_change:3',
            BIS + 'advanced_ordering:3', body)
        return self._new_message(
            order, 'OrderChange %s' % order.name, xml,
            order.company_id.partner_id, order.partner_id, line)

    # ── Order Agreement (T110) ─────────────────────────────────────────

    def _pack_order_agreement(self, order, line=None):
        body = (
            '  <cbc:ID>{id}</cbc:ID>\n'
            '  <cbc:IssueDate>{date}</cbc:IssueDate>\n'
            '  <cbc:DocumentCurrencyCode>{cur}</cbc:DocumentCurrencyCode>\n'
            '  <cac:OrderReference><cbc:ID>{ref}</cbc:ID></cac:OrderReference>\n'
            '{seller}\n{buyer}\n{lines}'.format(
                id=escape(order.name or ''),
                date=datetime.now().strftime('%Y-%m-%d'),
                cur=escape(order.currency_id.name or 'EUR'),
                ref=escape(order.partner_ref or order.name or ''),
                seller=self._party('SellerSupplierParty', order.partner_id),
                buyer=self._party('BuyerCustomerParty', order.company_id.partner_id),
                lines=self._lines(order)))
        xml = self._xml_doc(
            'OrderResponse', TRNS + 'order_agreement:3',
            BIS + 'order_agreement:3', body)
        return self._new_message(
            order, 'OrderAgreement %s' % order.name, xml,
            order.partner_id, order.company_id.partner_id, line)

    # ── Order Cancellation (T115) ──────────────────────────────────────

    def _pack_order_cancellation(self, order, line=None):
        body = (
            '  <cbc:ID>{id}</cbc:ID>\n'
            '  <cbc:IssueDate>{date}</cbc:IssueDate>\n'
            '  <cac:OrderReference><cbc:ID>{ref}</cbc:ID></cac:OrderReference>\n'
            '{buyer}\n{seller}'.format(
                id=escape('%s-cancel' % (order.name or '')),
                date=datetime.now().strftime('%Y-%m-%d'),
                ref=escape(order.partner_ref or order.name or ''),
                buyer=self._party('BuyerCustomerParty', order.company_id.partner_id),
                seller=self._party('SellerSupplierParty', order.partner_id)))
        xml = self._xml_doc(
            'OrderCancellation', TRNS + 'order_cancellation:3',
            BIS + 'advanced_ordering:3', body)
        return self._new_message(
            order, 'OrderCancellation %s' % order.name, xml,
            order.company_id.partner_id, order.partner_id, line)

    # ── Catalogue (T19) — out ──────────────────────────────────────────

    def _pack_catalogue(self, products, line=None, partner=None):
        products = products or self.env['product.product']
        company = self.env.company
        partner = partner or company.partner_id
        rows = []
        for idx, product in enumerate(products, 1):
            rows.append(
                '  <cac:CatalogueLine>\n'
                '    <cbc:ID>{idx}</cbc:ID>\n'
                '    <cbc:ActionCode>Insert</cbc:ActionCode>\n'
                '    <cac:Item><cbc:Name>{name}</cbc:Name>\n'
                '      <cac:SellersItemIdentification><cbc:ID>{code}'
                '</cbc:ID></cac:SellersItemIdentification>\n'
                '    </cac:Item>\n'
                '    <cac:RequiredItemLocationQuantity>'
                '<cac:Price><cbc:PriceAmount currencyID="{cur}">{price}'
                '</cbc:PriceAmount></cac:Price>'
                '</cac:RequiredItemLocationQuantity>\n'
                '  </cac:CatalogueLine>'.format(
                    idx=idx,
                    name=escape((product.display_name or '')[:200]),
                    code=escape(product.default_code or str(product.id)),
                    cur=escape(company.currency_id.name or 'EUR'),
                    price=product.list_price))
        body = (
            '  <cbc:ID>{id}</cbc:ID>\n'
            '  <cbc:IssueDate>{date}</cbc:IssueDate>\n'
            '{provider}\n{receiver}\n{rows}'.format(
                id='CAT-%s' % datetime.now().strftime('%Y%m%d%H%M%S'),
                date=datetime.now().strftime('%Y-%m-%d'),
                provider=self._party('ProviderParty', company.partner_id),
                receiver=self._party('ReceiverParty', partner),
                rows='\n'.join(rows)))
        xml = self._xml_doc(
            'Catalogue', TRNS + 'catalogue:3',
            BIS + 'catalogue_wo_response:3', body)
        return self._new_message(
            None, 'Catalogue %s' % datetime.now().strftime('%Y%m%d%H%M%S'),
            xml, company.partner_id, partner, line)

    # ── Despatch Advice (T16) — out ────────────────────────────────────

    def _pack_despatch_advice(self, picking, line=None):
        rows = []
        for idx, move in enumerate(picking.move_ids, 1):
            rows.append(
                '  <cac:DespatchLine>\n'
                '    <cbc:ID>{idx}</cbc:ID>\n'
                '    <cbc:DeliveredQuantity unitCode="C62">{qty}'
                '</cbc:DeliveredQuantity>\n'
                '    <cac:OrderLineReference><cbc:LineID>{ref}</cbc:LineID>'
                '</cac:OrderLineReference>\n'
                '    <cac:Item><cbc:Name>{name}</cbc:Name></cac:Item>\n'
                '  </cac:DespatchLine>'.format(
                    idx=idx, qty=move.product_uom_qty,
                    ref=idx,
                    name=escape((move.product_id.display_name or '')[:200])))
        body = (
            '  <cbc:ID>{id}</cbc:ID>\n'
            '  <cbc:IssueDate>{date}</cbc:IssueDate>\n'
            '  <cbc:DocumentCurrencyCode>{cur}</cbc:DocumentCurrencyCode>\n'
            '{supplier}\n{customer}\n'
            '  <cac:Shipment><cbc:ID>{ship}</cbc:ID></cac:Shipment>\n'
            '{rows}'.format(
                id=escape(picking.name or ''),
                date=datetime.now().strftime('%Y-%m-%d'),
                cur=escape(picking.company_id.currency_id.name or 'EUR'),
                supplier=self._party('DespatchSupplierParty',
                                     picking.company_id.partner_id),
                customer=self._party('DeliveryCustomerParty',
                                     picking.partner_id),
                ship=escape(picking.name or ''),
                rows='\n'.join(rows)))
        xml = self._xml_doc(
            'DespatchAdvice', TRNS + 'despatch_advice:3',
            BIS + 'despatch_advice:3', body)
        return self._new_message(
            picking, 'DespatchAdvice %s' % picking.name, xml,
            picking.company_id.partner_id, picking.partner_id, line)

    # ── Punch Out (T77) — request out ──────────────────────────────────

    def _pack_punch_out(self, partner, line=None, cart_id=None):
        """A Punch Out request is a `Catalogue` document (T77) sent to the
        supplier's shop before the buyer's cart is filled."""
        company = self.env.company
        body = (
            '  <cbc:ID>{id}</cbc:ID>\n'
            '  <cbc:IssueDate>{date}</cbc:IssueDate>\n'
            '  <cbc:ActionCode>true</cbc:ActionCode>\n'
            '{provider}\n{receiver}'.format(
                id=escape(cart_id or 'PUNCHOUT-%s'
                          % datetime.now().strftime('%Y%m%d%H%M%S')),
                date=datetime.now().strftime('%Y-%m-%d'),
                provider=self._party('ProviderParty', partner),
                receiver=self._party('ReceiverParty', company.partner_id)))
        xml = self._xml_doc(
            'Catalogue', TRNS + 'punch_out:3', BIS + 'punch_out:3', body)
        return self._new_message(
            partner, 'PunchOut %s' % (partner.name or ''), xml,
            company.partner_id, partner, line)
