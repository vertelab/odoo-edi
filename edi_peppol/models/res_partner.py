# -*- coding: utf-8 -*-

from odoo import api, fields, models, tools,_
from odoo.exceptions import UserError
from odoo.tools.safe_eval import safe_eval

import logging
_logger = logging.getLogger(__name__)


class Partner(models.Model):
    _inherit = 'res.partner'

    punchout_return_url = fields.Char(
        string="Punch Out Return URL",
        help="Where the buyer receives a Punch Out response (their "
             "/punchout/return endpoint). Used when a webshop posts a cart "
             "back to the buyer.")

    def _peppol_eas_endpoint_depends(self):
        # field dependencies of methods _compute_peppol_endpoint() and _compute_peppol_eas()
        # because we need to extend depends in l10n modules
        return []