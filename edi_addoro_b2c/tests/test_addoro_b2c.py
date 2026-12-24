# -*- coding: utf-8 -*-
"""Addoro B2C driver — lookup, batch sending, per-document outcome, webhook,
terms. Mocked HTTP + mocked webhook (test.addoro.com is not required)."""

import hashlib
import hmac
import json
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests.common import TransactionCase


class TestAddoroB2c(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context,
                                       tracking_disable=True))
        cls.company = cls.env.company
        cls.company.write({
            'b2c_terms_verified': True,
            'b2c_min_lead_days': 3,
            'b2c_credit_note_allowed': False,
            'b2c_account_ocr': True,
            'company_registry': '5566778899',
        })
        cls.provider = cls.env.ref('edi_addoro_b2c.b2c_provider_addoro')
        cls.company.b2c_provider_id = cls.provider.id
        cls.partner = cls.env['res.partner'].create({
            'name': 'Konsument A', 'b2c_ssn': '199001011234',
            'email': 'konsument@example.se',
            'country_id': cls.env.ref('base.se').id})

    def setUp(self):
        super().setUp()
        self.env['addoro.client']._session_cache.clear()

    def _invoice(self):
        return self.env['account.move'].create({
            'move_type': 'out_invoice', 'partner_id': self.partner.id,
            'invoice_date': '2026-12-01', 'invoice_date_due': '2026-12-20',
            'invoice_line_ids': [(0, 0, {'quantity': 1.0,
                                         'price_unit': 100.0,
                                         'name': 'Tjänst'})]})

    def _mock_client(self, responses):
        calls = []

        def fake_request(client, provider, method, url, data=None,
                         content_type=None, session=None, auth=True):
            calls.append({'method': method, 'url': url, 'data': data,
                          'session': session})
            return responses.pop(0) if responses else (200, {})

        return patch.object(
            type(self.env['addoro.client']), '_request', fake_request), calls

    def _pillar_file(self):
        self.provider.addoro_pillar_file = '/tmp/addoro_test.json'
        with open(self.provider.addoro_pillar_file, 'w') as fh:
            json.dump({'username': 'u', 'password': 'p',
                       'webhook_secret': 's3cret'}, fh)

    # ── session ───────────────────────────────────────────────────────

    def test_01_session_cached_per_connection(self):
        self._pillar_file()
        patcher, calls = self._mock_client([
            (200, {'session_id': 'S1', 'expires_in': 3600})])
        with patcher:
            client = self.env['addoro.client']
            s1 = client._get_session(self.provider)
            s2 = client._get_session(self.provider)
        self.assertEqual(s1, 'S1')
        self.assertEqual(s2, 'S1')
        self.assertEqual(len(calls), 1)

    def test_02_missing_pillar_file_raises(self):
        self.provider.addoro_pillar_file = False
        with self.assertRaises(UserError):
            self.env['addoro.client']._get_session(self.provider)

    def test_03_session_expired_renews_once(self):
        self._pillar_file()
        patcher, calls = self._mock_client([
            (200, {'session_id': 'S1', 'expires_in': 3600}),
            (401, {'message': 'session expired'}),
            (200, {'session_id': 'S2', 'expires_in': 3600}),
            (200, {'ok': True}),
        ])
        with patcher:
            status, data = self.env['addoro.client']._call(
                self.provider, 'GET', '/lookup')
        self.assertEqual(status, 200)
        self.assertEqual(len(calls), 4)

    # ── lookup (gate source 3) ────────────────────────────────────────

    def test_04_lookup_einvoice(self):
        self._pillar_file()
        patcher, calls = self._mock_client([
            (200, {'session_id': 'S1', 'expires_in': 3600}),
            (200, {'eFaktura': True}),
        ])
        with patcher:
            ans = self.provider._b2c_lookup(self.partner)
        self.assertEqual(ans['channel'], 'einvoice')
        self.assertEqual(ans['source'], 'lookup')

    def test_05_lookup_mailbox(self):
        self._pillar_file()
        patcher, calls = self._mock_client([
            (200, {'session_id': 'S1', 'expires_in': 3600}),
            (200, {'mailbox': True}),
        ])
        with patcher:
            ans = self.provider._b2c_lookup(self.partner)
        self.assertEqual(ans['channel'], 'mailbox')

    def test_06_lookup_no_answer_is_empty(self):
        self._pillar_file()
        patcher, calls = self._mock_client([
            (200, {'session_id': 'S1', 'expires_in': 3600}),
            (200, {}),
        ])
        with patcher:
            ans = self.provider._b2c_lookup(self.partner)
        self.assertEqual(ans, {})

    def test_07_gate_uses_addoro_lookup_when_covering(self):
        """The gate's third source answers for a SE recipient."""
        self._pillar_file()
        patcher, calls = self._mock_client([
            (200, {'session_id': 'S1', 'expires_in': 3600}),
            (200, {'eFaktura': True}),
        ])
        with patcher:
            ans = self.partner._b2c_gate(company=self.company)
        self.assertEqual(ans['channel'], 'einvoice')
        self.assertEqual(ans['source'], 'lookup')

    def test_08_gate_unknown_when_lookup_disabled(self):
        ans = self.partner._b2c_gate(company=self.company, use_lookup=False)
        self.assertEqual(ans['source'], 'unknown')
        self.assertFalse(ans['reachable'])

    # ── batch sending ────────────────────────────────────────────────

    def test_09_batch_flow(self):
        self._pillar_file()
        patcher, calls = self._mock_client([
            (200, {'session_id': 'S1', 'expires_in': 3600}),
            (200, {'batchId': 'B1'}),
            (200, {'documentId': 'D1'}),
        ])
        invoice = self._invoice()
        with patcher:
            res = self.provider._b2c_send(invoice, 'einvoice')
        self.assertEqual(res['batch_id'], 'B1')
        self.assertEqual(res['document_id'], 'D1')
        self.assertEqual(res['provider_ref'], 'B1/D1')
        self.assertTrue(any('/batch/initBatchUpload' in c['url']
                            for c in calls))

    def test_10_upload_rejected_keeps_code(self):
        self._pillar_file()
        patcher, calls = self._mock_client([
            (200, {'session_id': 'S1', 'expires_in': 3600}),
            (200, {'batchId': 'B1'}),
            (400, {'code': 'BAD_XML', 'message': 'invalid xml'}),
        ])
        invoice = self._invoice()
        with patcher:
            with self.assertRaises(UserError) as exc:
                self.provider._b2c_send(invoice, 'einvoice')
        self.assertIn('BAD_XML', str(exc.exception))

    def test_11_mixed_batch_per_document_outcome(self):
        """A batch with accepted and rejected documents gives per-document."""
        self.partner.b2c_receives_einvoice = True
        self._pillar_file()
        invoice1 = self._invoice()
        invoice2 = self._invoice()
        patcher, calls = self._mock_client([
            (200, {'session_id': 'S1', 'expires_in': 3600}),
            (200, {'batchId': 'B7'}),
            (200, {'documentId': 'D1'}),
            (200, {'batchId': 'B7'}),
            (200, {'documentId': 'D2'}),
        ])
        with patcher:
            d1 = self.env['b2c.send'].create({'invoice_id': invoice1.id})
            d1._b2c_dispatch()
            d2 = self.env['b2c.send'].create({'invoice_id': invoice2.id})
            d2._b2c_dispatch()
        # now the batch status reports D1 ok, D2 rejected
        statuses = (200, {'documents': [
            {'documentId': 'D1', 'state': 'OK'},
            {'documentId': 'D2', 'state': 'REJECTED',
             'message': 'invalid personal identity number'}]})
        patcher2, calls2 = self._mock_client([statuses, statuses])
        with patcher2:
            self.provider._b2c_read_status(d1)
            self.provider._b2c_read_status(d2)
        self.assertEqual(d1.state, 'delivered')
        self.assertEqual(d2.state, 'failed')
        self.assertIn('invalid personal identity number', d2.last_error)

    # ── webhook ──────────────────────────────────────────────────────

    def test_12_webhook_valid_signature(self):
        self._pillar_file()
        raw = b'{"batch": "B1"}'
        sig = hmac.new(b's3cret', raw, hashlib.sha256).hexdigest()
        self.assertTrue(hmac.compare_digest(
            sig, hmac.new(b's3cret', raw, hashlib.sha256).hexdigest()))
        # the controller's verify logic
        from odoo.addons.edi_addoro_b2c.controllers.webhook import \
            AddoroWebhook
        self.assertTrue(AddoroWebhook._verify('s3cret', raw, sig))
        self.assertFalse(AddoroWebhook._verify('s3cret', raw, 'bad'))

    def test_13_terms_configured_not_assumed(self):
        invoice = self._invoice()
        self.company.b2c_terms_verified = False
        reasons = self.provider._b2c_check_terms(invoice)
        self.assertTrue(any(r[0] == 'terms_not_verified' for r in reasons))
        self.company.b2c_terms_verified = True
        self.company.b2c_min_lead_days = 0
        reasons = self.provider._b2c_check_terms(invoice)
        self.assertTrue(any(r[0] == 'lead_time_not_stated' for r in reasons))

    def test_14_credit_note_follows_configured_rule(self):
        invoice = self.env['account.move'].create({
            'move_type': 'out_refund', 'partner_id': self.partner.id,
            'invoice_date': '2026-12-01',
            'invoice_date_due': '2026-12-20'})
        self.company.b2c_credit_note_allowed = False
        dispatch = self.env['b2c.send'].create({'invoice_id': invoice.id})
        dispatch._b2c_dispatch()
        self.assertEqual(dispatch.state, 'blocked')
        self.assertEqual(dispatch.gate_reason, 'credit_note_not_allowed')
