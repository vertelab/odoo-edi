# -*- coding: utf-8 -*-

from odoo import models


class AccountMoveSendBatchWizard(models.TransientModel):
    """Batch = async (D15). `action_send_and_print` on the batch wizard is
    already the asynchronous path (the cron picks the moves up) — the delivery
    queue takes that over: one queued envelope per invoice, sent by cron.task.
    """

    _inherit = 'account.move.send.batch.wizard'

    def action_send_and_print(self, force_synchronous=False, allow_fallback_pdf=False):
        res = super().action_send_and_print(
            force_synchronous=force_synchronous, allow_fallback_pdf=allow_fallback_pdf)
        if not force_synchronous:
            self.move_ids._queue_delivery_envelopes()
        return res


class AccountMoveSendWizard(models.TransientModel):
    """Single invoice = synchronous (D15) — sent directly, no queue wait."""

    _inherit = 'account.move.send.wizard'

    def action_send_and_print(self, allow_fallback_pdf=False):
        res = super().action_send_and_print(allow_fallback_pdf=allow_fallback_pdf)
        self.move_id._queue_delivery_envelopes(synchronous=True)
        return res
