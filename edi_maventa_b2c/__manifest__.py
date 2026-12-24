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
    'name': 'EDI: Maventa B2C Invoicing (driver)',
    'version': '18.0.1.0.0',
    'summary': 'Maventa (Visma) as consumer-invoicing provider',
    'category': '',
    'description': """
Maventa B2CSE driver: OAuth2 client_credentials, the b2cse agreement,
addressing with the personal identity number in the invoice XML, sending
via POST /v1/invoices, status and channel from the action log
(GET /v1/invoices/{id}/actions) and rerouting as the stated fallback path.

Credentials come from Salt pillar — never from code or the database.
    """,
    'author': 'Vertel Sverige AB',
    'website': 'https://vertel.se/apps/odoo-',
    'license': 'AGPL-3',
    'depends': ['edi_b2c'],
    'data': [
        'security/ir.model.access.csv',
        'views/edi_transport_views.xml',
        'data/b2c_provider_maventa.xml',
        'data/cron_task.xml',
    ],
    'demo': [],
    'application': False,
    'installable': True,
    'auto_install': False,
}
