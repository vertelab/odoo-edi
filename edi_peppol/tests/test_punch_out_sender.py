"""Punch Out — the seller half (11.21.0)."""

import base64
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests.common import TransactionCase


class TestPunchOutSender(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context,
                                       tracking_disable=True))
        cls.company = cls.env.company
        cls.company.partner_id.write({
            'peppol_eas': '0192', 'peppol_endpoint': '5566778899'})
        cls.buyer = cls.env['res.partner'].create({
            'name': 'Buyer AB', 'peppol_eas': '0192',
            'peppol_endpoint': '5561234567',
            'punchout_return_url': 'https://buyer.example/punchout/return',
        })
        cls.sender = cls.env['peppol.punchout.sender']

    # ── the response: cart -> BIS 18 Punch Out response ───────────────

    def test_01_build_response_xml(self):
        xml = self.sender.build_response_xml(
            self.buyer,
            [{'name': 'Bult', 'quantity': 5, 'price': 10.0,
              'product_code': 'BULT-1'}],
            cart_id='CART-1')
        self.assertIn('<Catalogue', xml)
        self.assertIn('urn:fdc:peppol.eu:poacc:trns:punch_out:3', xml)
        self.assertIn('urn:fdc:peppol.eu:poacc:bis:punch_out:3', xml)
        self.assertIn('CART-1', xml)
        self.assertIn('ProviderParty', xml)
        self.assertIn('ReceiverParty', xml)
        self.assertIn('CatalogueLine', xml)
        self.assertIn('RequiredItemLocationQuantity', xml)
        self.assertIn('PriceAmount', xml)
        self.assertIn('BULT-1', xml)

    def test_02_response_round_trips_through_the_receiver_parser(self):
        """The response is the inverse of `_unpack_punch_out`: the receiver
        reads the same field names."""
        import xml.etree.ElementTree as ET
        xml = self.sender.build_response_xml(
            self.buyer,
            [{'name': 'Bult', 'quantity': 5, 'price': 10.0,
              'product_code': 'BULT-1'}],
            cart_id='CART-2')
        root = ET.fromstring(xml)
        ns = {'cac': 'urn:oasis:names:specification:ubl:schema:xsd:'
                     'CommonAggregateComponents-2',
              'cbc': 'urn:oasis:names:specification:ubl:schema:xsd:'
                     'CommonBasicComponents-2'}
        self.assertIsNotNone(root.find('cac:ProviderParty', ns))
        self.assertIsNotNone(root.find('cac:ReceiverParty', ns))
        line = root.find('cac:CatalogueLine', ns)
        self.assertIsNotNone(line)
        self.assertIsNotNone(
            line.find('cac:RequiredItemLocationQuantity', ns))
        qty = line.find('cbc:Quantity', ns)
        self.assertEqual(qty.text, '5')

    def test_03_currency_and_validity(self):
        xml = self.sender.build_response_xml(
            self.buyer, [{'name': 'X', 'quantity': 1, 'price': 2}],
            cart_id='CART-3', validity_end='2027-01-01', currency='EUR')
        self.assertIn('currencyID="EUR"', xml)
        self.assertIn('2027-01-01', xml)

    # ── the request: what the buyer sends us at /punchout/start ───────

    def test_04_parse_start_xml(self):
        xml = (
            '<?xml version="1.0"?>'
            '<Catalogue xmlns="urn:oasis:names:specification:ubl:'
            'schema:xsd:Catalogue-2" '
            'xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:'
            'CommonAggregateComponents-2" '
            'xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:'
            'CommonBasicComponents-2">'
            '<cbc:ID>CART-9</cbc:ID>'
            '<cac:ReceiverParty><cac:Party>'
            '<cac:PartyIdentification><cbc:ID schemeID="0192">5561234567'
            '</cbc:ID></cac:PartyIdentification>'
            '<cac:PartyLegalEntity><cbc:RegistrationName>Buyer AB'
            '</cbc:RegistrationName></cac:PartyLegalEntity>'
            '</cac:Party></cac:ReceiverParty></Catalogue>')
        parsed = self.sender._parse_start_xml(xml)
        self.assertEqual(parsed['cart_id'], 'CART-9')
        self.assertEqual(parsed['buyer_eas'], '0192')
        self.assertEqual(parsed['buyer_endpoint'], '5561234567')
        self.assertEqual(parsed['buyer_name'], 'Buyer AB')

    def test_05_parse_start_xml_invalid_returns_empty(self):
        self.assertEqual(self.sender._parse_start_xml('<not-xml'), {})

    # ── post the cart back to the buyer's /punchout/return ───────────

    def test_06_post_response_uses_return_object_base64(self):
        xml = self.sender.build_response_xml(
            self.buyer, [{'name': 'Bult', 'quantity': 5, 'price': 10.0}],
            cart_id='CART-4')
        captured = {}

        class FakeResponse:
            status_code = 200

            def raise_for_status(self):
                return None

        def fake_post(url, data=None, timeout=None):
            captured['url'] = url
            captured['data'] = data
            return FakeResponse()

        with patch('requests.post', side_effect=fake_post):
            self.sender.post_response(self.buyer, xml)
        self.assertEqual(captured['url'],
                         'https://buyer.example/punchout/return')
        self.assertIn('return_object_base64', captured['data'])
        # the controller strips line breaks — we send none
        self.assertNotIn('\n', captured['data']['return_object_base64'])
        decoded = base64.b64decode(
            captured['data']['return_object_base64']).decode('utf-8')
        self.assertIn('<Catalogue', decoded)

    def test_07_post_response_requires_return_url(self):
        buyer = self.env['res.partner'].create({'name': 'No URL'})
        with self.assertRaises(UserError):
            self.sender.post_response(buyer, '<Catalogue/>')

    # ── the cart from a sale.order ───────────────────────────────────

    def test_08_cart_from_sale_order(self):
        product = self.env['product.product'].create({
            'name': 'Bult', 'default_code': 'BULT-1',
            'list_price': 10.0, 'sale_ok': True})

        class FakeLine:
            name = 'Bult'
            product_uom_qty = 5
            price_unit = 10.0
            product_id = product
            display_type = False

        class FakeOrder:
            def __init__(self):
                self.order_line = [FakeLine()]

        lines = self.sender.cart_from_sale_order(FakeOrder())
        self.assertEqual(len(lines), 1)
        self.assertEqual(lines[0]['quantity'], 5)
        self.assertEqual(lines[0]['product_code'], 'BULT-1')
        xml = self.sender.build_response_xml(self.buyer, lines,
                                             cart_id='CART-5')
        self.assertIn('BULT-1', xml)


class TestPeppolCodelist(TransactionCase):
    """10.4 — deviation report: provider surface vs codelist version."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context,
                                       tracking_disable=True))
        cls.codelist = cls.env['peppol.codelist']

    def test_09_load_codelist(self):
        data = self.codelist.load_codelist()
        self.assertEqual(str(data['version']), '9.7')
        self.assertGreater(len(data['entries']), 200)
        self.assertIn('state', next(iter(data['entries'].values())))

    def test_10_load_codelist_wrong_version(self):
        from odoo.exceptions import UserError
        with self.assertRaises(UserError):
            self.codelist.load_codelist(version='99.9')

    def test_11_deviation_report_states(self):
        data = self.codelist.load_codelist()
        entries = data['entries']
        active = [v for v, e in entries.items() if e['state'] == 'active']
        removed = [v for v, e in entries.items() if e['state'] == 'removed']
        deprecated = [v for v, e in entries.items()
                      if e['state'] == 'deprecated']
        provider = active[:5] + removed[:2] + deprecated[:1] + ['urn:unknown']
        report = self.codelist.deviation_report(provider)
        self.assertIn('urn:unknown', report['added'])
        self.assertTrue(report['removed'])
        self.assertEqual(len(report['state_changed']), 3)

    def test_12_provider_surface_reads_transport_fields(self):
        # edi_b2brouter is not in the edi_peppol test registry — the
        # capability fields are read through the transport's field list.
        transport = self.env['edi.transport'].create({
            'name': 'Codelist test'})
        surface = self.codelist.provider_surface(transport)
        self.assertEqual(surface, set())

    def test_13_report_for_transport(self):
        transport = self.env['edi.transport'].create({
            'name': 'Codelist test 2'})
        report = self.codelist.report_for_transport(transport)
        self.assertTrue(report['removed'])
