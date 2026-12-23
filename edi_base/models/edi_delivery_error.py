# -*- coding: utf-8 -*-

from odoo import _, models


class EdiDeliveryError(Exception):
    """A delivery failure from a transport.

    `status` is the HTTP-like status the transport got back (5xx = technical,
    4xx = the payload or the input is wrong); `code` is the provider's own
    error code; `retryable` overrides the classification when the transport
    knows better.
    """

    def __init__(self, message, status=None, code=None, retryable=None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.retryable = retryable

    @property
    def is_retryable(self):
        """Technical errors are retried; application errors stop the envelope."""
        if self.retryable is not None:
            return self.retryable
        if self.status is None:
            return True
        return self.status >= 500 or self.status in (408, 429)


def classify_error(exc):
    """Return (retryable, code) for an exception from a transport call."""
    if isinstance(exc, EdiDeliveryError):
        return exc.is_retryable, exc.code
    return True, None
