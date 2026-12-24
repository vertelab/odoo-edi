# -*- coding: utf-8 -*-
"""GS1 routes: route_type text → selection values gs1_in / gs1_out.

Mapped through the xmlid, not the old text: edi_base's migration runs first
and turns unknown text into `generic`.
"""


def migrate(cr, version):
    if not version:
        return
    cr.execute("""
        UPDATE edi_route r
           SET route_type = CASE d.name
               WHEN 'edi_route_gs1_in' THEN 'gs1_in'
               WHEN 'edi_route_gs1_out' THEN 'gs1_out'
               END
          FROM ir_model_data d
         WHERE d.module = 'edi_gs1'
           AND d.model = 'edi.route'
           AND d.res_id = r.id
           AND d.name IN ('edi_route_gs1_in', 'edi_route_gs1_out')
    """)
