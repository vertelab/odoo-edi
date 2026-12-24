=============================
EDI: Maventa B2C Invoicing
=============================

Maventa (Visma) as a consumer-invoicing provider (CTD/aggregator) for
``edi_b2c``.

Operations
==========

- **Authentication** — OAuth2 ``client_credentials`` against
  ``POST /oauth2/token`` (60 min token, cached per connection, 401 -> refresh
  and retry once). Credentials from Salt pillar (the provider's
  ``pillar_file``), never from code or the database.
- **B2CSE agreement** — ``POST|GET /v1/services/b2cse/agreement``
  [EXPERIMENTAL]; requires ``account_number`` + ``account_type``.
- **Sending** — ``POST /v1/invoices`` (multipart: ``file`` + ``format`` +
  ``recipient_type=consumer``). The personal identity number goes in the
  invoice XML (``EndpointID``, ``schemeID="0007"``), not in ``recipient_ssn``
  (Norwegian only).
- **Status** — ``GET /v1/invoices/{id}/actions`` (type, channel, key,
  happened_at) is the source, not the billing codes.
- **Reroute** — ``PUT /v1/invoices/{id}/reroute/{einvoice,email,print}`` as
  the stated fallback path.

Terms
=====

Credit notes are not supported via B2C; at least 3 days lead time;
Swedish organisation number; OCR-enabled Bankgiro/Plusgiro; attachments
max 10 MB (else dropped). Terms come from the company configuration
(``b2c_terms_verified``) — nothing is assumed from another provider.

Configuration
=============

- ``res.company.b2c_provider_id`` = the Maventa provider.
- ``b2c.provider.pillar_file`` = path to the Salt-rendered credential file.

Tests
=====

Maventa has no Swedish consumer route in its test environment. The tests run
against the mocked HTTP interface built on the documented response contracts
(``tests/test_maventa_b2c.py``).
