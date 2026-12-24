# -*- coding: utf-8 -*-

import base64

from odoo import _, api, fields, models

from ..models import xls_order_parser as parser

TEMPLATE_XMLID = 'edi_xls_order.xls_order_grammar_template'


class XlsOrderTemplateWizard(models.TransientModel):
    """Generate the XLS order template — blank or per customer (D4).

    Columns come from the `xls:order` grammar template (created as data by
    this module). Per customer the `Order` sheet is prefilled with the
    customer's mapped SKUs, so the customer only fills in quantities.
    """

    _name = 'xls.order.template.wizard'
    _description = 'XLS Order Template'

    partner_id = fields.Many2one(
        'res.partner', string="Customer",
        help="Leave empty for a blank template. With a customer the "
             "customer's mapped SKUs are prefilled.")
    company_id = fields.Many2one(
        'res.company', string="Company", required=True,
        default=lambda self: self.env.company)
    include_examples = fields.Boolean(
        string="Include Example Rows", default=True,
        help="Two example rows (one piece item, one pack item) when no "
             "customer rows are given.")

    @api.model
    def _xls_order_columns(self):
        """`(name, type, required)` from the grammar template, else defaults."""
        template = self.env.ref(TEMPLATE_XMLID, raise_if_not_found=False)
        if template:
            return template._template_columns()
        return parser.DEFAULT_COLUMNS

    def _xls_order_customer_rows(self):
        self.ensure_one()
        if not self.partner_id:
            return []
        rows = []
        for mapping in self.partner_id.xls_order_sku_ids:
            if not mapping.sku:
                continue
            rows.append({
                'sku': mapping.sku,
                'description': mapping.description
                or mapping.product_id.display_name,
                'unit': mapping.unit or '',
                'units_per_pack': (mapping.pack_size
                                   if mapping.pack_size and
                                   mapping.pack_size > 1 else ''),
            })
        return rows

    def _xls_order_header_values(self):
        self.ensure_one()
        return {
            'customer_code': self.partner_id.ref or '',
            'currency': self.company_id.currency_id.name,
        }

    def generate_template(self):
        """The template bytes (`.xlsx`)."""
        self.ensure_one()
        columns = self._xls_order_columns()
        rows = self._xls_order_customer_rows()
        return parser.write_template(
            columns,
            header_values=self._xls_order_header_values(),
            rows=rows,
            examples=self.include_examples and not rows)

    def action_generate_template(self):
        self.ensure_one()
        content = self.generate_template()
        suffix = ('-%s' % self.partner_id.ref) if self.partner_id.ref else ''
        attachment = self.env['ir.attachment'].create({
            'name': 'xls-order-template%s.xlsx' % suffix,
            'datas': base64.b64encode(content),
            'mimetype': 'application/vnd.openxmlformats-officedocument'
                        '.spreadsheetml.sheet',
            'res_model': self._name, 'res_id': self.id,
        })
        return {
            'type': 'ir.actions.act_url',
            'url': '/web/content/%s?download=true' % attachment.id,
            'target': 'self',
        }
