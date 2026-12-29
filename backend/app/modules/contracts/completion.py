# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The contractual completion date: as agreed, as extended, and next to the forecast.

Three dates that are easily mistaken for each other stay apart here:

* the date the works are due under the contract (``Contract.completion_date``);
* how long the contract runs (``Contract.end_date``), which is not read here;
* when the plan says the work will finish, the last activity of a working schedule.

The revised date is worked out on reading from the extensions granted, each
counted once whichever register keeps it (:mod:`app.modules.schedule.granted_time`).
Nothing is stored for it and nothing in a schedule moves. A contract without a
completion date has none of this.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.day_basis import BUSINESS, CALENDAR, MONDAY_TO_FRIDAY, add_days, working_week_for
from app.core.i18n import get_locale
from app.modules.contracts.messages import translate
from app.modules.contracts.models import Contract
from app.modules.contracts.schemas import (
    CompletionCalendar,
    CompletionExtension,
    CompletionForecast,
    CompletionUpdate,
    ContractCompletion,
    ContractCompletionLine,
)

WORKING = "working"


@dataclass(frozen=True)
class DayCount:
    """The days an extension is counted in."""

    basis: str = CALENDAR
    week: frozenset[int] = MONDAY_TO_FRIDAY
    holidays: frozenset[date] = frozenset()

    def extend(self, start: date, days: int) -> date:
        """``start`` moved by ``days``."""
        basis = BUSINESS if self.basis == WORKING else CALENDAR
        return add_days(start, days, basis, self.holidays, self.week)


def as_date(value: str | None) -> date | None:
    """The calendar day an ISO date or timestamp names."""
    try:
        return date.fromisoformat((value or "")[:10])
    except ValueError:
        return None


def total_days(extensions: Iterable[Any]) -> int | None:
    """The days granted together; None when one of them was granted without a figure."""
    days = [e.lead.days for e in extensions]
    return None if None in days else sum(days)


def possible_repeats(extensions: Sequence[Any]) -> list[tuple[Any, Any]]:
    """Pairs kept in different registers that grant the same number of days. Pure.

    They may be one extension or two; only a person can say, so they are both
    counted and pointed out.
    """
    return [
        (a, b)
        for i, a in enumerate(extensions)
        for b in extensions[i + 1 :]
        if a.lead.days and a.lead.days == b.lead.days and not {r.kind for r in a.records} & {r.kind for r in b.records}
    ]


class CompletionService:
    """Reads and records the contractual completion date of a contract."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def read(self, contract: Contract) -> ContractCompletion:
        """The date as agreed, every extension with its source, the revised date and the forecasts."""
        from app.modules.schedule.granted_time import project_extensions

        calendars = await self._calendars(contract.project_id)
        answer = ContractCompletion(
            contract_id=contract.id,
            completion_date=contract.completion_date,
            source=contract.completion_source,
            day_basis=contract.completion_day_basis or CALENDAR,
            calendar_id=contract.completion_calendar_id if contract.completion_calendar_id in calendars else None,
            calendars=[CompletionCalendar(id=c.id, name=c.name) for c in calendars.values()],
        )
        original = as_date(contract.completion_date)
        if original is None:
            return answer
        timed = [e for e in await project_extensions(self.session, contract.project_id) if _counts(e)]
        mine = [e for e in timed if e.contract_id == contract.id]
        repeats = possible_repeats(mine)
        answer.extensions = [_line(e, [b if a is e else a for a, b in repeats if e in (a, b)]) for e in mine]
        answer.unassigned = [_line(e, []) for e in timed if e.contract_id is None]
        answer.granted_days = total_days(mine)
        count = await self._day_count(contract, calendars)
        answer.calendar_missing = count is None
        answer.revised_date = _extend(original, answer.granted_days, count)
        stated = [r for e in mine for r in e.records if as_date(r.stated_date)]
        if stated:
            latest = max(stated, key=lambda r: (r.decided_at or "", r.code))
            answer.stated_date, answer.stated_source = latest.stated_date, latest.code
        answer.forecasts = await self._forecasts(contract.project_id, answer.revised_date)
        return answer

    async def for_project(
        self, project_id: uuid.UUID, *, offset: int = 0, limit: int = 50
    ) -> tuple[list[ContractCompletionLine], int]:
        """One page of the contracts that state a completion date, with the date as extended, and their number."""
        from app.modules.schedule.granted_time import project_extensions

        rows = await self.session.execute(
            select(Contract)
            .where(
                Contract.project_id == project_id,
                Contract.completion_date.is_not(None),
                Contract.status != "terminated",
            )
            .order_by(Contract.code, Contract.id)
        )
        contracts = [c for c in rows.scalars().all() if as_date(c.completion_date)]
        total = len(contracts)
        contracts = contracts[offset : offset + limit]
        if not contracts:
            return [], total
        calendars = await self._calendars(project_id)
        timed = [e for e in await project_extensions(self.session, project_id) if _counts(e)]
        out = []
        for contract in contracts:
            days = total_days(e for e in timed if e.contract_id == contract.id)
            count = await self._day_count(contract, calendars)
            revised = _extend(as_date(contract.completion_date), days, count)
            out.append(
                ContractCompletionLine(
                    contract_id=contract.id,
                    code=contract.code,
                    title=contract.title,
                    completion_date=contract.completion_date,
                    granted_days=days,
                    revised_date=revised,
                    forecasts=await self._forecasts(project_id, revised),
                )
            )
        return out, total

    async def update(self, contract: Contract, data: CompletionUpdate, *, user_id: str) -> ContractCompletion:
        """Record the date as agreed, where it is written and how days are counted."""
        from app.core.audit_log import log_activity

        if data.completion_date is None:
            fields: dict[str, Any] = dict.fromkeys(_FIELDS)
        else:
            if data.calendar_id is not None and data.calendar_id not in await self._calendars(contract.project_id):
                raise _not_found()
            fields = {
                "completion_date": data.completion_date.isoformat(),
                "completion_source": data.source or None,
                "completion_day_basis": data.day_basis,
                "completion_calendar_id": data.calendar_id if data.day_basis == WORKING else None,
            }
        before = {name: getattr(contract, name) for name in _FIELDS}
        if fields != before:
            for name, value in fields.items():
                setattr(contract, name, value)
            await self.session.flush()
            await log_activity(
                self.session,
                actor_id=user_id,
                entity_type="contract",
                entity_id=contract.id,
                action="completion_date_recorded",
                module="contracts",
                before_state=_plain(before),
                after_state=_plain(fields),
            )
        return await self.read(contract)

    async def count_on(
        self, contract: Contract, kind: str, record_id: uuid.UUID, *, counted: bool
    ) -> ContractCompletion:
        """Count an extension that names no contract on this one, or stop counting it."""
        from app.modules.schedule.granted_time import lock_project, note_for, project_extensions

        await lock_project(self.session, contract.project_id)
        found = next(
            (
                e
                for e in await project_extensions(self.session, contract.project_id)
                if any(r.ref == (kind, record_id) for r in e.records)
            ),
            None,
        )
        # One that names its contract, or was counted on another, is settled there.
        if found is None or any(r.contract_id for r in found.records) or found.contract_id not in (None, contract.id):
            raise _not_found()
        for note in found.notes:
            note.contract_id = None
        if counted:
            (await note_for(self.session, contract.project_id, found.lead)).contract_id = contract.id
        await self.session.flush()
        return await self.read(contract)

    async def rule_context(self, contract: Contract) -> dict[str, Any] | None:
        """What the validation rules read; None for a contract without a completion date."""
        if not contract.completion_date:
            return None
        return (await self.read(contract)).model_dump(mode="json")

    async def _day_count(self, contract: Contract, calendars: dict[uuid.UUID, Any]) -> DayCount | None:
        """How the contract counts days; None when the work calendar it names was deleted."""
        from app.modules.projects.models import Project

        if contract.completion_day_basis != WORKING:
            return DayCount()
        if contract.completion_calendar_id is not None:
            calendar = calendars.get(contract.completion_calendar_id)
            return None if calendar is None else _day_count(calendar)
        project = await self.session.get(Project, contract.project_id)
        return DayCount(WORKING, working_week_for(getattr(project, "country_code", None)))

    async def _calendars(self, project_id: uuid.UUID) -> dict[uuid.UUID, Any]:
        from app.modules.schedule_advanced.models import Calendar

        rows = await self.session.execute(
            select(Calendar).where(Calendar.project_id == project_id).order_by(Calendar.name, Calendar.id)
        )
        return {c.id: c for c in rows.scalars().all()}

    async def _forecasts(self, project_id: uuid.UUID, revised: str | None) -> list[CompletionForecast]:
        """The last activity finish of every working schedule. Which one runs this contract is not guessed."""
        from app.modules.schedule.granted_time import working_schedules
        from app.modules.schedule.models import Activity

        schedules = await working_schedules(self.session, project_id)
        if not schedules:
            return []
        rows = await self.session.execute(
            select(Activity.schedule_id, func.max(Activity.end_date))
            .where(Activity.schedule_id.in_([s.id for s in schedules]), Activity.end_date != "")
            .group_by(Activity.schedule_id)
        )
        finishes = {schedule_id: as_date(finish) for schedule_id, finish in rows.all()}
        due = as_date(revised)
        return [
            CompletionForecast(
                schedule_id=s.id,
                name=s.name,
                finish=finish.isoformat(),
                difference_days=(finish - due).days if due else None,
            )
            for s in schedules
            if (finish := finishes.get(s.id)) is not None
        ]


_FIELDS = ("completion_date", "completion_source", "completion_day_basis", "completion_calendar_id")


def _extend(original: date | None, days: int | None, count: DayCount | None) -> str | None:
    if original is None or days is None or count is None:
        return None
    try:
        return count.extend(original, days).isoformat()
    except (OverflowError, ValueError):
        return None


def _counts(extension: Any) -> bool:
    return extension.is_time or any(as_date(r.stated_date) for r in extension.records)


def _day_count(calendar: Any) -> DayCount:
    week = frozenset(d for d in calendar.work_days or [] if isinstance(d, int) and 0 <= d <= 6)
    holidays = frozenset(d for raw in calendar.holidays or [] if (d := as_date(str(raw))) is not None)
    return DayCount(WORKING, week or MONDAY_TO_FRIDAY, holidays)


def _line(extension: Any, repeats: list[Any]) -> CompletionExtension:
    lead = extension.lead
    return CompletionExtension(
        kind=lead.kind,
        id=lead.id,
        code=lead.code,
        title=lead.title,
        days=lead.days,
        decided_at=lead.decided_at,
        also=[r.code or r.title for r in extension.records[1:]],
        may_repeat=[e.lead.code or e.lead.title for e in repeats],
        assigned=not any(r.contract_id for r in extension.records) and extension.contract_id is not None,
    )


def _plain(fields: dict[str, Any]) -> dict[str, Any]:
    return {k: str(v) if isinstance(v, uuid.UUID) else v for k, v in fields.items()}


def _not_found() -> HTTPException:
    return HTTPException(status_code=404, detail=translate("api.errors.contract_not_found", locale=get_locale()))
