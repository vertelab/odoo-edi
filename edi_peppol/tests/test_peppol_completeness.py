# -*- coding: utf-8 -*-
"""Peppol BIS 3 completeness: pack/unpack for the transactions that were
missing (2.1–2.9 in gs1-peppol-message-completeness)."""

import base64

from odoo.tests.common import TransactionCase


TRNS = 'urn:fdc:peppol.eu:poacc:trns:'


class TestPeppolCompleteness(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context,
                                       tracking_disable=True))
        cls.company = cls.env.company
        # peppol_eas/peppol_endpoint live on res.partner (account_edi_ubl_cii);
        # res.company inherits them via _inherits, so write on the partner.
        cls.company.partner_id.write({
            'peppol_eas': '0192',
            'peppol_endpoint': '5566778899',
        })
        cls.partner = cls.env['res.partner'].create({
            'name': 'Peppol Supplier AB',
            'peppol_eas': '0192',
            'peppol_endpoint': '5561234567',
        })
        cls.product = cls.env['product.product'].create({
            'name': 'Bult',
            'default_code': 'BULT-1',
            'list_price': 10.0,
            'purchase_ok': True,
            'sale_ok': True,
        })
        cls.order = cls.env['purchase.order'].create({
            'partner_id': cls.partner.id,
            'partner_ref': 'PO-1001',
            'order_line': [(0, 0, {
                'product_id': cls.product.id,
                'product_qty': 5.0,
                'price_unit': 10.0,
                'name': 'Bult',
                'date_planned': '2027-01-01',
            })],
        })
        cls.order.peppol_order_reference = 'PO-1001'

    def _fmt(self, urn):
        fmt = self.env['edi.message.format'].search([('name', '=', urn)],
                                                     limit=1)
        self.assertTrue(fmt, 'format row missing for %s' % urn)
        return fmt

    def _session_line(self, fmt):
        return self.env['edi.session.line'].create({
            'message_format_id': fmt.id,
        })

    def _payload(self, msg_or_payload):
        payload = getattr(msg_or_payload, 'payload', msg_or_payload)
        return base64.b64decode(payload).decode()

    # ── 2.1 Order Response Advanced ───────────────────────────────────

    def test_01_order_response_advanced_pack(self):
        fmt = self._fmt(TRNS + 'order_response_advanced:3')
        msg = fmt.pack(self.order, self._session_line(fmt))
        xml = self._payload(msg)
        self.assertIn(TRNS + 'order_response_advanced:3', xml)
        self.assertIn(':bis:advanced_ordering:3', xml)
        self.assertIn('<OrderResponse', xml)
        self.assertIn('<cbc:OrderResponseCode>', xml)
        self.assertIn('<cbc:LineStatusCode>', xml)

    def test_02_order_response_advanced_unpack(self):
        fmt = self._fmt(TRNS + 'order_response_advanced:3')
        xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<OrderResponse xmlns="urn:oasis:names:specification:ubl:'
            'schema:xsd:OrderResponse-2" '
            'xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:'
            'CommonAggregateComponents-2" '
            'xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:'
            'CommonBasicComponents-2">'
            '<cbc:CustomizationID>' + TRNS +
            'order_response_advanced:3</cbc:CustomizationID>'
            '<cbc:ID>ORESP-1</cbc:ID>'
            '<cbc:OrderResponseCode>CA</cbc:OrderResponseCode>'
            '<cac:OrderReference><cbc:ID>PO-1001</cbc:ID></cac:OrderReference>'
            '<cac:OrderLine><cac:LineItem><cbc:ID>1</cbc:ID>'
            '<cbc:LineStatusCode>CA</cbc:LineStatusCode>'
            '</cac:LineItem></cac:OrderLine>'
            '</OrderResponse>')
        msg = self.env['edi.message'].create({
            'name': 'ORESP', 'message_format_id': fmt.id,
            'payload': base64.b64encode(xml.encode()),
        })
        order = msg.unpack()
        self.assertEqual(order, self.order)
        self.assertEqual(self.order.peppol_response_code, 'CA')
        self.assertEqual(self.order.order_line[0].edi_state, 'changed')

    # ── 2.2 Order Change ──────────────────────────────────────────────

    def test_03_order_change_pack(self):
        fmt = self._fmt(TRNS + 'order_change:3')
        msg = fmt.pack(self.order, self._session_line(fmt))
        xml = self._payload(msg)
        self.assertIn('<OrderChange', xml)
        self.assertIn(TRNS + 'order_change:3', xml)
        self.assertIn(':bis:advanced_ordering:3', xml)
        self.assertIn('<cbc:SequenceNumberID>', xml)

    def test_04_order_change_unpack(self):
        fmt = self._fmt(TRNS + 'order_change:3')
        xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<OrderChange xmlns="urn:oasis:names:specification:ubl:'
            'schema:xsd:OrderChange-2" '
            'xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:'
            'CommonAggregateComponents-2" '
            'xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:'
            'CommonBasicComponents-2">'
            '<cbc:CustomizationID>' + TRNS +
            'order_change:3</cbc:CustomizationID>'
            '<cbc:ID>CHG-1</cbc:ID>'
            '<cbc:SequenceNumberID>7</cbc:SequenceNumberID>'
            '<cac:OrderReference><cbc:ID>PO-1001</cbc:ID></cac:OrderReference>'
            '<cac:OrderLine><cac:LineItem><cbc:ID>1</cbc:ID>'
            '<cbc:LineStatusCode>AC</cbc:LineStatusCode>'
            '</cac:LineItem></cac:OrderLine>'
            '</OrderChange>')
        msg = self.env['edi.message'].create({
            'name': 'CHG', 'message_format_id': fmt.id,
            'payload': base64.b64encode(xml.encode()),
        })
        order = msg.unpack()
        self.assertEqual(order, self.order)
        self.assertEqual(self.order.edi_change_sequence, 7)
        self.assertEqual(self.order.order_line[0].edi_state, 'accepted')

    # ── 2.3 Order Agreement ───────────────────────────────────────────

    def test_05_order_agreement_pack(self):
        fmt = self._fmt(TRNS + 'order_agreement:3')
        msg = fmt.pack(self.order, self._session_line(fmt))
        xml = self._payload(msg)
        self.assertIn(TRNS + 'order_agreement:3', xml)
        self.assertIn(':bis:order_agreement:3', xml)
        self.assertIn('<OrderResponse', xml)

    def test_06_order_agreement_unpack(self):
        fmt = self._fmt(TRNS + 'order_agreement:3')
        xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<OrderResponse xmlns="urn:oasis:names:specification:ubl:'
            'schema:xsd:OrderResponse-2" '
            'xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:'
            'CommonAggregateComponents-2" '
            'xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:'
            'CommonBasicComponents-2">'
            '<cbc:CustomizationID>' + TRNS +
            'order_agreement:3</cbc:CustomizationID>'
            '<cbc:ID>AGR-1</cbc:ID>'
            '<cac:OrderReference><cbc:ID>PO-1001</cbc:ID></cac:OrderReference>'
            '</OrderResponse>')
        msg = self.env['edi.message'].create({
            'name': 'AGR', 'message_format_id': fmt.id,
            'payload': base64.b64encode(xml.encode()),
        })
        order = msg.unpack()
        self.assertEqual(order, self.order)
        self.assertEqual(self.order.peppol_response_code, 'AP')

    # ── 2.4 Order Cancellation ────────────────────────────────────────

    def test_07_order_cancellation_pack(self):
        fmt = self._fmt(TRNS + 'order_cancellation:3')
        msg = fmt.pack(self.order, self._session_line(fmt))
        xml = self._payload(msg)
        self.assertIn('<OrderCancellation', xml)
        self.assertIn(TRNS + 'order_cancellation:3', xml)
        self.assertIn(':bis:advanced_ordering:3', xml)

    def test_08_order_cancellation_unpack(self):
        fmt = self._fmt(TRNS + 'order_cancellation:3')
        xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<OrderCancellation xmlns="urn:oasis:names:specification:ubl:'
            'schema:xsd:OrderCancellation-2" '
            'xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:'
            'CommonAggregateComponents-2" '
            'xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:'
            'CommonBasicComponents-2">'
            '<cbc:CustomizationID>' + TRNS +
            'order_cancellation:3</cbc:CustomizationID>'
            '<cbc:ID>CANCEL-1</cbc:ID>'
            '<cac:OrderReference><cbc:ID>PO-1001</cbc:ID></cac:OrderReference>'
            '</OrderCancellation>')
        msg = self.env['edi.message'].create({
            'name': 'CANCEL', 'message_format_id': fmt.id,
            'payload': base64.b64encode(xml.encode()),
        })
        order = msg.unpack()
        self.assertEqual(order, self.order)
        self.assertEqual(self.order.order_line[0].edi_state, 'rejected')

    # ── 2.5 Invoice Response ──────────────────────────────────────────

    def test_09_invoice_response_records_event(self):
        fmt = self._fmt(TRNS + 'invoice_response:3')
        invoice = self.env['account.move'].create({
            'move_type': 'out_invoice',
            'partner_id': self.partner.id,
            'invoice_line_ids': [(0, 0, {
                'product_id': self.product.id,
                'quantity': 1.0,
                'price_unit': 100.0,
            })],
        })
        invoice.name = 'INV/2026/00001'
        envelope = self.env['edi.envelope'].create({
            'name': 'INV/2026/00001',
            'res_model': 'account.move',
            'res_id': invoice.id,
            'receiver': self.partner.id,
            'sender': self.company.partner_id.id,
            'type': 'sbd',
        })
        xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<ApplicationResponse xmlns="urn:oasis:names:specification:ubl:'
            'schema:xsd:ApplicationResponse-2" '
            'xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:'
            'CommonAggregateComponents-2" '
            'xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:'
            'CommonBasicComponents-2">'
            '<cbc:CustomizationID>' + TRNS +
            'invoice_response:3</cbc:CustomizationID>'
            '<cbc:ID>RESP-1</cbc:ID>'
            '<cac:DocumentResponse><cac:Response>'
            '<cbc:ResponseCode>RE</cbc:ResponseCode></cac:Response>'
            '<cac:DocumentReference><cbc:ID>INV/2026/00001</cbc:ID>'
            '</cac:DocumentReference></cac:DocumentResponse>'
            '</ApplicationResponse>')
        msg = self.env['edi.message'].create({
            'name': 'INVRESP', 'message_format_id': fmt.id,
            'payload': base64.b64encode(xml.encode()),
        })
        msg.unpack()
        kinds = envelope.event_ids.mapped('kind')
        self.assertIn('invoice_response_rejected', kinds)

    # ── 2.6 Catalogue out ─────────────────────────────────────────────

    def test_10_catalogue_pack(self):
        fmt = self._fmt(TRNS + 'catalogue:3')
        msg = fmt.pack(self.product, self._session_line(fmt))
        xml = self._payload(msg)
        self.assertIn('<Catalogue', xml)
        self.assertIn(TRNS + 'catalogue:3', xml)
        self.assertIn(':bis:catalogue_wo_response:3', xml)
        self.assertIn('BULT-1', xml)
        self.assertIn('<cbc:PriceAmount', xml)

    # ── 2.7 Despatch Advice out ───────────────────────────────────────

    def test_11_despatch_advice_pack(self):
        self.order.button_confirm()
        picking = self.order.picking_ids[:1]
        self.assertTrue(picking)
        fmt = self._fmt(TRNS + 'despatch_advice:3')
        msg = fmt.pack(picking, self._session_line(fmt))
        xml = self._payload(msg)
        self.assertIn('<DespatchAdvice', xml)
        self.assertIn(TRNS + 'despatch_advice:3', xml)
        self.assertIn(picking.name, xml)

    # ── 2.8 Punch Out out ─────────────────────────────────────────────

    def test_12_punch_out_pack(self):
        fmt = self._fmt(TRNS + 'punch_out:3')
        msg = fmt.pack(self.partner, self._session_line(fmt))
        xml = self._payload(msg)
        self.assertIn('<Catalogue', xml)
        self.assertIn(TRNS + 'punch_out:3', xml)
        self.assertIn(':bis:punch_out:3', xml)

    # ── 2.9 Message Level Response ────────────────────────────────────

    def test_13_mlr_records_event(self):
        fmt = self._fmt(TRNS + 'mlr:3')
        invoice = self.env['account.move'].create({
            'move_type': 'out_invoice',
            'partner_id': self.partner.id,
            'invoice_line_ids': [(0, 0, {
                'product_id': self.product.id,
                'quantity': 1.0,
                'price_unit': 100.0,
            })],
        })
        invoice.name = 'INV/2026/00002'
        envelope = self.env['edi.envelope'].create({
            'name': 'INV/2026/00002',
            'res_model': 'account.move',
            'res_id': invoice.id,
            'receiver': self.partner.id,
            'sender': self.company.partner_id.id,
            'type': 'sbd',
        })
        xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<ApplicationResponse xmlns="urn:oasis:names:specification:ubl:'
            'schema:xsd:ApplicationResponse-2" '
            'xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:'
            'CommonAggregateComponents-2" '
            'xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:'
            'CommonBasicComponents-2">'
            '<cbc:CustomizationID>' + TRNS + 'mlr:3</cbc:CustomizationID>'
            '<cbc:ID>MLR-1</cbc:ID>'
            '<cac:DocumentResponse><cac:Response>'
            '<cbc:ResponseCode>AB</cbc:ResponseCode></cac:Response>'
            '<cac:DocumentReference><cbc:ID>INV/2026/00002</cbc:ID>'
            '</cac:DocumentReference></cac:DocumentResponse>'
            '</ApplicationResponse>')
        msg = self.env['edi.message'].create({
            'name': 'MLR', 'message_format_id': fmt.id,
            'payload': base64.b64encode(xml.encode()),
        })
        msg.unpack()
        kinds = envelope.event_ids.mapped('kind')
        self.assertIn('recipient_acknowledged', kinds)

    def test_peppol_order_grammar_template_available(self):
        template = self.env.ref(
            'edi_peppol.edi_grammar_template_peppol_order',
            raise_if_not_found=False)
        self.assertTrue(template, 'Peppol order format template data missing')
        self.assertEqual(template.format, 'xml')
