# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Read tools for the agent's own proposals: what is waiting for a person, what was decided, and why."""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.erp_chat.models import ChatAction
from app.modules.mcp.auth import McpPrincipal
from app.modules.mcp.registry import register_read_tool
from app.modules.mcp.tools import McpTool, ToolError, ToolOutcome, _int_arg, _iso, _schema, _str_arg, _uuid_arg

_STATUSES = ("proposed", "applied", "rejected", "failed", "reverted")


def _row(a: ChatAction) -> dict[str, Any]:
    prov = a.provenance or {}
    reviewed = prov.get("reviewed") or {}
    return {
        "action_id": str(a.id),
        "action_type": a.action_type,
        "status": a.status,
        "title": a.title,
        "project_id": str(a.project_id) if a.project_id else None,
        "confidence": a.confidence,
        "method": prov.get("method"),
        "grounding": (prov.get("grounding") or {}).get("level"),
        "decision": reviewed.get("decision"),
        "decision_note": a.decision_note,
        "error": a.error,
        "created_at": _iso(a.created_at),
        "decided_at": _iso(a.decided_at),
    }


def _mine(principal: McpPrincipal) -> Any:
    clauses = [ChatAction.requested_by == principal.user_id, ChatAction.source == "mcp"]
    if principal.project_scope is not None:
        clauses.append(ChatAction.project_id.in_(list(principal.project_scope)))
    return clauses


async def _list_mine(session: AsyncSession, args: dict[str, Any], principal: McpPrincipal) -> ToolOutcome:
    limit = _int_arg(args, "limit", 50, 1, 200)
    status = _str_arg(args, "status", 16)
    if status and status not in _STATUSES:
        raise ToolError("invalid_arguments", f"'status' must be one of {', '.join(_STATUSES)}.")
    where = _mine(principal)
    if args.get("project_id"):
        pid = _uuid_arg(args, "project_id")
        if not principal.allows_project(pid):
            raise ToolError("project_not_found", "Project not found or not accessible.")
        where.append(ChatAction.project_id == pid)
    counts = dict(
        (
            await session.execute(
                select(ChatAction.status, func.count(ChatAction.id)).where(*where).group_by(ChatAction.status)
            )
        ).all()
    )
    stmt = select(ChatAction).where(*where)
    if status:
        stmt = stmt.where(ChatAction.status == status)
    rows = (await session.execute(stmt.order_by(ChatAction.created_at.desc()).limit(limit))).scalars().all()
    items = [_row(a) for a in rows]
    return ToolOutcome(
        data={"proposals": items, "counts": {s: int(counts.get(s, 0)) for s in _STATUSES}},
        summary=f"{len(items)} proposal(s) listed.",
    )


async def _get_one(session: AsyncSession, args: dict[str, Any], principal: McpPrincipal) -> ToolOutcome:
    action = await session.get(ChatAction, _uuid_arg(args, "action_id"))
    if (
        action is None
        or action.requested_by != principal.user_id
        or action.source != "mcp"
        or not principal.allows_project(action.project_id)
    ):
        raise ToolError("proposal_not_found", "Proposal not found.")
    row = _row(action)
    row["payload"] = action.payload
    row["rationale"] = action.rationale
    row["evidence"] = (action.provenance or {}).get("evidence", [])
    row["result"] = action.result
    return ToolOutcome(
        data={"proposal": row},
        summary=f"Proposal '{action.title}' is {action.status}.",
        project_id=row["project_id"],
        action_id=row["action_id"],
    )


register_read_tool(
    McpTool(
        name="list_my_proposals",
        title="List my proposals",
        description=(
            "The proposals you made through this server and what became of them: waiting, applied, rejected "
            "(with the reviewer's note), failed. Check it before proposing again, and read rejections to learn."
        ),
        input_schema=_schema(
            {
                "project_id": {"type": "string", "format": "uuid"},
                "status": {"type": "string", "enum": list(_STATUSES)},
                "limit": {"type": "integer", "minimum": 1, "maximum": 200},
            },
            [],
        ),
        kind="read",
        handler=_list_mine,
        permissions=(),
        modules=("oe_erp_chat",),
        stage="handoff",
        keywords=("review", "status", "pending", "rejected", "approved"),
    )
)
register_read_tool(
    McpTool(
        name="get_proposal",
        title="Get one proposal",
        description="One of your proposals in full: payload, rationale, evidence with its verification, outcome and reviewer decision.",
        input_schema=_schema({"action_id": {"type": "string", "format": "uuid"}}, ["action_id"]),
        kind="read",
        handler=_get_one,
        permissions=(),
        modules=("oe_erp_chat",),
        stage="handoff",
        keywords=("review", "evidence", "provenance"),
    )
)
