# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Create or remove one CPM relationship, with the checks every caller needs.

Shared by the relationship endpoint and the proposal gate so both reject a
self link, a foreign activity and a cycle the same way, and both rebuild the
successor's derived ``dependencies`` mirror.
"""

from __future__ import annotations

import uuid
from collections import deque
from dataclasses import dataclass
from typing import Any

from sqlalchemy import delete, select

from app.modules.schedule.models import Activity, Schedule, ScheduleRelationship
from app.modules.schedule.service import coded_http_error


@dataclass(frozen=True)
class UpsertResult:
    relationship: ScheduleRelationship
    #: Column values read right after the write, before the mirror rebuild can expire them.
    snapshot: dict[str, Any]
    #: ``(type, lag)`` of the edge before the call, ``None`` when it was created.
    previous: tuple[str, int] | None


async def would_cycle(session: Any, schedule_id: uuid.UUID, pred: uuid.UUID, succ: uuid.UUID) -> bool:
    """Whether adding ``pred -> succ`` closes a cycle (``succ`` already reaches ``pred``)."""
    rows = (
        await session.execute(
            select(ScheduleRelationship.predecessor_id, ScheduleRelationship.successor_id).where(
                ScheduleRelationship.schedule_id == schedule_id
            )
        )
    ).all()
    adjacency: dict[uuid.UUID, list[uuid.UUID]] = {}
    for p, s in rows:
        adjacency.setdefault(p, []).append(s)
    seen = {succ}
    queue = deque([succ])
    while queue:
        node = queue.popleft()
        if node == pred:
            return True
        for nxt in adjacency.get(node, ()):
            if nxt not in seen:
                seen.add(nxt)
                queue.append(nxt)
    return False


async def _lock_schedule(session: Any, schedule_id: uuid.UUID) -> None:
    """Serialise relationship writes per schedule so the cycle check cannot race a concurrent edge."""
    await session.execute(select(Schedule.id).where(Schedule.id == schedule_id).with_for_update())


async def upsert_relationship(
    session: Any,
    service: Any,
    schedule_id: uuid.UUID,
    pred: uuid.UUID,
    succ: uuid.UUID,
    relationship_type: str,
    lag_days: int,
) -> UpsertResult:
    """Set the edge ``pred -> succ``; one edge per pair, so a repeat updates type and lag."""
    if pred == succ:
        raise coded_http_error(400, "schedule_dependency_self", "An activity cannot depend on itself.")
    await _lock_schedule(session, schedule_id)
    members = set(
        (
            await session.execute(
                select(Activity.id).where(Activity.schedule_id == schedule_id, Activity.id.in_([pred, succ]))
            )
        ).scalars()
    )
    if members != {pred, succ}:
        raise coded_http_error(
            404, "schedule_activity_not_in_schedule", "Both activities must belong to this schedule."
        )
    if await would_cycle(session, schedule_id, pred, succ):
        raise coded_http_error(
            400,
            "schedule_dependency_cycle",
            "Adding this dependency would create a circular reference. Check the dependency chain for cycles.",
        )
    dup = (
        await session.execute(
            select(ScheduleRelationship).where(
                ScheduleRelationship.schedule_id == schedule_id,
                ScheduleRelationship.predecessor_id == pred,
                ScheduleRelationship.successor_id == succ,
            )
        )
    ).scalar_one_or_none()
    previous: tuple[str, int] | None = None
    if dup is not None:
        previous = (dup.relationship_type, int(dup.lag_days or 0))
        dup.relationship_type = relationship_type
        dup.lag_days = lag_days
        rel = dup
    else:
        rel = ScheduleRelationship(
            schedule_id=schedule_id,
            predecessor_id=pred,
            successor_id=succ,
            relationship_type=relationship_type,
            lag_days=lag_days,
        )
        session.add(rel)
    await session.flush()
    await session.refresh(rel)
    snapshot = {
        "id": rel.id,
        "schedule_id": rel.schedule_id,
        "predecessor_id": rel.predecessor_id,
        "successor_id": rel.successor_id,
        "relationship_type": rel.relationship_type,
        "lag_days": rel.lag_days,
        "metadata_": dict(rel.metadata_ or {}),
        "created_at": rel.created_at,
        "updated_at": rel.updated_at,
    }
    await refresh_mirror(service, succ)
    return UpsertResult(rel, snapshot, previous)


async def remove_relationship(
    session: Any, service: Any, schedule_id: uuid.UUID, pred: uuid.UUID, succ: uuid.UUID
) -> bool:
    """Delete the edge ``pred -> succ``; ``False`` when there was none."""
    result = await session.execute(
        delete(ScheduleRelationship).where(
            ScheduleRelationship.schedule_id == schedule_id,
            ScheduleRelationship.predecessor_id == pred,
            ScheduleRelationship.successor_id == succ,
        )
    )
    await session.flush()
    await refresh_mirror(service, succ)
    return bool(result.rowcount)


async def refresh_mirror(service: Any, succ: uuid.UUID) -> None:
    derived = await service._derive_dependencies_json(succ)
    await service.activity_repo.update_fields(succ, dependencies=derived)
