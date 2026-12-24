# -*- coding: utf-8 -*-
"""edi.route.route_type became a selection (edi-route-type-selection D1/D3).

edi_base knows only its own value: everything that is not `generic` becomes
`generic`. A module that owns a flow maps its own rows afterwards, by xmlid
(its post-migrate runs after this one — it depends on edi_base).
"""


def migrate(cr, version):
    if not version:
        return
    cr.execute("""
        UPDATE edi_route
           SET route_type = 'generic'
         WHERE route_type IS DISTINCT FROM 'generic'
    """)
