# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Identity and category of a BIM element, for IFC imports and design revisions alike.

A design revision (``register_bim_model``) stores ``element_key`` as ``stable_id`` and
``mesh_ref`` and keeps it across revisions, while the BIM element row id is new per model.
:func:`identity_key` is the one key to match elements of two models by (an IFC import
yields its GUID, a design revision its ``element_key``); :func:`identity_map` reads it for
a whole model. ``category_text`` adds the IFC class (always present on design rows) to the
free-form ``element_type``, so rule patterns work when the category is not an IFC name.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any

from sqlalchemy import select


def identity_key(stable_id: str | None, properties: Mapping[str, Any] | None = None) -> str | None:
    """Cross-revision identity of an element: ``element_key`` of a design row, else ``stable_id``."""
    key = (properties or {}).get("element_key")
    if isinstance(key, str) and key:
        return key
    return stable_id or None


def category_text(element_type: str | None, ifc_class: str | None) -> str:
    """Text the category rules match: the element type plus the IFC class when it adds information."""
    et = element_type or ""
    ifc = ifc_class or ""
    if ifc and ifc.casefold() not in et.casefold():
        return f"{et} {ifc}".strip()
    return et


def is_design_model(model: Any) -> bool:
    meta = getattr(model, "metadata_", None) or {}
    return bool(isinstance(meta, dict) and meta.get("design_revision_id"))


async def identity_map(session, model_id: uuid.UUID) -> dict[str, str]:
    """``{identity key: BIMElement.id}`` of a model."""
    from app.modules.bim_hub.models import BIMElement

    rows = (
        await session.execute(
            select(BIMElement.id, BIMElement.stable_id, BIMElement.properties).where(BIMElement.model_id == model_id)
        )
    ).all()
    out: dict[str, str] = {}
    for eid, stable, props in rows:
        key = identity_key(stable, props)
        if key:
            out[key] = str(eid)
    return out
