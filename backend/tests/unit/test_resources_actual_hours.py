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
from app.modules.resources.service import ResourcesService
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
