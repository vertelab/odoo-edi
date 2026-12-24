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
#    This program is distributed in the hope that it will be useful,
#    but WITHOUT ANY WARRANTY; without even the implied warranty of
#    MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#    GNU Affero General Public License for more details.
#
#    You should have received a copy of the GNU Affero General Public License
#    along with this program.  If not, see <http://www.gnu.org/licenses/>.
#
##############################################################################
{
    'name': 'EDI: B2C Invoicing (neutral)',
    'version': '18.0.1.0.0',
    'summary': 'Vendor-neutral consumer invoicing: provider choice, '
               'capability gate, fallback order and delivery status',
    'category': '',
    'description': """
Consumer invoicing to private individuals (eFaktura in the bank, digital
mailbox, email, paper) through a selectable CTD provider.

This module is the vendor-neutral layer: which provider applies, the
capability gate (what the recipient can receive), the fallback order and the
delivery status. Provider modules (edi_maventa_b2c, edi_addoro_b2c)
implement the operations. No provider names in the terms or the model
except the choice of provider.
    """,
    'author': 'Vertel Sverige AB',
    'website': 'https://vertel.se/apps/odoo-',
    'license': 'AGPL-3',
    'depends': ['edi_base', 'account'],
    'data': [
        'security/ir.model.access.csv',
        'views/b2c_views.xml',
        'views/res_partner_views.xml',
        'views/res_company_views.xml',
        'views/account_move_views.xml',
        'data/b2c_data.xml',
    ],
    'demo': [],
    'application': False,
    'installable': True,
    'auto_install': False,
}
