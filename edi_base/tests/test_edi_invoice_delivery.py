# -*- coding: utf-8 -*-

import base64

from odoo import Command
from odoo.tests.common import TransactionCase


class TestEdiInvoiceDelivery(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True))
        cls.partner = cls.env['res.partner'].create({
            'name': 'Invoice Receiver', 'email': 'invoice@example.com'})
        cls.email_channel = cls.env.ref('edi_base.edi_channel_email')
        cls.transport = cls.env['edi.transport'].create({
            'name': 'Email transport',
            'channel_id': cls.email_channel.id,
            'transport_type': 'email',
        })
        for mtype in ('invoice',):
            cls.env['edi.transport.format'].create({
                'transport_id': cls.transport.id,
                'message_type': mtype,
                'format': 'pdf',
                'mimetype': 'application/pdf',
            })
        cls.env['res.partner.delivery.capability'].create({
            'partner_id': cls.partner.id,
            'channel_id': cls.email_channel.id,
            'key': cls.partner.email,
        })
        cls.env.company.delivery_channel_priority = 'email'
        # batch sending requires the cron flag in the test DB
        cls.env.ref('account.ir_cron_account_move_send').sudo().active = True

    def _invoice(self):
        journal = self.env['account.journal'].search(
            [('type', '=', 'sale'), ('company_id', '=', self.env.company.id)], limit=1)
        move = self.env['account.move'].create({
            'move_type': 'out_invoice',
            'partner_id': self.partner.id,
            'journal_id': journal.id,
            'invoice_line_ids': [Command.create({
                'name': 'Line', 'quantity': 1, 'price_unit': 100,
            })],
        })
        move.action_post()
        return move

    def _payment_mail(self, move):
        return self.env['mail.mail'].create({
            'subject': 'Invoice %s' % move.name,
            'email_to': self.partner.email,
            'recipient_ids': [(4, self.partner.id)],
            'body_html': '<p>Hi</p>',
            'model': 'account.move',
            'res_id': move.id,
            'attachment_ids': [(0, 0, {
                'name': 'invoice.pdf', 'datas': base64.b64encode(b'%PDF-1.4')})],
        })

    # 7.2 — batch queues an envelope; single manual send is immediate
    def test_28_batch_queues_envelope(self):
        move = self._invoice()
        wizard = self.env['account.move.send.batch.wizard'].with_context(
            active_model='account.move', active_ids=move.ids,
        ).create({})
        wizard.action_send_and_print()
        envelope = self.env['edi.envelope'].search([
            ('res_model', '=', 'account.move'), ('res_id', '=', move.id)])
        self.assertTrue(envelope)
        self.assertEqual(envelope.queue_state, 'queued')
        # still queued: cron has not run yet
        self.assertEqual(envelope.delivery_state, 'none')

    def test_28b_single_send_is_immediate(self):
        move = self._invoice()
        envelope = move._queue_delivery_envelopes(synchronous=True)
        self.assertTrue(envelope)
        self.assertEqual(envelope.queue_state, 'accepted')

    # 7b.1 — email channel: PDF to recipient email, submitted, no ack
    def test_29_email_channel_submitted(self):
        envelope = self.env['edi.envelope'].create({
            'name': 'Email invoice',
            'receiver': self.partner.id,
            'channel_id': self.email_channel.id,
            'transport_id': self.transport.id,
            'message_type': 'invoice',
        })
        resp = self.env['edi.transport'].browse(self.transport.id).resolve(self.partner)
        self.assertEqual(resp['recipient_key'], self.partner.email)
        self.assertTrue(resp['reachable'])

    def _email_envelope(self, move):
        move.invoice_pdf_report_id = self.env['ir.attachment'].create({
            'name': 'invoice.pdf', 'datas': base64.b64encode(b'%PDF-1.4')})
        return self.env['edi.envelope'].create({
            'name': 'Email invoice',
            'res_model': 'account.move', 'res_id': move.id,
            'receiver': self.partner.id,
            'channel_id': self.email_channel.id,
            'transport_id': self.transport.id,
            'message_type': 'invoice',
            'message_ids': [(0, 0, {
                'name': move.name, 'message_type': 'invoice',
                'res_model': 'account.move', 'res_id': move.id})],
        })

    # 7b.1 — email channel: PDF to the recipient's address, submitted, no ack
    def test_29_email_channel_submitted(self):
        move = self._invoice()
        envelope = self._email_envelope(move)
        mail = self._payment_mail(move)
        mail.write({'state': 'sent', 'message_id': '<abc@test>'})
        self.env['edi.envelope']._cron_process_queue()
        self.assertEqual(envelope.queue_state, 'accepted')
        self.assertEqual(envelope.mimetype, 'application/pdf')
        submitted = envelope.event_ids.filtered(lambda e: e.kind == 'submitted')
        self.assertTrue(submitted)
        self.assertIn('<abc@test>', submitted[0].raw)
        # email has no channel acknowledgment (D16)
        self.assertFalse(envelope.event_ids.filtered(
            lambda e: e.kind == 'recipient_acknowledged'))
        self.assertEqual(envelope.delivery_state, 'submitted')

    # 7b.1b — the mail's technical failure is copied into the log
    def test_30_email_failure_in_log(self):
        move = self._invoice()
        envelope = self._email_envelope(move)
        mail = self._payment_mail(move)
        mail.write({'state': 'exception', 'failure_reason': 'SMTP 550 rejected'})
        self.env['edi.envelope']._cron_process_queue()
        self.assertEqual(envelope.queue_state, 'failed')
        failed = envelope.event_ids.filtered(lambda e: e.kind == 'confirmed_failed')
        self.assertTrue(failed)
        self.assertIn('SMTP 550 rejected', failed[-1].error_text)
        self.assertIn('SMTP 550 rejected', failed[-1].raw)

    # 7b.1c — the envelope icon on the invoice reflects the state
    def test_31_invoice_icon_and_event_button(self):
        move = self._invoice()
        envelope = self.env['edi.envelope'].create({
            'name': 'Icon check',
            'res_model': 'account.move', 'res_id': move.id,
            'receiver': self.partner.id,
            'channel_id': self.email_channel.id,
            'transport_id': self.transport.id,
            'message_type': 'invoice',
        })
        self.assertEqual(move.delivery_state, 'queued')
        envelope._add_event('confirmed_failed', 'call', raw='boom')
        self.env.invalidate_all()
        self.assertEqual(move.delivery_state, 'confirmed_failed')
        action = move.action_open_delivery_events()
        self.assertEqual(action['res_model'], 'edi.envelope')
        self.assertEqual(action['res_id'], envelope.id)

    # 7b.3 — failed list is a view over the envelopes
    def test_32_failed_list_action(self):
        action = self.env.ref('edi_base.action_open_edi_envelope_failed_view')
        self.assertEqual(action.res_model, 'edi.envelope')
        self.assertIn("queue_state", action.domain)
        self.assertIn("failed", action.domain)
        menu = self.env.ref('edi_base.edi_envelope_failed')
        self.assertEqual(menu.action, action)
