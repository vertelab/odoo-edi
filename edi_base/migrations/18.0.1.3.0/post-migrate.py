# -*- coding: utf-8 -*-
"""Grammar inheritance + global format templates (edi-grammar-inheritance).

Existing grammars that were copied from a format template (same name and
format, exactly the columns the template has) are linked to it so they
follow it from now on. Everything else is left as a standalone grammar.
"""

import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    cr.execute("""
        SELECT t.id, t.name, t.format, g.id
          FROM edi_grammar_template t
          JOIN edi_grammar g
            ON g.name = t.name AND g.format = t.format
         WHERE g.template_id IS NULL
    """)
    for template_id, name, _format, grammar_id in cr.fetchall():
        cr.execute("""
            SELECT t.name, t.type, t.required, t.position
              FROM edi_grammar_template_column t
             WHERE t.template_id = %s
          ORDER BY t.position, t.id
        """, (template_id,))
        template_columns = cr.fetchall()
        cr.execute("""
            SELECT c.name, c.type, c.required, c.position
              FROM edi_grammar_column c
             WHERE c.grammar_id = %s
          ORDER BY c.position, c.id
        """, (grammar_id,))
        grammar_columns = cr.fetchall()
        if not template_columns or template_columns != grammar_columns:
            _logger.info(
                "Grammar %s does not match template %s — left standalone",
                name, template_id)
            continue
        cr.execute(
            "UPDATE edi_grammar SET template_id = %s WHERE id = %s",
            (template_id, grammar_id))
        cr.execute("""
            SELECT t.id, t.name, t.position
              FROM edi_grammar_template_column t
             WHERE t.template_id = %s
        """, (template_id,))
        by_key = {(n, p): tid for tid, n, p in cr.fetchall()}
        cr.execute("""
            SELECT id, name, position FROM edi_grammar_column
             WHERE grammar_id = %s
        """, (grammar_id,))
        for column_id, column_name, position in cr.fetchall():
            template_column_id = by_key.get((column_name, position))
            if template_column_id:
                cr.execute("""
                    UPDATE edi_grammar_column
                       SET template_column_id = %s WHERE id = %s
                """, (template_column_id, column_id))
