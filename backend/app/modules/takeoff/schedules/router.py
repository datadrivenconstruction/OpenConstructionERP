# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""HTTP surface of the schedule reader: read, re-run with overrides, apply proposals.

Every route resolves the takeoff document and runs the same access gate as the
download route (project access, or the uploader for a standalone upload). Nothing
here writes to a bill unless the caller names proposals and a bill and holds
``boq.update``; each apply writes an audit entry.
"""

from __future__ import annotations

import uuid as _uuid
from decimal import Decimal
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from app.core.demo_heavy import require_heavy_allowed
from app.core.i18n import get_locale
from app.core.validation.messages import translate
from app.dependencies import CurrentUserId, RequirePermission, SessionDep
from app.modules.takeoff.schedules import service as svc

router = APIRouter(tags=["takeoff-schedules"])


class OverrideRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    schedule_id: str = Field(..., min_length=3, max_length=40, pattern=r"^p\d{1,5}-t\d{1,3}$")
    kind: str | None = None
    columns: dict[str, str] | None = None
    units: dict[str, str] | None = None
    header_rows: list[int] | None = None
    reset: bool = False


class ApplyItem(BaseModel):
    proposal_id: str = Field(..., min_length=4, max_length=40)
    quantity: Decimal | None = Field(
        default=None, ge=0, le=Decimal("1e9"), description="Required for a proposal with no quantity"
    )
    description: str | None = Field(default=None, max_length=5000)


class ApplyRequest(BaseModel):
    boq_id: _uuid.UUID
    parent_id: _uuid.UUID | None = None
    items: list[ApplyItem] = Field(..., min_length=1, max_length=500)


async def _doc_and_pdf(doc_id: str, user_id: Any, session: Any, request: Request) -> tuple[Any, Path]:
    from app.core.storage import is_within_safe_root
    from app.modules.takeoff.router import _get_service, _verify_takeoff_doc_access
    from app.modules.takeoff.service import _find_existing_takeoff_pdf

    service = _get_service(session)
    doc = await service.get_document(doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail=translate("errors.document_not_found", locale=get_locale()))
    await _verify_takeoff_doc_access(doc, str(user_id) if user_id else "", session)
    path = _find_existing_takeoff_pdf(doc_id)
    if path is None and doc.file_path:
        cand = Path(doc.file_path)
        if cand.is_file() and not cand.is_symlink():
            path = cand.resolve()
    if path is None or not is_within_safe_root(path) or path.is_symlink():
        raise HTTPException(status_code=404, detail="PDF file not found on disk")
    return doc, path


def _public(result: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
    return {
        **result,
        "overrides": state.get("overrides", {}),
        "applied": state.get("applied", {}),
    }


@router.get("/documents/{doc_id}/schedules/", dependencies=[Depends(RequirePermission("takeoff.read"))])
async def get_schedules(
    doc_id: str,
    request: Request,
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    session: SessionDep = None,  # type: ignore[assignment]
) -> dict[str, Any]:
    """The last analysis of the document, or ``{"status": "none"}`` when it was never run."""
    doc, _ = await _doc_and_pdf(doc_id, user_id, session, request)
    cached = svc.read_cache(doc_id)
    if cached is None:
        return {"status": "none"}
    return {"status": "ready", **_public(cached, svc.state_of(doc))}


@router.post(
    "/documents/{doc_id}/schedules/analyze/",
    dependencies=[Depends(require_heavy_allowed), Depends(RequirePermission("takeoff.read"))],
)
async def analyze_schedules(
    doc_id: str,
    request: Request,
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    session: SessionDep = None,  # type: ignore[assignment]
) -> dict[str, Any]:
    """Read the sheet graph, schedules and tags of the document. Runs in a child process."""
    doc, pdf = await _doc_and_pdf(doc_id, user_id, session, request)
    state = svc.state_of(doc)
    try:
        result = await svc.analyze_document(pdf, state.get("overrides", {}))
    except Exception as exc:  # noqa: BLE001 - the child failed or timed out
        raise HTTPException(
            status_code=422, detail=translate("errors.takeoff_drawing_unanalysable", locale=get_locale())
        ) from exc
    svc.write_cache(doc_id, result)
    return {"status": "ready", **_public(result, state)}


@router.put(
    "/documents/{doc_id}/schedules/overrides/",
    dependencies=[Depends(require_heavy_allowed), Depends(RequirePermission("takeoff.update"))],
)
async def set_override(
    doc_id: str,
    body: OverrideRequest,
    request: Request,
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    session: SessionDep = None,  # type: ignore[assignment]
) -> dict[str, Any]:
    """Fix a schedule's kind, a column role or a unit, then rebuild. ``reset`` drops the fix."""
    doc, pdf = await _doc_and_pdf(doc_id, user_id, session, request)
    state = svc.state_of(doc)
    overrides = dict(state.get("overrides", {}))
    if body.reset:
        overrides.pop(body.schedule_id, None)
    else:
        merged = {**overrides.get(body.schedule_id, {}), **svc.clean_override(body.model_dump(exclude_none=True))}
        merged.pop("reset", None)
        overrides[body.schedule_id] = merged
    state["overrides"] = overrides
    try:
        result = await svc.analyze_document(pdf, overrides)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=422, detail=translate("errors.takeoff_drawing_unanalysable", locale=get_locale())
        ) from exc
    svc.set_state(doc, state)
    await session.flush()
    svc.write_cache(doc_id, result)
    return {"status": "ready", **_public(result, state)}


@router.post(
    "/documents/{doc_id}/schedules/apply/",
    dependencies=[Depends(RequirePermission("takeoff.update")), Depends(RequirePermission("boq.update"))],
)
async def apply_proposals(
    doc_id: str,
    body: ApplyRequest,
    request: Request,
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    session: SessionDep = None,  # type: ignore[assignment]
) -> dict[str, Any]:
    """Put confirmed proposals into a bill as positions. Quantities come from the stored analysis, not the caller."""
    from app.core.audit import audit_log
    from app.modules.boq.schemas import PositionCreate
    from app.modules.boq.service import BOQService
    from app.modules.takeoff.router import _get_service

    doc, _ = await _doc_and_pdf(doc_id, user_id, session, request)
    cached = svc.read_cache(doc_id)
    if cached is None:
        raise HTTPException(status_code=409, detail=translate("errors.takeoff_analyse_first", locale=get_locale()))
    by_id = {p["id"]: p for p in cached.get("proposals", [])}
    boq_service = BOQService(session)
    boq = await boq_service.get_boq(body.boq_id)
    if str(boq.project_id) != str(doc.project_id):
        raise HTTPException(status_code=404, detail="BOQ not found in this project")
    parent_ordinal: str | None = None
    if body.parent_id is not None:
        parent = await boq_service.position_repo.get_by_id(body.parent_id)
        if parent is None or parent.boq_id != boq.id:
            raise HTTPException(
                status_code=404, detail=translate("errors.takeoff_section_not_found", locale=get_locale())
            )
        parent_ordinal = parent.ordinal
    state = svc.state_of(doc)
    applied: dict[str, Any] = dict(state.get("applied", {}))
    plan: list[tuple[dict[str, Any], Decimal, str]] = []
    problems: list[dict[str, str]] = []
    for it in body.items:
        p = by_id.get(it.proposal_id)
        if p is None or p.get("type") not in ("boq_position", "condition"):
            problems.append({"proposal_id": it.proposal_id, "reason": "unknown_proposal"})
            continue
        if it.proposal_id in applied:
            problems.append({"proposal_id": it.proposal_id, "reason": "already_applied"})
            continue
        q = (
            it.quantity
            if it.quantity is not None
            else (Decimal(str(p["quantity"])) if p.get("quantity") is not None else None)
        )
        if q is None:
            problems.append({"proposal_id": it.proposal_id, "reason": "quantity_required"})
            continue
        plan.append((p, q, (it.description or p["description"]).strip()))
    if problems and not plan:
        raise HTTPException(status_code=422, detail={"problems": problems})
    takeoff = _get_service(session)
    created: list[dict[str, str]] = []
    for p, q, desc in plan:
        ordinal = await takeoff._next_position_ordinal(boq_service, boq.id, body.parent_id, parent_ordinal)
        pos = await boq_service.add_position(
            PositionCreate(
                boq_id=boq.id,
                parent_id=body.parent_id,
                ordinal=ordinal,
                description=desc[:5000],
                unit=str(p.get("unit") or "pcs")[:20],
                quantity=q,
                unit_rate=Decimal("0"),
                source="takeoff",
                metadata={
                    "schedule_proposal_id": p["id"],
                    "schedule_source": p.get("source_kind"),
                    "pdf_takeoff_document_id": doc_id,
                    "pdf_document_id": doc.filename,
                    "schedule_citations": p.get("citations", [])[:12],
                },
            )
        )
        applied[p["id"]] = str(pos.id)
        created.append({"proposal_id": p["id"], "position_id": str(pos.id), "ordinal": pos.ordinal})
    state["applied"] = applied
    svc.set_state(doc, state)
    await audit_log(
        session,
        action="create",
        entity_type="boq_position",
        entity_id=str(boq.id),
        user_id=str(user_id) if user_id else None,
        details={"source": "takeoff_schedules", "document_id": doc_id, "positions": created},
    )
    await session.flush()
    return {"created": created, "skipped": problems}
