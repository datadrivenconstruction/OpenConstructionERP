# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
"""Capacity Planning never names a project the caller cannot open."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.projects.models import Project
from app.modules.resources.models import Assignment, Resource
from app.modules.schedule.models import Activity, Schedule
from app.modules.users.models import User
from tests._pg import transactional_session
from tests.unit.test_resources_levelling_service import _app, _client

PERMS = ["resources.read", "resources.assign"]
SECRET = "Zebra"


@pytest_asyncio.fixture
async def session() -> AsyncIterator[AsyncSession]:
    async with transactional_session() as s:
        yield s


async def _two_projects(session: AsyncSession) -> dict:
    """One person booked on the caller's project and on somebody else's."""
    users = [User(email=f"hp{uuid.uuid4().hex[:8]}@test.com", hashed_password="x", role="editor") for _ in range(2)]
    session.add_all(users)
    await session.flush()
    mine = Project(name="Open works", owner_id=users[0].id)
    theirs = Project(name=f"{SECRET} tower", owner_id=users[1].id)
    session.add_all([mine, theirs])
    res = Resource(code=f"HP-{uuid.uuid4().hex[:6]}", name="Planner", resource_type="person", capacity_percent=100)
    session.add(res)
    await session.flush()
    for project, label in ((mine, "Open task"), (theirs, f"{SECRET} task")):
        sched = Schedule(project_id=project.id, name="Main")
        session.add(sched)
        await session.flush()
        act = Activity(
            schedule_id=sched.id,
            name=label,
            start_date="2027-01-04",
            end_date="2027-01-08",
            resources=[{"type": "labor", "trade": "mason", "man_hours": 40}],
        )
        session.add(act)
        await session.flush()
        session.add(
            Assignment(
                resource_id=res.id,
                project_id=project.id,
                activity_id=act.id,
                start_at=datetime(2027, 1, 4, tzinfo=UTC),
                end_at=datetime(2027, 1, 9, tzinfo=UTC),
                allocation_percent=80,
                status="confirmed",
            )
        )
    await session.flush()
    return {"user": users[0], "mine": mine, "theirs": theirs, "res": res}


WINDOW = "start=2027-01-04T00:00:00Z&end=2027-02-01T00:00:00Z"


@pytest.mark.asyncio
async def test_no_read_or_export_names_the_hidden_project(session: AsyncSession) -> None:
    w = await _two_projects(session)
    hidden_id = str(w["theirs"].id)
    async with _client(_app(session, w["user"].id, "editor", PERMS)) as c:
        urls = (
            f"/v1/resources/portfolio/capacity?{WINDOW}",
            f"/v1/resources/portfolio/capacity/export?{WINDOW}",
            "/v1/resources/portfolio/workforce-demand?start=2027-01-04&weeks=4",
            f"/v1/resources/board/?{WINDOW}",
            "/v1/resources/portfolio/labour-budget",
        )
        for url in urls:
            r = await c.get(url)
            assert r.status_code == 200, (url, r.text)
            assert SECRET not in r.text, url
        demand = (await c.get(urls[2])).text
        assert hidden_id not in demand and "Open task" in demand
