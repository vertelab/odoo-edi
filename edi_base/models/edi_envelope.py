# -*- coding: utf-8 -*-

import base64
import hashlib
import logging
import uuid
from datetime import timedelta

from odoo import models, fields, api, _
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

# Queue states owned by the queue worker (D2/D3). `delivery_state` is a
# projection of the event log — never written directly.
QUEUE_STATES = [
    ('queued', 'Queued'),
    ('packed', 'Packed'),
    ('sending', 'Sending'),
    ('accepted', 'Accepted'),
    ('retry', 'Retry'),
    ('failed', 'Failed'),
    ('cancelled', 'Cancelled'),
    ('manual', 'Manual'),
]

# Delivery levels, lowest first. The projection takes the highest level seen
# in the event log, not the last event that arrived.
KIND_LEVELS = {
    'queued': 0,
    'packed': 0,
    'submitted': 1,
    'provider_accepted': 2,
    'confirmed_pending': 3,
    'confirmed_delivered': 4,
    'recipient_acknowledged': 5,
    'recipient_rejected': 5,
    'invoice_response_accepted': 5,
    'invoice_response_rejected': 5,
    'invoice_response_paid': 6,
    'payment_received': 6,
    'confirmed_failed': 6,
    'expired': 6,
    'cancelled': 6,
    'unknown': 1,
}

# Map an event kind to the delivery_state value shown on the envelope.
KIND_TO_STATE = {
    'submitted': 'submitted',
    'provider_accepted': 'provider_accepted',
    'confirmed_pending': 'confirmed_pending',
    'confirmed_delivered': 'confirmed_delivered',
    'recipient_acknowledged': 'recipient_acknowledged',
    'recipient_rejected': 'recipient_rejected',
    'invoice_response_accepted': 'recipient_acknowledged',
    'invoice_response_rejected': 'recipient_rejected',
    'invoice_response_paid': 'payment_received',
    'payment_received': 'payment_received',
    'confirmed_failed': 'confirmed_failed',
    'expired': 'confirmed_failed',
    'cancelled': 'cancelled',
    'unknown': 'unknown',
}

MAX_ATTEMPTS = 5


class EdiEnvelope(models.Model):
    _name = 'edi.envelope'
    _description = 'Edi Envelope'

    name = fields.Char(string="Name")
    message_ids = fields.One2many("edi.message", "envelope_id", string="Messages")
    sender = fields.Many2one("res.partner", string="Sender")
    receiver = fields.Many2one("res.partner", string="Receiver")
    payload = fields.Binary(string="Payload")
    payload_filename = fields.Char(string="Payload Filename")
    type = fields.Selection(string="Type", selection=[('none', 'None')])
    state = fields.Selection(string="State", selection=[
        ('to_be_sent', 'To be sent'),('sent', 'Sent'), ('received', 'Received'), ('error', 'Error')])

    transport_id = fields.Many2one('edi.transport', string="Transport")

    # ── Queue (owned by the worker) ─────────────────────────────────────
    queue_state = fields.Selection(
        QUEUE_STATES, string="Queue State", default='queued', index=True,
        copy=False,
        help="Owned by the queue worker. `delivery_state` is a projection "
             "of the event log.")
    attempt_count = fields.Integer(string="Attempts", default=0, copy=False)
    retry_after = fields.Datetime(string="Retry After", copy=False)
    idempotency_key = fields.Char(string="Idempotency Key", copy=False)
    payload_hash = fields.Char(string="Payload Hash", copy=False)
    last_error = fields.Text(string="Last Error", copy=False)

    # ── Source document (reference) ─────────────────────────────────────
    # `reference` is the source document (e.g. account.move,<id>). It is the
    # same pattern as edi.message.reference: a computed Reference over
    # res_model/res_id, so the projection on the source document can find
    # its envelopes by `res_model` + `res_id`.
    res_model = fields.Char(string='Source Model', index=True)
    res_id = fields.Integer(string='Source Record ID', index=True)

    @api.model
    def _selection_target_model(self):
        return [(model.model, model.name)
                for model in self.env['ir.model'].sudo().search([])]

    @api.depends('res_model', 'res_id')
    def _compute_reference(self):
        for rec in self:
            if rec.res_id and rec.res_model:
                rec.reference = f"{rec.res_model},{rec.res_id}"
            else:
                rec.reference = False

    reference = fields.Reference(
        string='Reference', selection='_selection_target_model',
        compute='_compute_reference')

    # ── Event log ───────────────────────────────────────────────────────
    event_ids = fields.One2many(
        'edi.envelope.event', 'envelope_id', string="Events")

    # ── Projection (computed from the event log) ────────────────────────
    delivery_state = fields.Selection(
        selection=[
            ('none', 'No events'),
            ('submitted', 'Submitted'),
            ('provider_accepted', 'Provider accepted'),
            ('confirmed_pending', 'Confirmed pending'),
            ('confirmed_delivered', 'Confirmed delivered'),
            ('recipient_acknowledged', 'Recipient acknowledged'),
            ('recipient_rejected', 'Recipient rejected'),
            ('confirmed_failed', 'Failed'),
            ('payment_received', 'Payment received'),
            ('cancelled', 'Cancelled'),
            ('unknown', 'Unknown'),
        ],
        string="Delivery State", compute='_compute_delivery_state',
        store=False)

    _sql_constraints = [
        ('idempotency_key_uniq', 'UNIQUE(idempotency_key)',
         'The idempotency key must be unique when set.'),
    ]

    # ── Helpers ─────────────────────────────────────────────────────────

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not vals.get('idempotency_key'):
                vals['idempotency_key'] = str(uuid.uuid4())
        return super().create(vals_list)

    def _compute_payload_hash(self):
        for env in self:
            if env.payload:
                raw = base64.b64decode(env.payload)
                env.payload_hash = hashlib.sha256(raw).hexdigest()
            else:
                env.payload_hash = False

    def _add_event(self, kind, source='call', raw=None, error_code=None,
                   error_text=None, call_id=None, occurred_at=None):
        """Append one event to the log (append-only, D3)."""
        self.ensure_one()
        return self.env['edi.envelope.event']._add(
            self, kind, source=source, raw=raw, error_code=error_code,
            error_text=error_text, call_id=call_id, occurred_at=occurred_at)

    def _compute_delivery_state(self):
        for env in self:
            best = None
            best_level = -1
            for event in env.event_ids:
                level = KIND_LEVELS.get(event.kind, 1)
                if level > best_level:
                    best_level = level
                    best = event.kind
            env.delivery_state = KIND_TO_STATE.get(best, 'none') if best else 'none'

    # ── Queue worker (called by cron.task `edi_envelope_queue`) ─────────

    @api.model
    def _cron_process_queue(self, job_count=20):
        """Process queued envelopes. Called by cron.task (cadence `min`).

        Picks jobs with queue_state IN ('queued','retry') and
        FOR UPDATE SKIP LOCKED, runs each envelope in a savepoint and
        commits per envelope. Returns the number of envelopes processed.
        """
        processed = 0
        while processed < job_count:
            self.env.cr.execute("""
                SELECT id FROM edi_envelope
                 WHERE queue_state IN ('queued', 'retry')
                   AND (retry_after IS NULL OR retry_after <= now())
                 ORDER BY id
                 LIMIT 1
                   FOR UPDATE SKIP LOCKED
            """)
            row = self.env.cr.fetchone()
            if not row:
                break
            envelope = self.browse(row[0])
            try:
                with self.env.cr.savepoint():
                    envelope._process_one()
            except Exception as exc:  # noqa: BLE001 — one envelope never stops the queue
                _logger.exception('edi.envelope %s: queue processing failed', envelope.id)
                envelope._mark_failure(exc)
            processed += 1
            if getattr(self.env.cr.commit, '__name__', '') != 'forbidden':
                self.env.cr.commit()
        if processed >= job_count:
            self._trigger_queue()
        return processed

    def _process_one(self):
        """Send one envelope through its transport."""
        self.ensure_one()
        transport = self.transport_id
        if not transport:
            raise UserError(_("Envelope %s has no transport.") % self.name)
        self.queue_state = 'sending'
        result = transport.send_envelope()
        if isinstance(result, dict) and result.get('error'):
            raise UserError(result['error'])
        self.queue_state = 'accepted'
        self.state = 'sent'
        self._add_event('submitted', 'call', raw=result)
        self._add_event('provider_accepted', 'call', raw=result)

    def _mark_failure(self, exc):
        """Classify and record a failed attempt (D5/D6)."""
        self.ensure_one()
        self.attempt_count += 1
        self.last_error = str(exc)[:4000]
        self._add_event('confirmed_failed', 'call', raw={'error': str(exc)},
                        error_text=str(exc))
        if self.attempt_count >= MAX_ATTEMPTS:
            self.queue_state = 'failed'
        else:
            self.queue_state = 'retry'
            self.retry_after = fields.Datetime.now() + timedelta(
                minutes=5 * self.attempt_count)

    def action_retry(self):
        """Put a failed/retry/cancelled envelope back in the queue."""
        for env in self:
            env.write({'queue_state': 'queued', 'retry_after': False,
                       'last_error': False})
        return True

    @api.model
    def _trigger_queue(self):
        """Trigger the cron.task row when more work remains."""
        task = self.env['cron.task'].sudo()._find_by_technical_name(
            'edi_envelope_queue')
        if task:
            task._execute(owner='queue', trigger='tick')

    # ── Hooks (overridden by drivers — keep them `pass` in the base) ────

    def add_message(self, message_id):
        pass

    def fold(self):
        pass

    def split(self):
        pass

    def unfold(self):
        pass
