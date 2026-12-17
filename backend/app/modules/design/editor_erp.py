"""What the browser editor's chat may read from the ERP (bridge ``erp_query`` / ``erp_result``).

Three read-only topics: the design estimate (priced for the person's draft, or as it stands), the open findings of
the ``design`` rule set, and the chain tip's revision state. Every figure is the ERP's own: a topic the ERP cannot
answer for the draft asked about is left out, never filled in. Nothing here writes."""

from __future__ import annotations

import asyncio
import uuid
from decimal import Decimal
from typing import Any, Literal

from fastapi import HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.dependencies import SessionDep

from .auth import PrincipalDep, require_project
from .estimate import _bindings, _project_currency, _rule_rows, _svc, q4
from .models import DesignDraft, DesignEstimate, DesignRevision

Topic = Literal["estimate", "rules", "revision"]
MAX_POSITIONS = 2000
MAX_KEYS = 20
MAX_RULES = 500
TEXT = 200


def _num(v: Any) -> float | None:
    if v is None or v == "":
        return None
    return float(q4(v))


def position(
    *, code: str | None, name: str, unit: str | None, qty: Any, rate: Any, amount: Any, keys: list[str]
) -> dict[str, Any]:
    """One estimate line in the bridge shape. A zero rate is an unpriced line: ``rate`` null, never 0 per unit."""
    out: dict[str, Any] = {"name": (name or code or "")[:TEXT], "amount": _num(amount) or 0.0}
    if code:
        out["code"] = str(code)[:TEXT]
    if unit:
        out["unit"] = str(unit)[:TEXT]
    if (q := _num(qty)) is not None:
        out["qty"] = q
    r = _num(rate)
    out["rate"] = r if r else None
    out["elements"] = [str(k)[:TEXT] for k in (keys or [])[:MAX_KEYS]]
    return out


def estimate_doc(rows: list[dict[str, Any]], total: Decimal, currency: str | None, draft_id: str | None):
    out: dict[str, Any] = {"total": float(q4(total)), "positions": rows[:MAX_POSITIONS]}
    if currency:
        out["currency"] = currency[:8]
    if len(rows) > MAX_POSITIONS:
        out["truncated"] = True
    if draft_id:
        out["draft_revision_id"] = draft_id
    return out


def draft_rows(lines: list[dict[str, Any]], ordinals: dict[str, str]) -> tuple[list[dict[str, Any]], Decimal]:
    """Model lines of a draft estimate (``drafts_api.draft_estimate``). A line whose quantity the draft cannot give
    (a formula rule) is left out; an unpriced one is listed at 0 with rate null, as the draft total counts it."""
    rows, total = [], Decimal(0)
    for ln in lines:
        if ln.get("quantity") is None:
            continue
        amount = q4(ln["total"]) if ln.get("total") is not None else Decimal(0)
        total += amount
        rows.append(
            position(
                code=ordinals.get(ln.get("position_id") or "") or ln.get("rule"),
                name=ln.get("description") or ln.get("rule") or "",
                unit=ln.get("unit"),
                qty=ln.get("quantity"),
                rate=ln.get("unit_rate") if ln.get("total") is not None else None,
                amount=amount,
                keys=ln.get("element_keys") or [],
            )
        )
    return rows, total


def revision_doc(rev: DesignRevision) -> dict[str, Any]:
    return {
        "number": rev.number,
        "status": rev.status,
        "approval": "accepted" if rev.status == "published" else "awaiting_acceptance",
    }


async def editor_tip(session, project_id: uuid.UUID) -> DesignRevision | None:
    """The revision the editor opens on: newest waiting or published design, imports never (as the page's chainTip)."""
    rows = (
        await session.execute(
            select(DesignRevision)
            .where(DesignRevision.project_id == project_id, DesignRevision.status.in_(("shared", "published")))
            .order_by(DesignRevision.number.desc())
        )
    ).scalars()
    return next((r for r in rows if (r.manifest or {}).get("schema") != "ddc-import/1"), None)


async def _estimate_items(session, project_id: uuid.UUID) -> list[tuple[Any, Any, str]]:
    """(position, binding, rule code) of the design estimate, in bill order, as ``estimate.summary`` lists them."""
    rule_rows = {r.code for r in await _rule_rows(session, project_id)}
    bindings = await _bindings(session, project_id)
    positions = {
        p.id: p for p in await _svc(session).position_repo.list_by_ids([b.position_id for b in bindings.values()])
    }
    items = [
        (positions[b.position_id], b, c) for c, b in bindings.items() if c in rule_rows and b.position_id in positions
    ]
    items.sort(key=lambda it: it[0].ordinal)
    return items


async def estimate_topic(
    session, project_id: uuid.UUID, user_id: uuid.UUID, draft_revision_id: uuid.UUID | None
) -> dict[str, Any] | None:
    from app.modules.projects.models import Project

    from .drafts_api import _read, draft_estimate, estimate_stamp

    est = (
        await session.execute(select(DesignEstimate).where(DesignEstimate.project_id == project_id))
    ).scalar_one_or_none()
    if est is None:
        return None
    items = await _estimate_items(session, project_id)
    currency = _project_currency(await session.get(Project, project_id)) or None
    if draft_revision_id is None:
        rows = [
            position(
                code=p.ordinal,
                name=p.description or code,
                unit=p.unit,
                qty=p.quantity,
                rate=p.unit_rate,
                amount=p.total,
                keys=list(b.element_keys or []),
            )
            for p, b, code in items
        ]
        return estimate_doc(rows, sum((q4(p.total) for p, _, _ in items), Decimal(0)), currency, None)

    d = (
        await session.execute(
            select(DesignDraft).where(DesignDraft.project_id == project_id, DesignDraft.user_id == user_id)
        )
    ).scalar_one_or_none()
    if d is None or (d.revision_id or "").lower() != str(draft_revision_id):
        return None  # not the draft the ERP holds: it cannot price that one
    current = {
        "estimate": True,
        "positions": [
            {
                "rule": code,
                "position_id": str(p.id),
                "unit_rate": p.unit_rate,
                "quantity": p.quantity,
                "total": p.total,
                "description": p.description,
            }
            for p, _, code in items
        ],
    }
    rule_rows = await _rule_rows(session, project_id)
    doc = d.estimate or {}
    if doc.get("stamp") != estimate_stamp(rule_rows, current):
        # rates or rules moved since the save: priced again in memory, the stored draft is left as it is
        _, elements, _ = await asyncio.to_thread(_read, d.package, project_id)
        doc = draft_estimate(elements, rule_rows, current, keys_limit=MAX_KEYS)
    ordinals = {str(p.id): p.ordinal for p, _, _ in items}
    rows, total = draft_rows(doc.get("lines") or [], ordinals)
    return estimate_doc(rows, total, currency, str(draft_revision_id))


async def rules_topic(session, project_id: uuid.UUID, locale: str) -> list[dict[str, Any]]:
    """Failed checks of the ``design`` rule set, the elements of a position finding named by key."""
    from .validators import run

    _, report = await run(session, project_id, locale)
    keys = {str(b.position_id): list(b.element_keys or []) for b in (await _bindings(session, project_id)).values()}
    out = []
    for r in report.results:
        if r.passed or r.is_engine_error:
            continue
        ref = r.element_ref or ""
        out.append(
            {
                "id": (f"{r.rule_id}:{ref}" if ref else r.rule_id)[:TEXT],
                "title": (r.message or r.rule_name or r.rule_id)[:TEXT],
                "severity": str(r.severity),
                "status": "open",
                "elements": [str(k)[:TEXT] for k in keys.get(ref, [])[:MAX_KEYS]],
            }
        )
        if len(out) == MAX_RULES:
            break
    return out


async def readable(session, project_id: uuid.UUID) -> list[str]:
    """Topics the ERP can answer for this project now (``open.erp.read``)."""
    has_estimate = (
        await session.execute(select(DesignEstimate.id).where(DesignEstimate.project_id == project_id).limit(1))
    ).first() is not None
    tip = await editor_tip(session, project_id)
    return [t for t, ok in (("estimate", has_estimate), ("rules", True), ("revision", tip is not None)) if ok]


class ErpQuery(BaseModel):
    topics: list[Topic] = Field(min_length=1, max_length=3)
    draft_revision_id: uuid.UUID | None = None
    locale: str = Field(default="en", max_length=12)


def register(router) -> None:
    @router.get("/projects/{project_id}/editor/erp")
    async def editor_erp(project_id: uuid.UUID, principal: PrincipalDep, session: SessionDep) -> dict[str, Any]:
        await require_project(principal, project_id, session)
        return {"read": await readable(session, project_id)}

    @router.post("/projects/{project_id}/editor/erp/query")
    async def editor_erp_query(
        project_id: uuid.UUID, body: ErpQuery, principal: PrincipalDep, session: SessionDep
    ) -> dict[str, Any]:
        """One ``erp_query`` of the editor, answered read-only; a topic the ERP cannot give is left out."""
        await require_project(principal, project_id, session)
        if len(set(body.topics)) != len(body.topics):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "topics repeat")
        out: dict[str, Any] = {}
        if "estimate" in body.topics:
            e = await estimate_topic(session, project_id, principal.user_id, body.draft_revision_id)
            if e is not None:
                out["estimate"] = e
        if "rules" in body.topics:
            out["rules"] = await rules_topic(session, project_id, body.locale)
        if "revision" in body.topics and (tip := await editor_tip(session, project_id)) is not None:
            out["revision"] = revision_doc(tip)
        return out
