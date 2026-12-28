"""Labour budget control and bulk assignment edit on the portfolio resource views."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal as D

import pytest
from fastapi import HTTPException

from app.modules.resources.labour_budget import (
    BulkAssignmentEdit,
    Line,
    budget_status,
    bulk_update_assignments,
    labour_budget,
    parse_budget,
    summarise,
)
from app.modules.resources.models import Assignment, Resource
from app.modules.resources.service import ResourcesService
from tests._pg import transactional_session

P = uuid.uuid4()


def test_budget_status_bands() -> None:
    assert budget_status(D("50"), None) == "no_budget"
    assert budget_status(D("89"), D("100")) == "ok"
    assert budget_status(D("90"), D("100")) == "at_risk"
    assert budget_status(D("101"), D("100")) == "over"


def test_parse_budget_ignores_junk() -> None:
    assert parse_budget("12000.50") == D("12000.50")
    assert parse_budget("") is None and parse_budget("n/a") is None and parse_budget("-5") is None


@pytest.mark.parametrize(
    ("currency", "expected_eac", "expected_variance"),
    [("JPY", D("5000"), D("1000")), ("KWD", D("5000.000"), D("1000.000")), ("EUR", D("5000.00"), D("1000.00"))],
)
def test_eac_is_rounded_to_the_currency_minor_unit(currency: str, expected_eac: D, expected_variance: D) -> None:
    lines = [Line(P, currency, D("100"), D("60"), D("20"), D("30"))]
    (row,) = summarise(lines, {P: D("6000")}, {P: currency})
    assert row["eac_cost"] == expected_eac
    assert row["variance"] == expected_variance
    assert row["eac_cost"].as_tuple().exponent == expected_eac.as_tuple().exponent
    assert row["status"] == "ok"


def test_currencies_are_never_summed_and_foreign_ones_skip_the_budget() -> None:
    lines = [Line(P, "EUR", D("10"), D("10"), D("0"), D("10")), Line(P, "USD", D("10"), D("10"), D("0"), D("10"))]
    rows = summarise(lines, {P: D("50")}, {P: "EUR"})
    by_cur = {r["currency"]: r for r in rows}
    assert by_cur["EUR"]["eac_cost"] == D("100.00") and by_cur["EUR"]["status"] == "over"
    assert by_cur["USD"]["budget"] is None and by_cur["USD"]["status"] == "no_budget"


def test_a_blank_remaining_leaves_the_project_without_a_forecast() -> None:
    lines = [Line(P, "EUR", D("100"), D("80"), D("10"), D("40")), Line(P, "EUR", D("10"), D("100"), D("30"), None)]
    (row,) = summarise(lines, {P: D("5000")}, {P: "EUR"})
    assert row["not_estimated"] == 1
    assert (row["etc_h"], row["etc_cost"], row["eac_cost"], row["variance"]) == (None,) * 4
    assert row["actual_cost"] == D("1100.00") and row["status"] == "not_estimated"
    # 1100 booked plus 400 estimated is already above 1400, whatever the blank turns out to be.
    (over,) = summarise(lines, {P: D("1400")}, {P: "EUR"})
    assert over["status"] == "over" and over["eac_cost"] is None


async def _assign(session, **kw) -> Assignment:
    res = Resource(id=uuid.uuid4(), code=f"R-{uuid.uuid4().hex[:8]}", name="W", resource_type="person")
    session.add(res)
    base = {
        "id": uuid.uuid4(),
        "resource_id": res.id,
        "project_id": P,
        "start_at": datetime(2026, 6, 1, tzinfo=UTC),
        "end_at": datetime(2026, 6, 5, tzinfo=UTC),
        "status": "confirmed",
    }
    a = Assignment(**{**base, **kw})
    session.add(a)
    await session.flush()
    return a


@pytest.mark.asyncio
async def test_labour_budget_uses_effort_override_hours_and_remaining() -> None:
    async with transactional_session(disable_fks=True) as session:
        await _assign(
            session,
            planned_effort_h=D("40"),
            remaining_effort_h=D("10"),
            actual_override_h=D("30"),
            cost_rate=D("50"),
            currency="EUR",
        )
        out = await labour_budget(session, ResourcesService(session), None, P)
        (row,) = out["rows"]
        assert (row["actual_cost"], row["etc_cost"], row["eac_cost"]) == (D("1500.00"), D("500.00"), D("2000.00"))
        assert row["status"] == "no_budget"


@pytest.mark.asyncio
async def test_labour_budget_never_reads_blank_remaining_as_zero_but_closes_completed_work() -> None:
    async with transactional_session(disable_fks=True) as session:
        effort = {"planned_effort_h": D("100"), "actual_override_h": D("80"), "cost_rate": D("10"), "currency": "EUR"}
        await _assign(session, status="completed", **effort)
        (row,) = (await labour_budget(session, ResourcesService(session), None, P))["rows"]
        assert row["eac_cost"] == D("800.00") and row["not_estimated"] == 0
        await _assign(session, status="in_progress", **effort)
        (row,) = (await labour_budget(session, ResourcesService(session), None, P))["rows"]
        assert row["eac_cost"] is None and row["not_estimated"] == 1


@pytest.mark.asyncio
async def test_labour_budget_hides_projects_outside_the_allowed_set() -> None:
    async with transactional_session(disable_fks=True) as session:
        await _assign(session, planned_effort_h=D("8"), cost_rate=D("10"), currency="EUR")
        out = await labour_budget(session, ResourcesService(session), {uuid.uuid4()}, None)
        assert out["rows"] == []


def _allow(monkeypatch, allowed) -> None:
    async def _ids(_session, _user):
        return allowed

    monkeypatch.setattr("app.modules.resources.labour_budget.accessible_project_ids", _ids)


@pytest.mark.asyncio
async def test_bulk_update_leaves_rows_of_unreachable_projects_alone(monkeypatch) -> None:
    _allow(monkeypatch, {uuid.uuid4()})
    async with transactional_session(disable_fks=True) as session:
        a = await _assign(session)
        out = await bulk_update_assignments(
            BulkAssignmentEdit(ids=[a.id], priority=1), "u1", session, {"role": "editor"}, None
        )
        assert out.updated == [] and [f.id for f in out.failed] == [a.id]
        assert (await ResourcesService(session).get_assignment(a.id)).priority == 3


@pytest.mark.asyncio
async def test_bulk_update_sets_priority_shifts_window_and_reports_failures(monkeypatch) -> None:
    _allow(monkeypatch, None)
    async with transactional_session(disable_fks=True) as session:
        a = await _assign(session)
        missing = uuid.uuid4()
        body = BulkAssignmentEdit(ids=[a.id, missing], priority=1, shift_days=7)
        out = await bulk_update_assignments(body, "u1", session, {"role": "admin"}, None)
        assert [u.id for u in out.updated] == [a.id]
        moved = await ResourcesService(session).get_assignment(a.id)
        assert moved.priority == 1
        assert moved.start_at == datetime(2026, 6, 8, tzinfo=UTC)
        assert missing in [f.id for f in out.failed]


@pytest.mark.asyncio
async def test_bulk_update_needs_something_to_change(monkeypatch) -> None:
    _allow(monkeypatch, None)
    async with transactional_session(disable_fks=True) as session:
        with pytest.raises(HTTPException) as exc:
            await bulk_update_assignments(
                BulkAssignmentEdit(ids=[uuid.uuid4()]), "u1", session, {"role": "admin"}, None
            )
        assert exc.value.status_code == 422
