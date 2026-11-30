"""The schedule's end date is where the work ends, not the completion milestone after it."""

from types import SimpleNamespace

import pytest

from app.modules.schedule.service import ScheduleService


class _Activities:
    # Mon 2026-11-30 start, 3 working days: last task ends Thu 2026-12-03;
    # the zero-length completion milestone sits on Fri 2026-12-04.
    rows = [("task", "2026-12-03"), ("milestone", "2026-12-04")]

    async def list_end_dates(self, schedule_id, *, include_milestones=True):
        return [end for kind, end in self.rows if include_milestones or kind != "milestone"]


class _Schedules:
    def __init__(self, end_date):
        self.schedule = SimpleNamespace(end_date=end_date)
        self.written = None

    async def get_by_id(self, schedule_id):
        return self.schedule

    async def update_fields(self, schedule_id, **fields):
        self.written = fields


def _service(activities, schedules):
    svc = ScheduleService.__new__(ScheduleService)
    svc.activity_repo = activities
    svc.schedule_repo = schedules
    return svc


@pytest.mark.asyncio
async def test_end_date_is_last_work_day_not_the_milestone():
    schedules = _Schedules("2026-12-04")
    await _service(_Activities(), schedules).sync_schedule_end_date(None)
    assert schedules.written == {"end_date": "2026-12-03"}


@pytest.mark.asyncio
async def test_milestone_only_schedule_keeps_the_milestone_end():
    acts = _Activities()
    acts.rows = [("milestone", "2026-12-04")]
    schedules = _Schedules("2026-12-01")
    await _service(acts, schedules).sync_schedule_end_date(None)
    assert schedules.written == {"end_date": "2026-12-04"}
