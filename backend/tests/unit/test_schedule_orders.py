"""Actual dates reach the answer; planning lists end their order with the id."""

import inspect
import uuid

import pytest

from app.modules.schedule.router import _activity_to_response
from app.modules.schedule_advanced.lps import LastPlannerService
from app.modules.schedule_advanced.repository import WeeklyWorkPlanRepository
from tests.unit.sql_capture import CaptureSession


def test_activity_answer_copies_the_actual_dates() -> None:
    source = inspect.getsource(_activity_to_response)

    assert "actual_start=" in source
    assert "actual_end=" in source


def test_constraints_log_and_board_break_ties_by_id() -> None:
    assert "str(c.id)" in inspect.getsource(LastPlannerService.constraints_log)
    assert "str(t[0].id)" in inspect.getsource(LastPlannerService.board)


@pytest.mark.asyncio
async def test_weekly_plans_end_with_the_id() -> None:
    session = CaptureSession()

    await WeeklyWorkPlanRepository(session).list_for_master(uuid.uuid4())  # type: ignore[arg-type]

    assert session.order_of_last().endswith("oe_schedule_advanced_weekly_plan.id DESC")
