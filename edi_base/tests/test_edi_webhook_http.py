# -*- coding: utf-8 -*-

import json

from odoo.tests.common import HttpCase


class TestEdiWebhookHttp(HttpCase):
    """5.5 — the webhook endpoint answers 200 and writes a source='webhook'
    event, also for an unknown payload."""

    def test_23_webhook_post(self):
        envelope = self.env['edi.envelope'].create({'name': 'webhook http'})
        url = '/edi/envelope/webhook/%s' % envelope.id
        response = self.url_open(
            url, data=json.dumps({'code': 'AB'}), timeout=20,
            headers={'Content-Type': 'application/json'})
        self.assertEqual(response.status_code, 200)
        envelope.invalidate_recordset()
        event = envelope.event_ids[:1]
        self.assertTrue(event)
        self.assertEqual(event.source, 'webhook')
        self.assertEqual(event.kind, 'provider_accepted')
        self.assertEqual(event.raw, json.dumps({'code': 'AB'}))

        response2 = self.url_open(
            url, data='<not json>', timeout=20,
            headers={'Content-Type': 'application/json'})
        self.assertEqual(response2.status_code, 200)
        envelope.invalidate_recordset()
        unknown = envelope.event_ids.filtered(lambda e: e.kind == 'unknown')
        self.assertTrue(unknown)
        self.assertEqual(unknown[0].raw, '<not json>')
