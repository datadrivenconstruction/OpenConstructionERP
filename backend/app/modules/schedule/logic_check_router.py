# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Model-derived logic check over HTTP (``/api/v2/schedules/{id}/logic-check``).

``GET`` runs :func:`spatial_logic.check_logic` for one schedule against one
model of the same project and returns the findings grouped by room. ``POST
.../propose`` turns one finding into a ``schedule.add_link`` proposal, which
the person reviews, applies or undoes through the proposal gate.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from collections import OrderedDict
from datetime import date, datetime

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError

from app.dependencies import CurrentUserId, RequirePermission, SessionDep
from app.modules.schedule.element_identity import category_text
from app.modules.schedule.router_4d import _verify_model_in_project, _verify_schedule_access
from app.modules.schedule.spatial_logic import (
    ActivityWindow,
    Box,
    Element,
    Finding,
    ModelPairs,
    check_pairs_capped,
    derive_pairs,
    metres_per_unit,
    schedule_edges,
)

logic_check_router = APIRouter(prefix="/schedules", tags=["4D Schedules"])

MAX_FINDINGS = 2000


class FindingOut(BaseModel):
    key: str
    kind: str
    rule: str
    room: str
    room_id: str
    predecessor_activity_id: str
    successor_activity_id: str
    predecessor_activity_name: str
    successor_activity_name: str
    predecessor_finish: str | None
    successor_start: str | None
    days_early: int
    confidence: float
    element_pairs: int
    examples: list[tuple[str, str]]


class RoomSummary(BaseModel):
    room: str  # display label
    room_id: str  # stable key: review marks are stored under it
    conflicts: int
    missing: int


class ReviewedRoom(BaseModel):
    room: str
    reviewed_by: uuid.UUID | None
    reviewed_by_name: str | None
    reviewed_at: datetime


class LogicCheckResponse(BaseModel):
    schedule_id: uuid.UUID
    model_version_id: uuid.UUID
    findings: list[FindingOut]
    total_findings: int
    truncated: bool = False  # more findings exist than the payload carries (see total_findings)
    rooms: list[RoomSummary]
    elements: int
    linked_elements: int
    elapsed_ms: int
    model_pass_cached: bool
    skipped_elements: int = 0  # boxes too large to analyse (see spatial_logic.MAX_BOX_CELLS)
    reviewed: list[ReviewedRoom]


class ReviewMarkRequest(BaseModel):
    model_version_id: uuid.UUID
    room: str = Field(max_length=255)  # display label: the key marks had before rooms got ids, still accepted
    room_id: str | None = Field(default=None, max_length=255)
    reviewed: bool = True

    @field_validator("room")
    @classmethod
    def _room_not_blank(cls, v: str) -> str:
        # Kept verbatim (edge spaces are part of the key the findings carry), but never empty.
        if not v.strip():
            raise ValueError("room must not be blank")
        return v


# Upper bound on marked rooms per (schedule, model): a team never has more rooms than this, and it stops a
# caller from growing the table and the audit log without limit.
MAX_REVIEWED_ROOMS = 5000


# Model pairs depend only on geometry: cached per model version so a schedule
# change re-checks in the cheap pass. Small LRU: each entry holds a few arrays.
_PAIRS_CACHE: OrderedDict[tuple, ModelPairs] = OrderedDict()
_PAIRS_CACHE_SIZE = 4


def pairs_cache_key(model_id: object, count: int, model: object, el_updated: object, el_created: object) -> tuple:
    """Changes whenever elements are added, removed, re-uploaded or edited, not only when the model row is touched."""
    return (str(model_id), count, str(getattr(model, "updated_at", "")), str(el_updated), str(el_created))


def _cached_pairs(key: tuple) -> ModelPairs | None:
    hit = _PAIRS_CACHE.get(key)
    if hit is not None:
        _PAIRS_CACHE.move_to_end(key)
    return hit


_PAIRS_LOCKS: dict[tuple, asyncio.Lock] = {}


async def single_flight_pairs(key: tuple, build) -> tuple[ModelPairs, bool]:  # noqa: ANN001
    """Return cached pairs or run ``build`` once per key; concurrent callers wait for that one run."""
    hit = _cached_pairs(key)
    if hit is not None:
        return hit, True
    lock = _PAIRS_LOCKS.setdefault(key, asyncio.Lock())
    async with lock:
        hit = _cached_pairs(key)
        if hit is not None:
            return hit, True
        pairs = await build()
        _store_pairs(key, pairs)
        _PAIRS_LOCKS.pop(key, None)
        return pairs, False


def _build_pairs(el_rows: list, declared: object) -> ModelPairs:
    elements = [Element(str(i), t, Box.parse(b), s, n) for i, t, b, s, n in el_rows]
    scale = metres_per_unit(elements, declared if isinstance(declared, str) else None)
    return derive_pairs(elements, scale)


def _store_pairs(key: tuple, pairs: ModelPairs) -> None:
    _PAIRS_CACHE[key] = pairs
    _PAIRS_CACHE.move_to_end(key)
    while len(_PAIRS_CACHE) > _PAIRS_CACHE_SIZE:
        _PAIRS_CACHE.popitem(last=False)


async def _reviewed(session, schedule_id: uuid.UUID, model_id: uuid.UUID) -> list[ReviewedRoom]:  # noqa: ANN001
    from app.modules.schedule.logic_review_models import ScheduleLogicReview
    from app.modules.users.models import User

    rows = (
        await session.execute(
            select(
                ScheduleLogicReview.room,
                ScheduleLogicReview.reviewed_by,
                User.full_name,
                ScheduleLogicReview.reviewed_at,
            )
            .outerjoin(User, User.id == ScheduleLogicReview.reviewed_by)
            .where(ScheduleLogicReview.schedule_id == schedule_id, ScheduleLogicReview.model_id == model_id)
            .order_by(ScheduleLogicReview.reviewed_at)
        )
    ).all()
    return [ReviewedRoom(room=r, reviewed_by=b, reviewed_by_name=n, reviewed_at=a) for r, b, n, a in rows]


class ProposeLinkRequest(BaseModel):
    predecessor_activity_id: uuid.UUID
    successor_activity_id: uuid.UUID
    rationale: str | None = Field(default=None, max_length=500)


class ProposeLinkResponse(BaseModel):
    action_id: uuid.UUID
    status: str


def _day(value: object) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10]) if value else None
    except ValueError:
        return None


def _out(f: Finding) -> FindingOut:
    return FindingOut(
        key=f.key,
        kind=f.kind,
        rule=f.rule,
        room=f.room,
        room_id=f.room_id or f.room,
        predecessor_activity_id=f.predecessor_activity_id,
        successor_activity_id=f.successor_activity_id,
        predecessor_activity_name=f.predecessor_activity_name,
        successor_activity_name=f.successor_activity_name,
        predecessor_finish=f.predecessor_finish,
        successor_start=f.successor_start,
        days_early=f.days_early,
        confidence=f.confidence,
        element_pairs=f.element_pairs,
        examples=f.examples,
    )


def _rooms(counts: dict[str, tuple[int, int]], labels: dict[str, str]) -> list[RoomSummary]:
    out = [RoomSummary(room=labels.get(r, r), room_id=r, conflicts=c[0], missing=c[1]) for r, c in counts.items()]
    out.sort(key=lambda r: (-r.conflicts, -r.missing, r.room, r.room_id))
    return out


@logic_check_router.get(
    "/{schedule_id}/logic-check",
    response_model=LogicCheckResponse,
    dependencies=[Depends(RequirePermission("schedule.read"))],
)
async def get_logic_check(
    schedule_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    model_version_id: uuid.UUID = Query(...),
) -> LogicCheckResponse:
    """Findings where the model's physical order and the schedule disagree."""
    from app.modules.bim_hub.models import BIMElement
    from app.modules.schedule.models import Activity, ScheduleRelationship

    schedule = await _verify_schedule_access(session, schedule_id, user_id)
    await _verify_model_in_project(session, schedule, model_version_id)
    started = time.perf_counter()

    act_rows = (
        await session.execute(
            select(
                Activity.id,
                Activity.name,
                Activity.start_date,
                Activity.end_date,
                Activity.bim_element_ids,
                Activity.activity_type,
                Activity.dependencies,
            ).where(Activity.schedule_id == schedule_id)
        )
    ).all()
    activities: dict[str, ActivityWindow] = {}
    element_activities: dict[str, list[str]] = {}
    for aid, name, start, end, element_ids, _kind, _deps in act_rows:
        key = str(aid)
        activities[key] = ActivityWindow(key, str(name or ""), _day(start), _day(end))
        if isinstance(element_ids, list):
            for el in element_ids:
                element_activities.setdefault(str(el), []).append(key)

    from app.modules.bim_hub.models import BIMModel

    model = await session.get(BIMModel, model_version_id)
    count, el_updated, el_created = (
        await session.execute(
            select(func.count(), func.max(BIMElement.updated_at), func.max(BIMElement.created_at)).where(
                BIMElement.model_id == model_version_id
            )
        )
    ).one()
    cache_key = pairs_cache_key(model_version_id, int(count), model, el_updated, el_created)
    async def _build() -> ModelPairs:
        el_rows = (
            await session.execute(
                select(
                    BIMElement.id,
                    BIMElement.element_type,
                    BIMElement.bounding_box,
                    BIMElement.storey,
                    BIMElement.name,
                    BIMElement.properties["ifc_class"].as_string(),
                ).where(BIMElement.model_id == model_version_id)
            )
        ).all()
        # Design rows carry a free-form type ("Wand", "Raum") but always an IFC class: roles read both.
        el_rows = [(i, category_text(t, c), b, s, n) for i, t, b, s, n, c in el_rows]
        meta = getattr(model, "metadata_", None) or {}
        declared = meta.get("units") if isinstance(meta, dict) else None
        return await asyncio.to_thread(_build_pairs, el_rows, declared)

    pairs, cached = await single_flight_pairs(cache_key, _build)
    rel_rows = (
        await session.execute(
            select(
                ScheduleRelationship.predecessor_id,
                ScheduleRelationship.successor_id,
                ScheduleRelationship.relationship_type,
                ScheduleRelationship.lag_days,
            ).where(ScheduleRelationship.schedule_id == schedule_id)
        )
    ).all()
    relationships = schedule_edges(
        [(str(p), str(s), t, lag) for p, s, t, lag in rel_rows],
        [(str(r[0]), r[5], r[6]) for r in act_rows],
    )

    result = await asyncio.to_thread(
        check_pairs_capped, pairs, element_activities, activities, relationships, MAX_FINDINGS
    )
    linked = sum(1 for e in pairs.ids if e in element_activities)
    return LogicCheckResponse(
        schedule_id=schedule_id,
        model_version_id=model_version_id,
        findings=[_out(f) for f in result.findings],
        total_findings=result.total,
        truncated=result.total > len(result.findings),
        rooms=_rooms(result.room_counts, result.room_labels),
        elements=int(count),
        linked_elements=linked,
        elapsed_ms=int((time.perf_counter() - started) * 1000),
        model_pass_cached=cached,
        skipped_elements=pairs.skipped,
        reviewed=await _reviewed(session, schedule_id, model_version_id),
    )


@logic_check_router.post(
    "/{schedule_id}/logic-check/propose",
    response_model=ProposeLinkResponse,
    status_code=201,
    dependencies=[Depends(RequirePermission("schedule.read"))],
)
async def propose_link(
    schedule_id: uuid.UUID,
    body: ProposeLinkRequest,
    session: SessionDep,
    user_id: CurrentUserId,
) -> ProposeLinkResponse:
    """Store a finish-to-start link proposal; applying it needs ``schedule.update``."""
    from app.modules.erp_chat.actions.base import ActionError
    from app.modules.erp_chat.actions.service import ChatActionService
    from app.modules.schedule.models import Activity

    schedule = await _verify_schedule_access(session, schedule_id, user_id)
    wanted = {body.predecessor_activity_id, body.successor_activity_id}
    in_schedule = (
        await session.execute(
            select(Activity.id).where(Activity.id.in_(wanted), Activity.schedule_id == schedule_id)
        )
    ).scalars().all()
    if len(set(in_schedule)) != len(wanted):
        from app.modules.schedule.service import coded_http_error

        raise coded_http_error(
            404, "schedule_activity_not_in_schedule", "Both activities must belong to this schedule."
        )
    try:
        action = await ChatActionService(session).propose(
            tool_name="propose_schedule_link",
            args={
                "predecessor_activity_id": str(body.predecessor_activity_id),
                "successor_activity_id": str(body.successor_activity_id),
                "relationship_type": "FS",
                "rationale": body.rationale,
            },
            user_id=user_id,
            project_id=schedule.project_id,
            summary=body.rationale,
            source="logic_check",
        )
    except ActionError as exc:
        raise exc.to_http() from exc
    await session.commit()
    return ProposeLinkResponse(action_id=action.id, status=action.status)


async def _existing_review(session, schedule_id: uuid.UUID, model_id: uuid.UUID, room: str):  # noqa: ANN001, ANN202
    from app.modules.schedule.logic_review_models import ScheduleLogicReview

    return (
        await session.execute(
            select(ScheduleLogicReview).where(
                ScheduleLogicReview.schedule_id == schedule_id,
                ScheduleLogicReview.model_id == model_id,
                ScheduleLogicReview.room == room,
            )
        )
    ).scalar_one_or_none()


@logic_check_router.put(
    "/{schedule_id}/logic-check/reviewed",
    response_model=list[ReviewedRoom],
    dependencies=[Depends(RequirePermission("schedule.update"))],
)
async def mark_reviewed(
    schedule_id: uuid.UUID,
    body: ReviewMarkRequest,
    session: SessionDep,
    user_id: CurrentUserId,
) -> list[ReviewedRoom]:
    """Mark a room reviewed (or clear the mark) for the whole team; both directions are audited."""
    from app.core.audit_log import log_activity
    from app.modules.schedule.logic_review_models import ScheduleLogicReview

    schedule = await _verify_schedule_access(session, schedule_id, user_id)
    await _verify_model_in_project(session, schedule, body.model_version_id)
    room = body.room_id or body.room  # exact: it must equal the key carried by the findings
    existing = await _existing_review(session, schedule_id, body.model_version_id, room)
    if body.room_id and body.room != room:
        # A mark made before rooms had ids sits under the label: it is this room's mark, and moves to the id.
        legacy = await _existing_review(session, schedule_id, body.model_version_id, body.room)
        if legacy is not None:
            if existing is None:
                if body.reviewed:
                    legacy.room = room
                existing = legacy
            else:
                await session.execute(delete(ScheduleLogicReview).where(ScheduleLogicReview.id == legacy.id))
    meta = {"schedule_id": str(schedule_id), "model_id": str(body.model_version_id), "room": room}
    if body.reviewed and existing is None:
        marked = (
            await session.execute(
                select(func.count()).where(
                    ScheduleLogicReview.schedule_id == schedule_id,
                    ScheduleLogicReview.model_id == body.model_version_id,
                )
            )
        ).scalar_one()
        if marked >= MAX_REVIEWED_ROOMS:
            from app.modules.schedule.service import coded_http_error

            raise coded_http_error(
                409, "schedule_logic_review_limit", f"At most {MAX_REVIEWED_ROOMS} rooms can be marked reviewed."
            )
        row = ScheduleLogicReview(
            schedule_id=schedule_id,
            project_id=schedule.project_id,
            model_id=body.model_version_id,
            room=room,
            reviewed_by=uuid.UUID(str(user_id)),
        )
        try:
            async with session.begin_nested():
                session.add(row)
                await session.flush()
        except IntegrityError:
            row = None  # a teammate marked the same room first: the mark exists, which is the goal
        if row is not None:
            await log_activity(
                session,
                actor_id=user_id,
                entity_type="schedule_logic_review",
                entity_id=row.id,
                action="created",
                module="oe_schedule",
                metadata=meta,
            )
    elif not body.reviewed and existing is not None:
        res = await session.execute(delete(ScheduleLogicReview).where(ScheduleLogicReview.id == existing.id))
        if res.rowcount:
            await log_activity(
                session,
                actor_id=user_id,
                entity_type="schedule_logic_review",
                entity_id=existing.id,
                action="deleted",
                module="oe_schedule",
                metadata=meta,
            )
    await session.flush()
    return await _reviewed(session, schedule_id, body.model_version_id)
