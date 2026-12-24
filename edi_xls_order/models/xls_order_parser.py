# -*- coding: utf-8 -*-
"""The `xls:order` file format — one reader, one writer (D3/D4)."""

import base64
import io
import re

SUPPORTED_VERSION = 1
MAX_ROWS = 500
MAX_BYTES = 1024 * 1024

ORDER_COLUMNS = [
    'sku', 'qty', 'price', 'description', 'unit', 'units_per_pack',
    'delivery_date',
]

# `(name, type, required)` — the columns of the `Order` sheet (D3). The
# grammar template in `data/xls_order_data.xml` carries the same rows.
DEFAULT_COLUMNS = [
    ('sku', 'text', True),
    ('qty', 'decimal', True),
    ('price', 'decimal', False),
    ('description', 'text', False),
    ('unit', 'text', False),
    ('units_per_pack', 'decimal', False),
    ('delivery_date', 'date', False),
]
HEADER_KEYS = [
    'format_version', 'customer_reference', 'customer_code', 'date',
    'currency', 'requested_delivery', 'note',
]

# Header keys that carry the customer's order number
REFERENCE_KEYS = ('customer_reference', 'customer_code')
_DATE_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')

FORMAT_NAME = 'xls:order'


class XlsOrderError(Exception):
    """A format error with a message meant for the customer (not a traceback)."""


def normalize(name):
    """Column/key names: stripped, lower-case, spaces → underscore."""
    return (name or '').strip().lower().replace(' ', '_')


def _cell_text(value):
    if value is None:
        return ''
    if isinstance(value, float) and value.is_integer():
        # openpyxl returns whole numbers as floats (1 → 1.0)
        return str(int(value))
    return str(value).strip()


def parse_header(values):
    """Normalize a raw key/value dict into `{key: text}`."""
    return {normalize(k): _cell_text(v) for k, v in (values or {}).items()
            if normalize(k)}


def check_version(header):
    """Reject a `format_version` higher than the one we support (D3)."""
    raw = header.get('format_version')
    if not raw:
        return SUPPORTED_VERSION
    try:
        version = int(str(raw).strip())
    except (TypeError, ValueError):
        raise XlsOrderError(
            "format_version '%s' is not a version number." % raw)
    if version > SUPPORTED_VERSION:
        raise XlsOrderError(
            "format_version %s is not supported — this Odoo supports %s."
            % (version, SUPPORTED_VERSION))
    return version


def _read_sheet(workbook, name):
    """Return the rows of `name` (or the first sheet) as tuples of cells."""
    if name in workbook.sheetnames:
        sheet = workbook[name]
    elif name == 'Order':
        sheet = workbook.worksheets[0]
    else:
        return []
    return list(sheet.iter_rows(values_only=True))


def read_payload(payload, filename=None, header_fallback=None,
                 require_quantities=True):
    """Read an XLS/CSV order payload into `(header, rows, warnings)`.

    `payload` is the base64 binary. XLSX is read with openpyxl, CSV with `;`
    or `,`. Columns are matched by the *header row name* (normalized), never
    by position — an unknown column is ignored with a warning (D3).

    Returns a dict: `{'header': {..}, 'rows': [ {...}, .. ], 'warnings': [...]}`.
    Raises `XlsOrderError` on a format error (empty file, too many rows, no
    reference, unsupported version, no `sku` column).
    """
    raw = base64.b64decode(payload) if payload else b''
    if not raw:
        raise XlsOrderError("The file is empty.")
    if len(raw) > MAX_BYTES:
        raise XlsOrderError(
            "The file is %s bytes; at most %s bytes are allowed."
            % (len(raw), MAX_BYTES))

    name = (filename or '').lower()
    if name.endswith('.csv'):
        header_row, data_rows, header_sheet, extra_header = _read_csv(raw)
    else:
        header_row, data_rows, header_sheet, extra_header = _read_xlsx(raw)

    if not header_row:
        raise XlsOrderError("The file has no header row.")

    columns = [normalize(c) for c in header_row]
    warnings = []
    for column in columns:
        if column and column not in ORDER_COLUMNS:
            warnings.append(
                "Unknown column '%s' (rows %s) was ignored."
                % (column, len(data_rows)))

    if not any(c == 'sku' for c in columns):
        raise XlsOrderError(
            "The required column 'sku' is missing in the header row.")
    if len(data_rows) > MAX_ROWS:
        raise XlsOrderError(
            "The file has %s rows; at most %s rows are allowed."
            % (len(data_rows), MAX_ROWS))

    header = parse_header(header_sheet)
    # `Header` lives on a key/value sheet in XLSX; CSV cannot carry it.
    if extra_header:
        header.setdefault('format_version', extra_header)
    check_version(header)

    rows = []
    for offset, raw_row in enumerate(data_rows):
        row_number = offset + 2
        if not any(_cell_text(cell) for cell in raw_row):
            continue
        values = {}
        for index, column in enumerate(columns):
            if not column:
                continue
            cell = raw_row[index] if index < len(raw_row) else None
            values[column] = _cell_text(cell)
        rows.append(dict(values, row=row_number))

    if not rows:
        raise XlsOrderError("The file has no order rows.")
    if require_quantities:
        # A per-customer template carries SKUs without quantities (the
        # customer fills them in), so the check is optional for templates.
        _check_quantities(rows)

    reference = (header.get('customer_reference') or '').strip()
    if not reference and header_fallback:
        reference = str(header_fallback).strip()
    if not reference and filename:
        # fall back to the file name without extension, e.g. `PO-2026-0412.xlsx`
        reference = (filename.rsplit('/', 1)[-1]
                     .rsplit('.', 1)[0].strip())
    if not reference:
        raise XlsOrderError(
            "The customer reference is missing: fill in 'customer_reference' "
            "in the Header sheet, or send the file with the reference in the "
            "file name or the email subject.")
    header['customer_reference'] = reference
    return {'header': header, 'rows': rows, 'warnings': warnings}


def _to_float(text):
    return float(str(text).replace(',', '.').replace(' ', ''))


def _check_quantities(rows):
    """Reject a row whose `qty` is missing, not a number or not positive."""
    errors = []
    for row in rows:
        text = (row.get('qty') or '').strip()
        if not text:
            errors.append("row %s: the quantity is missing." % row['row'])
            continue
        try:
            value = _to_float(text)
        except ValueError:
            errors.append(
                "row %s: '%s' is not a quantity." % (row['row'], text))
            continue
        if value <= 0:
            errors.append(
                "row %s: the quantity must be greater than zero (got %s)."
                % (row['row'], text))
    if errors:
        raise XlsOrderError(" ".join(errors))


def _read_xlsx(raw):
    try:
        import openpyxl
    except ImportError:  # pragma: no cover
        raise XlsOrderError("openpyxl is required to read xls.")
    try:
        workbook = openpyxl.load_workbook(io.BytesIO(raw), data_only=True,
                                          read_only=True)
    except Exception as exc:
        raise XlsOrderError("The file is not a readable XLSX file: %s" % exc)
    try:
        orders = _read_sheet(workbook, 'Order')
        if not orders:
            return [], [], {}, None
        header_row = orders[0]
        data_rows = orders[1:]
        key_values = {}
        for row in _read_sheet(workbook, 'Header'):
            if row and _cell_text(row[0]):
                key_values[normalize(row[0])] = row[1] if len(row) > 1 else ''
        return header_row, data_rows, key_values, key_values.get(
            'format_version')
    finally:
        workbook.close()


def _read_csv(raw):
    text = raw.decode('utf-8-sig', errors='replace')
    lines = [line for line in text.splitlines() if line.strip()]
    if not lines:
        return [], [], {}, None
    delimiter = ';' if ';' in lines[0] else ','
    rows = [line.split(delimiter) for line in lines]
    return rows[0], rows[1:], {}, None


# ── Writer (D4) ────────────────────────────────────────────────────────

def write_template(columns, header_values=None, rows=None, examples=True):
    """Build the XLS template bytes (D4).

    `columns` is `[(name, type, required), ..]`. The file has the `Order`
    sheet (header row + `rows` or two example rows), the `Header` sheet
    (key/value pairs) and an `Instruktioner` sheet.

    `rows` is a list of dicts keyed by column name (a customer's mapped SKUs).
    With no rows and `examples=True` two example rows are written: one piece
    item and one pack item, so both cases are shown.
    """
    try:
        import xlsxwriter
    except ImportError:  # pragma: no cover
        raise XlsOrderError("xlsxwriter is required to write xls.")

    buffer = io.BytesIO()
    workbook = xlsxwriter.Workbook(buffer, {'in_memory': True})
    bold = workbook.add_format({'bold': True})

    orders = workbook.add_worksheet('Order')
    for index, (name, _type, _required) in enumerate(columns):
        orders.write(0, index, name, bold)

    rows = list(rows or [])
    if rows:
        for row_index, row in enumerate(rows, start=1):
            if isinstance(row, dict):
                for index, (name, _type, _required) in enumerate(columns):
                    value = row.get(name)
                    if value not in (None, ''):
                        orders.write(row_index, index, value)
            else:
                for index, value in enumerate(row):
                    orders.write(row_index, index, value)
    elif examples:
        # Two example rows: one piece item and one pack item (task 1.4).
        custom = {
            'sku': ('EX-1', 'EX-2'),
            'qty': ('1', '4'),
            'price': ('10.00', '30.00'),
            'description': ('Example piece', 'Example pack'),
            'unit': ('styck', 'kartong'),
            'units_per_pack': ('', '12'),
            'delivery_date': ('2026-01-15', '2026-01-15'),
        }
        by_type = {
            'text': ('Example', 'Example'),
            'integer': ('1', '1'),
            'decimal': ('1.5', '1.5'),
            'date': ('2026-01-01', '2026-01-01'),
            'boolean': ('ja', 'nej'),
        }
        for row_offset in (0, 1):
            for index, (name, column_type, _required) in enumerate(columns):
                pair = custom.get(name) or by_type.get(column_type,
                                                       ('', ''))
                value = pair[row_offset]
                if value not in (None, ''):
                    orders.write(1 + row_offset, index, value)

    header_sheet = workbook.add_worksheet('Header')
    values = dict(header_values or {})
    values.setdefault('format_version', SUPPORTED_VERSION)
    for row_index, key in enumerate(HEADER_KEYS):
        header_sheet.write(row_index, 0, key)
        if key in values:
            header_sheet.write(row_index, 1, values[key])

    instructions = workbook.add_worksheet('Instruktioner')
    instructions.write(0, 0, 'Column', bold)
    instructions.write(0, 1, 'Type', bold)
    instructions.write(0, 2, 'Required', bold)
    instructions.write(0, 3, 'Description', bold)
    descriptions = {
        'sku': 'The customer article number (mapped to our product).',
        'qty': 'Quantity in the given unit; positive, decimals allowed.',
        'price': 'Unit price in the order currency per unit/pack; blank => '
                 'Odoo pricelist.',
        'description': 'Free text (product name from the customer).',
        'unit': 'Packaging unit: styck, kartong, paket, pall.',
        'units_per_pack': 'Number of units per pack (blank => product '
                          'packaging).',
        'delivery_date': 'Requested delivery date, YYYY-MM-DD.',
    }
    for row_index, (name, column_type, required) in enumerate(columns,
                                                             start=1):
        instructions.write(row_index, 0, name)
        instructions.write(row_index, 1, column_type)
        instructions.write(row_index, 2, 'yes' if required else '')
        instructions.write(row_index, 3, descriptions.get(name, ''))
    instructions.set_column(0, 3, 24)
    workbook.close()
    return buffer.getvalue()
