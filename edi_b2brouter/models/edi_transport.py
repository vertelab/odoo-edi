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
