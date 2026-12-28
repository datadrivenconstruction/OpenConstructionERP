# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
"""Assignment actual hours: approved Field Time, with a manual override that wins."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from app.modules.field_time.models import FieldTimesheet, FieldTimesheetLine
from app.modules.resources.actual_hours import resolve_actual_hours
from app.modules.resources.models import Assignment, Resource
from app.modules.resources.schemas import AssignmentProposeRequest, AssignmentResponse, AssignmentUpdate
from app.modules.resources.service import ResourcesService
from app.modules.resources.validators import register_resources_rules
from tests._pg import transactional_session

D = Decimal


def test_override_wins_even_when_zero() -> None:
    assert resolve_actual_hours(D("8"), D("0"), has_field_time=True) == (D("0"), "manual")


def test_field_time_used_without_override_and_none_when_empty() -> None:
    assert resolve_actual_hours(D("8"), None, has_field_time=True) == (D("8"), "field_time")
    assert resolve_actual_hours(D("0"), None, has_field_time=False) == (D("0"), "none")


async def _setup(session, override=None):
    res = Resource(id=uuid.uuid4(), code=f"R-{uuid.uuid4().hex[:8]}", name="W", resource_type="person")
    session.add(res)
    project = uuid.uuid4()
    a = Assignment(
        id=uuid.uuid4(),
        resource_id=res.id,
        project_id=project,
        start_at=datetime(2026, 6, 1, tzinfo=UTC),
        end_at=datetime(2026, 6, 5, tzinfo=UTC),
        status="confirmed",
        actual_override_h=override,
    )
    session.add(a)
    await session.flush()
    return res, project, a


async def _sheet(session, project, res_id, day, hours, status):
    ts = FieldTimesheet(id=uuid.uuid4(), project_id=project, date=day, status=status, reference=uuid.uuid4().hex[:8])
    session.add(ts)
    await session.flush()
    session.add(FieldTimesheetLine(id=uuid.uuid4(), timesheet_id=ts.id, resource_id=res_id, hours=D(hours)))
    await session.flush()


@pytest.mark.asyncio
async def test_actual_hours_come_from_approved_field_time_only() -> None:
    async with transactional_session(disable_fks=True) as session:
        res, project, a = await _setup(session)
        await _sheet(session, project, res.id, date(2026, 6, 2), "8", "approved")
        await _sheet(session, project, res.id, date(2026, 6, 3), "6.5", "approved")
        await _sheet(session, project, res.id, date(2026, 6, 4), "9", "submitted")  # not approved
        await _sheet(session, project, res.id, date(2026, 6, 20), "9", "approved")  # outside window
        await _sheet(session, uuid.uuid4(), res.id, date(2026, 6, 2), "9", "approved")  # other project
        out = await ResourcesService(session).get_assignment_actual_hours(a)
        assert out["actual_h"] == D("14.5")
        assert out["source"] == "field_time"
        assert out["override_h"] is None


@pytest.mark.asyncio
async def test_manual_override_wins_over_field_time() -> None:
    async with transactional_session(disable_fks=True) as session:
        res, project, a = await _setup(session, override=D("20"))
        await _sheet(session, project, res.id, date(2026, 6, 2), "8", "approved")
        out = await ResourcesService(session).get_assignment_actual_hours(a)
        assert out["actual_h"] == D("20")
        assert out["source"] == "manual"
        assert out["field_time_h"] == D("8")


@pytest.mark.asyncio
async def test_many_assignments_get_the_same_hours_as_one_by_one() -> None:
    async with transactional_session(disable_fks=True) as session:
        svc = ResourcesService(session)
        res, project, a = await _setup(session)
        _, _, b = await _setup(session, override=D("3"))
        await _sheet(session, project, res.id, date(2026, 6, 2), "8", "approved")
        await _sheet(session, project, res.id, date(2026, 6, 20), "9", "approved")  # outside window
        both = await svc.actual_hours_by_assignment([a, b])
        assert both[a.id] == await svc.get_assignment_actual_hours(a)
        assert both[a.id]["actual_h"] == D("8") and both[b.id]["actual_h"] == D("3")


@pytest.mark.asyncio
async def test_board_shows_the_effort_except_for_projects_the_caller_cannot_open() -> None:
    async with transactional_session(disable_fks=True) as session:
        svc = ResourcesService(session)
        _, project, a = await _setup(session, override=D("80"))
        a.planned_effort_h, a.remaining_effort_h, a.status = D("100"), D("40"), "in_progress"
        await session.flush()

        async def shown(visible) -> AssignmentResponse:
            session.expunge_all()
            window = (datetime(2026, 6, 1, tzinfo=UTC), datetime(2026, 6, 30, tzinfo=UTC))
            entries = await svc.board(*window, visible_project_ids=visible)
            (row,) = [x for e in entries for x in e["assignments"] if x.id == a.id]
            return AssignmentResponse.model_validate(row)

        effort = (await shown({project})).effort
        assert effort is not None
        assert (effort.forecast_h, effort.difference_h, effort.difference_pct) == (D("120"), D("20"), D("20.0"))
        assert (await shown({uuid.uuid4()})).effort is None


@pytest.mark.asyncio
async def test_entered_hours_survive_a_change_of_dates_and_percentage() -> None:
    async with transactional_session(disable_fks=True) as session:
        svc = ResourcesService(session)
        res, project, _ = await _setup(session)
        a = await svc.propose_assignment(
            AssignmentProposeRequest(
                resource_id=res.id,
                project_id=project,
                start_at=datetime(2026, 7, 1, tzinfo=UTC),
                end_at=datetime(2026, 7, 10, tzinfo=UTC),
                planned_effort_h=D("100"),
                remaining_effort_h=D("40"),
            )
        )
        await svc.update_assignment(
            a.id, AssignmentUpdate(end_at=datetime(2026, 8, 10, tzinfo=UTC), allocation_percent=50)
        )
        assert (a.planned_effort_h, a.remaining_effort_h) == (D("100"), D("40"))


@pytest.mark.asyncio
async def test_validation_reports_missing_remaining_hours_and_overrun() -> None:
    register_resources_rules()
    async with transactional_session(disable_fks=True) as session:
        _, _, a = await _setup(session, override=D("110"))
        a.planned_effort_h, a.status = D("100"), "in_progress"
        await session.flush()
        report = await ResourcesService(session).validate_assignment(a.id)
        assert {f.rule_id for f in report.findings} == {
            "resources.effort_remaining_missing",
            "resources.effort_over_plan",
        }
