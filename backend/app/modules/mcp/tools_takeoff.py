# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Read tools for takeoff: sheets, their scale and text, measurements, roll-ups.

These are what an agent needs before it proposes a measurement (``propose_measurement``): which
sheets exist, what scale a page carries, which words are written on it (to cite as evidence),
and what has already been measured. Every figure returned is stored data; roll-ups are sums of
stored values, never recomputed from geometry.
"""

from __future__ import annotations

import re
from collections import defaultdict
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.erp_chat.actions.takeoff_add_measurement import stored_scale
from app.modules.erp_chat.project_reads import page_info, page_note
from app.modules.mcp.auth import McpPrincipal
from app.modules.mcp.registry import register_read_tool
from app.modules.mcp.tools import (
    _PROJECT_ID,
    McpTool,
    ToolError,
    ToolOutcome,
    _int_arg,
    _iso,
    _schema,
    _str_arg,
    _uuid_arg,
    require_project,
)

_PERMS = ("takeoff.read",)
_MODS = ("oe_takeoff",)
_TEXT_CHARS = 4000


def _plain(value: Decimal) -> str:
    """A decimal without exponent notation (``10`` stays ``10``, not ``1E+1``)."""
    return format(value.normalize(), "f")


def _dec(value: Any) -> str | None:
    if value is None or value == "":
        return None
    return _plain(Decimal(str(value)))


async def _sheet(session: AsyncSession, project_id: Any, raw_id: str | None) -> Any:
    from app.modules.takeoff.models import TakeoffDocument

    doc_id = _uuid_arg({"document_id": raw_id}, "document_id")
    doc = await session.get(TakeoffDocument, doc_id)
    if doc is None or doc.project_id != project_id:
        raise ToolError("sheet_not_found", "Sheet not found in this project.")
    return doc


def _page_text(doc: Any, page: int) -> str:
    data = doc.page_data or []
    if 1 <= page <= len(data) and isinstance(data[page - 1], dict):
        return str(data[page - 1].get("text") or "")
    return ""


async def _list_sheets(session: AsyncSession, args: dict[str, Any], principal: McpPrincipal) -> ToolOutcome:
    from app.modules.takeoff.models import TakeoffDocument, TakeoffMeasurement

    project_id = _uuid_arg(args, "project_id")
    limit = _int_arg(args, "limit", 100, 1, 500)
    offset = _int_arg(args, "offset", 0, 0, 1_000_000)
    await require_project(session, project_id, principal)
    docs = list(
        (
            await session.execute(
                select(TakeoffDocument)
                .where(TakeoffDocument.project_id == project_id)
                .order_by(TakeoffDocument.created_at.asc(), TakeoffDocument.id)
                .offset(offset)
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    total = (
        await session.execute(select(func.count(TakeoffDocument.id)).where(TakeoffDocument.project_id == project_id))
    ).scalar_one()
    listed = page_info("sheets", offset=offset, returned=len(docs), total=total)
    counts = dict(
        (
            await session.execute(
                select(TakeoffMeasurement.document_id, func.count(TakeoffMeasurement.id))
                .where(TakeoffMeasurement.project_id == project_id, TakeoffMeasurement.review_status != "rejected")
                .group_by(TakeoffMeasurement.document_id)
            )
        ).all()
    )
    sheets = []
    for d in docs:
        scales = d.page_scales if isinstance(d.page_scales, dict) else {}
        by_page = scales.get("byPage") if isinstance(scales.get("byPage"), dict) else {}
        sheets.append(
            {
                "id": str(d.id),
                "filename": d.filename,
                "pages": d.pages,
                "status": d.status,
                "has_default_scale": stored_scale({"defaultScale": scales.get("defaultScale")}, 1) is not None,
                "pages_with_own_scale": len(by_page),
                "measurements": int(counts.get(str(d.id), 0)),
                "text_extracted": bool(d.extracted_text),
            }
        )
    return ToolOutcome(
        data={"project_id": str(project_id), "sheets": sheets, "page": listed},
        summary=f"{total} sheet(s) in this project." + page_note(listed),
        project_id=str(project_id),
    )


async def _get_sheet(session: AsyncSession, args: dict[str, Any], principal: McpPrincipal) -> ToolOutcome:
    from app.modules.takeoff.models import TakeoffMeasurement

    project_id = _uuid_arg(args, "project_id")
    page = _int_arg(args, "page", 1, 1, 100000)
    await require_project(session, project_id, principal)
    doc = await _sheet(session, project_id, args.get("document_id"))
    if doc.pages and page > int(doc.pages):
        raise ToolError("page_out_of_range", f"The sheet has {doc.pages} page(s).")
    text = _page_text(doc, page)
    scale = stored_scale(doc.page_scales, page)
    on_page = int(
        (
            await session.execute(
                select(func.count(TakeoffMeasurement.id)).where(
                    TakeoffMeasurement.project_id == project_id,
                    TakeoffMeasurement.document_id == str(doc.id),
                    TakeoffMeasurement.page == page,
                    TakeoffMeasurement.review_status != "rejected",
                )
            )
        ).scalar_one()
        or 0
    )
    page_info = next(
        (p for p in (doc.page_data or []) if isinstance(p, dict) and p.get("page") == page),
        {},
    )
    return ToolOutcome(
        data={
            "project_id": str(project_id),
            "document_id": str(doc.id),
            "filename": doc.filename,
            "page": page,
            "pages": doc.pages,
            "scale": (
                {"pixels_per_unit": scale[0], "unit": scale[1], "source": "stored on the sheet"} if scale else None
            ),
            "page_size": {k: page_info[k] for k in ("width", "height") if k in page_info} or None,
            "coordinates": (
                "Points are page coordinates in the same space the viewer draws in; distances are in pixels "
                "divided by the stored pixels_per_unit."
            ),
            "text": text[:_TEXT_CHARS],
            "text_truncated": len(text) > _TEXT_CHARS,
            "measurements_on_page": on_page,
        },
        summary=(
            f"{doc.filename} page {page}: "
            + (f"scale {scale[0]:g} px per {scale[1]}" if scale else "no stored scale")
            + f", {on_page} measurement(s)."
        ),
        project_id=str(project_id),
    )


async def _search_text(session: AsyncSession, args: dict[str, Any], principal: McpPrincipal) -> ToolOutcome:
    from app.modules.takeoff.models import TakeoffDocument

    project_id = _uuid_arg(args, "project_id")
    query = _str_arg(args, "query", 200)
    if not query:
        raise ToolError("invalid_arguments", "'query' is required.")
    limit = _int_arg(args, "limit", 20, 1, 100)
    await require_project(session, project_id, principal)
    stmt = select(TakeoffDocument).where(TakeoffDocument.project_id == project_id)
    if args.get("document_id"):
        stmt = stmt.where(TakeoffDocument.id == _uuid_arg(args, "document_id"))
    pattern = re.compile(re.escape(query), re.IGNORECASE)
    hits: list[dict[str, Any]] = []
    for doc in (await session.execute(stmt.order_by(TakeoffDocument.created_at.asc()))).scalars().all():
        for index, page in enumerate(doc.page_data or [], start=1):
            text = str(page.get("text") or "") if isinstance(page, dict) else ""
            for match in pattern.finditer(text):
                start, end = max(0, match.start() - 60), min(len(text), match.end() + 60)
                hits.append(
                    {
                        "document_id": str(doc.id),
                        "filename": doc.filename,
                        "page": index,
                        "quote": " ".join(text[start:end].split()),
                    }
                )
                if len(hits) > limit:
                    break
            if len(hits) > limit:
                break
        if len(hits) > limit:
            break
    more = len(hits) > limit
    hits = hits[:limit]
    return ToolOutcome(
        data={"project_id": str(project_id), "query": query, "hits": hits, "more": more},
        summary=f"{len(hits)} hit(s) in the sheet text"
        + (", and there are more: narrow the words or the sheet." if more else ".")
        + " Cite a hit as sheet_text evidence.",
        project_id=str(project_id),
    )


def _measurement_row(m: Any, *, full: bool = False) -> dict[str, Any]:
    origin = m.origin or {}
    row = {
        "id": str(m.id),
        "document_id": m.document_id,
        "page": m.page,
        "type": m.type,
        "group_name": m.group_name,
        "annotation": m.annotation,
        "value": _dec(m.measurement_value),
        "volume": _dec(m.volume),
        "count_value": m.count_value,
        "unit": m.measurement_unit,
        "is_deduction": bool(m.is_deduction),
        "source": m.source,
        "review_status": m.review_status,
        "confidence": m.confidence,
        "linked_boq_position_id": m.linked_boq_position_id,
        "origin": (
            {
                "actor": (origin.get("actor") or {}).get("kind"),
                "method": origin.get("method"),
                "reviewed": bool(origin.get("reviewed")),
            }
            if origin
            else None
        ),
        "created_at": _iso(m.created_at),
    }
    if full:
        row["points"] = m.points
        row["scale_pixels_per_unit"] = m.scale_pixels_per_unit
        row["scale_source"] = m.scale_source
        row["origin_full"] = origin or None
    return row


async def _list_measurements(session: AsyncSession, args: dict[str, Any], principal: McpPrincipal) -> ToolOutcome:
    from app.modules.takeoff.models import TakeoffMeasurement as M

    project_id = _uuid_arg(args, "project_id")
    limit = _int_arg(args, "limit", 100, 1, 500)
    offset = _int_arg(args, "offset", 0, 0, 1_000_000)
    await require_project(session, project_id, principal)
    stmt = select(M).where(M.project_id == project_id)
    if args.get("document_id"):
        stmt = stmt.where(M.document_id == str(_uuid_arg(args, "document_id")))
    if args.get("page") not in (None, ""):
        stmt = stmt.where(M.page == _int_arg(args, "page", 1, 1, 100000))
    if group := _str_arg(args, "group_name", 100):
        stmt = stmt.where(M.group_name == group)
    if status := _str_arg(args, "review_status", 16):
        stmt = stmt.where(M.review_status == status)
    total = (await session.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
    rows = (await session.execute(stmt.order_by(M.created_at.desc(), M.id).offset(offset).limit(limit))).scalars().all()
    items = [_measurement_row(m) for m in rows]
    listed = page_info("measurements", offset=offset, returned=len(items), total=total)
    return ToolOutcome(
        data={"project_id": str(project_id), "measurements": items, "page": listed},
        summary=f"{total} measurement(s)." + page_note(listed),
        project_id=str(project_id),
    )


async def _get_measurement(session: AsyncSession, args: dict[str, Any], principal: McpPrincipal) -> ToolOutcome:
    from app.modules.takeoff.models import TakeoffMeasurement

    project_id = _uuid_arg(args, "project_id")
    await require_project(session, project_id, principal)
    m = await session.get(TakeoffMeasurement, _uuid_arg(args, "measurement_id"))
    if m is None or m.project_id != project_id:
        raise ToolError("measurement_not_found", "Measurement not found in this project.")
    return ToolOutcome(
        data={"project_id": str(project_id), "measurement": _measurement_row(m, full=True)},
        summary=f"{m.type} measurement in group '{m.group_name}' on page {m.page}.",
        project_id=str(project_id),
    )


async def _summarize(session: AsyncSession, args: dict[str, Any], principal: McpPrincipal) -> ToolOutcome:
    from app.modules.takeoff.models import TakeoffMeasurement as M
    from app.modules.takeoff.service import effective_takeoff_quantity

    project_id = _uuid_arg(args, "project_id")
    await require_project(session, project_id, principal)
    stmt = select(M).where(M.project_id == project_id, M.review_status == "confirmed")
    if args.get("document_id"):
        stmt = stmt.where(M.document_id == str(_uuid_arg(args, "document_id")))
    gross: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
    deductions: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
    counts: dict[tuple[str, str], int] = defaultdict(int)
    for m in (await session.execute(stmt)).scalars().all():
        key = (m.group_name, m.measurement_unit)
        counts[key] += 1
        if m.is_deduction:
            deductions[key] += Decimal(str(m.measurement_value or 0))
            continue
        value, unit = effective_takeoff_quantity(m)
        if value is not None:
            key = (m.group_name, unit or m.measurement_unit)
            gross[key] += Decimal(str(value))
    groups = []
    for key in sorted(set(gross) | set(deductions)):
        g, d = gross.get(key, Decimal(0)), deductions.get(key, Decimal(0))
        groups.append(
            {
                "group_name": key[0],
                "unit": key[1],
                "measurements": counts[key],
                "gross": _plain(g),
                "deductions": _plain(d),
                "net": _plain(g - d),
            }
        )
    return ToolOutcome(
        data={"project_id": str(project_id), "groups": groups, "only": "confirmed measurements"},
        summary=f"{len(groups)} group(s) of confirmed measurements.",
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
            stage="measure",
            keywords=keywords,
        )
    )


_DOC = {"type": "string", "format": "uuid", "description": "Takeoff sheet id (see list_takeoff_sheets)."}

_tool(
    "list_takeoff_sheets",
    "List takeoff sheets",
    "The takeoff sheets (PDF drawings) of a project with page count, whether a scale is stored and how many "
    "measurements each holds. Start here before measuring. Returns a page: pass page.next_offset as offset for more.",
    {"offset": {"type": "integer", "minimum": 0}, "limit": {"type": "integer", "minimum": 1, "maximum": 500}},
    [],
    _list_sheets,
    "drawings",
    "pdf",
    "plans",
)
_tool(
    "get_takeoff_sheet",
    "Get one sheet page",
    "One page of a sheet: its stored scale, page size, the text written on it and how many measurements it has. "
    "Use it to read scale notes and dimensions, and to see the coordinate space propose_measurement expects.",
    {"document_id": _DOC, "page": {"type": "integer", "minimum": 1}},
    ["document_id"],
    _get_sheet,
    "scale",
    "page",
    "text",
)
_tool(
    "search_sheet_text",
    "Search sheet text",
    "Find words or figures in the text of the project's sheets; returns page and the exact quote around each hit, "
    "ready to cite as sheet_text evidence.",
    {"query": {"type": "string"}, "document_id": _DOC, "limit": {"type": "integer", "minimum": 1, "maximum": 100}},
    ["query"],
    _search_text,
    "find",
    "quote",
    "dimension",
    "note",
)
_tool(
    "list_measurements",
    "List measurements",
    "Measurements already on the project's sheets (stored values, group, source, review state, whether a person "
    "reviewed them). Filter by sheet, page, group or review status. Returns a page: pass page.next_offset as offset "
    "for more.",
    {
        "document_id": _DOC,
        "page": {"type": "integer", "minimum": 1},
        "group_name": {"type": "string"},
        "review_status": {"type": "string", "enum": ["proposed", "confirmed", "rejected"]},
        "offset": {"type": "integer", "minimum": 0},
        "limit": {"type": "integer", "minimum": 1, "maximum": 500},
    },
    [],
    _list_measurements,
    "quantities",
    "takeoff",
)
_tool(
    "get_measurement",
    "Get a measurement",
    "One measurement in full: points, scale and where it came from (actor, method, evidence, who reviewed it).",
    {"measurement_id": {"type": "string", "format": "uuid"}},
    ["measurement_id"],
    _get_measurement,
    "provenance",
    "origin",
)
_tool(
    "summarize_takeoff",
    "Roll up confirmed takeoff",
    "Confirmed measurements summed per group and unit: gross, opening deductions and net. Proposals not yet "
    "approved are excluded.",
    {"document_id": _DOC},
    [],
    _summarize,
    "totals",
    "rollup",
    "net area",
)
