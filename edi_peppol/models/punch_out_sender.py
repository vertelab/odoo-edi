# -*- coding: utf-8 -*-
"""Punch Out — the seller half (11.21.0).

The buyer half (receiving a Punch Out request and returning a cart) lives
in `messages/punch_out_3.py` + `/punchout/return`. This module adds the
other half: a shop that *receives* a Punch Out request at `/punchout/start`,
redirects the buyer into its webshop, and posts the buyer's cart back as a
BIS 18 Punch Out response to the buyer's `/punchout/return`.

The response is the inverse of `_unpack_punch_out`: the same field names
the receiver reads (`ProviderParty`, `ReceiverParty`, `CatalogueLine`,
`RequiredItemLocationQuantity`, `ValidityPeriod`) are what we write.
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

TRNS = 'urn:fdc:peppol.eu:poacc:trns:'
BIS = 'urn:fdc:peppol.eu:poacc:bis:'
PUNCH_OUT_URN = TRNS + 'punch_out:3'
PUNCH_OUT_PROFILE = BIS + 'punch_out:3'


class PunchOutSender(models.AbstractModel):
    """Serialize a cart to a BIS 18 Punch Out response and post it back."""

    _name = 'peppol.punchout.sender'
    _description = 'Peppol Punch Out — seller side'

    # ── the request: what the buyer sends us at /punchout/start ────────

    def parse_start_request(self, payload):
        """Read the buyer's Punch Out request (a `Catalogue` document).

        Returns `{buyer_eas, buyer_endpoint, buyer_name, cart_id, return_url}`.
        The buyer is the `ReceiverParty` of the request (they receive our
        response); the `ProviderParty` is us.
        """
        from odoo.tools.safe_eval import safe_eval  # noqa: F401
        data = payload if isinstance(payload, dict) else {}
        receiver = data.get('ReceiverParty') or {}
        ident = receiver.get('PartyIdentification') or {}
        legal = receiver.get('PartyLegalEntity') or {}
        return {
            'buyer_eas': ident.get('peppol_eas'),
            'buyer_endpoint': ident.get('peppol_endpoint'),
            'buyer_name': legal.get('name') or '',
            'cart_id': data.get('ID'),
            'return_url': data.get('ReturnURL') or data.get('return_url'),
        }

    def _parse_start_xml(self, xml):
        """Parse a Punch Out request XML into the same dict as
        `parse_start_request` — the controller posts XML, not a dict."""
        import xml.etree.ElementTree as ET
        try:
            root = ET.fromstring(xml)
        except ET.ParseError:
            return {}
        # match on local name — the request may use any prefix
        def _find(parent, local):
            for el in parent.iter():
                if el.tag.rsplit('}', 1)[-1] == local:
                    return el
            return None
        receiver = _find(root, 'ReceiverParty')
        eas = ep = name = None
        if receiver is not None:
            ident = _find(receiver, 'PartyIdentification')
            ident = _find(ident, 'ID') if ident is not None else None
            if ident is not None:
                eas = ident.get('schemeID')
                ep = (ident.text or '').strip()
            legal = _find(receiver, 'RegistrationName')
            if legal is not None:
                name = (legal.text or '').strip()
        cid = _find(root, 'ID')
        return {
            'buyer_eas': eas,
            'buyer_endpoint': ep,
            'buyer_name': name or '',
            'cart_id': (cid.text or '').strip() if cid is not None else None,
            'return_url': None,
        }

    # ── the response: cart -> BIS 18 Punch Out response ───────────────

    def build_response_xml(self, partner, lines, cart_id=None,
                           validity_end=None, currency=None):
        """Serialize a cart to a BIS 18 Punch Out response (`Catalogue`).

        `lines` is a list of dicts with `name`, `quantity`, `price`,
        `product_code` (optional). The buyer reads `CatalogueLine` with
        `RequiredItemLocationQuantity/Price/PriceAmount` and `BaseQuantity`,
        so those are what we write.
        """
        company = self.env.company
        currency = currency or company.currency_id.name or 'SEK'
        now = datetime.now()
        body = [
            '  <cbc:ID>%s</cbc:ID>' % escape(cart_id or
                                             'PUNCHOUT-%s' % now.strftime('%Y%m%d%H%M%S')),
            '  <cbc:IssueDate>%s</cbc:IssueDate>' % now.strftime('%Y-%m-%d'),
            '  <cbc:ActionCode>true</cbc:ActionCode>',
        ]
        if validity_end:
            body.append(
                '  <cac:ValidityPeriod><cbc:EndDate>%s</cbc:EndDate>'
                '</cac:ValidityPeriod>' % escape(str(validity_end)))
        body.append(self._party('ProviderParty', partner))
        body.append(self._party('ReceiverParty', company.partner_id))
        for line in lines or []:
            body.append(self._catalogue_line(line, currency))
        xml = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<Catalogue %s>\n'
            '  <cbc:CustomizationID>%s</cbc:CustomizationID>\n'
            '  <cbc:ProfileID>%s</cbc:ProfileID>\n'
            '%s\n'
            '</Catalogue>' % (
                PEPPOL_NS.format(root='Catalogue'),
                escape(PUNCH_OUT_URN), escape(PUNCH_OUT_PROFILE),
                '\n'.join(body)))
        return xml

    def _party(self, tag, partner):
        eas = partner.peppol_eas or (partner.country_id.code and '0184') or ''
        endpoint = (partner.peppol_endpoint or partner.company_registry
                    or partner.vat or '')
        return (
            '  <cac:%(tag)s><cac:Party>\n'
            '    <cbc:EndpointID schemeID="%(eas)s">%(ep)s</cbc:EndpointID>\n'
            '    <cac:PartyIdentification><cbc:ID schemeID="%(eas)s">%(ep)s'
            '</cbc:ID></cac:PartyIdentification>\n'
            '    <cac:PartyLegalEntity>'
            '<cbc:RegistrationName>%(name)s</cbc:RegistrationName>'
            '</cac:PartyLegalEntity>\n'
            '  </cac:Party></cac:%(tag)s>' % {
                'tag': tag, 'eas': escape(str(eas)),
                'ep': escape(str(endpoint or '')),
                'name': escape(partner.name or '')})

    def _catalogue_line(self, line, currency):
        qty = line.get('quantity') or 1
        price = line.get('price') or 0
        code = line.get('product_code') or line.get('name') or ''
        return (
            '  <cac:CatalogueLine>\n'
            '    <cbc:ID>%(code)s</cbc:ID>\n'
            '    <cbc:Quantity unitCode="C62">%(qty)s</cbc:Quantity>\n'
            '    <cac:RequiredItemLocationQuantity>\n'
            '      <cac:Price><cbc:PriceAmount currencyID="%(cur)s">%(price)s'
            '</cbc:PriceAmount><cbc:BaseQuantity unitCode="C62">%(qty)s'
            '</cbc:BaseQuantity></cac:Price>\n'
            '    </cac:RequiredItemLocationQuantity>\n'
            '    <cac:Item><cbc:Name>%(name)s</cbc:Name></cac:Item>\n'
            '  </cac:CatalogueLine>' % {
                'code': escape(str(code)),
                'qty': escape(str(qty)),
                'price': escape(str(price)),
                'cur': escape(currency),
                'name': escape(line.get('name') or '')})

    # ── post the cart back to the buyer's /punchout/return ───────────

    def post_response(self, partner, xml, return_url=None):
        """base64-encode and POST the response to the buyer's return URL.

        The receiver reads the field `return_object_base64` (the name is
        the specification's, and the controller strips line breaks — so we
        send it without them).
        """
        import requests
        url = return_url or partner.punchout_return_url
        if not url:
            raise UserError(_(
                "The buyer %s has no Punch Out return URL.",
                partner.name or partner.id))
        payload = base64.b64encode(xml.encode('utf-8')).decode('ascii')
        response = requests.post(url, data={
            'return_object_base64': payload.replace('\r\n', '').replace('\n', ''),
        }, timeout=30)
        response.raise_for_status()
        return response

    # ── the cart of an Odoo webshop sale order ───────────────────────

    def cart_from_sale_order(self, order):
        """The `lines` dicts for `build_response_xml` from a sale.order."""
        lines = []
        order_lines = order.order_line
        if hasattr(order_lines, 'filtered'):
            order_lines = order_lines.filtered(lambda l: not l.display_type)
        else:
            order_lines = [l for l in order_lines if not l.display_type]
        for line in order_lines:
            lines.append({
                'name': line.name or '',
                'quantity': line.product_uom_qty or 1,
                'price': line.price_unit or 0,
                'product_code': line.product_id.default_code or '',
            })
        return lines
