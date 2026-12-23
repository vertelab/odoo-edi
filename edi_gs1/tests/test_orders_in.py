# -*- coding: utf-8 -*-
import base64

from odoo.exceptions import UserError
from odoo.tests.common import TransactionCase


ORDERS = "\n".join([
    "UNA:+.? '",
    "UNB+UNOC:3+8716106053841:14+5566778899:14+260115:1200+1'",
    "UNH+1+ORDERS:D:96A:UN'",
    "BGM+220+ORDER123+9'",
    "DTM+137:20260115:102'",
    "NAD+BY+5566778899::9++Buyer AB+Street 1+Stockholm++11122+SE'",
    "NAD+SU+8716106053841::9++Seller AB'",
    "CUX+2:SEK:4'",
    "LIN+1++ART-001:SA'",
    "IMD+A++:::Widget 100'",
    "QTY+21:5:EA'",
    "PRI+AAA:12.50:::1:EA'",
    "UNS+S'",
    "UNT+11+1'",
    "UNZ+1+1'",
])


class TestOrdersIn(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True))
        cls.partner = cls.env['res.partner'].create({
            'name': 'Buyer AB', 'edi_code': '5566778899',
            'is_company': True})

    def _msg(self, payload_override=None):
        fmt = self.env['edi.message.format'].create({
            'name': 'ORDERS:D:96A', 'description': 'EDIFACT Order'})
        payload = payload_override if payload_override is not None else ORDERS
        return self.env['edi.message'].create({
            'name': 'ORDERS test',
            'message_format_id': fmt.id,
            'payload': base64.b64encode(payload.encode('utf-8')),
            'payload_filename': 'orders.edi',
            'res_model': 'purchase.order',
            'res_id': 0,
        })

    def test_01_orders_creates_purchase_order(self):
        msg = self._msg()
        order = msg.unpack()
        self.assertEqual(order._name, 'purchase.order')
        self.assertEqual(order.partner_id, self.partner)
        self.assertEqual(order.partner_ref, 'ORDER123')
        self.assertEqual(order.currency_id.name, 'SEK')
        self.assertEqual(len(order.order_line), 1)
        line = order.order_line
        self.assertEqual(line.product_qty, 5.0)
        self.assertEqual(line.price_unit, 12.50)
        self.assertEqual(line.product_id.default_code, 'ART-001')
        self.assertEqual(msg.res_model, 'purchase.order')
        self.assertEqual(msg.res_id, order.id)

    def test_02_unknown_partner_raises(self):
        payload = ORDERS.replace('5566778899::9', '9999999999::9')
        msg = self._msg(payload)
        before = self.env['purchase.order'].search_count([])
        with self.assertRaises(UserError):
            msg.unpack()
        self.assertEqual(self.env['purchase.order'].search_count([]), before)
