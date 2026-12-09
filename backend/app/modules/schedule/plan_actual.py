# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Plan vs actual per activity at a date (``GET /api/v2/schedules/{id}/plan-actual``).

Planned progress is linear over the activity's planned dates. Actual progress is the
latest recorded progress entry on or before the date; an activity that has no entries
falls back to its stored progress gated by its recorded actual dates. The critical flag
is the one the CPM run persisted on the activity, so this module never re-solves the network.
"""

from __future__ import annotations

import uuid
from datetime import date

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.dependencies import CurrentUserId, RequirePermission, SessionDep
from app.modules.schedule.models import Activity, EacScheduleLink, ScheduleProgressEntry
from app.modules.schedule.router_4d import _parse_as_of, _verify_model_in_project, _verify_schedule_access
from app.modules.schedule import service_4d
from app.modules.schedule.service_4d import DefaultEacResolver, _parse_iso

# Percentage points of lag or lead that still count as on track.
TOLERANCE_PCT = 5.0

STATE_NOT_STARTED = "not_started"
STATE_ON_TRACK = "on_track"
STATE_LATE = "late"
STATE_AHEAD = "ahead"

plan_actual_router = APIRouter(prefix="/schedules", tags=["4D Schedules"])


def planned_pct(start: date | None, end: date | None, as_of: date) -> float:
    """Linear planned progress at ``as_of`` over the inclusive planned window."""
    if start is None or end is None or end < start:
        return 100.0 if end is not None and as_of >= end else 0.0
    if as_of < start:
        return 0.0
    if as_of >= end:
        return 100.0
    return ((as_of - start).days + 1) / ((end - start).days + 1) * 100.0


def actual_pct(
    stored_pct: float,
    actual_start: date | None,
    actual_end: date | None,
    entries: list[tuple[date, float]],
    as_of: date,
) -> float:
    """Recorded progress at ``as_of``; ``entries`` are ``(recorded date, percent)``."""
    if entries:
        seen = [(d, p) for d, p in entries if d <= as_of]
        return max(seen, key=lambda e: e[0])[1] if seen else 0.0
    if actual_end is not None and as_of >= actual_end and stored_pct >= 100.0:
        return 100.0
    if actual_start is not None and as_of < actual_start:
        return 0.0
    if actual_end is not None and as_of < actual_end and stored_pct >= 100.0:
        return 0.0
    return stored_pct


def classify(planned: float, actual: float) -> str:
    if planned <= 0.0 and actual <= 0.0:
        return STATE_NOT_STARTED
    variance = actual - planned
    if variance <= -TOLERANCE_PCT:
        return STATE_LATE
    if variance >= TOLERANCE_PCT:
        return STATE_AHEAD
    return STATE_ON_TRACK


class PlanActualActivity(BaseModel):
    id: uuid.UUID
    name: str
    wbs_code: str
    planned_start: str | None
    planned_end: str | None
    actual_start: str | None
    actual_end: str | None
    planned_pct: float
    actual_pct: float
    variance_pct: float
    state: str
    critical: bool
    total_float: int | None = None
    element_ids: list[str] = Field(default_factory=list)


class PlanActualResponse(BaseModel):
    schedule_id: uuid.UUID
    as_of_date: str
    model_version_id: uuid.UUID | None = None
    has_cpm: bool
    activities: list[PlanActualActivity] = Field(default_factory=list)


def _f(value: str | None) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


@plan_actual_router.get(
    "/{schedule_id}/plan-actual",
    response_model=PlanActualResponse,
    dependencies=[Depends(RequirePermission("schedule.read"))],
)
async def get_plan_actual(
    schedule_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    as_of_date: str | None = Query(default=None),
    model_version_id: uuid.UUID | None = Query(default=None),
) -> PlanActualResponse:
    """Planned and actual progress, variance state and critical flag per activity on ``as_of_date``."""
    schedule = await _verify_schedule_access(session, schedule_id, user_id)
    await _verify_model_in_project(session, schedule, model_version_id)
    target = _parse_as_of(as_of_date)

    activities = list(
        (
            await session.execute(
                select(Activity)
                .where(Activity.schedule_id == schedule_id)
                .order_by(Activity.sort_order, Activity.wbs_code)
            )
        )
        .scalars()
        .all()
    )
    ids = [a.id for a in activities]
    entries: dict[uuid.UUID, list[tuple[date, float]]] = {}
    elements: dict[uuid.UUID, list[str]] = {}
    if ids:
        for task_id, recorded_at, pct in (
            await session.execute(
                select(
                    ScheduleProgressEntry.task_id,
                    ScheduleProgressEntry.recorded_at,
                    ScheduleProgressEntry.progress_percent,
                ).where(ScheduleProgressEntry.task_id.in_(ids))
            )
        ).all():
            entries.setdefault(task_id, []).append((recorded_at.date(), float(pct)))
        loaded: dict[uuid.UUID | None, list[dict]] = {}

        async def _load_once(sess, *, model_version_id):
            # The model is the same for every link; load it once, not per link.
            if model_version_id not in loaded:
                loaded[model_version_id] = await service_4d._default_element_loader(
                    sess, model_version_id=model_version_id
                )
            return loaded[model_version_id]

        resolver = DefaultEacResolver(session, element_loader=_load_once)
        links = (await session.execute(select(EacScheduleLink).where(EacScheduleLink.task_id.in_(ids)))).scalars().all()
        for link in links:
            if link.mode == "excluded":
                continue
            resolved = await resolver.resolve(
                rule_id=link.rule_id, predicate_json=link.predicate_json, model_version_id=model_version_id
            )
            elements.setdefault(link.task_id, []).extend(resolved)

    out: list[PlanActualActivity] = []
    for a in activities:
        start, end = _parse_iso(a.start_date), _parse_iso(a.end_date)
        plan = planned_pct(start, end, target)
        actual = actual_pct(
            _f(a.progress_pct), _parse_iso(a.actual_start), _parse_iso(a.actual_end), entries.get(a.id, []), target
        )
        out.append(
            PlanActualActivity(
                id=a.id,
                name=a.name,
                wbs_code=a.wbs_code,
                planned_start=a.start_date,
                planned_end=a.end_date,
                actual_start=a.actual_start,
                actual_end=a.actual_end,
                planned_pct=round(plan, 2),
                actual_pct=round(actual, 2),
                variance_pct=round(actual - plan, 2),
                state=classify(plan, actual),
                critical=bool(a.is_critical),
                total_float=a.total_float,
                element_ids=list(dict.fromkeys(elements.get(a.id, []))),
            )
        )
    return PlanActualResponse(
        schedule_id=schedule_id,
        as_of_date=target.isoformat(),
        model_version_id=model_version_id,
        has_cpm=any(a.total_float is not None for a in activities),
        activities=out,
    )
