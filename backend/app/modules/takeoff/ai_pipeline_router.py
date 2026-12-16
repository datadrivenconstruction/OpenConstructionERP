# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""HTTP surface of the AI takeoff pipeline: profiles, runs, review (R12, R13, R15, R16)."""

from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from app.core.rate_limiter import ai_limiter
from app.dependencies import CurrentUserId, RequirePermission, SessionDep, verify_project_access
from app.modules.takeoff.ai_pipeline_service import AiPipelineService, PipelineError
from app.modules.takeoff.ai_profiles import GEOMETRIES

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/ai-takeoff", tags=["takeoff"])


class RunStart(BaseModel):
    project_id: uuid.UUID
    document_id: str
    page: int = Field(default=1, ge=1)
    profile_key: str = Field(default="landscape", max_length=48)
    scale_pixels_per_unit: float | None = Field(default=None, gt=0)


class RunBatchStart(BaseModel):
    project_id: uuid.UUID
    document_id: str
    profile_key: str | None = Field(default=None, max_length=48)
    page_scope: str | None = Field(default=None, pattern="^(all|selected|current)$")
    current_page: int = Field(default=1, ge=1)
    pages: list[int] | None = Field(default=None, max_length=200)
    # Manual calibration per page, ``{"3": 28.35}`` in points per metre.
    page_scales: dict[str, float] = Field(default_factory=dict)
    use_printed_scale: bool | None = None
    region: list[float] | None = Field(default=None, min_length=4, max_length=4)
    overrides: dict[str, Any] | None = None


class SendToBoq(BaseModel):
    boq_id: uuid.UUID
    parent_id: uuid.UUID | None = None


class DecisionBody(BaseModel):
    measurement_ids: list[str] | None = None
    min_confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    acknowledge_unsure: bool = False


class CandidateEdit(BaseModel):
    class_key: str | None = Field(default=None, max_length=48)
    annotation: str | None = Field(default=None, max_length=500)


def _svc(session: SessionDep) -> AiPipelineService:
    return AiPipelineService(session)


_MESSAGES = {
    "pages_uncalibrated": "Calibrate the scale of page(s) {pages} before running AI takeoff.",
    "page_out_of_range": "Page(s) {pages} do not exist in this document.",
    "pages_required": "Choose at least one page.",
}


def _http(exc: PipelineError) -> HTTPException:
    if not exc.params:
        return HTTPException(status_code=exc.status_code, detail=exc.code)
    params = {k: ", ".join(map(str, v)) if isinstance(v, list) else v for k, v in exc.params.items()}
    message = _MESSAGES.get(exc.code, exc.code).format(**params)
    return HTTPException(
        status_code=exc.status_code, detail={"code": exc.code, "message": message, "params": exc.params}
    )


async def _run_or_404(svc: AiPipelineService, run_id: uuid.UUID, user_id: str, session: SessionDep):
    run = await svc.get_run(run_id)
    if run is None or run.mode != "pipeline":
        raise HTTPException(status_code=404, detail="run_not_found")
    await verify_project_access(run.project_id, user_id, session)
    return run


def _run_view(run: Any) -> dict[str, Any]:
    meta = run.metadata_ if isinstance(run.metadata_, dict) else {}
    return {
        "id": str(run.id),
        "status": run.status,
        "project_id": str(run.project_id),
        "document_id": run.document_id,
        "page": run.page,
        "profile_key": meta.get("profile_key"),
        "pipeline": meta.get("pipeline"),
        "quality": meta.get("quality"),
        "stages": meta.get("stages") or [],
        "legend": meta.get("legend") or [],
        "notes": meta.get("notes") or [],
        "unsure_count": meta.get("unsure_count", 0),
        "filter": meta.get("filter"),
        "unit_system": (meta.get("filter") or {}).get("unit_system", "metric"),
        "provider": run.provider,
        "model_used": run.model_used,
        "provider_source": meta.get("provider_source"),
        "total_tokens": run.total_tokens,
        "cost_usd_estimate": float(run.cost_usd_estimate or 0.0),
        "duration_ms": run.duration_ms,
        "proposal_count": run.proposal_count,
        "accepted_count": run.accepted_count,
        "failure_reason": run.failure_reason,
        "overrides": meta.get("overrides") or {},
        "scale_source": meta.get("scale_source"),
    }


def _candidate_view(m: Any) -> dict[str, Any]:
    meta = m.metadata_ if isinstance(m.metadata_, dict) else {}
    return {
        "id": str(m.id),
        "type": m.type,
        "page": m.page,
        "points": m.points,
        "value": float(m.measurement_value) if m.measurement_value is not None else None,
        "unit": m.measurement_unit,
        "count": m.count_value,
        "annotation": m.annotation,
        "group_name": m.group_name,
        "confidence": m.confidence,
        "review_status": m.review_status,
        "class_key": meta.get("class_key"),
        "legend_label": meta.get("legend_label"),
        "match": meta.get("match"),
        "stage": meta.get("stage"),
        "reason": meta.get("reason"),
        "unsure": bool(meta.get("unsure")),
        "unsure_reasons": meta.get("unsure_reasons") or [],
        "depth_m": meta.get("depth_m"),
        "volume_m3": meta.get("volume_m3"),
        "review": meta.get("review"),
        "provenance": meta.get("provenance"),
        "boq_section": meta.get("boq_section"),
        "linked_boq_position_id": getattr(m, "linked_boq_position_id", None),
    }


# ── profiles (R13) ──────────────────────────────────────────────────────────


@router.get("/profiles/", dependencies=[Depends(RequirePermission("takeoff.read"))])
async def list_profiles(svc: AiPipelineService = Depends(_svc)) -> dict[str, Any]:
    return {"profiles": await svc.list_profiles(include_disabled=True), "geometries": list(GEOMETRIES)}


@router.get("/profiles/export/", dependencies=[Depends(RequirePermission("takeoff.read"))])
async def export_profiles(svc: AiPipelineService = Depends(_svc)) -> dict[str, Any]:
    return await svc.export_profiles()


@router.post("/profiles/import/", dependencies=[Depends(RequirePermission("takeoff.profiles.manage"))])
async def import_profiles(doc: dict[str, Any], user_id: CurrentUserId, svc: AiPipelineService = Depends(_svc)):
    return await svc.import_profiles(doc, user_id=str(user_id))


@router.put("/profiles/{key}", dependencies=[Depends(RequirePermission("takeoff.profiles.manage"))])
async def put_profile(key: str, body: dict[str, Any], user_id: CurrentUserId, svc: AiPipelineService = Depends(_svc)):
    prof, errors = await svc.save_profile({**body, "key": key}, user_id=str(user_id))
    if errors:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=errors)
    return prof.to_dict() if prof else {}


@router.delete("/profiles/{key}", dependencies=[Depends(RequirePermission("takeoff.profiles.manage"))])
async def delete_profile(key: str, svc: AiPipelineService = Depends(_svc)) -> dict[str, Any]:
    return {"removed": await svc.delete_profile(key)}


# ── provider state (R16) ────────────────────────────────────────────────────


@router.get("/meta/", dependencies=[Depends(RequirePermission("takeoff.read"))])
async def meta(user_id: CurrentUserId, session: SessionDep, svc: AiPipelineService = Depends(_svc)) -> dict[str, Any]:
    from app.modules.ai import tenant_settings as ts

    try:
        r = await ts.resolve_for_user(session, str(user_id))
        provider = {"configured": True, "provider": r.provider, "model": r.model, "source": r.source}
    except ts.AINotConfiguredError:
        provider = {"configured": False, "provider": None, "model": None, "source": None}
    spent = await svc.run_repo.rolling_spend_usd(uuid.UUID(str(user_id)))
    return {"ai": provider, "rolling_spend_usd": round(spent, 4), "vector_only_works_without_ai": True}


# ── runs (R12) ──────────────────────────────────────────────────────────────


def _schedule(run_id: uuid.UUID, user_id: str) -> None:
    async def _runner() -> None:
        from app.database import async_session_factory
        from app.modules.ai import tenant_settings as ts

        async with async_session_factory() as bg:
            try:
                svc = AiPipelineService(bg)
                # A run started from a chat confirmation is committed by that request, maybe a moment later.
                for _ in range(20):
                    if await svc.get_run(run_id) is not None:
                        break
                    await asyncio.sleep(0.5)

                async def _resolver(uid: str):
                    return await ts.resolve_for_user(bg, uid)

                await svc.execute_run(run_id, user_id=user_id, resolver=_resolver)
                await bg.commit()
            except Exception:
                logger.exception("ai takeoff run %s failed", run_id)
                await bg.rollback()
                async with async_session_factory() as fail:
                    s2 = AiPipelineService(fail)
                    await s2.run_repo.update_fields(run_id, status="failed", failure_reason="internal_error")
                    await fail.commit()

    try:
        asyncio.create_task(_runner())  # noqa: RUF006 - detached background job
    except RuntimeError:
        logger.warning("ai takeoff run %s: no running loop", run_id)


@router.post(
    "/runs/",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(RequirePermission("takeoff.create"))],
)
async def start_run(
    body: RunStart, user_id: CurrentUserId, session: SessionDep, svc: AiPipelineService = Depends(_svc)
) -> dict[str, Any]:
    await verify_project_access(body.project_id, str(user_id), session)
    allowed, _ = ai_limiter.is_allowed(str(user_id))
    if not allowed:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="rate_limited")
    try:
        # Same calibration rule as the batch route: one page, refused when it has no scale.
        (run,) = await svc.start_runs(
            project_id=body.project_id,
            document_id=body.document_id,
            profile_key=body.profile_key,
            page_scope="current",
            current_page=body.page,
            pages=None,
            manual_scales={body.page: body.scale_pixels_per_unit},
            user_id=str(user_id),
        )
    except PipelineError as exc:
        raise _http(exc) from exc
    await session.commit()
    _schedule(run.id, str(user_id))
    return _run_view(run)


@router.post(
    "/runs/batch/",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(RequirePermission("takeoff.create"))],
)
async def start_runs(
    body: RunBatchStart, user_id: CurrentUserId, session: SessionDep, svc: AiPipelineService = Depends(_svc)
) -> dict[str, Any]:
    """Run on the pages in scope; refused with the page numbers when any of them is uncalibrated."""
    await verify_project_access(body.project_id, str(user_id), session)
    allowed, _ = ai_limiter.is_allowed(str(user_id))
    if not allowed:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="rate_limited")
    try:
        runs = await svc.start_runs(
            project_id=body.project_id,
            document_id=body.document_id,
            profile_key=body.profile_key,
            page_scope=body.page_scope,
            current_page=body.current_page,
            pages=body.pages,
            manual_scales={int(k): v for k, v in body.page_scales.items() if str(k).isdigit()},
            user_id=str(user_id),
            overrides=body.overrides,
            region=body.region,
            use_printed_scale=body.use_printed_scale,
        )
    except PipelineError as exc:
        raise _http(exc) from exc
    await session.commit()
    for run in runs:
        _schedule(run.id, str(user_id))
    return {"runs": [_run_view(r) for r in runs]}


@router.post(
    "/runs/{run_id}/send-to-boq",
    dependencies=[Depends(RequirePermission("takeoff.update")), Depends(RequirePermission("boq.update"))],
)
async def send_to_boq(
    run_id: uuid.UUID,
    body: SendToBoq,
    user_id: CurrentUserId,
    session: SessionDep,
    svc: AiPipelineService = Depends(_svc),
) -> dict[str, Any]:
    """Accepted, unlinked candidates become BOQ positions, each linked to its measurement."""
    await _run_or_404(svc, run_id, str(user_id), session)
    return await svc.send_to_boq(run_id, boq_id=body.boq_id, parent_id=body.parent_id)


@router.get("/runs/{run_id}", dependencies=[Depends(RequirePermission("takeoff.read"))])
async def get_run(
    run_id: uuid.UUID, user_id: CurrentUserId, session: SessionDep, svc: AiPipelineService = Depends(_svc)
) -> dict[str, Any]:
    return _run_view(await _run_or_404(svc, run_id, str(user_id), session))


@router.get("/runs/{run_id}/candidates/", dependencies=[Depends(RequirePermission("takeoff.read"))])
async def list_candidates(
    run_id: uuid.UUID, user_id: CurrentUserId, session: SessionDep, svc: AiPipelineService = Depends(_svc)
) -> dict[str, Any]:
    await _run_or_404(svc, run_id, str(user_id), session)
    rows = await svc.run_rows(run_id)
    return {"candidates": [_candidate_view(m) for m in rows]}


@router.post("/runs/{run_id}/accept", dependencies=[Depends(RequirePermission("takeoff.update"))])
async def accept(
    run_id: uuid.UUID,
    body: DecisionBody,
    user_id: CurrentUserId,
    session: SessionDep,
    svc: AiPipelineService = Depends(_svc),
) -> dict[str, Any]:
    await _run_or_404(svc, run_id, str(user_id), session)
    return await svc.accept(
        run_id,
        measurement_ids=body.measurement_ids,
        min_confidence=body.min_confidence,
        acknowledge_unsure=body.acknowledge_unsure,
    )


@router.post("/runs/{run_id}/reject", dependencies=[Depends(RequirePermission("takeoff.update"))])
async def reject(
    run_id: uuid.UUID,
    body: DecisionBody,
    user_id: CurrentUserId,
    session: SessionDep,
    svc: AiPipelineService = Depends(_svc),
) -> dict[str, Any]:
    await _run_or_404(svc, run_id, str(user_id), session)
    return await svc.reject(run_id, measurement_ids=body.measurement_ids)


@router.post("/runs/{run_id}/undo", dependencies=[Depends(RequirePermission("takeoff.update"))])
async def undo(
    run_id: uuid.UUID, user_id: CurrentUserId, session: SessionDep, svc: AiPipelineService = Depends(_svc)
) -> dict[str, Any]:
    await _run_or_404(svc, run_id, str(user_id), session)
    return await svc.undo_run(run_id)


@router.patch("/runs/{run_id}/candidates/{measurement_id}", dependencies=[Depends(RequirePermission("takeoff.update"))])
async def edit_candidate(
    run_id: uuid.UUID,
    measurement_id: uuid.UUID,
    body: CandidateEdit,
    user_id: CurrentUserId,
    session: SessionDep,
    svc: AiPipelineService = Depends(_svc),
) -> dict[str, Any]:
    await _run_or_404(svc, run_id, str(user_id), session)
    try:
        return await svc.edit_candidate(run_id, measurement_id, class_key=body.class_key, annotation=body.annotation)
    except PipelineError as exc:
        raise _http(exc) from exc
