# -*- coding: utf-8 -*-
"""4b.1–4b.7 — the agreed exchange (D10–D11)."""

from datetime import date, timedelta

from odoo import fields

from odoo.exceptions import UserError
from odoo.tests.common import TransactionCase


class TestEdiExchangeAgreement(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context,
                                       tracking_disable=True))
        cls.partner_a = cls.env['res.partner'].create({'name': 'Kund A'})
        cls.partner_b = cls.env['res.partner'].create({'name': 'Kund B'})

    # ── 4b.1 one agreement per partner and direction ───────────────────

    def test_01_agreement_with_lines(self):
        agr = self.env['edi.exchange.agreement'].create({
            'name': 'Avtal A', 'partner_id': self.partner_a.id,
            'direction': 'out', 'version': 1, 'state': 'active',
            'line_ids': [(0, 0, {'business_event': 'order',
                                 'sequence': 10}),
                         (0, 0, {'business_event': 'order_acknowledgement',
                                 'sequence': 20}),
                         (0, 0, {'business_event': 'despatch_advice',
                                 'sequence': 30}),
                         (0, 0, {'business_event': 'invoice',
                                 'sequence': 40})],
        })
        self.assertEqual(len(agr.line_ids), 4)
        self.assertEqual(
            agr.line_ids.mapped('business_event'),
            ['order', 'order_acknowledgement', 'despatch_advice', 'invoice'])

    def test_02_version_unique_per_partner_direction(self):
        self.env['edi.exchange.agreement'].create({
            'name': 'A v1', 'partner_id': self.partner_a.id,
            'direction': 'out', 'version': 1, 'state': 'active'})
        from psycopg2 import IntegrityError
        with self.assertRaises(IntegrityError):
            self.env['edi.exchange.agreement'].create({
                'name': 'A v1 igen', 'partner_id': self.partner_a.id,
                'direction': 'out', 'version': 1, 'state': 'active'})
            self.env.flush_all()

    # ── 4b.2 two partners, different agreements ────────────────────────

    def test_03_partner_a_asks_order_ack_b_does_not(self):
        self.env['edi.exchange.agreement'].create({
            'name': 'A', 'partner_id': self.partner_a.id,
            'direction': 'out', 'version': 1, 'state': 'active',
            'line_ids': [(0, 0, {'business_event': 'order',
                                 'confirm_ask': True})]})
        A = self.env['edi.exchange.agreement']
        line_a = A._get_line(self.partner_a, 'order', 'out')
        line_b = A._get_line(self.partner_b, 'order', 'out')
        self.assertTrue(line_a)
        self.assertTrue(line_a.confirm_ask)
        self.assertFalse(line_b)

    def test_04_deviations_differ_per_partner(self):
        self.env['edi.exchange.agreement'].create({
            'name': 'A', 'partner_id': self.partner_a.id,
            'direction': 'out', 'version': 1, 'state': 'active',
            'line_ids': [(0, 0, {'business_event': 'order_acknowledgement',
                                 'included': True})]})
        self.env['edi.exchange.agreement'].create({
            'name': 'B', 'partner_id': self.partner_b.id,
            'direction': 'out', 'version': 1, 'state': 'active',
            'line_ids': [(0, 0, {'business_event': 'order_acknowledgement',
                                 'included': False,
                                 'deviation_note': 'Kunden vill inte ha '
                                                   'orderbekräftelse'})]})
        A = self.env['edi.exchange.agreement']
        a = A._get_line(self.partner_a, 'order_acknowledgement', 'out')
        b = A._get_line(self.partner_b, 'order_acknowledgement', 'out')
        self.assertTrue(a.included)
        self.assertFalse(b.included)
        self.assertIn('orderbekräftelse', b.deviation_note)

    # ── 4b.3 implicit acceptance + timeout ─────────────────────────────

    def test_05_silence_is_acceptance_with_timeout(self):
        agr = self.env['edi.exchange.agreement'].create({
            'name': 'A', 'partner_id': self.partner_a.id,
            'direction': 'out', 'version': 1, 'state': 'active',
            'line_ids': [(0, 0, {
                'business_event': 'order', 'confirm_ask': True,
                'implicit_acceptance': True, 'timeout_minutes': 60})]})
        line = agr.line_ids[0]
        self.assertTrue(line.implicit_acceptance)
        self.assertEqual(line.timeout_minutes, 60)
        from datetime import datetime
        start = datetime(2026, 12, 23, 10, 0, 0)
        self.assertEqual(line._timeout_deadline(start),
                         datetime(2026, 12, 23, 11, 0, 0))

    # ── 4b.4 omitted step ──────────────────────────────────────────────

    def test_06_omitted_step_has_note(self):
        agr = self.env['edi.exchange.agreement'].create({
            'name': 'A', 'partner_id': self.partner_a.id,
            'direction': 'out', 'version': 1, 'state': 'active',
            'line_ids': [(0, 0, {
                'business_event': 'order_acknowledgement',
                'included': False,
                'deviation_note': 'Avtalat bort steg'})]})
        line = AgrLine = agr.line_ids[0]
        self.assertFalse(line.included)
        self.assertTrue(line.deviation_note)

    # ── 4b.5 condition domain ──────────────────────────────────────────

    def test_07_condition_controls_the_step(self):
        line = self.env['edi.exchange.agreement.line'].create({
            'agreement_id': self.env['edi.exchange.agreement'].create({
                'name': 'C', 'partner_id': self.partner_a.id,
                'direction': 'out', 'version': 1,
                'state': 'active'}).id,
            'business_event': 'order',
            'condition_domain': "[('name', '=', 'S00123')]",
        })
        order = self.env['account.move'].create({
            'move_type': 'out_invoice',
            'partner_id': self.partner_a.id,
        })
        order.name = 'S00123'
        self.assertTrue(line.applies_to(order))
        order2 = self.env['account.move'].create({
            'move_type': 'out_invoice',
            'partner_id': self.partner_a.id,
        })
        order2.name = 'S00999'
        self.assertFalse(line.applies_to(order2))

    def test_08_bad_condition_raises_not_silent(self):
        line = self.env['edi.exchange.agreement.line'].create({
            'agreement_id': self.env['edi.exchange.agreement'].create({
                'name': 'D', 'partner_id': self.partner_a.id,
                'direction': 'out', 'version': 1,
                'state': 'active'}).id,
            'business_event': 'order',
            'condition_domain': "[('nonexistent_field', '=', 1)]",
        })
        order = self.env['account.move'].create({
            'move_type': 'out_invoice',
            'partner_id': self.partner_a.id})
        from odoo.exceptions import UserError as UE
        with self.assertRaises(UE):
            with self.cr.savepoint():
                line.applies_to(order)

    def test_09_condition_without_document_raises(self):
        line = self.env['edi.exchange.agreement.line'].create({
            'agreement_id': self.env['edi.exchange.agreement'].create({
                'name': 'E', 'partner_id': self.partner_a.id,
                'direction': 'out', 'version': 1,
                'state': 'active'}).id,
            'business_event': 'order',
            'condition_domain': "[('name', '=', 'X')]"})
        with self.assertRaises(UserError):
            line.applies_to(None)

    # ── 4b.6 versioning ────────────────────────────────────────────────

    def test_10_new_version_keeps_old(self):
        agr = self.env['edi.exchange.agreement'].create({
            'name': 'A', 'partner_id': self.partner_a.id,
            'direction': 'out', 'version': 1, 'state': 'active',
            'valid_from': date(2026, 1, 1),
            'line_ids': [(0, 0, {'business_event': 'order',
                                 'confirm_ask': True})]})
        agr.action_new_version()
        self.assertEqual(agr.version, 1)
        self.assertEqual(agr.state, 'superseded')
        new = self.env['edi.exchange.agreement'].search([
            ('partner_id', '=', self.partner_a.id), ('version', '=', 2)])
        self.assertTrue(new)
        self.assertEqual(len(new.line_ids), 1)

    def test_11_version_applies_by_date(self):
        old = self.env['edi.exchange.agreement'].create({
            'name': 'A v1', 'partner_id': self.partner_a.id,
            'direction': 'out', 'version': 1, 'state': 'active',
            'valid_from': date(2026, 1, 1), 'valid_to': date(2026, 6, 30),
        })
        new = self.env['edi.exchange.agreement'].create({
            'name': 'A v2', 'partner_id': self.partner_a.id,
            'direction': 'out', 'version': 2, 'state': 'active',
            'valid_from': date(2026, 7, 1),
        })
        A = self.env['edi.exchange.agreement']
        self.assertEqual(A._get_agreement(self.partner_a, 'out',
                                          date(2026, 3, 15)), old)
        self.assertEqual(A._get_agreement(self.partner_a, 'out',
                                          date(2026, 9, 15)), new)

    def test_12_direction_both_matches_out(self):
        agr = self.env['edi.exchange.agreement'].create({
            'name': 'AB', 'partner_id': self.partner_a.id,
            'direction': 'both', 'version': 1, 'state': 'active',
            'valid_from': date(2026, 1, 1)})
        self.assertEqual(
            self.env['edi.exchange.agreement']._get_agreement(
                self.partner_a, 'out', date(2026, 5, 1)), agr)

    def test_13_draft_agreement_is_not_used(self):
        self.env['edi.exchange.agreement'].create({
            'name': 'Draft', 'partner_id': self.partner_b.id,
            'direction': 'out', 'version': 1, 'state': 'draft',
            'valid_from': date(2026, 1, 1)})
        self.assertFalse(self.env['edi.exchange.agreement']._get_agreement(
            self.partner_b, 'out', date(2026, 5, 1)))

    # ── 4b.7 link to the agreement ─────────────────────────────────────

    def test_14_agreement_link_is_visible(self):
        agr = self.env['edi.exchange.agreement'].create({
            'name': 'A', 'partner_id': self.partner_a.id,
            'direction': 'out', 'version': 1, 'state': 'active',
            'agreement_model': 'res.partner',
            'agreement_res_id': self.partner_a.id})
        self.assertEqual(agr.agreement_reference, self.partner_a)
        self.assertIn('v1', agr.display_name)

    # ── 4b.2/4b.4 flow decision ────────────────────────────────────────

    def test_15_step_applies_only_for_partner_a(self):
        self.env['edi.exchange.agreement'].create({
            'name': 'A', 'partner_id': self.partner_a.id,
            'direction': 'out', 'version': 1, 'state': 'active',
            'line_ids': [(0, 0, {'business_event': 'order_acknowledgement',
                                 'included': True})]})
        self.env['edi.exchange.agreement'].create({
            'name': 'B', 'partner_id': self.partner_b.id,
            'direction': 'out', 'version': 1, 'state': 'active',
            'line_ids': [(0, 0, {'business_event': 'order_acknowledgement',
                                 'included': False,
                                 'deviation_note': 'utan ORDRSP'})]})
        A = self.env['edi.exchange.agreement']
        self.assertTrue(A._should_step(self.partner_a,
                                       'order_acknowledgement'))
        self.assertFalse(A._should_step(self.partner_b,
                                        'order_acknowledgement'))

    def test_16_omitted_step_skips_to_despatch(self):
        """Order → (no acknowledgement) → despatch advice."""
        agr = self.env['edi.exchange.agreement'].create({
            'name': 'B', 'partner_id': self.partner_b.id,
            'direction': 'out', 'version': 1, 'state': 'active',
            'line_ids': [(0, 0, {'business_event': 'order',
                                 'sequence': 10}),
                         (0, 0, {'business_event':
                                 'order_acknowledgement',
                                 'included': False,
                                 'deviation_note': 'hoppas över'}),
                         (0, 0, {'business_event': 'despatch_advice',
                                 'sequence': 20})]})
        A = self.env['edi.exchange.agreement']
        steps = [l for l in agr.line_ids.sorted('sequence')
                 if A._should_step(self.partner_b, l.business_event)]
        self.assertEqual([s.business_event for s in steps],
                         ['order', 'despatch_advice'])

    # ── 4b.3 implicit acceptance writes an event ───────────────────────

    def test_17_implicit_acceptance_after_timeout(self):
        from datetime import datetime, timedelta
        agr = self.env['edi.exchange.agreement'].create({
            'name': 'A', 'partner_id': self.partner_a.id,
            'direction': 'out', 'version': 1, 'state': 'active',
            'line_ids': [(0, 0, {
                'business_event': 'order', 'confirm_ask': True,
                'implicit_acceptance': True, 'timeout_minutes': 60})]})
        env = self.env['edi.envelope'].create({
            'name': 'ORD-1', 'receiver': self.partner_a.id,
            'sender': self.env.company.partner_id.id, 'type': 'none'})
        env._add_event('submitted', 'call', occurred_at=(
            fields.Datetime.now() - timedelta(minutes=61)))
        agr._apply_implicit_acceptance(env)
        self.assertIn('recipient_acknowledged',
                      env.event_ids.mapped('kind'))
        implicit = env.event_ids.filtered(
            lambda e: e.kind == 'recipient_acknowledged')
        self.assertIn('implicit', implicit[0].raw or '')

    def test_18_explicit_reply_blocks_implicit_acceptance(self):
        from datetime import timedelta
        agr = self.env['edi.exchange.agreement'].create({
            'name': 'A', 'partner_id': self.partner_a.id,
            'direction': 'out', 'version': 1, 'state': 'active',
            'line_ids': [(0, 0, {
                'business_event': 'order', 'confirm_ask': True,
                'implicit_acceptance': True, 'timeout_minutes': 60})]})
        env = self.env['edi.envelope'].create({
            'name': 'ORD-2', 'receiver': self.partner_a.id,
            'sender': self.env.company.partner_id.id, 'type': 'none'})
        env._add_event('submitted', 'call', occurred_at=(
            fields.Datetime.now() - timedelta(minutes=120)))
        env._add_event('recipient_rejected', 'receipt',
                       raw={'response_code': 'RE'})
        agr._apply_implicit_acceptance(env)
        kinds = env.event_ids.mapped('kind')
        self.assertNotIn('recipient_acknowledged', kinds)

    def test_19_no_timeout_no_implicit_event(self):
        from datetime import timedelta
        agr = self.env['edi.exchange.agreement'].create({
            'name': 'A', 'partner_id': self.partner_a.id,
            'direction': 'out', 'version': 1, 'state': 'active',
            'line_ids': [(0, 0, {
                'business_event': 'order', 'confirm_ask': True,
                'implicit_acceptance': True, 'timeout_minutes': 60})]})
        env = self.env['edi.envelope'].create({
            'name': 'ORD-3', 'receiver': self.partner_a.id,
            'sender': self.env.company.partner_id.id, 'type': 'none'})
        env._add_event('submitted', 'call', occurred_at=(
            fields.Datetime.now() - timedelta(minutes=30)))
        agr._apply_implicit_acceptance(env)
        self.assertNotIn('recipient_acknowledged',
                         env.event_ids.mapped('kind'))
