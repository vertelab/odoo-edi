======================
EDI: XLS Order Import
======================

Import a customer's XLS purchase order through the EDI flow.

A customer sends an order as an ``.xlsx`` (or ``.csv``) attachment to the
company's XLS order mailbox (``edi.mail.alias``), or a user uploads the file
in Purchase → XLS Orders → Upload Order File. Either way the file becomes an
``edi.envelope`` → ``edi.message`` with the format ``xls:order`` →
``edi.message.unpack()`` → a draft ``purchase.order``.

Features
========

* **Format `xls:order`** — sheets ``Order``/``Header``/``Instruktioner``;
  columns matched by header name (any order), ``format_version`` 1; limits
  500 rows / 1 MiB (see ``docs/xls-order-format.md``).
* **Customer SKU mapping** — ``res.partner.xls.order.sku`` (SKU → product,
  pack size, unit, description) on the partner's *XLS Order SKUs* page. A
  saved mapping wins over a unique ``default_code`` match.
* **Pack conversion** — quantity is always product units (``qty × pack_size``);
  ``xls_pack_qty``, ``xls_pack_size``, ``xls_pack_unit`` are stored on the
  order line. No pack size found → warning, never a silent 1.
* **Price comparison** — Odoo's effective unit price vs the customer's PO
  price per pack. Per line the choice ``xls_price_choice`` (``odoo`` / ``po``)
  is stored; ``po`` replaces ``price_unit`` and clears the discount.
* **Duplicate control** — same ``payload_hash`` on another envelope, and
  ``(partner, company, partner_ref)`` against active purchase orders.
* **Incoming email** — ``edi.mail.alias``: **one mailbox per company and
  direction** (unique ``(company_id, direction)``). The address is
  ``alias_name@<the company's alias domain>`` — the company owns its domain
  (``res.company.alias_domain_id``), so a customer gets
  ``orders@<our company>.se``, not a per-customer address. The two addresses
  are shown on the company's *XLS Order* tab
  (``xls_order_purchase_email`` / ``xls_order_sale_email``). Sender allowlist
  ``res.company.xls_order_allowed_emails`` (empty = known partners only). An
  email without an attachment or from a disallowed sender is bounced; an
  unsupported attachment becomes an envelope in ``error``.
* **Direction (purchase / sale)** — the mailbox (``edi.mail.alias.direction``)
  and the wizard (``direction``) decide which order is created: ``purchase``
  (default; the sender is the vendor → ``purchase.order``) or ``sale`` (the
  sender is the buyer → ``sale.order`` with ``client_order_ref`` and
  ``commitment_date``, price from the customer's pricelist). The direction is
  stored on the envelope (``xls_order_direction``).
* **Upload wizard** — Purchase → XLS Orders → Upload Order File: preview
  (matched/unmatched rows, pack conversion, price differences), then
  *Create Draft* calls the same ``unpack()``.
* **Template** — *Create XLS Order Template* (blank or per customer with the
  customer's mapped SKUs prefilled). Columns come from the ``xls:order``
  grammar template (``edi.grammar.template``, created as data).
* **Traceability** — the envelope's event log records receiving, unpacking
  and the created order (or the error).

Depends
=======

``edi_base``, ``purchase``, ``sale``.

Usage
=====

1. On the vendor's partner card fill in *XLS Order SKUs* (customer SKU →
   product, pack size, unit).
2. On the company's *XLS Order* tab, set the allowed sender addresses and
   the mailbox.
3. Send the order file to the mailbox, or upload it in Purchase → XLS Orders.

Known limits
============

* The direction is per mailbox and per wizard run (``purchase`` default).
  One mailbox serves one direction; a company that receives both kinds of
  orders needs two mailboxes — the address is per company, not per customer
  (decided 2026-12-25).
* A company needs an ``alias_domain_id`` (Odoo's alias domain) for the
  mailbox to get an address at all; without it ``alias_email`` is empty.
* The wizard's saved choice is not remembered as a mapping — a manual
  product choice must be saved on the partner to stick.
