# -*- coding: utf-8 -*-
"""Addoro (21grams AB) as consumer-invoicing provider.

- Look-up API = the gate's third source (only when it covers the country).
- Batch sending: initBatchUpload -> uploadBatch -> getBatchStatus, mapped
  to a per-document outcome on each dispatch (a batch may hold both
  accepted and rejected documents — the batch status alone is not enough).
- Webhook: status, validation errors and acknowledgements; signature
  verified, short answer, triggers a cron — never processes the payload
  in the controller.
- Terms are configured, not assumed.
"""

import logging

from odoo import _, fields, models
from odoo.exceptions import UserError

from .addoro_client import AddoroLookupMixin

_logger = logging.getLogger(__name__)

# Addoro batch document outcome -> our dispatch state
DOC_STATE = {
    'OK': 'delivered',
    'ACCEPTED': 'delivered',
    'DELIVERED': 'delivered',
    'ERROR': 'failed',
    'REJECTED': 'failed',
    'INVALID': 'failed',
}


class B2cProviderAddoro(models.Model):
    _inherit = 'b2c.provider'

    addoro_pillar_file = fields.Char(
        string="Pillar File",
        help="Path to the Salt-rendered pillar file with the Addoro "
             "credentials (username, password, webhook_secret).")
    addoro_base_url = fields.Char(
        string="Base URL", default='https://test.addoro.com',
        help="test.addoro.com for tests; the production URL when agreed.")
    addoro_batch_type = fields.Char(
        string="Batch Type", default='3L')
    addoro_webhook_token = fields.Char(
        string="Webhook Token",
        help="The public webhook path token: /edi_addoro_b2c/webhook/<token>.")

    def _addoro_is_addoro(self):
        self.ensure_one()
        return self.code == 'addoro_b2c'

    # ── the neutral contract: lookup ─────────────────────────────────

    def _b2c_lookup(self, partner):
        """Look-up the recipient's capability via Addoro.

        Returns `{channel, source, answered_at, raw}` or `{}` when Addoro
        has no answer. The gate only asks when the lookup covers the
        recipient's country (`lookup_countries`).
        """
        self.ensure_one()
        client = self.env['addoro.client']
        email = partner.email or None
        ssn = (partner.b2c_ssn or '').replace('-', '').strip() or None
        if not (ssn or email or partner.phone or partner.name):
            return {}
        try:
            data = client._addoro_lookup(
                self, ssn=ssn, email=email, phone=partner.phone,
                name=partner.name)
        except UserError as exc:
            _logger.info("Addoro lookup failed for %s: %s", partner.name, exc)
            return {}
        if not data:
            return {}
        channel = AddoroLookupMixin._channel_from_lookup(data)
        if not channel:
            return {}
        return {
            'channel': channel,
            'source': 'lookup',
            'answered_at': fields.Datetime.now(),
            'raw': data,
        }

    # ── batch sending ─────────────────────────────────────────────────

    def _b2c_send(self, invoice, channel):
        """Send one invoice through Addoro's batch model.

        initBatchUpload -> uploadBatch -> (later) getBatchStatus. The batch
        and document ids are stored on the dispatch so the outcome can be
        mapped back per document.
        """
        self.ensure_one()
        company = invoice.company_id
        client = self.env['addoro.client']
        xml = self._addoro_build_xml(invoice)
        batch_id = client._addoro_init_batch(
            self, batch_type=self.addoro_batch_type or '3L')
        status, data = client._addoro_upload_batch(
            self, batch_id, xml,
            '%s.xml' % (invoice.name or 'invoice').replace('/', '_'))
        if status not in (200, 201, 202):
            raise UserError(_(
                "Addoro uploadBatch failed (HTTP %(status)s): %(message)s "
                "code=%(code)s", status=status,
                message=data.get('message') or data,
                code=data.get('code') or data.get('errorCode')))
        doc_id = data.get('documentId') or data.get('document_id') or ''
        return {
            'provider_ref': '%s/%s' % (batch_id, doc_id) if doc_id else batch_id,
            'batch_id': str(batch_id),
            'document_id': str(doc_id) if doc_id else False,
            'channel': channel,
            'status': 'sent',
        }

    def _addoro_build_xml(self, invoice):
        """Build the invoice XML (the personal identity number as the endpoint).

        The XML schema for the consumer invoices is not verified (open
        question 3 in the design) — the same UBL shape as the Maventa driver
        is used until the contract is confirmed.
        """
        from xml.sax.saxutils import escape
        ssn = (invoice.partner_id.b2c_ssn or '').replace('-', '').strip()
        return (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Invoice xmlns="urn:oasis:names:specification:ubl:'
            'schema:xsd:Invoice-2">'
            '<cbc:ID xmlns:cbc="urn:oasis:names:specification:ubl:'
            'schema:xsd:CommonBasicComponents-2">{id}</cbc:ID>'
            '<cac:AccountingCustomerParty xmlns:cac="urn:oasis:names:'
            'specification:ubl:schema:xsd:CommonAggregateComponents-2">'
            '<cac:Party><cbc:EndpointID xmlns:cbc="urn:oasis:names:'
            'specification:ubl:schema:xsd:CommonBasicComponents-2" '
            'schemeID="0007">{ssn}</cbc:EndpointID>'
            '<cac:PartyName><cbc:Name xmlns:cbc="urn:oasis:names:'
            'specification:ubl:schema:xsd:CommonBasicComponents-2">{name}'
            '</cbc:Name></cac:PartyName></cac:Party>'
            '</cac:AccountingCustomerParty></Invoice>'.format(
                id=escape(invoice.name or ''), ssn=escape(ssn),
                name=escape(invoice.partner_id.name or ''))
        ).encode('utf-8')

    # ── status: batch -> per-document outcome ────────────────────────

    def _b2c_read_status(self, dispatch):
        """Read the batch status and map it to THIS dispatch's outcome.

        A batch can hold both accepted and rejected documents: the batch
        status alone is not enough — the per-document outcome applies.
        """
        self.ensure_one()
        if not dispatch.batch_id:
            return {}
        status, data = self.env['addoro.client']._addoro_batch_status(
            self, dispatch.batch_id)
        if status != 200:
            return {}
        documents = data.get('documents') or data.get('documentStatus')
        if isinstance(documents, dict):
            documents = [documents]
        if not documents:
            return {}
        # find this dispatch's document (document_id) if known, else the only
        own = dispatch.document_id
        picked = None
        for doc in documents:
            doc_id = str(doc.get('documentId') or doc.get('document_id') or '')
            if own and doc_id == str(own):
                picked = doc
                break
        if not picked and len(documents) == 1:
            picked = documents[0]
        if not picked:
            _logger.info("Addoro batch %s: no per-document outcome for %s",
                         dispatch.batch_id, own)
            return {}
        code = (picked.get('state') or picked.get('status')
                or picked.get('outcome') or '').upper()
        state = DOC_STATE.get(code)
        if not state:
            return {}
        vals = {'state': state, 'status_at': fields.Datetime.now()}
        if state == 'failed':
            vals['error_code'] = (picked.get('errorCode')
                                  or picked.get('code') or code)
            vals['last_error'] = (picked.get('message')
                                  or picked.get('reason') or code)
        dispatch.write(vals)
        dispatch._log('batch %s doc %s -> %s (%s)' % (
            dispatch.batch_id, own or '?', state,
            picked.get('message') or ''))
        return {'state': state, 'code': code}

    # ── terms are configured, not assumed ─────────────────────────────

    def _b2c_check_terms(self, invoice):
        """Addoro's terms — from the company configuration, never assumed.

        The neutral layer's gates already read the company's stated values
        (lead time, credit note, org number, OCR). Here the provider adds
        nothing that is not stated: if the terms are not verified, the
        provider is not usable.
        """
        self.ensure_one()
        company = invoice.company_id
        reasons = []
        if not company.b2c_terms_verified:
            reasons.append(('terms_not_verified',
                            'Addoro terms are not verified in the configuration'))
        if not company.b2c_min_lead_days:
            reasons.append(('lead_time_not_stated',
                            'The minimum lead time is not stated for Addoro'))
        return reasons

    # ── webhook-triggered processing ─────────────────────────────────

    def _addoro_trigger_processing(self):
        """Run by the webhook's cron: fetch statuses for sent dispatches.

        The webhook only triggers this; the payload is never processed in
        the controller. The cron also checks for dispatches with no status
        in the expected time (fallback when the webhook fails to arrive).
        """
        dispatches = self.env['b2c.send'].search([
            ('state', '=', 'sent'), ('batch_id', '!=', False)])
        for dispatch in dispatches:
            if dispatch.provider_id and dispatch.provider_id.code == 'addoro_b2c':
                dispatch.provider_id._b2c_read_status(dispatch)
        from datetime import timedelta
        deadline = fields.Datetime.now() - timedelta(hours=24)
        stale = self.env['b2c.send'].search([
            ('state', '=', 'sent'), ('status_at', '<=', deadline),
            ('batch_id', '!=', False)])
        for dispatch in stale:
            dispatch._log('no status within 24h — flagged')
        return True


class B2cSend(models.Model):
    _inherit = 'b2c.send'

    batch_id = fields.Char(string="Batch ID")
    document_id = fields.Char(string="Document ID")

    def _cron_addoro_status(self, job_count=50):
        """cron.task `addoro_b2c_status` — the fallback when the webhook is silent."""
        providers = self.env['b2c.provider'].search([
            ('code', '=', 'addoro_b2c'), ('active', '=', True)])
        for provider in providers:
            provider._addoro_trigger_processing()
        return True
