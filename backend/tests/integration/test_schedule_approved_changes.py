"""An approved change with a time impact waits for the planner; no schedule date moves by itself.

Routes, ownership checks, the approval subscriber and SQL run on a
rollback-isolated PostgreSQL database; only authentication is supplied.
"""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

import app.modules.notifications._wave5_cross_module_subscribers as w5
from app.core.events import Event
from app.dependencies import get_current_user_payload, get_session
from app.modules.changeorders.models import ChangeOrder
from app.modules.notifications import service as notification_service
from app.modules.notifications.models import Notification
from app.modules.projects.models import Project
from app.modules.schedule import router as schedule_router
from app.modules.schedule.models import Activity, Schedule, ScheduleBaseline
from app.modules.schedule.permissions import register_schedule_permissions
from app.modules.schedule.schemas import HANDLED_CHANGES_KEY, ScheduleUpdate
from app.modules.schedule.service import ScheduleService
from app.modules.users.models import User
from tests._pg import transactional_session

FINISH = "2026-06-30"


@pytest.fixture(autouse=True)
def _quiet(monkeypatch):
    register_schedule_permissions()
    monkeypatch.setattr(notification_service, "_safe_publish", AsyncMock())


class World:
    """One project with its owner, an outsider, and helpers to add rows."""

    def __init__(self, session, client, owner, outsider, project, caller) -> None:
        self.session = session
        self.client = client
        self.owner = owner
        self.outsider = outsider
        self.project = project
        self.caller = caller

    async def add(self, row):
        self.session.add(row)
        await self.session.flush()
        return row

    async def schedule(self, **over) -> Schedule:
        fields = {"schedule_type": "master", "status": "draft", "end_date": FINISH, "created_by": self.owner.id}
        return await self.add(Schedule(**{"project_id": self.project.id, "name": "Programme", **fields, **over}))

    async def change(self, code: str, days: int = 10, **over) -> ChangeOrder:
        fields = {"status": "approved", "approved_at": "2026-02-03T09:00:00", "schedule_impact_days": days}
        return await self.add(
            ChangeOrder(**{"project_id": self.project.id, "code": code, "title": f"Change {code}", **fields, **over})
        )

    async def approve(self, order: ChangeOrder) -> None:
        data = {
            "change_order_id": str(order.id),
            "project_id": str(order.project_id),
            "schedule_impact_days": order.schedule_impact_days,
        }
        await w5._on_changeorder_approved_schedule(Event(name="changeorder.approved", data=data))

    async def listed(self, schedule: Schedule) -> dict:
        response = await self.client.get(f"/schedule/schedules/{schedule.id}/approved-changes")
        assert response.status_code == 200, response.text
        return response.json()

    async def handle(self, schedule: Schedule, *orders: ChangeOrder, note: str | None = None):
        return await self.client.post(
            f"/schedule/schedules/{schedule.id}/approved-changes/handled",
            json={"change_order_ids": [str(o.id) for o in orders], "note": note},
        )


@asynccontextmanager
async def world(monkeypatch):
    async with transactional_session() as session:
        users = [
            User(
                email=f"{name}-{uuid.uuid4()}@example.test",
                full_name=name,
                hashed_password="x",
                role="editor",
                is_active=True,
            )
            for name in ("Planner", "Outsider")
        ]
        session.add_all(users)
        await session.flush()
        owner, outsider = users
        project = Project(name="Riverside Clinic", owner_id=owner.id)
        session.add(project)
        await session.flush()

        @asynccontextmanager
        async def same_session():
            yield session

        monkeypatch.setattr(w5, "async_session_factory", same_session)
        monkeypatch.setattr(session, "commit", session.flush)

        caller = {"sub": str(owner.id), "role": "editor", "permissions": []}
        app = FastAPI()
        app.include_router(schedule_router.router, prefix="/schedule")

        async def current_session():
            yield session

        app.dependency_overrides[get_session] = current_session
        app.dependency_overrides[get_current_user_payload] = lambda: caller
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            yield World(session, client, owner, outsider, project, caller)


def codes(rows: list[dict]) -> list[str]:
    return [row["code"] for row in rows]


@pytest.mark.asyncio
async def test_approval_leaves_the_unbaselined_plan_alone_and_lists_the_change(monkeypatch):
    async with world(monkeypatch) as w:
        schedule = await w.schedule()
        activity = await w.add(
            Activity(
                schedule_id=schedule.id,
                name="Excavation",
                start_date="2026-06-01",
                end_date=FINISH,
                actual_start="2026-06-02",
            )
        )
        order = await w.change("CO-001", 10)
        await w.change("CO-002", 0)
        await w.change("CO-003", 5, status="submitted", approved_at=None)
        await w.approve(order)

        for row in (schedule, activity):
            await w.session.refresh(row)
        assert schedule.end_date == FINISH
        assert (activity.start_date, activity.end_date, activity.actual_start) == ("2026-06-01", FINISH, "2026-06-02")

        listed = await w.listed(schedule)
        assert listed["working"] is True and listed["working_schedules"] == 1
        assert codes(listed["awaiting"]) == ["CO-001"]
        row = listed["awaiting"][0]
        assert (row["days"], row["title"], row["approved_at"]) == (10, "Change CO-001", "2026-02-03T09:00:00")

        notes = (await w.session.execute(select(Notification).where(Notification.entity_id == str(order.id)))).scalars()
        sent = [(n.user_id, n.title_key, n.body_context["days"]) for n in notes]
        assert sent == [(w.owner.id, "notifications.schedule.change_awaiting_planning.title", "10")]


@pytest.mark.asyncio
async def test_handling_clears_the_change_and_records_who_when_and_why(monkeypatch):
    async with world(monkeypatch) as w:
        schedule = await w.schedule(metadata_={"calendar_note": "kept"})
        order = await w.change("CO-001")
        response = await w.handle(schedule, order, note="Second pour moved")
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["awaiting"] == []
        handling = body["handled"][0]["handling"]
        assert (handling["by_name"], handling["note"]) == ("Planner", "Second pour moved")
        assert handling["at"]

        # Again: the first mark stands.
        again = (await w.handle(schedule, order, note="Overwritten")).json()
        assert again["handled"][0]["handling"] == handling

        # A client can neither drop nor forge the mark by editing the schedule.
        await ScheduleService(w.session).update_schedule(
            schedule.id, ScheduleUpdate(metadata={HANDLED_CHANGES_KEY: {}, "x": 1})
        )
        await w.session.refresh(schedule)
        assert schedule.metadata_["calendar_note"] == "kept" and schedule.metadata_["x"] == 1
        assert str(order.id) in schedule.metadata_[HANDLED_CHANGES_KEY]
        assert schedule.end_date == FINISH


@pytest.mark.asyncio
async def test_an_approved_baseline_stays_exactly_as_it_was(monkeypatch):
    async with world(monkeypatch) as w:
        schedule = await w.schedule()
        snapshot = {"activities": [{"id": "a", "end_date": FINISH}]}
        baseline = await w.add(
            ScheduleBaseline(
                schedule_id=schedule.id,
                project_id=w.project.id,
                name="B0",
                baseline_date="2026-01-05",
                snapshot_data=snapshot,
                is_active=True,
                metadata_={"approval": {"approved_by": "x"}},
            )
        )
        order = await w.change("CO-001")
        await w.approve(order)
        assert (await w.handle(schedule, order)).status_code == 200
        await w.session.refresh(baseline)
        assert baseline.snapshot_data == snapshot and baseline.is_active is True
        assert baseline.metadata_ == {"approval": {"approved_by": "x"}}


@pytest.mark.asyncio
async def test_every_working_master_shows_the_change_and_one_mark_clears_all(monkeypatch):
    async with world(monkeypatch) as w:
        records = [
            await w.schedule(name="Bid", schedule_type="baseline"),
            await w.schedule(name="Option", schedule_type="what_if"),
            await w.schedule(name="Frozen", status="frozen"),
            await w.schedule(name="Old", status="archived"),
        ]
        first = await w.schedule(name="Shell", status="active")
        second = await w.schedule(name="Fit-out")
        order = await w.change("CO-001")
        await w.approve(order)

        for record in records:
            assert (await w.listed(record))["working"] is False
            assert (await w.handle(record, order)).status_code == 409
        for schedule in (first, second):
            listed = await w.listed(schedule)
            assert codes(listed["awaiting"]) == ["CO-001"] and listed["working_schedules"] == 2

        assert (await w.handle(second, order)).status_code == 200
        assert (await w.listed(first))["awaiting"] == []
        for schedule in (*records, first, second):
            await w.session.refresh(schedule)
            assert schedule.end_date == FINISH


@pytest.mark.asyncio
async def test_two_orders_of_one_variation_are_one_extension(monkeypatch):
    async with world(monkeypatch) as w:
        schedule = await w.schedule()
        link = {"variation_order_id": str(uuid.uuid4())}
        await w.change("CO-001", metadata_=link)
        latest = await w.change("CO-002", metadata_=link, approved_at="2026-03-01T09:00:00")
        # The same days without a stored link prove nothing, so this one stays.
        await w.change("CO-003", approved_at="2026-04-01T09:00:00")
        assert codes((await w.listed(schedule))["awaiting"]) == ["CO-002", "CO-003"]
        body = (await w.handle(schedule, latest)).json()
        assert codes(body["awaiting"]) == ["CO-003"]


@pytest.mark.asyncio
async def test_a_reader_may_look_but_not_mark(monkeypatch):
    async with world(monkeypatch) as w:
        schedule = await w.schedule()
        order = await w.change("CO-001")
        w.caller["role"] = "viewer"
        assert codes((await w.listed(schedule))["awaiting"]) == ["CO-001"]
        assert (await w.handle(schedule, order)).status_code == 403


@pytest.mark.asyncio
@pytest.mark.tenant_isolation
async def test_another_project_is_out_of_reach_both_ways(monkeypatch):
    async with world(monkeypatch) as w:
        schedule = await w.schedule()
        order = await w.change("CO-001")
        elsewhere = await w.add(Project(name="Elsewhere", owner_id=w.outsider.id))
        foreign = await w.change("CO-900", project_id=elsewhere.id)

        assert codes((await w.listed(schedule))["awaiting"]) == ["CO-001"]
        assert (await w.handle(schedule, order, foreign)).status_code == 404
        assert codes((await w.listed(schedule))["awaiting"]) == ["CO-001"]

        w.caller["sub"] = str(w.outsider.id)
        url = f"/schedule/schedules/{schedule.id}/approved-changes"
        assert (await w.client.get(url)).status_code == 404
        assert (await w.handle(schedule, order)).status_code == 404


@pytest.mark.asyncio
async def test_nobody_is_told_when_there_is_no_working_schedule(monkeypatch):
    async with world(monkeypatch) as w:
        await w.schedule(schedule_type="baseline")
        order = await w.change("CO-001")
        await w.approve(order)
        found = await w.session.execute(select(Notification.id).where(Notification.entity_id == str(order.id)))
        assert found.first() is None


def test_the_approved_days_win_over_the_claimed_ones():
    from app.modules.schedule.approved_changes import agreed_days, one_row_per_variation

    assert agreed_days(4, 9, 9) == 4
    assert agreed_days(0, 9, 9) == 0
    assert agreed_days(None, 7, 0) == 7
    assert agreed_days(None, None, 6) == 6
    lone = SimpleNamespace(id=uuid.uuid4(), metadata_=None, approved_at=None)
    assert one_row_per_variation([lone]) == [[lone]]
