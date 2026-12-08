"""Integration: previewing a date or duration edit settles it the way saving does.

2024-01-01 is a Monday, so the default Monday-Friday week gives known dates.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi import HTTPException

from app.modules.schedule import router as schedule_router
from app.modules.schedule.schemas import (
    ActivityCreate,
    ActivityUpdate,
    RelationshipCreate,
    ScheduleCreate,
)
from app.modules.schedule.service import ScheduleService
from tests._pg import transactional_session


@pytest.fixture(autouse=True)
def _no_owner_check(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _noop(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
        return None

    monkeypatch.setattr(schedule_router, "_verify_schedule_owner", _noop)


async def _chain(
    service: ScheduleService, *, scheduled: bool = True, c_start: str = "2024-01-11", c_end: str = "2024-01-12"
):
    """A (Mon-Fri) -> B (3 days) -> C (2 days), finish-to-start; scheduled unless a bar is left drifted."""
    schedule = await service.create_schedule(
        ScheduleCreate(project_id=uuid.uuid4(), name="Preview QA", start_date="2024-01-01")
    )
    schedule_id = schedule.id
    ids = []
    for name, start, end in (
        ("A", "2024-01-01", "2024-01-05"),
        ("B", "2024-01-08", "2024-01-10"),
        ("C", c_start, c_end),
    ):
        act = await service.create_activity(
            ActivityCreate(schedule_id=schedule_id, name=name, start_date=start, end_date=end)
        )
        ids.append(act.id)
    for pred, succ in zip(ids, ids[1:], strict=False):
        await schedule_router.create_relationship(
            schedule_id=schedule_id,
            data=RelationshipCreate(predecessor_id=pred, successor_id=succ, relationship_type="FS", lag_days=0),
            session=service.session,
            _user_id=uuid.uuid4(),
            payload={"role": "admin"},
            service=service,
        )
    if scheduled:
        await service.reschedule(schedule_id)
    return schedule_id, ids


@pytest.mark.asyncio
async def test_duration_preview_moves_the_end_on_working_days_and_lists_successors() -> None:
    async with transactional_session(disable_fks=True) as session:
        service = ScheduleService(session)
        schedule_id, (a, b, c) = await _chain(service)

        preview = await service.preview_activity_edit(a, ActivityUpdate(duration_days=7))

        # Seven working days from Monday 1 Jan: the weekend is skipped, Tuesday 9 Jan.
        assert preview["end_date"] == "2024-01-09"
        assert preview["duration_days"] == 7
        moved = {m["id"]: m for m in preview["successors"]}
        assert set(moved) == {b, c}
        assert (moved[b]["start_date"], moved[b]["new_start_date"]) == ("2024-01-08", "2024-01-10")
        assert moved[c]["new_start_date"] == "2024-01-15"
        assert preview["project_end_before"] == "2024-01-12"
        assert preview["project_end_after"] == "2024-01-16"

        # A preview writes nothing.
        stored = await service.get_activity(a)
        assert (stored.end_date, stored.duration_days) == ("2024-01-05", 5)


@pytest.mark.asyncio
async def test_preview_agrees_with_saving_then_rescheduling() -> None:
    async with transactional_session(disable_fks=True) as session:
        service = ScheduleService(session)
        schedule_id, (a, b, c) = await _chain(service)

        preview = await service.preview_activity_edit(a, ActivityUpdate(duration_days=7))
        await service.update_activity(a, ActivityUpdate(duration_days=7))
        await service.reschedule(schedule_id)

        saved = {x: await service.get_activity(x) for x in (a, b, c)}
        assert saved[a].end_date == preview["end_date"]
        assert saved[a].duration_days == preview["duration_days"]
        for m in preview["successors"]:
            assert (saved[m["id"]].start_date, saved[m["id"]].end_date) == (m["new_start_date"], m["new_end_date"])


@pytest.mark.asyncio
async def test_end_edit_recounts_the_duration_and_start_edit_keeps_it() -> None:
    async with transactional_session(disable_fks=True) as session:
        service = ScheduleService(session)
        _, (a, _b, _c) = await _chain(service)

        by_end = await service.preview_activity_edit(a, ActivityUpdate(end_date="2024-01-03"))
        assert by_end["duration_days"] == 3

        # Moving the start later with the working duration typed alongside moves the end with it.
        by_start = await service.preview_activity_edit(a, ActivityUpdate(start_date="2024-01-03", duration_days=5))
        assert by_start["end_date"] == "2024-01-09"
        assert by_start["duration_days"] == 5


@pytest.mark.asyncio
async def test_zero_duration_is_a_milestone_and_a_summary_cannot_be_typed() -> None:
    async with transactional_session(disable_fks=True) as session:
        service = ScheduleService(session)
        schedule_id, (a, _b, _c) = await _chain(service)

        milestone = await service.preview_activity_edit(a, ActivityUpdate(duration_days=0))
        assert milestone["is_milestone"] is True
        assert milestone["end_date"] == milestone["start_date"] == "2024-01-01"

        # Giving a milestone a length makes it a task again.
        saved = await service.update_activity(a, ActivityUpdate(duration_days=0))
        assert saved.activity_type == "milestone"
        regrown = await service.update_activity(a, ActivityUpdate(duration_days=3))
        assert (regrown.activity_type, regrown.end_date) == ("task", "2024-01-03")

        summary = await service.create_activity(
            ActivityCreate(
                schedule_id=schedule_id,
                name="Phase",
                start_date="2024-01-01",
                end_date="2024-01-12",
                activity_type="summary",
            )
        )
        with pytest.raises(HTTPException) as err:
            await service.preview_activity_edit(summary.id, ActivityUpdate(duration_days=4))
        assert err.value.status_code == 422


@pytest.mark.asyncio
async def test_preview_route_returns_the_same_answer() -> None:
    async with transactional_session(disable_fks=True) as session:
        service = ScheduleService(session)
        _, (a, b, _c) = await _chain(service)

        out = await schedule_router.preview_activity_edit(
            activity_id=a,
            data=ActivityUpdate(duration_days=7),
            _user_id=uuid.uuid4(),
            payload={"role": "admin"},
            session=session,
            service=service,
        )
        assert out.end_date == "2024-01-09"
        assert b in {s.id for s in out.successors}


@pytest.mark.asyncio
async def test_on_a_schedule_nobody_rescheduled_the_preview_lists_what_saving_will_move() -> None:
    async with transactional_session(disable_fks=True) as session:
        service = ScheduleService(session)
        # C was typed in two weeks later than its network position and never rescheduled.
        schedule_id, (a, b, c) = await _chain(service, scheduled=False, c_start="2024-01-22", c_end="2024-01-23")

        preview = await service.preview_activity_edit(a, ActivityUpdate(duration_days=7))
        moved = {m["id"]: m for m in preview["successors"]}
        assert set(moved) == {b, c}
        assert moved[c]["start_date"] == "2024-01-22"  # the stored date, not a recomputed one
        assert moved[c]["new_start_date"] == "2024-01-15"

        before = {}
        for x in (b, c):
            row = await service.get_activity(x)
            before[x] = (row.start_date, row.end_date)  # plain values: the ORM row mutates in place
        await service.update_activity(a, ActivityUpdate(duration_days=7))
        await service.reschedule(schedule_id)
        for m in preview["successors"]:
            after = await service.get_activity(m["id"])
            assert before[m["id"]] == (m["start_date"], m["end_date"])
            assert (after.start_date, after.end_date) == (m["new_start_date"], m["new_end_date"])


@pytest.mark.asyncio
async def test_a_start_earlier_than_the_predecessors_allow_is_reported_not_silently_saved() -> None:
    async with transactional_session(disable_fks=True) as session:
        service = ScheduleService(session)
        _, (_a, b, _c) = await _chain(service)

        preview = await service.preview_activity_edit(b, ActivityUpdate(start_date="2024-01-02", duration_days=3))
        assert preview["start_date"] == "2024-01-02"
        assert (preview["network_start_date"], preview["network_end_date"]) == ("2024-01-08", "2024-01-10")
        assert preview["successors"] == []

        fits = await service.preview_activity_edit(b, ActivityUpdate(duration_days=3))
        assert fits["network_start_date"] is None
