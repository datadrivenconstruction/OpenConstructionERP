# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
"""Portfolio grids on the daily capacity engine: part-time, holidays, leave, windows."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime

import pytest

from app.modules.resources.models import Assignment, AvailabilityWindow, Resource
from app.modules.resources.service import ResourcesService
from app.modules.staffing.models import LeaveRecord, PersonnelFile
from app.modules.teams.models import RosterMember
from tests._pg import transactional_session


def _dt(y: int, m: int, d: int) -> datetime:
    return datetime(y, m, d, tzinfo=UTC)


async def _resource(session, *, capacity: int | None, country: str | None = None, contact_id=None) -> Resource:
    r = Resource(
        id=uuid.uuid4(),
        code=f"R-{uuid.uuid4().hex[:8]}",
        name="Worker",
        resource_type="person",
        capacity_percent=capacity,
        contact_id=contact_id,
        metadata_={"country_code": country} if country else {},
    )
    session.add(r)
    await session.flush()
    return r


async def _book(session, rid, start: datetime, end: datetime, pct: int) -> None:
    session.add(
        Assignment(
            id=uuid.uuid4(),
            resource_id=rid,
            project_id=uuid.uuid4(),
            start_at=start,
            end_at=end,
            allocation_percent=pct,
            status="confirmed",
        )
    )
    await session.flush()


@pytest.mark.asyncio
async def test_part_time_resource_is_overloaded_by_a_load_a_full_timer_absorbs() -> None:
    async with transactional_session(disable_fks=True) as session:
        svc = ResourcesService(session)
        half = await _resource(session, capacity=50)
        full = await _resource(session, capacity=100)
        for r in (half, full):
            await _book(session, r.id, _dt(2026, 6, 1), _dt(2026, 6, 6), 80)
        grid = await svc.portfolio_leveling(_dt(2026, 6, 1), _dt(2026, 6, 8), bucket="week")
        rows = {r["resource_id"]: r for r in grid["resources"]}
        assert rows[half.id]["has_overload"] is True
        assert rows[half.id]["cells"][0]["overload_days"] == 5
        assert rows[full.id]["has_overload"] is False


@pytest.mark.asyncio
async def test_non_concurrent_bookings_in_one_week_do_not_add_up() -> None:
    async with transactional_session(disable_fks=True) as session:
        svc = ResourcesService(session)
        r = await _resource(session, capacity=100)
        await _book(session, r.id, _dt(2026, 6, 1), _dt(2026, 6, 3), 70)
        await _book(session, r.id, _dt(2026, 6, 3), _dt(2026, 6, 6), 70)
        heat = await svc.portfolio_capacity(_dt(2026, 6, 1), _dt(2026, 6, 8), bucket="week")
        assert heat["conflict_resources"] == 0
        assert heat["resources"][0]["cells"][0]["allocation_percent"] == 70
        lev = await svc.portfolio_leveling(_dt(2026, 6, 1), _dt(2026, 6, 8), bucket="week")
        assert lev["overloaded_resources"] == 0


@pytest.mark.asyncio
async def test_public_holiday_and_weekend_carry_no_demand() -> None:
    async with transactional_session(disable_fks=True) as session:
        svc = ResourcesService(session)
        r = await _resource(session, capacity=100, country="DE")
        # 25-26 Dec 2026: Christmas Day (Fri) and a Saturday
        await _book(session, r.id, _dt(2026, 12, 25), _dt(2026, 12, 27), 200)
        heat = await svc.portfolio_capacity(_dt(2026, 12, 21), _dt(2026, 12, 28), bucket="week")
        (row,) = heat["resources"]
        assert row["peak_allocation_percent"] == 0 and row["has_conflict"] is False
        # the same booking with no country knows no holiday: Friday is a worked day
        r2 = await _resource(session, capacity=100)
        await _book(session, r2.id, _dt(2026, 12, 25), _dt(2026, 12, 27), 200)
        heat = await svc.portfolio_capacity(_dt(2026, 12, 21), _dt(2026, 12, 28), bucket="week")
        assert heat["conflict_resources"] == 1


@pytest.mark.asyncio
async def test_availability_window_blocks_days_and_flags_the_booked_work() -> None:
    async with transactional_session(disable_fks=True) as session:
        svc = ResourcesService(session)
        r = await _resource(session, capacity=100)
        await _book(session, r.id, _dt(2026, 6, 1), _dt(2026, 6, 6), 60)
        session.add(
            AvailabilityWindow(
                id=uuid.uuid4(),
                resource_id=r.id,
                window_type="sick",
                start_at=_dt(2026, 6, 2),
                end_at=_dt(2026, 6, 4),
            )
        )
        await session.flush()
        lev = await svc.portfolio_leveling(_dt(2026, 6, 1), _dt(2026, 6, 8), bucket="week")
        cell = lev["resources"][0]["cells"][0]
        assert cell["overload_days"] == 2
        assert cell["available_days"] == 3
        assert lev["resources"][0]["suggestions"] == [] or lev["resources"][0]["has_overload"]


@pytest.mark.asyncio
async def test_approved_staffing_leave_reduces_capacity_cancelled_does_not() -> None:
    async with transactional_session(disable_fks=True) as session:
        svc = ResourcesService(session)
        contact = uuid.uuid4()
        project = uuid.uuid4()
        member = RosterMember(id=uuid.uuid4(), project_id=project, contact_id=contact, display_name="W")
        session.add(member)
        await session.flush()
        pf = PersonnelFile(id=uuid.uuid4(), project_id=project, roster_member_id=member.id)
        session.add(pf)
        await session.flush()
        session.add_all(
            [
                LeaveRecord(
                    id=uuid.uuid4(),
                    project_id=project,
                    personnel_file_id=pf.id,
                    leave_type="annual",
                    from_date=date(2026, 6, 2),
                    to_date=date(2026, 6, 3),
                    status="approved",
                ),
                LeaveRecord(
                    id=uuid.uuid4(),
                    project_id=project,
                    personnel_file_id=pf.id,
                    leave_type="annual",
                    from_date=date(2026, 6, 4),
                    to_date=date(2026, 6, 5),
                    status="cancelled",
                ),
            ]
        )
        r = await _resource(session, capacity=100, contact_id=contact)
        await _book(session, r.id, _dt(2026, 6, 1), _dt(2026, 6, 6), 50)
        lev = await svc.portfolio_leveling(_dt(2026, 6, 1), _dt(2026, 6, 8), bucket="week")
        cell = lev["resources"][0]["cells"][0]
        assert cell["overload_days"] == 2
        assert cell["available_days"] == 3


@pytest.mark.asyncio
async def test_assignment_effort_fields_roundtrip() -> None:
    async with transactional_session() as session:
        r = await _resource(session, capacity=100)
        svc = ResourcesService(session)
        from decimal import Decimal

        from app.modules.resources.schemas import AssignmentCreate, AssignmentUpdate

        a = await svc.create_assignment(
            AssignmentCreate(
                resource_id=r.id,
                start_at=_dt(2026, 12, 7),
                end_at=_dt(2026, 12, 11),
                allocation_percent=50,
                planned_effort_h=Decimal("80"),
                remaining_effort_h=Decimal("40"),
                priority=2,
            )
        )
        a = await svc.update_assignment(a.id, AssignmentUpdate(remaining_effort_h=Decimal("30"), priority=None))
        assert (a.planned_effort_h, a.remaining_effort_h, a.priority) == (Decimal("80"), Decimal("30"), 2)
