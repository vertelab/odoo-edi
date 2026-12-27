==============
EDI: B2Brouter
==============

B2Brouter as an EDI transport for Odoo 18 — a Peppol Access Point driven
through B2Brouter's REST API.

What it covers
==============

Incoming
--------

* Invoices (Peppol BIS 3) via webhook or the fallback poll, fed to the
  existing ``_process_peppol_message`` parser.
* Orders (``GET /accounts/{account}/orders``), unpacked to
  ``purchase.order``.
* Invoice Response / MLR (``GET /invoices/{id}/responses``), recorded on
  the existing envelope with source ``poll``.

Outgoing
--------

* Invoice and credit note (``POST /accounts/{account}/invoices/import``),
  optionally ``send_after_import``.
* State changes (``issued_invoice.state_change``) update the existing
  envelope, found by ``b2brouter_invoice_id`` — they never create a new one.

Directory
---------

* ``GET /schemes`` — the EAS/ICD mapping.
* ``GET /directory/{country}/{scheme}/{id}`` — with ``202`` + ``polling_url``
  polling. Outcomes: ``200`` found, ``404`` not found, ``422`` invalid
  identifier, ``424`` dependency error.
* The directory cannot be searched or enumerated by name — a lookup needs an
  identifier.

What it does NOT cover
======================

The API surface is capped by B2Brouter: punch-out, catalogue, outgoing
orders, order responses, despatch advice and quote are refused with a
clear error (``_b2brouter_check_outgoing``). Those go on the existing
transport — ``edi_peppol`` or ``edi_gs1``.

Configuration
=============

``edi.transport`` with ``type = 'b2brouter'``:

``b2brouter_environment``
    ``sandbox`` / ``staging`` / ``production``. The API key prefix must
    match: ``test_`` for sandbox, ``stag_`` for staging; a test key is
    refused in production.

``b2brouter_base_url``, ``b2brouter_account_id``, ``b2brouter_api_version``
    The account and the ``X-B2B-API-Version`` header value.

``b2brouter_pillar_file``
    Path to the Salt-rendered pillar file (mode 640) holding
    ``api_key`` and ``signing_secret``. Secrets live here, never in the
    database or in code.

``b2brouter_webhook_token``
    Shared token in the webhook route
    ``/edi_b2brouter/webhook/<token>``. The route verifies the HMAC of the
    raw body (``t=<unix>,s=<hmac>``) and only wakes the poll — it never
    processes the payload.

``b2brouter_download_format``
    Allowlist: ``original`` or ``legal``. Regenerating formats are refused
    (cost discipline).

Webhook
=======

``POST /edi_b2brouter/webhook/<token>`` with header
``X-B2Brouter-Signature: t=<unix>,s=<hmac-sha256>`` where the HMAC covers
``<t>.<raw body>`` and ``t`` must be within 300 seconds. The signing secret
is only returned when the webhook is created
(``_b2brouter_create_webhook``) — lose it and the webhook has to be
recreated.

Monitoring
==========

``_b2brouter_account_usage()`` returns ``transactions_count``,
``transactions_limit`` and ``percent``. ``_b2brouter_health()`` reports the
last successful fetch and the last webhook.

License
=======

AGPL-3.

Credits
=======

* Vertel AB
