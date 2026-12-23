# -*- coding: utf-8 -*-
import base64

from odoo.exceptions import UserError
from odoo.tests.common import TransactionCase


class TestDesadv(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True))
        cls.partner = cls.env['res.partner'].create({
            'name': 'Buyer AB', 'edi_code': '5566778899',
            'is_company': True})
        cls.product = cls.env['product.product'].create({
            'name': 'Widget', 'default_code': 'ART-001', 'type': 'consu'})

    def _order_with_picking(self):
        order = self.env['purchase.order'].create({
            'partner_id': self.partner.id,
            'partner_ref': 'ORDER123',
            'order_line': [(0, 0, {
                'product_id': self.product.id, 'name': 'Widget',
                'product_qty': 5.0, 'price_unit': 12.5})],
        })
        order.button_confirm()
        return order

    def _msg(self, payload):
        fmt = self.env['edi.message.format'].create({
            'name': 'DESADV:D:96A'})
        return self.env['edi.message'].create({
            'name': 'DESADV test',
            'message_format_id': fmt.id,
            'payload': base64.b64encode(payload.encode('utf-8')),
            'payload_filename': 'desadv.edi',
        })

    def test_01_desadv_links_picking_and_sscc(self):
        order = self._order_with_picking()
        picking = order.picking_ids
        self.assertTrue(picking)
        payload = "\n".join([
            "UNA:+.? '",
            "UNH+1+DESADV:D:96A:UN'",
            "BGM+351+DES1+9'",
            "RFF+ON:ORDER123'",
            "RFF+SI:123456789012345678'",
            "GIN+ML+987654321098765432'",
            "UNT+7+1'",
        ])
        msg = self._msg(payload)
        result = msg.unpack()
        self.assertEqual(result, picking)
        self.assertIn('123456789012345678', picking.edi_sscc)
        self.assertIn('987654321098765432', picking.edi_sscc)
        self.assertEqual(msg.res_model, 'stock.picking')
        self.assertEqual(msg.res_id, picking.id)

    def test_02_desadv_unknown_order(self):
        payload = "\n".join([
            "UNH+1+DESADV:D:96A:UN'",
            "BGM+351+DES2+9'",
            "RFF+ON:NO_SUCH'",
            "UNT+4+1'",
        ])
        msg = self._msg(payload)
        with self.assertRaises(UserError):
            msg.unpack()

    def test_03_desadv_no_reference(self):
        payload = "\n".join([
            "UNH+1+DESADV:D:96A:UN'",
            "BGM+351+DES3+9'",
            "UNT+3+1'",
        ])
        msg = self._msg(payload)
        with self.assertRaises(UserError):
            msg.unpack()
