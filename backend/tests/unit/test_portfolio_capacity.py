# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠Portfolio capacity-planning heatmap (Wave 2, item #5).

``ResourcesService.portfolio_capacity`` aggregates resource assignments across
every project into a week/month-bucketed utilization heatmap, flagging
over-allocation (>100% in a bucket) and cross-project competition (more than one
project drawing on the same resource in a bucket) — the signal portfolio
leveling exists to resolve.

Runs against an isolated throwaway PostgreSQL (``tests._pg``). ``disable_fks``
lets us seed projects without an owner row. Only an ``active`` project yields a
project row, so the projects the tests expect to see are seeded.
"""

from __future__ import annotations

import csv
import io
import uuid
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import pytest

from app.modules.projects.models import Project
from app.modules.resources.models import Assignment, Resource
from app.modules.resources.router import portfolio_capacity_export
from app.modules.resources.service import ResourcesService
from tests._pg import transactional_session


def _dt(y: int, m: int, d: int) -> datetime:
    return datetime(y, m, d, tzinfo=UTC)


async def _project(session, name: str, status: str = "active") -> uuid.UUID:
    project = Project(id=uuid.uuid4(), name=name, status=status, owner_id=uuid.uuid4())
    session.add(project)
    await session.flush()
    return project.id


async def _resource(session, name: str, *, status: str = "active", country: str | None = None) -> Resource:
    resource = Resource(
        id=uuid.uuid4(),
        code=f"R-{uuid.uuid4().hex[:8]}",
        name=name,
        resource_type="person",
        capacity_percent=100,
        status=status,
        metadata_={"country_code": country} if country else {},
    )
    session.add(resource)
    await session.flush()
    return resource


async def _book(session, resource: Resource, project_id: uuid.UUID, pct: int) -> None:
    session.add(
        Assignment(
            id=uuid.uuid4(),
            resource_id=resource.id,
            project_id=project_id,
            start_at=_dt(2026, 7, 6),
            end_at=_dt(2026, 7, 11),
            allocation_percent=pct,
            status="confirmed",
        )
    )
    await session.flush()


@pytest.mark.asyncio
async def test_portfolio_capacity_flags_cross_project_overallocation() -> None:
    async with transactional_session(disable_fks=True) as session:
        service = ResourcesService(session)

        carpenter = Resource(
            id=uuid.uuid4(),
            code=f"CARP-{uuid.uuid4().hex[:6]}",
            name="Carpenter One",
            resource_type="person",
            home_project_id=None,  # floating / shared across the org
        )
        session.add(carpenter)
        await session.flush()

        project_a = await _project(session, "A")
        project_b = await _project(session, "B")
        # Two confirmed assignments overlap the week of Jul 13-20: 80% on
        # project A and 60% on project B = 140% from two distinct projects.
        session.add_all(
            [
                Assignment(
                    id=uuid.uuid4(),
                    resource_id=carpenter.id,
                    project_id=project_a,
                    start_at=_dt(2026, 7, 1),
                    end_at=_dt(2026, 7, 31),
                    allocation_percent=80,
                    status="confirmed",
                ),
                Assignment(
                    id=uuid.uuid4(),
                    resource_id=carpenter.id,
                    project_id=project_b,
                    start_at=_dt(2026, 7, 13),
                    end_at=_dt(2026, 7, 20),
                    allocation_percent=60,
                    status="confirmed",
                ),
            ]
        )
        await session.flush()

        result = await service.portfolio_capacity(_dt(2026, 7, 1), _dt(2026, 8, 1), bucket="week")

        assert result["total_resources"] == 1
        assert result["floating_resources"] == 1
        assert result["conflict_resources"] == 1
        assert len(result["resources"]) == 1

        row = result["resources"][0]
        assert row["resource_id"] == carpenter.id
        assert row["is_floating"] is True
        assert row["has_conflict"] is True
        assert row["peak_allocation_percent"] == 140

        # Find the bucket where both projects overlap.
        cross = [c for c in row["cells"] if c["cross_project"]]
        assert cross, "expected at least one cross-project bucket"
        peak_cell = max(cross, key=lambda c: c["allocation_percent"])
        assert peak_cell["allocation_percent"] == 140
        assert peak_cell["over_allocated"] is True
        assert {p["allocation_percent"] for p in peak_cell["projects"]} == {80, 60}
        assert {str(p["project_id"]) for p in peak_cell["projects"]} == {
            str(project_a),
            str(project_b),
        }


@pytest.mark.asyncio
async def test_portfolio_capacity_single_project_not_cross() -> None:
    async with transactional_session(disable_fks=True) as session:
        service = ResourcesService(session)
        crane = Resource(
            id=uuid.uuid4(),
            code=f"CRANE-{uuid.uuid4().hex[:6]}",
            name="Tower Crane",
            resource_type="equipment",
            home_project_id=uuid.uuid4(),  # project-local
        )
        session.add(crane)
        await session.flush()
        session.add(
            Assignment(
                id=uuid.uuid4(),
                resource_id=crane.id,
                project_id=uuid.uuid4(),
                start_at=_dt(2026, 7, 1),
                end_at=_dt(2026, 7, 15),
                allocation_percent=50,
                status="confirmed",
            )
        )
        await session.flush()

        result = await service.portfolio_capacity(_dt(2026, 7, 1), _dt(2026, 8, 1), bucket="week")
        assert result["conflict_resources"] == 0
        assert result["floating_resources"] == 0
        row = result["resources"][0]
        assert row["has_conflict"] is False
        assert all(not c["cross_project"] for c in row["cells"])
        assert all(not c["over_allocated"] for c in row["cells"])


@pytest.mark.asyncio
async def test_portfolio_capacity_ignores_cancelled_and_completed() -> None:
    async with transactional_session(disable_fks=True) as session:
        service = ResourcesService(session)
        res = Resource(
            id=uuid.uuid4(),
            code=f"LAB-{uuid.uuid4().hex[:6]}",
            name="Labourer",
            resource_type="person",
            home_project_id=None,
        )
        session.add(res)
        await session.flush()
        session.add_all(
            [
                Assignment(
                    id=uuid.uuid4(),
                    resource_id=res.id,
                    project_id=uuid.uuid4(),
                    start_at=_dt(2026, 7, 1),
                    end_at=_dt(2026, 7, 31),
                    allocation_percent=100,
                    status="cancelled",
                ),
                Assignment(
                    id=uuid.uuid4(),
                    resource_id=res.id,
                    project_id=uuid.uuid4(),
                    start_at=_dt(2026, 7, 1),
                    end_at=_dt(2026, 7, 31),
                    allocation_percent=100,
                    status="completed",
                ),
            ]
        )
        await session.flush()

        result = await service.portfolio_capacity(_dt(2026, 7, 1), _dt(2026, 8, 1), bucket="week")
        # Neither booking occupies capacity, so the resource is listed as free.
        (row,) = result["resources"]
        assert row["is_free"] is True and row["peak_allocation_percent"] == 0
        assert all(c["allocation_percent"] == 0 and c["projects"] == [] for c in row["cells"])


@pytest.mark.asyncio
async def test_on_hold_booking_occupies_capacity_without_a_project_row() -> None:
    async with transactional_session(disable_fks=True) as session:
        live = await _project(session, "Live")
        held = await _project(session, "Held", "on_hold")
        worker = await _resource(session, "Worker")
        await _book(session, worker, live, 60)
        await _book(session, worker, held, 70)

        result = await ResourcesService(session).portfolio_capacity(_dt(2026, 7, 6), _dt(2026, 7, 13))

        (cell,) = result["resources"][0]["cells"]
        assert cell["allocation_percent"] == 130 and cell["over_allocated"] is True
        assert [p["project_name"] for p in cell["projects"] if p["project_id"]] == ["Live"]
        assert [(p["project_name"], p["inactive"]) for p in cell["projects"] if not p["project_id"]] == [(None, True)]


@pytest.mark.asyncio
async def test_free_resources_follow_their_own_country_weekend() -> None:
    async with transactional_session(disable_fks=True) as session:
        emirati = await _resource(session, "Dubai", country="AE")
        saudi = await _resource(session, "Riyadh", country="SA")
        gone = await _resource(session, "Gone", status="inactive")

        # Thursday to Saturday: AE rests on Saturday, SA on Friday and Saturday.
        result = await ResourcesService(session).portfolio_capacity(_dt(2026, 7, 9), _dt(2026, 7, 12))

        rows = {r["resource_id"]: r for r in result["resources"]}
        assert gone.id not in rows
        for resource, days in ((emirati, 2), (saudi, 1)):
            cells = rows[resource.id]["cells"]
            assert [(c["allocation_percent"], c["capacity_percent"]) for c in cells] == [(0, 100)]
            assert cells[0]["available_days"] == days
        assert result["free_resources"] == result["total_resources"] == 2


@pytest.mark.asyncio
async def test_row_limit_keeps_conflicts_then_booked_then_free() -> None:
    async with transactional_session(disable_fks=True) as session:
        live = await _project(session, "Live")
        await _resource(session, "A free")
        booked = await _resource(session, "B booked")
        clash = await _resource(session, "C clash")
        await _book(session, booked, live, 50)
        await _book(session, clash, live, 150)

        result = await ResourcesService(session).portfolio_capacity(_dt(2026, 7, 6), _dt(2026, 7, 13), max_resources=2)

        assert [r["name"] for r in result["resources"]] == ["C clash", "B booked"]
        assert result["total_resources"] == 3


@pytest.mark.asyncio
async def test_leveling_grid_masks_and_never_targets_a_project_out_of_reach() -> None:
    async with transactional_session(disable_fks=True) as session:
        mine = await _project(session, "Mine")
        theirs = await _project(session, "Theirs")
        worker = await _resource(session, "Worker")
        await _book(session, worker, mine, 80)
        await _book(session, worker, theirs, 40)

        result = await ResourcesService(session).portfolio_leveling(
            _dt(2026, 7, 6), _dt(2026, 7, 13), visible_project_ids={mine}
        )

        (row,) = result["resources"]
        (cell,) = row["cells"]
        assert cell["allocation_percent"] == 120
        hidden = [b for b in cell["bookings"] if b["masked"]]
        assert [(b["project_id"], b["project_name"], b["allocation_percent"]) for b in hidden] == [(None, None, 40)]
        # The smaller booking would be the usual pick; it is out of reach.
        assert [s["target_project_id"] for s in row["suggestions"]] == [mine]


@pytest.mark.asyncio
async def test_capacity_export_is_not_cut_at_the_screen_row_limit() -> None:
    async with transactional_session(disable_fks=True) as session:
        session.add_all(
            Resource(id=uuid.uuid4(), code=f"CUT-{uuid.uuid4().hex[:8]}", name=f"Worker {i}", resource_type="person")
            for i in range(201)
        )
        await session.flush()

        with patch("app.modules.resources.router.accessible_project_ids", AsyncMock(return_value=None)):
            response = await portfolio_capacity_export(
                user_id=str(uuid.uuid4()),
                session=session,
                start=_dt(2026, 7, 6),
                end=_dt(2026, 7, 13),
                bucket="week",
                service=ResourcesService(session),
            )

        rows = list(csv.DictReader(io.StringIO(response.body.decode("utf-8-sig"))))
        assert len({r["resource_code"] for r in rows if r["resource_code"].startswith("CUT-")}) == 201
