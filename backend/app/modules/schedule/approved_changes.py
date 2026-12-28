# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Approved changes and granted extensions of time the planner has not worked in yet.

An approval says how many days were agreed or which scope changed, not which
activities move. So nothing here writes a date: the working schedule lists the
change until the planner, having revised the activities with the ordinary
tools, marks it as handled. The planner also says which schedule a change
belongs to and which records are the same extension
(:mod:`app.modules.schedule.granted_time`).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.events import publish_after_commit
from app.core.i18n import get_locale
from app.core.validation.messages import translate
from app.modules.schedule.granted_time import (
    CHANGE_ORDER,
    CONTRACT_EOT,
    Extension,
    Ref,
    is_working_schedule,
    link_target,
    lock_project,
    note_for,
    project_extensions,
    working_schedules,
)
from app.modules.schedule.models import Schedule
from app.modules.schedule.schemas import (
    ApprovedChange,
    ApprovedChangeHandling,
    ApprovedChangeRecord,
    ApprovedChangeScope,
    ApprovedChangesResponse,
)


def _refuse(status: int, code: str, message: str) -> HTTPException:
    from app.modules.schedule.service import coded_http_error

    return coded_http_error(status, code, message)


def _not_found() -> HTTPException:
    return HTTPException(status_code=404, detail=translate("errors.resource_not_found", locale=get_locale()))


class ApprovedChangesService:
    """The approved changes of a project against its working schedules."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def overview(self, schedule: Schedule) -> ApprovedChangesResponse:
        """What still awaits planning on this schedule, and what was already handled."""
        if not is_working_schedule(schedule.schedule_type, schedule.status):
            return ApprovedChangesResponse(working=False)
        extensions = await project_extensions(self.session, schedule.project_id)
        # A schedule that was closed or deleted since no longer holds a change back.
        open_schedules = {s.id: s.name for s in await working_schedules(self.session, schedule.project_id)}
        names = await self._names({e.handled[0] for e in extensions if e.handled})
        answer = ApprovedChangesResponse(working=True, working_schedules=len(open_schedules))
        for extension in extensions:
            row = _row(extension, names)
            if extension.handled is not None:
                row.schedule_name = await self._schedule_name(extension.schedule_id, open_schedules)
                answer.handled.append(row)
                continue
            if extension.schedule_id not in open_schedules:
                row.schedule_id = None
            else:
                row.schedule_name = open_schedules[extension.schedule_id]
            (answer.awaiting if row.schedule_id in (None, schedule.id) else answer.elsewhere).append(row)
        answer.handled.sort(key=lambda r: r.handling.at if r.handling else "", reverse=True)
        return answer

    async def mark_handled(
        self, schedule_id: uuid.UUID, changes: list[Ref], *, user_id: str, note: str | None
    ) -> ApprovedChangesResponse:
        """Record that the planner worked these changes into this schedule. The first mark of a change stands.

        Raises:
            HTTPException: 409 when the schedule is not a working one or a change
                was given to another schedule, 404 when an id is not an approved
                change of the schedule's project.
        """
        schedule, extensions = await self._locked(schedule_id)
        open_ids = {s.id for s in await working_schedules(self.session, schedule.project_id)}
        now = datetime.now(UTC)
        for extension in _unique(_find(extensions, ref) for ref in changes):
            if extension.handled is not None:
                continue
            if extension.schedule_id in open_ids and extension.schedule_id != schedule.id:
                raise _refuse(
                    409, "change_on_other_schedule", "This change belongs to another schedule. Move it here first."
                )
            await self._write(schedule, extension, schedule_id=schedule.id)
            row = await note_for(self.session, schedule.project_id, extension.lead)
            row.handled_by, row.handled_at, row.note = user_id, now, note or None
        return await self._saved(schedule)

    async def assign(self, schedule_id: uuid.UUID, change: Ref, *, assigned: bool) -> ApprovedChangesResponse:
        """Give a change that awaits planning to this schedule, or back to every working one."""
        schedule, extensions = await self._locked(schedule_id)
        extension = _find(extensions, change)
        if extension.handled is not None:
            raise _refuse(409, "change_already_handled", "This change was already worked into a schedule.")
        await self._write(schedule, extension, schedule_id=schedule.id if assigned else None)
        return await self._saved(schedule)

    async def link(
        self, schedule_id: uuid.UUID, change: Ref, same_as: Ref | None, *, user_id: str
    ) -> ApprovedChangesResponse:
        """Say that two records grant one extension, or take that back. Nothing in the registers changes."""
        schedule, extensions = await self._locked(schedule_id)
        extension = _find(extensions, change)
        now = datetime.now(UTC)
        if same_as is None:
            record = next(r for r in extension.records if r.ref == change)
            note = await note_for(self.session, schedule.project_id, record)
            note.same_as_kind = note.same_as_id = None
            note.linked_by, note.linked_at = user_id, now
            return await self._saved(schedule)
        target = _find(extensions, same_as)
        if target is not extension:
            stated = {r.contract_id for e in (extension, target) for r in e.records if r.contract_id}
            if len(stated) > 1:
                raise _refuse(
                    409, "extension_contracts_differ", "These records name different contracts, so they stay apart."
                )
            own = {r.ref for r in extension.records}
            for record in extension.records:
                note = await note_for(self.session, schedule.project_id, record)
                # A link inside the group stays, so the whole group follows its lead.
                if link_target(note) not in own:
                    note.same_as_kind, note.same_as_id = target.lead.ref
                    note.linked_by, note.linked_at = user_id, now
        return await self._saved(schedule)

    async def _locked(self, schedule_id: uuid.UUID) -> tuple[Schedule, list[Extension]]:
        schedule = await self.session.get(Schedule, schedule_id)
        if schedule is None:
            raise _not_found()
        await lock_project(self.session, schedule.project_id)
        await self.session.refresh(schedule, ["status", "schedule_type"])
        if not is_working_schedule(schedule.schedule_type, schedule.status):
            raise _refuse(
                409, "schedule_not_working", "Approved changes are planned on a draft or active master schedule."
            )
        return schedule, await project_extensions(self.session, schedule.project_id)

    async def _write(self, schedule: Schedule, extension: Extension, *, schedule_id: uuid.UUID | None) -> None:
        for note in extension.notes:
            note.schedule_id = schedule_id
        if schedule_id is not None:
            (await note_for(self.session, schedule.project_id, extension.lead)).schedule_id = schedule_id

    async def _saved(self, schedule: Schedule) -> ApprovedChangesResponse:
        await self.session.flush()
        publish_after_commit(
            self.session,
            "schedule.changes.planned",
            {"project_id": str(schedule.project_id), "schedule_id": str(schedule.id)},
            source_module="schedule",
        )
        return await self.overview(schedule)

    async def _schedule_name(self, schedule_id: uuid.UUID | None, known: dict[uuid.UUID, str]) -> str:
        if schedule_id is None:
            return ""
        if schedule_id not in known:
            found = await self.session.execute(select(Schedule.name).where(Schedule.id == schedule_id))
            known[schedule_id] = found.scalar_one_or_none() or ""
        return known[schedule_id]

    async def _names(self, user_ids: set[str]) -> dict[str, str]:
        from app.modules.projects.access import caller_uuid
        from app.modules.users.models import User

        ids = [uid for raw in user_ids if (uid := caller_uuid(raw)) is not None]
        if not ids:
            return {}
        rows = await self.session.execute(select(User.id, User.full_name, User.email).where(User.id.in_(ids)))
        return {str(r.id): r.full_name or r.email for r in rows.all()}


def _find(extensions: list[Extension], ref: Ref) -> Extension:
    for extension in extensions:
        if any(record.ref == ref for record in extension.records):
            return extension
    raise _not_found()


def _unique(extensions: Any) -> list[Extension]:
    return list({id(e): e for e in extensions}.values())


def _row(extension: Extension, names: dict[str, str]) -> ApprovedChange:
    lead = extension.lead
    own = {r.ref for r in extension.records}
    linked = {(n.source_kind, n.source_id) for n in extension.notes if link_target(n) in own}
    row = ApprovedChange(
        kind=lead.kind,
        id=lead.id,
        change_order_id=lead.id if lead.kind == CHANGE_ORDER else None,
        contract_id=lead.contract_id if lead.kind == CONTRACT_EOT else extension.contract_id,
        code=lead.code,
        title=lead.title,
        days=lead.days,
        approved_at=lead.decided_at,
        scope=ApprovedChangeScope(added=lead.scope.added, removed=lead.scope.removed, changed=lead.scope.changed),
        also=[
            ApprovedChangeRecord(kind=r.kind, id=r.id, code=r.code, title=r.title, days=r.days, linked=r.ref in linked)
            for r in extension.records[1:]
        ],
        schedule_id=extension.schedule_id,
    )
    if extension.handled is not None:
        by, at, note = extension.handled
        row.handling = ApprovedChangeHandling(by=by, by_name=names.get(by, ""), at=at, note=note)
    return row
