# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Read tools for change orders, invoices and RFIs of one project."""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.mcp.auth import McpPrincipal
from app.modules.mcp.registry import register_read_tool
from app.modules.mcp.tools import (
    _PROJECT_ID,
    McpTool,
    ToolOutcome,
    _int_arg,
    _money,
    _schema,
    _str_arg,
    _uuid_arg,
    require_project,
)

_PAGE = {
    "limit": {"type": "integer", "minimum": 1, "maximum": 100},
    "offset": {"type": "integer", "minimum": 0},
}


def _page_args(args: dict[str, Any]) -> tuple[int, int]:
    return _int_arg(args, "limit", 25, 1, 100), _int_arg(args, "offset", 0, 0, 100_000)


async def _list_change_orders(session: AsyncSession, args: dict[str, Any], principal: McpPrincipal) -> ToolOutcome:
    from app.modules.changeorders.models import ChangeOrder

    project_id = _uuid_arg(args, "project_id")
    await require_project(session, project_id, principal)
    limit, offset = _page_args(args)
    status = _str_arg(args, "status", 50)
    where = [ChangeOrder.project_id == project_id]
    if status:
        where.append(ChangeOrder.status == status)
    total = int(await session.scalar(select(func.count(ChangeOrder.id)).where(*where)) or 0)
    rows = (
        await session.scalars(select(ChangeOrder).where(*where).order_by(ChangeOrder.code).offset(offset).limit(limit))
    ).all()
    # Totals per status and currency; amounts in different currencies are never added.
    sums = (
        await session.execute(
            select(
                ChangeOrder.status, ChangeOrder.currency, func.count(ChangeOrder.id), func.sum(ChangeOrder.cost_impact)
            )
            .where(ChangeOrder.project_id == project_id)
            .group_by(ChangeOrder.status, ChangeOrder.currency)
        )
    ).all()
    items = [
        {
            "id": str(c.id),
            "code": c.code,
            "title": c.title,
            "status": c.status,
            "cost_impact": _money(c.cost_impact),
            "approved_amount": _money(c.approved_amount),
            "currency": c.currency,
            "schedule_impact_days": c.schedule_impact_days,
        }
        for c in rows
    ]
    data = {
        "project_id": str(project_id),
        "total": total,
        "offset": offset,
        "items": items,
        "by_status": [
            {"status": s, "currency": cur, "count": int(n), "cost_impact": _money(v or 0)} for s, cur, n, v in sums
        ],
    }
    return ToolOutcome(data=data, summary=f"{total} change order(s).", project_id=str(project_id))


async def _get_invoices_summary(session: AsyncSession, args: dict[str, Any], principal: McpPrincipal) -> ToolOutcome:
    from app.modules.finance.models import Invoice

    project_id = _uuid_arg(args, "project_id")
    await require_project(session, project_id, principal)
    where = [Invoice.project_id == project_id]
    direction = _str_arg(args, "direction", 20)
    status = _str_arg(args, "status", 50)
    if direction:
        where.append(Invoice.invoice_direction == direction)
    if status:
        where.append(Invoice.status == status)
    groups = (
        await session.execute(
            select(
                Invoice.invoice_direction,
                Invoice.status,
                Invoice.currency_code,
                func.count(Invoice.id),
                func.sum(Invoice.amount_subtotal),
                func.sum(Invoice.tax_amount),
                func.sum(Invoice.amount_total),
            )
            .where(*where)
            .group_by(Invoice.invoice_direction, Invoice.status, Invoice.currency_code)
            .order_by(Invoice.invoice_direction, Invoice.status, Invoice.currency_code)
        )
    ).all()
    recent = (
        await session.scalars(select(Invoice).where(*where).order_by(Invoice.invoice_date.desc()).limit(10))
    ).all()
    totals = [
        {
            "direction": d,
            "status": s,
            "currency": c,
            "count": int(n),
            "net": _money(net or 0),
            "tax": _money(tax or 0),
            "gross": _money(gross or 0),
        }
        for d, s, c, n, net, tax, gross in groups
    ]
    count = sum(t["count"] for t in totals)
    data = {
        "project_id": str(project_id),
        "invoice_count": count,
        "totals": totals,
        "recent": [
            {
                "id": str(i.id),
                "invoice_number": i.invoice_number,
                "direction": i.invoice_direction,
                "status": i.status,
                "invoice_date": i.invoice_date,
                "due_date": i.due_date,
                "amount_total": _money(i.amount_total),
                "currency": i.currency_code,
            }
            for i in recent
        ],
    }
    return ToolOutcome(data=data, summary=f"{count} invoice(s).", project_id=str(project_id))


async def _list_rfis(session: AsyncSession, args: dict[str, Any], principal: McpPrincipal) -> ToolOutcome:
    from app.modules.rfi.models import RFI

    project_id = _uuid_arg(args, "project_id")
    await require_project(session, project_id, principal)
    limit, offset = _page_args(args)
    where = [RFI.project_id == project_id]
    status = _str_arg(args, "status", 50)
    query = _str_arg(args, "query", 200)
    if status:
        where.append(RFI.status == status)
    if query:
        like = f"%{query.lower()}%"
        where.append(
            or_(func.lower(RFI.subject).like(like), func.lower(RFI.question).like(like), RFI.rfi_number == query)
        )
    total = int(await session.scalar(select(func.count(RFI.id)).where(*where)) or 0)
    rows = (await session.scalars(select(RFI).where(*where).order_by(RFI.rfi_number).offset(offset).limit(limit))).all()
    items = [
        {
            "id": str(r.id),
            "number": r.rfi_number,
            "subject": r.subject,
            "status": r.status,
            "priority": r.priority,
            "discipline": r.discipline,
            "ball_in_court": str(r.ball_in_court) if r.ball_in_court else None,
            "response_due_date": r.response_due_date,
            "answered": bool(r.official_response),
        }
        for r in rows
    ]
    data = {"project_id": str(project_id), "total": total, "offset": offset, "items": items}
    return ToolOutcome(data=data, summary=f"{total} RFI(s).", project_id=str(project_id))


register_read_tool(
    McpTool(
        name="list_change_orders",
        title="Change orders",
        description=(
            "Change orders of a project: code, title, status, cost impact with currency, schedule impact in days. "
            "Also totals by status and currency (currencies are never added together). Filter by status."
        ),
        input_schema=_schema({"project_id": _PROJECT_ID, "status": {"type": "string"}, **_PAGE}, ["project_id"]),
        kind="read",
        handler=_list_change_orders,
        permissions=("changeorders.read",),
        modules=("oe_changeorders",),
        stage="revise",
        keywords=("variation", "change", "claim"),
    )
)

register_read_tool(
    McpTool(
        name="get_invoices_summary",
        title="Invoices summary",
        description=(
            "Invoice totals of a project grouped by direction (payable or receivable), status and currency: "
            "count, net, tax and gross as decimal strings, plus the ten most recent invoices."
        ),
        input_schema=_schema(
            {"project_id": _PROJECT_ID, "direction": {"type": "string"}, "status": {"type": "string"}},
            ["project_id"],
        ),
        kind="read",
        handler=_get_invoices_summary,
        permissions=("finance.read",),
        modules=("oe_finance",),
        stage="handoff",
        keywords=("invoice", "payable", "receivable", "finance"),
    )
)

register_read_tool(
    McpTool(
        name="list_rfis",
        title="Requests for information",
        description=(
            "RFIs of a project, open or closed: number, subject, status, priority, ball in court, due date. "
            "Filter by status (draft, open, answered, closed) or search subject, question and number."
        ),
        input_schema=_schema(
            {"project_id": _PROJECT_ID, "status": {"type": "string"}, "query": {"type": "string"}, **_PAGE},
            ["project_id"],
        ),
        kind="read",
        handler=_list_rfis,
        permissions=("rfi.read",),
        modules=("oe_rfi",),
        stage="handoff",
        keywords=("rfi", "question", "request"),
    )
)
