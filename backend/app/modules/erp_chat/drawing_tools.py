# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Read-only drawing tools: show DWG entities on screen, read a selected region.

``highlight_entities`` resolves a layer, a block name, a group or a list of entity ids
of one drawing to entity ids the viewer lights up. Nothing is stored; the person sees
which objects an answer is about before anything is proposed.
"""

from __future__ import annotations

import uuid
from collections import Counter
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

#: Most entity ids one highlight sends to the viewer.
MAX_HIGHLIGHT = 2000


def select_entities(
    entities: list[dict[str, Any]],
    *,
    layer: str = "",
    block: str = "",
    group_id: str = "",
    entity_ids: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Placed entities matching every given filter (layer and block are case-insensitive, exact)."""
    wanted_ids = {str(i) for i in entity_ids or []}
    lay, blk, grp = layer.casefold(), block.casefold(), group_id.casefold()
    out = []
    for ent in entities:
        if ent.get("block"):
            continue  # a block definition member lives in block space, not on the sheet
        if wanted_ids and str(ent.get("id")) not in wanted_ids:
            continue
        if lay and str(ent.get("layer") or "0").casefold() != lay:
            continue
        if blk and str(ent.get("block_name") or "").casefold() != blk:
            continue
        if grp and grp not in {str(g).casefold() for g in _groups_of(ent)}:
            continue
        out.append(ent)
    return out


def _groups_of(ent: dict[str, Any]) -> list[str]:
    groups = ent.get("groups") or ent.get("group") or ent.get("group_id") or []
    return [groups] if isinstance(groups, str) else [str(g) for g in groups]


async def handle_highlight_entities(session: AsyncSession, args: dict[str, Any], user_id: str) -> dict[str, Any]:
    """Light up entities of a drawing by layer, block, group or ids. Read only."""
    from app.modules.dwg_takeoff.models import DwgDrawing
    from app.modules.dwg_takeoff.service import DwgTakeoffService
    from app.modules.erp_chat.regions import dwg_scope
    from app.modules.erp_chat.tools import ToolAuthError, _auth_error, _require_project_access

    try:
        drawing_id = uuid.UUID(str(args.get("drawing_id") or ""))
    except ValueError:
        drawing_id = None
    drawing = await session.get(DwgDrawing, drawing_id) if drawing_id else None
    if drawing is None:
        return _auth_error("Drawing not found")
    try:
        await _require_project_access(session, drawing.project_id, user_id)
    except ToolAuthError:
        return _auth_error("Drawing not found")  # same answer as a missing one: existence never leaks
    layer = str(args.get("layer") or "").strip()[:200]
    block = str(args.get("block") or "").strip()[:200]
    group_id = str(args.get("group_id") or "").strip()[:200]
    raw_ids = args.get("entity_ids")
    ids = [str(i)[:64] for i in raw_ids[:MAX_HIGHLIGHT]] if isinstance(raw_ids, list) else []
    if not (layer or block or group_id or ids):
        return {
            "renderer": "error",
            "data": {"error": "name a layer, block, group_id or entity_ids"},
            "summary": "Nothing to highlight: name a layer, a block, a group or entity ids.",
        }
    entities = await DwgTakeoffService(session).get_entities(drawing.id)
    scope = dwg_scope(args.get("_region"), drawing.id, entities)
    if scope is not None:
        entities = [e for e in entities if str(e.get("id")) in scope]
    found = select_entities(entities, layer=layer, block=block, group_id=group_id, entity_ids=ids)
    by_layer = Counter(str(e.get("layer") or "0") for e in found)
    by_type = Counter(str(e.get("type") or "?") for e in found)
    what = ", ".join(
        p
        for p in (
            f"layer {layer}" if layer else "",
            f"block {block}" if block else "",
            f"group {group_id}" if group_id else "",
            f"{len(ids)} ids" if ids else "",
            "inside the selected region" if scope is not None else "",
        )
        if p
    )
    summary = (
        f"Highlighted {len(found)} objects ({what}) on the drawing: "
        + ", ".join(f"{n} {t}" for t, n in by_type.most_common(6))
        + ". Nothing was changed."
        if found
        else f"No object matches {what}; nothing is highlighted. Say so and name the layers or blocks that exist."
    )
    return {
        "renderer": "dwg_highlight",
        "data": {
            "drawing_id": str(drawing.id),
            "entity_ids": [str(e.get("id")) for e in found[:MAX_HIGHLIGHT]],
            "count": len(found),
            "truncated": len(found) > MAX_HIGHLIGHT,
            "by_layer": dict(by_layer.most_common(25)),
            "by_type": dict(by_type.most_common(12)),
        },
        "summary": summary,
    }


def feature_rows(features: dict[str, dict[str, Any]], system: str | None) -> list[dict[str, Any]]:
    """Numbered features as the model reads them: id, kind, size in project units, where."""
    from app.modules.erp_chat.units import fmt_quantity

    rows = []
    for fid, f in features.items():
        pts = [(p["x"], p["y"]) for p in f.get("points") or []]
        row: dict[str, Any] = {"id": fid, "kind": f["kind"]}
        if f["kind"] == "outline":
            row["area"] = fmt_quantity(f.get("area_m2"), "area", system) if f.get("area_m2") is not None else None
            row["perimeter"] = (
                fmt_quantity(f.get("perimeter_m") or f.get("length_m"), "distance", system)
                if (f.get("perimeter_m") or f.get("length_m")) is not None
                else None
            )
        elif f["kind"] == "segment":
            row["length"] = (
                fmt_quantity(f.get("length_m"), "distance", system) if f.get("length_m") is not None else None
            )
        elif f["kind"] == "symbols":
            row["count"] = f.get("count")
            if f.get("block"):
                row["block"] = f["block"]
        elif f["kind"] == "text":
            row["text"] = f.get("text")
        if pts:
            xs, ys = [p[0] for p in pts], [p[1] for p in pts]
            row["bbox"] = [round(min(xs), 1), round(min(ys), 1), round(max(xs), 1), round(max(ys), 1)]
        if f.get("entity_id"):
            row["entity_id"] = f["entity_id"]
        rows.append({k: v for k, v in row.items() if v is not None})
    return rows


async def handle_read_region(session: AsyncSession, args: dict[str, Any], user_id: str) -> dict[str, Any]:
    """Numbered features of the selected region, or of a whole page or drawing. Read only."""
    from app.modules.erp_chat.context_providers import project_settings
    from app.modules.erp_chat.regions import read_region, region_for, whole_region
    from app.modules.erp_chat.tools import _auth_error

    raw = args.get("_region")
    if isinstance(raw, dict) and raw.get("kind") == "bim" and not (args.get("document_id") or args.get("drawing_id")):
        return await _read_model_region(session, raw, user_id)
    doc_id = str(args.get("document_id") or args.get("drawing_id") or (raw or {}).get("doc_id") or "")
    kind = "dwg" if args.get("drawing_id") or (isinstance(raw, dict) and raw.get("kind") == "dwg") else "pdf"
    page = int(args.get("page") or (raw or {}).get("page") or 1) if kind == "pdf" else None
    region = region_for(raw, kind, doc_id, page) or (whole_region(kind, doc_id, page) if doc_id else None)
    if region is None:
        return _auth_error("Document not found")
    project_id = await _project_of(session, kind, doc_id)
    system = (await project_settings(session, project_id)).measurement_system
    read = await read_region(session, user_id, region, system=system)
    if read is None:
        return _auth_error("Document not found")
    rows = feature_rows(read.features, system)
    selected = region.bbox[0] > -1e8
    return {
        "renderer": "region_features",
        "data": {
            "document_id": doc_id,
            "kind": kind,
            "page": page,
            "selected_region": selected,
            "facts": read.facts,
            "features": rows,
        },
        "summary": (
            f"{len(rows)} numbered features in the {'selected region' if selected else 'whole ' + kind}: "
            "L outlines (areas), S segments (lengths), C symbol groups (counts), T text. Name them by id in "
            "propose_draw_area, propose_draw_polyline or propose_place_counts; never invent coordinates."
        ),
    }


async def _read_model_region(session: AsyncSession, raw: dict[str, Any], user_id: str) -> dict[str, Any]:
    """Counts and quantity totals of the selected model elements."""
    from app.modules.bim_hub.models import BIMModel
    from app.modules.erp_chat.context_providers import project_settings
    from app.modules.erp_chat.regions import element_uuids, read_region, region_for
    from app.modules.erp_chat.tools import _auth_error

    model_id = element_uuids([raw.get("doc_id")])
    model = await session.get(BIMModel, model_id[0]) if model_id else None
    region = region_for(raw, "bim", raw.get("doc_id"))
    if model is None or region is None:
        return _auth_error("Model not found")
    system = (await project_settings(session, model.project_id)).measurement_system
    read = await read_region(session, user_id, region, system=system)
    if read is None:
        return _auth_error("Model not found")
    return {
        "renderer": "region_features",
        "data": {
            "document_id": str(model.id),
            "kind": "bim",
            "page": None,
            "selected_region": True,
            "facts": read.facts,
            "features": [],
        },
        "summary": f"{read.facts.get('elements', 0)} model elements in the selected region. Answer about these only.",
    }


async def _project_of(session: AsyncSession, kind: str, doc_id: str) -> uuid.UUID | None:
    try:
        key = uuid.UUID(doc_id)
    except ValueError:
        return None
    if kind == "dwg":
        from app.modules.dwg_takeoff.models import DwgDrawing

        row = await session.get(DwgDrawing, key)
    else:
        from app.modules.takeoff.models import TakeoffDocument

        row = await session.get(TakeoffDocument, key)
    return getattr(row, "project_id", None)


DRAWING_TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "name": "highlight_entities",
        "description": (
            "Highlight objects of a DWG/DXF drawing on screen by layer, block name, group or entity ids, e.g. "
            "'show me all doors' or 'highlight layer A-WALL'. Read only: it changes nothing and returns how many "
            "objects matched per layer and type."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "drawing_id": {"type": "string", "description": "UUID of the drawing (the open document)."},
                "layer": {"type": "string", "description": "Exact layer name."},
                "block": {"type": "string", "description": "Exact block name."},
                "group_id": {"type": "string", "description": "Group name or id."},
                "entity_ids": {"type": "array", "items": {"type": "string"}, "description": "Entity ids."},
            },
            "required": ["drawing_id"],
        },
    },
]

DRAWING_TOOL_DEFINITIONS.append(
    {
        "name": "read_region",
        "description": (
            "Read the region the person selected (or a whole PDF page / DWG drawing when none is selected) as "
            "numbered features: L closed outlines with area, S segments with length, C groups of identical "
            "symbols or blocks with count, T text anchors, all in project units. Call it before proposing a "
            "drawing and name the features by id. Read only."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "document_id": {"type": "string", "description": "UUID of the takeoff PDF."},
                "page": {"type": "integer", "minimum": 1, "description": "1-based page of the PDF."},
                "drawing_id": {"type": "string", "description": "UUID of the DWG drawing (instead of document_id)."},
            },
        },
    }
)

DRAWING_TOOL_HANDLERS: dict[str, Any] = {
    "highlight_entities": handle_highlight_entities,
    "read_region": handle_read_region,
}
