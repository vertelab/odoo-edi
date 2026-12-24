# -*- coding: utf-8 -*-
"""4.1–4.2 — acknowledgement rules (Bots confirmrule pattern, D8)."""

from odoo.tests.common import TransactionCase


class TestEdiConfirmRule(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context,
                                       tracking_disable=True))
        cls.partner_a = cls.env['res.partner'].create({'name': 'Partner A'})
        cls.partner_x = cls.env['res.partner'].create({'name': 'Partner X'})
        cls.route = cls.env['edi.route'].create({'route_type': 'generic'})
        cls.channel = cls.env['edi.channel'].create({
            'code': 'test_ch', 'name': 'Test Channel'})

    def test_01_include_all_except_partner_x(self):
        """'Ask order acknowledgement for all except partner X'."""
        Rule = self.env['edi.confirm.rule']
        Rule.create({
            'confirmtype': 'ask-order-response', 'ruletype': 'all',
            'sequence': 1})
        Rule.create({
            'confirmtype': 'ask-order-response', 'ruletype': 'topartner',
            'topartner_id': self.partner_x.id, 'negativerule': True,
            'sequence': 100})
        self.assertTrue(Rule.check_confirmrules(
            'ask-order-response', topartner_id=self.partner_a.id))
        self.assertFalse(Rule.check_confirmrules(
            'ask-order-response', topartner_id=self.partner_x.id))

    def test_02_no_rule_means_no(self):
        self.assertFalse(self.env['edi.confirm.rule'].check_confirmrules(
            'send-order-response', topartner_id=self.partner_a.id))

    def test_03_rule_by_channel(self):
        Rule = self.env['edi.confirm.rule']
        Rule.create({
            'confirmtype': 'send-peppol-mlr', 'ruletype': 'channel',
            'channel_id': self.channel.id})
        self.assertTrue(Rule.check_confirmrules(
            'send-peppol-mlr', channel_id=self.channel.id))
        self.assertFalse(Rule.check_confirmrules(
            'send-peppol-mlr', channel_id=999999))

    def test_04_rule_by_route(self):
        Rule = self.env['edi.confirm.rule']
        Rule.create({
            'confirmtype': 'send-edifact-contrl', 'ruletype': 'route',
            'route_id': self.route.id})
        self.assertTrue(Rule.check_confirmrules(
            'send-edifact-contrl', route_id=self.route.id))

    def test_05_rule_by_messagetype(self):
        Rule = self.env['edi.confirm.rule']
        Rule.create({
            'confirmtype': 'ask-edifact-contrl', 'ruletype': 'messagetype',
            'message_type': 'ORDERS'})
        self.assertTrue(Rule.check_confirmrules(
            'ask-edifact-contrl', message_type='ORDERS'))
        self.assertFalse(Rule.check_confirmrules(
            'ask-edifact-contrl', message_type='INVOIC'))

    def test_06_inactive_rule_ignored(self):
        Rule = self.env['edi.confirm.rule']
        Rule.create({
            'confirmtype': 'ask-order-response', 'ruletype': 'all',
            'active': False})
        self.assertFalse(Rule.check_confirmrules('ask-order-response'))

    def test_07_confirmtype_isolation(self):
        Rule = self.env['edi.confirm.rule']
        Rule.create({
            'confirmtype': 'ask-order-response', 'ruletype': 'all'})
        self.assertTrue(Rule.check_confirmrules('ask-order-response'))
        self.assertFalse(Rule.check_confirmrules('send-order-response'))
