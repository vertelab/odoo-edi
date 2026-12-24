# -*- coding: utf-8 -*-
import base64

from odoo.tests.common import TransactionCase


class TestInvoicVariants(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True))
        cls.partner = cls.env['res.partner'].create({
            'name': 'Buyer AB', 'edi_code': '5566778899',
            'is_company': True})
        cls.product = cls.env['product.product'].create({
            'name': 'Widget', 'default_code': 'ART-001', 'type': 'consu'})

    def _invoice(self):
        inv = self.env['account.move'].create({
            'move_type': 'out_invoice',
            'partner_id': self.partner.id,
            'invoice_line_ids': [(0, 0, {
                'product_id': self.product.id, 'quantity': 2,
                'price_unit': 100.0, 'name': 'Widget'})],
        })
        inv.action_post()
        return inv

    def _route_with_format(self, fmt_name):
        fmt = self.env['edi.message.format'].create({'name': fmt_name})
        route = self.env['edi.route'].create({'route_type': 'gs1_out'})
        self.env['edi.route.line'].create({
            'route_id': route.id, 'message_format_id': fmt.id,
            'domain': "[]"})
        self.partner.route_id = route
        return route

    def test_01_pack_d01b(self):
        self._route_with_format('INVOIC:D:01B')
        inv = self._invoice()
        msg = self.env['edi.message']._pack_account_move(inv)
        payload = base64.b64decode(msg.payload).decode()
        self.assertIn('UNH+', payload)
        self.assertIn('+INVOIC:D:01B:UN\'', payload)
        self.assertEqual(msg.message_format_id.name, 'INVOIC:D:01B')

    def test_02_pack_d03a(self):
        self._route_with_format('INVOIC:D:03A')
        inv = self._invoice()
        msg = self.env['edi.message']._pack_account_move(inv)
        payload = base64.b64decode(msg.payload).decode()
        self.assertIn('+INVOIC:D:03A:UN\'', payload)
        self.assertEqual(msg.message_format_id.name, 'INVOIC:D:03A')

    def test_03_pack_default_d96a(self):
        inv = self._invoice()
        msg = self.env['edi.message']._pack_account_move(inv)
        payload = base64.b64decode(msg.payload).decode()
        self.assertIn('+INVOIC:D:96A:UN\'', payload)

    def test_04_unpack_d01b(self):
        fmt = self.env['edi.message.format'].create({'name': 'INVOIC:D:01B'})
        payload = "\n".join([
            "UNA:+.? '",
            "UNH+1+INVOIC:D:01B:UN'",
            "BGM+380+INV-01B+9'",
            "DTM+137:20260115:102'",
            "NAD+SU+5566778899::9++Buyer AB+Street 1+Stockholm++11122+SE'",
            "CUX+2:SEK:4'",
            "LIN+1++ART-001:SA'",
            "IMD+A++:::Widget'",
            "QTY+47:2:EA'",
            "PRI+AAA:100.0:::1:EA'",
            "UNS+S'",
            "UNT+11+1'",
        ])
        msg = self.env['edi.message'].create({
            'name': 'INVOIC D01B',
            'message_format_id': fmt.id,
            'payload': base64.b64encode(payload.encode('utf-8')),
        })
        inv = msg.unpack()
        self.assertEqual(inv._name, 'account.move')
        self.assertEqual(inv.move_type, 'in_invoice')
        self.assertEqual(inv.ref, 'INV-01B')
        self.assertEqual(len(inv.invoice_line_ids), 1)
