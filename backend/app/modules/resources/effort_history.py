# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
"""Effort suggestions from finished work and a flat assignment feed for ERP and BI (#594 phase 4)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from statistics import median
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import and_, or_, select

from app.dependencies import (
    CurrentUserId,
    RequirePermission,
    SessionDep,
    accessible_project_ids,
)
from app.modules.resources.models import Assignment, Resource

ZERO = Decimal("0")
MIN_SAMPLES = 3
FEED_LIMIT = 1000
history_router = APIRouter(tags=["resources"])


def _days(a: Assignment) -> int:
    return max((a.end_at.date() - a.start_at.date()).days + 1, 1)


def suggest(samples: list[tuple[Decimal, int, Decimal | None]], days: int) -> dict[str, Any]:
    """samples: (actual hours, calendar days, planned hours). Suggest hours for ``days`` from the median rate."""
    rates = [a / d for a, d, _ in samples if d > 0 and a > ZERO]
    if len(rates) < MIN_SAMPLES:
        return {
            "sample_size": len(rates),
            "confidence": "none",
            "hours_per_day": None,
            "suggested_effort_h": None,
            "overrun_factor": None,
        }
    rate = Decimal(str(median(rates)))
    ratios = [a / p for a, _, p in samples if p and p > ZERO and a > ZERO]
    factor = Decimal(str(median(ratios))).quantize(Decimal("0.01")) if len(ratios) >= MIN_SAMPLES else None
    return {
        "sample_size": len(rates),
        "confidence": "high" if len(rates) >= 10 else "medium",
        "hours_per_day": rate.quantize(Decimal("0.01")),
        "suggested_effort_h": (rate * days).quantize(Decimal("0.01")),
        "overrun_factor": factor,
    }


class EffortSuggestion(BaseModel):
    sample_size: int
    confidence: str
    hours_per_day: Decimal | None = None
    suggested_effort_h: Decimal | None = None
    overrun_factor: Decimal | None = None
    basis: str


@history_router.get("/assignments/effort-suggestion", response_model=EffortSuggestion)
async def effort_suggestion(
    user_id: CurrentUserId,
    session: SessionDep,
    resource_id: uuid.UUID = Query(...),
    days: int = Query(default=5, ge=1, le=3650),
    _perm: None = Depends(RequirePermission("resources.read")),
) -> EffortSuggestion:
    """Hours a resource usually books per day, from its own completed assignments in projects the caller can reach.

    Falls back to resources of the same type when the resource has too little history of its own.
    """
    from app.modules.resources.service import ResourcesService

    res = (await session.execute(select(Resource).where(Resource.id == resource_id))).scalar_one_or_none()
    if res is None:
        raise HTTPException(status_code=404, detail={"code": "resource_not_found"})
    allowed = await accessible_project_ids(session, user_id)
    svc = ResourcesService(session)

    async def _samples(rids: Any) -> list[tuple[Decimal, int, Decimal | None]]:
        stmt = select(Assignment).where(Assignment.resource_id.in_(rids), Assignment.status == "completed")
        if allowed is not None:
            stmt = stmt.where(Assignment.project_id.in_(allowed))
        rows = (await session.execute(stmt.order_by(Assignment.end_at.desc()).limit(200))).scalars().all()
        return [((await svc.get_assignment_actual_hours(a))["actual_h"], _days(a), a.planned_effort_h) for a in rows]

    out = suggest(await _samples([resource_id]), days)
    basis = "resource"
    if out["confidence"] == "none":
        peers = select(Resource.id).where(Resource.resource_type == res.resource_type)
        out = suggest(await _samples(peers), days)
        basis = "resource_type"
    return EffortSuggestion(**out, basis=basis)


class FeedRow(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID | None
    resource_id: uuid.UUID
    activity_id: uuid.UUID | None
    status: str
    priority: int
    start_at: datetime
    end_at: datetime
    allocation_percent: int
    planned_effort_h: Decimal | None
    remaining_effort_h: Decimal | None
    actual_h: Decimal
    cost_rate: Decimal
    currency: str
    updated_at: datetime


class FeedResponse(BaseModel):
    rows: list[FeedRow]
    next_cursor: str | None = None


@history_router.get("/portfolio/feed/assignments", response_model=FeedResponse)
async def assignments_feed(
    user_id: CurrentUserId,
    session: SessionDep,
    updated_since: datetime | None = Query(default=None),
    cursor: str | None = Query(default=None),
    _perm: None = Depends(RequirePermission("resources.read")),
) -> FeedResponse:
    """Flat, incremental assignment rows for ERP and BI: ordered by update time, resumable with ``cursor``.

    Only projects the caller can reach. The cursor is the ISO time of the last row plus its id.
    """
    from app.modules.resources.service import ResourcesService

    stmt = select(Assignment).where(Assignment.project_id.is_not(None))
    allowed = await accessible_project_ids(session, user_id)
    if allowed is not None:
        stmt = stmt.where(Assignment.project_id.in_(allowed))
    if updated_since is not None:
        stmt = stmt.where(Assignment.updated_at >= _aware(updated_since))
    if cursor:
        try:
            stamp, _, last = cursor.partition("|")
            at, last_id = _aware(datetime.fromisoformat(stamp)), uuid.UUID(last)
        except ValueError:
            raise HTTPException(status_code=422, detail={"code": "cursor_invalid"}) from None
        stmt = stmt.where(or_(Assignment.updated_at > at, and_(Assignment.updated_at == at, Assignment.id > last_id)))
    stmt = stmt.order_by(Assignment.updated_at, Assignment.id).limit(FEED_LIMIT + 1)
    rows = list((await session.execute(stmt)).scalars().all())
    page = rows[:FEED_LIMIT]
    svc = ResourcesService(session)
    out = []
    for a in page:
        out.append(
            FeedRow(
                id=a.id,
                project_id=a.project_id,
                resource_id=a.resource_id,
                activity_id=a.activity_id,
                status=a.status,
                priority=a.priority,
                start_at=a.start_at,
                end_at=a.end_at,
                allocation_percent=a.allocation_percent,
                planned_effort_h=a.planned_effort_h,
                remaining_effort_h=a.remaining_effort_h,
                actual_h=(await svc.get_assignment_actual_hours(a))["actual_h"],
                cost_rate=a.cost_rate,
                currency=a.currency,
                updated_at=a.updated_at,
            )
        )
    nxt = f"{_aware(page[-1].updated_at).isoformat()}|{page[-1].id}" if len(rows) > FEED_LIMIT else None
    return FeedResponse(rows=out, next_cursor=nxt)


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
