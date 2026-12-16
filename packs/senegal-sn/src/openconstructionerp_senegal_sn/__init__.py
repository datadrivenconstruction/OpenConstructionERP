"""OpenConstructionERP - Senegal construction partner pack (TVA, CFA franc, SYSCOHADA, DQE and BPU bills).

Exports a module-level ``MANIFEST`` referenced from ``pyproject.toml``::

    [project.entry-points."openconstructionerp.partner_packs"]
    senegal-sn = "openconstructionerp_senegal_sn:MANIFEST"
"""

from __future__ import annotations

from .manifest import MANIFEST

__all__ = ["MANIFEST"]
__version__ = "0.1.0"
