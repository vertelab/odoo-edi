# -*- coding: utf-8 -*-

from odoo.exceptions import UserError
from odoo.tests.common import TransactionCase


class TestEdiEnvelopeQueue(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True))
        cls.partner = cls.env['res.partner'].create({'name': 'Test Receiver'})
        cls.sender = cls.env['res.partner'].create({'name': 'Test Sender'})
        cls.transport = cls.env['edi.transport'].create({
            'name': 'Test transport',
            'type': 'none',
            'transport_type': 'test',
        })

    def _envelope(self, **kw):
        vals = {
            'name': 'Test envelope',
            'sender': self.sender.id,
            'receiver': self.partner.id,
            'transport_id': self.transport.id,
        }
        vals.update(kw)
        return self.env['edi.envelope'].create(vals)

    # 1.1 — queue fields on edi.envelope
    def test_01_queue_fields(self):
        env = self._envelope()
        self.assertEqual(env.queue_state, 'queued')
        self.assertTrue(env.idempotency_key)
        env.queue_state = 'packed'
        self.assertEqual(env.queue_state, 'packed')
        self.assertEqual(env.attempt_count, 0)

    # 1.2 — event model is append-only
    def test_02_event_append_only(self):
        env = self._envelope()
        event = env._add_event('submitted', 'call', raw='{"ok": true}')
        self.assertEqual(event.kind, 'submitted')
        self.assertEqual(event.raw, '{"ok": true}')
        with self.assertRaises(UserError):
            event.write({'kind': 'unknown'})
        with self.assertRaises(UserError):
            event.unlink()

    # 1.3 — unique idempotency key
    def test_03_idempotency_key_unique(self):
        env = self._envelope()
        env2 = self._envelope()
        self.assertNotEqual(env.idempotency_key, env2.idempotency_key)
        with self.assertRaises(Exception):
            env2.idempotency_key = env.idempotency_key
            env2.flush_recordset()

    # 2.1 — _add is the only write path
    def test_04_add_event(self):
        env = self._envelope()
        event = self.env['edi.envelope.event']._add(
            env, 'provider_accepted', source='webhook', raw={'code': 'AB'})
        self.assertEqual(event.envelope_id, env)
        self.assertEqual(event.source, 'webhook')
        self.assertEqual(env.event_ids, event)

    # 2.2 — projection takes the highest level, not the last event
    def test_05_projection_out_of_order(self):
        env = self._envelope()
        env._add_event('recipient_acknowledged', 'receipt',
                       occurred_at='2026-01-02 10:00:00')
        env._add_event('submitted', 'call', occurred_at='2026-01-01 10:00:00')
        self.assertEqual(env.delivery_state, 'recipient_acknowledged')

    def test_06_projection_unknown(self):
        env = self._envelope()
        env._add_event('unknown', 'webhook', raw='{"weird": 1}')
        self.assertEqual(env.delivery_state, 'unknown')
        self.assertEqual(env.event_ids[0].raw, '{"weird": 1}')

    # 5.1 — cron.task row exists
    def test_07_cron_task_row(self):
        task = self.env['cron.task']._find_by_technical_name(
            'edi_envelope_queue')
        self.assertTrue(task)
        self.assertEqual(task.model_name, 'edi.envelope')
        self.assertEqual(task.method_name, '_cron_process_queue')
        self.assertEqual(task.cadence, 'min')
        self.assertTrue(task.active)

    # 5.2 — queue processes envelopes
    def test_08_cron_process_queue(self):
        env = self._envelope()
        processed = self.env['edi.envelope']._cron_process_queue()
        self.assertGreaterEqual(processed, 1)
        self.assertEqual(env.queue_state, 'accepted')
        self.assertEqual(env.state, 'sent')
        self.assertTrue(env.event_ids.filtered(lambda e: e.kind == 'submitted'))

    # 7b.2 — manual is a valid queue state, skipped by the queue
    def test_09_manual_skipped(self):
        env = self._envelope(queue_state='manual')
        self.env['edi.envelope']._cron_process_queue()
        self.assertEqual(env.queue_state, 'manual')

    # 2.4 — source document via reference (res_model/res_id)
    def test_11_reference(self):
        env = self._envelope(res_model='res.partner', res_id=self.partner.id)
        self.assertEqual(env.reference, self.partner)
        self.assertEqual(env.reference._name, 'res.partner')
        found = self.env['edi.envelope'].search([
            ('res_model', '=', 'res.partner'),
            ('res_id', '=', self.partner.id)])
        self.assertIn(env, found)

    # 6.2 — transport has send_envelope in the base and it returns None
    def test_10_transport_send_envelope(self):
        self.assertTrue(hasattr(self.transport, 'send_envelope'))
        self.assertTrue(hasattr(self.transport, 'recieve_envelope'))
        self.assertIsNone(self.transport.send_envelope())
