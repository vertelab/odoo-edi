# -*- coding: utf-8 -*-
import requests
import base64
import logging

from odoo import http, _
from odoo.http import request

_logger = logging.getLogger(__name__)


class PeppolController(http.Controller):

    @http.route('/punchout/return', type='http', auth='public', methods=['POST', 'GET'], csrf=False, website=True)
    def punchout_return(self, **post):
        """Supplier posts shopping cart XML here"""

        if request.httprequest.method == 'POST':
            # Get the base64 encoded XML
            xml_base64 = post.get('return_object_base64')

            if xml_base64:
                # Remove line breaks from base64 string
                xml_base64_clean = xml_base64.replace('\r\n', '').replace('\n', '').replace('\r', '')

                # Create file upload wizard to process the envelope
                wizard = request.env['file.upload.envelope.wizard'].sudo().create({
                    'file_data': xml_base64_clean,
                    'file_name': 'punchout_catalogue.xml',  # Add filename
                })

                # Process (calls unpack which eventually calls _unpack_punch_out)
                wizard.unpack()

        # Render success template
        return request.render('edi_peppol.punchout_success')

class PunchOutStartController(http.Controller):
    """The seller half: a buyer's Punch Out request arrives here (11.21.0).

    The request is a `Catalogue` document (T77) posted as
    `return_object_base64` — the same field name the buyer's own
    `/punchout/return` reads. We read who the buyer is, remember the cart
    id, and redirect them into our webshop. The cart is posted back to
    the buyer's return URL by `peppol.punchout.sender.post_response`.
    """

    @http.route('/punchout/start', type='http', auth='public',
                methods=['POST', 'GET'], csrf=False, website=True)
    def punchout_start(self, **post):
        if request.httprequest.method == 'POST':
            raw = post.get('return_object_base64') or post.get('payload')
            if raw:
                clean = raw.replace('\r\n', '').replace('\n', '').replace('\r', '')
                try:
                    xml = base64.b64decode(clean)
                except Exception:
                    _logger.warning("Punch Out start: invalid base64")
                    return request.render('edi_peppol.punchout_success')
                parsed = request.env['peppol.punchout.sender'].sudo() \
                    ._parse_start_xml(xml.decode('utf-8', 'replace'))
                request.session['punchout'] = parsed
                return request.redirect('/shop?punchout=%s' % (
                    parsed.get('cart_id') or '1'))
        return request.render('edi_peppol.punchout_success')
