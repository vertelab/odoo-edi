# -*- coding: utf-8 -*-
"""Maventa B2CSE as consumer-invoicing provider.

Verified against Swagger (AutoInvoice API 0.85.764):

- `POST|GET /v1/services/b2cse/agreement` [EXPERIMENTAL] — account_number +
  account_type required; GET: status, fui, agreement_id, account_number,
  account_type, website.
- Personnummer in the invoice XML (`schemeID="0007"`), **not** in the API field
  `recipient_ssn` (Norwegian only).
- `recipient_type=consumer` is stored with the invoice; for a Swedish sender
  it does NOT affect routing — the B2CSE agreement does.
- Status from `GET /v1/invoices/{id}/actions`: type (CREATED|SENT|DELIVERED|
  ERROR), channel (EINVOICE|PRINT|SCAN|EMAIL), channel_details (operator,
  address, eia, type, external_number), key (action_delivery_failed,
  action_route_failed, action_sent_paper ...), happened_at.
- Reroute: `PUT /v1/invoices/{id}/reroute/{einvoice,email,print}`.
- Terms: credit note not supported; >=3 days lead time; Swedish org number;
  OCR-enabled Bankgiro/Plusgiro; attachments PDF <=10 MB (else drop them).
"""

import logging

from odoo import _, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

# Maventa action channel -> our channel
CHANNEL_MAP = {
    'EINVOICE': 'einvoice',
    'PRINT': 'paper',
    'SCAN': 'paper',
    'EMAIL': 'email',
}

# Maventa action type -> our event kind (edi.envelope.event.KINDS)
TYPE_MAP = {
    'CREATED': 'submitted',
    'SENT': 'submitted',
    'DELIVERED': 'confirmed_delivered',
    'ERROR': 'confirmed_failed',
}


class B2cProvider(models.Model):
    _inherit = 'b2c.provider'

    pillar_file = fields.Char(
        string="Pillar File",
        help="Path to the Salt-rendered pillar file with the Maventa "
             "credentials (client_id, client_secret, format, ...). "
             "mode 640, owner odoo.")
    maventa_account_number = fields.Char(string="Maventa Account Number")
    maventa_account_type = fields.Selection(
        [('BankGiro', 'Bankgiro'), ('PlusGiro', 'Plusgiro')],
        string="Account Type")
    maventa_agreement_status = fields.Char(
        string="B2CSE Agreement Status", readonly=True)
    maventa_fui = fields.Char(string="FUI", readonly=True)
    maventa_agreement_id = fields.Char(string="Agreement Id", readonly=True)

    def _maventa_is_maventa(self):
        self.ensure_one()
        return self.code == 'maventa_b2c'

    # ── agreement (4.4) ───────────────────────────────────────────────

    def _maventa_initiate_agreement(self, company, account_number,
                                    account_type, total_amount=None):
        """POST /v1/services/b2cse/agreement — initiate the B2CSE agreement."""
        self.ensure_one()
        client = self.env['maventa.client']
        payload = {
            'account_number': account_number.replace('-', ''),
            'account_type': account_type,
        }
        if total_amount is not None:
            payload['total_amount'] = total_amount
        status, data = client._maventa_agreement(
            company, payload=payload, provider=self)
        if status not in (200, 204):
            raise UserError(_(
                "Maventa B2CSE agreement failed (HTTP %(status)s): "
                "%(message)s", status=status,
                message=data.get('message') or data))
        return status, data

    def _maventa_agreement_status(self, company):
        """GET /v1/services/b2cse/agreement — the status of the agreement."""
        self.ensure_one()
        status, data = self.env['maventa.client']._maventa_agreement(
            company, provider=self)
        if status == 200 and data:
            self.sudo().write({
                'maventa_agreement_status': data.get('status'),
                'maventa_fui': data.get('fui'),
                'maventa_agreement_id': data.get('agreement_id'),
            })
            return data
        return {}

    # ── the neutral contract overrides ────────────────────────────────

    def _b2c_check_terms(self, invoice):
        """Maventa's terms for the consumer channel.

        Returns a list of `(reason_code, message)` — empty when the invoice
        may go through the B2CSE channel.
        """
        self.ensure_one()
        company = invoice.company_id
        reasons = []
        if invoice.move_type == 'out_refund':
            reasons.append(('credit_note_not_supported',
                            'Credit notes are not supported via B2C'))
        if company.b2c_min_lead_days and invoice.invoice_date_due \
                and invoice.invoice_date and (
                (invoice.invoice_date_due - invoice.invoice_date).days
                < company.b2c_min_lead_days):
            reasons.append(('lead_time_too_short',
                            'Minimum lead time is not met'))
        if not company.company_registry or len(company.company_registry) != 10:
            reasons.append(('not_swedish_org_number',
                            'Only a Swedish organisation number can use the channel'))
        return reasons

    def _b2c_send(self, invoice, channel):
        """Send the invoice via POST /v1/invoices (multipart)."""
        self.ensure_one()
        company = invoice.company_id
        client = self.env['maventa.client']
        xml = self._maventa_build_xml(invoice)
        disabled = self._maventa_disabled_routes(company)
        if disabled:
            self._log_disabled_routes(disabled)
        status, data = client._maventa_send(
            company, xml, '%s.xml' % (invoice.name or 'invoice').replace('/', '_'),
            fmt='PEPPOLBIS30', recipient_type='consumer',
            disabled_routes=','.join(disabled) if disabled else None,
            provider=self)
        if status not in (200, 201, 202):
            raise UserError(_(
                "Maventa send failed (HTTP %(status)s): %(message)s "
                "code=%(code)s", status=status,
                message=data.get('message') or data,
                code=data.get('code')))
        return {
            'provider_ref': str(data.get('id') or data.get('invoice_id') or ''),
            'channel': channel,
            'status': 'sent',
        }

    def _maventa_build_xml(self, invoice):
        """Build the invoice XML; the personnummer in EndpointID schemeID 0007."""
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
            '</cbc:Name></cac:PartyName></cac:Party></cac:AccountingCustomerParty>'
            '</Invoice>'.format(
                id=escape(invoice.name or ''), ssn=escape(ssn),
                name=escape(invoice.partner_id.name or ''))
        ).encode('utf-8')

    def _b2c_read_status(self, dispatch):
        """Read status from GET /v1/invoices/{id}/actions (the status source)."""
        self.ensure_one()
        if not dispatch.provider_ref:
            return {}
        status, data = self.env['maventa.client']._maventa_actions(
            dispatch.company_id, dispatch.provider_ref, provider=self)
        if status != 200:
            return {}
        actions = data if isinstance(data, list) else data.get('actions', [])
        return self._maventa_apply_actions(dispatch, actions)

    def _maventa_apply_actions(self, dispatch, actions):
        """Map the action log onto the dispatch: state + channel + time.

        Status in Maventa's terms (the action log is the source, not the
        billing codes): type CREATED|SENT|DELIVERED|ERROR, channel
        EINVOICE|PRINT|SCAN|EMAIL, key (action_delivery_failed ...),
        happened_at.
        """
        self.ensure_one()
        if not actions:
            return {}
        last = actions[-1]
        state = {'CREATED': 'sent', 'SENT': 'sent',
                 'DELIVERED': 'delivered', 'ERROR': 'failed'}.get(
            last.get('type'), 'sent')
        channel = CHANNEL_MAP.get(last.get('channel'))
        vals = {'state': state, 'status_at': fields.Datetime.now()}
        if channel:
            vals['channel'] = channel
        if state == 'failed':
            vals['error_code'] = last.get('key')
            vals['last_error'] = last.get('key') or last.get('type')
        dispatch.write(vals)
        dispatch._log('status: %s (%s, %s)' % (
            last.get('type'), last.get('channel'), last.get('key')))
        return {'actions': actions, 'state': state,
                'channel': channel, 'key': last.get('key'),
                'happened_at': last.get('happened_at')}

    def _b2c_reroute(self, dispatch, channel):
        """PUT /v1/invoices/{id}/reroute/{einvoice,email,print}."""
        self.ensure_one()
        if not dispatch.provider_ref:
            return {}
        invoice = dispatch.invoice_id
        partner = dispatch.partner_id
        if channel == 'email':
            endpoint, payload = 'email', {'recipient_email': partner.email}
        elif channel == 'paper':
            endpoint, payload = 'print', {
                'recipient_name': partner.name, 'address': partner.street,
                'city': partner.city, 'zip': partner.zip,
                'country': partner.country_id.code or 'SE'}
        elif channel == 'einvoice':
            endpoint, payload = 'einvoice', {
                'recipient_eia': partner.b2c_ssn,
                'recipient_operator': partner.b2c_mailbox_operator or ''}
        else:
            return {'error': 'unknown channel'}
        if not all(payload.values()):
            dispatch._log('reroute %s: missing recipient address' % channel)
            return {'error': 'missing recipient address for %s' % channel}
        status, data = self.env['maventa.client']._maventa_reroute(
            invoice.company_id, dispatch.provider_ref, endpoint, payload,
            provider=self)
        if status not in (200, 204):
            raise UserError(_(
                "Maventa reroute to %(channel)s failed (HTTP %(status)s): "
                "%(msg)s", channel=channel, status=status,
                msg=data.get('message') or data))
        dispatch.write({'channel': channel, 'state': 'fallback',
                        'status_at': fields.Datetime.now()})
        dispatch._log('rerouted -> %s' % channel)
        return {'channel': channel}


    # ── onboarding validation (4.5) ────────────────────────────────────

    def _maventa_validate_onboarding(self, company, account_number=None,
                                     account_type=None):
        """Validate the OCR-enabled Bankgiro/Plusgiro and the account name.

        Returns a list of `(code, message)` for broken conditions; empty
        when the account is usable. A message-based Bankgiro (no OCR) is
        refused with a clear configuration error.
        """
        self.ensure_one()
        reasons = []
        account_number = (account_number
                          or self.maventa_account_number or '').replace('-', '')
        account_type = account_type or self.maventa_account_type
        if not account_number:
            reasons.append(('no_account_number',
                            'No Bankgiro/Plusgiro number configured'))
        if account_type not in ('BankGiro', 'PlusGiro'):
            reasons.append(('no_account_type',
                            'Account type must be Bankgiro or Plusgiro'))
        if not company.b2c_account_ocr:
            reasons.append(('account_not_ocr',
                            'The Bankgiro/Plusgiro is message-based (not OCR) — not supported'))
        if not company.company_registry:
            reasons.append(('no_org_number',
                            'The sender has no Swedish organisation number'))
        return reasons

    # ── attachment size (4.9) ──────────────────────────────────────────

    MAVENTA_MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024  # 10 MB

    def _maventa_too_large(self, xml_bytes, attachments_bytes=0):
        """Is the invoice + attachments over the 10 MB limit?"""
        return (len(xml_bytes) + attachments_bytes) > self.MAVENTA_MAX_ATTACHMENT_BYTES

    def _maventa_attachment_rule(self, xml_bytes, attachments_bytes=0):
        """The defined rule when the size limit is exceeded: drop the
        attachments (keep the invoice) or let the next channel take it.
        Returns `(ok, action)` — never a silent failure.
        """
        if not self._maventa_too_large(xml_bytes, attachments_bytes):
            return True, 'send'
        if len(xml_bytes) <= self.MAVENTA_MAX_ATTACHMENT_BYTES:
            return True, 'drop_attachments'
        return False, 'fallback'

    # ── disabled routes (4.13) ──────────────────────────────────────────

    def _maventa_disabled_routes(self, company):
        """The routes to disable for a consumer invoice.

        Channels the company has turned off (fallback_disabled) are passed
        as `disabled_routes` to POST /v1/invoices, so Maventa does not
        route to a channel the sender has not allowed.
        """
        disabled = [c.strip() for c in
                    (company.b2c_fallback_disabled or '').split(',')
                    if c.strip()]
        mapping = {'email': 'EMAIL', 'paper': 'PRINT'}
        return [mapping[c] for c in disabled if c in mapping]



class B2cSend(models.Model):
    _inherit = 'b2c.send'

    def _cron_maventa_status(self, job_count=50):
        """cron.task `maventa_b2c_status` — poll status for sent dispatches.

        The only truth is GET /v1/invoices/{id}/actions. A dispatch that
        has been `sent` with no status within the expected time is flagged
        (never left silent).
        """
        sent = self.search([('state', '=', 'sent'),
                            ('provider_ref', '!=', False)],
                           limit=job_count)
        for dispatch in sent:
            provider = dispatch.provider_id
            if not provider or provider.code != 'maventa_b2c':
                continue
            provider._b2c_read_status(dispatch)
        # Flag dispatched-but-silent ones (no status change for > 24h)
        from datetime import timedelta
        deadline = fields.Datetime.now() - timedelta(hours=24)
        stale = self.search([('state', '=', 'sent'),
                             ('status_at', '<=', deadline),
                             ('provider_ref', '!=', False)])
        for dispatch in stale:
            dispatch._log('no status within 24h — flagged')
        return True

    def _log_disabled_routes(self, routes):
        self.ensure_one()
        _logger.info("Maventa: disabled routes %s", routes)
