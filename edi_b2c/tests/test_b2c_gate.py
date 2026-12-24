# -*- coding: utf-8 -*-
"""b2c_invoicing — the neutral layer: provider choice, gate, fallback, terms."""

from unittest.mock import patch

from odoo.tests.common import TransactionCase


class TestB2cInvoicing(TransactionCase):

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
        cls.provider = cls.env['b2c.provider'].create({
            'name': 'Test Provider', 'code': 'test_b2c',
            'company_id': cls.company.id})
        cls.company.b2c_provider_id = cls.provider.id
        cls.partner = cls.env['res.partner'].create({
            'name': 'Konsument A', 'b2c_ssn': '199001011234',
            'country_id': cls.env.ref('base.se').id})

    # ── provider choice ───────────────────────────────────────────────

    def test_01_effective_provider_company(self):
        self.assertEqual(
            self.company._b2c_effective_provider(self.partner),
            self.provider)

    def test_02_partner_override(self):
        p2 = self.env['b2c.provider'].create({
            'name': 'Other', 'code': 'other_b2c',
            'company_id': self.company.id})
        self.partner.b2c_provider_id = p2
        self.assertEqual(
            self.company._b2c_effective_provider(self.partner), p2)

    def test_03_no_provider(self):
        self.company.b2c_provider_id = False
        self.assertFalse(self.company._b2c_effective_provider(self.partner))

    def test_04_inactive_provider_never_chosen(self):
        self.provider.active = False
        # inactive providers are not picked: _b2c_provider_ready is False
        self.assertFalse(self.company._b2c_provider_ready())

    def test_05_terms_not_verified_blocks(self):
        self.company.b2c_terms_verified = False
        self.assertFalse(self.company._b2c_provider_ready())
        self.company.b2c_terms_verified = True
        self.assertTrue(self.company._b2c_provider_ready())

    # ── the gate ─────────────────────────────────────────────────────

    def test_06_gate_own_einvoice_flag(self):
        self.partner.write({'b2c_receives_einvoice': True})
        ans = self.partner._b2c_gate(company=self.company)
        self.assertEqual(ans['channel'], 'einvoice')
        self.assertEqual(ans['source'], 'flag')
        self.assertTrue(ans['reachable'])

    def test_07_gate_own_mailbox_flag(self):
        self.partner.write({'b2c_receives_mailbox': True})
        ans = self.partner._b2c_gate(company=self.company)
        self.assertEqual(ans['channel'], 'mailbox')
        self.assertEqual(ans['source'], 'flag')

    def test_08_gate_unknown_is_no(self):
        ans = self.partner._b2c_gate(company=self.company)
        self.assertFalse(ans['channel'])
        self.assertFalse(ans['reachable'])
        self.assertEqual(ans['source'], 'unknown')

    def test_09_gate_lookup_covering_country(self):
        """A provider lookup that covers SE is a source."""
        self.provider.write({
            'has_lookup': True, 'lookup_countries': 'SE,NO'})

        def fake_lookup(provider, partner):
            return {'channel': 'mailbox', 'source': 'lookup',
                    'answered_at': '2026-12-24 10:00:00',
                    'raw': 'yes'}

        with patch.object(type(self.provider), '_b2c_lookup', fake_lookup):
            ans = self.partner._b2c_gate(company=self.company)
        self.assertEqual(ans['channel'], 'mailbox')
        self.assertEqual(ans['source'], 'lookup')
        self.assertTrue(ans['reachable'])
        # source + time is saved on the partner
        self.assertEqual(self.partner.b2c_lookup_source, 'lookup')
        self.assertTrue(self.partner.b2c_lookup_at)

    def test_10_gate_lookup_not_covering_country_is_no_answer(self):
        """A lookup for NO is not an answer about a SE recipient."""
        self.provider.write({
            'has_lookup': True, 'lookup_countries': 'NO'})
        called = {'n': 0}

        def fake_lookup(partner):
            called['n'] += 1
            return {'channel': 'einvoice', 'source': 'lookup',
                    'answered_at': '2026-12-24 10:00:00', 'raw': 'yes'}

        with patch.object(type(self.provider), '_b2c_lookup', fake_lookup):
            ans = self.partner._b2c_gate(company=self.company)
        self.assertEqual(called['n'], 0)
        self.assertFalse(ans['channel'])
        self.assertEqual(ans['source'], 'unknown')

    def test_11_gate_lookup_no_answer_is_no(self):
        self.provider.write({
            'has_lookup': True, 'lookup_countries': 'SE'})
        with patch.object(type(self.provider), '_b2c_lookup',
                          lambda provider, partner: {}):
            ans = self.partner._b2c_gate(company=self.company)
        self.assertFalse(ans['channel'])
        self.assertFalse(ans['reachable'])
        self.assertEqual(ans['reason'], 'lookup_no_answer')

    def test_12_lookup_off_means_flag_only(self):
        ans = self.partner._b2c_gate(company=self.company,
                                     use_lookup=False)
        self.assertEqual(ans['source'], 'unknown')

    # ── fallback order ───────────────────────────────────────────────

    def test_13_fallback_order(self):
        self.assertEqual(
            self.partner._b2c_fallback_order(self.company),
            ['einvoice', 'mailbox', 'email', 'paper'])

    def test_14_fallback_disabled(self):
        self.company.b2c_fallback_disabled = 'email,paper'
        self.assertEqual(
            self.partner._b2c_fallback_order(self.company),
            ['einvoice', 'mailbox'])

    # ── terms ────────────────────────────────────────────────────────

    def test_15_valid_ssn(self):
        self.assertTrue(self.partner._b2c_valid_ssn())
        self.partner.b2c_ssn = '1234'
        self.assertFalse(self.partner._b2c_valid_ssn())

    def test_16_dispatch_blocks_without_provider(self):
        self.company.b2c_provider_id = False
        invoice = self.env['account.move'].create({
            'move_type': 'out_invoice', 'partner_id': self.partner.id,
            'invoice_date': '2026-12-01',
            'invoice_line_ids': [(0, 0, {'quantity': 1.0})]})
        dispatch = self.env['b2c.send'].create({'invoice_id': invoice.id})
        dispatch._b2c_dispatch()
        self.assertEqual(dispatch.state, 'blocked')
        self.assertEqual(dispatch.gate_reason, 'no_provider')

    def test_17_dispatch_blocks_on_credit_note(self):
        invoice = self.env['account.move'].create({
            'move_type': 'out_refund', 'partner_id': self.partner.id,
            'invoice_date': '2026-12-01',
            'invoice_date_due': '2026-12-20'})
        dispatch = self.env['b2c.send'].create({'invoice_id': invoice.id})
        dispatch._b2c_dispatch()
        self.assertEqual(dispatch.state, 'blocked')
        self.assertEqual(dispatch.gate_reason,
                         'credit_note_not_allowed')

    def test_18_dispatch_blocks_on_short_lead_time(self):
        invoice = self.env['account.move'].create({
            'move_type': 'out_invoice', 'partner_id': self.partner.id,
            'invoice_date': '2026-12-01',
            'invoice_date_due': '2026-12-02'})
        dispatch = self.env['b2c.send'].create({'invoice_id': invoice.id})
        dispatch._b2c_dispatch()
        self.assertEqual(dispatch.state, 'blocked')
        self.assertEqual(dispatch.gate_reason, 'lead_time_too_short')

    def test_19_dispatch_blocks_without_ocr_account(self):
        self.company.b2c_account_ocr = False
        invoice = self.env['account.move'].create({
            'move_type': 'out_invoice', 'partner_id': self.partner.id,
            'invoice_date': '2026-12-01',
            'invoice_date_due': '2026-12-20'})
        dispatch = self.env['b2c.send'].create({'invoice_id': invoice.id})
        dispatch._b2c_dispatch()
        self.assertEqual(dispatch.state, 'blocked')
        self.assertEqual(dispatch.gate_reason, 'payment_account_not_ocr')

    def test_20_dispatch_blocks_without_ssn(self):
        p = self.env['res.partner'].create({'name': 'Ingen SSN'})
        invoice = self.env['account.move'].create({
            'move_type': 'out_invoice', 'partner_id': p.id,
            'invoice_date': '2026-12-01',
            'invoice_date_due': '2026-12-20'})
        dispatch = self.env['b2c.send'].create({'invoice_id': invoice.id})
        dispatch._b2c_dispatch()
        self.assertEqual(dispatch.state, 'blocked')
        self.assertEqual(dispatch.gate_reason, 'no_valid_ssn')
