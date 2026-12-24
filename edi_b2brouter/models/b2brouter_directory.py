# -*- coding: utf-8 -*-
"""Peppol Directory lookup via B2Brouter (10.x).

Lookup requires an identifier (the directory cannot be searched or
enumerated by name). The lookup is async: `202 Accepted` + `polling_url`.
Outcomes: 200 found, 404 not found, 422 invalid identifier, 424 dependency
error (incl. no export).
"""

import logging
import time

from odoo import _, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

LOOKUP_OUTCOMES = {
    200: 'found',
    404: 'not_found',
    422: 'invalid_identifier',
    424: 'dependency_error',
}


class B2brouterDirectory(models.AbstractModel):
    _name = 'b2brouter.directory'
    _description = 'B2Brouter Peppol Directory Lookup'

    def _directory_lookup(self, transport, country, scheme, identifier,
                          max_wait=30, backoff=1):
        """GET /directory/{country}/{scheme}/{id} with 202 polling.

        Returns `(outcome, data)`; outcome one of found/not_found/
        invalid_identifier/dependency_error/pending.
        """
        client = self.env['b2brouter.client']
        path = '/directory/%s/%s/%s' % (country, scheme, identifier)
        status, data = client._b2brouter_get(transport, path)
        waited = 0
        while status == 202 and waited < max_wait:
            polling_url = data.get('polling_url')
            if not polling_url:
                break
            time.sleep(backoff)
            waited += backoff
            status, data = client._b2brouter_get(transport, polling_url)
        return LOOKUP_OUTCOMES.get(status, 'pending'), data

    def _enrich_partner(self, partner, data):
        """Verify/enrich a partner from an ExternalCompany (10.5)."""
        if not data:
            return False
        vals = {}
        if data.get('pin_scheme') and data.get('pin_value'):
            vals['peppol_eas'] = data.get('pin_scheme')
            vals['peppol_endpoint'] = data.get('pin_value')
        if data.get('name') and not partner.name:
            vals['name'] = data.get('name')
        if vals:
            partner.write(vals)
        return bool(vals)

    def _schemes(self, transport):
        """GET /schemes — the EAS/ICD mapping for scheme selection."""
        status, data = self.env['b2brouter.client']._b2brouter_get(
            transport, '/schemes')
        return data if status == 200 else []
