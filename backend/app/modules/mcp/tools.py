# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The tools an MCP client may call.

Two kinds, and nothing in between:

* **read** tools answer from the owner's data under the owner's rights: the
  owner's role must carry the module's ``*.read`` permission, the module must
  be enabled, and every project-scoped tool checks project access (404 posture,
  so a client cannot probe which ids exist). Where the in-app assistant already
  has a read handler that fits, it is reused as is.
* **propose** tools are the assistant's ``propose_*`` actions from
  :mod:`app.modules.erp_chat.actions.registry`. They store a proposal with the
  client's confidence and rationale and write nothing else; a person applies it
  in the Changes view under the record's own REST gates.

A tool returns a :class:`ToolOutcome`; the protocol layer turns it into MCP
``content`` and ``structuredContent``.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Literal

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.mcp.auth import McpPrincipal

logger = logging.getLogger(__name__)

ToolKind = Literal["read", "propose"]


class ToolError(Exception):
    """A tool-level failure the client should read and act on (MCP ``isError``)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class ToolOutcome:
    """What a tool produced: structured data, a one-line summary, and what it touched."""

    data: dict[str, Any]
    summary: str
    is_error: bool = False
    error_code: str | None = None
    project_id: str | None = None
    action_id: str | None = None


Handler = Callable[[AsyncSession, dict[str, Any], McpPrincipal], Awaitable[ToolOutcome]]


@dataclass(frozen=True)
class McpTool:
    """One tool: its MCP definition plus who may call it."""

    name: str
    title: str
    description: str
    input_schema: dict[str, Any]
    kind: ToolKind
    handler: Handler
    permissions: tuple[str, ...] = ()
    modules: tuple[str, ...] = ()
    annotations: dict[str, Any] = field(default_factory=dict)
    # Empty means "decided by registry.stage_of" (a table for the built-ins, the action type for proposals).
    stage: str = ""
    keywords: tuple[str, ...] = ()
    # For a proposal tool: the ActionSpec action type it stores (``boq.add_position``).
    action_type: str = ""

    def definition(self) -> dict[str, Any]:
        """The tool as ``tools/list`` returns it."""
        from app.modules.mcp.registry import stage_of

        read = self.kind == "read"
        return {
            "_meta": {"stage": stage_of(self)},
            "name": self.name,
            "title": self.title,
            "description": self.description,
            "inputSchema": self.input_schema,
            "annotations": {
                "title": self.title,
                "readOnlyHint": read,
                "destructiveHint": False,
                "idempotentHint": read,
                "openWorldHint": False,
                **self.annotations,
            },
        }


# ── Argument helpers ────────────────────────────────────────────────────────

_PROJECT_ID = {"type": "string", "format": "uuid", "description": "UUID of the project (see list_projects)."}


def _uuid_arg(args: dict[str, Any], key: str, *, required: bool = True) -> uuid.UUID | None:
    raw = args.get(key)
    if raw in (None, ""):
        if required:
            raise ToolError("invalid_arguments", f"'{key}' is required.")
        return None
    try:
        return uuid.UUID(str(raw))
    except (TypeError, ValueError, AttributeError):
        raise ToolError("invalid_arguments", f"'{key}' must be a UUID.") from None


def _int_arg(args: dict[str, Any], key: str, default: int, lo: int, hi: int) -> int:
    raw = args.get(key, default)
    try:
        value = int(raw)
    except (TypeError, ValueError):
        raise ToolError("invalid_arguments", f"'{key}' must be an integer.") from None
    return max(lo, min(value, hi))


def _str_arg(args: dict[str, Any], key: str, max_length: int = 200) -> str | None:
    raw = args.get(key)
    if raw in (None, ""):
        return None
    if not isinstance(raw, str):
        raise ToolError("invalid_arguments", f"'{key}' must be a string.")
    return raw.strip()[:max_length] or None


def _money(value: Any) -> str | None:
    """Decimal money as a JSON string, never a float."""
    if value is None:
        return None
    try:
        return str(Decimal(str(value)))
    except (ArithmeticError, ValueError):
        return None


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


async def require_project(session: AsyncSession, project_id: uuid.UUID, principal: McpPrincipal) -> Any:
    """The project row when the owner may open it; ``project_not_found`` otherwise (missing or foreign)."""
    from app.dependencies import verify_project_access
    from app.modules.projects.models import Project

    try:
        await verify_project_access(project_id, str(principal.user_id), session)
    except HTTPException:
        raise ToolError("project_not_found", "Project not found or not accessible.") from None
    project = await session.get(Project, project_id)
    if project is None:
        raise ToolError("project_not_found", "Project not found or not accessible.")
    return project


def _from_chat_result(result: dict[str, Any], project_id: str | None = None) -> ToolOutcome:
    """Adapt an in-app assistant read handler's ``{renderer, data, summary}`` result."""
    data = result.get("data") or {}
    if result.get("renderer") == "error":
        message = str(data.get("error") or result.get("summary") or "Tool failed.")
        code = "project_not_found" if ("not found" in message or "Access denied" in message) else "tool_failed"
        if code == "project_not_found":
            message = "Project not found or not accessible."
        return ToolOutcome(data={"error": code, "message": message}, summary=message, is_error=True, error_code=code)
    return ToolOutcome(data=data, summary=str(result.get("summary") or ""), project_id=project_id)


def _chat_handler(name: str, *, project_scoped: bool) -> Handler:
    async def run(session: AsyncSession, args: dict[str, Any], principal: McpPrincipal) -> ToolOutcome:
        from app.modules.erp_chat.tools import TOOL_HANDLER_MAP

        project_id = None
        if project_scoped:
            project_id = str(_uuid_arg(args, "project_id"))
        result = await TOOL_HANDLER_MAP[name](session, args, str(principal.user_id))
        return _from_chat_result(result, project_id)

    return run


# ── Read tools written for MCP ──────────────────────────────────────────────


async def _list_projects(session: AsyncSession, args: dict[str, Any], principal: McpPrincipal) -> ToolOutcome:
    from app.modules.erp_chat.project_reads import list_visible_projects

    result = await list_visible_projects(session, str(principal.user_id), args, principal.project_scope)
    return _from_chat_result(result)


async def _get_boq(session: AsyncSession, args: dict[str, Any], principal: McpPrincipal) -> ToolOutcome:
    from app.modules.boq.service import BOQService, _round_currency
    from app.modules.erp_chat import project_reads as reads

    project_id = _uuid_arg(args, "project_id")
    boq_id = _uuid_arg(args, "boq_id", required=False)
    limit = _int_arg(args, "limit", 500, 1, 2000)
    offset = _int_arg(args, "offset", 0, 0, 1_000_000)
    query = _str_arg(args, "query", 200)
    await require_project(session, project_id, principal)
    currency = await reads.project_currency(session, project_id)
    estimate = await reads.select_bills(session, project_id)
    svc = BOQService(session)
    sums = await svc.compute_boq_totals([b.id for b in estimate.current])
    totals = {b: _round_currency(m["grand_total"], currency or "") for b, m in sums.items()}
    current_ids = {b.id for b in estimate.current}
    data: dict[str, Any] = {
        "project_id": str(project_id),
        "currency": currency,
        "boqs": [
            {
                "id": str(b.id),
                "name": b.name,
                "status": b.status,
                "current": b.id in current_ids,
                "grand_total": _money(totals.get(b.id)),
            }
            for b in [*estimate.current, *estimate.others]
        ],
        "current_boq_count": len(current_ids),
        "current_grand_total": _money(sum(totals.values(), Decimal(0))) if totals else None,
        "boq": None,
    }
    if boq_id is None and not estimate.current:
        return ToolOutcome(
            data=data,
            summary=(
                "This project has no current bill of quantities." + reads.others_note(estimate)
                if estimate.others
                else "This project has no bill of quantities yet."
            ),
            project_id=str(project_id),
        )
    try:
        chosen = await reads.select_bills(session, project_id, boq_id or estimate.current[0].id)
    except reads.NotInProjectError as exc:
        raise ToolError("boq_not_found", str(exc)) from None
    full = await svc.get_boq_with_positions(chosen.current[0].id)
    matching = [p for p in full.positions if not query or query.casefold() in f"{p.ordinal} {p.description}".casefold()]
    positions = [
        {
            "id": str(p.id),
            "parent_id": str(p.parent_id) if p.parent_id else None,
            "ordinal": p.ordinal,
            "description": p.description,
            "unit": p.unit,
            "quantity": _money(p.quantity),
            "unit_rate": _money(p.unit_rate),
            "total": _money(p.total),
            "currency": reads.text_or_none((p.metadata or {}).get("currency")) or currency,
            "classification": p.classification or {},
            "source": p.source,
            "validation_status": p.validation_status,
        }
        for p in matching[offset : offset + limit]
    ]
    page = reads.page_info("boq.positions", offset=offset, returned=len(positions), total=len(matching))
    data["page"] = page
    data["boq"] = {
        "id": str(full.id),
        "name": full.name,
        "status": full.status,
        "position_count": len(full.positions),
        "positions_returned": len(positions),
        "direct_cost_total": _money(full.direct_cost_total),
        "markups_total": _money(full.markups_total),
        "grand_total": _money(full.grand_total),
        "positions": positions,
    }
    label = reads.currency_label(currency)
    return ToolOutcome(
        data=data,
        summary=(
            f"BOQ '{full.name}': {len(full.positions)} positions, grand total {_money(full.grand_total)} {label}."
            + (
                f" The project's estimate is {data['current_boq_count']} current bills, together "
                f"{data['current_grand_total']} {label}."
                if len(current_ids) > 1
                else ""
            )
            + reads.others_note(chosen)
            + reads.page_note(page)
        ),
        project_id=str(project_id),
    )


async def _get_schedule(session: AsyncSession, args: dict[str, Any], principal: McpPrincipal) -> ToolOutcome:
    from app.modules.erp_chat import project_reads as reads
    from app.modules.schedule.models import Activity
    from app.modules.schedule.service import ScheduleService

    project_id = _uuid_arg(args, "project_id")
    schedule_id = _uuid_arg(args, "schedule_id", required=False)
    limit = _int_arg(args, "limit", 500, 1, 2000)
    offset = _int_arg(args, "offset", 0, 0, 1_000_000)
    query = _str_arg(args, "query", 200)
    await require_project(session, project_id, principal)
    try:
        found = await reads.select_schedule(ScheduleService(session), project_id, schedule_id)
    except reads.NotInProjectError as exc:
        raise ToolError("schedule_not_found", str(exc)) from None
    chosen = found.chosen
    others = found.named_others()
    if chosen is None:
        return ToolOutcome(
            data={"project_id": str(project_id), "schedules": others, "schedule": None},
            summary=(
                f"This project has only archived schedules: {reads.names(found.others)}; pass schedule_id to read one."
                if others
                else "This project has no schedule yet."
            ),
            project_id=str(project_id),
        )
    activities = list(
        (
            await session.execute(
                select(Activity)
                .where(Activity.schedule_id == chosen.id)
                .order_by(Activity.sort_order.asc(), Activity.start_date.asc(), Activity.id.asc())
            )
        )
        .scalars()
        .all()
    )

    def row(a: Any) -> dict[str, Any]:
        return {
            "id": str(a.id),
            "code": a.activity_code,
            "name": a.name,
            "wbs_code": a.wbs_code,
            "start_date": a.start_date,
            "end_date": a.end_date,
            "duration_days": a.duration_days,
            "progress_pct": a.progress_pct,
            "status": a.status,
            "total_float": a.total_float,
            "is_critical": reads.critical_flag(a.is_critical, a.total_float),
        }

    # The critical path is what the last CPM run persisted; this tool never recalculates (reads only).
    cpm_calculated = any(a.is_critical or a.total_float is not None for a in activities)
    critical = sorted((a for a in activities if a.is_critical), key=lambda a: a.early_start or a.start_date or "")
    matching = [
        a
        for a in activities
        if not query or query.casefold() in f"{a.activity_code or ''} {a.wbs_code} {a.name}".casefold()
    ]
    shown = matching[offset : offset + limit]
    page = reads.page_info("schedule.activities", offset=offset, returned=len(shown), total=len(matching))
    return ToolOutcome(
        data={
            "project_id": str(project_id),
            "schedules": [{"id": str(chosen.id), "name": chosen.name, "status": chosen.status}, *others],
            "page": page,
            "schedule": {
                "id": str(chosen.id),
                "name": chosen.name,
                "status": chosen.status,
                "start_date": chosen.start_date,
                "end_date": chosen.end_date,
                "data_date": chosen.data_date,
                "activity_count": len(activities),
                "overall_progress_pct": reads.overall_progress((a.progress_pct, a.duration_days) for a in activities),
                "cpm_calculated": cpm_calculated,
                "critical_path": [row(a) for a in critical] if cpm_calculated else None,
                "activities": [row(a) for a in shown],
            },
        },
        summary=(
            f"Schedule '{chosen.name}': {len(activities)} activities, "
            + (
                f"{len(critical)} on the critical path."
                if cpm_calculated
                else "critical path not calculated yet, so which activities are critical is unknown."
            )
            + (f" Other schedules: {reads.names(found.others)}; pass schedule_id to read one." if others else "")
            + reads.page_note(page)
        ),
        project_id=str(project_id),
    )


# Statuses after which an item no longer needs anybody's attention.
_RFI_DONE = frozenset({"closed", "void"})
_SUBMITTAL_DONE = frozenset({"closed", "approved", "approved_as_noted", "rejected", "void"})
_PUNCH_DONE = frozenset({"closed", "verified"})


async def _issue_section(
    session: AsyncSession,
    model: Any,
    project_id: uuid.UUID,
    done: frozenset[str],
    *,
    number_attr: str | None,
    title_attr: str,
    due_attr: str,
    limit: int,
) -> dict[str, Any]:
    counts_rows = (
        await session.execute(
            select(model.status, func.count(model.id)).where(model.project_id == project_id).group_by(model.status)
        )
    ).all()
    by_status = {str(s): int(n) for s, n in counts_rows}
    open_rows = list(
        (
            await session.execute(
                select(model)
                .where(model.project_id == project_id, model.status.notin_(list(done)))
                .order_by(model.created_at.asc())
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    today = datetime.now(UTC).date().isoformat()
    items = []
    overdue = 0
    for r in open_rows:
        due_iso = _iso(getattr(r, due_attr, None)) or None
        # Without a due date there is nothing to be late against.
        is_overdue = due_iso[:10] < today if due_iso else None
        overdue += int(bool(is_overdue))
        items.append(
            {
                "id": str(r.id),
                "number": getattr(r, number_attr, None) if number_attr else None,
                "title": getattr(r, title_attr, ""),
                "status": r.status,
                "priority": getattr(r, "priority", None),
                "due_date": due_iso,
                "overdue": is_overdue,
            }
        )
    return {
        "total": sum(by_status.values()),
        "open": sum(n for s, n in by_status.items() if s not in done),
        "by_status": by_status,
        "open_items": items,
        "overdue_in_list": overdue,
    }


async def _get_site_issues_summary(session: AsyncSession, args: dict[str, Any], principal: McpPrincipal) -> ToolOutcome:
    from app.core.permissions import permission_registry

    project_id = _uuid_arg(args, "project_id")
    limit = _int_arg(args, "limit", 20, 1, 100)
    await require_project(session, project_id, principal)
    data: dict[str, Any] = {"project_id": str(project_id)}
    parts: list[str] = []

    def allowed(permission: str, module: str) -> bool:
        return permission_registry.role_has_permission(principal.role, permission) and module_available(module)

    if allowed("rfi.read", "oe_rfi"):
        from app.modules.rfi.models import RFI

        data["rfis"] = await _issue_section(
            session,
            RFI,
            project_id,
            _RFI_DONE,
            number_attr="rfi_number",
            title_attr="subject",
            due_attr="response_due_date",
            limit=limit,
        )
        parts.append(f"{data['rfis']['open']} open RFIs")
    if allowed("submittals.read", "oe_submittals"):
        from app.modules.submittals.models import Submittal

        data["submittals"] = await _issue_section(
            session,
            Submittal,
            project_id,
            _SUBMITTAL_DONE,
            number_attr="submittal_number",
            title_attr="title",
            due_attr="date_required",
            limit=limit,
        )
        parts.append(f"{data['submittals']['open']} open submittals")
    if allowed("punchlist.read", "oe_punchlist"):
        from app.modules.punchlist.models import PunchItem

        data["punch_items"] = await _issue_section(
            session,
            PunchItem,
            project_id,
            _PUNCH_DONE,
            number_attr=None,
            title_attr="title",
            due_attr="due_date",
            limit=limit,
        )
        parts.append(f"{data['punch_items']['open']} open punch items")
    if not parts:
        raise ToolError("permission_denied", "Your role cannot read RFIs, submittals or punch items.")
    return ToolOutcome(data=data, summary=", ".join(parts), project_id=str(project_id))


async def _list_documents(session: AsyncSession, args: dict[str, Any], principal: McpPrincipal) -> ToolOutcome:
    from app.modules.cde.organisations import document_visible, org_scope
    from app.modules.documents.folder_permissions_service import (
        effective_permissions_for,
        is_project_owner,
        kind_and_path_for_document,
        readable_document_scopes,
        restricted_scopes_for_project,
    )
    from app.modules.documents.service import DocumentService
    from app.modules.erp_chat.project_reads import page_info

    project_id = _uuid_arg(args, "project_id")
    category = _str_arg(args, "category", 50)
    search = _str_arg(args, "query", 200)
    limit = _int_arg(args, "limit", 100, 1, 500)
    offset = _int_arg(args, "offset", 0, 0, 1_000_000)
    await require_project(session, project_id, principal)
    # Same rules as GET /documents/: another organisation's work in progress stays hidden, owners and admins
    # see every folder, members only open or granted ones. The total counts readable documents only.
    filtered = principal.role != "admin" and not await is_project_owner(session, project_id, principal.user_id)
    grants: dict[tuple[str, str | None], str] = {}
    restricted: set[tuple[str, str | None]] = set()
    if filtered:
        grants = await effective_permissions_for(session, project_id=project_id, user_id=principal.user_id)
        restricted = await restricted_scopes_for_project(session, project_id)
    docs, total = await DocumentService(session).list_documents(
        project_id,
        offset=offset,
        limit=limit,
        category=category,
        search=search,
        visible_categories=(
            frozenset(readable_document_scopes(grants=grants, restricted=restricted)) if filtered else None
        ),
        org_visible=document_visible(await org_scope(session, project_id, str(principal.user_id))),
    )
    read = len(docs)
    if filtered:
        visible = []
        for doc in docs:
            kind, path = kind_and_path_for_document(doc.category)
            if (kind, path) in restricted or (kind, None) in restricted:
                if (kind, path) not in grants and (kind, None) not in grants:
                    continue
            visible.append(doc)
        docs = visible
    page = page_info("documents", offset=offset, returned=read, total=total)
    # Folder filtering shortens a page after the cut, so only a page the database left unfilled is the last one.
    page.update(returned=len(docs), next_offset=offset + read if read == limit else None)
    items = [
        {
            "id": str(d.id),
            "name": d.name,
            "description": d.description,
            "category": d.category,
            "discipline": d.discipline,
            "mime_type": d.mime_type,
            "file_size": d.file_size,
            "version": d.version,
            "revision_code": d.revision_code,
            "drawing_number": d.drawing_number,
            "cde_state": d.cde_state,
            "tags": list(d.tags or []),
            "created_at": _iso(d.created_at),
            "updated_at": _iso(d.updated_at),
        }
        for d in docs
    ]
    return ToolOutcome(
        data={"project_id": str(project_id), "documents": items, "returned": len(items), "total": total, "page": page},
        summary=f"{len(items)} of {total} document(s)"
        + (f" matching '{search}'" if search else "")
        + (". More follow: pass page.next_offset as offset." if page["next_offset"] is not None else ""),
        project_id=str(project_id),
    )


# ── Registry ────────────────────────────────────────────────────────────────


def module_available(name: str) -> bool:
    """Whether a module is loaded and enabled (the assistant registry's rule, reused)."""
    from app.modules.erp_chat.actions.registry import module_available as _available

    return _available(name)


def _schema(properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": required, "additionalProperties": False}


READ_TOOLS: tuple[McpTool, ...] = (
    McpTool(
        name="list_projects",
        title="List projects",
        description=(
            "Projects you may open, newest first: id, name, code, status, region, currency, contract value (null "
            "when not entered). Returns a page: pass page.next_offset as offset for more, or query to find one."
        ),
        input_schema=_schema(
            {
                "query": {"type": "string", "description": "Part of the project name or code (optional)."},
                "offset": {"type": "integer", "minimum": 0, "default": 0, "description": "Rows to skip."},
                "limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 50},
            },
            [],
        ),
        kind="read",
        handler=_list_projects,
        permissions=("projects.read",),
        modules=("oe_projects",),
    ),
    McpTool(
        name="get_project_summary",
        title="Project summary",
        description="One project's status, phase, dates, budget and contract value; null where nothing was entered.",
        input_schema=_schema({"project_id": _PROJECT_ID}, ["project_id"]),
        kind="read",
        handler=_chat_handler("get_project_summary", project_scoped=True),
        permissions=("projects.read",),
        modules=("oe_projects",),
    ),
    McpTool(
        name="get_boq",
        title="Bill of quantities",
        description=(
            "Positions and totals of one bill of quantities. 'boqs' lists all bills and marks those that make up "
            "the project's current estimate; without boq_id the newest of these is returned, and "
            "current_grand_total adds them up. Older revisions and archived bills are read by boq_id only. Money "
            "values are decimal strings. Returns a page: pass page.next_offset as offset for more, or query."
        ),
        input_schema=_schema(
            {
                "project_id": _PROJECT_ID,
                "boq_id": {"type": "string", "format": "uuid", "description": "UUID of the bill (optional)."},
                "query": {"type": "string", "description": "Words in the description, or a position number."},
                "offset": {"type": "integer", "minimum": 0, "default": 0, "description": "Rows to skip."},
                "limit": {"type": "integer", "minimum": 1, "maximum": 2000, "default": 500},
            },
            ["project_id"],
        ),
        kind="read",
        handler=_get_boq,
        permissions=("boq.read",),
        modules=("oe_boq",),
    ),
    McpTool(
        name="search_cost_database",
        title="Search cost database",
        description="Search cost items (code, description, unit, rate) by text, optionally within a region.",
        input_schema=_schema(
            {
                "query": {"type": "string", "description": "Words to search for, e.g. 'concrete wall C30/37'."},
                "region": {"type": "string", "description": "Region code of the cost database (optional)."},
            },
            ["query"],
        ),
        kind="read",
        handler=_chat_handler("search_cwicr_database", project_scoped=False),
        permissions=("costs.read",),
        modules=("oe_costs",),
    ),
    McpTool(
        name="get_schedule",
        title="Schedule and critical path",
        description=(
            "Activities of a project schedule, overall progress and the critical path as of the last CPM "
            "calculation (null while none was run). Without schedule_id the newest schedule that is not archived "
            "is returned; 'schedules' names the others. Returns a page: pass page.next_offset as offset for more, "
            "or query."
        ),
        input_schema=_schema(
            {
                "project_id": _PROJECT_ID,
                "schedule_id": {"type": "string", "format": "uuid", "description": "UUID of the schedule (optional)."},
                "query": {"type": "string", "description": "Words in the activity name, or an activity or WBS code."},
                "offset": {"type": "integer", "minimum": 0, "default": 0, "description": "Rows to skip."},
                "limit": {"type": "integer", "minimum": 1, "maximum": 2000, "default": 500},
            },
            ["project_id"],
        ),
        kind="read",
        handler=_get_schedule,
        permissions=("schedule.read",),
        modules=("oe_schedule",),
    ),
    McpTool(
        name="get_validation_results",
        title="Validation results",
        description=(
            "The project's 10 latest stored validation reports: rule set, status, score, error and warning counts, "
            "age in days. No new run is started."
        ),
        input_schema=_schema({"project_id": _PROJECT_ID}, ["project_id"]),
        kind="read",
        handler=_chat_handler("get_validation_results", project_scoped=True),
        permissions=("validation.read",),
        modules=("oe_validation",),
    ),
    McpTool(
        name="get_site_issues_summary",
        title="RFIs, submittals and punch items",
        description=(
            "Counts by status and the oldest open items for RFIs, submittals and punch items of a project, "
            "with due dates and an overdue flag (null when no due date is set). overdue_in_list counts only the "
            "items listed. Sections your role cannot read are left out."
        ),
        input_schema=_schema(
            {
                "project_id": _PROJECT_ID,
                "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20},
            },
            ["project_id"],
        ),
        kind="read",
        handler=_get_site_issues_summary,
        permissions=(),
        modules=(),
    ),
    McpTool(
        name="list_documents",
        title="Documents",
        description=(
            "Document metadata of a project (name, category, discipline, type, size, revision, CDE state). "
            "File contents are not returned. Folder permissions apply. Returns a page: pass page.next_offset as "
            "offset for more."
        ),
        input_schema=_schema(
            {
                "project_id": _PROJECT_ID,
                "category": {"type": "string", "description": "Only this category (optional)."},
                "query": {
                    "type": "string",
                    "description": "Text to look for in name, description, recognised text or sheet title (optional).",
                },
                "offset": {"type": "integer", "minimum": 0, "default": 0, "description": "Rows to skip."},
                "limit": {"type": "integer", "minimum": 1, "maximum": 500, "default": 100},
            },
            ["project_id"],
        ),
        kind="read",
        handler=_list_documents,
        permissions=("documents.read",),
        modules=("oe_documents",),
    ),
    McpTool(
        name="get_risk_register",
        title="Risk register",
        description=(
            "The project's risks with probability, cost and schedule impact, score, status and mitigation (null "
            "when not entered). Returns a page: pass page.next_offset as offset for more."
        ),
        input_schema=_schema(
            {
                "project_id": _PROJECT_ID,
                "offset": {"type": "integer", "minimum": 0, "default": 0, "description": "Rows to skip."},
                "limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 50},
            },
            ["project_id"],
        ),
        kind="read",
        handler=_chat_handler("get_risk_register", project_scoped=True),
        permissions=("risk.read",),
        modules=("oe_risk",),
    ),
)

_PROPOSE_NOTE = (
    " This only creates a proposal: nothing changes until a person reviews it in the app and clicks Apply. "
    "Always give your confidence (0 to 1), a one-line rationale, and the evidence (sources) behind every number."
)


def _propose_handler(tool_name: str, action_type: str) -> Handler:
    async def run(session: AsyncSession, args: dict[str, Any], principal: McpPrincipal) -> ToolOutcome:
        from app.modules.mcp.proposals import agent_propose

        return await agent_propose(session, tool_name, action_type, args, principal)

    return run


def propose_tools() -> list[McpTool]:
    """The assistant's proposal actions whose modules are enabled now, as MCP tools."""
    from app.modules.erp_chat.actions.registry import all_specs

    tools = []
    for spec in all_specs(available_only=True):
        from app.modules.mcp.proposals import with_agent_schema

        schema = with_agent_schema(spec.input_schema(), spec.action_type)
        tools.append(
            McpTool(
                name=spec.tool_name,
                title=spec.title,
                description=spec.tool_description.rstrip() + _PROPOSE_NOTE,
                input_schema=schema,
                kind="propose",
                handler=_propose_handler(spec.tool_name, spec.action_type),
                modules=tuple(spec.modules),
                action_type=spec.action_type,
            )
        )
    return tools


def _skill_handler(tool_name: str) -> Handler:
    """A project-rule tool: same answer as the in-app agents get (see project_skills.tools)."""

    async def run(session: AsyncSession, args: dict[str, Any], principal: McpPrincipal) -> ToolOutcome:
        from app.modules.project_skills.tools import run_skill_tool

        project_id = _uuid_arg(args, "project_id")
        await require_project(session, project_id, principal)
        data = await run_skill_tool(
            session, project_id, tool_name, {k: v for k, v in args.items() if k != "project_id"}
        )
        status_ = str(data.get("status") or "")
        summary = str(data.get("message") or status_)
        if status_ == "invalid_arguments":
            raise ToolError("invalid_arguments", summary)
        return ToolOutcome(data={"project_id": str(project_id), **data}, summary=summary, project_id=str(project_id))

    return run


_SKILL_MODULES = ("oe_project_skills",)
_SKILL_PERMS = ("project_skills.read",)

SKILL_TOOLS: tuple[McpTool, ...] = (
    McpTool(
        name="list_project_rules",
        title="Project rules",
        description=(
            "The project's agreed rules (project skills): naming, status codes, required sheet sets, approval "
            "stages, document control procedure, house style. Pass key for one rule or query to rank by relevance."
        ),
        input_schema=_schema(
            {"project_id": _PROJECT_ID, "key": {"type": "string"}, "query": {"type": "string"}}, ["project_id"]
        ),
        kind="read",
        handler=_skill_handler("list_project_rules"),
        permissions=_SKILL_PERMS,
        modules=_SKILL_MODULES,
    ),
    McpTool(
        name="check_document_name",
        title="Check a document name",
        description="Check a document or container name against the project's naming rule; returns failing fields and a suggestion.",
        input_schema=_schema(
            {"project_id": _PROJECT_ID, "name": {"type": "string"}, "folder_id": {"type": "string"}},
            ["project_id", "name"],
        ),
        kind="read",
        handler=_skill_handler("check_document_name"),
        permissions=_SKILL_PERMS,
        modules=_SKILL_MODULES,
    ),
    McpTool(
        name="check_package_completeness",
        title="Check package completeness",
        description="Whether a package or sheet set holds every required sheet; returns the missing sheet numbers.",
        input_schema=_schema(
            {
                "project_id": _PROJECT_ID,
                "package_id": {"type": "string"},
                "sheet_numbers": {"type": "array", "items": {"type": "string"}},
            },
            ["project_id"],
        ),
        kind="read",
        handler=_skill_handler("check_package_completeness"),
        permissions=_SKILL_PERMS,
        modules=_SKILL_MODULES,
    ),
    McpTool(
        name="find_norm",
        title="Find a norm",
        description="Standards and norms that apply to the project (code, title, clause, edition) matching a query.",
        input_schema=_schema(
            {
                "project_id": _PROJECT_ID,
                "query": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50},
            },
            ["project_id", "query"],
        ),
        kind="read",
        handler=_skill_handler("find_norm"),
        permissions=_SKILL_PERMS,
        modules=_SKILL_MODULES,
    ),
)


def all_tools() -> list[McpTool]:
    """Every tool this build knows, read tools first."""
    from app.modules.mcp.meta_tools import META_TOOLS
    from app.modules.mcp.registry import registered_tools

    return [*META_TOOLS, *READ_TOOLS, *SKILL_TOOLS, *registered_tools(), *propose_tools()]


def tool_is_available(tool: McpTool) -> bool:
    """Whether every module the tool reads or writes is enabled."""
    return all(module_available(m) for m in tool.modules)


def tool_allowed(tool: McpTool, principal: McpPrincipal) -> bool:
    """Whether this caller may see and call ``tool``: scope, role permission and module state."""
    from app.core.permissions import permission_registry

    if tool.kind == "propose" and not principal.may_propose(tool.action_type):
        return False
    if not tool_is_available(tool):
        return False
    return all(permission_registry.role_has_permission(principal.role, p) for p in tool.permissions)


def tools_for(principal: McpPrincipal) -> list[McpTool]:
    """The tools ``tools/list`` shows this caller."""
    return [t for t in all_tools() if tool_allowed(t, principal)]


def find_tool(name: str) -> McpTool | None:
    """A tool by name, whether or not this caller may use it."""
    return next((t for t in all_tools() if t.name == name), None)
