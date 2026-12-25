# -*- coding: utf-8 -*-

import base64
import io

from odoo.exceptions import UserError, ValidationError
from odoo.tests.common import TransactionCase


class TestEdiRouteGrammar(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True))
        cls.partner = cls.env['res.partner'].create({
            'name': 'Grammar Partner', 'email': 'grammar@example.com'})
        cls.partner2 = cls.env['res.partner'].create({
            'name': 'Grammar Partner 2', 'email': 'grammar2@example.com'})
        cls.transport = cls.env['edi.transport'].create({
            'name': 'Grammar transport', 'transport_type': 'test'})
        cls.format = cls.env['edi.message.format'].create({
            'name': 'xls:order'})

    # ── 1.1–1.4 route direction, partner, session ────────────────────

    def test_01_route_direction_and_partner(self):
        route = self.env['edi.route'].create({
            'route_type': 'generic', 'direction': 'in',
            'partner_id': self.partner.id,
        })
        self.assertEqual(route.direction, 'in')
        self.assertEqual(route.partner_id, self.partner)
        # partner.route_id is set automatically when empty
        self.assertEqual(self.partner.route_id, route)

    def test_02_partner_two_routes(self):
        out = self.env['edi.route'].create({
            'route_type': 'generic', 'direction': 'out',
            'partner_id': self.partner.id})
        self.env['edi.route'].create({
            'route_type': 'generic', 'direction': 'in',
            'partner_id': self.partner.id})
        routes = self.env['edi.route'].search(
            [('partner_id', '=', self.partner.id)])
        self.assertEqual(len(routes), 2)
        self.assertIn(out, routes)

    def test_03_create_edi_session_filters_direction(self):
        route = self.env['edi.route'].create({
            'route_type': 'generic', 'direction': 'out',
            'route_line_ids': [
                (0, 0, {'message_format_id': self.format.id,
                        'direction': 'out'}),
                (0, 0, {'message_format_id': self.format.id,
                        'direction': 'in'}),
                (0, 0, {'message_format_id': self.format.id}),
            ],
        })
        session = route.create_edi_session()
        # the out line + the direction-less line; not the in line
        self.assertEqual(len(session.sessions_line_ids), 2)

    def test_04_safe_domain_rejects_eval(self):
        line = self.env['edi.route.line'].create({
            'route_id': self.env['edi.route'].create({'direction': 'in'}).id,
            'domain': "[('partner_id', '=', __import__('os').getpid())]"})
        with self.assertRaises(UserError):
            self.env['edi.route']._safe_domain(line)
        ok = self.env['edi.route.line'].create({
            'route_id': line.route_id.id,
            'domain': "[('partner_id', '=', 1)]"})
        self.assertEqual(self.env['edi.route']._safe_domain(ok),
                         [('partner_id', '=', 1)])

    # ── 2.1–2.5 grammar ───────────────────────────────────────────────

    def _grammar(self, **kw):
        vals = {
            'name': 'XLS order',
            'format': 'xls',
            'version': 1,
            'column_ids': [
                (0, 0, {'name': 'sku', 'type': 'text', 'required': True, 'position': 1}),
                (0, 0, {'name': 'qty', 'type': 'decimal', 'required': True, 'position': 2}),
                (0, 0, {'name': 'price', 'type': 'decimal', 'position': 3}),
            ],
        }
        vals.update(kw)
        return self.env['edi.grammar'].create(vals)

    def test_05_grammar_column_constraints(self):
        grammar = self._grammar()
        with self.assertRaises(Exception):
            self.env['edi.grammar.column'].create({
                'grammar_id': grammar.id, 'name': 'sku', 'type': 'text'})

    def test_06_validate_ok_and_missing_column(self):
        grammar = self._grammar()
        payload = base64.b64encode(self._xlsx(
            [['sku', 'qty', 'price'], ['A-1', '2', '10.5']]))
        self.assertEqual(grammar.validate(payload), [])
        bad = base64.b64encode(self._xlsx(
            [['qty', 'price'], ['2', '10.5']]))
        errors = grammar.validate(bad)
        self.assertTrue(errors)
        self.assertEqual(errors[0]['column'], 'sku')

    def test_07_validate_bad_type_row(self):
        grammar = self._grammar()
        payload = base64.b64encode(self._xlsx(
            [['sku', 'qty'], ['A-1', 'abc']]))
        errors = grammar.validate(payload)
        self.assertTrue(errors)
        self.assertEqual(errors[0]['row'], 2)
        self.assertEqual(errors[0]['column'], 'qty')

    def test_08_template_roundtrip(self):
        grammar = self._grammar()
        content = grammar.generate_template()
        self.assertTrue(content)
        payload = base64.b64encode(content)
        # the generated template validates against the grammar (example row)
        errors = grammar.validate(payload)
        self.assertEqual(errors, [])

    def test_09_version_rejected(self):
        grammar = self._grammar()
        payload = base64.b64encode(self._xlsx(
            [['sku', 'qty'], ['A-1', '2']], header={'format_version': 2}))
        errors = grammar.validate(payload)
        self.assertTrue(any(e['column'] == 'format_version' for e in errors))

    # ── 2b templates ──────────────────────────────────────────────────

    def test_10_template_creates_grammar_copy(self):
        template = self.env['edi.grammar.template'].create({
            'name': 'peppol:order:3', 'format': 'xml', 'version': 1,
            'column_ids': [
                (0, 0, {'name': 'order_id', 'type': 'text', 'required': True}),
                (0, 0, {'name': 'qty', 'type': 'decimal'}),
            ],
        })
        grammar = template.action_create_grammar()
        self.assertEqual(grammar.format, 'xml')
        self.assertEqual(len(grammar.column_ids), 2)
        # the grammar is linked to the template (D1)
        self.assertEqual(grammar.template_id, template)
        self.assertTrue(all(grammar.column_ids.mapped('template_column_id')))
        # a change in the template DOES reach the grammar (D3)
        template.column_ids[0].name = 'renamed'
        self.assertTrue(grammar.column_ids.filtered(
            lambda c: c.name == 'renamed'))

    def test_11_template_generate(self):
        template = self.env['edi.grammar.template'].create({
            'name': 'xls:order', 'format': 'xls',
            'column_ids': [(0, 0, {'name': 'sku', 'type': 'text'})],
        })
        content = template.generate_template()
        self.assertTrue(content)

    # ── 3.1–3.2 route line grammar + message validation ──────────────

    def test_12_message_grammar_validation(self):
        grammar = self._grammar()
        route = self.env['edi.route'].create({
            'direction': 'in', 'partner_id': self.partner.id,
            'route_line_ids': [
                (0, 0, {'message_format_id': self.format.id,
                        'grammar_id': grammar.id,
                        'translation_id': self.format.id})],
        })
        self.assertTrue(route.route_line_ids.grammar_id)
        msg = self.env['edi.message'].create({
            'name': 'XLS order in',
            'message_format_id': self.format.id,
            'receiver': self.partner.id,
            'payload': base64.b64encode(self._xlsx([['qty'], ['2']])),
        })
        with self.assertRaises(UserError):
            msg.unpack()

    def test_13_message_without_grammar_unchanged(self):
        msg = self.env['edi.message'].create({
            'name': 'No grammar',
            'message_format_id': self.format.id,
            'receiver': self.partner2.id,
            'payload': base64.b64encode(b'whatever'),
        })
        self.assertFalse(msg._get_route_grammar())
        msg.unpack()  # no error

    # ── 4.1 envelope type xls ────────────────────────────────────────

    def test_14_envelope_type_xls(self):
        env = self.env['edi.envelope'].create({
            'name': 'XLS envelope',
            'type': 'xls',
            'receiver': self.partner.id,
            'sender': self.env.user.partner_id.id,
        })
        self.assertEqual(env.type, 'xls')
        # peppol/gs1 are added by their modules via selection_add
        selections = self.env['edi.envelope']._fields['type']._description_selection(self.env)
        values = [v for v, _label in selections]
        self.assertIn('xls', values)
        # peppol (edi_peppol) and gs1 (edi_gs1) join via selection_add

    def _xlsx(self, rows, header=None):
        import xlsxwriter
        buf = io.BytesIO()
        wb = xlsxwriter.Workbook(buf, {'in_memory': True})
        sheet = wb.add_worksheet('Order')
        for r, row in enumerate(rows):
            for c, value in enumerate(row):
                sheet.write(r, c, value)
        if header:
            h = wb.add_worksheet('Header')
            for r, (k, v) in enumerate(header.items()):
                h.write(r, 0, k)
                h.write(r, 1, v)
        wb.close()
        return buf.getvalue()

    # ── edi-route-type-selection ───────────────────────────────────────

    def test_19_route_type_default_generic(self):
        route = self.env['edi.route'].create({})
        self.assertEqual(route.route_type, 'generic')
        self.assertEqual(route.display_name, 'Generic route')

    def test_20_route_type_unknown_value_is_rejected(self):
        with self.assertRaises(ValueError):
            self.env['edi.route'].create({'route_type': 'Not a flow'})

    def test_21_session_route_type_is_the_label(self):
        route = self.env['edi.route'].create({'direction': 'out'})
        session = route.create_edi_session()
        self.assertEqual(session.route_type, 'Generic route')

    # ── edi-grammar-inheritance: linking, sync, company ──────────────

    def _template(self, **kw):
        vals = {
            'name': 'xls:order', 'format': 'xls', 'version': 1,
            'column_ids': [
                (0, 0, {'name': 'sku', 'type': 'text', 'required': True,
                        'position': 1}),
                (0, 0, {'name': 'qty', 'type': 'decimal', 'required': True,
                        'position': 2}),
            ],
        }
        vals.update(kw)
        return self.env['edi.grammar.template'].create(vals)

    def test_22_template_change_adds_column_to_grammar(self):
        template = self._template()
        grammar = template.action_create_grammar()
        self.assertEqual(len(grammar.column_ids), 2)
        self.env['edi.grammar.template.column'].create({
            'template_id': template.id, 'name': 'price', 'type': 'decimal',
            'position': 3})
        grammar.invalidate_recordset()
        self.assertEqual(len(grammar.column_ids), 3)
        added = grammar.column_ids.filtered(lambda c: c.name == 'price')
        self.assertEqual(added.template_column_id.name, 'price')

    def test_23_template_change_updates_and_removes_linked_columns(self):
        template = self._template()
        grammar = template.action_create_grammar()
        template.column_ids.filtered(lambda c: c.name == 'sku').write(
            {'name': 'article', 'required': False})
        grammar.invalidate_recordset()
        self.assertIn('article', grammar.column_ids.mapped('name'))
        self.assertNotIn('sku', grammar.column_ids.mapped('name'))
        template.column_ids.filtered(lambda c: c.name == 'qty').unlink()
        grammar.invalidate_recordset()
        self.assertNotIn('qty', grammar.column_ids.mapped('name'))

    def test_24_local_column_survives_sync_and_is_not_pushed(self):
        template = self._template()
        grammar = template.action_create_grammar()
        self.env['edi.grammar.column'].create({
            'grammar_id': grammar.id, 'name': 'customer_note',
            'type': 'text', 'position': 9})
        template.column_ids.filtered(lambda c: c.name == 'qty').write(
            {'position': 5})
        grammar.invalidate_recordset()
        names = grammar.column_ids.mapped('name')
        self.assertIn('customer_note', names)
        self.assertNotIn('customer_note',
                         template.column_ids.mapped('name'))
        local = grammar.column_ids.filtered(
            lambda c: c.name == 'customer_note')
        self.assertFalse(local.template_column_id)

    def test_25_grammar_shows_template_diff_and_syncs_on_button(self):
        template = self._template()
        grammar = template.action_create_grammar()
        self.assertFalse(grammar.needs_sync)
        # a local edit of a linked column makes the grammar diverge (D4)
        grammar.column_ids.filtered(lambda c: c.name == 'sku').write(
            {'name': 'sku_local'})
        grammar.invalidate_recordset()
        self.assertTrue(grammar.needs_sync)
        self.assertIn('sku_local', grammar.template_diff or '')
        # the button pulls the template value back
        grammar.action_sync_from_template()
        grammar.invalidate_recordset()
        self.assertFalse(grammar.needs_sync)
        self.assertIn('sku', grammar.column_ids.mapped('name'))

    def test_26_grammar_belongs_to_a_company(self):
        grammar = self._grammar()
        self.assertEqual(grammar.company_id, self.env.company)
        other = self.env['res.company'].create({'name': 'Grammar Co'})
        grammar2 = self._grammar(company_id=other.id)
        self.assertEqual(grammar2.company_id, other)

    def test_27_template_version_follows_to_the_grammar(self):
        template = self._template()
        grammar = template.action_create_grammar()
        self.assertEqual(grammar.version, 1)
        template.version = 2
        grammar.invalidate_recordset()
        self.assertEqual(grammar.version, 2)
