# -*- coding: utf-8 -*-

import base64
import hashlib
import logging
import uuid
from datetime import timedelta

from odoo import models, fields, api, _
from odoo.exceptions import UserError

from .edi_delivery_error import classify_error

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
    type = fields.Selection(string="Type",
                            selection=[('none', 'None'), ('xls', 'XLS')])
    state = fields.Selection(string="State", selection=[
        ('to_be_sent', 'To be sent'),('sent', 'Sent'), ('received', 'Received'), ('error', 'Error')])

    transport_id = fields.Many2one('edi.transport', string="Transport")
    channel_id = fields.Many2one(
        'edi.channel', string="Channel", index=True,
        help="Destination channel (D6). The transport is what we call; the "
             "channel is where the document lands.")
    mimetype = fields.Char(string="Mime Type")
    charset = fields.Char(string="Charset", default='utf-8')
    message_type = fields.Char(string="Message Type")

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
        compute='_compute_reference', search='_search_reference')

    @api.model
    def _search_reference(self, operator, value):
        """Search by the source document (D20).

        Accepts `model,id` and a plain document number — a search for the
        invoice number finds the envelope, like Bots' `reference`.
        """
        if not isinstance(value, str) or not value:
            return [('id', '=', False)]
        if ',' in value:
            model, _, rec_id = value.partition(',')
            return [('res_model', '=', model), ('res_id', '=', int(rec_id or 0))]
        invoices = self.env['account.move'].sudo().search(
            [('name', 'ilike', value)], limit=100)
        return ['|', ('name', 'ilike', value),
                '&', ('res_model', '=', 'account.move'),
                ('res_id', 'in', invoices.ids)]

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

    # ── Channel selection, sender gate, collector (D6–D9) ───────────────

    @api.model
    def _select_channel(self, partner, message_type=None, company=None):
        """Pick the channel + transport for `partner` (D6).

        Channel comes from the partner's capabilities in the company's
        priority order; the transport is the one that serves that channel and
        declares a format for `message_type`. Returns
        `(channel, transport, capability)` — empty recordsets when there is
        no channel (never a silent fallback).
        """
        empty = (self.env['edi.channel'], self.env['edi.transport'],
                 self.env['res.partner.delivery.capability'])
        if not partner:
            return empty
        for channel, capability in partner._edi_delivery_candidates():
            transport = self.env['edi.transport'].search([
                ('channel_id', '=', channel.id)], limit=1)
            if transport:
                return channel, transport, capability
        return empty

    @api.model
    def _queue_message(self, message, company=None):
        """Put one message in the queue (D6–D9, D22).

        Selects the channel, applies the sender gate and the format check
        before packing, and either reuses an open envelope (when the
        transport's `envelope_limit` is 0) or creates one. The collector key
        is (receiver, channel, message_type, charset) — messages that differ
        in any of them never share an envelope. Returns the envelope; empty
        when the partner has no channel (no silent fallback).
        """
        company = company or self.env.company
        partner = message.receiver or message.consignee
        channel, transport, capability = self._select_channel(
            partner, message.message_type, company)
        if not channel:
            return self.env['edi.envelope']
        channel._check_sender(company)
        transport._check_format(message.message_type)
        key = {
            'receiver': partner.id,
            'channel_id': channel.id,
            'message_type': message.message_type or False,
            'charset': message.charset or 'utf-8',
        }
        envelope = self.env['edi.envelope']
        if transport.envelope_limit == 0:
            envelope = self.search([
                ('queue_state', '=', 'queued'),
                ('transport_id', '=', transport.id),
            ] + [(k, '=', v) for k, v in key.items()], limit=1)
        if not envelope:
            envelope = self.create(dict(key, **{
                'name': message.name or _("Envelope %s") % partner.name,
                'sender': (message.sender or message.consignor).id or False,
                'transport_id': transport.id,
                'res_model': message.res_model,
                'res_id': message.res_id,
            }))
        message.envelope_id = envelope
        return envelope

    # ── Queue worker (called by cron.task `edi_envelope_queue`) ─────────

    @api.model
    def _cron_process_queue(self, job_count=20):
        """Process queued envelopes. Called by cron.task (cadence `min`).

        Picks jobs with queue_state IN ('queued','retry') and
        FOR UPDATE SKIP LOCKED, runs each envelope in a savepoint and
        commits per envelope. Returns the number of envelopes processed.
        """
        # Pending ORM writes (new envelopes, retry_after, state changes) must
        # reach the database before the raw SELECT — otherwise a just-created
        # envelope is invisible to the queue (seen in full-suite runs).
        self.env.flush_all()
        retry_from = self._get_retry_from()
        processed = 0
        while processed < job_count:
            self.env.cr.execute("""
                SELECT id FROM edi_envelope
                 WHERE queue_state IN ('queued', 'retry')
                   AND (retry_after IS NULL
                        OR retry_after <= (now() AT TIME ZONE 'UTC'))
                   AND (queue_state <> 'retry'
                        OR %s IS NULL
                        OR write_date >= %s)
                 ORDER BY id
                 LIMIT 1
                   FOR UPDATE SKIP LOCKED
            """, (retry_from, retry_from))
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

    def _pack(self):
        """Pack the messages into the envelope payload (D9).

        Stores payload, filename, sha256 and mimetype BEFORE the state goes
        to `packed`. A retry reuses the same bytes (D10) — an existing
        payload is never re-packed.
        """
        self.ensure_one()
        if self.payload and self.payload_hash:
            return False
        transport = self.transport_id
        messages = self.message_ids
        for message in messages:
            transport._check_format(message.message_type)
        packed = transport._get_transport_type().pack(transport, messages) or {}
        payload = packed.get('payload')
        if isinstance(payload, bytes):
            payload = base64.b64encode(payload)
        if not payload:
            raise UserError(_(
                "The transport returned an empty payload for envelope %s.",
                self.name or self.id))
        raw = base64.b64decode(payload) if isinstance(payload, str) else payload
        self.write({
            'payload': payload,
            'payload_filename': packed.get('filename') or self.payload_filename,
            'mimetype': packed.get('mimetype'),
            'payload_hash': hashlib.sha256(raw).hexdigest(),
        })
        self.queue_state = 'packed'
        self._add_event('packed', 'call', raw={
            'filename': self.payload_filename,
            'mimetype': self.mimetype,
            'sha256': self.payload_hash,
        })
        return True

    def _process_one(self):
        """Send one envelope through its transport."""
        self.ensure_one()
        if self.queue_state == 'accepted':
            # Already handed over — a second call is the same shipment (D10).
            return True
        transport = self.transport_id
        if not transport:
            raise UserError(_("Envelope %s has no transport.") % self.name)
        self.queue_state = 'sending'
        if self.message_ids:
            self._pack()
        result = transport.send_envelope(self)
        if isinstance(result, dict) and result.get('error'):
            raise UserError(result['error'])
        self.queue_state = 'accepted'
        self.state = 'sent'
        self._add_event('submitted', 'call', raw=result)
        events = (result or {}).get('events') if isinstance(result, dict) else None
        if events:
            for event in events:
                self._add_event(event.get('kind') or 'unknown', 'call',
                                raw=event.get('raw') or event,
                                error_code=event.get('error_code'),
                                error_text=event.get('error_text'))
        else:
            self._add_event('provider_accepted', 'call', raw=result)

    def _mark_failure(self, exc):
        """Classify and record a failed attempt (D5/D6).

        Technical errors are retried with backoff; application errors stop
        the envelope at once. After MAX_ATTEMPTS the envelope is `failed`.
        """
        self.ensure_one()
        retryable, error_code = classify_error(exc)
        self.attempt_count += 1
        self.last_error = str(exc)[:4000]
        self._add_event('confirmed_failed', 'call', raw={
            'error': str(exc), 'error_code': error_code,
            'retryable': retryable},
            error_code=error_code, error_text=str(exc))
        if not retryable or self.attempt_count >= MAX_ATTEMPTS:
            self.queue_state = 'failed'
        else:
            self.queue_state = 'retry'
            self.retry_after = fields.Datetime.now() + timedelta(
                minutes=5 * self.attempt_count)
        # The worker picks the next row with plain SQL — flush first, or the
        # same envelope is selected again on the next loop iteration.
        self.flush_recordset(['queue_state', 'attempt_count', 'retry_after',
                              'last_error'])

    def action_retry(self):
        """Put a failed/retry/cancelled envelope back in the queue."""
        for env in self:
            env.write({'queue_state': 'queued', 'retry_after': False,
                       'last_error': False})
        self.flush_recordset(['queue_state', 'retry_after', 'last_error'])
        return True

    # ── retry_from (D19) ──────────────────────────────────────────────

    @api.model
    def _get_retry_from(self):
        """The start point for automatic retries (D19).

        Set the first time automatic retry is enabled. Envelopes in `retry`
        whose error is older than this are NOT picked — the Bots lesson:
        a new installation must not resend every old failure.
        """
        return self.env['ir.config_parameter'].sudo().get_param(
            'edi_base.retry_from') or None

    @api.model
    def _enable_automatic_retry(self):
        """Enable automatic retry and stamp the start point once (D19).

        The start point is `write_date` in UTC (PostgreSQL `now() AT TIME ZONE
        'UTC'`), so the timestamp must be UTC too — `fields.Datetime.now()` is
        the server's local time and would filter out a brand-new failure in any
        timezone east of UTC.
        """
        params = self.env['ir.config_parameter'].sudo()
        if not params.get_param('edi_base.retry_from'):
            params.set_param('edi_base.retry_from', self.env.cr.now())
        return params.get_param('edi_base.retry_from')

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
