# -*- coding: utf-8 -*-
import base64

from odoo.tests.common import TransactionCase


class TestAck(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True))
        cls.partner = cls.env['res.partner'].create({
            'name': 'Buyer AB', 'edi_code': '5566778899',
            'is_company': True})

    def _envelope(self):
        return self.env['edi.envelope'].create({
            'name': 'INV-001',
            'sender': self.partner.id,
            'receiver': self.env.company.partner_id.id,
            'type': 'gs1',
        })

    def test_01_contrl_accepted(self):
        env = self._envelope()
        msg = self.env['edi.message'].pack_contrl(env, accepted=True)
        payload = base64.b64decode(msg.payload).decode()
        self.assertIn("UNH+1+CONTRL:D:96A:UN'", payload)
        self.assertIn("BGM+7+INV-001+9'", payload)
        self.assertIn("UCI+INV-001:OK'", payload)
        self.assertEqual(msg.message_format_id.name, 'CONTRL:D:96A')
        kinds = env.event_ids.mapped('kind')
        self.assertIn('provider_accepted', kinds)

    def test_02_contrl_rejected(self):
        env = self._envelope()
        msg = self.env['edi.message'].pack_contrl(env, accepted=False)
        payload = base64.b64decode(msg.payload).decode()
        self.assertIn("BGM+4+INV-001+9'", payload)
        self.assertIn("UCI+INV-001:ER'", payload)
        kinds = env.event_ids.mapped('kind')
        self.assertIn('recipient_rejected', kinds)

    def test_03_aperak(self):
        env = self._envelope()
        fmt = self.env['edi.message.format'].create({'name': 'INVOIC:D:96A'})
        src = self.env['edi.message'].create({
            'name': 'INVOIC INV-001',
            'message_format_id': fmt.id,
            'envelope_id': env.id,
            'payload': base64.b64encode(b"UNH+1+INVOIC'").decode(),
        })
        msg = self.env['edi.message'].pack_aperak(src, accepted=True)
        payload = base64.b64decode(msg.payload).decode()
        self.assertIn("UNH+1+APERAK:D:96A:UN'", payload)
        self.assertIn("RFF+ON:INVOIC INV-001'", payload)
        self.assertEqual(msg.message_format_id.name, 'APERAK:D:96A')
        self.assertIn('provider_accepted', env.event_ids.mapped('kind'))

    def test_04_ack_envelope_fields(self):
        env = self._envelope()
        msg = self.env['edi.message'].pack_contrl(env, accepted=True)
        self.assertEqual(msg.sender, env.receiver)
        self.assertEqual(msg.receiver, env.sender)
        self.assertEqual(msg.envelope_id, env)
