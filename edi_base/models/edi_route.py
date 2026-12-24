
from odoo import _, api, fields, models
from odoo.exceptions import UserError


class EdiRoute(models.Model):
    _name = 'edi.route'
    _description = 'Edi Route'

    _rec_name = "route_type"

    route_type = fields.Selection(
        [('generic', 'Generic route')],
        string="Route Type", required=True, default='generic', index=True,
        help="Which flow this route carries. Modules add their own values "
             "with selection_add (e.g. gs1_in, gs1_out, xls_order_in).")
    direction = fields.Selection(
        [('out', 'Outgoing'), ('in', 'Incoming')],
        string="Direction", required=True, default='out', index=True,
        help="Which way the documents go. `route_type` is a label; the "
             "direction is the machine-readable fact (D1 of edi-route-grammar).")
    partner_id = fields.Many2one(
        'res.partner', string="Partner", index=True,
        help="The partner this route belongs to (optional). A partner can "
             "have several routes — one per direction (D1). "
             "`res.partner.route_id` is kept as a convenience pointer.")
    route_line_ids = fields.One2many("edi.route.line", "route_id", string="Route Lines")
    session_ids = fields.One2many("edi.session", "route_id", string="Sessions")

    @api.model_create_multi
    def create(self, vals_list):
        routes = super().create(vals_list)
        for route in routes:
            partner = route.partner_id
            if partner and not partner.route_id:
                partner.sudo().route_id = route
        return routes

    def _lines_for_direction(self):
        """The route lines that apply to this route's direction.

        A line with no direction applies to both; a line with a direction
        applies only when it matches the route (D1 — no route_type string).
        """
        self.ensure_one()
        return self.route_line_ids.filtered(
            lambda line: not line.direction or line.direction == self.direction)

    def create_edi_session(self):
        self.ensure_one()

        edi_session = self.env['edi.session'].create({
            'route_type': self.get_route_type_label(),
            'route_id': self.id,
        })

        for edi_line in self._lines_for_direction():
            self.env['edi.session.line'].create({
                'message_format_id':edi_line.message_format_id.id,
                'transport_id':edi_line.transport_id.id,
                'domain':edi_line.domain,
                'session_id':edi_session.id,
        })

        return edi_session

    def get_route_type_label(self):
        """The label of this route's flow (the selection text)."""
        self.ensure_one()
        for value, label in self._fields['route_type']._description_selection(
                self.env):
            if value == self.route_type:
                return label
        return self.route_type or False

    @api.depends('route_type')
    def _compute_display_name(self):
        """Selection's convert_to_display_name returns the key — show the
        label so the route reads 'GS1 EDIFACT Incoming', not 'gs1_in'."""
        for route in self:
            route.display_name = route.get_route_type_label() or False

    @api.model
    def _safe_domain(self, line):
        """Evaluate a route line's domain with safe_eval — never eval() (D6)."""
        from odoo.tools.safe_eval import safe_eval
        if not line.domain:
            return []
        try:
            value = safe_eval(line.domain, {'partner': False})
        except Exception as exc:
            raise UserError(_(
                "The route line domain %(domain)r is not allowed: %(error)s",
                domain=line.domain, error=exc)) from exc
        if not isinstance(value, (list, tuple)):
            raise UserError(_(
                "The route line domain must evaluate to a list, got %(type)s.",
                type=type(value).__name__))
        return value
