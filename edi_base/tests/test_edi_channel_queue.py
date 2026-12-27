# -*- coding: utf-8 -*-

import base64
import json

from odoo.exceptions import UserError
from odoo.tests.common import TransactionCase


class TestEdiChannelAndPackaging(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True))
        cls.sender = cls.env['res.partner'].create({'name': 'Test Sender Co'})
        cls.partner = cls.env['res.partner'].create({
            'name': 'Test Receiver', 'email': 'receiver@example.com'})
        cls.channel_peppol = cls.env.ref('edi_base.edi_channel_peppol')
        cls.channel_kivra = cls.env.ref('edi_base.edi_channel_kivra')
        cls.channel_mina = cls.env.ref('edi_base.edi_channel_mina_meddelanden')
        cls.transport = cls.env['edi.transport'].create({
            'name': 'Test transport',
            'channel_id': cls.channel_kivra.id,
            'transport_type': 'test',
            'envelope_limit': 1,
        })
        cls.env['edi.transport.format'].create({
            'transport_id': cls.transport.id,
            'message_type': 'invoice',
            'format': 'json',
            'mimetype': 'application/json',
        })
        # A Kivra transport may already exist (l10n_se_kivra_edi auto-installs
        # one on the kivra channel). _select_channel searches limit=1, so make
        # sure the test transport is the one found for the kivra channel.
        cls.env['edi.transport'].search([
            ('channel_id', '=', cls.channel_kivra.id),
            ('id', '!=', cls.transport.id)]).write({'channel_id': False})
        cls.company = cls.env.company
        cls.company.write({'is_public_actor': False,
                           'delivery_channel_priority': 'peppol,kivra,email'})

    def _cap(self, partner, channel, key='addr'):
        return self.env['res.partner.delivery.capability'].create({
            'partner_id': partner.id,
            'channel_id': channel.id,
            'key': key,
        })

    def _message(self, **kw):
        vals = {
            'name': 'INV-%s' % kw.get('name', '1'),
            'sender': self.sender.id,
            'receiver': self.partner.id,
            'message_type': 'invoice',
        }
        vals.update(kw)
        return self.env['edi.message'].create(vals)

    # 3.1 — capabilities and priority order
    def test_12_capability_priority(self):
        peppol_transport = self.env['edi.transport'].create({
            'name': 'Peppol transport',
            'channel_id': self.channel_peppol.id,
            'transport_type': 'test',
        })
        self.env['edi.transport.format'].create({
            'transport_id': peppol_transport.id,
            'message_type': 'invoice',
            'format': 'peppol-bis-3',
            'mimetype': 'application/xml',
        })
        self._cap(self.partner, self.channel_kivra, 'kivra-key')
        self._cap(self.partner, self.channel_peppol, '0007:123')
        channel, transport, capability = self.env['edi.envelope']._select_channel(
            self.partner, 'invoice')
        self.assertEqual(channel, self.channel_peppol)
        self.assertEqual(capability.key, '0007:123')
        self.assertEqual(transport, peppol_transport)
        # Reverse the company priority: kivra wins even though peppol is there.
        self.company.delivery_channel_priority = 'kivra,peppol'
        channel, transport, capability = self.env['edi.envelope']._select_channel(
            self.partner, 'invoice')
        self.assertEqual(channel, self.channel_kivra)
        self.assertEqual(transport, self.transport)

    # 3.2 — no capability = no channel, no envelope
    def test_13_no_capability_no_envelope(self):
        bare = self.env['res.partner'].create({'name': 'No Capability'})
        msg = self._message(receiver=bare.id)
        envelope = self.env['edi.envelope']._queue_message(msg)
        self.assertFalse(envelope)
        self.assertFalse(self.env['edi.envelope'].search([
            ('receiver', '=', bare.id)]))

    # 3.3 — sender gate is legal, not technical
    def test_14_sender_gate_public_actor(self):
        self._cap(self.partner, self.channel_mina, 'mbox')
        # Only the public-actor channel is available for this partner.
        self.transport.channel_id = self.channel_mina
        msg = self._message()
        with self.assertRaises(UserError) as caught:
            self.env['edi.envelope']._queue_message(msg)
        self.assertIn('legal', str(caught.exception).lower())
        self.assertNotIn('myndighetspost', [
            c.code for c in self.env['edi.channel'].search([])])
        self.company.is_public_actor = True
        envelope = self.env['edi.envelope']._queue_message(msg)
        self.assertTrue(envelope)
        self.assertEqual(envelope.channel_id, self.channel_mina)

    # 3.4 — format declaration required before packing
    def test_15_format_declared_before_packing(self):
        self._cap(self.partner, self.channel_kivra)
        msg = self._message(message_type='order')
        with self.assertRaises(UserError) as caught:
            self.env['edi.envelope']._queue_message(msg)
        self.assertIn('order', str(caught.exception))
        self.assertFalse(self.env['edi.envelope'].search([
            ('receiver', '=', self.partner.id)]))

    # 4.1 — packing stores payload, hash and mimetype before `packed`
    def test_16_pack_payload_hash(self):
        self._cap(self.partner, self.channel_kivra)
        msg = self._message(payload=base64.b64encode(b'hello'),
                            payload_filename='inv.xml')
        envelope = self.env['edi.envelope']._queue_message(msg)
        self.assertTrue(envelope._pack())
        self.assertEqual(envelope.queue_state, 'packed')
        self.assertTrue(envelope.payload)
        self.assertTrue(envelope.payload_hash)
        self.assertEqual(envelope.mimetype, 'application/json')
        hash_first = envelope.payload_hash
        self.assertFalse(envelope._pack())
        self.assertEqual(envelope.payload_hash, hash_first)

    # 4.2 — collector honours envelope_limit
    def test_17_collector_limit_one(self):
        self._cap(self.partner, self.channel_kivra)
        m1 = self._message(name='A')
        m2 = self._message(name='B')
        e1 = self.env['edi.envelope']._queue_message(m1)
        e2 = self.env['edi.envelope']._queue_message(m2)
        self.assertNotEqual(e1, e2)
        self.assertEqual(e1.message_ids, m1)
        self.assertEqual(e2.message_ids, m2)

    def test_18_collector_limit_zero(self):
        self.transport.envelope_limit = 0
        self._cap(self.partner, self.channel_kivra)
        m1 = self._message(name='A')
        m2 = self._message(name='B')
        e1 = self.env['edi.envelope']._queue_message(m1)
        e2 = self.env['edi.envelope']._queue_message(m2)
        self.assertEqual(e1, e2)
        self.assertEqual(len(e1.message_ids), 2)

    # 4.3 — idempotency: sending an accepted envelope again is the same shipment
    def test_19_idempotency_same_envelope(self):
        self._cap(self.partner, self.channel_kivra)
        msg = self._message(name='I')
        envelope = self.env['edi.envelope']._queue_message(msg)
        self.env['edi.envelope']._cron_process_queue()
        self.assertEqual(envelope.queue_state, 'accepted')
        count = len(envelope.event_ids)
        key = envelope.idempotency_key
        envelope._process_one()
        self.assertEqual(len(envelope.event_ids), count)
        self.assertEqual(envelope.idempotency_key, key)

    # 5.3 — technical error retries, then fails after max attempts
    def test_20_technical_error_retry_then_failed(self):
        self._cap(self.partner, self.channel_kivra)
        msg = self._message(name='T')
        envelope = self.env['edi.envelope']._queue_message(msg)
        self.env['edi.envelope'].with_context(
            edi_test_transport_mode='503')._cron_process_queue()
        self.assertEqual(envelope.queue_state, 'retry')
        self.assertEqual(envelope.attempt_count, 1)
        self.assertTrue(envelope.retry_after)
        # push attempts to the limit — the envelope becomes `failed`
        from odoo.addons.edi_base.models.edi_delivery_error import (
            EdiDeliveryError)
        envelope.attempt_count = 4
        with self.assertRaises(EdiDeliveryError):
            envelope.with_context(
                edi_test_transport_mode='503')._process_one()
        envelope._mark_failure(EdiDeliveryError('503 final', status=503))
        self.assertEqual(envelope.queue_state, 'failed')
        self.assertTrue(envelope.event_ids.filtered(
            lambda e: e.kind == 'confirmed_failed'))

    # 5.4 — application error stops immediately
    def test_21_application_error_stops(self):
        self._cap(self.partner, self.channel_kivra)
        msg = self._message(name='A')
        envelope = self.env['edi.envelope']._queue_message(msg)
        self.env['edi.envelope'].with_context(
            edi_test_transport_mode='400')._cron_process_queue()
        self.assertEqual(envelope.queue_state, 'failed')
        self.assertEqual(envelope.attempt_count, 1)

    # 5.5 — webhook mapping: known codes translate, unknown stay `unknown`
    def test_22_webhook_kind_mapping(self):
        from odoo.addons.edi_base.controllers.controllers import (
            EdiWebhookController)
        self.assertEqual(EdiWebhookController._webhook_kind({'code': 'AB'}),
                         'provider_accepted')
        self.assertEqual(EdiWebhookController._webhook_kind({'code': 'XY'}),
                         'unknown')
        envelope = self.env['edi.envelope'].create({'name': 'webhook test'})
        envelope._add_event('unknown', 'webhook', raw='{"code": "XY"}')
        self.assertEqual(envelope.event_ids[0].source, 'webhook')
        self.assertEqual(envelope.event_ids[0].raw, '{"code": "XY"}')


class TestEdiTransportContract(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True))
        cls.partner = cls.env['res.partner'].create({
            'name': 'Contract Receiver', 'email': 'contract@example.com'})
        cls.sender = cls.env['res.partner'].create({'name': 'Contract Sender'})

    # 6.1 — the contract: pack without an implementation gives a clear error
    def test_24_transport_type_contract(self):
        transport = self.env['edi.transport'].create({
            'name': 'Base transport', 'transport_type': 'base'})
        self.assertEqual(transport.resolve(self.partner), {})
        self.assertEqual(transport.poll(), [])
        self.assertEqual(transport.parse_receipt('{"x": 1}'), {})
        with self.assertRaises(UserError) as caught:
            transport.pack(self.env['edi.message'])
        self.assertIn('pack()', str(caught.exception))
        with self.assertRaises(UserError) as caught:
            transport.send_envelope(self.env['edi.envelope'])
        self.assertIn('send()', str(caught.exception))

    # 6.3 — session line reference is generic (account.move can be packed)
    def test_25_session_line_generic_reference(self):
        line = self.env['edi.session.line'].create({'odoo_reference': 'res.partner,%s' % self.partner.id})
        self.assertEqual(line.odoo_reference, self.partner)
        # any model in the selection is accepted — an account.move too
        models = [m[0] for m in self.env['edi.session.line']._selection_target_model()]
        self.assertIn('account.move', models)
        self.assertIn('res.partner', models)

    # 6.4 — test transport: resolve, pack, send through the whole chain
    def test_26_test_transport_chain(self):
        channel = self.env.ref('edi_base.edi_channel_peppol')
        transport = self.env['edi.transport'].create({
            'name': 'Chain transport',
            'channel_id': channel.id,
            'transport_type': 'test',
        })
        self.env['edi.transport.format'].create({
            'transport_id': transport.id,
            'message_type': 'invoice',
            'format': 'json',
            'mimetype': 'application/json',
        })
        self.env['res.partner.delivery.capability'].create({
            'partner_id': self.partner.id,
            'channel_id': channel.id,
            'key': '0007:123',
        })
        self.env.company.delivery_channel_priority = 'peppol'
        resolved = transport.resolve(self.partner)
        self.assertTrue(resolved['reachable'])
        self.assertEqual(resolved['channel'], 'peppol')
        msg = self.env['edi.message'].create({
            'name': 'Chain invoice', 'sender': self.sender.id,
            'receiver': self.partner.id, 'message_type': 'invoice'})
        envelope = self.env['edi.envelope']._queue_message(msg)
        self.assertTrue(envelope)
        self.assertEqual(envelope.transport_id, transport)
        self.env['edi.envelope']._cron_process_queue()
        self.assertEqual(envelope.queue_state, 'accepted')
        kinds = envelope.event_ids.mapped('kind')
        self.assertIn('packed', kinds)
        self.assertIn('submitted', kinds)
        self.assertIn('provider_accepted', kinds)

    # 6.5 — data loading gives the test transport a format row; view exists
    def test_27_test_transport_data(self):
        transport = self.env.ref('edi_base.edi_transport_test')
        self.assertEqual(transport.transport_type, 'test')
        self.assertTrue(transport.format_ids.filtered(
            lambda f: f.message_type == 'invoice'))
        view = self.env.ref('edi_base.view_edi_channel_list')
        self.assertEqual(view.model, 'edi.channel')
        menu = self.env.ref('edi_base.edi_envelope')
        self.assertEqual(menu.action.res_model, 'edi.envelope')
