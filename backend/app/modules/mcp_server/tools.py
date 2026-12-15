# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The MCP tool catalogue.

Pure Python, no SDK import: each tool is a :class:`ToolSpec` with a JSON
Schema, the permissions it needs, and an async handler that reads through the
:class:`~app.modules.mcp_server.gateway.Gateway`. ``server.py`` turns the specs
into protocol objects; the tests call the handlers directly.

Output conventions every tool follows:
    * ids are returned as strings, money as decimal strings with a currency
      code next to it, quantities with their unit;
    * lists are pages: ``items``, ``next_cursor`` (pass it back as ``cursor``)
      and ``total`` when the server knows it;
    * long text is cut at 400 characters; ask for a single record for more.
"""

from __future__ import annotations

import asyncio
import base64
import json
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

from app.modules.mcp_server import permissions as perms
from app.modules.mcp_server.gateway import Gateway, McpToolError

Handler = Callable[[Gateway, dict[str, Any]], Awaitable[dict[str, Any]]]

TEXT_LIMIT = 400
DEFAULT_LIMIT = 25
MAX_LIMIT = 100

_UUID = {"type": "string", "format": "uuid", "pattern": "^[0-9a-fA-F-]{36}$"}
_LIMIT = {
    "type": "integer",
    "minimum": 1,
    "maximum": MAX_LIMIT,
    "default": DEFAULT_LIMIT,
    "description": f"Page size, 1-{MAX_LIMIT}.",
}
_CURSOR = {"type": "string", "maxLength": 512, "description": "Opaque cursor from a previous page's next_cursor."}
_CONFIDENCE = {
    "type": "number",
    "minimum": 0,
    "maximum": 1,
    "description": "How sure you are, 0-1. Shown to the reviewer next to the suggestion.",
}


@dataclass(frozen=True)
class ToolSpec:
    """One MCP tool."""

    name: str
    title: str
    description: str
    permissions: tuple[str, ...]
    input_schema: dict[str, Any]
    handler: Handler
    read_only: bool = True
    output_schema: dict[str, Any] = field(default_factory=dict)

    def as_rule_input(self) -> dict[str, Any]:
        """Shape :func:`validators.catalogue_faults` reads."""
        return {
            "name": self.name,
            "description": self.description,
            "permission": self.permissions[-1] if self.permissions else "",
            "input_schema": self.input_schema,
            "read_only": self.read_only,
            "destructive": False,
        }


def _schema(properties: dict[str, Any], required: Iterable[str] = ()) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": list(required), "additionalProperties": False}


def _page_schema(extra: dict[str, Any] | None = None) -> dict[str, Any]:
    props: dict[str, Any] = {
        "items": {"type": "array", "items": {"type": "object"}},
        "next_cursor": {"type": ["string", "null"]},
        "total": {"type": ["integer", "null"]},
    }
    props.update(extra or {})
    return {"type": "object", "properties": props, "required": ["items", "next_cursor"]}


# ── Paging and shaping ──────────────────────────────────────────────────────


def encode_cursor(state: dict[str, Any]) -> str:
    """Opaque, URL-safe cursor."""
    return base64.urlsafe_b64encode(json.dumps(state, separators=(",", ":")).encode()).decode().rstrip("=")


def decode_cursor(cursor: str | None) -> dict[str, Any]:
    """Inverse of :func:`encode_cursor`; a bad cursor is an input error."""
    if not cursor:
        return {}
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        state = json.loads(base64.urlsafe_b64decode(padded.encode()).decode())
    except (ValueError, UnicodeDecodeError) as exc:
        raise McpToolError("mcp_server.invalid_input", detail="cursor") from exc
    if not isinstance(state, dict):
        raise McpToolError("mcp_server.invalid_input", detail="cursor")
    return state


def _offset(args: dict[str, Any]) -> int:
    offset = decode_cursor(args.get("cursor")).get("o", 0)
    if not isinstance(offset, int) or offset < 0:
        raise McpToolError("mcp_server.invalid_input", detail="cursor")
    return offset


def _limit(args: dict[str, Any]) -> int:
    return max(1, min(int(args.get("limit") or DEFAULT_LIMIT), MAX_LIMIT))


def _next(offset: int, count: int, limit: int, total: int | None) -> str | None:
    end = offset + count
    if total is not None:
        return encode_cursor({"o": end}) if end < total else None
    return encode_cursor({"o": end}) if count >= limit else None


def compact(row: dict[str, Any], fields: Iterable[str]) -> dict[str, Any]:
    """Keep ``fields`` that carry a value; cut long text."""
    out: dict[str, Any] = {}
    for name in fields:
        value = row.get(name)
        if value is None or value == "" or value == [] or value == {}:
            continue
        if isinstance(value, str) and len(value) > TEXT_LIMIT:
            value = value[: TEXT_LIMIT - 1] + "…"
        out[name] = value
    return out


def _items(body: Any) -> tuple[list[dict[str, Any]], int | None]:
    if isinstance(body, list):
        return body, None
    if isinstance(body, dict):
        total = body.get("total")
        return list(body.get("items") or []), total if isinstance(total, int) else None
    return [], None


def _page(rows: list[dict[str, Any]], fields: Iterable[str], args: dict[str, Any]) -> dict[str, Any]:
    """Page an in-memory list."""
    offset, limit = _offset(args), _limit(args)
    chunk = rows[offset : offset + limit]
    fields = tuple(fields)
    return {
        "items": [compact(r, fields) for r in chunk],
        "next_cursor": _next(offset, len(chunk), limit, len(rows)),
        "total": len(rows),
    }


async def _remote_page(
    gw: Gateway, path: str, fields: Iterable[str], args: dict[str, Any], **params: Any
) -> dict[str, Any]:
    """Page a REST list that takes offset/limit."""
    offset, limit = _offset(args), _limit(args)
    body = await gw.get(path, offset=offset, limit=limit, **params)
    rows, total = _items(body)
    fields = tuple(fields)
    return {
        "items": [compact(r, fields) for r in rows],
        "next_cursor": _next(offset, len(rows), limit, total),
        "total": total,
    }


def _contains(row: dict[str, Any], needle: str, keys: Iterable[str]) -> bool:
    needle = needle.casefold()
    return any(needle in str(row.get(k) or "").casefold() for k in keys)


# ── Field sets ──────────────────────────────────────────────────────────────

PROJECT_FIELDS = (
    "id",
    "name",
    "project_code",
    "status",
    "phase",
    "project_type",
    "country_code",
    "region",
    "currency",
    "classification_standard",
    "locale",
    "planned_start_date",
    "planned_end_date",
    "contract_value",
    "budget_estimate",
    "updated_at",
)
BOQ_FIELDS = (
    "id",
    "name",
    "status",
    "estimate_type",
    "is_locked",
    "position_count",
    "direct_cost_total",
    "markups_total",
    "tax_amount",
    "grand_total",
    "base_date",
    "updated_at",
)
POSITION_FIELDS = (
    "id",
    "parent_id",
    "ordinal",
    "description",
    "unit",
    "quantity",
    "unit_rate",
    "total",
    "classification",
    "source",
    "confidence",
    "validation_status",
    "cost_item_id",
    "reference_code",
)
COST_FIELDS = (
    "id",
    "code",
    "description",
    "unit",
    "rate",
    "currency",
    "region",
    "source",
    "classification",
    "price_as_of",
)
SCHEDULE_FIELDS = ("id", "name", "schedule_type", "status", "start_date", "end_date", "data_date")
ACTIVITY_FIELDS = (
    "id",
    "parent_id",
    "wbs_code",
    "activity_code",
    "name",
    "activity_type",
    "status",
    "start_date",
    "end_date",
    "duration_days",
    "progress_pct",
    "is_critical",
    "total_float",
    "assignee_text",
)
DOCUMENT_FIELDS = (
    "id",
    "name",
    "category",
    "discipline",
    "drawing_number",
    "revision_code",
    "cde_state",
    "suitability_code",
    "mime_type",
    "file_size",
    "version",
    "tags",
    "updated_at",
)
REPORT_FIELDS = (
    "id",
    "target_type",
    "target_id",
    "rule_set",
    "status",
    "score",
    "total_rules",
    "passed_count",
    "warning_count",
    "error_count",
    "created_at",
)
RESULT_FIELDS = ("rule_id", "status", "severity", "message", "element_ref", "element_id", "suggestion")
CHANGE_ORDER_FIELDS = (
    "id",
    "code",
    "title",
    "status",
    "reason_category",
    "variation_type",
    "cost_impact",
    "currency",
    "schedule_impact_days",
    "ball_in_court",
    "response_due_date",
    "submitted_at",
    "approved_at",
)
RFI_FIELDS = (
    "id",
    "rfi_number",
    "subject",
    "status",
    "priority",
    "discipline",
    "ball_in_court",
    "response_due_date",
    "is_overdue",
    "days_open",
    "cost_impact",
    "schedule_impact",
)
DRAFT_FIELDS = ("id", "kind", "status", "title", "confidence", "rationale", "result_id", "created_at")

# ── Handlers: projects ──────────────────────────────────────────────────────


async def _project(gw: Gateway, project_id: str) -> dict[str, Any]:
    return await gw.get(f"/api/v1/projects/{project_id}")


async def list_projects(gw: Gateway, args: dict[str, Any]) -> dict[str, Any]:
    body = await gw.get("/api/v1/projects/", offset=0, limit=500, status=args.get("status"))
    rows, _ = _items(body)
    query = (args.get("query") or "").strip()
    if query:
        rows = [r for r in rows if _contains(r, query, ("name", "project_code", "description", "address"))]
    return _page(rows, PROJECT_FIELDS, args)


async def _section(coro: Awaitable[Any]) -> Any:
    try:
        return await coro
    except McpToolError as exc:
        return {"unavailable": exc.key.rsplit(".", 1)[-1]}


async def get_project_summary(gw: Gateway, args: dict[str, Any]) -> dict[str, Any]:
    pid = args["project_id"]
    project = await _project(gw, pid)
    boqs, schedules, orders, reports, rfis = await asyncio.gather(
        _section(gw.get("/api/v1/boq/boqs/", project_id=pid, offset=0, limit=50)),
        _section(gw.get("/api/v1/schedule/schedules/", project_id=pid, offset=0, limit=20)),
        _section(gw.get("/api/v1/changeorders/summary/", project_id=pid)),
        _section(gw.get("/api/v1/validation/reports/", project_id=pid, limit=1)),
        _section(gw.get("/api/v1/rfi/", project_id=pid, offset=0, limit=1, status_filter="open")),
    )

    def rows_or(section: Any, fields: tuple[str, ...]) -> Any:
        if isinstance(section, dict) and "unavailable" in section:
            return section
        rows, total = _items(section)
        return {"items": [compact(r, fields) for r in rows], "total": total if total is not None else len(rows)}

    rfi_section: Any = rfis
    if not (isinstance(rfis, dict) and "unavailable" in rfis):
        rfi_section = {"open": _items(rfis)[1]}
    co_section: Any = orders
    if isinstance(orders, dict) and "unavailable" not in orders:
        co_section = compact(
            orders,
            (
                "total_orders",
                "by_status",
                "total_approved_amount",
                "total_cost_impact",
                "total_schedule_impact_days",
                "currency",
            ),
        )
    return {
        "project": compact(project, (*PROJECT_FIELDS, "description", "address")),
        "boqs": rows_or(boqs, BOQ_FIELDS),
        "schedules": rows_or(schedules, SCHEDULE_FIELDS),
        "change_orders": co_section,
        "latest_validation": rows_or(reports, REPORT_FIELDS),
        "rfis": rfi_section,
    }


# ── Handlers: estimating ───────────────────────────────────────────────────


async def list_boqs(gw: Gateway, args: dict[str, Any]) -> dict[str, Any]:
    return await _remote_page(gw, "/api/v1/boq/boqs/", BOQ_FIELDS, args, project_id=args["project_id"])


async def get_boq_positions(gw: Gateway, args: dict[str, Any]) -> dict[str, Any]:
    boq = await gw.get(f"/api/v1/boq/boqs/{args['boq_id']}")
    rows = list(boq.get("positions") or [])
    query = (args.get("query") or "").strip()
    if query:
        rows = [r for r in rows if _contains(r, query, ("description", "ordinal", "reference_code"))]
    if args.get("unit"):
        unit = str(args["unit"]).casefold()
        rows = [r for r in rows if str(r.get("unit") or "").casefold() == unit]
    if args.get("ordinal_prefix"):
        rows = [r for r in rows if str(r.get("ordinal") or "").startswith(str(args["ordinal_prefix"]))]
    if args.get("unpriced_only"):
        rows = [r for r in rows if _is_zero(r.get("unit_rate"))]
    page = _page(rows, POSITION_FIELDS, args)
    currency = ""
    try:
        currency = (await _project(gw, str(boq.get("project_id")))).get("currency") or ""
    except McpToolError:
        currency = ""
    page["boq"] = compact(
        {**boq, "currency": currency},
        ("id", "project_id", "name", "status", "currency", "direct_cost_total", "grand_total", "position_count"),
    )
    return page


def _is_zero(value: Any) -> bool:
    try:
        return Decimal(str(value or "0")) == 0
    except InvalidOperation:
        return False


async def search_cost_database(gw: Gateway, args: dict[str, Any]) -> dict[str, Any]:
    state = decode_cursor(args.get("cursor"))
    limit = _limit(args)
    body = await gw.get(
        "/api/v1/costs/",
        q=args.get("query"),
        region=args.get("region"),
        unit=args.get("unit"),
        category=args.get("category"),
        limit=limit,
        cursor=state.get("c"),
        lite="true",
    )
    rows, total = _items(body)
    nxt = body.get("next_cursor") if isinstance(body, dict) else None
    return {
        "items": [compact(r, COST_FIELDS) for r in rows],
        "next_cursor": encode_cursor({"c": nxt}) if nxt else None,
        "total": total,
    }


# ── Handlers: schedule, documents, validation, change, money ───────────────


async def list_schedules(gw: Gateway, args: dict[str, Any]) -> dict[str, Any]:
    return await _remote_page(gw, "/api/v1/schedule/schedules/", SCHEDULE_FIELDS, args, project_id=args["project_id"])


async def list_schedule_activities(gw: Gateway, args: dict[str, Any]) -> dict[str, Any]:
    path = f"/api/v1/schedule/schedules/{args['schedule_id']}/activities/"
    if not args.get("query") and not args.get("critical_only"):
        return await _remote_page(gw, path, ACTIVITY_FIELDS, args)
    body = await gw.get(path, offset=0, limit=5000)
    rows, _ = _items(body)
    if args.get("query"):
        rows = [r for r in rows if _contains(r, args["query"], ("name", "wbs_code", "activity_code", "description"))]
    if args.get("critical_only"):
        rows = [r for r in rows if r.get("is_critical")]
    return _page(rows, ACTIVITY_FIELDS, args)


async def list_documents(gw: Gateway, args: dict[str, Any]) -> dict[str, Any]:
    return await _remote_page(
        gw,
        "/api/v1/documents/",
        DOCUMENT_FIELDS,
        args,
        project_id=args["project_id"],
        search=args.get("query"),
        category=args.get("category"),
    )


async def get_validation_results(gw: Gateway, args: dict[str, Any]) -> dict[str, Any]:
    if args.get("report_id"):
        report = await gw.get(f"/api/v1/validation/reports/{args['report_id']}")
        results = list(report.get("results") or [])
        if args.get("only_problems", True):
            results = [r for r in results if str(r.get("status", "")).lower() not in {"pass", "passed", "ok"}]
        page = _page(results, RESULT_FIELDS, args)
        page["report"] = compact(report, REPORT_FIELDS)
        return page
    offset, limit = _offset(args), _limit(args)
    body = await gw.get(
        "/api/v1/validation/reports/",
        project_id=args["project_id"],
        target_type=args.get("target_type"),
        limit=min(offset + limit, 200),
    )
    rows, _ = _items(body)
    chunk = rows[offset : offset + limit]
    more = len(rows) == min(offset + limit, 200) and offset + limit < 200
    return {
        "items": [compact(r, REPORT_FIELDS) for r in chunk],
        "next_cursor": encode_cursor({"o": offset + limit}) if more else None,
        "total": None,
    }


async def list_change_orders(gw: Gateway, args: dict[str, Any]) -> dict[str, Any]:
    page = await _remote_page(
        gw,
        "/api/v1/changeorders/",
        CHANGE_ORDER_FIELDS,
        args,
        project_id=args["project_id"],
        status_filter=args.get("status"),
    )
    if not args.get("cursor"):
        summary = await _section(gw.get("/api/v1/changeorders/summary/", project_id=args["project_id"]))
        if isinstance(summary, dict) and "unavailable" not in summary:
            page["summary"] = compact(
                summary, ("total_orders", "by_status", "total_approved_amount", "total_cost_impact", "currency")
            )
    return page


async def get_invoices_summary(gw: Gateway, args: dict[str, Any]) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    offset = 0
    while offset < 2000:
        body = await gw.get(
            "/api/v1/finance/",
            project_id=args["project_id"],
            direction=args.get("direction"),
            status=args.get("status"),
            offset=offset,
            limit=500,
        )
        chunk, total = _items(body)
        rows.extend(chunk)
        offset += len(chunk)
        if not chunk or (total is not None and offset >= total):
            break
    groups: dict[tuple[str, str, str], dict[str, Any]] = {}
    for row in rows:
        key = (str(row.get("invoice_direction", "")), str(row.get("status", "")), str(row.get("currency_code", "")))
        g = groups.setdefault(key, {"count": 0, "net": Decimal(0), "tax": Decimal(0), "gross": Decimal(0)})
        g["count"] += 1
        for name, src in (("net", "amount_subtotal"), ("tax", "tax_amount"), ("gross", "amount_total")):
            try:
                g[name] += Decimal(str(row.get(src) or "0"))
            except InvalidOperation:
                continue
    totals = [
        {
            "direction": d,
            "status": s,
            "currency": c,
            "count": g["count"],
            "net": format(g["net"], "f"),
            "tax": format(g["tax"], "f"),
            "gross": format(g["gross"], "f"),
        }
        for (d, s, c), g in sorted(groups.items())
    ]
    recent = sorted(rows, key=lambda r: str(r.get("invoice_date") or ""), reverse=True)[:10]
    return {
        "invoice_count": len(rows),
        "truncated": offset >= 2000,
        "totals": totals,
        "recent": [
            compact(
                r,
                (
                    "id",
                    "invoice_number",
                    "invoice_direction",
                    "status",
                    "invoice_date",
                    "due_date",
                    "counterparty_name",
                    "amount_total",
                    "currency_code",
                ),
            )
            for r in recent
        ],
    }


async def list_rfis(gw: Gateway, args: dict[str, Any]) -> dict[str, Any]:
    return await _remote_page(
        gw,
        "/api/v1/rfi/",
        RFI_FIELDS,
        args,
        project_id=args["project_id"],
        status_filter=args.get("status"),
        search=args.get("query"),
    )


# ── Handlers: drafts (AI suggests, a person confirms) ──────────────────────


async def _store_draft(gw: Gateway, *, project_id: str, kind: str, title: str, payload: dict, args: dict) -> dict:
    from app.modules.mcp_server.service import DraftService

    draft = await DraftService.create_with_new_session(
        project_id=project_id,
        kind=kind,
        title=title,
        payload=payload,
        confidence=args.get("confidence"),
        rationale=str(args.get("rationale") or ""),
        created_by=gw.principal.user_id,
        client_name=gw.principal.client_name,
    )
    return {
        "draft": draft,
        "status": "pending",
        "next_step": "A person reviews this draft in the app (MCP Server page) and accepts or rejects it.",
    }


async def suggest_boq_position(gw: Gateway, args: dict[str, Any]) -> dict[str, Any]:
    boq = await gw.get(f"/api/v1/boq/boqs/{args['boq_id']}")
    if boq.get("is_locked"):
        raise McpToolError("mcp_server.boq_locked")
    payload = {
        k: args[k]
        for k in ("boq_id", "ordinal", "description", "unit", "quantity", "unit_rate", "classification", "parent_id")
        if args.get(k) not in (None, "")
    }
    for k in ("quantity", "unit_rate"):
        if k in payload:
            payload[k] = str(payload[k])
    if args.get("cost_item_code"):
        payload["cost_item_code"] = args["cost_item_code"]
    return await _store_draft(
        gw,
        project_id=str(boq.get("project_id")),
        kind="boq_position",
        title=f"{args['ordinal']} {args['description']}"[:500],
        payload=payload,
        args=args,
    )


async def draft_rfi(gw: Gateway, args: dict[str, Any]) -> dict[str, Any]:
    await _project(gw, args["project_id"])
    payload = {k: args[k] for k in ("subject", "question", "priority", "discipline") if args.get(k)}
    return await _store_draft(
        gw, project_id=args["project_id"], kind="rfi", title=args["subject"][:500], payload=payload, args=args
    )


async def draft_note(gw: Gateway, args: dict[str, Any]) -> dict[str, Any]:
    await _project(gw, args["project_id"])
    title = (args.get("title") or args["body"].split("\n", 1)[0])[:200]
    return await _store_draft(
        gw,
        project_id=args["project_id"],
        kind="note",
        title=title,
        payload={"title": title, "body": args["body"]},
        args=args,
    )


async def list_drafts(gw: Gateway, args: dict[str, Any]) -> dict[str, Any]:
    await _project(gw, args["project_id"])
    from app.modules.mcp_server.service import DraftService

    offset, limit = _offset(args), _limit(args)
    rows, total = await DraftService.list_with_new_session(
        project_id=args["project_id"], status=args.get("status"), offset=offset, limit=limit
    )
    return {
        "items": [compact(r, DRAFT_FIELDS) for r in rows],
        "next_cursor": _next(offset, len(rows), limit, total),
        "total": total,
    }


# ── Catalogue ───────────────────────────────────────────────────────────────

_P = {"project_id": {**_UUID, "description": "Project id from list_projects."}}
_PAGE = {"limit": _LIMIT, "cursor": _CURSOR}
_READ = (perms.USE,)
_WRITE = (perms.USE, perms.DRAFT)

TOOLS: tuple[ToolSpec, ...] = (
    ToolSpec(
        name="list_projects",
        title="List projects",
        description=(
            "Projects the signed-in user can open, newest first. Filter by text (name, code, address) or "
            "status. Returns id, name, code, status, country, currency, classification standard. Start here "
            "to get a project_id for the other tools."
        ),
        permissions=(*_READ, "projects.read"),
        input_schema=_schema(
            {
                "query": {"type": "string", "maxLength": 200, "description": "Text to match in name, code or address."},
                "status": {"type": "string", "maxLength": 40, "description": "Project status, e.g. active."},
                **_PAGE,
            }
        ),
        handler=list_projects,
        output_schema=_page_schema(),
    ),
    ToolSpec(
        name="get_project_summary",
        title="Project summary",
        description=(
            "One-call overview of a project: key facts, its bills of quantities with totals, schedules, "
            "change order totals, latest validation report and the number of open RFIs. Sections the user "
            "may not read are marked unavailable instead of failing the call."
        ),
        permissions=(*_READ, "projects.read"),
        input_schema=_schema(_P, ["project_id"]),
        handler=get_project_summary,
        output_schema={"type": "object", "required": ["project"]},
    ),
    ToolSpec(
        name="list_boqs",
        title="List bills of quantities",
        description=(
            "Bills of quantities (estimates) of a project with position count, direct cost, markups, tax and "
            "grand total. Money values are decimal strings in the project currency."
        ),
        permissions=(*_READ, "boq.read"),
        input_schema=_schema({**_P, **_PAGE}, ["project_id"]),
        handler=list_boqs,
        output_schema=_page_schema(),
    ),
    ToolSpec(
        name="get_boq_positions",
        title="BOQ positions",
        description=(
            "Positions (line items) of one bill of quantities in order: ordinal, description, unit, quantity, "
            "unit rate, total, classification and source. Filter by text, unit, ordinal prefix, or "
            "unpriced_only=true to find lines without a rate. The boq block gives the currency."
        ),
        permissions=(*_READ, "boq.read"),
        input_schema=_schema(
            {
                "boq_id": {**_UUID, "description": "BOQ id from list_boqs."},
                "query": {"type": "string", "maxLength": 200, "description": "Text in description or ordinal."},
                "unit": {"type": "string", "maxLength": 20, "description": "Exact unit, e.g. m3."},
                "ordinal_prefix": {"type": "string", "maxLength": 50, "description": "e.g. 02. for section 02."},
                "unpriced_only": {"type": "boolean", "description": "true returns only lines with a zero rate."},
                **_PAGE,
            },
            ["boq_id"],
        ),
        handler=get_boq_positions,
        output_schema=_page_schema({"boq": {"type": "object"}}),
    ),
    ToolSpec(
        name="search_cost_database",
        title="Search cost database",
        description=(
            "Search the cost database (CWICR and loaded catalogues) by text, region, unit or category. "
            "Returns code, description, unit, rate with currency, region and source, to price or check a "
            "BOQ line. Use region (e.g. DE_BERLIN) to stay in one market."
        ),
        permissions=(*_READ, "costs.read"),
        input_schema=_schema(
            {
                "query": {"type": "string", "maxLength": 200, "description": "Words describing the work item."},
                "region": {"type": "string", "maxLength": 40, "description": "Region code, e.g. DE_BERLIN."},
                "unit": {"type": "string", "maxLength": 20},
                "category": {"type": "string", "maxLength": 100},
                **_PAGE,
            }
        ),
        handler=search_cost_database,
        output_schema=_page_schema(),
    ),
    ToolSpec(
        name="list_schedules",
        title="List schedules",
        description="Schedules (programmes) of a project with type, status, start, end and data date.",
        permissions=(*_READ, "schedule.read"),
        input_schema=_schema({**_P, **_PAGE}, ["project_id"]),
        handler=list_schedules,
        output_schema=_page_schema(),
    ),
    ToolSpec(
        name="list_schedule_activities",
        title="Schedule activities",
        description=(
            "Activities (tasks) of one schedule in order: WBS code, name, dates, duration in days, progress "
            "percent, float and critical flag. Filter by text or critical_only."
        ),
        permissions=(*_READ, "schedule.read"),
        input_schema=_schema(
            {
                "schedule_id": {**_UUID, "description": "Schedule id from list_schedules."},
                "query": {"type": "string", "maxLength": 200},
                "critical_only": {"type": "boolean"},
                **_PAGE,
            },
            ["schedule_id"],
        ),
        handler=list_schedule_activities,
        output_schema=_page_schema(),
    ),
    ToolSpec(
        name="list_documents",
        title="List documents",
        description=(
            "Documents of a project with metadata only (name, category, discipline, drawing number, revision, "
            "CDE state, size). Folder permissions apply: restricted folders are left out."
        ),
        permissions=(*_READ, "documents.read"),
        input_schema=_schema(
            {
                **_P,
                "query": {"type": "string", "maxLength": 200, "description": "Text in the document name."},
                "category": {"type": "string", "maxLength": 100},
                **_PAGE,
            },
            ["project_id"],
        ),
        handler=list_documents,
        output_schema=_page_schema(),
    ),
    ToolSpec(
        name="get_validation_results",
        title="Validation results",
        description=(
            "Validation reports of a project (rule set, status, score, error and warning counts), or with "
            "report_id the individual rule results of one report. By default only failed and warning results "
            "are listed."
        ),
        permissions=(*_READ, "validation.read"),
        input_schema=_schema(
            {
                **_P,
                "report_id": {**_UUID, "description": "Give this to list one report's rule results."},
                "target_type": {"type": "string", "maxLength": 40, "description": "e.g. boq."},
                "only_problems": {"type": "boolean", "default": True},
                **_PAGE,
            },
            ["project_id"],
        ),
        handler=get_validation_results,
        output_schema=_page_schema({"report": {"type": "object"}}),
    ),
    ToolSpec(
        name="list_change_orders",
        title="Change orders",
        description=(
            "Change orders of a project with code, title, status, cost impact with currency and schedule "
            "impact in days. The first page also carries a summary by status and the approved total."
        ),
        permissions=(*_READ, "changeorders.read"),
        input_schema=_schema(
            {**_P, "status": {"type": "string", "maxLength": 40, "description": "e.g. draft, approved."}, **_PAGE},
            ["project_id"],
        ),
        handler=list_change_orders,
        output_schema=_page_schema({"summary": {"type": "object"}}),
    ),
    ToolSpec(
        name="get_invoices_summary",
        title="Invoices summary",
        description=(
            "Invoice totals of a project grouped by direction (payable or receivable), status and currency: "
            "count, net, tax and gross as decimal strings, plus the ten most recent invoices. Amounts in "
            "different currencies are never added together."
        ),
        permissions=(*_READ, "finance.read"),
        input_schema=_schema(
            {
                **_P,
                "direction": {"type": "string", "maxLength": 20, "description": "payable or receivable."},
                "status": {"type": "string", "maxLength": 40},
            },
            ["project_id"],
        ),
        handler=get_invoices_summary,
        output_schema={"type": "object", "required": ["invoice_count", "totals"]},
    ),
    ToolSpec(
        name="list_rfis",
        title="Requests for information",
        description=(
            "RFIs of a project with number, subject, status, priority, ball in court, due date and whether it "
            "is overdue. Filter by status or text."
        ),
        permissions=(*_READ, "rfi.read"),
        input_schema=_schema(
            {
                **_P,
                "status": {"type": "string", "maxLength": 20, "description": "draft, open, answered, closed."},
                "query": {"type": "string", "maxLength": 200},
                **_PAGE,
            },
            ["project_id"],
        ),
        handler=list_rfis,
        output_schema=_page_schema(),
    ),
    ToolSpec(
        name="list_drafts",
        title="AI drafts",
        description=(
            "Suggestions left through this server for a project and their review state (pending, accepted, "
            "rejected), so an agent does not suggest the same thing twice."
        ),
        permissions=(*_READ, "projects.read"),
        input_schema=_schema(
            {
                **_P,
                "status": {"type": "string", "enum": ["pending", "accepted", "rejected"]},
                **_PAGE,
            },
            ["project_id"],
        ),
        handler=list_drafts,
        output_schema=_page_schema(),
    ),
    ToolSpec(
        name="suggest_boq_position",
        title="Suggest a BOQ position (draft)",
        description=(
            "Leave a DRAFT line for a bill of quantities. Nothing is added to the bill: a person sees the "
            "draft with your confidence and rationale and accepts or rejects it. Give the ordinal, "
            "description, unit, quantity and, if known, unit rate and the cost database code it came from."
        ),
        permissions=(*_WRITE, "boq.create"),
        input_schema=_schema(
            {
                "boq_id": _UUID,
                "ordinal": {"type": "string", "minLength": 1, "maxLength": 50},
                "description": {"type": "string", "minLength": 1, "maxLength": 5000},
                "unit": {"type": "string", "minLength": 1, "maxLength": 20},
                "quantity": {"type": "number", "minimum": 0},
                "unit_rate": {"type": "number", "minimum": 0},
                "parent_id": _UUID,
                "classification": {"type": "object", "description": 'e.g. {"din276": "330"}.'},
                "cost_item_code": {"type": "string", "maxLength": 100},
                "confidence": _CONFIDENCE,
                "rationale": {"type": "string", "maxLength": 2000, "description": "Why, and from what source."},
            },
            ["boq_id", "ordinal", "description", "unit", "quantity", "confidence"],
        ),
        handler=suggest_boq_position,
        read_only=False,
        output_schema={"type": "object", "required": ["draft", "status"]},
    ),
    ToolSpec(
        name="draft_rfi",
        title="Draft an RFI",
        description=(
            "Leave a DRAFT request for information on a project. It is not sent to anyone: a person reviews it "
            "and, on accept, it becomes an RFI in draft status that they send themselves."
        ),
        permissions=(*_WRITE, "rfi.create"),
        input_schema=_schema(
            {
                **_P,
                "subject": {"type": "string", "minLength": 1, "maxLength": 500},
                "question": {"type": "string", "minLength": 1, "maxLength": 10000},
                "priority": {"type": "string", "enum": ["low", "normal", "high", "critical"]},
                "discipline": {"type": "string", "maxLength": 50},
                "confidence": _CONFIDENCE,
                "rationale": {"type": "string", "maxLength": 2000},
            },
            ["project_id", "subject", "question", "confidence"],
        ),
        handler=draft_rfi,
        read_only=False,
        output_schema={"type": "object", "required": ["draft", "status"]},
    ),
    ToolSpec(
        name="draft_note",
        title="Draft a note",
        description=(
            "Leave a DRAFT note on a project, for example findings of an estimate check. It stays in the "
            "review list until a person accepts or rejects it."
        ),
        permissions=(*_WRITE, "projects.read"),
        input_schema=_schema(
            {
                **_P,
                "title": {"type": "string", "maxLength": 200},
                "body": {"type": "string", "minLength": 1, "maxLength": 20000},
                "confidence": _CONFIDENCE,
                "rationale": {"type": "string", "maxLength": 2000},
            },
            ["project_id", "body", "confidence"],
        ),
        handler=draft_note,
        read_only=False,
        output_schema={"type": "object", "required": ["draft", "status"]},
    ),
)

TOOLS_BY_NAME: dict[str, ToolSpec] = {t.name: t for t in TOOLS}


def tool_card() -> list[dict[str, Any]]:
    """Name, title and one-line purpose of every tool, for the server card."""
    return [
        {"name": t.name, "title": t.title, "read_only": t.read_only, "description": t.description.split(". ")[0] + "."}
        for t in TOOLS
    ]


#: Seconds a whole tool call may take (several REST calls, each bounded by the gateway).
TOOL_TIMEOUT_SECONDS = 45.0


async def run_tool(spec: ToolSpec, gateway: Gateway, arguments: dict[str, Any]) -> dict[str, Any]:
    """Permission check, then the handler under the overall timeout."""
    from app.modules.mcp_server.auth import allowed

    missing = allowed(gateway.principal, spec.permissions)
    if missing is not None:
        raise McpToolError("mcp_server.permission_denied", detail=missing)
    try:
        return await asyncio.wait_for(spec.handler(gateway, dict(arguments)), timeout=TOOL_TIMEOUT_SECONDS)
    except TimeoutError as exc:
        raise McpToolError("mcp_server.timeout", seconds=int(TOOL_TIMEOUT_SECONDS)) from exc
