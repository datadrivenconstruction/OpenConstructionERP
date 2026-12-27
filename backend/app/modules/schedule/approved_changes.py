# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Approved change orders with a time impact that the planner has not worked in yet.

An approved change order says how many days were agreed, not which activities
move. So nothing here writes a date: the working schedule lists the change
until the planner, having revised the activities with the ordinary tools,
marks it as handled. The mark (who, when, note) lives in the metadata of the
schedule it was made on and counts for every working schedule of the project.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.i18n import get_locale
from app.core.validation.messages import translate
from app.modules.schedule.models import Schedule
from app.modules.schedule.repository import ScheduleRepository
from app.modules.schedule.schemas import (
    HANDLED_CHANGES_KEY,
    ApprovedChange,
    ApprovedChangeHandling,
    ApprovedChangesResponse,
)

# A change order keeps its agreed days after it is carried out.
_AGREED_STATUSES = ("approved", "executed")
# Completed, frozen and archived programmes are records, not plans to revise.
_WORKING_STATUSES = frozenset({"draft", "active"})


def is_working_schedule(schedule_type: str | None, status: str | None) -> bool:
    """Whether a schedule is one the planner revises, as opposed to a record or a what-if."""
    return (schedule_type or "master") == "master" and status in _WORKING_STATUSES


def agreed_days(approved: int | None, claimed: int | None, entered: int | None) -> int:
    """The time impact to plan: the approved days when recorded, else the order's own figure."""
    if approved is not None:
        return approved
    return entered or claimed or 0


def one_row_per_variation(orders: Iterable[Any]) -> list[list[Any]]:
    """Group orders that mirror the same variation order, newest approval first in each group.

    The stored ``variation_order_id`` is the only proof that two change orders
    are one extension. Equal days or titles are not, so those stay apart.
    """
    groups: dict[str, list[Any]] = {}
    for order in orders:
        meta = order.metadata_ if isinstance(order.metadata_, dict) else {}
        source = meta.get("variation_order_id")
        groups.setdefault(f"vo:{source}" if source else str(order.id), []).append(order)
    return [sorted(group, key=lambda o: o.approved_at or "", reverse=True) for group in groups.values()]


def _marks(metadata: Any) -> Mapping[str, Any]:
    marks = metadata.get(HANDLED_CHANGES_KEY) if isinstance(metadata, dict) else None
    return marks if isinstance(marks, dict) else {}


class ApprovedChangesService:
    """Reads the approved changes of a project against its working schedules."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def working_schedules(self, project_id: uuid.UUID) -> list[Any]:
        """Id and author of every working schedule of the project, oldest first."""
        rows = await self.session.execute(
            select(Schedule.id, Schedule.created_by, Schedule.schedule_type, Schedule.status)
            .where(Schedule.project_id == project_id)
            .order_by(Schedule.created_at, Schedule.id)
        )
        return [row for row in rows.all() if is_working_schedule(row.schedule_type, row.status)]

    async def overview(self, schedule: Schedule) -> ApprovedChangesResponse:
        """What still awaits planning on this schedule, and what was already handled."""
        if not is_working_schedule(schedule.schedule_type, schedule.status):
            return ApprovedChangesResponse(working=False)

        marks = await self._project_marks(schedule.project_id)
        names = await self._names({str(mark.get("by") or "") for mark in marks.values()})
        awaiting: list[ApprovedChange] = []
        handled: list[ApprovedChange] = []
        for group in one_row_per_variation(await self._orders(schedule.project_id)):
            order = group[0]
            row = ApprovedChange(
                change_order_id=order.id,
                code=order.code,
                title=order.title,
                days=order.days,
                approved_at=order.approved_at,
            )
            mark = next((marks[str(o.id)] for o in group if str(o.id) in marks), None)
            if mark is None:
                awaiting.append(row)
                continue
            by = str(mark.get("by") or "")
            row.handling = ApprovedChangeHandling(
                by=by, by_name=names.get(by, ""), at=str(mark.get("at") or ""), note=mark.get("note")
            )
            handled.append(row)
        awaiting.sort(key=lambda r: (r.approved_at or "", r.code))
        handled.sort(key=lambda r: r.handling.at if r.handling else "", reverse=True)
        return ApprovedChangesResponse(
            working=True,
            working_schedules=len(await self.working_schedules(schedule.project_id)),
            awaiting=awaiting,
            handled=handled,
        )

    async def mark_handled(
        self, schedule_id: uuid.UUID, change_order_ids: list[uuid.UUID], *, user_id: str, note: str | None
    ) -> ApprovedChangesResponse:
        """Record that the planner dealt with these changes. The first mark of a change stands.

        Raises:
            HTTPException: 409 when the schedule is not a working one, 404 when
                an id is not an approved time change of the schedule's project.
        """
        from app.modules.schedule.service import coded_http_error

        repo = ScheduleRepository(self.session)
        schedule = await repo.get_for_update(schedule_id)
        if schedule is None:
            raise HTTPException(status_code=404, detail=translate("errors.resource_not_found", locale=get_locale()))
        current = await self.overview(schedule)
        if not current.working:
            raise coded_http_error(
                409, "schedule_not_working", "Approved changes are planned on a draft or active master schedule."
            )
        awaiting = {row.change_order_id for row in current.awaiting}
        known = awaiting | {row.change_order_id for row in current.handled}
        if any(cid not in known for cid in change_order_ids):
            raise HTTPException(status_code=404, detail=translate("errors.resource_not_found", locale=get_locale()))

        mark = {"by": user_id, "at": datetime.now(UTC).isoformat(timespec="seconds"), "note": note or None}
        fresh = {str(cid): mark for cid in change_order_ids if cid in awaiting}
        if fresh:
            metadata = dict(schedule.metadata_ or {})
            metadata[HANDLED_CHANGES_KEY] = {**_marks(metadata), **fresh}
            await repo.update_fields(schedule_id, metadata_=metadata)
        return await self.overview(schedule)

    async def _orders(self, project_id: uuid.UUID) -> list[Any]:
        from app.modules.changeorders.models import ChangeOrder

        rows = await self.session.execute(
            select(
                ChangeOrder.id,
                ChangeOrder.code,
                ChangeOrder.title,
                ChangeOrder.approved_at,
                ChangeOrder.approved_time_days,
                ChangeOrder.time_impact_days,
                ChangeOrder.schedule_impact_days,
                ChangeOrder.metadata_,
            ).where(ChangeOrder.project_id == project_id, ChangeOrder.status.in_(_AGREED_STATUSES))
        )
        return [
            _Order(r.id, r.code, r.title, r.approved_at, days, r.metadata_)
            for r in rows.all()
            if (days := agreed_days(r.approved_time_days, r.time_impact_days, r.schedule_impact_days))
        ]

    async def _project_marks(self, project_id: uuid.UUID) -> dict[str, Any]:
        """Every mark made in the project, archived schedules included, earliest mark winning."""
        rows = await self.session.execute(select(Schedule.metadata_).where(Schedule.project_id == project_id))
        found: dict[str, Any] = {}
        for metadata in rows.scalars().all():
            for change_id, mark in _marks(metadata).items():
                if not isinstance(mark, dict):
                    continue
                known = found.get(change_id)
                if known is None or str(mark.get("at") or "") < str(known.get("at") or ""):
                    found[change_id] = mark
        return found

    async def _names(self, user_ids: set[str]) -> dict[str, str]:
        from app.modules.projects.access import caller_uuid
        from app.modules.users.models import User

        ids = [uid for raw in user_ids if (uid := caller_uuid(raw)) is not None]
        if not ids:
            return {}
        rows = await self.session.execute(select(User.id, User.full_name, User.email).where(User.id.in_(ids)))
        return {str(r.id): r.full_name or r.email for r in rows.all()}


class _Order:
    """The columns of a change order this module reads, with the days to plan resolved."""

    __slots__ = ("approved_at", "code", "days", "id", "metadata_", "title")

    def __init__(self, id_: uuid.UUID, code: str, title: str, approved_at: str | None, days: int, meta: Any) -> None:
        self.id = id_
        self.code = code
        self.title = title
        self.approved_at = approved_at
        self.days = days
        self.metadata_ = meta
