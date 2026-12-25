# -*- coding: utf-8 -*-

import base64
import hashlib
import logging

from odoo import _, api, fields, models
from odoo.tools import email_normalize
from odoo.addons.mail.tools.alias_error import AliasError

from .edi_envelope import XLS_ORDER_DIRECTIONS

_logger = logging.getLogger(__name__)

XLS_SUFFIXES = ('.xlsx', '.xlsm', '.xls', '.csv')

# The bounce text a mailbox answers with when an email is rejected (no
# attachment, or a sender that is not allowed).
BOUNCE_CONTENT = (
    "<p>The email could not be accepted as an XLS order.</p>"
    "<p>Attach the order as an .xlsx or .csv file, and make sure the sender "
    "address is registered on a customer or vendor.</p>"
)


class EdiMailAlias(models.Model):
    """A mailbox that turns incoming email into `edi.envelope` rows (D2).

    One mailbox per company **and direction** (decided 2026-12-25): the
    address is `alias_name@<the company's alias domain>` — the company owns
    its domain (`res.company.alias_domain_id`), so the address a customer
    gets is `orders@<our company>.se`, not a per-customer address. The
    company and direction are unique. The model is
    a `mail.thread` with an optional `mail.alias` (the mixin) — the alias
    points at *this* mailbox, so Odoo's mail gateway calls `message_new()`
    here for every email that arrives, and `_alias_get_error()` decides
    whether the email is accepted at all. `message_new()` creates the
    envelope (`edi.envelope`) and returns the mailbox so the gateway can post
    the email on the mailbox chatter.

    `edi.envelope` itself cannot inherit `mail.thread`: it already has a
    `message_ids` field of its own (the EDI messages, not mail messages).
    """

    _name = 'edi.mail.alias'
    _description = 'EDI Mail Alias'
    _inherit = ['mail.alias.mixin.optional', 'mail.thread']
    _rec_name = 'name'

    name = fields.Char(
        string="Mailbox Name", required=True,
        help="The local part of the mailbox address, e.g. 'orders'.")
    company_id = fields.Many2one(
        'res.company', string="Company", required=True, index=True,
        default=lambda self: self.env.company)
    active = fields.Boolean(default=True)
    direction = fields.Selection(
        XLS_ORDER_DIRECTIONS, string="Order Direction", required=True,
        default='purchase',
        help="Which order an incoming XLS file creates: a purchase order "
             "(the sender is the vendor) or a sale order (the sender is the "
             "buyer).")
    last_envelope_id = fields.Many2one(
        'edi.envelope', string="Last Envelope", readonly=True, copy=False)

    _sql_constraints = [
        ('company_direction_uniq', 'UNIQUE(company_id, direction)',
         'One XLS order mailbox per company and direction.'),
    ]

    # ── Alias wiring ──────────────────────────────────────────────────

    def _alias_get_creation_values(self):
        values = super()._alias_get_creation_values()
        values['alias_model_id'] = self.env['ir.model']._get_id(self._name)
        values['alias_contact'] = 'everyone'
        values['alias_bounced_content'] = BOUNCE_CONTENT
        mailbox = self[:1]
        company = mailbox.company_id or self.env.company
        defaults = {'company_id': company.id}
        if mailbox.id:
            defaults['mailbox_id'] = mailbox.id
        values['alias_defaults'] = str(defaults)
        # the address lives on the company's own alias domain (decision
        # 2026-12-25: one alias per company/domain, not per customer)
        values['alias_domain_id'] = (
            company.alias_domain_id.id
            or self.env.context.get('default_alias_domain_id')
            or values.get('alias_domain_id'))
        return values

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            vals.setdefault('company_id', self.env.company.id)
            # the mail.alias mixin creates the alias only when `alias_name`
            # is given — our mailbox names it `name`
            if not vals.get('alias_name'):
                vals['alias_name'] = vals.get('name')
        return super().create(vals_list)

    def write(self, vals):
        # keep the alias address in step with the mailbox name
        if vals.get('name') and not vals.get('alias_name'):
            vals['alias_name'] = vals['name']
        return super().write(vals)

    @api.model
    def _xls_order_mailbox(self, company, direction='purchase'):
        """The mailbox of a company and direction, if one exists."""
        return self.search([
            ('company_id', '=', company.id),
            ('direction', '=', direction)], limit=1)

    # ── Incoming email (D2, tasks 4.1–4.3) ────────────────────────────

    def _alias_get_error(self, message, message_dict, alias):
        """Reject an email with no attachment, or a sender not allowed.

        A rejected email gets the alias bounce text and never creates an
        envelope. An attachment in an unsupported format is NOT rejected
        here — it becomes an envelope in `error` (task 4.2).
        """
        if self._name != 'edi.mail.alias':
            return super()._alias_get_error(message, message_dict, alias)
        attachments = message_dict.get('attachments') or []
        if not attachments:
            return AliasError(
                'xls_order_no_attachment',
                _("The email has no attachment; the XLS order must be an "
                  "email attachment (.xlsx or .csv)."))
        company = self[:1].company_id or self.env.company
        if not company._xls_order_sender_allowed(
                message_dict.get('email_from')):
            return AliasError(
                'xls_order_sender_not_allowed',
                _("The sender %s is not allowed to send XLS orders to this "
                  "mailbox.", message_dict.get('email_from')))
        return super()._alias_get_error(message, message_dict, alias)

    @api.model
    def message_new(self, msg_dict, custom_values=None):
        """Create an envelope from the incoming email; return the mailbox.

        The alias' `alias_defaults` carry `mailbox_id` and `company_id`.
        The gateway expects a mail.thread record back (it posts the email on
        it), so this returns the mailbox, not the envelope.
        """
        if self._name != 'edi.mail.alias':
            return super().message_new(msg_dict, custom_values)
        values = dict(custom_values or {})
        mailbox = self.browse(values.get('mailbox_id') or 0).exists() \
            or self.search([], limit=1)
        if not mailbox:
            raise AliasError(
                'xls_order_no_mailbox',
                _("No XLS order mailbox is configured for this address."))
        mailbox._xls_order_envelope_from_email(msg_dict, values)
        return mailbox

    def _xls_order_envelope_from_email(self, msg_dict, custom_values=None):
        """Turn the email into an `edi.envelope` (+ `edi.message`)."""
        self.ensure_one()
        values = dict(custom_values or {})
        company = self.company_id or self.env.company
        attachments = list(msg_dict.get('attachments') or [])
        xls = [a for a in attachments
               if (a[0] or '').lower().endswith(XLS_SUFFIXES)]
        # The payload is the XLS attachment; with none, keep the first file
        # so the failure is visible on the envelope (state = error).
        chosen = (xls or attachments or [None])[0]
        filename = (chosen[0] if chosen else None) or 'attachment'
        content = chosen[1] if chosen else b''
        if isinstance(content, str):
            content = content.encode('utf-8')
        email_from = msg_dict.get('email_from') or ''
        partner = self.env['res.partner'].sudo().search(
            [('email_normalized', '=', email_normalize(email_from) or '')],
            limit=1) if email_from else self.env['res.partner']
        envelope = self.env['edi.envelope'].create({
            'name': msg_dict.get('subject') or filename,
            'type': 'xls' if xls else 'none',
            'state': 'received',
            'sender': partner.id or False,
            'company_id': company.id,
            'payload': base64.b64encode(content or b''),
            'payload_filename': filename,
            'payload_hash': hashlib.sha256(content or b'').hexdigest(),
            'message_type': 'purchase_order',
            'xls_order_direction': self.direction or 'purchase',
        })
        envelope._add_event(
            'confirmed_delivered', 'call',
            raw={'stage': 'received', 'from': email_from,
                 'filename': filename})
        self.last_envelope_id = envelope.id
        if xls:
            envelope._xls_order_unfold(fail_silently=True)
        else:
            envelope.write({'state': 'error'})
            envelope._add_event(
                'confirmed_failed', 'call',
                raw={'error': 'unsupported_attachment',
                     'filename': filename},
                error_code='XLS_UNSUPPORTED_ATTACHMENT',
                error_text=_("The attachment '%s' is not an XLS or CSV "
                             "file.", filename))
        return envelope
