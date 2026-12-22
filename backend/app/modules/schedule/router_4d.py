# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""4D module HTTP API (Section 6 - MVP slice).

Two routers are exported here so :mod:`app.main` can mount them under the
``/api/v2/`` surface called out in the spec:

* :data:`schedules_v2_router`         - ``/api/v2/schedules/...``
* :data:`eac_schedule_links_router`   - ``/api/v2/eac/schedule-links/...``

The router defers business logic to :mod:`service_4d`. Tenant / project
authorisation re-uses the existing helpers from the v1 schedule router.

The routes intentionally cover the MVP surface only. PMXML / MSPDI / video
export / AI auto-suggest are not wired up - see the section deliverables note
for the deferred slice list.
"""

from __future__ import annotations

import logging
import uuid
from datetime import date, datetime
from typing import Any

from fastapi import APIRouter, Body, Depends, File, HTTPException, Query, UploadFile, status
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.upload_streaming import read_upload_bounded
from app.dependencies import CurrentUserId, RequirePermission, SessionDep, verify_project_access
from app.modules.schedule.models import (
    EAC_LINK_MODES,
    Activity,
    EacScheduleLink,
    Schedule,
)
from app.modules.schedule.schemas import _iso_day
from app.modules.schedule.service_4d import (
    EacScheduleLinkService,
    ScheduleDashboardService,
    ScheduleProgressService,
    ScheduleSnapshotService,
    import_schedule_csv,
)

# Largest upload read into memory; the global body limit is far too high for this.
_MAX_4D_LINK_CSV_BYTES = 50 * 1024 * 1024

logger = logging.getLogger(__name__)


schedules_v2_router = APIRouter(prefix="/schedules", tags=["4D Schedules"])
eac_schedule_links_router = APIRouter(prefix="/eac/schedule-links", tags=["4D EAC Schedule Links"])


# ── Pydantic schemas (router-local - kept here to avoid bloating the v1 module) ──


class EacScheduleLinkCreate(BaseModel):
    """Body for POST /api/v2/eac/schedule-links."""

    model_config = ConfigDict(extra="forbid")

    task_id: uuid.UUID
    rule_id: uuid.UUID | None = None
    predicate_json: dict[str, Any] | None = None
    mode: str = Field(default="partial_match")
    model_version_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _ensure_selector(self) -> EacScheduleLinkCreate:
        if self.rule_id is None and self.predicate_json is None:
            raise ValueError("either rule_id or predicate_json is required")
        if self.mode not in EAC_LINK_MODES:
            raise ValueError(f"mode must be one of {EAC_LINK_MODES}, got {self.mode!r}")
        return self


class EacScheduleLinkResponse(BaseModel):
    """Slim response payload for an :class:`EacScheduleLink`."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    task_id: uuid.UUID
    rule_id: uuid.UUID | None
    predicate_json: dict[str, Any] | None
    mode: str
    matched_element_count: int
    last_resolved_at: datetime | None


class DryRunRequest(BaseModel):
    """Body for POST /api/v2/eac/schedule-links/{id}:dry-run."""

    model_version_id: uuid.UUID | None = None


class DryRunResponse(BaseModel):
    matched_element_ids: list[str]
    matched_count: int


class CsvImportResponse(BaseModel):
    activities_created: int
    activities_failed: int
    warnings: list[str] = Field(default_factory=list)


class ProgressEntryRequest(BaseModel):
    progress_percent: float = Field(..., ge=0.0, le=100.0)
    notes: str | None = Field(default=None, max_length=4000)
    photo_attachment_ids: list[str] = Field(default_factory=list)
    geolocation: dict[str, Any] | None = None
    device: str = Field(default="desktop")
    actual_start_date: str | None = None
    actual_finish_date: str | None = None

    @field_validator("actual_start_date", "actual_finish_date", mode="after")
    @classmethod
    def _dates_are_iso(cls, value: str | None, info: Any) -> str | None:
        return _iso_day(value, field=info.field_name)

    @model_validator(mode="after")
    def _finish_not_before_start(self) -> ProgressEntryRequest:
        if self.actual_start_date and self.actual_finish_date and self.actual_finish_date < self.actual_start_date:
            raise ValueError("actual_finish_date must not be before actual_start_date")
        return self


class ProgressEntryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    task_id: uuid.UUID
    recorded_at: datetime
    progress_percent: float
    notes: str | None
    device: str
    actual_start_date: str | None
    actual_finish_date: str | None


class SnapshotResponse(BaseModel):
    """As-of-date status map for every BIM element linked to a schedule.

    ``elements`` maps each resolved element id to its derived status
    (``not_started`` / ``in_progress`` / ``completed``) on ``as_of_date``.
    """

    schedule_id: uuid.UUID
    as_of_date: str
    model_version_id: uuid.UUID | None = None
    elements: dict[str, str] = Field(default_factory=dict)


class SnapshotCostResponse(BaseModel):
    """Cost at ``as_of_date`` next to the elements that carry it (5D).

    Money is Decimal-as-string in ``currency``. ``elements`` holds the largest
    500 by planned cost; the remainder is summed into ``other_elements_cost``,
    so ``sum(elements) + other_elements_cost + unlinked_cost == totals.bac``
    to the minor unit. ``unlinked_cost`` is budget no element can carry.
    """

    schedule_id: uuid.UUID
    as_of_date: str
    model_version_id: uuid.UUID | None = None
    currency: str = ""
    has_cost_data: bool = False
    totals: dict[str, str] = Field(default_factory=dict)
    spi: float | None = None
    cpi: float | None = None
    by_status: dict[str, dict[str, Any]] = Field(default_factory=dict)
    elements: dict[str, dict[str, Any]] = Field(default_factory=dict)
    elements_total: int = 0
    other_elements_cost: str = "0"
    unlinked_cost: str = "0"
    coverage_pct: float = 0.0
    coverage_low: bool = False


class CostCurveResponse(BaseModel):
    """Cumulative planned cost sampled over the schedule span (5D overlay mini S-curve).

    Money is Decimal-as-string in ``currency``; ``points`` is empty when the schedule has no cost data.
    """

    schedule_id: uuid.UUID
    currency: str = ""
    has_cost_data: bool = False
    bac: str = "0"
    points: list[dict[str, str]] = Field(default_factory=list)


class DashboardResponse(BaseModel):
    """Planned-vs-actual (EVM) dashboard for a schedule on ``as_of_date``.

    The money inside ``s_curve_data`` (each point's ``planned_value`` /
    ``earned_value`` / ``actual_cost``) and ``by_wbs`` (each bucket's
    ``planned_value`` / ``earned_value`` / ``actual_cost``) is emitted as the
    platform Decimal-as-string wire contract; those fields live in ``Any``-typed
    containers so the strings pass through pydantic unchanged (nothing here
    re-coerces money back to float). ``overall_progress_percent`` and the
    ``spi`` / ``cpi`` indices stay numbers (percent / dimensionless ratios);
    ``spi`` / ``cpi`` are ``None`` when the schedule carries no cost data
    (division by zero is undefined, not zero). ``currency`` is the ISO code
    every money field above is denominated in and rounded to, blank when the
    project has no currency set; it is never guessed. Mirrors
    :meth:`ScheduleDashboardService.dashboard` -> ``DashboardResult.to_json``.
    """

    schedule_id: str
    as_of_date: str
    overall_progress_percent: float = 0.0
    spi: float | None = None
    cpi: float | None = None
    s_curve_data: list[dict[str, Any]] = Field(default_factory=list)
    by_wbs: dict[str, dict[str, Any]] = Field(default_factory=dict)
    activity_count: int = 0
    has_cost_data: bool = False
    currency: str = ""


# ── Helpers ────────────────────────────────────────────────────────────────


def _link_to_response(link: EacScheduleLink) -> EacScheduleLinkResponse:
    return EacScheduleLinkResponse(
        id=link.id,
        task_id=link.task_id,
        rule_id=link.rule_id,
        predicate_json=link.predicate_json,
        mode=link.mode,
        matched_element_count=link.matched_element_count,
        last_resolved_at=link.last_resolved_at,
    )


def _parse_as_of(as_of_date: str | None) -> date:
    if not as_of_date:
        return date.today()
    try:
        return date.fromisoformat(as_of_date[:10])
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"as_of_date must be ISO YYYY-MM-DD, got {as_of_date!r}",
        ) from exc


async def _verify_schedule_access(session: SessionDep, schedule_id: uuid.UUID, user_id: str) -> Schedule:
    """Load a schedule and verify the caller owns its project. Admins bypass.

    Returns HTTP 404 on both "schedule missing" and "access denied" so the
    schedule_id can't be enumerated by a foreign tenant, mirroring
    ``_verify_schedule_owner`` in the v1 router.
    """
    schedule = await session.get(Schedule, schedule_id)
    if schedule is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Schedule {schedule_id} not found",
        )
    await verify_project_access(schedule.project_id, user_id, session)
    return schedule


async def _verify_model_in_project(session: SessionDep, schedule: Schedule, model_version_id: uuid.UUID | None) -> None:
    """404 unless the BIM model belongs to the schedule's project (no cross-project element leak)."""
    if model_version_id is None:
        return
    from app.modules.bim_hub.models import BIMModel

    model = await session.get(BIMModel, model_version_id)
    if model is None or model.project_id != schedule.project_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Model {model_version_id} not found",
        )


async def _verify_task_access(session: SessionDep, task_id: uuid.UUID, user_id: str) -> Activity:
    """Load an activity and verify the caller owns its schedule's project.

    Returns HTTP 404 on both "task missing" and "access denied" so a foreign
    tenant cannot enumerate or mutate activities they do not own.
    """
    activity = await session.get(Activity, task_id)
    if activity is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Activity {task_id} not found",
        )
    await _verify_schedule_access(session, activity.schedule_id, user_id)
    return activity


async def _verify_link_access(session: SessionDep, link: EacScheduleLink, user_id: str) -> None:
    """Verify the caller owns the project behind ``link`` via its task -> schedule."""
    await _verify_task_access(session, link.task_id, user_id)


# ── Schedules v2 router ────────────────────────────────────────────────────


@schedules_v2_router.post(
    "/{schedule_id}/import",
    response_model=CsvImportResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(RequirePermission("schedule.update"))],
)
async def import_schedule(
    schedule_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    file: UploadFile = File(...),
) -> CsvImportResponse:
    """Import a CSV schedule (FR-6.1, MVP).

    PMXML / MSPDI / Excel parsing is not wired up in this slice; clients
    should pre-convert to the canonical CSV column set or use the existing
    v1 import endpoints for those formats.
    """
    await _verify_schedule_access(session, schedule_id, user_id)
    if not file.filename or not file.filename.lower().endswith(".csv"):
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="Only CSV uploads are supported in this MVP slice. Use the v1 endpoints for PMXML/MSPDI.",
        )
    raw = await read_upload_bounded(file, _MAX_4D_LINK_CSV_BYTES, what="File")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("utf-8", errors="replace")

    try:
        outcome = await import_schedule_csv(session, schedule_id=schedule_id, csv_text=text)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc

    await session.commit()
    return CsvImportResponse(
        activities_created=outcome.activities_created,
        activities_failed=outcome.activities_failed,
        warnings=outcome.warnings,
    )


@schedules_v2_router.post(
    "/tasks/{task_id}/progress",
    response_model=ProgressEntryResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(RequirePermission("schedule.update"))],
)
async def record_progress(
    task_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    body: ProgressEntryRequest = Body(...),
) -> ProgressEntryResponse:
    """Append a progress entry to ``task_id`` and roll forward the activity."""
    await _verify_task_access(session, task_id, user_id)
    service = ScheduleProgressService(session)
    try:
        entry = await service.record(
            task_id=task_id,
            progress_percent=body.progress_percent,
            notes=body.notes,
            photo_attachment_ids=body.photo_attachment_ids,
            geolocation=body.geolocation,
            device=body.device,
            recorded_by_user_id=uuid.UUID(user_id) if user_id else None,
            actual_start_date=body.actual_start_date,
            actual_finish_date=body.actual_finish_date,
        )
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc

    await session.commit()
    await session.refresh(entry)
    return ProgressEntryResponse(
        id=entry.id,
        task_id=entry.task_id,
        recorded_at=entry.recorded_at,
        progress_percent=float(entry.progress_percent),
        notes=entry.notes,
        device=entry.device,
        actual_start_date=entry.actual_start_date,
        actual_finish_date=entry.actual_finish_date,
    )


@schedules_v2_router.get(
    "/tasks/{task_id}/progress-history",
    response_model=list[ProgressEntryResponse],
    dependencies=[Depends(RequirePermission("schedule.read"))],
)
async def list_progress_history(
    task_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
) -> list[ProgressEntryResponse]:
    """Return the append-only progress history for ``task_id``."""
    await _verify_task_access(session, task_id, user_id)
    service = ScheduleProgressService(session)
    entries = await service.history(task_id)
    return [
        ProgressEntryResponse(
            id=e.id,
            task_id=e.task_id,
            recorded_at=e.recorded_at,
            progress_percent=float(e.progress_percent),
            notes=e.notes,
            device=e.device,
            actual_start_date=e.actual_start_date,
            actual_finish_date=e.actual_finish_date,
        )
        for e in entries
    ]


@schedules_v2_router.get(
    "/{schedule_id}/snapshot",
    response_model=SnapshotResponse,
    dependencies=[Depends(RequirePermission("schedule.read"))],
)
async def get_snapshot(
    schedule_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    as_of_date: str | None = Query(default=None),
    model_version_id: uuid.UUID | None = Query(default=None),
) -> SnapshotResponse:
    """Return ``{element_id: status}`` for every linked element on ``as_of_date``."""
    schedule = await _verify_schedule_access(session, schedule_id, user_id)
    await _verify_model_in_project(session, schedule, model_version_id)
    target = _parse_as_of(as_of_date)
    service = ScheduleSnapshotService(session)
    statuses = await service.snapshot(schedule_id, target, model_version_id)
    return SnapshotResponse(
        schedule_id=schedule_id,
        as_of_date=target.isoformat(),
        model_version_id=model_version_id,
        elements=statuses,
    )


@schedules_v2_router.get(
    "/{schedule_id}/snapshot-cost",
    response_model=SnapshotCostResponse,
    dependencies=[Depends(RequirePermission("schedule.read"))],
)
async def get_snapshot_cost(
    schedule_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    as_of_date: str | None = Query(default=None),
    model_version_id: uuid.UUID | None = Query(default=None),
) -> SnapshotCostResponse:
    """Return PV/EV/AC/BAC at ``as_of_date`` and the cost carried by each linked element."""
    from app.modules.schedule.snapshot_cost import COVERAGE_LOW_PCT

    schedule = await _verify_schedule_access(session, schedule_id, user_id)
    await _verify_model_in_project(session, schedule, model_version_id)
    target = _parse_as_of(as_of_date)
    data = await ScheduleSnapshotService(session).cost_snapshot(schedule_id, target, model_version_id)

    def money_row(row: dict[str, Any]) -> dict[str, Any]:
        return {k: (str(v) if not isinstance(v, (str, int)) else v) for k, v in row.items()}

    return SnapshotCostResponse(
        schedule_id=schedule_id,
        as_of_date=target.isoformat(),
        model_version_id=model_version_id,
        currency=data["currency"],
        has_cost_data=data["has_cost_data"],
        totals={k: str(v) for k, v in data["totals"].items()},
        spi=data["spi"],
        cpi=data["cpi"],
        by_status={k: money_row(v) for k, v in data["by_status"].items()},
        elements={k: money_row(v) for k, v in data["elements"].items()},
        elements_total=data["elements_total"],
        other_elements_cost=str(data["other_elements_cost"]),
        unlinked_cost=str(data["unlinked_cost"]),
        coverage_pct=data["coverage_pct"],
        coverage_low=data["has_cost_data"] and data["coverage_pct"] < COVERAGE_LOW_PCT,
    )


@schedules_v2_router.get(
    "/{schedule_id}/snapshot-cost/curve",
    response_model=CostCurveResponse,
    dependencies=[Depends(RequirePermission("schedule.read"))],
)
async def get_snapshot_cost_curve(
    schedule_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
) -> CostCurveResponse:
    """Return the cumulative planned cost over the schedule span, consistent with ``snapshot-cost``."""
    from sqlalchemy import select

    from app.modules.schedule.cost_curve import build_cost_curve
    from app.modules.schedule.service_4d import resolve_schedule_currency

    await _verify_schedule_access(session, schedule_id, user_id)
    activities = list(
        (await session.execute(select(Activity).where(Activity.schedule_id == schedule_id))).scalars().all()
    )
    currency = await resolve_schedule_currency(session, schedule_id)
    data = build_cost_curve(activities, currency)
    return CostCurveResponse(
        schedule_id=schedule_id,
        currency=currency,
        has_cost_data=data["has_cost_data"],
        bac=str(data["bac"]),
        points=[{"date": p["date"], "pv": str(p["pv"])} for p in data["points"]],
    )


@schedules_v2_router.get(
    "/{schedule_id}/dashboard",
    response_model=DashboardResponse,
    dependencies=[Depends(RequirePermission("schedule.read"))],
)
async def get_dashboard(
    schedule_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    as_of_date: str | None = Query(default=None),
) -> DashboardResponse:
    """Return the planned-vs-actual dashboard for ``schedule_id``."""
    await _verify_schedule_access(session, schedule_id, user_id)
    target = _parse_as_of(as_of_date)
    service = ScheduleDashboardService(session)
    result = await service.dashboard(schedule_id, target)
    return DashboardResponse(**result.to_json())


# ── EAC schedule links router ──────────────────────────────────────────────


@eac_schedule_links_router.post(
    "",
    response_model=EacScheduleLinkResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(RequirePermission("schedule.update"))],
)
async def create_link(
    session: SessionDep,
    user_id: CurrentUserId,
    body: EacScheduleLinkCreate = Body(...),
) -> EacScheduleLinkResponse:
    """Create an EAC schedule link and run a dry-run for the cached count."""
    activity = await _verify_task_access(session, body.task_id, user_id)
    schedule = await session.get(Schedule, activity.schedule_id)
    await _verify_model_in_project(session, schedule, body.model_version_id)

    service = EacScheduleLinkService(session)
    try:
        link, _ = await service.create(
            task_id=body.task_id,
            rule_id=body.rule_id,
            predicate_json=body.predicate_json,
            mode=body.mode,
            updated_by_user_id=uuid.UUID(user_id) if user_id else None,
            model_version_id=body.model_version_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc

    await session.commit()
    await session.refresh(link)
    return _link_to_response(link)


@eac_schedule_links_router.get(
    "/{link_id}",
    response_model=EacScheduleLinkResponse,
    dependencies=[Depends(RequirePermission("schedule.read"))],
)
async def get_link(
    link_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
) -> EacScheduleLinkResponse:
    service = EacScheduleLinkService(session)
    link = await service.get(link_id)
    if link is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Link {link_id} not found",
        )
    await _verify_link_access(session, link, user_id)
    return _link_to_response(link)


@eac_schedule_links_router.delete(
    "/{link_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(RequirePermission("schedule.update"))],
)
async def delete_link(
    link_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
) -> None:
    service = EacScheduleLinkService(session)
    link = await service.get(link_id)
    if link is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Link {link_id} not found",
        )
    await _verify_link_access(session, link, user_id)
    await service.delete(link_id)
    await session.commit()


@eac_schedule_links_router.post(
    "/{link_id}:dry-run",
    response_model=DryRunResponse,
    dependencies=[Depends(RequirePermission("schedule.update"))],
)
async def dry_run_link(
    link_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    body: DryRunRequest = Body(default_factory=DryRunRequest),
) -> DryRunResponse:
    """Re-resolve a saved link's selector - no DB writes other than caching."""
    service = EacScheduleLinkService(session)
    link = await service.get(link_id)
    if link is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Link {link_id} not found",
        )
    activity = await _verify_task_access(session, link.task_id, user_id)
    schedule = await session.get(Schedule, activity.schedule_id)
    await _verify_model_in_project(session, schedule, body.model_version_id)
    outcome = await service.dry_run(link, body.model_version_id)
    link.matched_element_count = outcome.matched_count
    await session.commit()
    return DryRunResponse(
        matched_element_ids=outcome.matched_element_ids,
        matched_count=outcome.matched_count,
    )


__all__ = [
    "eac_schedule_links_router",
    "schedules_v2_router",
]
