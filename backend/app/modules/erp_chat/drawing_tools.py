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

DRAWING_TOOL_HANDLERS: dict[str, Any] = {
    "highlight_entities": handle_highlight_entities,
}
