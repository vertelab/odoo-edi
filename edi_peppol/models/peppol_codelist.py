# -*- coding: utf-8 -*-
"""Peppol codelist deviation report (10.4).

Compares a provider's message surface against a chosen codelist version and
reports added, removed and state-changed document types.

The normative codelist is OpenPeppol's `edelivery/codelists`
(`document-types.json`, with `state`: active / deprecated / removed). A
provider (B2Brouter, Storecove, ...) answers with its own surface; the
difference is a *provider limitation*, never "not allowed in Peppol".
"""

import json
import logging
import os

from odoo import _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

# Where the downloaded codelist lives (openspec/reference/peppol-codelists-v9.7)
CODELIST_DIR = os.environ.get(
    'PEPPOL_CODELIST_DIR',
    os.path.join(os.path.dirname(os.path.dirname(__file__)),
                 'data', 'codelist'))

STATE_ORDER = ('active', 'deprecated', 'removed')


class PeppolCodelist(models.AbstractModel):
    """Read a codelist version and diff it against a provider surface."""

    _name = 'peppol.codelist'
    _description = 'Peppol codelist (document types)'

    # ── load the normative list ───────────────────────────────────────

    def load_codelist(self, version=None, path=None):
        """Load `document-types.json` for `version`.

        Returns `{version, entries: {value: {name, state, ...}}}`.
        """
        directory = path or CODELIST_DIR
        file_path = os.path.join(directory, 'document-types.json')
        if not os.path.isfile(file_path):
            raise UserError(_(
                "Peppol codelist not found at %s", file_path))
        with open(file_path, encoding='utf-8') as fh:
            data = json.load(fh)
        loaded_version = data.get('version')
        if version and str(loaded_version) != str(version):
            raise UserError(_(
                "The codelist at %(path)s is version %(have)s, not %(want)s.",
                path=file_path, have=loaded_version, want=version))
        entries = {}
        for entry in data.get('values', []):
            value = entry.get('value')
            if value:
                entries[value] = {
                    'name': entry.get('name'),
                    'state': entry.get('state') or 'active',
                    'scheme': entry.get('scheme'),
                    'initial_release': entry.get('initial-release'),
                }
        return {'version': loaded_version, 'entries': entries}

    # ── the diff ──────────────────────────────────────────────────────

    def deviation_report(self, provider_types, version=None, path=None):
        """Compare a provider's surface against the codelist.

        `provider_types` is the set/list of document-type values the
        provider supports (exportable + importable). Returns
        `{version, added, removed, state_changed, provider_only}`:

        * `added` — in the provider, not in the codelist (provider-only)
        * `removed` — in the codelist, not in the provider
        * `state_changed` — in both but state differs from `active`
        * `provider_only` — same as `added` (kept for readability)
        """
        codelist = self.load_codelist(version=version, path=path)
        entries = codelist['entries']
        provider = set(provider_types or [])
        added = sorted(provider - set(entries))
        removed = sorted(set(entries) - provider)
        state_changed = []
        for value in sorted(provider & set(entries)):
            state = entries[value].get('state')
            if state != 'active':
                state_changed.append({
                    'value': value, 'name': entries[value].get('name'),
                    'state': state})
        return {
            'version': codelist['version'],
            'added': added,
            'removed': removed,
            'state_changed': state_changed,
            'provider_only': added,
        }

    # ── the provider's surface ────────────────────────────────────────

    def provider_surface(self, transport):
        """The document types a transport can actually carry.

        Reads the capability fields on the transport (`b2brouter_*_types`,
        comma-separated) — the truth comes from the provider's API, never a
        hardcoded assumption.
        """
        transport.ensure_one()
        fields_to_read = (
            'b2brouter_exportable_types', 'b2brouter_importable_types')
        values = set()
        for fname in fields_to_read:
            if fname in transport._fields:
                raw = transport[fname] or ''
                values |= {c.strip() for c in raw.split(',') if c.strip()}
        return values

    def report_for_transport(self, transport, version=None, path=None):
        """The deviation report for a configured transport."""
        return self.deviation_report(
            self.provider_surface(transport), version=version, path=path)
