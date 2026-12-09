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
from datetime import date

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.dependencies import CurrentUserId, RequirePermission, SessionDep
from app.modules.schedule.router_4d import _verify_model_in_project, _verify_schedule_access
from app.modules.schedule.spatial_logic import ActivityWindow, Box, Element, Finding, check_logic

logic_check_router = APIRouter(prefix="/schedules", tags=["4D Schedules"])

MAX_FINDINGS = 2000


class FindingOut(BaseModel):
    key: str
    kind: str
    rule: str
    room: str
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
    room: str
    conflicts: int
    missing: int


class LogicCheckResponse(BaseModel):
    schedule_id: uuid.UUID
    model_version_id: uuid.UUID
    findings: list[FindingOut]
    total_findings: int
    truncated: bool
    skipped_elements: int
    rooms: list[RoomSummary]
    elements: int
    linked_elements: int
    elapsed_ms: int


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


def rooms_of(findings: list[Finding]) -> list[RoomSummary]:
    by_room: dict[str, list[int]] = {}
    for f in findings:
        c = by_room.setdefault(f.room, [0, 0])
        c[1 if f.kind == "missing_logic" else 0] += 1
    out = [RoomSummary(room=r, conflicts=c[0], missing=c[1]) for r, c in by_room.items()]
    out.sort(key=lambda r: (-r.conflicts, -r.missing, r.room))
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
            select(Activity.id, Activity.name, Activity.start_date, Activity.end_date, Activity.bim_element_ids).where(
                Activity.schedule_id == schedule_id
            )
        )
    ).all()
    activities: dict[str, ActivityWindow] = {}
    element_activities: dict[str, list[str]] = {}
    for aid, name, start, end, element_ids in act_rows:
        key = str(aid)
        activities[key] = ActivityWindow(key, str(name or ""), _day(start), _day(end))
        if isinstance(element_ids, list):
            for el in element_ids:
                element_activities.setdefault(str(el), []).append(key)

    el_rows = (
        await session.execute(
            select(
                BIMElement.id, BIMElement.element_type, BIMElement.bounding_box, BIMElement.storey, BIMElement.name
            ).where(BIMElement.model_id == model_version_id)
        )
    ).all()
    elements = [Element(str(i), t, Box.parse(b), s, n) for i, t, b, s, n in el_rows]
    rel_rows = (
        await session.execute(
            select(
                ScheduleRelationship.predecessor_id,
                ScheduleRelationship.successor_id,
                ScheduleRelationship.relationship_type,
                ScheduleRelationship.lag_days,
            ).where(
                ScheduleRelationship.schedule_id == schedule_id
            )
        )
    ).all()
    relationships = [(str(p), str(s), t, lag) for p, s, t, lag in rel_rows]

    stats: dict[str, int] = {}
    findings = await asyncio.to_thread(check_logic, elements, element_activities, activities, relationships, stats)
    # Rooms are built from the returned findings only, so a room badge never promises more than its list holds.
    shown = findings[:MAX_FINDINGS]
    linked = sum(1 for e in elements if e.id in element_activities)
    return LogicCheckResponse(
        schedule_id=schedule_id,
        model_version_id=model_version_id,
        findings=[_out(f) for f in shown],
        total_findings=len(findings),
        truncated=len(findings) > len(shown),
        skipped_elements=stats.get("skipped_elements", 0),
        rooms=rooms_of(shown),
        elements=len(elements),
        linked_elements=linked,
        elapsed_ms=int((time.perf_counter() - started) * 1000),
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
    succ_schedule = (
        await session.execute(select(Activity.schedule_id).where(Activity.id == body.successor_activity_id))
    ).scalar_one_or_none()
    if succ_schedule != schedule_id:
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
