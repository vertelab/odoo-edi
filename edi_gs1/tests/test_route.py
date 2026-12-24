# -*- coding: utf-8 -*-
"""5.2 — at least one incoming and one outgoing EDIFACT route."""

from odoo.tests.common import TransactionCase


class TestGs1Route(TransactionCase):

    def test_01_incoming_and_outgoing_routes_exist(self):
        Route = self.env['edi.route']
        incoming = Route.search([('direction', '=', 'in'),
                                 ('route_type', '=', 'gs1_in')], limit=1)
        outgoing = Route.search([('direction', '=', 'out'),
                                 ('route_type', '=', 'gs1_out')], limit=1)
        self.assertTrue(incoming, 'no incoming GS1 route')
        self.assertTrue(outgoing, 'no outgoing GS1 route')
        self.assertNotEqual(incoming, outgoing)

    def test_02_routes_carry_edifact_formats(self):
        incoming = self.env.ref('edi_gs1.edi_route_gs1_in')
        outgoing = self.env.ref('edi_gs1.edi_route_gs1_out')
        names_in = {l.message_format_id.name.split(':')[0]
                    for l in incoming.route_line_ids
                    if l.message_format_id}
        names_out = {l.message_format_id.name.split(':')[0]
                     for l in outgoing.route_line_ids
                     if l.message_format_id}
        self.assertIn('ORDERS', names_in)
        self.assertIn('DESADV', names_in)
        self.assertIn('INVOIC', names_in)
        self.assertIn('INVOIC', names_out)

    def test_03_direction_default_is_out(self):
        route = self.env['edi.route'].create({})
        self.assertEqual(route.direction, 'out')

    def test_04_route_line_model_is_set(self):
        incoming = self.env.ref('edi_gs1.edi_route_gs1_in')
        line = incoming.route_line_ids.filtered(
            lambda l: l.res_model == 'purchase.order')
        self.assertTrue(line, 'no route line with res_model')


class TestGs1GrammarTemplate(TransactionCase):
    """The edifact:invoic:d96a format template (edi-route-grammar 2b.3)."""

    def test_invoic_grammar_template_available(self):
        template = self.env.ref(
            'edi_gs1.edi_grammar_template_edifact_invoic',
            raise_if_not_found=False)
        self.assertTrue(template)
        self.assertEqual(template.format, 'edifact')
        self.assertIn('qty_6060', template.column_ids.mapped('name'))

    def test_05_gs1_values_join_the_selection(self):
        values = [v for v, _l in
                  self.env['edi.route']._fields['route_type']
                  ._description_selection(self.env)]
        self.assertIn('generic', values)
        self.assertIn('gs1_in', values)
        self.assertIn('gs1_out', values)

    def test_06_route_type_label_is_display_name(self):
        route = self.env.ref('edi_gs1.edi_route_gs1_in')
        self.assertEqual(route.route_type, 'gs1_in')
        self.assertEqual(route.display_name, 'GS1 EDIFACT Incoming')
