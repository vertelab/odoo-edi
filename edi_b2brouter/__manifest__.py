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
    'name': 'EDI: B2Brouter (Peppol Access Point)',
    'version': '18.0.1.0.0',
    'summary': 'B2Brouter REST transport: invoice out/in, order polling, '
               'status and responses, Peppol Directory lookup',
    'category': '',
    'description': """
B2Brouter as a Peppol transport in edi_base (the edi_sftp pattern):

- Capability-gated message surface: only the document types B2Brouter
  actually transports (invoices out/in, orders in, status/responses).
  Punch-out, Catalogue, DespatchAdvice, outgoing Order and Quote are
  refused with a clear error.
- Outgoing invoice: POST /accounts/{account}/invoices/import with
  send_after_import=true (synchronous receipt in the call).
- Incoming invoice: webhook-triggered fetch of GET /invoices/{id}/as/original
  into the existing Peppol parser (_process_peppol_message) — no parallel
  JSON import path. Cost discipline: only non-regenerating formats.
- Incoming order: poll GET /accounts/{account}/orders.
- Invoice Response / MLR: GET /invoices/{id}/responses and
  POST /invoices/{id}/mark_as.
- Partner lookup via the Peppol Directory (async: 202 + polling_url).
- Credentials (API key, signing_secret) come from Salt pillar.
    """,
    'author': 'Vertel Sverige AB',
    'website': 'https://vertel.se/apps/odoo-',
    'license': 'AGPL-3',
    'depends': ['edi_base', 'edi_peppol'],
    'data': [
        'security/ir.model.access.csv',
        'views/edi_transport_views.xml',
        'views/edi_envelope_views.xml',
        'data/ir_cron.xml',
    ],
    'demo': [],
    'application': False,
    'installable': True,
    'auto_install': False,
}
