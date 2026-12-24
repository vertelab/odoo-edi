===============================
EDI: B2C Invoicing (neutral)
===============================

The vendor-neutral consumer-invoicing layer (``b2c_invoicing``): which
provider applies, the capability gate, the fallback order and the delivery
status. Providers (``edi_maventa_b2c``, ``edi_addoro_b2c``) implement the
operations.

Models
======

- ``b2c.provider`` — a consumer-invoicing provider; the neutral operations
  ``_b2c_lookup``, ``_b2c_send``, ``_b2c_read_status``, ``_b2c_reroute``,
  ``_b2c_check_terms``.
- ``b2c.send`` — one consumer dispatch: gate answer (channel, source, time),
  terms, channel, provider reference, status and fallback history.

Gate
====

Priority: own flags -> central register (CAR, reserved) -> provider lookup
(only when it covers the recipient's country) -> unknown. A gate that cannot
be answered is always **no** — never "send anyway".
