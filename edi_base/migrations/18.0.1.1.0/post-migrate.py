# -*- coding: utf-8 -*-
"""Set edi.route.direction from the legacy route_type label (edi-route-grammar 1.2)."""


def migrate(cr, version):
    if not version:
        return
    cr.execute("""
        UPDATE edi_route
           SET direction = CASE
               WHEN route_type ILIKE '%outgoing%' THEN 'out'
               ELSE 'in'
               END
         WHERE route_type IS NOT NULL
    """)
