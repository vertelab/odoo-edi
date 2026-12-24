# -*- coding: utf-8 -*-
##############################################################################
#
#    Copyright (C) 2026 Vertel Sverige AB (<https://vertel.se>)
#
#    This program is free software: you can redistribute it and/or modify
#    it under the terms of the GNU Affero General Public License as published
#    by the Free Software Foundation, either version 3 of the License, or
#    (at your option) any later version.
#
##############################################################################
{
    'name': 'EDI: Addoro B2C Invoicing (driver)',
    'version': '18.0.1.0.0',
    'summary': 'Addoro (21grams AB) as consumer-invoicing provider — lookup, '
               'batch sending, webhook',
    'category': '',
    'description': """
Addoro (21grams AB, CTD-certified) as a selectable consumer-invoicing
provider (b2c_invoicing):

- Look-up API: lookup of the recipient's capability (eFaktura B2B/B2C,
  digital mailboxes) before sending — the gate's third source.
- Batch model: initBatchUpload -> uploadBatch -> getBatchStatus, mapped to
  a per-document outcome on each dispatch.
- Session authentication: login -> session id, sent with each call;
  renewed on expiry, one retry.
- Webhook: a public endpoint verifies the signature, answers short and
  triggers a cron — it does not process the payload.
- Terms are configured, not assumed: a provider whose terms are not
  verified cannot be activated for a company.

Credentials and the webhook secret come from Salt pillar — never from
code or the database.
    """,
    'author': 'Vertel Sverige AB',
    'website': 'https://vertel.se/apps/odoo-',
    'license': 'AGPL-3',
    'depends': ['edi_b2c'],
    'data': [
        'security/ir.model.access.csv',
        'views/b2c_provider_addoro_views.xml',
        'data/b2c_provider_addoro.xml',
        'data/cron_task.xml',
    ],
    'demo': [],
    'application': False,
    'installable': True,
    'auto_install': False,
}
