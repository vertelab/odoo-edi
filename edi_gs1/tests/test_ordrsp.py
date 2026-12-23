# -*- coding: utf-8 -*-
import base64

from odoo.exceptions import UserError
from odoo.tests.common import TransactionCase


class TestOrdrsp(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True))
        cls.partner = cls.env['res.partner'].create({
            'name': 'Buyer AB', 'edi_code': '5566778899',
            'is_company': True})
        cls.company = cls.env.company
        cls.company.partner_id.edi_code = '8716106053841'

    def _order(self):
        product = self.env['product.product'].create({
            'name': 'Widget', 'default_code': 'ART-001', 'type': 'consu'})
        return self.env['purchase.order'].create({
            'partner_id': self.partner.id,
            'partner_ref': 'ORDER123',
            'order_line': [(0, 0, {
                'product_id': product.id,
                'name': 'Widget',
                'product_qty': 5.0,
                'price_unit': 12.5,
            })],
        })

    def test_01_acknowledgement_accepted(self):
        order = self._order()
        msg = self.env['edi.message'].pack_order_acknowledgement(order,
                                                                 accepted=True)
        self.assertIn("BGM+231+", base64.b64decode(msg.payload).decode())
        self.assertIn("RFF+ON:ORDER123'", base64.b64decode(msg.payload).decode())
        self.assertEqual(order.edi_order_state, 'acknowledged')
        self.assertEqual(msg.res_model, 'purchase.order')
        self.assertEqual(msg.res_id, order.id)

    def test_02_acknowledgement_rejected(self):
        order = self._order()
        self.env['edi.message'].pack_order_acknowledgement(order,
                                                           accepted=False)
        self.assertEqual(order.edi_order_state, 'rejected')

    def test_03_confirmation_with_changes(self):
        order = self._order()
        line = order.order_line
        msg = self.env['edi.message'].pack_order_confirmation(
            order, status='changed', notes='delivery 2026-02-01',
            changed_lines={line.id: 3.0})
        payload = base64.b64decode(msg.payload).decode()
        self.assertIn("BGM+221+", payload)
        self.assertIn("QTY+21:3.0:EA'", payload)
        self.assertEqual(order.edi_order_state, 'confirmed_changed')

    def test_04_confirmation_rejected(self):
        order = self._order()
        self.env['edi.message'].pack_order_confirmation(order,
                                                        status='rejected')
        self.assertEqual(order.edi_order_state, 'rejected')

    def test_05_unknown_status(self):
        order = self._order()
        with self.assertRaises(UserError):
            self.env['edi.message'].pack_order_confirmation(order,
                                                            status='nope')

    def test_06_incoming_ordrsp_updates_order(self):
        order = self._order()
        fmt = self.env['edi.message.format'].create({
            'name': 'ORDRSP:D:96A'})
        payload = "\n".join([
            "UNA:+.? '",
            "UNH+1+ORDRSP:D:96A:UN'",
            "BGM+221+RESP1+9'",
            "RFF+ON:ORDER123'",
            "LIN+1++ART-001:SA'",
            "QTY+21:3:EA'",
            "UNT+6+1'",
        ])
        msg = self.env['edi.message'].create({
            'name': 'incoming ordrsp',
            'message_format_id': fmt.id,
            'payload': base64.b64encode(payload.encode('utf-8')),
            'payload_filename': 'ordrsp.edi',
        })
        result = msg.unpack()
        self.assertEqual(result, order)
        self.assertEqual(order.edi_order_state, 'confirmed_changed')
        self.assertEqual(order.order_line.product_qty, 3.0)
        self.assertEqual(msg.res_id, order.id)

    def test_07_incoming_ordrsp_unknown_order(self):
        fmt = self.env['edi.message.format'].create({
            'name': 'ORDRSP:D:96A'})
        payload = "\n".join([
            "UNH+1+ORDRSP:D:96A:UN'",
            "BGM+231+RESP1+9'",
            "RFF+ON:NO_SUCH_ORDER'",
            "UNT+4+1'",
        ])
        msg = self.env['edi.message'].create({
            'name': 'incoming ordrsp 2',
            'message_format_id': fmt.id,
            'payload': base64.b64encode(payload.encode('utf-8')),
        })
        with self.assertRaises(UserError):
            msg.unpack()
