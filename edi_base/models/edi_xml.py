# -*- coding: utf-8 -*-

from defusedxml import ElementTree

from odoo import _, models
from odoo.exceptions import UserError


class EdiXmlMixin(models.AbstractModel):
    """Safe XML parsing (D21) — `defusedxml`, never `xml.etree.ElementTree`.

    Rejects external entities and entity expansion (XXE / XML bombs). Every
    XML parse in edi_base and the drivers goes through here.
    """

    _name = 'edi.xml.mixin'
    _description = 'EDI Safe XML Parsing'

    def _parse_xml(self, raw):
        """Parse `raw` (bytes or str) into an Element, or raise UserError."""
        try:
            return ElementTree.fromstring(raw)
        except Exception as exc:  # defusedxml raises DefusedXmlException
            raise UserError(_(
                "The XML document was rejected (unsafe or malformed): %s",
                exc)) from exc
