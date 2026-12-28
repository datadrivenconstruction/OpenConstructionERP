# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Read tools for the bill of quantities beyond ``get_boq``: one position, search, and takeoff reconciliation."""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.erp_chat.project_reads import NotInProjectError, others_note, page_info, page_note, select_bills
from app.modules.mcp.auth import McpPrincipal
from app.modules.mcp.registry import register_read_tool
from app.modules.mcp.tools import (
    _PROJECT_ID,
    McpTool,
    ToolError,
    ToolOutcome,
    _int_arg,
    _money,
    _schema,
    _str_arg,
    _uuid_arg,
    require_project,
)

_PERMS = ("boq.read",)
_MODS = ("oe_boq",)


def _position_row(p: Any) -> dict[str, Any]:
    meta = p.metadata_ if isinstance(getattr(p, "metadata_", None), dict) else {}
    return {
        "id": str(p.id),
        "boq_id": str(p.boq_id),
        "parent_id": str(p.parent_id) if p.parent_id else None,
        "ordinal": p.ordinal,
        "description": p.description,
        "unit": p.unit,
        "quantity": _money(p.quantity),
        "unit_rate": _money(p.unit_rate),
        "total": _money(p.total),
        "source": p.source,
        "confidence": p.confidence,
        "classification": p.classification or {},
        "origin": meta.get("origin"),
        "takeoff_measurement_id": meta.get("pdf_measurement_id"),
    }


async def _position_in_project(session: AsyncSession, project_id: Any, position_id: Any) -> tuple[Any, Any]:
    from app.modules.boq.models import BOQ, Position

    pos = await session.get(Position, position_id)
    boq = await session.get(BOQ, pos.boq_id) if pos is not None else None
    if pos is None or boq is None or boq.project_id != project_id:
        raise ToolError("position_not_found", "Position not found in this project.")
    return pos, boq


async def _get_position(session: AsyncSession, args: dict[str, Any], principal: McpPrincipal) -> ToolOutcome:
    from app.modules.takeoff.models import TakeoffMeasurement as M

    project_id = _uuid_arg(args, "project_id")
    await require_project(session, project_id, principal)
    pos, boq = await _position_in_project(session, project_id, _uuid_arg(args, "position_id"))
    linked = (
        (await session.execute(select(M).where(M.project_id == project_id, M.linked_boq_position_id == str(pos.id))))
        .scalars()
        .all()
    )
    return ToolOutcome(
        data={
            "project_id": str(project_id),
            "boq": {"id": str(boq.id), "name": boq.name, "status": boq.status},
            "position": _position_row(pos),
            "linked_measurements": [
                {
                    "id": str(m.id),
                    "page": m.page,
                    "group_name": m.group_name,
                    "value": _money(m.measurement_value),
                    "unit": m.measurement_unit,
                    "review_status": m.review_status,
                }
                for m in linked
            ],
        },
        summary=f"Position {pos.ordinal} in '{boq.name}', {len(linked)} linked measurement(s).",
        project_id=str(project_id),
    )


async def _search_boq(session: AsyncSession, args: dict[str, Any], principal: McpPrincipal) -> ToolOutcome:
    from app.modules.boq.models import BOQ, Position

    project_id = _uuid_arg(args, "project_id")
    query = _str_arg(args, "query", 200)
    if not query:
        raise ToolError("invalid_arguments", "'query' is required.")
    limit = _int_arg(args, "limit", 25, 1, 200)
    offset = _int_arg(args, "offset", 0, 0, 1_000_000)
    await require_project(session, project_id, principal)
    like = f"%{query.replace('%', '').replace('_', ' ')}%"
    stmt = (
        select(Position)
        .join(BOQ, BOQ.id == Position.boq_id)
        .where(BOQ.project_id == project_id, or_(Position.description.ilike(like), Position.ordinal.ilike(like)))
    )
    if args.get("boq_id"):
        stmt = stmt.where(Position.boq_id == _uuid_arg(args, "boq_id"))
    total = (await session.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
    rows = (
        (await session.execute(stmt.order_by(Position.ordinal, Position.id).offset(offset).limit(limit)))
        .scalars()
        .all()
    )
    items = [_position_row(p) for p in rows]
    page = page_info("positions", offset=offset, returned=len(items), total=total)
    return ToolOutcome(
        data={"project_id": str(project_id), "query": query, "positions": items, "page": page},
        summary=f"{total} position(s) match." + page_note(page),
        project_id=str(project_id),
    )


async def _compare(session: AsyncSession, args: dict[str, Any], principal: McpPrincipal) -> ToolOutcome:
    from app.modules.boq.models import Position
    from app.modules.takeoff.models import TakeoffMeasurement as M
    from app.modules.takeoff.service import effective_takeoff_quantity

    project_id = _uuid_arg(args, "project_id")
    await require_project(session, project_id, principal)
    boq_id = _uuid_arg(args, "boq_id", required=False)
    try:
        bills = await select_bills(session, project_id, boq_id)
    except NotInProjectError as exc:
        raise ToolError("boq_not_found", str(exc)) from None
    if not bills.current:
        raise ToolError("boq_not_found", "This project has no current bill of quantities." + others_note(bills))
    bill_names = {b.id: b.name for b in bills.current}
    positions = {
        str(p.id): p
        for p in (await session.execute(select(Position).where(Position.boq_id.in_(list(bill_names))))).scalars()
    }
    sums: dict[str, Decimal] = defaultdict(Decimal)
    units: dict[str, str] = {}
    if positions:
        linked = (
            await session.execute(
                select(M).where(
                    M.project_id == project_id,
                    M.review_status == "confirmed",
                    M.linked_boq_position_id.in_(list(positions)),
                )
            )
        ).scalars()
        for m in linked:
            value, unit = effective_takeoff_quantity(m)
            if value is None:
                continue
            sums[m.linked_boq_position_id] += Decimal(str(value))
            units[m.linked_boq_position_id] = unit or m.measurement_unit
    rows = []
    for pid, measured in sums.items():
        pos = positions[pid]
        try:
            billed = Decimal(str(pos.quantity))
        except InvalidOperation:
            continue
        delta = billed - measured
        rows.append(
            {
                "position_id": pid,
                "boq_name": bill_names[pos.boq_id],
                "ordinal": pos.ordinal,
                "description": pos.description,
                "bill_quantity": format(billed.normalize(), "f"),
                "bill_unit": pos.unit,
                "takeoff_quantity": format(measured.normalize(), "f"),
                "takeoff_unit": units.get(pid),
                "difference": format(delta.normalize(), "f"),
                "matches": delta == 0 and (units.get(pid) or "") == pos.unit,
            }
        )
    rows.sort(key=lambda r: r["ordinal"])
    mismatched = sum(1 for r in rows if not r["matches"])
    return ToolOutcome(
        data={
            "project_id": str(project_id),
            "boqs": [{"id": str(b.id), "name": b.name, "status": b.status} for b in bills.current],
            "other_bills": bills.named_others(),
            "linked": rows,
            "mismatched": mismatched,
        },
        summary=f"{len(rows)} position(s) carry takeoff quantities; {mismatched} differ from the bill."
        + others_note(bills),
        project_id=str(project_id),
    )


def _tool(
    name: str, title: str, description: str, props: dict[str, Any], required: list[str], handler: Any, *keywords: str
) -> None:
    register_read_tool(
        McpTool(
            name=name,
            title=title,
            description=description,
            input_schema=_schema({"project_id": _PROJECT_ID, **props}, ["project_id", *required]),
            kind="read",
            handler=handler,
            permissions=_PERMS,
            modules=_MODS,
            stage="revise",
            keywords=keywords,
        )
    )


_UUID = {"type": "string", "format": "uuid"}

_tool(
    "get_boq_position",
    "Get a bill position",
    "One position of a bill of quantities with its quantity, rate, total, origin and the takeoff measurements linked to it.",
    {"position_id": _UUID},
    ["position_id"],
    _get_position,
    "line",
    "item",
)
_tool(
    "search_boq",
    "Search bill positions",
    "Find positions by words in the description or by position number, across all bills of the project, older "
    "revisions included (see boq_id). Returns a page: pass page.next_offset as offset for more.",
    {
        "query": {"type": "string"},
        "boq_id": _UUID,
        "offset": {"type": "integer", "minimum": 0},
        "limit": {"type": "integer", "minimum": 1, "maximum": 200},
    },
    ["query"],
    _search_boq,
    "find",
    "lookup",
)
_tool(
    "compare_boq_with_takeoff",
    "Compare bill and takeoff",
    "For every bill position that has confirmed takeoff measurements linked to it: the bill quantity, the takeoff "
    "quantity and the difference. Covers the bills of the current estimate unless boq_id is given. Use it to find positions that drifted from the drawings.",
    {"boq_id": _UUID},
    [],
    _compare,
    "reconcile",
    "difference",
    "variance",
)
