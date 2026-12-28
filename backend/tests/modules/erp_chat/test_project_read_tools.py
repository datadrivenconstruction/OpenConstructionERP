# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The assistant's read tools answer with what is stored, name what they leave out and never invent a value."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy import text

from app.modules.bid_management.models import (
    Bidder,
    BidInvitation,
    BidPackage,
    BidPackageLineItem,
    BidSubmission,
)
from app.modules.boq.models import BOQ, BOQMarkup, Position
from app.modules.erp_chat import tools
from app.modules.erp_chat.document_tools import handle_bid_find_gaps
from app.modules.erp_chat.service import MAX_TOOL_RESULT_CHARS, _truncate_tool_result
from app.modules.projects.models import Project
from app.modules.risk.models import RiskItem
from app.modules.schedule.models import Activity, Schedule
from app.modules.users.models import User
from app.modules.validation.models import ValidationReport
from tests._pg import transactional_session

T0 = datetime(2026, 1, 1, tzinfo=UTC)


@pytest_asyncio.fixture
async def session():
    async with transactional_session(disable_fks=True) as s:
        yield s


async def _user(session) -> User:
    user = User(email=f"{uuid.uuid4().hex}@example.com", hashed_password="x", role="editor", is_active=True)
    session.add(user)
    await session.flush()
    return user


async def _project(session, owner: User, **fields: Any) -> Project:
    project = Project(**{"name": "Riverside", "owner_id": owner.id, "currency": "EUR", **fields})
    session.add(project)
    await session.flush()
    return project


async def _bill(session, project: Project, name: str, total: str, *, day: int = 0, **fields: Any) -> BOQ:
    boq = BOQ(project_id=project.id, name=name, created_at=T0 + timedelta(days=day), **fields)
    session.add(boq)
    await session.flush()
    section = Position(
        boq_id=boq.id, ordinal="01", description=f"{name} works", unit="", quantity="0", unit_rate="0", total="0"
    )
    session.add(section)
    await session.flush()
    session.add(
        Position(
            boq_id=boq.id,
            parent_id=section.id,
            ordinal="01.001",
            description=f"{name} wall",
            unit="m3",
            quantity="1",
            unit_rate=total,
            total=total,
            sort_order=1,
        )
    )
    await session.flush()
    return boq


async def _schedule(session, project: Project, name: str, *, day: int = 0, status: str = "active") -> Schedule:
    schedule = Schedule(project_id=project.id, name=name, status=status, created_at=T0 + timedelta(days=day))
    session.add(schedule)
    await session.flush()
    return schedule


def _activity(schedule: Schedule, name: str, **fields: Any) -> Activity:
    base = {
        "wbs_code": "1",
        "start_date": "2027-03-01",
        "end_date": "2027-03-12",
        "duration_days": 10,
        "progress_pct": "0",
    }
    return Activity(schedule_id=schedule.id, name=name, **{**base, **fields})


async def _call(session, name: str, user: User, **args: Any) -> dict[str, Any]:
    result = await tools.TOOL_HANDLER_MAP[name](session, args, str(user.id))
    assert result["renderer"] != "error", result["summary"]
    return result


# ── Bills ───────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("tool", ["get_boq_items", "get_cost_model"])
async def test_two_current_bills_are_both_covered_and_the_archived_one_is_named(session, tool) -> None:
    user = await _user(session)
    project = await _project(session, user)
    await _bill(session, project, "Shell", "100")
    await _bill(session, project, "Fit-out", "50", day=1)
    old = await _bill(session, project, "Old tender", "999", day=2, status="archived")

    result = await _call(session, tool, user, project_id=str(project.id))
    data = result["data"]
    assert float(data["grand_total"]) == 150
    assert isinstance(data["grand_total"], str)
    assert data["currency"] == "EUR"
    assert "EUR" in result["summary"]
    assert {b["name"] for b in data["boqs"]} == {"Shell", "Fit-out"}
    assert [b["name"] for b in data["other_bills"]] == ["Old tender"]
    assert "Old tender" in result["summary"]

    named = await _call(session, tool, user, project_id=str(project.id), boq_id=str(old.id))
    assert float(named["data"]["grand_total"]) == 999
    assert named["data"]["boq_id"] == str(old.id)


@pytest.mark.parametrize("tool", ["get_boq_items", "get_cost_model"])
async def test_a_bill_of_another_project_is_refused(session, tool) -> None:
    user = await _user(session)
    mine = await _project(session, user)
    foreign = await _project(session, await _user(session))
    boq = await _bill(session, foreign, "Secret", "1")
    result = await tools.TOOL_HANDLER_MAP[tool](session, {"project_id": str(mine.id), "boq_id": str(boq.id)}, user.id)
    assert result["renderer"] == "error"
    assert "Secret" not in str(result)


async def test_a_project_without_a_currency_says_so(session) -> None:
    user = await _user(session)
    project = await _project(session, user, currency="")
    await _bill(session, project, "Shell", "100")
    result = await _call(session, "get_boq_items", user, project_id=str(project.id))
    assert result["data"]["currency"] is None
    assert "no currency" in result["summary"]


async def test_boq_rows_are_paged_and_filtered_while_the_total_stays_whole(session) -> None:
    user = await _user(session)
    project = await _project(session, user)
    await _bill(session, project, "Shell", "100")
    first = await _call(session, "get_boq_items", user, project_id=str(project.id), limit=1)
    assert first["data"]["positions"][0]["is_section"] is True
    assert first["data"]["positions"][0]["quantity"] is None
    assert first["data"]["page"]["next_offset"] == 1
    assert "offset" in first["summary"]
    assert float(first["data"]["grand_total"]) == 100
    second = await _call(session, "get_boq_items", user, project_id=str(project.id), limit=1, offset=1)
    assert second["data"]["positions"][0]["ordinal"] == "01.001"
    assert second["data"]["page"]["next_offset"] is None
    found = await _call(session, "get_boq_items", user, project_id=str(project.id), query="WALL")
    assert [p["ordinal"] for p in found["data"]["positions"]] == ["01.001"]


async def test_cost_model_sections_carry_their_names(session) -> None:
    user = await _user(session)
    project = await _project(session, user)
    boq = await _bill(session, project, "Shell", "100")
    session.add(BOQMarkup(boq_id=boq.id, name="Overhead", category="overhead", percentage="10"))
    await session.flush()
    data = (await _call(session, "get_cost_model", user, project_id=str(project.id)))["data"]
    assert (data["sections"][0]["ordinal"], data["sections"][0]["title"]) == ("01", "Shell works")
    assert float(data["sections"][0]["subtotal"]) == 100
    assert data["markups"][0]["name"] == "Overhead"
    assert float(data["grand_total"]) == 110


def test_rows_cut_for_the_model_stay_reachable() -> None:
    rows = [{"id": n, "description": "x" * 100} for n in range(300)]
    result = {
        "renderer": "boq_table",
        "summary": "",
        "data": {
            "page": {"rows": "positions", "offset": 40, "returned": 300, "total": 340, "next_offset": None},
            "positions": rows,
        },
    }
    seen = _truncate_tool_result(result)
    shown = len(seen["data"]["positions"])
    assert 0 < shown < 300
    assert len(str(seen)) < MAX_TOOL_RESULT_CHARS * 1.2
    assert seen["data"]["page"]["next_offset"] == 40 + shown
    assert f"offset {40 + shown}" in seen["_truncated"]
    assert result["data"]["page"]["next_offset"] is None


# ── Schedule ────────────────────────────────────────────────────────────────


async def test_schedule_reads_the_stored_critical_path_and_weighted_progress(session) -> None:
    user = await _user(session)
    project = await _project(session, user)
    schedule = await _schedule(session, project, "Programme")
    session.add_all(
        [
            _activity(schedule, "Piling", is_critical=True, total_float=0, progress_pct="100", duration_days=30),
            _activity(schedule, "Fence", is_critical=False, total_float=5, duration_days=10),
        ]
    )
    await session.flush()
    data = (await _call(session, "get_schedule", user, project_id=str(project.id)))["data"]
    assert {a["name"]: a["is_critical"] for a in data["activities"]} == {"Piling": True, "Fence": False}
    assert data["summary"]["overall_progress"] == 75.0
    assert data["summary"]["critical_activities"] == 1
    only = await _call(session, "get_schedule", user, project_id=str(project.id), critical_only=True)
    assert [a["name"] for a in only["data"]["activities"]] == ["Piling"]
    page = await _call(session, "get_schedule", user, project_id=str(project.id), limit=1)
    assert page["data"]["page"]["next_offset"] == 1


async def test_without_a_critical_path_run_criticality_is_unknown(session) -> None:
    user = await _user(session)
    project = await _project(session, user)
    schedule = await _schedule(session, project, "Programme")
    session.add(_activity(schedule, "Piling", duration_days=0, start_date="", end_date=""))
    await session.flush()
    result = await _call(session, "get_schedule", user, project_id=str(project.id))
    assert result["data"]["activities"][0]["is_critical"] is None
    assert result["data"]["summary"]["critical_activities"] is None
    assert "unknown" in result["summary"]


async def test_the_newest_schedule_that_is_not_archived_is_used(session) -> None:
    user = await _user(session)
    project = await _project(session, user)
    await _schedule(session, project, "First")
    await _schedule(session, project, "Second", day=1)
    archived = await _schedule(session, project, "Third", day=2, status="archived")
    result = await _call(session, "get_schedule", user, project_id=str(project.id))
    assert result["data"]["schedule_name"] == "Second"
    assert [s["name"] for s in result["data"]["other_schedules"]] == ["First"]
    named = await _call(session, "get_schedule", user, project_id=str(project.id), schedule_id=str(archived.id))
    assert named["data"]["schedule_name"] == "Third"


# ── Projects, validation, risks ─────────────────────────────────────────────


async def test_missing_project_values_are_null_not_zero(session) -> None:
    user = await _user(session)
    project = await _project(session, user)
    summary = (await _call(session, "get_project_summary", user, project_id=str(project.id)))["data"]
    assert summary["contract_value"] is None
    assert summary["budget_estimate"] is None
    assert summary["planned_start_date"] is None
    listed = (await _call(session, "get_all_projects", user))["data"]["projects"]
    assert listed[0]["contract_value"] is None


async def test_projects_are_paged_and_searchable(session) -> None:
    user = await _user(session)
    for n in range(3):
        await _project(session, user, name=f"Tower {n}", created_at=T0 + timedelta(days=n))
    first = (await _call(session, "get_all_projects", user, limit=2))["data"]
    assert (first["total"], first["page"]["next_offset"]) == (3, 2)
    assert [
        p["name"] for p in (await _call(session, "get_all_projects", user, query="tower 0"))["data"]["projects"]
    ] == ["Tower 0"]


async def test_run_validation_says_it_ran_nothing_and_how_old_the_report_is(session) -> None:
    user = await _user(session)
    project = await _project(session, user)
    session.add(
        ValidationReport(
            project_id=project.id,
            target_type="boq",
            target_id="x",
            rule_set="boq_quality",
            status="passed",
            score="1.0",
            results=[],
            created_at=datetime.now(UTC) - timedelta(days=12, hours=1),
        )
    )
    await session.flush()
    result = await _call(session, "run_validation", user, project_id=str(project.id))
    assert result["data"]["reports"][0]["age_days"] == 12
    assert result["data"]["new_run_started"] is False
    assert "12 day" in result["summary"]
    described = next(t for t in tools.TOOL_DEFINITIONS if t["name"] == "run_validation")["description"]
    assert "NOT start" in described


async def test_compare_projects_returns_risk_exposure(session) -> None:
    user = await _user(session)
    risky, calm = await _project(session, user), await _project(session, user, name="Calm")
    session.add(
        RiskItem(
            project_id=risky.id, code="R1", title="Late permit", probability="0.5", impact_cost="1000", currency="EUR"
        )
    )
    await session.flush()
    foreign = await _project(session, await _user(session))
    data = (await _call(session, "compare_projects", user, project_ids=[str(p.id) for p in (risky, calm, foreign)]))[
        "data"
    ]
    rows = {p["name"]: p for p in data["projects"]}
    assert rows["Riverside"]["risk_exposure"]["risks"] == 1
    assert float(rows["Riverside"]["risk_exposure"]["by_currency"]["EUR"]) == 500
    assert rows["Calm"]["risk_exposure"] is None
    assert data["not_accessible"] == 1


async def test_risk_register_pages_and_has_no_false_zero_total(session) -> None:
    user = await _user(session)
    project = await _project(session, user)
    for n, currency in enumerate(("EUR", "USD")):
        session.add(RiskItem(project_id=project.id, code=f"R{n}", title="Risk", impact_cost="10", currency=currency))
    session.add(RiskItem(project_id=project.id, code="R9", title="No cost yet", currency="EUR"))
    await session.flush()
    data = (await _call(session, "get_risk_register", user, project_id=str(project.id), limit=2))["data"]
    assert data["page"]["next_offset"] == 2
    assert data["summary"]["total_exposure"] is None
    every = (await _call(session, "get_risk_register", user, project_id=str(project.id)))["data"]["risks"]
    assert next(r for r in every if r["code"] == "R9")["impact_cost"] is None


# ── Bids ────────────────────────────────────────────────────────────────────


async def test_bid_gaps_leave_out_withdrawn_and_invalid_bids(session) -> None:
    user = await _user(session)
    project = await _project(session, user)
    package = BidPackage(project_id=project.id, code=uuid.uuid4().hex[:12], title="Landscape")
    session.add(package)
    await session.flush()
    session.add(BidPackageLineItem(package_id=package.id, code="1", description="Irrigation"))
    submissions = {}
    for name, valid in (("Valid bidder", True), ("Withdrawn bidder", False)):
        invitation = BidInvitation(package_id=package.id, invitee_email=f"{uuid.uuid4().hex}@example.com")
        bidder = Bidder(package_id=package.id, company_name=name)
        session.add_all([invitation, bidder])
        await session.flush()
        submissions[name] = BidSubmission(invitation_id=invitation.id, bidder_id=bidder.id, is_valid=valid)
        session.add(submissions[name])
    await session.flush()

    result = await handle_bid_find_gaps(session, {"package_id": str(package.id)}, str(user.id))
    assert [g["bidder"] for g in result["data"]["gaps"]] == ["Valid bidder"]
    assert result["data"]["excluded_submissions"] == 1

    submissions["Valid bidder"].is_valid = False
    await session.flush()
    result = await handle_bid_find_gaps(session, {"package_id": str(package.id)}, str(user.id))
    assert result["data"]["status"] == "no_valid_submissions"


# ── Isolation ───────────────────────────────────────────────────────────────


async def test_a_database_error_in_one_tool_does_not_break_the_next(session) -> None:
    from app.modules.erp_chat.service import _run_isolated

    user = await _user(session)
    await _project(session, user)

    async def swallows(db, args, user_id):  # noqa: ANN001, ANN202
        try:
            await db.execute(text("SELECT * FROM no_such_table"))
        except Exception as exc:
            return {"renderer": "error", "data": {"error": str(exc)}, "summary": "Error"}

    async def raises(db, args, user_id):  # noqa: ANN001, ANN202
        await db.execute(text("SELECT * FROM no_such_table"))

    async def hides(db, args, user_id):  # noqa: ANN001, ANN202
        await swallows(db, args, user_id)
        return {"renderer": "x", "data": {}, "summary": "fine"}

    async def fails_to_flush(db, args, user_id):  # noqa: ANN001, ANN202
        try:
            db.add(Project(name=None, owner_id=user.id))
            await db.flush()
        except Exception as exc:
            return {"renderer": "error", "data": {"error": str(exc)}, "summary": "Error"}

    for broken in (swallows, raises, hides, fails_to_flush):
        failed = await _run_isolated(session, "broken", broken, {}, str(user.id))
        assert failed["renderer"] == "error"
        after = await _run_isolated(session, "get_all_projects", tools.handle_get_all_projects, {}, str(user.id))
        assert after["data"]["total"] == 1
