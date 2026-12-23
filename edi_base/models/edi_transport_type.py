# -*- coding: utf-8 -*-

from odoo import _, models
from odoo.exceptions import UserError


class EdiTransportType(models.AbstractModel):
    """The transport type contract (D12).

    `resolve`, `pack`, `send`, `poll`, `parse_receipt`. A transport row
    (`edi.transport.transport_type`) picks `edi.transport.type.<key>`; with no
    implementation the base contract applies. Optional methods return empty;
    `pack` and `send` raise a clear error naming the transport so a driver
    that does not implement them fails loudly instead of sending nothing.
    """

    _name = 'edi.transport.type'
    _description = 'EDI Transport Type Contract'

    def resolve(self, transport, partner, message_types=None):
        """Is `partner` reachable through this transport?

        Returns `{channel, recipient_key, reachable, detail}` or `{}`.
        """
        return {}

    def pack(self, transport, messages):
        """Pack `messages` into one payload: `{payload, filename, mimetype}`."""
        raise UserError(_(
            "Transport '%(transport)s' (type '%(type)s') does not implement "
            "pack().",
            transport=transport.name or transport.id,
            type=transport.transport_type))

    def send(self, transport, envelope):
        """Send one envelope. Returns `{provider_ref, events}`.

        The transport never writes `queue_state` or `delivery_state` — it
        returns events and the queue writes the log.
        """
        raise UserError(_(
            "Transport '%(transport)s' (type '%(type)s') does not implement "
            "send().",
            transport=transport.name or transport.id,
            type=transport.transport_type))

    def poll(self, transport, envelopes=None):
        """Collect events for sent envelopes (source 'poll'). Returns a list."""
        return []

    def parse_receipt(self, transport, raw):
        """Translate a raw receipt into `{kind, external_ref, correlation_key}`."""
        return {}
