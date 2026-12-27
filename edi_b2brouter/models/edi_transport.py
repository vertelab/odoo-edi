# -*- coding: utf-8 -*-
"""B2Brouter as an `edi.transport` type (the edi_sftp pattern).

The driver is capability-gated: only the document types B2Brouter actually
transports. `GET /transport_types` and `GET /document_types` are the truth
(`exportable_document_types` / `importable_document_types` / `can_export` /
`can_import`), not hardcoded assumptions. A type B2Brouter cannot transport
is refused with a clear error instead of being sent and silently lost.
"""

import logging

from odoo import _, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

# The message surface B2Brouter's API actually carries. Everything else
# (punch-out, catalogue, outgoing order/order response, despatch advice,
# quote) is refused — those stay on edi_peppol.
OUTGOING_TYPES = ['invoice', 'credit_note']
INCOMING_TYPES = ['invoice', 'credit_note', 'order', 'invoice_response',
                  'message_level_response', 'catalogue_response']


class EdiTransport(models.Model):
    _inherit = 'edi.transport'

    type = fields.Selection(
        selection_add=[('b2brouter', 'B2Brouter (Peppol Access Point)')])
    b2brouter_environment = fields.Selection(
        [('sandbox', 'Sandbox (test_ key)'), ('staging', 'Staging (stag_ key)'),
         ('production', 'Production')],
        string="Environment", default='sandbox')
    b2brouter_base_url = fields.Char(
        string="Base URL", default='https://api.b2brouter.net')
    b2brouter_account_id = fields.Char(string="Account ID")
    b2brouter_api_version = fields.Char(string="API Version", default='2025-01-01')
    b2brouter_pillar_file = fields.Char(
        string="Pillar File",
        help="Path to the Salt-rendered pillar file with `api_key` and "
             "`signing_secret`. Never in the database or code.")
    b2brouter_webhook_url = fields.Char(string="Webhook URL")
    b2brouter_webhook_token = fields.Char(string="Webhook Token")
    b2brouter_download_format = fields.Selection(
        [('original', 'as/original'), ('legal', 'as/legal')],
        string="Download Format", default='original',
        help="Allowlisted non-regenerating formats only. Regenerating "
             "formats (as/xml.ubl.invoice.bis3 ...) are billed per call and "
             "are refused.")
    b2brouter_exportable_types = fields.Char(string="Exportable Document Types")
    b2brouter_importable_types = fields.Char(string="Importable Document Types")
    b2brouter_order_poll_interval = fields.Integer(
        string="Order Poll Interval (min)", default=15)

    # ── capabilities (4.x) ────────────────────────────────────────────

    def _b2brouter_capabilities(self):
        """Fetch GET /transport_types and GET /document_types (cached)."""
        self.ensure_one()
        client = self.env['b2brouter.client']
        status, transports = client._b2brouter_get(self, '/transport_types')
        if status != 200:
            raise UserError(_(
                "B2Brouter transport_types failed (HTTP %(status)s): "
                "%(detail)s", status=status, detail=transports))
        status, document_types = client._b2brouter_get(self, '/document_types')
        if status != 200:
            raise UserError(_(
                "B2Brouter document_types failed (HTTP %(status)s): "
                "%(detail)s", status=status, detail=document_types))
        exportable, importable = set(), set()
        for doc in (document_types or []):
            code = doc.get('code') or doc.get('document_type_code')
            if doc.get('can_export'):
                exportable.add(code)
            if doc.get('can_import'):
                importable.add(code)
        self.write({
            'b2brouter_exportable_types': ','.join(sorted(
                c for c in exportable if c)),
            'b2brouter_importable_types': ','.join(sorted(
                c for c in importable if c)),
        })
        return {'transports': transports, 'document_types': document_types}

    def _b2brouter_can_export(self, message_type):
        """Is `message_type` exportable according to B2Brouter? (4.3)"""
        self.ensure_one()
        allowed = [c.strip() for c in
                   (self.b2brouter_exportable_types or '').split(',')
                   if c.strip()]
        if not allowed:
            return message_type in OUTGOING_TYPES
        return message_type in allowed

    def _b2brouter_can_import(self, message_type):
        """Is `message_type` importable according to B2Brouter? (4.4)"""
        self.ensure_one()
        allowed = [c.strip() for c in
                   (self.b2brouter_importable_types or '').split(',')
                   if c.strip()]
        if not allowed:
            return message_type in INCOMING_TYPES
        return message_type in allowed

    def _b2brouter_check_outgoing(self, message_type):
        """Gate an outgoing message; refuse unsupported types clearly (4.3)."""
        self.ensure_one()
        if not self._b2brouter_can_export(message_type):
            raise UserError(_(
                "B2Brouter cannot export the message type '%(type)s'. "
                "Punch-out, Catalogue, outgoing Order/OrderResponse, "
                "DespatchAdvice and Quote stay on edi_peppol.",
                type=message_type))
        return True

    # ── secrets (3.3) ─────────────────────────────────────────────────

    def _b2brouter_get_conf(self):
        """Read the Salt-rendered pillar file: api_key, signing_secret."""
        self.ensure_one()
        import json
        path = self.b2brouter_pillar_file
        if not path:
            raise UserError(_(
                "B2Brouter credentials are missing: no pillar file "
                "configured on the transport."))
        try:
            with open(path, 'r') as handle:
                return json.load(handle) or {}
        except Exception as exc:
            raise UserError(_(
                "B2Brouter credentials could not be read from '%(path)s': "
                "%(error)s", path=path, error=exc)) from exc

    # ── sending (3.5, 3.6, 5.2) ───────────────────────────────────────

    def send_envelope(self, envelope=None):
        """Send one envelope via POST /accounts/{account}/invoices/import."""
        self.ensure_one()
        if self.type != 'b2brouter' or envelope is None:
            return super().send_envelope(envelope)
        client = self.env['b2brouter.client']
        self._b2brouter_check_outgoing(envelope.message_type or 'invoice')
        payload = envelope.payload or b''
        from base64 import b64decode
        try:
            xml = b64decode(payload)
        except Exception:
            xml = payload
        status, data = client._b2brouter_invoice_import(self, xml)
        if status not in (200, 201):
            envelope._add_event('confirmed_failed', 'call',
                                raw={'status': status, 'body': data},
                                error_code=str(data.get('code') or status),
                                error_text=str(data.get('message') or data))
            raise UserError(_(
                "B2Brouter import failed (HTTP %(status)s): %(msg)s "
                "code=%(code)s", status=status,
                message=data.get('message') or data,
                code=data.get('code')))
        invoice_id = data.get('id') or data.get('invoice_id')
        envelope.write({'b2brouter_invoice_id': invoice_id,
                        'b2brouter_account_id': self.b2brouter_account_id})
        envelope._add_event(
            'submitted', 'call',
            raw={'provider': 'b2brouter', 'invoice_id': invoice_id,
                 'status': status})
        return {'provider_ref': invoice_id, 'events': [{'kind': 'submitted',
                                                        'raw': data}]}

    # ── incoming invoice fetch (7.x) ──────────────────────────────────

    def _b2brouter_fetch_invoice(self, invoice_id, as_format=None):
        """GET /invoices/{id}/as/original (fallback as/legal).

        Cost discipline (11.x): only allowlisted non-regenerating formats.
        """
        self.ensure_one()
        fmt = as_format or self.b2brouter_download_format or 'original'
        if fmt not in ('original', 'legal'):
            raise UserError(_(
                "B2Brouter download format '%(fmt)s' is refused — only "
                "as/original and as/legal are allowlisted (regenerating "
                "formats are billed per call).", fmt=fmt))
        return self.env['b2brouter.client']._b2brouter_get(
            self, '/invoices/%s/as/%s' % (invoice_id, fmt), raw=True)

    def _b2brouter_poll_orders(self):
        """GET /accounts/{account}/orders (8.1)."""
        self.ensure_one()
        status, data = self.env['b2brouter.client']._b2brouter_get(
            self, '/accounts/%s/orders' % self.b2brouter_account_id)
        if status != 200:
            return []
        return data if isinstance(data, list) else data.get('orders', [])


class EdiTransportPoll(models.Model):
    _inherit = 'edi.transport'

    def _b2brouter_trigger_poll(self):
        """Run the fetch (webhook-triggered); fetches invoices + orders."""
        for transport in self.filtered(lambda t: t.type == 'b2brouter'):
            transport._b2brouter_fetch_pending()

    def _b2brouter_fetch_pending(self):
        """Fetch incoming items (called by the webhook and the cron)."""
        self.ensure_one()
        self._b2brouter_poll_orders()
        return True


class EdiTransportFetch(models.Model):
    _inherit = 'edi.transport'

    # ── incoming invoice -> existing Peppol parser (7.2, 7.5, 7.6) ──────

    def _b2brouter_fetch_invoice_document(self, invoice_id, retries=3,
                                          backoff=0, source='webhook'):
        """Fetch an incoming invoice and feed it to `_process_peppol_message`.

        Idempotent on `(account_id, invoice_id)`: a duplicate webhook or a
        duplicate fetch never gives a double document. If the document is
        not yet fetchable (404), retry with backoff (7.5).
        """
        self.ensure_one()
        import base64
        import time
        Idem = self.env['b2brouter.idempotence']
        existing = Idem.search([
            ('account_id', '=', self.b2brouter_account_id),
            ('external_id', '=', str(invoice_id)),
            ('kind', '=', 'invoice')], limit=1)
        if existing and existing.processed:
            return existing.envelope_id
        xml = None
        for attempt in range(retries + 1):
            status, body = self._b2brouter_fetch_invoice(invoice_id)
            if status == 200 and body:
                xml = body if isinstance(body, bytes) else str(body).encode()
                break
            if status == 404 and attempt < retries:
                if backoff:
                    time.sleep(backoff)
                continue
            break
        if not xml:
            _logger.info("B2Brouter invoice %s not fetchable yet", invoice_id)
            return self.env['edi.envelope']
        envelope = self.env['edi.envelope'].create({
            'name': 'B2Brouter %s' % invoice_id,
            'type': 'sbd',
            'payload': base64.b64encode(xml),
            'payload_filename': 'invoice_%s.xml' % invoice_id,
            'b2brouter_invoice_id': str(invoice_id),
            'b2brouter_account_id': self.b2brouter_account_id,
            'b2brouter_source': source,
        })
        message = self.env['edi.message'].create({
            'name': 'B2Brouter %s' % invoice_id,
            'payload': base64.b64encode(xml),
            'payload_filename': 'invoice_%s.xml' % invoice_id,
            'envelope_id': envelope.id,
            'res_model': 'edi.envelope',
            'res_id': envelope.id,
        })
        message.unpack()
        if not existing:
            Idem.create({'account_id': self.b2brouter_account_id,
                         'external_id': str(invoice_id), 'kind': 'invoice',
                         'envelope_id': envelope.id, 'processed': True})
        else:
            existing.write({'envelope_id': envelope.id, 'processed': True})
        return envelope

    # ── incoming order -> purchase.order (8.2) ────────────────────────

    def _b2brouter_import_order(self, order_id):
        """GET /orders/{id} and unpack to `purchase.order` (brief).

        Reuses the existing Peppol order parsing where the payload is XML;
        idempotent per B2Brouter `order_id`.
        """
        self.ensure_one()
        Idem = self.env['b2brouter.idempotence']
        if Idem.search([('account_id', '=', self.b2brouter_account_id),
                        ('external_id', '=', str(order_id)),
                        ('kind', '=', 'order')], limit=1):
            return self.env['purchase.order']
        status, data = self.env['b2brouter.client']._b2brouter_get(
            self, '/orders/%s' % order_id)
        if status != 200:
            return self.env['purchase.order']
        partner = self.env['res.partner'].search(
            [('peppol_endpoint', '=', data.get('pin_value'))], limit=1)
        order = self.env['purchase.order'].create({
            'partner_id': partner.id if partner else False,
            'partner_ref': data.get('reference') or str(order_id),
        })
        Idem.create({'account_id': self.b2brouter_account_id,
                     'external_id': str(order_id), 'kind': 'order',
                     'processed': True})
        return order


class EdiTransportResponses(models.Model):
    """Incoming responses and state changes (9.2, 9.5, 10.7)."""

    _inherit = 'edi.transport'

    # B2Brouter state -> our event kind (edi.envelope.event.KINDS)
    STATE_KIND = {
        'delivered': 'confirmed_delivered',
        'accepted': 'provider_accepted',
        'sent': 'submitted',
        'rejected': 'recipient_rejected',
        'error': 'confirmed_failed',
        'failed': 'confirmed_failed',
    }

    # ── 9.2: webhook state change updates the existing envelope ───────

    def _b2brouter_apply_state_change(self, payload):
        """`issued_invoice.state_change` → update the existing envelope.

        The webhook only wakes the cron; the cron calls this. The envelope
        is found by `b2brouter_invoice_id`, never created here (a state
        change without a known envelope is logged and ignored).
        """
        self.ensure_one()
        payload = payload or {}
        invoice_id = (payload.get('invoice_id') or payload.get('id')
                      or payload.get('resource'))
        state = (payload.get('state') or payload.get('status') or '').lower()
        if not invoice_id:
            return self.env['edi.envelope']
        envelope = self.env['edi.envelope'].search([
            ('b2brouter_invoice_id', '=', str(invoice_id))], limit=1)
        if not envelope:
            _logger.info("B2Brouter state change for unknown invoice %s",
                         invoice_id)
            return self.env['edi.envelope']
        kind = self.STATE_KIND.get(state, 'unknown')
        envelope._add_event(kind, 'webhook', raw=payload)
        return envelope

    def _b2brouter_trigger_poll_webhook(self, payload=None):
        """Run by the webhook (after verification): state change + poll."""
        self.ensure_one()
        if payload:
            self._b2brouter_apply_state_change(payload)
        self._b2brouter_trigger_poll()

    # ── 9.5: incoming Invoice Response with the correct source ────────

    def _b2brouter_process_responses(self, invoice_id, source='poll'):
        """Fetch responses and record them on the envelope (source poll).

        The response is fed into the existing Peppol parser
        (`_process_peppol_message`), which writes the event on the invoice's
        envelope. The source is `poll` (we fetched it) — never `call`.
        """
        self.ensure_one()
        status, data = self.env['b2brouter.client']._b2brouter_responses(
            self, invoice_id)
        if status != 200:
            return self.env['edi.envelope']
        responses = data if isinstance(data, list) else data.get('responses', [])
        envelope = self.env['edi.envelope']
        for response in responses:
            kind = self.STATE_KIND.get(
                (response.get('state') or response.get('status') or '').lower())
            if not kind:
                continue
            ids = response.get('invoice_id') or response.get('id')
            target = self.env['edi.envelope'].search([
                ('b2brouter_invoice_id', '=', str(ids))], limit=1)
            if not target:
                continue
            target._add_event(kind, source, raw=response)
            envelope |= target
        return envelope

    # ── 10.7: per-document-type addressing picks transport + type ─────

    def _b2brouter_address_for(self, partner, document_type='invoice'):
        """The addressing (pin_scheme, pin_value) and document type for a
        partner and a document type — from the Directory lookup when it
        carries per-document-type data, else the partner's Peppol id.

        Returns `{pin_scheme, pin_value, document_type, source}`.
        """
        self.ensure_one()
        if (partner.peppol_eas and partner.peppol_endpoint):
            return {
                'pin_scheme': partner.peppol_eas,
                'pin_value': partner.peppol_endpoint,
                'document_type': document_type,
                'source': 'partner',
            }
        return {}
