"""An approved change with a time impact waits for the planner; no schedule date moves by itself.

Routes, ownership checks, the approval subscriber and SQL run on a
rollback-isolated PostgreSQL database; only authentication is supplied.
"""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

import app.modules.notifications._wave5_cross_module_subscribers as w5
from app.core.events import Event
from app.dependencies import get_current_user_payload, get_session
from app.modules.changeorders.models import ChangeOrder, ChangeOrderItem
from app.modules.contracts import router as contracts_router
from app.modules.contracts.models import Contract, EOTClaim
from app.modules.contracts.permissions import register_contracts_permissions
from app.modules.notifications import service as notification_service
from app.modules.notifications.models import Notification
from app.modules.projects.models import Project
from app.modules.schedule import router as schedule_router
from app.modules.schedule.models import Activity, Schedule, ScheduleBaseline, ScheduleChangeRecord
from app.modules.schedule.permissions import register_schedule_permissions
from app.modules.schedule.schemas import HANDLED_CHANGES_KEY, ScheduleUpdate
from app.modules.schedule.service import ScheduleService
from app.modules.users.models import User
from app.modules.variations.models import ExtensionOfTimeClaim, VariationOrder
from tests._pg import transactional_session

FINISH = "2026-06-30"


@pytest.fixture(autouse=True)
def _quiet(monkeypatch):
    register_schedule_permissions()
    register_contracts_permissions()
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

    async def post(self, schedule: Schedule, action: str, status: int = 200, **body) -> dict:
        response = await self.client.post(f"/schedule/schedules/{schedule.id}/approved-changes/{action}", json=body)
        assert response.status_code == status, response.text
        return response.json()

    async def contract(self, code: str | None = None, **over) -> Contract:
        fields = {"project_id": self.project.id, "code": code or f"C-{uuid.uuid4().hex[:8]}", "title": "Main works"}
        return await self.add(Contract(**{**fields, **over}))

    async def contract_eot(self, contract: Contract, days: int = 10, **over) -> EOTClaim:
        fields = {"eot_number": "EOT-1", "days_claimed": days, "days_granted": days, "status": "granted"}
        return await self.add(EOTClaim(**{"contract_id": contract.id, "decision_date": "2026-02-10", **fields, **over}))

    async def variation_eot(self, days: int | None = 10, **over) -> ExtensionOfTimeClaim:
        fields = {"description": "Late access", "status": "granted", "granted_days": days, "requested_days": 10}
        return await self.add(ExtensionOfTimeClaim(**{"project_id": self.project.id, **fields, **over}))


def ref(kind: str, row) -> dict:
    return {"kind": kind, "id": str(row.id)}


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
        app.include_router(contracts_router.router, prefix="/contracts")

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
        assert (await w.listed(schedule))["handled"][0]["handling"] == handling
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


@pytest.mark.asyncio
async def test_a_mark_made_before_the_table_existed_still_counts(monkeypatch):
    async with world(monkeypatch) as w:
        order = await w.change("CO-001")
        mark = {"by": str(w.owner.id), "at": "2026-02-05T08:00:00+00:00", "note": "Old"}
        schedule = await w.schedule(metadata_={HANDLED_CHANGES_KEY: {str(order.id): mark}})
        listed = await w.listed(schedule)
        assert listed["awaiting"] == []
        assert (listed["handled"][0]["handling"]["by_name"], listed["handled"][0]["handling"]["note"]) == (
            "Planner",
            "Old",
        )


@pytest.mark.asyncio
async def test_a_change_of_scope_without_extra_days_is_listed(monkeypatch):
    async with world(monkeypatch) as w:
        schedule = await w.schedule()
        scoped = await w.change("CO-001", 0)
        for kind, before, after in (("removed", 5, 0), ("added", 0, 3), ("modified", 5, 7), ("modified", 4, 4)):
            await w.add(
                ChangeOrderItem(
                    change_order_id=scoped.id,
                    description=kind,
                    change_type=kind,
                    original_quantity=before,
                    new_quantity=after,
                )
            )
        # Only a new price on the same quantity, and an order with nothing in it: nothing to plan.
        repriced = await w.change("CO-002", 0, cost_impact=500)
        await w.add(
            ChangeOrderItem(
                change_order_id=repriced.id,
                description="Rate",
                change_type="modified",
                original_quantity=4,
                new_quantity=4,
                new_rate=9,
            )
        )
        await w.change("CO-003", 0)
        listed = await w.listed(schedule)
        assert codes(listed["awaiting"]) == ["CO-001"]
        row = listed["awaiting"][0]
        assert row["days"] == 0 and row["scope"] == {"added": 1, "removed": 1, "changed": 1}


@pytest.mark.asyncio
async def test_extensions_from_contracts_and_variations_are_listed(monkeypatch):
    async with world(monkeypatch) as w:
        schedule = await w.schedule()
        contract = await w.contract()
        await w.contract_eot(contract, 7)
        await w.contract_eot(contract, 9, eot_number="EOT-2", status="under_review")
        await w.contract_eot(contract, 0, eot_number="EOT-3", status="rejected")
        await w.variation_eot(None, decision_at="2026-02-11")
        await w.variation_eot(4, status="submitted")
        await w.add(
            VariationOrder(
                project_id=w.project.id, code="VO-1", title="Lift", final_schedule_days=3, agreed_at="2026-02-12"
            )
        )
        # Its change order is not approved yet, so the variation order is not either.
        waiting = await w.add(VariationOrder(project_id=w.project.id, code="VO-2", title="Roof", final_schedule_days=5))
        await w.change("CO-9", 5, status="draft", metadata_={"variation_order_id": str(waiting.id)})
        rows = (await w.listed(schedule))["awaiting"]
        assert [(r["kind"], r["code"], r["days"]) for r in rows] == [
            ("contract_eot", "EOT-1", 7),
            ("variation_eot", "", None),
            ("variation_order", "VO-1", 3),
        ]


@pytest.mark.asyncio
async def test_a_stored_link_makes_two_records_one_extension(monkeypatch):
    async with world(monkeypatch) as w:
        schedule = await w.schedule()
        raised = await w.variation_eot(10)
        claim = await w.contract_eot(await w.contract(), 10, linked_delay_event_id=raised.id)
        order = await w.add(VariationOrder(project_id=w.project.id, code="VO-1", title="Lift", final_schedule_days=6))
        change = await w.change("CO-001", 6, metadata_={"variation_order_id": str(order.id)})
        rows = (await w.listed(schedule))["awaiting"]
        assert [(r["id"], [a["id"] for a in r["also"]]) for r in rows] == [
            (str(change.id), []),
            (str(claim.id), [str(raised.id)]),
        ]
        body = await w.post(schedule, "handled", changes=[ref("variation_eot", raised)])
        assert codes(body["awaiting"]) == ["CO-001"] and len(body["handled"]) == 1


@pytest.mark.asyncio
async def test_one_delay_behind_two_contracts_stays_two_extensions(monkeypatch):
    async with world(monkeypatch) as w:
        schedule = await w.schedule()
        raised = await w.variation_eot(10)
        for number in ("EOT-A", "EOT-B"):
            await w.contract_eot(await w.contract(), 10, eot_number=number, linked_delay_event_id=raised.id)
        assert len((await w.listed(schedule))["awaiting"]) == 3


@pytest.mark.asyncio
async def test_the_planner_links_and_unlinks_records_of_one_extension(monkeypatch):
    async with world(monkeypatch) as w:
        schedule = await w.schedule()
        change = await w.change("CO-001", 10)
        claim = await w.contract_eot(await w.contract(), 12)
        # Nothing proves they are one, so both are shown.
        assert len((await w.listed(schedule))["awaiting"]) == 2

        link = {"change": ref("change_order", change), "same_as": ref("contract_eot", claim)}
        body = await w.post(schedule, "link", **link)
        (row,) = body["awaiting"]
        assert (row["id"], row["days"]) == (str(claim.id), 12)
        assert [(a["id"], a["days"], a["linked"]) for a in row["also"]] == [(str(change.id), 10, True)]

        assert await w.post(schedule, "link", **link) == body
        body = await w.post(schedule, "link", change=ref("change_order", change), same_as=None)
        assert len(body["awaiting"]) == 2

        await w.post(schedule, "link", **link)
        body = await w.post(schedule, "handled", changes=[ref("change_order", change)])
        assert body["awaiting"] == [] and len(body["handled"]) == 1


@pytest.mark.asyncio
async def test_a_third_record_joins_the_same_extension(monkeypatch):
    async with world(monkeypatch) as w:
        schedule = await w.schedule()
        a, b, c = [await w.change(f"CO-{n}", n) for n in (1, 2, 3)]
        await w.post(schedule, "link", change=ref("change_order", a), same_as=ref("change_order", b))
        body = await w.post(schedule, "link", change=ref("change_order", b), same_as=ref("change_order", c))
        (row,) = body["awaiting"]
        assert (row["code"], sorted(x["code"] for x in row["also"])) == ("CO-3", ["CO-1", "CO-2"])
        # The other way round adds nothing and turns nothing over.
        body = await w.post(schedule, "link", change=ref("change_order", c), same_as=ref("change_order", a))
        assert codes(body["awaiting"]) == ["CO-3"]


@pytest.mark.asyncio
async def test_records_of_different_contracts_are_not_linked(monkeypatch):
    async with world(monkeypatch) as w:
        schedule = await w.schedule()
        one = await w.contract_eot(await w.contract(), 10)
        two = await w.contract_eot(await w.contract(), 10)
        body = await w.post(schedule, "link", 409, change=ref("contract_eot", one), same_as=ref("contract_eot", two))
        assert body["detail"]["error"] == "extension_contracts_differ"


@pytest.mark.asyncio
async def test_a_change_belongs_to_the_schedule_the_planner_names(monkeypatch):
    async with world(monkeypatch) as w:
        shell, fitout = await w.schedule(name="Shell"), await w.schedule(name="Fit-out")
        order = await w.change("CO-001")
        change = ref("change_order", order)
        body = await w.post(shell, "assign", change=change)
        assert body["awaiting"][0]["schedule_name"] == "Shell"
        other = await w.listed(fitout)
        assert other["awaiting"] == [] and codes(other["elsewhere"]) == ["CO-001"]
        refused = await w.post(fitout, "handled", 409, changes=[change])
        assert refused["detail"]["error"] == "change_on_other_schedule"

        await w.post(fitout, "assign", change=change)
        body = await w.post(fitout, "handled", changes=[change])
        assert body["handled"][0]["schedule_name"] == "Fit-out"
        assert (await w.post(shell, "assign", 409, change=change))["detail"]["error"] == "change_already_handled"


@pytest.mark.asyncio
async def test_a_closed_schedule_holds_no_change_back(monkeypatch):
    async with world(monkeypatch) as w:
        old, live = await w.schedule(name="Old"), await w.schedule(name="Live")
        order = await w.change("CO-001")
        await w.post(old, "assign", change=ref("change_order", order))
        assert (await w.listed(live))["awaiting"] == []
        old.status = "archived"
        await w.session.flush()
        assert codes((await w.listed(live))["awaiting"]) == ["CO-001"]


@pytest.mark.asyncio
@pytest.mark.tenant_isolation
async def test_links_and_assignments_stay_inside_the_project(monkeypatch):
    async with world(monkeypatch) as w:
        schedule = await w.schedule()
        order = await w.change("CO-001")
        elsewhere = await w.add(Project(name="Elsewhere", owner_id=w.outsider.id))
        foreign = await w.change("CO-900", project_id=elsewhere.id)
        ours, theirs = ref("change_order", order), ref("change_order", foreign)
        await w.post(schedule, "link", 404, change=ours, same_as=theirs)
        await w.post(schedule, "link", 404, change=theirs, same_as=ours)
        await w.post(schedule, "assign", 404, change=theirs)
        assert (await w.session.execute(select(ScheduleChangeRecord))).first() is None
        w.caller["role"] = "viewer"
        await w.post(schedule, "link", 403, change=ours, same_as=None)
        await w.post(schedule, "assign", 403, change=ours)


def test_the_approved_days_win_over_the_claimed_ones():
    from app.modules.schedule.granted_time import agreed_days

    assert agreed_days(4, 9, 9) == 4
    assert agreed_days(0, 9, 9) == 0
    assert agreed_days(None, 7, 0) == 7
    assert agreed_days(None, None, 6) == 6
