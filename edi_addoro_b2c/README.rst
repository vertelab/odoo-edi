==================================
EDI: Addoro B2C Invoicing (driver)
==================================

Addoro (21grams AB, CTD-certified) as a consumer-invoicing provider for
``edi_b2c``.

Operations
==========

- **Look-up API** — the gate's third source; only when it covers the
  recipient's country (``lookup_countries``). Answers eFaktura B2B/B2C and
  digital mailboxes; no answer is "cannot receive digitally".
- **Batch sending** — ``initBatchUpload`` -> ``uploadBatch`` ->
  ``getBatchStatus``, mapped to a per-document outcome on each dispatch.
- **Webhook** — ``POST /edi_addoro_b2c/webhook/<token>``: verifies the
  signature against the raw body, answers short and triggers a cron.
  The payload is never processed in the controller.
- **Session authentication** — login -> session id per connection; renewed
  on expiry, one retry.

Terms are configured, not assumed: a provider whose terms are not verified
in the company configuration cannot be activated.
