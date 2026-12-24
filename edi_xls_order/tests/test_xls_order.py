# -*- coding: utf-8 -*-

import base64
import io

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests.common import TransactionCase

from ..models import xls_order_parser as parser


def _xlsx_from_dicts(header_values, rows, columns=None,
                     shuffle_columns=False):
    """Build an XLSX payload the way a customer's file looks."""
    import xlsxwriter
    columns = columns or ['sku', 'qty', 'price', 'description', 'unit',
                          'units_per_pack', 'delivery_date']
    if shuffle_columns:
        columns = list(reversed(columns))
    buf = io.BytesIO()
    wb = xlsxwriter.Workbook(buf, {'in_memory': True})
    sheet = wb.add_worksheet('Order')
    for index, name in enumerate(columns):
        sheet.write(0, index, name)
    for row_index, row in enumerate(rows, start=1):
        for index, name in enumerate(columns):
            value = row.get(name)
            if value not in (None, ''):
                sheet.write(row_index, index, value)
    header = wb.add_worksheet('Header')
    for row_index, (key, value) in enumerate(header_values.items()):
        header.write(row_index, 0, key)
        header.write(row_index, 1, value)
    wb.close()
    return base64.b64encode(buf.getvalue())


class TestXlsOrder(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context,
                                       tracking_disable=True))
        cls.company = cls.env.company
        cls.vendor = cls.env['res.partner'].create({
            'name': 'XLS Vendor', 'email': 'vendor@example.com',
            'supplier_rank': 1})
        cls.uom_unit = cls.env.ref('uom.product_uom_unit')
        cls.product_piece = cls.env['product.product'].create({
            'name': 'XLS Piece', 'default_code': 'P-100',
            'standard_price': 10.0, 'list_price': 10.0, 'purchase_ok': True})
        cls.product_pack = cls.env['product.product'].create({
            'name': 'XLS Pack', 'default_code': 'P-200',
            'standard_price': 2.6, 'list_price': 2.6, 'purchase_ok': True})

    def _message(self, rows, header=None, shufle=False, name='order.xlsx'):
        payload = _xlsx_from_dicts(header or {
            'format_version': 1,
            'customer_reference': 'PO-1000',
            'currency': self.company.currency_id.name,
        }, rows, shuffle_columns=shufle)
        return self.env['edi.message'].create({
            'name': name,
            'message_format_id': self.env['edi.message.format'].search(
                [('name', '=', 'xls:order')], limit=1).id,
            'payload': payload,
            'payload_filename': name,
            'sender': self.vendor.id,
            'message_type': 'purchase_order',
        })

    # ── 1.3 / 1.5 / 3.2 — parser, version, unpack to draft ─────────────

    def test_01_parser_reads_columns_in_any_order(self):
        payload = _xlsx_from_dicts({
            'format_version': 1, 'customer_reference': 'PO-1'}, [
            {'sku': 'P-100', 'qty': 2, 'price': 10.0, 'unit': 'styck'},
        ], shuffle_columns=True)
        data = parser.read_payload(payload, filename='x.xlsx')
        self.assertEqual(data['rows'][0]['sku'], 'P-100')
        self.assertEqual(data['rows'][0]['qty'], '2')
        self.assertEqual(data['header']['customer_reference'], 'PO-1')

    def test_02_version_too_high_is_rejected(self):
        payload = _xlsx_from_dicts({
            'format_version': 2, 'customer_reference': 'PO-1'}, [
            {'sku': 'P-100', 'qty': 1}])
        with self.assertRaises(parser.XlsOrderError):
            parser.read_payload(payload, filename='x.xlsx')

    def test_03_unpack_creates_draft_purchase_order(self):
        message = self._message([
            {'sku': 'P-100', 'qty': 2, 'price': 10.0, 'unit': 'styck'},
            {'sku': 'P-200', 'qty': 4, 'price': 30.0, 'unit': 'kartong',
             'units_per_pack': 12},
        ])
        order = message.unpack()
        self.assertEqual(order.state, 'draft')
        self.assertEqual(order.partner_id, self.vendor)
        self.assertEqual(order.partner_ref, 'PO-1000')
        self.assertEqual(len(order.order_line), 2)
        line_pack = order.order_line.filtered(
            lambda l: l.product_id == self.product_pack)
        self.assertEqual(line_pack.product_qty, 48.0)
        self.assertEqual(line_pack.xls_pack_qty, 4.0)
        self.assertEqual(line_pack.xls_pack_size, 12.0)
        self.assertEqual(line_pack.xls_pack_unit, 'kartong')
        self.assertEqual(message.res_model, 'purchase.order')
        self.assertEqual(message.res_id, order.id)

    # ── 2.2 — matchning ────────────────────────────────────────────────

    def test_04_sku_mapping_first_then_default_code(self):
        self.env['res.partner.xls.order.sku'].create({
            'partner_id': self.vendor.id, 'sku': 'ABC-12',
            'product_id': self.product_pack.id, 'pack_size': 12,
            'unit': 'kartong'})
        analysis = self._message([
            {'sku': 'ABC-12', 'qty': 2, 'unit': 'kartong'},
            {'sku': 'P-100', 'qty': 1, 'unit': 'styck'},
            {'sku': 'UNKNOWN-1', 'qty': 1, 'unit': 'styck'}]).\
            _xls_order_analyse(self.vendor, self.company)
        rows = analysis['rows']
        self.assertEqual(rows[0]['match'], 'mapping')
        self.assertEqual(rows[0]['product_id'], self.product_pack.id)
        self.assertEqual(rows[0]['qty_units'], 24.0)
        self.assertEqual(rows[1]['match'], 'default_code')
        self.assertEqual(rows[2]['product_id'], False)
        self.assertEqual(analysis['unmatched'], 1)

    def test_05_unmatched_row_is_not_silenced(self):
        message = self._message([
            {'sku': 'NOPE', 'qty': 1, 'unit': 'styck'}])
        order = message.unpack()
        self.assertEqual(len(order.order_line), 0)
        self.assertIn('no matching product', order.message_ids[0].body or
                      order.message_ids[-1].body)

    # ── 3.5 — prisjämförelse ───────────────────────────────────────────

    def test_06_price_choice_po_clears_discount(self):
        message = self._message([
            {'sku': 'P-200', 'qty': 1, 'price': 30.0, 'unit': 'kartong',
             'units_per_pack': 12}])
        order = message.unpack()
        line = order.order_line[0]
        self.assertEqual(line.xls_price_choice, 'po')
        self.assertEqual(line.price_unit, 2.5)
        self.assertEqual(line.discount, 0.0)

    def test_07_price_choice_odoo_keeps_odoo_price(self):
        message = self._message([
            {'sku': 'P-200', 'qty': 1, 'price': 30.0, 'unit': 'kartong',
             'units_per_pack': 12}])
        order = message.with_context(
            xls_order_price_choices={'P-200': 'odoo'}).unpack()
        line = order.order_line[0]
        self.assertEqual(line.xls_price_choice, 'odoo')
        self.assertNotEqual(line.price_unit, 2.5)

    # ── 2.4 / 3.4 — dubblett ───────────────────────────────────────────

    def test_08_duplicate_reference_reuses_order(self):
        rows = [{'sku': 'P-100', 'qty': 1, 'unit': 'styck'}]
        first = self._message(rows).unpack()
        envelope = self.env['edi.envelope'].create({'name': 'x', 'type': 'xls'})
        second = self._message(rows)._xls_order_analyse(
            self.vendor, self.company)
        existing = self.env['purchase.order']._xls_order_find_duplicate(
            self.vendor, self.company, 'PO-1000')
        self.assertEqual(existing, first)
        self.assertTrue(second['header']['customer_reference'])

    # ── 3.3 — händelselogg ─────────────────────────────────────────────

    def test_09_envelope_events_on_import(self):
        envelope = self.env['edi.envelope'].create({
            'name': 'mail med bilaga',
            'type': 'xls',
            'state': 'received',
            'sender': self.vendor.id,
            'company_id': self.company.id,
            'payload': self._message(
                [{'sku': 'P-100', 'qty': 1, 'unit': 'styck'}]).payload,
            'payload_filename': 'order.xlsx',
            'message_type': 'purchase_order',
        })
        envelope._add_event('confirmed_delivered', 'call',
                            raw={'stage': 'received'})
        order = envelope._xls_order_unfold()
        self.assertTrue(order)
        self.assertEqual(envelope.state, 'received')
        kinds = envelope.event_ids.mapped('kind')
        self.assertIn('confirmed_delivered', kinds)
        self.assertIn('recipient_acknowledged', kinds)
        self.assertEqual(envelope.res_model, 'purchase.order')
        self.assertEqual(envelope.res_id, order.id)

    def test_19_same_payload_hash_does_not_create_second_order(self):
        payload = self._message([
            {'sku': 'P-100', 'qty': 1, 'unit': 'styck'},
            {'sku': 'P-200', 'qty': 1, 'unit': 'kartong',
             'units_per_pack': 12}]).payload
        first = self.env['edi.envelope'].create({
            'name': 'first', 'type': 'xls', 'state': 'received',
            'sender': self.vendor.id, 'company_id': self.company.id,
            'payload': payload, 'payload_filename': 'order.xlsx'})
        order = first._xls_order_unfold()
        self.assertTrue(order)
        second = self.env['edi.envelope'].create({
            'name': 'same file again', 'type': 'xls', 'state': 'received',
            'sender': self.vendor.id, 'company_id': self.company.id,
            'payload': payload, 'payload_filename': 'order.xlsx'})
        again = second._xls_order_unfold()
        self.assertEqual(again, order)
        self.assertEqual(second.res_id, order.id)
        self.assertEqual(len(self.env['purchase.order'].search(
            [('partner_id', '=', self.vendor.id)])), 1)

    def test_10_envelope_error_on_bad_payload(self):
        envelope = self.env['edi.envelope'].create({
            'name': 'trasig',
            'type': 'xls',
            'state': 'received',
            'payload': base64.b64encode(b'not an xlsx file'),
            'payload_filename': 'order.xlsx',
            'company_id': self.company.id,
        })
        order = envelope._xls_order_unfold()
        self.assertFalse(order)
        self.assertEqual(envelope.state, 'error')
        self.assertIn('confirmed_failed', envelope.event_ids.mapped('kind'))

    # ── 4.2 — e-postvägen ──────────────────────────────────────────────

    def test_11_email_without_attachment_is_rejected(self):
        mailbox = self.env['edi.mail.alias'].create({
            'name': 'xlsorders-test', 'company_id': self.company.id})
        error = mailbox._alias_get_error(
            None, {'attachments': [], 'email_from': self.vendor.email},
            mailbox.alias_id)
        self.assertTrue(error)
        self.assertEqual(error.code, 'xls_order_no_attachment')

    def test_12_email_from_unknown_sender_is_rejected(self):
        mailbox = self.env['edi.mail.alias'].create({
            'name': 'xlsorders-test2', 'company_id': self.company.id})
        payload = self._message(
            [{'sku': 'P-100', 'qty': 1}]).payload
        error = mailbox._alias_get_error(
            None, {'attachments': [('order.xlsx',
                                    base64.b64decode(payload), None)],
                   'email_from': 'stranger@unknown.invalid'},
            mailbox.alias_id)
        self.assertTrue(error)
        self.assertEqual(error.code, 'xls_order_sender_not_allowed')

    def test_13_email_with_xlsx_creates_envelope(self):
        mailbox = self.env['edi.mail.alias'].create({
            'name': 'xlsorders-test3', 'company_id': self.company.id})
        raw = base64.b64decode(self._message([
            {'sku': 'P-100', 'qty': 3, 'unit': 'styck'}]).payload)
        envelope = mailbox.message_new({
            'subject': 'PO-1000',
            'email_from': self.vendor.email,
            'attachments': [('order.xlsx', raw, None)],
        }, {'company_id': self.company.id, 'mailbox_id': mailbox.id})
        self.assertEqual(envelope, mailbox)
        created = mailbox.last_envelope_id
        self.assertEqual(created.type, 'xls')
        self.assertEqual(created.sender, self.vendor)
        self.assertTrue(created.res_id,
                        created.event_ids.mapped('error_text'))
        self.assertEqual(self.env['purchase.order'].browse(
            created.res_id).state, 'draft')

    def test_14_email_with_unknown_attachment_is_error(self):
        mailbox = self.env['edi.mail.alias'].create({
            'name': 'xlsorders-test4', 'company_id': self.company.id})
        envelope = mailbox._xls_order_envelope_from_email({
            'subject': 'faktura',
            'email_from': self.vendor.email,
            'attachments': [('invoice.pdf',
                             base64.b64encode(b'%PDF-1.4'), None)],
        })
        self.assertEqual(envelope.type, 'none')
        self.assertEqual(envelope.state, 'error')
        self.assertIn('confirmed_failed', envelope.event_ids.mapped('kind'))

    # ── 1.4 / 5.1–5.2 — mall och wizard ────────────────────────────────

    def test_15_template_roundtrip_reads_by_parser(self):
        wizard = self.env['xls.order.template.wizard'].create({
            'company_id': self.company.id, 'include_examples': True})
        content = wizard.generate_template()
        data = parser.read_payload(base64.b64encode(content),
                                   filename='mall.xlsx')
        self.assertEqual(len(data['rows']), 2)

    def test_16_template_per_customer_prefills_skus(self):
        self.env['res.partner.xls.order.sku'].create({
            'partner_id': self.vendor.id, 'sku': 'ABC-12',
            'product_id': self.product_pack.id, 'pack_size': 12})
        wizard = self.env['xls.order.template.wizard'].create({
            'company_id': self.company.id, 'partner_id': self.vendor.id})
        content = wizard.generate_template()
        data = parser.read_payload(base64.b64encode(content),
                                   filename='mall.xlsx',
                                   require_quantities=False)
        self.assertEqual(data['rows'][0]['sku'], 'ABC-12')
        # an unfilled per-customer template is rejected as an order
        with self.assertRaises(parser.XlsOrderError):
            parser.read_payload(base64.b64encode(content),
                                filename='mall.xlsx')

    def test_17_wizard_preview_then_create_draft(self):
        payload = self._message([
            {'sku': 'P-100', 'qty': 2, 'price': 10.0, 'unit': 'styck'},
            {'sku': 'NEW-1', 'qty': 1, 'unit': 'styck'}]).payload
        wizard = self.env['xls.order.upload.wizard'].create({
            'file_data': payload, 'file_name': 'order.xlsx',
            'partner_id': self.vendor.id,
            'company_id': self.company.id})
        wizard.action_preview()
        self.assertEqual(wizard.state, 'preview')
        self.assertEqual(len(wizard.line_ids), 2)
        self.assertEqual(wizard.unmatched_count, 1)
        self.assertFalse(self.env['purchase.order'].search(
            [('partner_id', '=', self.vendor.id)]))
        line_new = wizard.line_ids.filtered(lambda l: l.sku == 'NEW-1')
        line_new.product_id = self.product_pack
        wizard.action_create_draft()
        order = self.env['purchase.order'].search(
            [('partner_id', '=', self.vendor.id)])
        self.assertEqual(len(order), 1)
        self.assertEqual(order.state, 'draft')
        self.assertEqual(len(order.order_line), 2)
        self.assertEqual(
            order.order_line.filtered(
                lambda l: l.xls_sku == 'NEW-1').xls_match_type, 'manual')

    def test_18_wizard_blocks_missing_product_choice(self):
        payload = self._message([
            {'sku': 'NEW-1', 'qty': 1, 'unit': 'styck'}]).payload
        wizard = self.env['xls.order.upload.wizard'].create({
            'file_data': payload, 'file_name': 'order.xlsx',
            'partner_id': self.vendor.id,
            'company_id': self.company.id})
        wizard.action_preview()
        with self.assertRaises(UserError):
            wizard.action_create_draft()

    def test_20_xls_order_in_joins_the_route_selection(self):
        values = [v for v, _l in
                  self.env['edi.route']._fields['route_type']
                  ._description_selection(self.env)]
        self.assertIn('generic', values)
        self.assertIn('xls_order_in', values)
        route = self.env['edi.route'].create({
            'route_type': 'xls_order_in', 'direction': 'in'})
        self.assertEqual(route.route_type, 'xls_order_in')
        self.assertEqual(route.display_name, 'XLS Order Incoming')
