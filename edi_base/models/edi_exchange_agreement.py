# -*- coding: utf-8 -*-
"""The agreed exchange (D10–D11) — customer ↔ supplier deviations.

The standards (ESAP 20.1, ESAP 6, Peppol BIS 3) are templates. What applies
is the agreement a customer and a supplier struck — and it differs per
party: one requires ORDRSP, another does not; one has silence = acceptance,
another demands an explicit acknowledgement; one uses the steps in a
different order.

The agreement is **data per partner and direction**, not a hardcoded
standard:

    edi.exchange.agreement        partner + direction, versioned, dated
      └ edi.exchange.agreement.line   one per business event (message type)

Lines carry `included` (step omitted or not), `mandatory`,
`confirm_ask`/`confirm_send`, `implicit_acceptance` + `timeout_minutes`,
`sequence` (order), `condition_domain` (`safe_eval` against the source
document) and `deviation_note` (why — readable for a human).

The link to the `agreement` model is a generic reference (the same pattern
as `edi.envelope.reference`): `agreement` may be absent from the
installation and the exchange still works.
"""

import logging

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools.safe_eval import safe_eval

_logger = logging.getLogger(__name__)

CONDITION_CONTEXT = {
    'float': float, 'int': int, 'bool': bool, 'str': str,
    'len': len, 'abs': abs, 'round': round, 'min': min, 'max': max,
    'sum': sum, 'any': any, 'all': all, 'True': True, 'False': False,
    'None': None,
}

STATES = [
    ('draft', 'Draft'),
    ('active', 'Active'),
    ('superseded', 'Superseded'),
    ('cancelled', 'Cancelled'),
]


class EdiExchangeAgreement(models.Model):
    _name = 'edi.exchange.agreement'
    _description = 'EDI Exchange Agreement (agreed deviations per partner)'
    _order = 'partner_id, direction, version desc'
    _rec_name = 'display_name'

    display_name = fields.Char(compute='_compute_display_name', store=True)
    name = fields.Char(string="Name", required=True)
    partner_id = fields.Many2one(
        'res.partner', string="Partner", required=True, index=True)
    direction = fields.Selection(
        [('in', 'In'), ('out', 'Out'), ('both', 'Both')],
        string="Direction", required=True, default='both')
    version = fields.Integer(string="Version", required=True, default=1)
    valid_from = fields.Date(
        string="Valid From", required=True, default=fields.Date.today)
    valid_to = fields.Date(string="Valid To")
    state = fields.Selection(
        STATES, string="State", default='draft', required=True, index=True)

    # Link to the agreement (may be absent) — generic reference, same pattern
    # as edi.envelope.reference.
    agreement_model = fields.Char(string="Agreement Model")
    agreement_res_id = fields.Integer(string="Agreement Record ID")

    @api.model
    def _selection_target_model(self):
        return [(model.model, model.name)
                for model in self.env['ir.model'].sudo().search([])]

    @api.depends('agreement_model', 'agreement_res_id')
    def _compute_agreement_reference(self):
        for rec in self:
            if rec.agreement_model and rec.agreement_res_id:
                rec.agreement_reference = '%s,%s' % (
                    rec.agreement_model, rec.agreement_res_id)
            else:
                rec.agreement_reference = False

    agreement_reference = fields.Reference(
        string="Agreement", selection='_selection_target_model',
        compute='_compute_agreement_reference', store=False)

    line_ids = fields.One2many(
        'edi.exchange.agreement.line', 'agreement_id', string="Lines")
    note = fields.Text(string="Note")
    company_id = fields.Many2one(
        'res.company', string="Company",
        default=lambda self: self.env.company)

    @api.depends('name', 'partner_id', 'version', 'direction')
    def _compute_display_name(self):
        for rec in self:
            rec.display_name = '%s v%s (%s)' % (
                rec.name or '', rec.version or '', rec.direction or '')

    _sql_constraints = [
        ('partner_direction_version_uniq',
         'UNIQUE(partner_id, direction, version)',
         'One agreement per partner, direction and version.'),
    ]

    # ── lookup ──────────────────────────────────────────────────────────

    @api.model
    def _get_agreement(self, partner, direction='out', on_date=None):
        """The agreement that applies to `partner` on `on_date` (D11).

        Only `active` rows with a valid date window count. Returns an empty
        recordset when there is none — never a default.
        """
        if not partner:
            return self.browse()
        on_date = on_date or fields.Date.today()
        domain = [
            ('partner_id', '=', partner.id),
            ('state', '=', 'active'),
            ('direction', 'in', (direction, 'both')),
            ('valid_from', '<=', on_date),
            '|', ('valid_to', '=', False), ('valid_to', '>=', on_date),
        ]
        return self.search(domain, order='version desc', limit=1)

    @api.model
    def _get_line(self, partner, business_event, direction='out',
                  on_date=None):
        """The agreed line for one business event, or an empty recordset."""
        agreement = self._get_agreement(partner, direction, on_date)
        if not agreement:
            return self.browse()
        return agreement.line_ids.filtered(
            lambda l: l.business_event == business_event)[:1]

    # ── versioning (D11) ────────────────────────────────────────────────

    def action_new_version(self):
        """A change creates a NEW version — never an overwrite.

        Copies the agreement and its lines, bumps `version`, and marks the
        old one `superseded` (kept so old exchanges can be explained by the
        version that applied then).
        """
        for rec in self:
            new = rec.copy({
                'version': rec.version + 1,
                'state': 'draft',
                'valid_from': fields.Date.today(),
                'valid_to': False,
                'line_ids': [(0, 0, line._copy_vals())
                             for line in rec.line_ids],
            })
            rec.state = 'superseded'
            _logger.info("Exchange agreement %s → new version %s",
                         rec.display_name, new.version)
        return True

    def action_activate(self):
        for rec in self:
            rec.state = 'active'
        return True

    def _should_step(self, partner, business_event, record=None,
                     direction='out', on_date=None):
        """Should `business_event` be performed for `partner`? (4b.2, 4b.4)

        Returns the agreed line when the step applies (included AND the
        condition holds), otherwise an empty recordset. No agreement, or a
        line that omits the step, means the step is skipped.
        """
        line = self._get_line(partner, business_event, direction, on_date)
        if not line or not line.included:
            return self.env['edi.exchange.agreement.line']
        if not line.applies_to(record):
            return self.env['edi.exchange.agreement.line']
        return line

    def _apply_implicit_acceptance(self, envelope, now=None):
        """Silence = acceptance after `timeout_minutes` (4b.3).

        The agreement decides what was *expected*; the event log decides what
        *happened*. When the wait runs out with no reply, an
        `recipient_acknowledged` event is written with `raw.implicit = True`
        — it is an existing kind, not a new one (D10).
        """
        now = now or fields.Datetime.now()
        for line in self.line_ids:
            if not (line.implicit_acceptance and line.timeout_minutes):
                continue
            if not envelope:
                continue
            events = envelope.event_ids
            if any(e.kind in ('recipient_acknowledged', 'recipient_rejected',
                              'invoice_response_accepted',
                              'invoice_response_rejected') for e in events):
                continue  # a reply already arrived
            sent = next((e for e in events
                         if e.kind in ('submitted', 'provider_accepted')),
                        None)
            if not sent or not sent.occurred_at:
                continue
            if now < line._timeout_deadline(sent.occurred_at):
                continue
            envelope._add_event(
                'recipient_acknowledged', 'manual',
                raw={'implicit': True, 'agreement_line_id': line.id,
                     'business_event': line.business_event,
                     'timeout_minutes': line.timeout_minutes},
                occurred_at=now)
            _logger.info(
                "Implicit acceptance: no reply within %s minutes for "
                "envelope %s (%s)", line.timeout_minutes, envelope.name,
                line.business_event)
        return True


class EdiExchangeAgreementLine(models.Model):
    _name = 'edi.exchange.agreement.line'
    _description = 'EDI Exchange Agreement Line'
    _order = 'sequence, id'

    agreement_id = fields.Many2one(
        'edi.exchange.agreement', string="Agreement", required=True,
        ondelete='cascade', index=True)
    business_event = fields.Selection(
        string="Business Event", required=True,
        selection=[(e, e.replace('_', ' ').capitalize()) for e in [
            'order', 'order_acknowledgement', 'order_confirmation',
            'order_response', 'order_change', 'order_cancellation',
            'order_agreement', 'catalogue', 'catalogue_response',
            'despatch_advice', 'invoice', 'credit_note',
            'invoice_response', 'message_level_response', 'punch_out',
        ]])
    included = fields.Boolean(
        string="Included", default=True,
        help="Untick to omit the step for this partner (deviation).")
    mandatory = fields.Boolean(string="Mandatory", default=True)
    confirm_ask = fields.Boolean(
        string="Ask for acknowledgement",
        help="We ask the partner for an acknowledgement of this message.")
    confirm_send = fields.Boolean(
        string="Send acknowledgement",
        help="We send an acknowledgement when this message arrives.")
    implicit_acceptance = fields.Boolean(
        string="Implicit acceptance",
        help="Silence = acceptance within `timeout_minutes`.")
    timeout_minutes = fields.Integer(
        string="Timeout (minutes)", default=0,
        help="How long to wait for a reply before silence counts as "
             "acceptance (implicit_acceptance) or the exchange is overdue.")
    sequence = fields.Integer(string="Sequence", default=10)
    condition_domain = fields.Char(
        string="Condition",
        help="Python domain against the source document's fields, e.g. "
             "`[('amount_total', '>', 10000)]`. Empty = always applies.")
    deviation_note = fields.Text(
        string="Deviation Note", help="Why this deviates from the standard.")

    _sql_constraints = [
        ('agreement_event_uniq', 'UNIQUE(agreement_id, business_event)',
         'One line per business event in an agreement.'),
    ]

    @api.constrains('condition_domain')
    def _check_condition_domain(self):
        for rec in self:
            if rec.condition_domain:
                try:
                    safe_eval('[]', {'__builtins__': False, **CONDITION_CONTEXT})
                    safe_eval(rec.condition_domain,
                              {'__builtins__': False, **CONDITION_CONTEXT})
                except Exception as exc:
                    raise ValidationError(_(
                        "The condition '%(domain)s' cannot be evaluated: "
                        "%(error)s", domain=rec.condition_domain,
                        error=exc)) from exc

    # ── condition evaluation (4b.5) ─────────────────────────────────────

    def applies_to(self, record):
        """Does this line apply to `record`?

        The condition is a domain against the source document (`safe_eval`).
        A condition that cannot be evaluated raises — it is never silently
        treated as "no condition".
        """
        self.ensure_one()
        if not self.condition_domain:
            return True
        if not record:
            raise UserError(_(
                "The condition on '%(line)s' needs a source document to "
                "evaluate against.", line=self.display_name))
        try:
            domain = safe_eval(self.condition_domain,
                               {'__builtins__': False, **CONDITION_CONTEXT})
            if not isinstance(domain, (list, tuple)):
                raise ValueError("condition must be a list of tuples")
            return bool(self.env[record._name].search(
                list(domain) + [('id', '=', record.id)], limit=1))
        except Exception as exc:
            raise UserError(_(
                "The condition '%(domain)s' on '%(line)s' could not be "
                "evaluated: %(error)s", domain=self.condition_domain,
                line=self.display_name, error=exc)) from exc

    def _timeout_deadline(self, start):
        """When does the agreed wait run out? (`timeout_minutes` from start)"""
        self.ensure_one()
        from datetime import timedelta
        return start + timedelta(minutes=self.timeout_minutes or 0)

    # ── copying (4b.6) ────────────────────────────────────────────────

    def _copy_vals(self):
        """Values for copying a line into a new version of the agreement."""
        self.ensure_one()
        return {
            'business_event': self.business_event,
            'included': self.included,
            'mandatory': self.mandatory,
            'confirm_ask': self.confirm_ask,
            'confirm_send': self.confirm_send,
            'implicit_acceptance': self.implicit_acceptance,
            'timeout_minutes': self.timeout_minutes,
            'sequence': self.sequence,
            'condition_domain': self.condition_domain,
            'deviation_note': self.deviation_note,
        }
