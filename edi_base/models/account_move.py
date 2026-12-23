# -*- coding: utf-8 -*-

from odoo import _, api, fields, models


class AccountMove(models.Model):
    """Delivery projection on the invoice (D11, D16).

    `delivery_state` and `delivery_envelope_ids` are computed from the
    envelope event log — never stored, never written by a channel module.
    """

    _inherit = 'account.move'

    delivery_envelope_ids = fields.Many2many(
        'edi.envelope', string="Delivery Envelopes",
        compute='_compute_delivery_projection')
    delivery_state = fields.Selection(
        selection=[
            ('none', 'Not sent'),
            ('queued', 'Queued'),
            ('submitted', 'Submitted'),
            ('provider_accepted', 'Provider accepted'),
            ('confirmed_delivered', 'Delivered'),
            ('recipient_acknowledged', 'Acknowledged'),
            ('recipient_rejected', 'Rejected'),
            ('confirmed_failed', 'Failed'),
            ('payment_received', 'Paid'),
            ('manual', 'Manual'),
        ],
        string="Delivery State", compute='_compute_delivery_projection')
    delivery_channel_id = fields.Many2one(
        'edi.channel', string="Delivery Channel",
        compute='_compute_delivery_projection')

    @api.depends()
    def _compute_delivery_projection(self):
        for move in self:
            envelopes = self.env['edi.envelope'].sudo().search([
                ('res_model', '=', 'account.move'),
                ('res_id', '=', move.id),
            ], order='id desc')
            move.delivery_envelope_ids = envelopes
            if not envelopes:
                move.delivery_state = 'none'
                move.delivery_channel_id = False
                continue
            latest = envelopes[0]
            if latest.queue_state == 'manual':
                move.delivery_state = 'manual'
            elif latest.delivery_state != 'none':
                move.delivery_state = latest.delivery_state
            else:
                move.delivery_state = 'queued' if latest.queue_state in (
                    'queued', 'packed', 'sending', 'retry') else 'none'
            move.delivery_channel_id = latest.channel_id

    def _queue_delivery_envelopes(self, synchronous=False):
        """One envelope per invoice (D15). One per channel the partner has.

        `synchronous=True` (single manual send) sends the envelope at once;
        otherwise it stays `queued` for cron.task. A partner with no channel
        gets no envelope — never a silent fallback.
        """
        envelopes = self.env['edi.envelope']
        for move in self:
            partner = move.partner_id
            if not partner:
                continue
            channel, transport, capability = \
                self.env['edi.envelope']._select_channel(partner, 'invoice')
            if not channel:
                continue
            envelope = self.env['edi.envelope'].create({
                'name': move.name,
                'res_model': 'account.move',
                'res_id': move.id,
                'receiver': partner.id,
                'sender': move.company_id.partner_id.id,
                'channel_id': channel.id,
                'transport_id': transport.id,
                'message_type': 'invoice',
            })
            self.env['edi.message'].create({
                'name': move.name,
                'message_type': 'invoice',
                'receiver': partner.id,
                'sender': move.company_id.partner_id.id,
                'res_model': 'account.move',
                'res_id': move.id,
                'envelope_id': envelope.id,
            })
            envelopes |= envelope
        if synchronous:
            envelopes._process_one()
        return envelopes

    def action_open_delivery_events(self):
        """Open the envelope's event log from the invoice (D16)."""
        self.ensure_one()
        envelope = self.env['edi.envelope'].sudo().search([
            ('res_model', '=', 'account.move'), ('res_id', '=', self.id)],
            order='id desc', limit=1)
        action = self.env['ir.actions.act_window']._for_xml_id(
            'edi_base.action_open_edi_envelope_view')
        if envelope:
            action.update({'res_id': envelope.id, 'view_mode': 'form'})
        return action
