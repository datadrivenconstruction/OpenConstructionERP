"""Editing duration, start and finish of one activity keeps the three consistent."""

from __future__ import annotations

import pytest
from fastapi import HTTPException

from tests.modules.schedule.test_boq_quantity_followup import _by_name, _plan


@pytest.mark.asyncio
async def test_a_typed_duration_moves_the_finish_and_a_typed_finish_sets_the_duration() -> None:
    from app.modules.schedule.schemas import ActivityUpdate
    from tests._pg import transactional_session

    async with transactional_session() as session:
        service, schedule_id, _ = await _plan(session)
        pour = (await _by_name(session, schedule_id))["Pour"]
        start = pour.start_date

        await service.update_activity(pour.id, ActivityUpdate(duration_days=5))
        moved = (await _by_name(session, schedule_id))["Pour"]
        assert moved.duration_days == 5
        assert moved.end_date > start

        await service.update_activity(pour.id, ActivityUpdate(end_date=start))
        short = (await _by_name(session, schedule_id))["Pour"]
        assert short.duration_days == 1
        assert short.end_date == start


@pytest.mark.asyncio
async def test_a_finish_before_the_start_is_refused_even_when_only_the_finish_is_sent() -> None:
    from app.modules.schedule.schemas import ActivityUpdate
    from tests._pg import transactional_session

    async with transactional_session() as session:
        service, schedule_id, _ = await _plan(session)
        pour = (await _by_name(session, schedule_id))["Pour"]
        with pytest.raises(HTTPException) as err:
            await service.update_activity(pour.id, ActivityUpdate(end_date="1999-01-01"))
        assert err.value.status_code == 422


@pytest.mark.asyncio
async def test_zero_duration_makes_a_milestone_and_a_milestone_keeps_its_point() -> None:
    from app.modules.schedule.schemas import ActivityUpdate
    from tests._pg import transactional_session

    async with transactional_session() as session:
        service, schedule_id, _ = await _plan(session)
        pour = (await _by_name(session, schedule_id))["Pour"]
        done = await service.update_activity(pour.id, ActivityUpdate(duration_days=0))
        assert done.activity_type == "milestone"
        assert done.end_date == done.start_date

        with pytest.raises(HTTPException):
            await service.update_activity(pour.id, ActivityUpdate(end_date="2999-01-01"))

        moved = await service.update_activity(pour.id, ActivityUpdate(start_date="2031-03-03"))
        assert moved.start_date[:10] == moved.end_date[:10] == "2031-03-03"
