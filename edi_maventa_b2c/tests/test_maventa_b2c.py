# -*- coding: utf-8 -*-
"""Maventa B2C driver — tests against the mocked HTTP interface.

The B2C-SE route does not exist in Maventa's test environment; tests run
against the documented response contracts.
"""

from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests.common import TransactionCase


class TestMaventaB2c(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context,
                                       tracking_disable=True))
        cls.env['maventa.client']._token_cache.clear()
        cls.company = cls.env.company
        cls.company.write({
            'b2c_terms_verified': True,
            'b2c_min_lead_days': 3,
            'b2c_credit_note_allowed': False,
            'b2c_account_ocr': True,
            'company_registry': '5566778899',
        })
        cls.provider = cls.env.ref('edi_maventa_b2c.b2c_provider_maventa')
        cls.company.b2c_provider_id = cls.provider.id
        cls.partner = cls.env['res.partner'].create({
            'name': 'Konsument M', 'b2c_ssn': '199001011234',
            'email': 'konsument@example.se',
            'country_id': cls.env.ref('base.se').id})

    def setUp(self):
        super().setUp()
        self.env['maventa.client']._token_cache.clear()

    def _invoice(self, move_type='out_invoice', due='2026-12-20'):
        return self.env['account.move'].create({
            'move_type': move_type, 'partner_id': self.partner.id,
            'invoice_date': '2026-12-01', 'invoice_date_due': due,
            'invoice_line_ids': [(0, 0, {'quantity': 1.0,
                                         'price_unit': 100.0,
                                         'name': 'Tjänst'})]})

    def _mock_client(self, responses):
        """Patch `_request` with a list of (status, data) answers in order."""
        calls = []

        def fake_request(client, provider, method, url, data=None,
                         content_type=None, token=None, auth=True):
            calls.append({'method': method, 'url': url, 'data': data,
                          'token': token, 'content_type': content_type})
            return responses.pop(0) if responses else (200, {})

        return patch.object(
            type(self.env['maventa.client']), '_request', fake_request), calls

    # ── token / retry ─────────────────────────────────────────────────

    def test_01_token_cached_per_connection(self):
        self.provider.pillar_file = '/tmp/maventa_test.json'
        import json
        with open(self.provider.pillar_file, 'w') as fh:
            json.dump({'client_id': 'cid', 'client_secret': 'cs'},
                      fh)
        patcher, calls = self._mock_client([(200, {'access_token': 'tok1',
                                                   'expires_in': 3600})])
        with patcher:
            client = self.env['maventa.client']
            tok1 = client._get_token(self.provider)
            tok2 = client._get_token(self.provider)
        self.assertEqual(tok1, 'tok1')
        self.assertEqual(tok2, 'tok1')
        self.assertEqual(len(calls), 1)

    def test_02_missing_pillar_file_raises(self):
        self.provider.pillar_file = False
        with self.assertRaises(UserError):
            self.env['maventa.client']._get_token(self.provider)

    def test_03_expired_token_refreshes_once(self):
        self.provider.pillar_file = '/tmp/maventa_test.json'
        import json
        with open(self.provider.pillar_file, 'w') as fh:
            json.dump({'client_id': 'cid', 'client_secret': 'cs'}, fh)
        patcher, calls = self._mock_client([
            (200, {'access_token': 'tok1', 'expires_in': 3600}),
            (401, {'code': 'invalid_token', 'message': 'expired'}),
            (200, {'access_token': 'tok2', 'expires_in': 3600}),
            (200, {'id': 'inv-1'}),
        ])
        with patcher:
            status, data = self.env['maventa.client']._call(
                self.provider, 'GET', '/v1/invoices/inv-1')
        self.assertEqual(status, 200)
        self.assertEqual(data['id'], 'inv-1')
        # token call, 401, refresh, retry
        self.assertEqual(len(calls), 4)

    # ── send ──────────────────────────────────────────────────────────

    def test_04_send_returns_provider_ref(self):
        invoice = self._invoice()
        patcher, calls = self._mock_client([
            (200, {'access_token': 'tok1', 'expires_in': 3600}),
            (200, {'id': 'abc123'}),
        ])
        self.provider.pillar_file = '/tmp/maventa_test.json'
        import json
        with open(self.provider.pillar_file, 'w') as fh:
            json.dump({'client_id': 'cid', 'client_secret': 'cs'}, fh)
        with patcher:
            res = self.provider._b2c_send(invoice, 'einvoice')
        self.assertEqual(res['provider_ref'], 'abc123')
        # the XML carries the personnummer with schemeID 0007, not recipient_ssn
        xml = self.provider._maventa_build_xml(invoice).decode()
        self.assertIn('schemeID="0007"', xml)
        self.assertIn('199001011234', xml)
        self.assertNotIn('recipient_ssn', xml)

    def test_05_send_error_keeps_provider_code(self):
        invoice = self._invoice()
        patcher, calls = self._mock_client([
            (200, {'access_token': 'tok1', 'expires_in': 3600}),
            (400, {'code': 'INVALID_ACCOUNT',
                   'message': 'no such account'}),
        ])
        self.provider.pillar_file = '/tmp/maventa_test.json'
        import json
        with open(self.provider.pillar_file, 'w') as fh:
            json.dump({'client_id': 'cid', 'client_secret': 'cs'}, fh)
        with patcher:
            with self.assertRaises(UserError) as exc:
                self.provider._b2c_send(invoice, 'einvoice')
        self.assertIn('INVALID_ACCOUNT', str(exc.exception))

    # ── terms ────────────────────────────────────────────────────────

    def test_06_credit_note_blocked(self):
        invoice = self._invoice(move_type='out_refund')
        reasons = self.provider._b2c_check_terms(invoice)
        self.assertTrue(any(r[0] == 'credit_note_not_supported'
                            for r in reasons))

    def test_07_short_lead_time_blocked(self):
        invoice = self._invoice(due='2026-12-02')
        reasons = self.provider._b2c_check_terms(invoice)
        self.assertTrue(any(r[0] == 'lead_time_too_short'
                            for r in reasons))

    def test_08_foreign_org_number_blocked(self):
        self.company.company_registry = ''
        invoice = self._invoice()
        reasons = self.provider._b2c_check_terms(invoice)
        self.assertTrue(any(r[0] == 'not_swedish_org_number'
                            for r in reasons))

    # ── agreement ────────────────────────────────────────────────────

    def test_09_agreement_initiate_and_status(self):
        patcher, calls = self._mock_client([
            (200, {'access_token': 'tok1', 'expires_in': 3600}),
            (204, {}),
            (200, {'status': 'ACTIVE', 'fui': '5566778899.00002222222.FSPA.SE',
                   'agreement_id': 'agr-1'}),
        ])
        self.provider.pillar_file = '/tmp/maventa_test.json'
        import json
        with open(self.provider.pillar_file, 'w') as fh:
            json.dump({'client_id': 'cid', 'client_secret': 'cs'}, fh)
        with patcher:
            self.provider._maventa_initiate_agreement(
                self.company, '0000-2222-222', 'BankGiro')
            data = self.provider._maventa_agreement_status(self.company)
        self.assertEqual(data['status'], 'ACTIVE')
        self.assertEqual(self.provider.maventa_fui,
                         '5566778899.00002222222.FSPA.SE')

    # ── status from the action log ───────────────────────────────────

    def _dispatch(self):
        invoice = self._invoice()
        return self.env['b2c.send'].create({
            'invoice_id': invoice.id, 'provider_id': self.provider.id,
            'provider_ref': 'abc123', 'state': 'sent'})

    def test_10_status_from_actions(self):
        dispatch = self._dispatch()
        res = self.provider._maventa_apply_actions(dispatch, [
            {'type': 'SENT', 'channel': 'EINVOICE',
             'key': 'action_delivery_started', 'happened_at': '2026-12-24'},
            {'type': 'DELIVERED', 'channel': 'EINVOICE',
             'key': 'action_delivered', 'happened_at': '2026-12-24'}])
        self.assertEqual(dispatch.state, 'delivered')
        self.assertEqual(dispatch.channel, 'einvoice')
        self.assertEqual(res['state'], 'delivered')

    def test_11_status_error_maps_to_failed(self):
        dispatch = self._dispatch()
        self.provider._maventa_apply_actions(dispatch, [
            {'type': 'ERROR', 'channel': 'EINVOICE',
             'key': 'action_delivery_failed', 'happened_at': '2026-12-24'}])
        self.assertEqual(dispatch.state, 'failed')
        self.assertEqual(dispatch.error_code, 'action_delivery_failed')

    def test_12_reroute_to_email(self):
        dispatch = self._dispatch()
        patcher, calls = self._mock_client([
            (200, {'access_token': 'tok1', 'expires_in': 3600}),
            (200, {}),
        ])
        self.provider.pillar_file = '/tmp/maventa_test.json'
        import json
        with open(self.provider.pillar_file, 'w') as fh:
            json.dump({'client_id': 'cid', 'client_secret': 'cs'}, fh)
        with patcher:
            res = self.provider._b2c_reroute(dispatch, 'email')
        self.assertEqual(res['channel'], 'email')
        self.assertEqual(dispatch.channel, 'email')
        self.assertTrue(any('/reroute/email' in c['url'] for c in calls))

    def test_13_reroute_without_address_is_recorded(self):
        dispatch = self._dispatch()
        self.partner.email = False
        res = self.provider._b2c_reroute(dispatch, 'email')
        self.assertIn('error', res)
        self.assertIn('missing recipient address', dispatch.history)

    def test_14_cron_polls_status(self):
        dispatch = self._dispatch()
        patcher, calls = self._mock_client([
            (200, {'access_token': 'tok1', 'expires_in': 3600}),
            (200, [{'type': 'DELIVERED', 'channel': 'EINVOICE',
                    'key': 'action_delivered',
                    'happened_at': '2026-12-24'}]),
        ])
        self.provider.pillar_file = '/tmp/maventa_test.json'
        import json
        with open(self.provider.pillar_file, 'w') as fh:
            json.dump({'client_id': 'cid', 'client_secret': 'cs'}, fh)
        with patcher:
            self.env['b2c.send']._cron_maventa_status()
        self.assertEqual(dispatch.state, 'delivered')

    def test_15_fallback_order_and_disabled(self):
        """Fallback order from the neutral layer, disabled steps left out."""
        self.company.b2c_fallback_disabled = 'paper'
        order = self.partner._b2c_fallback_order(self.company)
        self.assertEqual(order, ['einvoice', 'mailbox', 'email'])

    def test_16_rejected_upload_marks_failed(self):
        """A rejected upload (dispatch pass) marks failed with the code kept."""
        invoice = self._invoice()
        self.partner.b2c_receives_einvoice = True
        dispatch = self.env['b2c.send'].create({
            'invoice_id': invoice.id, 'provider_id': self.provider.id})
        patcher, calls = self._mock_client([
            (200, {'access_token': 'tok1', 'expires_in': 3600}),
            (400, {'code': 'INVALID_FILE', 'message': 'bad xml'}),
        ])
        self.provider.pillar_file = '/tmp/maventa_test.json'
        import json
        with open(self.provider.pillar_file, 'w') as fh:
            json.dump({'client_id': 'cid', 'client_secret': 'cs'}, fh)
        with patcher:
            dispatch._b2c_dispatch()
        self.assertEqual(dispatch.state, 'failed')
        self.assertIn('INVALID_FILE', dispatch.last_error)

    def test_17_provider_swap_does_not_touch_sent(self):
        invoice = self._invoice()
        old = self.env['b2c.send'].create({
            'invoice_id': invoice.id, 'provider_id': self.provider.id,
            'state': 'sent', 'provider_ref': 'abc123'})
        other = self.env['b2c.provider'].create({
            'name': 'Andra', 'code': 'andra_b2c',
            'company_id': self.company.id})
        self.company.b2c_provider_id = other
        old.invalidate_recordset()
        self.assertEqual(old.state, 'sent')
        self.assertEqual(old.provider_id, self.provider)
        self.assertEqual(self.company._b2c_effective_provider(),
                         other)

    def test_18_two_providers_configured(self):
        other = self.env['b2c.provider'].create({
            'name': 'Andra', 'code': 'andra2_b2c',
            'company_id': self.company.id})
        self.company.b2c_provider_id = other
        self.assertEqual(self.company._b2c_effective_provider(), other)
        # customer override -> back to Maventa
        self.partner.b2c_provider_id = self.provider
        self.assertEqual(self.company._b2c_effective_provider(self.partner),
                         self.provider)

    def test_19_onboarding_ocr_refused(self):
        self.company.b2c_account_ocr = False
        reasons = self.provider._maventa_validate_onboarding(
            self.company, '0000222222', 'BankGiro')
        self.assertTrue(any(r[0] == 'account_not_ocr' for r in reasons))

    def test_20_onboarding_ok(self):
        reasons = self.provider._maventa_validate_onboarding(
            self.company, '0000222222', 'BankGiro')
        self.assertFalse([r for r in reasons if r[0] == 'account_not_ocr'])

    def test_21_attachment_size_rule(self):
        xml = b'x' * 1000
        ok, action = self.provider._maventa_attachment_rule(xml, 0)
        self.assertTrue(ok)
        self.assertEqual(action, 'send')
        # over 10 MB: drop attachments if the invoice itself fits
        ok, action = self.provider._maventa_attachment_rule(
            xml, 11 * 1024 * 1024)
        self.assertTrue(ok)
        self.assertEqual(action, 'drop_attachments')
        # invoice alone too large -> fallback
        ok, action = self.provider._maventa_attachment_rule(
            b'x' * (11 * 1024 * 1024), 0)
        self.assertFalse(ok)
        self.assertEqual(action, 'fallback')

    def test_22_disabled_routes(self):
        self.company.b2c_fallback_disabled = 'email,paper'
        routes = self.provider._maventa_disabled_routes(self.company)
        self.assertEqual(sorted(routes), ['EMAIL', 'PRINT'])
