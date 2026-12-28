# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The submission checklist and the append-only decision history of a solicitation."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.modules.projects.models import Project
from app.modules.solicitations import logic
from app.modules.solicitations.router import router
from app.modules.solicitations.schemas import (
    BidDecisionSet,
    EstimateCreate,
    OurResultSet,
    RequirementCreate,
    RequirementUpdate,
    SolicitationCreate,
    SolicitationUpdate,
)
from app.modules.solicitations.service import SolicitationsService
from app.modules.users.models import User
from tests._pg import isolated_engine

DUE = datetime(2027, 1, 21, 12, tzinfo=UTC)


def _item(status: str = "open", **kw) -> dict:
    base = {
        "title": "Form",
        "mandatory": True,
        "status": status,
        "due_at": DUE,
        "due_timezone": "UTC",
        "prepared_by": None,
        "checked_by": None,
    }
    return {**base, **kw}


#: The worked example: 9 items, 7 mandatory, 5 of them checked, 1 ready, 1 open.
NINE = (
    [_item("checked")] * 5
    + [_item("ready"), _item("open"), _item("open", mandatory=False)]
    + [_item("checked", mandatory=False)]
)


@pytest.mark.parametrize(("now", "overdue"), [(DUE - timedelta(hours=1), 0), (DUE + timedelta(days=1), 2)])
def test_five_of_seven_checked_and_two_overdue_the_day_after(now, overdue) -> None:
    assert logic.checklist_summary(NINE, None, now) == {
        "mandatory_total": 7,
        "mandatory_checked": 5,
        "mandatory_left": 2,
        "mandatory_overdue": overdue,
    }


def test_optional_and_not_applicable_items_never_change_the_count() -> None:
    more = [*NINE, _item("open", mandatory=False), _item("not_applicable")]
    assert logic.checklist_summary(more, None, DUE) == logic.checklist_summary(NINE, None, DUE)


def test_without_its_own_time_an_item_is_overdue_once_the_bid_day_is_over_everywhere() -> None:
    item = _item(due_at=None)
    assert not logic.item_is_overdue(item, None, DUE)
    assert not logic.item_is_overdue(item, date(2027, 1, 21), datetime(2027, 1, 22, 11, tzinfo=UTC))
    assert logic.item_is_overdue(item, date(2027, 1, 21), datetime(2027, 1, 22, 12, tzinfo=UTC))


def test_due_after_the_bid_is_judged_in_the_zone_of_the_deadline() -> None:
    # 23:30 on the 21st in New York is already the 22nd in UTC.
    late = _item(due_at=datetime(2027, 1, 22, 4, 30, tzinfo=UTC), due_timezone="America/New_York")
    assert not logic.item_due_after_bid(late, date(2027, 1, 21))
    assert logic.item_due_after_bid({**late, "due_timezone": "UTC"}, date(2027, 1, 21))


def test_a_deadline_needs_a_zone() -> None:
    with pytest.raises(ValueError):
        RequirementCreate(title="Form", due_at="2027-01-21T12:00:00")
    with pytest.raises(ValueError):
        RequirementCreate(title="Form", due_timezone="Mars/Base")
    with pytest.raises(ValueError):
        RequirementCreate(title="   ")


def test_no_route_changes_or_deletes_an_event() -> None:
    methods = {m for r in router.routes if "history" in r.path for m in r.methods}
    assert methods == {"GET"}


@pytest_asyncio.fixture
async def ctx():
    async with isolated_engine() as engine:
        factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
        async with factory() as session:
            users = [
                User(email=f"{n}-{uuid.uuid4().hex[:6]}@example.com", hashed_password="x", full_name=n, role="editor")
                for n in ("Anna", "Boris")
            ]
            session.add_all(users)
            await session.flush()
            svc = SolicitationsService(session)
            sol = await svc.create_solicitation(SolicitationCreate(title="School", currency="EUR"), str(users[0].id))
            yield session, svc, sol, *[str(u.id) for u in users]


@pytest.mark.asyncio
async def test_bid_no_bid_and_back_leaves_three_rows(ctx) -> None:
    _, svc, sol, anna, boris = ctx
    await svc.set_bid_decision(sol.id, BidDecisionSet(decision="bid", reason="good fit"), anna)
    await svc.set_bid_decision(sol.id, BidDecisionSet(decision="no_bid", reason="no crew"), boris)
    with pytest.raises(HTTPException) as err:
        await svc.set_bid_decision(sol.id, BidDecisionSet(decision="bid"), anna)
    assert err.value.detail["code"] == "solicitations.decision_change_needs_reason"
    await svc.set_bid_decision(sol.id, BidDecisionSet(decision="bid", reason="crew found"), anna)
    await svc.set_bid_decision(sol.id, BidDecisionSet(decision="bid", reason="crew found"), anna)
    rows = await svc.history(sol.id)
    assert [(r["from_value"], r["to_value"], r["reason"], r["user_name"]) for r in rows] == [
        ("pending", "bid", "good fit", "Anna"),
        ("bid", "no_bid", "no crew", "Boris"),
        ("no_bid", "bid", "crew found", "Anna"),
    ]
    assert all(r["recorded_at"] and not r["before_history"] for r in rows)


@pytest.mark.asyncio
async def test_approvals_result_and_status_are_in_the_same_history(ctx) -> None:
    _, svc, sol, anna, _ = ctx
    await svc.approve_estimating(sol.id, anna)
    await svc.approve_estimating(sol.id, anna)
    estimate = await svc.create_estimate(sol.id, EstimateCreate(), anna)
    await svc.approve_estimate(estimate.id, anna)
    await svc.update_solicitation(sol.id, SolicitationUpdate(status="submitted"), anna)
    await svc.set_our_result(sol.id, OurResultSet(our_result="lost", our_result_reason="price"), anna)
    rows = await svc.history(sol.id)
    assert [(r["kind"], r["subject"], r["to_value"]) for r in rows] == [
        ("estimating_approved", "", ""),
        ("estimate_approved", "1", ""),
        ("status", "", "submitted"),
        ("our_result", "", "lost"),
    ]


@pytest.mark.asyncio
async def test_a_decision_older_than_the_history_is_shown_and_survives_the_next_one(ctx) -> None:
    _, svc, sol, anna, boris = ctx
    sol.bid_decision, sol.bid_decision_reason = "no_bid", "too far"
    sol.bid_decided_at, sol.bid_decided_by = date(2026, 11, 3), boris
    (old,) = await svc.history(sol.id)
    assert (old["before_history"], old["recorded_at"], old["decided_on"]) == (True, None, date(2026, 11, 3))
    await svc.set_bid_decision(sol.id, BidDecisionSet(decision="bid", reason="partner found"), anna)
    first, second = await svc.history(sol.id)
    assert (first["to_value"], first["reason"], first["user_name"]) == ("no_bid", "too far", "Boris")
    assert first["before_history"] and first["decided_on"] == date(2026, 11, 3)
    assert (second["to_value"], second["before_history"]) == ("bid", False)


@pytest.mark.asyncio
async def test_checklist_item_from_open_to_checked(ctx) -> None:
    _, svc, sol, anna, boris = ctx
    row = await svc.add_requirement(sol.id, RequirementCreate(title="Signed bid form", kind="signature"), anna)
    await svc.update_requirement(row.id, RequirementUpdate(status="ready", file_ref="form.pdf"), anna)
    await svc.update_requirement(row.id, RequirementUpdate(status="checked"), boris)
    out = await svc.requirement_out(row)
    assert (out.prepared_by_name, out.checked_by_name, out.self_checked) == ("Anna", "Boris", False)
    # Another file has not been checked by anybody.
    await svc.update_requirement(row.id, RequirementUpdate(file_ref="form-v2.pdf"), anna)
    assert (row.status, row.checked_by) == ("ready", None)
    await svc.update_requirement(row.id, RequirementUpdate(status="checked"), anna)
    assert (await svc.requirement_out(row)).self_checked
    assert "solicitations.item_self_checked" in {f["rule_id"] for f in await svc.findings(sol.id)}
    await svc.delete_requirement(row.id, anna)
    kinds = [r["kind"] for r in await svc.history(sol.id)]
    assert kinds == ["requirement_added", *["requirement_status"] * 4, "requirement_removed"]


@pytest.mark.asyncio
async def test_not_applicable_needs_a_reason(ctx) -> None:
    _, svc, sol, anna, _ = ctx
    row = await svc.add_requirement(sol.id, RequirementCreate(title="Site visit", kind="site_visit"), anna)
    with pytest.raises(HTTPException) as err:
        await svc.update_requirement(row.id, RequirementUpdate(status="not_applicable", reason=" "), anna)
    assert err.value.detail["reason"] == "not_applicable_needs_reason" and row.status == "open"
    await svc.update_requirement(row.id, RequirementUpdate(status="not_applicable", reason="no visit offered"), anna)
    with pytest.raises(HTTPException):
        await svc.update_requirement(row.id, RequirementUpdate(reason=""), anna)
    assert (await svc.checklist(sol.id))["summary"]["mandatory_total"] == 0


@pytest.mark.asyncio
async def test_an_open_mandatory_item_warns_then_blocks(ctx) -> None:
    _, svc, sol, anna, _ = ctx
    tomorrow = datetime.now(UTC) + timedelta(days=1)
    row = await svc.add_requirement(sol.id, RequirementCreate(title="Tax form", due_at=tomorrow), anna)
    await svc.add_requirement(sol.id, RequirementCreate(title="Brochure", mandatory=False), anna)

    async def severity() -> str | None:
        found = [f for f in await svc.findings(sol.id) if f["rule_id"] == "solicitations.mandatory_item_open"]
        return found[0]["severity"] if found else None

    assert await severity() == "warning"
    row.due_at = datetime.now(UTC) - timedelta(minutes=1)
    assert await severity() == "error"
    row.due_at = tomorrow
    await svc.update_solicitation(sol.id, SolicitationUpdate(status="submitted"), anna)
    assert await severity() == "error"
    await svc.set_our_result(sol.id, OurResultSet(our_result="lost"), anna)
    assert await severity() is None


@pytest.mark.asyncio
async def test_a_checklist_item_follows_the_project_access_of_its_solicitation(ctx) -> None:
    session, svc, sol, anna, boris = ctx
    project = Project(name="P", owner_id=uuid.UUID(anna), currency="EUR")
    session.add(project)
    await session.flush()
    row = await svc.add_requirement(sol.id, RequirementCreate(title="Form"), anna)
    sol.project_id = project.id
    await svc.check_access({"requirement_id": str(row.id)}, anna)
    with pytest.raises(HTTPException) as err:
        await svc.check_access({"requirement_id": str(row.id)}, boris)
    assert err.value.status_code == 404
