# -*- coding: utf-8 -*-
"""EDIFACT APERAK / CONTRL — acknowledgement generation (ESAP 20.1 / 0.1.1).

Two acknowledgement levels (matching `edi.envelope.event.kind`):
  - CONTRL (technical acknowledgement, AT 0.1.1 / MS 11): the interchange
    was received and syntactically accepted/rejected.
  - APERAK (application acknowledgement, AT 0.1.2 Message receipt
    notification): the business document was received and accepted/rejected.

The acknowledgement is packed as an `edi.message` with the matching
`edi.message.format` and recorded in `edi.envelope.event` as
`provider_accepted` (the simple form: the message was taken into our
system). The event log is the truth; the acknowledgement is what makes the
other side see it.
"""

import base64
import logging
from datetime import datetime

from odoo import _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

# CONTRL action codes (UN/EDIFACT 0083)
CONTRL_RECEIVED = '7'      # Interchange/message received
CONTRL_REJECTED = '4'      # Interchange/message rejected

# APERAK document codes (BGM 1001)
APERAK_ACCEPTED = '312'    # acknowledged (received, accepted)
APERAK_REJECTED = '312'    # Note: ESAP uses BGM 312 + action code T3004=7
APERAK_ACCEPT = '7'        # T3004 action code 7 = message acknowledged


class EdiMessageAck(models.Model):
    _inherit = 'edi.message'

    @api.model
    def pack_contrl(self, envelope, accepted=True):
        """Generate a CONTRL for an incoming envelope (technical ack)."""
        receipt_ref = envelope.name or str(envelope.id)
        ts = datetime.now().strftime('%y%m%d:%H%M')
        bgm = CONTRL_RECEIVED if accepted else CONTRL_REJECTED
        segments = [
            "UNA:+.? '",
            "UNH+1+CONTRL:D:96A:UN'",
            "BGM+%s+%s+9'" % (bgm, receipt_ref),
            "DTM+137:%s:102'" % datetime.now().strftime('%Y%m%d'),
            "UCI+%s:%s'" % (receipt_ref, 'OK' if accepted else 'ER'),
            "UNT+%s+1'" % 6,
        ]
        return self._create_ack_message(
            envelope, 'CONTRL', '\n'.join(segments), accepted)

    @api.model
    def pack_aperak(self, message, accepted=True):
        """Generate an APERAK for an incoming business document."""
        envelope = message.envelope_id or self.env['edi.envelope']
        doc_ref = message.name or str(message.id)
        segments = [
            "UNA:+.? '",
            "UNH+1+APERAK:D:96A:UN'",
            "BGM+%s+%s+9'" % (APERAK_ACCEPTED, doc_ref),
            "DTM+137:%s:102'" % datetime.now().strftime('%Y%m%d'),
            "RFF+ON:%s'" % doc_ref,
            "FTX+AAI+++%s'" % (APERAK_ACCEPT if accepted else
                               CONTRL_REJECTED),
            "UNT+%s+1'" % 6,
        ]
        return self._create_ack_message(
            envelope, 'APERAK', '\n'.join(segments), accepted,
            source_message=message)

    @api.model
    def _create_ack_message(self, envelope, ack_type, content, accepted,
                            source_message=None):
        """Create the acknowledgement message and record it in the log."""
        fmt = self.env['edi.message.format'].search(
            [('name', '=', '%s:D:96A' % ack_type)], limit=1)
        if not fmt:
            fmt = self.env['edi.message.format'].create({
                'name': '%s:D:96A' % ack_type,
                'description': 'EDIFACT %s' % ack_type})
        vals = {
            'name': '%s %s' % (ack_type, envelope.name or 'ack'),
            'message_format_id': fmt.id,
            'payload': base64.b64encode(content.encode('utf-8')),
            'payload_filename': '%s_%s.edi' % (ack_type.lower(),
                                               envelope.id or 'msg'),
        }
        if envelope:
            vals.update({
                'sender': envelope.receiver.id,
                'receiver': envelope.sender.id,
                'envelope_id': envelope.id,
            })
        if source_message is not None:
            vals.update({
                'res_model': source_message.res_model,
                'res_id': source_message.res_id,
            })
        msg = self.create(vals)
        # The ack is a receipt-level event on the envelope it answers
        if envelope:
            envelope._add_event(
                'provider_accepted' if accepted else 'recipient_rejected',
                'call', raw={'ack': ack_type, 'accepted': accepted,
                             'message': msg.name},
                error_text=None if accepted else 'rejected')
        _logger.info("%s generated for %s (accepted=%s)",
                     ack_type, envelope.name if envelope else '?', accepted)
        return msg
