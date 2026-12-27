# -*- coding: utf-8 -*-
"""edi_b2brouter — capability gate, HMAC, cost discipline, idempotence."""

import hashlib
import hmac
import json
import time
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests.common import TransactionCase


class TestB2brouter(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context,
                                       tracking_disable=True))
        cls.transport = cls.env['edi.transport'].create({
            'name': 'B2Brouter test', 'type': 'b2brouter',
            'b2brouter_environment': 'sandbox',
            'b2brouter_account_id': 'acc-1',
            'b2brouter_pillar_file': '/tmp/b2brouter_test.json',
            'b2brouter_webhook_token': 'tok123',
        })
        with open('/tmp/b2brouter_test.json', 'w') as fh:
            json.dump({'api_key': 'test_abc', 'signing_secret': 's3cret',
                       'username': 'u', 'password': 'p'}, fh)

    def _mock(self, responses):
        calls = []

        def fake_request(client, transport, method, url, data=None,
                         headers=None):
            calls.append({'method': method, 'url': url, 'data': data,
                          'headers': headers})
            return responses.pop(0) if responses else (200, b'{}')

        return patch.object(type(self.env['b2brouter.client']), '_request',
                            fake_request), calls

    # ── capability gate (4.3–4.5) ─────────────────────────────────────

    def test_01_export_gate_allows_invoice(self):
        self.assertTrue(self.transport._b2brouter_can_export('invoice'))
        self.assertTrue(self.transport._b2brouter_can_export('credit_note'))

    def test_02_export_gate_refuses_punch_out_and_catalogue(self):
        for mtype in ('punch_out', 'catalogue', 'order', 'order_response',
                      'despatch_advice', 'quote'):
            self.assertFalse(self.transport._b2brouter_can_export(mtype))
            with self.assertRaises(UserError):
                self.transport._b2brouter_check_outgoing(mtype)

    def test_03_import_gate_allows_invoice_and_order(self):
        self.assertTrue(self.transport._b2brouter_can_import('invoice'))
        self.assertTrue(self.transport._b2brouter_can_import('order'))

    def test_04_import_gate_refuses_unknown(self):
        self.assertFalse(self.transport._b2brouter_can_import('punch_out'))

    # ── API key + environment prefix (3.4) ───────────────────────────

    def test_05_api_key_prefix_matches_environment(self):
        self.assertEqual(
            self.env['b2brouter.client']._api_key(self.transport), 'test_abc')

    def test_06_api_key_prefix_mismatch(self):
        self.transport.b2brouter_environment = 'production'
        with self.assertRaises(UserError):
            self.env['b2brouter.client']._api_key(self.transport)

    def test_07_missing_pillar_file(self):
        self.transport.b2brouter_pillar_file = False
        with self.assertRaises(UserError):
            self.transport._b2brouter_get_conf()

    # ── HMAC (6.3) ───────────────────────────────────────────────────

    def test_08_valid_signature(self):
        from odoo.addons.edi_b2brouter.controllers.webhook import \
            B2brouterWebhookController
        raw = b'{"event": "received_invoice.created"}'
        ts = str(int(time.time()))
        sig = hmac.new(b's3cret', ('%s.%s' % (ts, raw.decode())).encode('utf-8'),
                       hashlib.sha256).hexdigest()
        self.assertTrue(B2brouterWebhookController._verify(
            self.transport, raw, 't=%s,s=%s' % (ts, sig)))
        self.assertFalse(B2brouterWebhookController._verify(
            self.transport, raw, 't=%s,s=%s' % (ts, 'bad')))
        self.assertFalse(B2brouterWebhookController._verify(
            self.transport, raw + b'x', 't=%s,s=%s' % (ts, sig)))

    def test_09_stale_timestamp_rejected(self):
        from odoo.addons.edi_b2brouter.controllers.webhook import \
            B2brouterWebhookController
        raw = b'{}'
        ts = str(int(time.time()) - 400)
        sig = hmac.new(b's3cret', ('%s.%s' % (ts, raw.decode())).encode('utf-8'),
                       hashlib.sha256).hexdigest()
        self.assertFalse(B2brouterWebhookController._verify(
            self.transport, raw, 't=%s,s=%s' % (ts, sig)))

    # ── cost discipline (11.x) ───────────────────────────────────────

    def test_10_download_format_allowlist(self):
        self.assertTrue(self.transport.b2brouter_download_format in
                        ('original', 'legal'))

    def test_11_regenerating_format_refused(self):
        with self.assertRaises(UserError):
            self.transport._b2brouter_fetch_invoice('inv-1',
                                                    as_format='xml.ubl.invoice.bis3')

    # ── outgoing invoice (5.2) ───────────────────────────────────────

    def test_12_invoice_import(self):
        patcher, calls = self._mock([
            (200, b'{"id": "inv-77", "send_after_import": true}'),
        ])
        with patcher:
            status, data = self.env['b2brouter.client']._b2brouter_invoice_import(
                self.transport, b'<Invoice/>')
        self.assertEqual(status, 200)
        self.assertEqual(data['id'], 'inv-77')
        self.assertIn('/accounts/acc-1/invoices/import', calls[0]['url'])
        self.assertEqual(calls[0]['headers']['X-B2B-API-Key'], 'test_abc')
        self.assertIn('X-B2B-API-Version', calls[0]['headers'])

    # ── error classification (12.1) ──────────────────────────────────

    def test_13_classify_statuses(self):
        from odoo.addons.edi_b2brouter.models.b2brouter_client import classify
        self.assertEqual(classify(401), 'config')
        self.assertEqual(classify(202), 'in_progress')
        self.assertEqual(classify(404), 'final')
        self.assertEqual(classify(422), 'final')
        self.assertEqual(classify(424), 'final')
        self.assertEqual(classify(429), 'retryable')
        self.assertEqual(classify(503), 'retryable')
        self.assertEqual(classify(200), 'ok')

    def test_14_401_raises_configuration_error(self):
        patcher, calls = self._mock([(401, b'{}')])
        with patcher:
            with self.assertRaises(UserError):
                self.env['b2brouter.client']._b2brouter_get(self.transport, '/x')

    # ── idempotence (7.3, 8.3) ───────────────────────────────────────

    def test_15_idempotence_unique(self):
        from psycopg2 import IntegrityError
        Idem = self.env['b2brouter.idempotence']
        Idem.create({'account_id': 'acc-1', 'external_id': 'inv-1'})
        with self.assertRaises(IntegrityError):
            Idem.create({'account_id': 'acc-1', 'external_id': 'inv-1'})
            self.env.flush_all()

    def test_16_idempotence_order_kind_separate(self):
        Idem = self.env['b2brouter.idempotence']
        Idem.create({'account_id': 'acc-1', 'external_id': 'X1',
                     'kind': 'invoice'})
        Idem.create({'account_id': 'acc-1', 'external_id': 'X1',
                     'kind': 'order'})
        self.assertEqual(Idem.search_count([('external_id', '=', 'X1')]), 2)

    # ── order poll + mark_as (8.x) ───────────────────────────────────

    def test_17_poll_orders(self):
        patcher, calls = self._mock([(200, b'{"orders": [{"id": "o1"}]}')])
        with patcher:
            orders = self.transport._b2brouter_poll_orders()
        self.assertEqual(len(orders), 1)
        self.assertIn('/accounts/acc-1/orders', calls[0]['url'])

    def test_18_order_mark_as(self):
        patcher, calls = self._mock([(200, b'{"state": "accepted"}')])
        with patcher:
            status, data = self.env['b2brouter.client']._b2brouter_mark_order(
                self.transport, 'o1', 'accepted')
        self.assertEqual(status, 200)
        self.assertIn('/orders/o1/mark_as', calls[0]['url'])

    def test_19_invoice_mark_as(self):
        patcher, calls = self._mock([(200, b'{"state": "accepted"}')])
        with patcher:
            status, data = self.env['b2brouter.client']._b2brouter_mark_as(
                self.transport, 'inv-1', 'accepted')
        self.assertEqual(status, 200)
        self.assertIn('/invoices/inv-1/mark_as', calls[0]['url'])

    # ── responses (9.1) ──────────────────────────────────────────────

    def test_20_invoice_responses(self):
        patcher, calls = self._mock([(200, b'{"responses": []}')])
        with patcher:
            status, data = self.env['b2brouter.client']._b2brouter_responses(
                self.transport, 'inv-1')
        self.assertEqual(status, 200)
        self.assertIn('/invoices/inv-1/responses', calls[0]['url'])

    # ── directory (10.x) ─────────────────────────────────────────────

    def test_21_directory_found(self):
        patcher, calls = self._mock([(200, b'{"pin_scheme": "0007"}')])
        with patcher:
            outcome, data = self.env['b2brouter.directory']._directory_lookup(
                self.transport, 'SE', '0007', '199001011234')
        self.assertEqual(outcome, 'found')
        self.assertIn('/directory/SE/0007/199001011234', calls[0]['url'])

    def test_22_directory_404_and_422_and_424(self):
        for code, expected in ((404, 'not_found'), (422, 'invalid_identifier'),
                               (424, 'dependency_error')):
            patcher, calls = self._mock([(code, b'{}')])
            with patcher:
                outcome, data = self.env['b2brouter.directory']._directory_lookup(
                    self.transport, 'SE', '0007', 'x')
            self.assertEqual(outcome, expected)

    def test_23_directory_202_polls(self):
        patcher, calls = self._mock([
            (202, b'{"polling_url": "/poll/1"}'),
            (200, b'{"pin_value": "199001011234"}'),
        ])
        with patcher:
            outcome, data = self.env['b2brouter.directory']._directory_lookup(
                self.transport, 'SE', '0007', '199001011234', backoff=0)
        self.assertEqual(outcome, 'found')
        self.assertEqual(len(calls), 2)

    # ── webhook creation (6.5) ───────────────────────────────────────

    def test_24_create_webhook_returns_secret(self):
        patcher, calls = self._mock([
            (201, b'{"signing_secret": "whsec", "id": "wh1"}')])
        with patcher:
            status, data = self.env['b2brouter.client']._b2brouter_create_webhook(
                self.transport, 'https://x/webhook/tok123',
                ['received_invoice.created'])
        self.assertEqual(data['signing_secret'], 'whsec')
        self.assertIn('/web_hooks', calls[0]['url'])

    # ── 11.3 account usage ──────────────────────────────────────────

    def test_25_account_usage(self):
        patcher, calls = self._mock([
            (200, b'{"transactions_count": 42, "transactions_limit": 100}')])
        with patcher:
            usage = self.env['b2brouter.client']._b2brouter_account_usage(
                self.transport)
        self.assertEqual(usage['transactions_count'], 42)
        self.assertEqual(usage['percent'], 42)
        self.assertIn('/accounts/acc-1', calls[0]['url'])

    def test_26_usage_no_limit(self):
        patcher, calls = self._mock([
            (200, b'{"transactions_count": 0, "transactions_limit": 0}')])
        with patcher:
            usage = self.env['b2brouter.client']._b2brouter_account_usage(
                self.transport)
        self.assertIsNone(usage['percent'])

    # ── 7.6 fallback fetch: missed webhook is caught by the cron ────

    def test_27_fetch_invoice_document_idempotent(self):
        xml = (b'<?xml version="1.0"?><Invoice xmlns="urn:oasis:names:'
               b'specification:ubl:schema:xsd:Invoice-2">'
               b'<cbc:CustomizationID xmlns:cbc="urn:oasis:names:'
               b'specification:ubl:schema:xsd:CommonBasicComponents-2">'
               b'urn:cen.eu:en16931:2017</cbc:CustomizationID></Invoice>')
        patcher, calls = self._mock([(200, xml)])
        with patcher:
            env1 = self.transport._b2brouter_fetch_invoice_document('inv-9')
        # second fetch must not create a new envelope (idempotent)
        with patcher:
            self.env['b2brouter.idempotence']._name  # noqa
            env2 = self.transport._b2brouter_fetch_invoice_document('inv-9')
        self.assertEqual(env1, env2)
        self.assertEqual(self.env['b2brouter.idempotence'].search_count([
            ('external_id', '=', 'inv-9'), ('kind', '=', 'invoice')]), 1)

    # ── 9.2 state change on existing envelope ────────────────────────

    def test_28_state_change_updates_envelope(self):
        envelope = self.env['edi.envelope'].create({
            'name': 'INV-B2B', 'b2brouter_invoice_id': 'inv-55',
            'type': 'sbd'})
        res = self.transport._b2brouter_apply_state_change({
            'invoice_id': 'inv-55', 'state': 'delivered'})
        self.assertEqual(res, envelope)
        self.assertIn('confirmed_delivered',
                      envelope.event_ids.mapped('kind'))

    def test_29_state_change_unknown_invoice_ignored(self):
        res = self.transport._b2brouter_apply_state_change({
            'invoice_id': 'nope', 'state': 'delivered'})
        self.assertFalse(res)

    # ── 9.5 incoming responses with the correct source ───────────────

    def test_30_responses_recorded_with_poll_source(self):
        envelope = self.env['edi.envelope'].create({
            'name': 'INV-B2B2', 'b2brouter_invoice_id': 'inv-66',
            'type': 'sbd'})
        patcher, calls = self._mock([
            (200, b'{"responses": [{"invoice_id": "inv-66", '
                  b'"state": "rejected"}]}')])
        with patcher:
            self.transport._b2brouter_process_responses('inv-66')
        event = envelope.event_ids.filtered(
            lambda e: e.kind == 'recipient_rejected')
        self.assertTrue(event)
        self.assertEqual(event[0].source, 'poll')

    # ── 10.7 addressing per document type ────────────────────────────

    def test_31_address_for_uses_partner_peppol_id(self):
        partner = self.env['res.partner'].create({
            'name': 'P', 'peppol_eas': '0007', 'peppol_endpoint': '5566778899'})
        addr = self.transport._b2brouter_address_for(partner, 'credit_note')
        self.assertEqual(addr['pin_scheme'], '0007')
        self.assertEqual(addr['pin_value'], '5566778899')
        self.assertEqual(addr['document_type'], 'credit_note')

    def test_32_address_for_empty_without_peppol_id(self):
        partner = self.env['res.partner'].create({'name': 'Ingen Peppol'})
        self.assertFalse(self.transport._b2brouter_address_for(partner))
