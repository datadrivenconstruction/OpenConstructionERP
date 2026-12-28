# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Read tools for BIM models: which models a project has and their quantities summed by type or storey."""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.erp_chat.project_reads import page_info, page_note
from app.modules.mcp.auth import McpPrincipal
from app.modules.mcp.registry import register_read_tool
from app.modules.mcp.tools import (
    _PROJECT_ID,
    McpTool,
    ToolError,
    ToolOutcome,
    _int_arg,
    _schema,
    _str_arg,
    _uuid_arg,
    require_project,
)

_PERMS = ("bim.read",)
_MODS = ("oe_bim_hub",)
_MAX_ELEMENTS = 50_000


async def _list_models(session: AsyncSession, args: dict[str, Any], principal: McpPrincipal) -> ToolOutcome:
    from app.modules.bim_hub.models import BIMModel

    project_id = _uuid_arg(args, "project_id")
    await require_project(session, project_id, principal)
    rows = (
        (
            await session.execute(
                select(BIMModel).where(BIMModel.project_id == project_id).order_by(BIMModel.created_at.asc())
            )
        )
        .scalars()
        .all()
    )
    models = [
        {
            "id": str(m.id),
            "name": m.name,
            "discipline": m.discipline,
            "format": m.model_format,
            "version": m.version,
            "status": m.status,
            "elements": m.element_count,
            "storeys": m.storey_count,
        }
        for m in rows
    ]
    return ToolOutcome(
        data={"project_id": str(project_id), "models": models},
        summary=f"{len(models)} BIM model(s).",
        project_id=str(project_id),
    )


async def _quantities(session: AsyncSession, args: dict[str, Any], principal: McpPrincipal) -> ToolOutcome:
    from app.modules.bim_hub.models import BIMElement, BIMModel

    project_id = _uuid_arg(args, "project_id")
    model_id = _uuid_arg(args, "model_id")
    group_by = _str_arg(args, "group_by", 20) or "element_type"
    if group_by not in ("element_type", "storey"):
        raise ToolError("invalid_arguments", "'group_by' must be element_type or storey.")
    key = _str_arg(args, "quantity", 60)
    limit = _int_arg(args, "limit", 100, 1, 500)
    offset = _int_arg(args, "offset", 0, 0, 1_000_000)
    await require_project(session, project_id, principal)
    model = await session.get(BIMModel, model_id)
    if model is None or model.project_id != project_id:
        raise ToolError("model_not_found", "Model not found in this project.")
    in_model = (
        await session.execute(select(func.count(BIMElement.id)).where(BIMElement.model_id == model_id))
    ).scalar_one()
    stmt = select(BIMElement).where(BIMElement.model_id == model_id).order_by(BIMElement.id).limit(_MAX_ELEMENTS)
    totals: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
    counts: dict[str, int] = defaultdict(int)
    for el in (await session.execute(stmt)).scalars():
        group = str((el.element_type if group_by == "element_type" else el.storey) or "unassigned")
        counts[group] += 1
        for name, raw in (el.quantities or {}).items():
            if key and name != key:
                continue
            try:
                totals[(group, str(name))] += Decimal(str(raw))
            except (InvalidOperation, ValueError):
                continue
    groups: dict[str, dict[str, Any]] = {g: {"group": g, "elements": n, "quantities": {}} for g, n in counts.items()}
    for (group, name), value in totals.items():
        groups[group]["quantities"][name] = format(value.normalize(), "f")
    rows = sorted(groups.values(), key=lambda r: r["group"])[offset : offset + limit]
    page = page_info("groups", offset=offset, returned=len(rows), total=len(groups))
    summed = sum(counts.values())
    partial = (
        f" Only {summed} of {in_model} elements were summed, so the totals are too low." if summed < in_model else ""
    )
    return ToolOutcome(
        data={
            "project_id": str(project_id),
            "model": {"id": str(model.id), "name": model.name},
            "group_by": group_by,
            "elements_summed": summed,
            "elements_in_model": in_model,
            "groups": rows,
            "page": page,
        },
        summary=f"{len(groups)} group(s) of quantities in model '{model.name}'." + partial + page_note(page),
        project_id=str(project_id),
    )


register_read_tool(
    McpTool(
        name="list_bim_models",
        title="List BIM models",
        description="BIM models of a project with discipline, format, version, element and storey counts.",
        input_schema=_schema({"project_id": _PROJECT_ID}, ["project_id"]),
        kind="read",
        handler=_list_models,
        permissions=_PERMS,
        modules=_MODS,
        stage="revise",
        keywords=("ifc", "rvt", "model"),
    )
)
register_read_tool(
    McpTool(
        name="get_bim_quantities",
        title="BIM quantities by type or storey",
        description=(
            "Quantities of a BIM model summed per element type or per storey (area, volume, length, count as the "
            "model provides them). Optionally one quantity name only. Returns a page: pass page.next_offset as "
            "offset for more."
        ),
        input_schema=_schema(
            {
                "project_id": _PROJECT_ID,
                "model_id": {"type": "string", "format": "uuid"},
                "group_by": {"type": "string", "enum": ["element_type", "storey"], "default": "element_type"},
                "quantity": {"type": "string", "description": "One quantity name, e.g. NetVolume."},
                "offset": {"type": "integer", "minimum": 0},
                "limit": {"type": "integer", "minimum": 1, "maximum": 500},
            },
            ["project_id", "model_id"],
        ),
        kind="read",
        handler=_quantities,
        permissions=_PERMS,
        modules=_MODS,
        stage="revise",
        keywords=("takeoff", "volume", "area", "storey", "level"),
    )
)
