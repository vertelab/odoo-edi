# -*- coding: utf-8 -*-

import base64
import io
import re

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

COLUMN_TYPES = [
    ('text', 'Text'),
    ('integer', 'Integer'),
    ('decimal', 'Decimal'),
    ('date', 'Date'),
    ('boolean', 'Boolean'),
]

FORMATS = [
    ('xls', 'XLS'),
    ('edifact', 'EDIFACT'),
    ('xml', 'XML'),
    ('csv', 'CSV'),
]

_DATE_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')


def _normalize(name):
    """Column names are compared case-insensitively, spaces → underscore."""
    return (name or '').strip().lower().replace(' ', '_')


class EdiGrammarColumn(models.Model):
    _name = 'edi.grammar.column'
    _description = 'EDI Grammar Column'
    _order = 'position, id'

    grammar_id = fields.Many2one(
        'edi.grammar', string="Grammar", required=True, ondelete='cascade',
        index=True)
    template_column_id = fields.Many2one(
        'edi.grammar.template.column', string="Template Column",
        ondelete='cascade', index=True,
        help="The template column this row was copied from. Linked rows "
             "follow the format template; unlinked rows are local.")
    name = fields.Char(string="Column Name", required=True)
    type = fields.Selection(
        COLUMN_TYPES, string="Type", required=True, default='text')
    required = fields.Boolean(string="Required", default=False)
    position = fields.Integer(string="Position", default=10)
    description = fields.Char(string="Description")

    _sql_constraints = [
        ('grammar_name_uniq', 'UNIQUE(grammar_id, name)',
         'A grammar cannot have two columns with the same name.'),
    ]

    @api.constrains('name')
    def _check_name(self):
        for column in self:
            if not (column.name or '').strip():
                raise ValidationError(_("A grammar column needs a name."))


class EdiGrammar(models.Model):
    _name = 'edi.grammar'
    _description = 'EDI Grammar'
    _order = 'name, version, id'

    name = fields.Char(string="Name", required=True)
    format = fields.Selection(
        FORMATS, string="Format", required=True, default='xls')
    version = fields.Integer(string="Version", required=True, default=1)
    description = fields.Text(string="Description")
    column_ids = fields.One2many(
        'edi.grammar.column', 'grammar_id', string="Columns")
    company_id = fields.Many2one(
        'res.company', string="Company", index=True, required=True,
        default=lambda self: self.env.company,
        help="Company that owns the grammar (D5). Format templates are "
             "global; a grammar belongs to one company.")
    template_id = fields.Many2one(
        'edi.grammar.template', string="Format Template", ondelete='set null',
        index=True,
        help="The format template this grammar was created from (D1). "
             "Empty = a standalone grammar.")
    needs_sync = fields.Boolean(
        string="Template Changed", compute='_compute_needs_sync',
        help="The format template has columns the grammar does not have "
             "(yet), or the grammar's linked columns differ from it.")
    template_diff = fields.Text(
        string="Template Difference", compute='_compute_needs_sync')

    @api.depends('template_id', 'template_id.column_ids.name',
                 'column_ids.template_column_id',
                 'template_id.column_ids.position',
                 'template_id.column_ids.required',
                 'template_id.column_ids.type',
                 'template_id.column_ids.description',
                 'column_ids', 'column_ids.name', 'column_ids.position',
                 'column_ids.required', 'column_ids.type',
                 'column_ids.description')
    def _compute_needs_sync(self):
        for grammar in self:
            changes = grammar._template_changes()
            grammar.needs_sync = bool(changes)
            grammar.template_diff = '\n'.join(changes) or False

    def _template_changes(self):
        """Readable lines for every difference against the template (D4)."""
        self.ensure_one()
        if not self.template_id:
            return []
        changes = []
        columns = self.column_ids
        linked = {c.template_column_id.id: c for c in columns
                  if c.template_column_id}
        for tcolumn in self.template_id.column_ids:
            column = linked.get(tcolumn.id)
            if not column:
                changes.append(_("+ add column %(name)s (%(type)s, position "
                                 "%(position)s)", name=tcolumn.name,
                                 type=tcolumn.type,
                                 position=tcolumn.position))
                continue
            for field_name in ('name', 'type', 'required', 'position',
                               'description'):
                if (column[field_name] or False) != \
                        (tcolumn[field_name] or False):
                    changes.append(_("~ change %(name)s.%(field)s: %(old)s → "
                                     "%(new)s", name=tcolumn.name,
                                     field=field_name,
                                     old=column[field_name],
                                     new=tcolumn[field_name]))
        template_column_ids = self.template_id.column_ids.ids
        for column in columns:
            if column.template_column_id and \
                    column.template_column_id.id not in template_column_ids:
                changes.append(_("- remove column %(name)s (gone from the "
                                 "template)", name=column.name))
        return changes

    def action_sync_from_template(self):
        """Sync the grammar's linked columns from its format template (D3)."""
        self.ensure_one()
        self._sync_from_template()
        return True

    def _sync_from_template(self):
        """Pull the template's columns into the grammar (D3).

        Linked columns are updated, missing ones added, and linked columns
        whose template column is gone are removed. Unlinked (local) columns
        are left alone. The version follows the template.
        """
        self.ensure_one()
        template = self.template_id
        if not template:
            return
        values = {}
        if template.version and template.version != self.version:
            values['version'] = template.version
        linked = {c.template_column_id.id: c for c in self.column_ids
                  if c.template_column_id}
        template_ids = set(template.column_ids.ids)
        commands = []
        for tcolumn in template.column_ids:
            column_fields = {
                'name': tcolumn.name,
                'type': tcolumn.type,
                'required': tcolumn.required,
                'position': tcolumn.position,
                'description': tcolumn.description,
            }
            column = linked.get(tcolumn.id)
            if column:
                commands.append((1, column.id, column_fields))
            else:
                column_fields['template_column_id'] = tcolumn.id
                commands.append((0, 0, column_fields))
        for tcolumn_id, column in linked.items():
            if tcolumn_id not in template_ids:
                commands.append((2, column.id, 0))
        if commands:
            values['column_ids'] = commands
        if values:
            self.write(values)

    # ── Validation (D4) ────────────────────────────────────────────────

    def _read_table(self, payload):
        """Read the payload into `(header, rows)` of normalized strings.

        `payload` is the base64 bytes of an .xlsx file (xls format) or a
        CSV/text payload (csv). XLSX is read with openpyxl (stdlib-adjacent,
        no new dependency).
        """
        self.ensure_one()
        raw = base64.b64decode(payload) if payload else b''
        if self.format == 'xls':
            try:
                import openpyxl
            except ImportError:  # pragma: no cover
                raise ValidationError(_("openpyxl is required to read xls."))
            wb = openpyxl.load_workbook(io.BytesIO(raw), data_only=True,
                                        read_only=True)
            sheet = wb['Order'] if 'Order' in wb.sheetnames else wb.worksheets[0]
            rows = list(sheet.iter_rows(values_only=True))
            wb.close()
        else:
            text = raw.decode('utf-8', errors='replace')
            rows = [line.split(';') for line in text.splitlines() if line.strip()]
        if not rows:
            return [], []
        header = [_normalize(cell) for cell in rows[0]]
        return header, rows[1:]

    def validate(self, payload):
        """Validate a payload against the grammar (D4).

        Returns a list of `{row, column, error}` — empty when valid. Row 1 is
        the header row; data starts at row 2. Also rejects a payload whose
        `format_version` is higher than the grammar's version (D5 / task 2.4).
        """
        self.ensure_one()
        errors = []
        columns = self.column_ids.sorted(lambda c: (c.position, c.id))
        header, rows = self._read_table(payload)
        if not header:
            return [{'row': 0, 'column': '', 'error': _("The file is empty.")}]

        by_name = {column.name: column for column in columns}
        # Required columns must be in the header row.
        for column in columns:
            if column.required and _normalize(column.name) not in header:
                errors.append({
                    'row': 1, 'column': column.name,
                    'error': _("The required column '%s' is missing.",
                               column.name)})

        # Version check via the Header sheet / key-value pairs, or `version`.
        if self.format == 'xls':
            header_values = self._read_key_value(payload, 'Header')
        else:
            header_values = {}
        version = header_values.get('format_version') or header_values.get('version')
        if version:
            try:
                if int(version) > self.version:
                    errors.append({
                        'row': 1, 'column': 'format_version',
                        'error': _(
                            "The file format version %(file)s is newer than "
                            "the supported version %(supported)s.",
                            file=version, supported=self.version)})
            except (TypeError, ValueError):
                errors.append({
                    'row': 1, 'column': 'format_version',
                    'error': _("'%s' is not a version number.", version)})

        col_index = {}
        for index, value in enumerate(header):
            if value and value in by_name and value not in col_index:
                col_index[value] = index
        for offset, row in enumerate(rows):
            row_number = offset + 2
            if not any(cell not in (None, '') for cell in row):
                continue
            for column in columns:
                if column.name not in col_index:
                    continue
                index = col_index[column.name]
                value = row[index] if index < len(row) else None
                text = '' if value is None else str(value).strip()
                if not text:
                    if column.required:
                        errors.append({
                            'row': row_number, 'column': column.name,
                            'error': _("The column '%s' is required on this "
                                       "row.", column.name)})
                    continue
                problem = self._check_type(column.type, text)
                if problem:
                    errors.append({
                        'row': row_number, 'column': column.name,
                        'error': problem})
        return errors

    def _check_type(self, column_type, text):
        if column_type == 'integer':
            try:
                int(text)
            except ValueError:
                return _("'%s' is not an integer.", text)
        elif column_type == 'decimal':
            try:
                float(text.replace(',', '.'))
            except ValueError:
                return _("'%s' is not a number.", text)
        elif column_type == 'date':
            if not _DATE_RE.match(text):
                return _("'%s' is not a date (YYYY-MM-DD).", text)
        elif column_type == 'boolean':
            if text.lower() not in ('0', '1', 'true', 'false', 'ja', 'nej', 'y', 'n'):
                return _("'%s' is not a boolean.", text)
        return False

    def _read_key_value(self, payload, sheet_name):
        """Read a Header-style key/value sheet into a dict (lower-case keys)."""
        raw = base64.b64decode(payload) if payload else b''
        if self.format != 'xls':
            return {}
        try:
            import openpyxl
        except ImportError:  # pragma: no cover
            return {}
        wb = openpyxl.load_workbook(io.BytesIO(raw), data_only=True,
                                    read_only=True)
        if sheet_name not in wb.sheetnames:
            wb.close()
            return {}
        values = {}
        for row in wb[sheet_name].iter_rows(values_only=True):
            if not row or row[0] in (None, ''):
                continue
            values[_normalize(str(row[0]))] = (
                row[1] if len(row) > 1 else None)
        wb.close()
        return values

    # ── Template generation (D5) ──────────────────────────────────────

    def _template_columns(self):
        """`(name, type, required)` rows the template is generated from."""
        self.ensure_one()
        return [(c.name, c.type, c.required) for c in
                self.column_ids.sorted(lambda c: (c.position, c.id))]

    @api.model
    def _write_template(self, columns, extra_rows=None):
        """Build an XLS template (bytes) from `columns` (D5).

        Rubrikrad, an example row per column type, an `Instruktioner` sheet.
        `extra_rows` are the per-customer rows placed under the header
        (e.g. the customer's SKUs).
        """
        try:
            import xlsxwriter
        except ImportError:  # pragma: no cover
            raise ValidationError(_("xlsxwriter is required to generate xls."))
        buf = io.BytesIO()
        wb = xlsxwriter.Workbook(buf, {'in_memory': True})
        sheet = wb.add_worksheet('Order')
        header_fmt = wb.add_format({'bold': True})
        for index, (name, _type, _required) in enumerate(columns):
            sheet.write(0, index, name, header_fmt)
        example = []
        for name, column_type, _required in columns:
            example.append({
                'text': 'Example %s' % name,
                'integer': 1,
                'decimal': 1.5,
                'date': '2026-01-01',
                'boolean': 'ja',
            }.get(column_type, ''))
        if extra_rows:
            for row_index, row in enumerate(extra_rows, start=1):
                for index, value in enumerate(row):
                    sheet.write(row_index, index, value)
        else:
            for index, value in enumerate(example):
                sheet.write(1, index, value)
        instructions = wb.add_worksheet('Instruktioner')
        instructions.write(0, 0, 'Column', header_fmt)
        instructions.write(0, 1, 'Type', header_fmt)
        instructions.write(0, 2, 'Required', header_fmt)
        instructions.write(0, 3, 'Description', header_fmt)
        for row_index, (name, column_type, required) in enumerate(columns, start=1):
            instructions.write(row_index, 0, name)
            instructions.write(row_index, 1, column_type)
            instructions.write(row_index, 2, 'yes' if required else '')
            instructions.write(row_index, 3, '')
        header_sheet = wb.add_worksheet('Header')
        header_sheet.write(0, 0, 'format_version')
        header_sheet.write(0, 1, 1)
        wb.close()
        return buf.getvalue()

    def generate_template(self):
        """Generate an XLS template from this grammar (D5)."""
        self.ensure_one()
        return self._write_template(self._template_columns())

    def action_generate_template(self):
        """Button: generate the template as a downloadable attachment."""
        self.ensure_one()
        content = self.generate_template()
        attachment = self.env['ir.attachment'].create({
            'name': '%s-template.xlsx' % (self.name or 'grammar'),
            'datas': base64.b64encode(content),
            'mimetype': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            'res_model': self._name, 'res_id': self.id,
        })
        return {
            'type': 'ir.actions.act_url',
            'url': '/web/content/%s?download=true' % attachment.id,
            'target': 'self',
        }


class EdiGrammarTemplateColumn(models.Model):
    _name = 'edi.grammar.template.column'
    _description = 'EDI Grammar Template Column'
    _order = 'position, id'

    template_id = fields.Many2one(
        'edi.grammar.template', string="Grammar Template", required=True,
        ondelete='cascade', index=True)
    name = fields.Char(string="Column Name", required=True)
    type = fields.Selection(
        COLUMN_TYPES, string="Type", required=True, default='text')
    required = fields.Boolean(string="Required", default=False)
    position = fields.Integer(string="Position", default=10)
    description = fields.Char(string="Description")

    _sql_constraints = [
        ('template_name_uniq', 'UNIQUE(template_id, name)',
         'A template cannot have two columns with the same name.'),
    ]

    # ── Push to the grammars created from the template (D3) ───────────

    @api.model_create_multi
    def create(self, vals_list):
        columns = super().create(vals_list)
        columns.mapped('template_id')._sync_grammars()
        return columns

    def write(self, vals):
        res = super().write(vals)
        self.mapped('template_id')._sync_grammars()
        return res

    def unlink(self):
        templates = self.mapped('template_id')
        res = super().unlink()
        templates._sync_grammars()
        return res


class EdiGrammarTemplate(models.Model):
    _name = 'edi.grammar.template'
    _description = 'EDI Grammar Template (format template)'
    _order = 'name, version, id'

    name = fields.Char(string="Name", required=True)
    format = fields.Selection(
        FORMATS, string="Format", required=True, default='xls')
    version = fields.Integer(string="Version", required=True, default=1)
    description = fields.Text(string="Description")
    column_ids = fields.One2many(
        'edi.grammar.template.column', 'template_id', string="Columns")

    def _template_columns(self):
        self.ensure_one()
        return [(c.name, c.type, c.required) for c in
                self.column_ids.sorted(lambda c: (c.position, c.id))]

    def generate_template(self):
        """Generate an XLS template from this format template (D3b)."""
        self.ensure_one()
        return self.env['edi.grammar']._write_template(self._template_columns())

    def action_generate_template(self):
        """Button: generate the template as a downloadable attachment."""
        self.ensure_one()
        content = self.generate_template()
        attachment = self.env['ir.attachment'].create({
            'name': '%s-template.xlsx' % (self.name or 'template'),
            'datas': base64.b64encode(content),
            'mimetype': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            'res_model': self._name, 'res_id': self.id,
        })
        return {
            'type': 'ir.actions.act_url',
            'url': '/web/content/%s?download=true' % attachment.id,
            'target': 'self',
        }

    def write(self, vals):
        res = super().write(vals)
        if 'version' in vals:
            self._sync_grammars()
        return res

    def action_create_grammar(self):
        """Create an `edi.grammar` linked to this template (D1/D2).

        The columns are copied AND linked (`template_column_id`) so the
        grammar follows the template from then on (D3).
        """
        self.ensure_one()
        grammar = self.env['edi.grammar'].create({
            'name': self.name,
            'format': self.format,
            'version': self.version,
            'description': self.description,
            'template_id': self.id,
            'column_ids': [
                (0, 0, {
                    'name': column.name,
                    'type': column.type,
                    'required': column.required,
                    'position': column.position,
                    'description': column.description,
                    'template_column_id': column.id,
                })
                for column in self.column_ids
            ],
        })
        return grammar

    # ── Push: template changes reach the grammars (D3) ────────────────

    def _sync_grammars(self):
        """Sync every grammar created from this template."""
        for template in self:
            grammars = self.env['edi.grammar'].search(
                [('template_id', '=', template.id)])
            for grammar in grammars:
                grammar._sync_from_template()
