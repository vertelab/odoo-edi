# -*- coding: utf-8 -*-

from odoo import Command
from odoo.exceptions import UserError
from odoo.tests.common import TransactionCase


class TestEdiBotsLessons(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True))
        cls.partner = cls.env['res.partner'].create({
            'name': 'Bots Receiver', 'email': 'bots@example.com'})
        cls.channel = cls.env['edi.channel'].create({
            'code': 'bots_test', 'name': 'Bots Test Channel'})
        cls.transport = cls.env['edi.transport'].create({
            'name': 'Bots transport',
            'channel_id': cls.channel.id,
            'transport_type': 'test',
        })
        cls.env['edi.transport.format'].create({
            'transport_id': cls.transport.id,
            'message_type': 'invoice', 'format': 'json',
            'mimetype': 'application/json'})
        cls.env['res.partner.delivery.capability'].create({
            'partner_id': cls.partner.id,
            'channel_id': cls.channel.id,
            'key': cls.partner.email})
        cls.env.company.delivery_channel_priority = 'email'

    # 7c.1 — retry_from: the first run sends nothing old
    def test_33_retry_from_blocks_old_failures(self):
        self.env['ir.config_parameter'].sudo().set_param(
            'edi_base.retry_from', False)
        old = self.env['edi.envelope'].create({
            'name': 'Old failure',
            'receiver': self.partner.id,
            'channel_id': self.channel.id,
            'transport_id': self.transport.id,
            'queue_state': 'retry',
            'attempt_count': 1,
            'last_error': 'old error',
            'res_model': 'res.partner', 'res_id': self.partner.id,
        })
        # make the failure older than the start point
        self.env.cr.execute(
            "UPDATE edi_envelope SET write_date = now() - interval '2 days' WHERE id = %s",
            (old.id,))
        start = self.env['edi.envelope']._enable_automatic_retry()
        self.assertTrue(start)
        self.env['edi.envelope']._cron_process_queue()
        old.invalidate_recordset()
        self.assertEqual(old.queue_state, 'retry')
        # a new failure after the start point is picked up
        new = self.env['edi.envelope'].create({
            'name': 'New failure',
            'receiver': self.partner.id,
            'channel_id': self.channel.id,
            'transport_id': self.transport.id,
            'queue_state': 'retry',
            'attempt_count': 1,
            'last_error': 'new error',
        })
        self.env['edi.envelope']._cron_process_queue()
        new.invalidate_recordset()
        self.assertNotEqual(new.queue_state, 'retry')

    # 7c.2 — reference is searchable by invoice number
    def test_34_reference_searchable(self):
        journal = self.env['account.journal'].search(
            [('type', '=', 'sale'), ('company_id', '=', self.env.company.id)], limit=1)
        # l10n_se sets invoice_reference_model = se_ocr2; its implementation
        # lives in l10n_se, which is not loaded in the edi_base test registry.
        if 'invoice_reference_model' in journal._fields:
            journal.invoice_reference_model = 'odoo'
        move = self.env['account.move'].create({
            'move_type': 'out_invoice',
            'partner_id': self.partner.id,
            'journal_id': journal.id,
            'invoice_line_ids': [Command.create({
                'name': 'Line', 'quantity': 1, 'price_unit': 10})],
        })
        move.action_post()
        envelope = self.env['edi.envelope'].create({
            'name': 'By reference',
            'res_model': 'account.move', 'res_id': move.id,
            'receiver': self.partner.id,
            'channel_id': self.channel.id,
            'transport_id': self.transport.id,
        })
        found = self.env['edi.envelope'].search([('reference', '=', move.name)])
        self.assertIn(envelope, found)
        found2 = self.env['edi.envelope'].search(
            [('reference', 'ilike', move.name)])
        self.assertIn(envelope, found2)
        found3 = self.env['edi.envelope'].search(
            [('reference', '=', 'account.move,%s' % move.id)])
        self.assertIn(envelope, found3)

    # 7c.3 — XXE is rejected by defusedxml
    def test_35_defusedxml_rejects_xxe(self):
        xxe = b'<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><foo>&xxe;</foo>'
        xml_model = self.env['edi.xml.mixin']
        with self.assertRaises(UserError) as caught:
            xml_model._parse_xml(xxe)
        self.assertIn('rejected', str(caught.exception).lower())
        ok = xml_model._parse_xml(b'<foo><bar>1</bar></foo>')
        self.assertEqual(ok.tag, 'foo')

    # 7c.4 — different charset goes to different envelopes
    def test_36_charset_splits_envelopes(self):
        self.transport.envelope_limit = 0
        m1 = self.env['edi.message'].create({
            'name': 'U1', 'receiver': self.partner.id,
            'message_type': 'invoice', 'charset': 'utf-8'})
        m2 = self.env['edi.message'].create({
            'name': 'U2', 'receiver': self.partner.id,
            'message_type': 'invoice', 'charset': 'iso-8859-1'})
        e1 = self.env['edi.envelope']._queue_message(m1)
        e2 = self.env['edi.envelope']._queue_message(m2)
        self.assertNotEqual(e1, e2)
        self.assertEqual(e1.charset, 'utf-8')
        self.assertEqual(e2.charset, 'iso-8859-1')
        m3 = self.env['edi.message'].create({
            'name': 'U3', 'receiver': self.partner.id,
            'message_type': 'invoice', 'charset': 'utf-8'})
        e3 = self.env['edi.envelope']._queue_message(m3)
        self.assertEqual(e1, e3)
        self.assertEqual(len(e1.message_ids), 2)
