# -*- coding: utf-8 -*-
"""3.1–3.3 — the shared message-type taxonomy (D7)."""

from odoo.tests.common import TransactionCase


class TestEdiMessageType(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context,
                                       tracking_disable=True))

    def test_01_order_has_both_tracks(self):
        mt = self.env['edi.message.type']._get_by_event('order')
        self.assertTrue(mt)
        self.assertEqual(mt.edifact_code, 'ORDERS')
        self.assertEqual(mt.peppol_urn,
                         'urn:fdc:peppol.eu:poacc:trns:order:3')

    def test_02_all_events_have_a_track(self):
        types = self.env['edi.message.type'].search([])
        self.assertGreaterEqual(len(types), 12)
        for mt in types:
            self.assertTrue(mt.edifact_code or mt.peppol_urn,
                            '%s has no track' % mt.business_event)

    def test_03_invoice_has_both_tracks(self):
        mt = self.env['edi.message.type']._get_by_event('invoice')
        self.assertEqual(mt.edifact_code, 'INVOIC')
        self.assertIn('peppol.eu:2017:poacc:billing:3.0', mt.peppol_urn)

    def test_04_from_format_name_edifact(self):
        mt = self.env['edi.message.type']._from_format_name('INVOIC:D:96A')
        self.assertEqual(mt.business_event, 'invoice')

    def test_05_from_format_name_peppol(self):
        mt = self.env['edi.message.type']._from_format_name(
            'urn:fdc:peppol.eu:poacc:trns:catalogue:3')
        self.assertEqual(mt.business_event, 'catalogue')

    def test_06_message_resolves_type_from_format(self):
        fmt = self.env['edi.message.format'].search(
            [('name', '=', 'INVOIC:D:96A')], limit=1)
        if not fmt:
            fmt = self.env['edi.message.format'].create(
                {'name': 'INVOIC:D:96A'})
        msg = self.env['edi.message'].create({
            'name': 'M1', 'message_format_id': fmt.id})
        self.assertEqual(msg._get_message_type().business_event, 'invoice')

    def test_07_message_type_id_wins_over_format(self):
        fmt = self.env['edi.message.format'].create(
            {'name': 'INVOIC:D:96A'})
        mt = self.env['edi.message.type']._get_by_event('credit_note')
        msg = self.env['edi.message'].create({
            'name': 'M2', 'message_format_id': fmt.id,
            'message_type_id': mt.id})
        self.assertEqual(msg._get_message_type().business_event,
                         'credit_note')

    # ── 3.2 route-based track choice ───────────────────────────────────

    def test_08_gs1_route_picks_edifact(self):
        mt = self.env['edi.message.type']._get_by_event('order')
        route = self.env['edi.route'].create({
            'route_type': 'GS1 EDIFACT'})
        fmt = self.env['edi.message.format'].create(
            {'name': 'ORDERS:D:96A'})
        self.env['edi.route.line'].create({
            'route_id': route.id, 'message_format_id': fmt.id})
        chosen = mt._format_for(route)
        self.assertEqual(chosen.name, 'ORDERS:D:96A')

    def test_09_peppol_route_picks_peppol(self):
        mt = self.env['edi.message.type']._get_by_event('order')
        route = self.env['edi.route'].create({
            'route_type': 'BIS Ordering 3.3 Outgoing'})
        fmt = self.env['edi.message.format'].create({
            'name': 'urn:fdc:peppol.eu:poacc:trns:order:3'})
        self.env['edi.route.line'].create({
            'route_id': route.id, 'message_format_id': fmt.id})
        chosen = mt._format_for(route)
        self.assertEqual(chosen.name,
                         'urn:fdc:peppol.eu:poacc:trns:order:3')
