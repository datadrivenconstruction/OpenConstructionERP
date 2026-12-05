"""What the ERP sends back to the editor and keeps for it (editor hand-over Q3, Q4, Q9 and the scope compare).

- ``lines``: priced works per element of a revision or of the person's draft, read-only, paged.
- intents: one shared text of work wanted per uid, versioned so no writer silently drops the other's words.
- save problems: why the editor of a person could not save, for the page header.
- scope compare: the ERP compares the ``scope.json`` of a revision with its parent's.

Share rule of ``lines``: a work keeps its full line ``total`` and says ``shared_by`` (how many elements it covers).
Its ``share`` is the part booked on this element: the line total split evenly over those elements in cents, the
leftover cents going to the first elements by key, so the shares of a line always add up to its total. An element
``total`` is the sum of its shares when every work is priced, else null (never 0).
"""

from __future__ import annotations

import asyncio
import math
import tempfile
import uuid
from collections import OrderedDict
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import HTTPException, Query, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from app.dependencies import SessionDep

from . import scope as scope_mod
from .auth import PrincipalDep, require_project
from .estimate import _bindings, _rule_rows, q4, summary
from .models import DesignDraft, DesignEstimate, DesignIntent, DesignRevision, DesignSaveProblem

LINES_SCHEMA = "ddc-lines/1"
MAX_ROWS = 5000
Part = Annotated[int, Query(ge=1)]
State = Literal["priced", "unpriced", "draft", "changed"]


# ── lines (Q4) ──────────────────────────────────────────────────────────────


def _origin(pos: dict[str, Any]) -> str:
    """manual: a person set the quantity or rate (or wrote the line); ai_draft: the rate was matched automatically."""
    flags = pos.get("flags") or []
    if pos.get("kind") == "manual" or "override" in flags or "rate_override" in flags:
        return "manual"
    cost = (pos.get("provenance") or {}).get("cost_item") or {}
    return "ai_draft" if cost.get("auto") else "base"


def _money(v: Any) -> str | None:
    """A rate or total; zero means not priced and is sent as null, never 0."""
    if v is None:
        return None
    d = q4(v)
    return None if d == 0 else format(d, "f")


def work(pos: dict[str, Any], *, quantity: Any = None, total: Any = None) -> dict[str, Any]:
    """One work of an element from a ``summary()`` position; ``quantity``/``total`` override for a draft."""
    rate = _money(pos.get("unit_rate"))
    qty = pos.get("quantity") if quantity is None else quantity
    line_total = _money(pos.get("total") if total is None else total) if rate is not None else None
    cost = (pos.get("provenance") or {}).get("cost_item") or {}
    return {
        "position_id": pos.get("position_id"),
        "text": pos.get("description") or pos.get("rule") or "",
        "quantity": None if qty is None else format(q4(qty), "f"),
        "unit": pos.get("unit") or "",
        "unit_rate": rate,
        "total": line_total,
        "price_date": cost.get("price_date"),
        "origin": _origin(pos),
    }


def split(total: str | None, n: int) -> list[str | None]:
    """``total`` over ``n`` elements in cents (in 0.0001 when the total itself has finer digits); the leftover units
    go to the first elements, so the parts always add up to ``total`` exactly."""
    if total is None or n == 0:  # a work bound to no element is on no row
        return [None] * n
    t = Decimal(total)
    unit = Decimal("0.01") if t == t.quantize(Decimal("0.01")) else Decimal("0.0001")
    units = int(t / unit)
    q, r = divmod(abs(units), n)
    sign = -1 if units < 0 else 1
    return [format(sign * (q + (1 if i < r else 0)) * unit, "f") for i in range(n)]


def build_rows(lines: list[tuple[dict[str, Any], list[str]]], state: State | None = None) -> list[dict[str, Any]]:
    """Rows per element, sorted by key so parts are stable. ``state`` (draft, changed) overrides the computed one."""
    per: dict[str, list[dict[str, Any]]] = {}
    for w, keys in lines:
        owners = sorted(set(keys))
        for k, share in zip(owners, split(w["total"], len(owners)), strict=True):
            per.setdefault(k, []).append({**w, "shared_by": len(owners), "share": share})
    rows = []
    for key in sorted(per):
        works = per[key]
        priced = all(w["share"] is not None for w in works)
        total = sum((Decimal(w["share"]) for w in works), Decimal(0)) if priced else None
        rows.append(
            {
                "element_key": key,
                "state": state or ("priced" if priced else "unpriced"),
                "total": None if total is None else format(total, "f"),
                "works": works,
            }
        )
    return rows


def page(rows: list[dict[str, Any]], part: int, *, package_sha256: str | None, currency: str | None) -> dict:
    """One message of at most ``MAX_ROWS`` rows; ``part`` is 1-based."""
    parts = max(1, math.ceil(len(rows) / MAX_ROWS))
    if part > parts:
        raise HTTPException(status.HTTP_404_NOT_FOUND, {"code": "no_such_part", "parts": parts})
    return {
        "schema": LINES_SCHEMA,
        "package_sha256": package_sha256,
        "currency": currency,
        "part": part,
        "parts": parts,
        "rows": rows[(part - 1) * MAX_ROWS : part * MAX_ROWS],
    }


async def revision_lines(session, rev: DesignRevision) -> tuple[list[dict[str, Any]], str | None, str | None]:
    """Rows, the package the prices were computed from, and the currency. Prices of an older revision than ``rev``
    are sent as ``changed`` with that older package's hash."""
    cur = await summary(session, rev.project_id)
    if not cur.get("estimate"):
        return [], None, cur.get("currency")
    est = (
        await session.execute(select(DesignEstimate).where(DesignEstimate.project_id == rev.project_id))
    ).scalar_one()
    base = await session.get(DesignRevision, est.revision_id) if est.revision_id else None
    bindings = await _bindings(session, rev.project_id)
    lines = [(work(p), list(bindings[p["rule"]].element_keys or [])) for p in cur["positions"] if p["rule"] in bindings]
    state: State | None = None if base is not None and base.id == rev.id else "changed"
    return build_rows(lines, state), (base.package_sha256 if base else None), cur.get("currency")


def draft_lines(est: dict[str, Any], current: dict[str, Any]) -> list[dict[str, Any]]:
    """Rows of a draft from ``draft_estimate(..., keys_limit=None)``; quantities are the draft's own."""
    positions = {p["rule"]: p for p in current.get("positions", [])}
    lines = []
    for ln in est.get("lines", []):
        pos = positions.get(ln["rule"]) or {"rule": ln["rule"], "description": ln["description"], "unit": ln["unit"]}
        lines.append((work(pos, quantity=ln["quantity"], total=ln["total"] or 0), ln["element_keys"]))
    return build_rows(lines, "draft")


# ── intents (Q3) ────────────────────────────────────────────────────────────


class Subject(BaseModel):
    kind: str = Field(max_length=40)
    key: str = Field(default="", max_length=500)
    part: str | None = Field(default=None, max_length=200)


class IntentSet(BaseModel):
    request_id: str = Field(max_length=100)
    uid: str = Field(min_length=1, max_length=64)
    base_version: int = Field(ge=0)
    text: str = Field(max_length=20000)
    lang: str = Field(default="", max_length=16)
    subject: Subject


def record(r: DesignIntent) -> dict[str, Any]:
    return {
        "uid": r.uid,
        "text": r.text,
        "lang": r.lang,
        "version": r.version,
        "author": r.author,
        "edited_at": r.edited_at.isoformat(),
        "subject": r.subject,
    }


async def _get_intent(session, project_id: uuid.UUID, uid: str) -> DesignIntent | None:
    return (
        await session.execute(
            select(DesignIntent)
            .where(DesignIntent.project_id == project_id, DesignIntent.uid == uid)
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()


def _replay(r: DesignIntent | None, body: IntentSet) -> bool:
    return r is not None and r.version == body.base_version + 1 and r.text == body.text and r.lang == body.lang


async def set_intent(session, project_id: uuid.UUID, body: IntentSet, author: str, user_id: uuid.UUID) -> dict:
    """``intent_result``. Same uid, base_version and text again: the same answer, no new version."""
    now = datetime.now(UTC)
    subject = body.subject.model_dump()
    r = await _get_intent(session, project_id, body.uid)
    if _replay(r, body):
        return {"request_id": body.request_id, "ok": True, "record": record(r)}
    done = False
    if r is None and body.base_version == 0:
        try:
            async with session.begin_nested():
                session.add(
                    DesignIntent(
                        project_id=project_id,
                        uid=body.uid,
                        text=body.text,
                        lang=body.lang,
                        version=1,
                        author=author,
                        author_user_id=user_id,
                        edited_at=now,
                        subject=subject,
                    )
                )
            done = True
        except IntegrityError:
            done = False  # a parallel first write won
    elif r is not None and r.version == body.base_version:
        res = await session.execute(
            update(DesignIntent)
            .where(DesignIntent.id == r.id, DesignIntent.version == body.base_version)
            .values(
                text=body.text,
                lang=body.lang,
                version=body.base_version + 1,
                author=author,
                author_user_id=user_id,
                edited_at=now,
                subject=subject,
            )
        )
        done = res.rowcount == 1
    await session.commit()
    r = await _get_intent(session, project_id, body.uid)
    if done or _replay(r, body):
        return {"request_id": body.request_id, "ok": True, "record": record(r)}
    return {
        "request_id": body.request_id,
        "ok": False,
        "error": {"code": "conflict", "message": "The text was changed by someone else"},
        "record": None if r is None else record(r),
    }


async def list_intents(session, project_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = (
        await session.execute(
            select(DesignIntent).where(DesignIntent.project_id == project_id).order_by(DesignIntent.uid)
        )
    ).scalars()
    return [record(r) for r in rows]


# ── save problems (Q9) ──────────────────────────────────────────────────────


class SaveProblem(BaseModel):
    code: Literal["checks", "too_large", "build"]
    message: str = Field(default="", max_length=2000)


# Parsed draft rows by (project, package hash): paging re-reads the same package, so unpack it once.
_DRAFT_ELEMENTS: OrderedDict[tuple[uuid.UUID, str], list] = OrderedDict()
_DRAFT_ELEMENTS_MAX = 4


async def store_problem(session, project_id: uuid.UUID, user_id: uuid.UUID, body: SaveProblem) -> DesignSaveProblem:
    """Insert or update the person's save problem; a parallel first write loses the insert and updates instead."""
    where = (DesignSaveProblem.project_id == project_id, DesignSaveProblem.user_id == user_id)
    for _ in range(2):
        p = (await session.execute(select(DesignSaveProblem).where(*where))).scalar_one_or_none()
        if p is None:
            p = DesignSaveProblem(project_id=project_id, user_id=user_id)
            session.add(p)
        p.code, p.message, p.reported_at = body.code, body.message, datetime.now(UTC)
        try:
            await session.commit()
        except IntegrityError:
            await session.rollback()
            continue
        return p
    raise HTTPException(status.HTTP_409_CONFLICT, "Could not store the problem, retry")


def _problem(p: DesignSaveProblem | None) -> dict[str, Any] | None:
    if p is None:
        return None
    return {"code": p.code, "message": p.message, "reported_at": p.reported_at.isoformat()}


# ── routes ──────────────────────────────────────────────────────────────────


def register(router) -> None:
    async def visible_revision(session, principal, revision_id: uuid.UUID) -> DesignRevision:
        from .router import VISIBLE

        rev = await session.get(DesignRevision, revision_id)
        if rev is None or rev.status not in VISIBLE:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Revision not found")
        await require_project(principal, rev.project_id, session)
        return rev

    async def author_name(session, user_id: uuid.UUID) -> str:
        from app.modules.users.models import User

        u = await session.get(User, user_id)
        return (u.full_name or u.email) if u is not None else ""

    async def require_writer(session, principal) -> None:
        """Read-only ERP roles see intents and problems but do not write them."""
        from .router import _require_publisher

        await _require_publisher(session, principal.user_id)

    @router.get("/revisions/{revision_id}/lines")
    async def get_revision_lines(
        revision_id: uuid.UUID,
        principal: PrincipalDep,
        session: SessionDep,
        part: Part = 1,
    ) -> dict[str, Any]:
        rev = await visible_revision(session, principal, revision_id)
        rows, sha, currency = await revision_lines(session, rev)
        return page(rows, part, package_sha256=sha, currency=currency)

    @router.get("/projects/{project_id}/draft/lines")
    async def get_draft_lines(
        project_id: uuid.UUID,
        principal: PrincipalDep,
        session: SessionDep,
        part: Part = 1,
    ) -> dict[str, Any]:
        from .drafts_api import _limits, draft_elements, draft_estimate
        from .intake import PackageRejected, verify_package

        await require_project(principal, project_id, session)
        d = (
            await session.execute(
                select(DesignDraft).where(
                    DesignDraft.project_id == project_id, DesignDraft.user_id == principal.user_id
                )
            )
        ).scalar_one_or_none()
        if d is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "No draft")
        key = (project_id, d.package_sha256)
        elements = _DRAFT_ELEMENTS.get(key)
        if elements is None:
            with tempfile.TemporaryDirectory(prefix="oe-ddclines-") as tmp:
                src = Path(tmp) / "draft.ddcrev"
                src.write_bytes(d.package)
                try:
                    pkg = await asyncio.to_thread(
                        verify_package, src, Path(tmp) / "pkg", project_id=str(project_id), limits=_limits()
                    )
                except PackageRejected as exc:
                    raise HTTPException(exc.status_code, exc.detail) from exc
                elements = await asyncio.to_thread(draft_elements, pkg)
            _DRAFT_ELEMENTS[key] = elements
            while len(_DRAFT_ELEMENTS) > _DRAFT_ELEMENTS_MAX:
                _DRAFT_ELEMENTS.popitem(last=False)
        else:
            _DRAFT_ELEMENTS.move_to_end(key)
        current = await summary(session, project_id)
        est = draft_estimate(elements, await _rule_rows(session, project_id), current, keys_limit=None)
        rows = draft_lines(est, current) if current.get("estimate") else []
        return page(rows, part, package_sha256=d.package_sha256, currency=current.get("currency"))

    @router.get("/projects/{project_id}/intents")
    async def get_intents(project_id: uuid.UUID, principal: PrincipalDep, session: SessionDep) -> dict[str, Any]:
        await require_project(principal, project_id, session)
        return {"type": "intents", "intents": await list_intents(session, project_id)}

    @router.post("/projects/{project_id}/intents", response_model=None)
    async def post_intent(
        project_id: uuid.UUID, body: IntentSet, principal: PrincipalDep, session: SessionDep
    ) -> dict[str, Any] | JSONResponse:
        await require_project(principal, project_id, session)
        await require_writer(session, principal)
        out = await set_intent(
            session, project_id, body, await author_name(session, principal.user_id), principal.user_id
        )
        out = {"type": "intent_result", **out}
        return out if out["ok"] else JSONResponse(out, status_code=status.HTTP_409_CONFLICT)

    @router.get("/projects/{project_id}/draft/problem")
    async def get_save_problem(
        project_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
    ) -> dict[str, Any] | None:
        await require_project(principal, project_id, session)
        p = (
            await session.execute(
                select(DesignSaveProblem).where(
                    DesignSaveProblem.project_id == project_id, DesignSaveProblem.user_id == principal.user_id
                )
            )
        ).scalar_one_or_none()
        return _problem(p)

    @router.put("/projects/{project_id}/draft/problem")
    async def put_save_problem(
        project_id: uuid.UUID, body: SaveProblem, principal: PrincipalDep, session: SessionDep
    ) -> dict[str, Any] | None:
        await require_project(principal, project_id, session)
        await require_writer(session, principal)
        p = await store_problem(session, project_id, principal.user_id, body)
        return _problem(p)

    @router.get("/revisions/{revision_id}/scope-diff")
    async def get_scope_diff(revision_id: uuid.UUID, principal: PrincipalDep, session: SessionDep) -> dict[str, Any]:
        rev = await visible_revision(session, principal, revision_id)
        parent = await session.get(DesignRevision, rev.parent_id) if rev.parent_id else None
        mine, mine_err = await read_scope(rev)
        theirs, theirs_err = await read_scope(parent)
        errors = {k: v for k, v in (("revision", mine_err), ("parent", theirs_err)) if v}
        return {
            "revision_id": str(rev.id),
            "parent_revision_id": str(parent.id) if parent else None,
            # No comparison against a file that does not parse: that would report every uid as added or removed.
            "scope": None if mine is None or theirs_err else scope_mod.compare(theirs, mine),
            "errors": errors,
        }


async def read_scope(rev: DesignRevision | None) -> tuple[scope_mod.ScopeDoc | None, str | None]:
    """The revision's ``scope.json`` and why it could not be read; ``(None, None)`` when it carries none."""
    from app.core.storage import get_storage_backend

    from .revisions import file_key

    path = scope_mod.scope_path(rev.manifest if rev is not None else None)
    if path is None:
        return None, None
    try:
        return scope_mod.parse(await get_storage_backend().get(file_key(rev.storage_prefix, path))), None
    except scope_mod.ScopeRejected as exc:
        return None, f"malformed: {exc}"[:500]
    except FileNotFoundError:
        return None, "missing"
