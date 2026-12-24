# -*- coding: utf-8 -*-
{
    'name': 'EDI: XLS Order Import',
    'version': '18.0.1.2.0',
    'summary': 'Incoming customer purchase orders as XLS through the EDI flow',
    'category': 'Inventory/Purchase',
    'description': """
Import a customer's XLS purchase order through the EDI flow (edi.envelope ->
edi.message -> edi.message.format `xls:order` -> purchase.order draft), with
customer SKU mapping, pack conversion, price comparison and duplicate control.
""",
    'author': 'Vertel Sverige AB',
    'website': 'https://vertel.se/apps/odoo-',
    'license': 'AGPL-3',
    'depends': ['edi_base', 'purchase', 'sale'],
    'data': [
        'security/ir.model.access.csv',
        'data/xls_order_data.xml',
        'wizard/xls_order_upload_wizard_view.xml',
        'wizard/xls_order_template_wizard_view.xml',
        'views/res_partner_view.xml',
        'views/purchase_order_view.xml',
        'views/edi_mail_alias_view.xml',
        'views/menu.xml',
    ],
    'demo': [],
    'application': False,
    'installable': True,
    'auto_install': False,
}
