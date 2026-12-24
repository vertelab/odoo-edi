# -*- coding: utf-8 -*-

import logging
from datetime import datetime

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from . import xls_order_parser as parser

_logger = logging.getLogger(__name__)

# Units that mean "one piece" — no pack conversion (D5).
UNIT_PIECES = ('', 'styck', 'st', 'stk', 'pcs', 'pc', 'unit', 'units', 'each',
               'ea')

FORMAT_NAME = parser.FORMAT_NAME


class EdiMessage(models.Model):
    _inherit = 'edi.message'

    # ── Unpack hook (D8) ──────────────────────────────────────────────

    def unpack(self):
        """unpack() for `xls:order` — the same code for email and wizard."""
        result = super().unpack()  # grammar validation (edi-route-grammar)
        for message in self:
            if message.message_format_id.name == FORMAT_NAME:
                return message._xls_order_unpack()
        return result

    # ── Read + match (shared by preview and unpack) ──────────────────

    def _xls_order_partner(self):
        self.ensure_one()
        return self.sender or self.receiver

    def _xls_order_analyse(self, partner, company=None, order_date=None,
                           direction='purchase'):
        """Read the payload and match every row against `partner` (D2/D5/D6).

        Returns a dict with `header`, `rows`, `warnings`, `unmatched`.
        Raises `UserError` on a format error — never a silent empty result.
        """
        self.ensure_one()
        company = company or self.env.company
        try:
            data = parser.read_payload(
                self.payload, filename=self.payload_filename,
                header_fallback=self.name or '')
        except parser.XlsOrderError as exc:
            raise UserError(str(exc)) from exc
        order_date = (self._xls_date(data['header'].get('date'))
                      or fields.Date.context_today(self))
        rows = []
        unmatched = 0
        for row in data['rows']:
            analysed = self._xls_order_match_row(
                row, partner, company=company, order_date=order_date,
                direction=direction)
            if not analysed['product_id']:
                unmatched += 1
            rows.append(analysed)
        return {
            'header': data['header'],
            'rows': rows,
            'warnings': data['warnings'],
            'unmatched': unmatched,
        }

    def _xls_order_match_row(self, row, partner, company=None,
                             order_date=None, direction='purchase'):
        """Match one row: saved mapping first, then a unique default_code (D2).

        A product chosen for an unmatched SKU in the wizard is passed in the
        context key `xls_order_product_choices` (sku → product id).
        """
        sku = (row.get('sku') or '').strip()
        product = self.env['product.product']
        match = False
        mapping = self.env['res.partner.xls.order.sku']
        chosen = (self.env.context.get('xls_order_product_choices') or {})
        chosen_id = chosen.get(sku) if sku else None
        if chosen_id:
            product = self.env['product.product'].browse(chosen_id).exists()
            match = 'manual' if product else False
        if partner and sku and not product:
            mapping = partner.xls_order_sku_ids.filtered(
                lambda m: (m.sku or '').strip().lower() == sku.lower())[:1]
        if mapping and not product:
            product = mapping.product_id
            match = 'mapping'
        elif sku and not product:
            candidates = self.env['product.product'].search(
                [('default_code', '=', sku)])
            if len(candidates) == 1:
                product = candidates[0]
                match = 'default_code'

        qty = self._xls_float(row.get('qty'))
        price = self._xls_float(row.get('price')) if row.get('price') else None
        unit = (row.get('unit') or '').strip()
        pack_size, pack_warning = self._xls_pack_size(
            row, unit, product, mapping)
        qty_units = qty * pack_size
        odoo_price = self._xls_order_odoo_price(
            product, partner, qty_units, order_date,
            direction=direction) if product else 0.0
        po_price = (price / pack_size) if (price is not None and pack_size) \
            else None
        return {
            'row': row['row'],
            'sku': sku,
            'product_id': product.id if product else False,
            'product_name': product.display_name if product else '',
            'match': match,
            'needs_choice': not product,
            'qty': qty,
            'price': price,
            'unit': unit,
            'pack_size': pack_size,
            'pack_warning': pack_warning,
            'qty_units': qty_units,
            'description': row.get('description') or '',
            'delivery_date': row.get('delivery_date') or '',
            'po_price_unit': po_price,
            'odoo_price_unit': odoo_price,
            'price_diff_pack': (po_price - odoo_price) * pack_size
            if po_price is not None else 0.0,
        }

    @api.model
    def _xls_float(self, value):
        if value in (None, ''):
            return 0.0
        try:
            return float(str(value).replace(',', '.').replace(' ', ''))
        except (TypeError, ValueError):
            return 0.0

    @api.model
    def _xls_pack_size(self, row, unit, product=None, mapping=None):
        """Units per pack: row `units_per_pack` → mapping → product.packaging.

        Returns `(pack_size, warning)` — a unit without a pack size is a
        warning, never a silent 1 (D5).
        """
        if (unit or '').strip().lower() in UNIT_PIECES:
            return 1.0, None
        given = self._xls_float(row.get('units_per_pack')) \
            if row.get('units_per_pack') else 0.0
        if given > 0:
            return given, None
        if mapping and mapping.pack_size and mapping.pack_size > 1:
            return mapping.pack_size, None
        if product:
            packagings = product.packaging_ids.filtered('purchase')
            same_name = packagings.filtered(
                lambda p: (p.name or '').strip().lower() == unit.lower())[:1]
            chosen = same_name or packagings.sorted(
                lambda p: (p.sequence, p.id))[:1]
            if chosen and chosen.qty:
                return chosen.qty, None
        return 1.0, _(
            "Unit '%(unit)s' has no pack size — quantity taken as 1 unit "
            "per pack.", unit=unit)

    @api.model
    def _xls_order_odoo_price(self, product, partner, qty, date=None,
                              direction='purchase'):
        """Odoo's effective unit price for `product` from `partner` (D6).

        Purchase: the vendor pricelist (`_select_seller`).
        Sale: the customer's pricelist (`property_product_pricelist`).
        """
        if not product:
            return 0.0
        company = self.env.company
        date = date or fields.Date.context_today(self)
        if direction == 'sale':
            pricelist = (partner.property_product_pricelist
                         if partner else self.env['product.pricelist'])
            if not pricelist:
                return 0.0
            return pricelist._get_product_price(
                product, qty, currency=company.currency_id, date=date)
        seller = product._select_seller(
            partner_id=partner.id if partner else False, quantity=qty,
            date=date, uom_id=product.uom_po_id or product.uom_id)
        if not seller:
            return 0.0
        price = seller.price_discounted
        return seller.currency_id._convert(
            price, company.currency_id, company, date)

    # ── unpack → purchase.order / sale.order (D1/D2/D7) ──────────────

    def _xls_order_direction(self):
        """The direction: from the envelope, else the context, else purchase."""
        self.ensure_one()
        envelope = self.envelope_id
        if envelope and 'xls_order_direction' in envelope._fields \
                and envelope.xls_order_direction:
            return envelope.xls_order_direction
        return self.env.context.get('xls_order_direction') or 'purchase'

    @api.model
    def _xls_order_model(self, direction):
        return 'sale.order' if direction == 'sale' else 'purchase.order'

    def _xls_order_unpack(self):
        """Create the draft order from this message (D1/D2).

        Idempotent: the same payload returns the existing order; an existing
        active order with the same customer reference is reused (D7).
        The direction (purchase / sale) picks which order is created.
        """
        self.ensure_one()
        envelope = self.envelope_id
        partner = self._xls_order_partner()
        direction = self._xls_order_direction()
        model = self._xls_order_model(direction)
        company = self.env.company
        if envelope and 'company_id' in envelope._fields:
            company = envelope.company_id or company

        # D7 — same payload already imported → the existing order
        duplicate = self._xls_order_duplicate_by_payload(model)
        if duplicate and duplicate.res_id:
            order = self.env[duplicate.res_model or model].browse(
                duplicate.res_id).exists()
            if order:
                self._xls_order_link(order)
                return order

        if not partner:
            raise UserError(_(
                "The XLS order has no sender: the email address or the "
                "partner is needed to create the order."))

        analysis = self._xls_order_analyse(
            partner, company=company, direction=direction)
        header = analysis['header']
        reference = header.get('customer_reference')

        # D7 — partner + company + reference already in an active order
        existing = self.env[model]._xls_order_find_duplicate(
            partner, company, reference)
        if existing:
            self._xls_order_link(existing)
            return existing

        creator = (self._xls_order_create_sale if direction == 'sale'
                   else self._xls_order_create)
        order = creator(analysis, partner, company)
        self._xls_order_link(order)
        if analysis['unmatched']:
            order.message_post(body=_(
                "%(count)s row(s) had no matching product and were not added. "
                "Match the SKU on the customer or set the product's internal "
                "reference.", count=analysis['unmatched']))
        if analysis['warnings']:
            order.message_post(body='<br/>'.join(analysis['warnings']))
        return order

    def _xls_order_duplicate_by_payload(self, model='purchase.order'):
        """An envelope that already imported this exact payload, if any."""
        self.ensure_one()
        if not self.envelope_id or not self.envelope_id.payload_hash:
            return self.env['edi.envelope']
        return self.env['edi.envelope'].search([
            ('id', '!=', self.envelope_id.id),
            ('payload_hash', '=', self.envelope_id.payload_hash),
            ('res_model', '=', model),
            ('res_id', '!=', False),
            ('state', '!=', 'error'),
        ], order='id desc', limit=1)

    def _xls_order_link(self, order):
        self.ensure_one()
        values = {'res_model': order._name, 'res_id': order.id}
        self.write(values)
        if self.envelope_id:
            self.envelope_id.write(values)

    @api.model
    def _xls_order_header_vals(self, header, company, notes_key):
        """The header values shared by the two directions (D2)."""
        currency = self.env['res.currency']
        if header.get('currency'):
            currency = currency.search(
                [('name', '=', header['currency'].strip().upper())], limit=1)
        vals = {}
        if currency:
            vals['currency_id'] = currency.id
        if header.get('note'):
            vals[notes_key] = header['note']
        return currency, vals

    @api.model
    def _xls_order_create(self, analysis, partner, company):
        """Create the draft purchase order from the analysis (D5/D6)."""
        header = analysis['header']
        currency, vals = self._xls_order_header_vals(
            header, company, 'notes')
        vals.update({
            'partner_id': partner.id,
            'company_id': company.id,
            'partner_ref': header.get('customer_reference'),
            'origin': _("XLS order import"),
        })
        order_date = self._xls_date(header.get('date'))
        if order_date:
            vals['date_order'] = order_date
        requested = self._xls_date(header.get('requested_delivery'))
        if requested:
            vals['date_planned'] = requested
        vals['order_line'] = [
            (0, 0, line_vals) for line_vals in (
                self._xls_order_line_vals(row, order_date, requested, partner)
                for row in analysis['rows'] if row['product_id'])
        ]
        order = self.env['purchase.order'].with_company(company).create(vals)
        order._xls_order_apply_prices(analysis['rows'])
        return order

    @api.model
    def _xls_order_create_sale(self, analysis, partner, company):
        """Create the draft sale order from the analysis (D2).

        The customer is the buyer: `client_order_ref` carries the customer's
        reference and the delivery date becomes `commitment_date`. The line
        delivery date is converted to `customer_lead` (days from the order
        date) and kept as text in `xls_delivery_date`.
        """
        header = analysis['header']
        currency, vals = self._xls_order_header_vals(header, company, 'note')
        vals.update({
            'partner_id': partner.id,
            'company_id': company.id,
            'client_order_ref': header.get('customer_reference'),
            'origin': _("XLS order import"),
        })
        order_date = self._xls_date(header.get('date'))
        if order_date:
            vals['date_order'] = order_date
        requested = self._xls_date(header.get('requested_delivery'))
        if requested:
            vals['commitment_date'] = requested
        vals['order_line'] = [
            (0, 0, line_vals) for line_vals in (
                self._xls_order_sale_line_vals(row, order_date, requested,
                                               partner)
                for row in analysis['rows'] if row['product_id'])
        ]
        order = self.env['sale.order'].with_company(company).create(vals)
        order._xls_order_apply_prices(analysis['rows'])
        return order

    @api.model
    def _xls_date(self, value):
        text = (value or '').strip()
        if not text:
            return False
        for fmt in ('%Y-%m-%d', '%Y-%m-%d %H:%M:%S', '%d/%m/%Y'):
            try:
                return datetime.strptime(text, fmt)
            except ValueError:
                continue
        return False

    @api.model
    def _xls_order_line_common(self, row, product):
        return {
            'product_id': product.id,
            'name': row.get('description') or product.display_name,
            'xls_sku': row['sku'],
            'xls_match_type': row['match'] or 'manual',
            'xls_pack_qty': row['qty'],
            'xls_pack_size': row['pack_size'],
            'xls_pack_unit': row.get('unit') or False,
            'xls_pack_warning': row.get('pack_warning') or False,
            'xls_po_price': row['po_price_unit'] or 0.0,
            'xls_delivery_date': row.get('delivery_date') or False,
        }

    @api.model
    def _xls_order_line_vals(self, row, order_date, requested, partner):
        product = self.env['product.product'].browse(row['product_id'])
        date_planned = (self._xls_date(row.get('delivery_date')) or requested
                        or order_date or fields.Datetime.now())
        vals = self._xls_order_line_common(row, product)
        vals.update({
            'product_qty': row['qty_units'],
            'product_uom': (product.uom_po_id or product.uom_id).id,
            'date_planned': date_planned,
        })
        return vals

    @api.model
    def _xls_order_sale_line_vals(self, row, order_date, requested, partner):
        product = self.env['product.product'].browse(row['product_id'])
        delivery = (self._xls_date(row.get('delivery_date')) or requested)
        lead = 0
        if delivery and order_date:
            lead = max((delivery - order_date).days, 0)
        vals = self._xls_order_line_common(row, product)
        vals.update({
            'product_uom_qty': row['qty_units'],
            'product_uom': product.uom_id.id,
            'customer_lead': lead,
        })
        return vals
