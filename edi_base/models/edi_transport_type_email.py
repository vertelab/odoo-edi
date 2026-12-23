# -*- coding: utf-8 -*-

import base64
import logging

from odoo import _, models

from .edi_delivery_error import EdiDeliveryError

_logger = logging.getLogger(__name__)


class EdiTransportTypeEmail(models.AbstractModel):
    """The `email` channel (D16).

    The invoice PDF goes to the recipient's `res.partner.email`. Odoo's own
    `mail.mail` / `mail.notification` carries the delivery: `send` copies the
    technical outcome (`mail.mail.state`, `failure_reason` and
    `mail.notification.notification_status`) into the event log —
    `submitted` with the SMTP answer, or `confirmed_failed` with the cause.
    There is no channel acknowledgment: email has no
    `recipient_acknowledged`.
    """

    _name = 'edi.transport.type.email'
    _inherit = 'edi.transport.type'
    _description = 'EDI Email Transport Type'

    def resolve(self, transport, partner, message_types=None):
        return {
            'channel': 'email',
            'recipient_key': partner.email or False,
            'reachable': bool(partner.email),
            'detail': 'recipient email address' if partner.email else 'no email address',
        }

    def pack(self, transport, messages):
        """Pack the invoice PDF(s) as the email attachment payload."""
        message = messages[:1]
        source = message.res_model and message.res_id and \
            self.env[message.res_model].browse(message.res_id).exists()
        attachment = getattr(source, 'invoice_pdf_report_id', False) if source else False
        if not attachment:
            raise EdiDeliveryError(
                _("No invoice PDF to attach for message '%s'.") % (message.name or message.id),
                status=400, code='EMAIL_NO_PDF')
        return {
            'payload': attachment.raw or b'',
            'filename': attachment.name,
            'mimetype': 'application/pdf',
        }

    def send(self, transport, envelope):
        mail = self._find_mails(envelope)[:1] or self._create_mail(envelope)
        if mail.state == 'outgoing':
            mail.send(auto_commit=False, raise_exception=False)
            mail = mail.exists()
        state = mail.state
        notifications = mail.notification_ids
        statuses = notifications.mapped('notification_status')
        failed = state == 'exception' or bool(
            statuses and any(s in ('exception', 'bounce') for s in statuses))
        if failed:
            reason = mail.failure_reason or notifications.filtered(
                lambda n: n.notification_status in ('exception', 'bounce')
            )[:1].failure_reason or state
            failure_type = mail.failure_type or notifications[:1].failure_type
            envelope._add_event(
                'confirmed_failed', 'call',
                raw={'state': state, 'notification_status': statuses,
                     'failure_reason': reason, 'failure_type': failure_type},
                error_code=failure_type, error_text=reason)
            raise EdiDeliveryError(
                reason or _("Email delivery failed"), status=400,
                code=failure_type, retryable=False)
        return {
            'provider_ref': mail.id,
            'events': [{
                'kind': 'submitted',
                'raw': {'state': state, 'notification_status': statuses,
                        'message_id': mail.message_id},
            }],
        }

    def _create_mail(self, envelope):
        """Create the mail.mail for the envelope's recipient (D16)."""
        partner = envelope.receiver
        return self.env['mail.mail'].sudo().create({
            'subject': _("Document from %s") % (envelope.sender.name or ''),
            'body_html': '<p>%s</p>' % (envelope.name or ''),
            'email_to': partner.email or partner.name,
            'recipient_ids': [(4, partner.id)],
            'model': 'res.partner',
            'res_id': partner.id,
            'attachment_ids': [(0, 0, {
                'name': envelope.payload_filename or 'document.pdf',
                'datas': envelope.payload,
            })],
        })

    def _find_mails(self, envelope):
        """The mail.mail rows carrying this envelope's source document."""
        if not (envelope.res_model and envelope.res_id):
            return self.env['mail.mail']
        return self.env['mail.mail'].sudo().search([
            ('mail_message_id.model', '=', envelope.res_model),
            ('mail_message_id.res_id', '=', envelope.res_id),
        ], order='id desc')
