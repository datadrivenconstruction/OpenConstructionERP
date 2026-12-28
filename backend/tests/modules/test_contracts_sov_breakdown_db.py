# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The payment breakdown against PostgreSQL: preview, apply, claims, and what must not move."""

from __future__ import annotations

import csv
import io
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal as D
from types import SimpleNamespace

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import select

from app.core.audit import AuditEntry
from app.modules.boq.models import BOQ, Position
from app.modules.contracts import sov_breakdown_service as breakdown
from app.modules.contracts.measured_quantity import MeasuredQuantity
from app.modules.contracts.measured_quantity import preview as measured_preview
from app.modules.contracts.models import Contract, ContractLine, ProgressClaim, ProgressClaimLine, SovAllocation
from app.modules.contracts.router import delete_claim_line, update_claim_line
from app.modules.contracts.schemas import ContractLineCreate, ContractLineUpdate, ProgressClaimLineUpdate
from app.modules.contracts.service import CLAIM_LINE_SOURCES_META_KEY, ContractsService
from app.modules.contracts.sov_breakdown_routes import BreakdownPayload, breakdown_router, get_breakdown
from app.modules.contracts.sov_posting import lines_by_position
from app.modules.contracts.sov_spend_plan import contract_spend_plan
from app.modules.costmodel.cashflow_forecast_data import collect_project
from app.modules.costmodel.chain_service import CostChainService
from app.modules.progress.models import ProgressEntry
from app.modules.projects.models import Project
from app.modules.schedule.models import Activity, Schedule
from app.modules.users.models import User
from tests._pg import transactional_session

pytestmark = pytest.mark.asyncio
OWNER = uuid.uuid4()


@pytest_asyncio.fixture
async def session():
    async with transactional_session() as s:
        s.add(User(id=OWNER, email="owner@breakdown.io", hashed_password="x", full_name="Owner"))
        await s.flush()
        yield s


@pytest_asyncio.fixture
async def job(session):
    """A bill of 100 + 300 + 600 in two sections, and an active contract of 1,200 with lines A and B."""
    project = Project(name="Hall", owner_id=OWNER, currency="EUR", status="active", metadata_={})
    session.add(project)
    await session.flush()
    boq = BOQ(project_id=project.id, name="Bill")
    session.add(boq)
    await session.flush()
    p = {}
    for i, (ordinal, parent, unit, qty, rate) in enumerate(
        [
            ("1", None, "", "0", "0"),
            ("1.1", "1", "m3", "10", "10"),
            ("1.2", "1", "m2", "30", "10"),
            ("2", None, "", "0", "0"),
            ("2.1", "2", "t", "6", "100"),
        ]
    ):
        p[ordinal] = Position(
            boq_id=boq.id,
            parent_id=p[parent].id if parent else None,
            ordinal=ordinal,
            description=f"Item {ordinal}",
            unit=unit,
            quantity=qty,
            unit_rate=rate,
            total=str(D(qty) * D(rate)),
            sort_order=i,
        )
        session.add(p[ordinal])
        await session.flush()
    contract = Contract(
        code=f"C-{uuid.uuid4().hex[:8]}",
        title="Main works",
        project_id=project.id,
        currency="EUR",
        retention_percent=D("0"),
        total_value=D("1200"),
        status="active",
    )
    session.add(contract)
    await session.flush()
    lines = {}
    for i, (code, value) in enumerate([("A", "500"), ("B", "700")]):
        lines[code] = ContractLine(
            contract_id=contract.id,
            code=code,
            description=f"Payment {code}",
            quantity=D(1),
            unit_rate=D(value),
            total_value=D(value),
            order_index=i,
            metadata_={},
        )
        session.add(lines[code])
    await session.flush()
    return SimpleNamespace(project=project, boq=boq, p=p, contract=contract, lines=lines)


def _payload(job, *shares, **extra) -> BreakdownPayload:
    """``shares`` are ``(line code, ordinal, basis, value)``."""
    return BreakdownPayload(
        rows=[
            {
                "line": str(job.lines[line].id) if line in job.lines else line,
                "boq_position_id": job.p[ordinal].id,
                "basis": basis,
                "value": value,
            }
            for line, ordinal, basis, value in shares
        ],
        **extra,
    )


async def _preview(session, job, payload) -> dict:
    state = await breakdown.state_for(session, job.contract, payload)
    return await breakdown.view(breakdown.build_plan(state, payload), with_positions=False)


async def _apply(session, job, payload) -> dict:
    seen = await _preview(session, job, payload)
    return await breakdown.apply(session, job.contract.id, payload, seen["fingerprint"], actor_id=str(OWNER))


async def _progress(session, job, ordinal: str, pct: str, **meta) -> None:
    session.add(
        ProgressEntry(
            project_id=job.project.id,
            boq_position_id=job.p[ordinal].id,
            period_label="2026-W50",
            percent_complete=D(pct),
            recorded_at=datetime.now(UTC),
            metadata_=meta,
        )
    )
    await session.flush()


async def _claim(session, job, number: str = "PC-1") -> ProgressClaim:
    claim = ProgressClaim(contract_id=job.contract.id, claim_number=number, currency="EUR", status="draft")
    session.add(claim)
    await session.flush()
    return claim


def _keys(result: dict) -> set[str]:
    return {f["key"] for f in result["findings"]}


SPLIT = [
    ("A", "1.1", "rest", None),
    ("A", "1.2", "percent", "50"),
    ("B", "1.2", "rest", None),
    ("B", "2.1", "rest", None),
]


async def test_group_and_split_then_bill_the_weighted_percent(session, job) -> None:
    result = await _apply(session, job, _payload(job, *SPLIT))
    by_code = {ln["code"]: ln for ln in result["lines"]}
    assert (by_code["A"]["mapped_amount"], by_code["B"]["mapped_amount"]) == ("250.0000", "750.0000")
    # The agreed values are not moved by the mapping.
    assert (by_code["A"]["total_value"], by_code["B"]["total_value"]) == ("500.0000", "700.0000")
    assert result["difference"] == "0.0000"
    assert result["findings"] == []

    await _progress(session, job, "1.1", "100")
    await _progress(session, job, "1.2", "40")
    claim = await _claim(session, job)
    svc = ContractsService(session)
    preview = await svc.populate_claim_from_progress(claim.id)
    rows = {it["contract_line_code"]: it for it in preview["items"]}
    # A: (100 x 100 + 150 x 40) / 250 = 64 %; B: (150 x 40 + 600 x 0) / 750 = 8 %.
    assert (rows["A"]["observed_pct"], rows["A"]["period_completed_value"]) == (D("64"), D("320"))
    assert (rows["B"]["observed_pct"], rows["B"]["period_completed_value"]) == (D("8"), D("56"))
    assert [(s["ordinal"], s["percent"]) for s in rows["B"]["sources"]] == [("1.2", "40.0000"), ("2.1", None)]

    items = [
        SimpleNamespace(contract_line_id=it["contract_line_id"], period_completed_pct=it["observed_pct"])
        for it in preview["items"]
    ]
    claim = await svc.commit_preview_to_claim(claim.id, items)
    assert claim.gross_amount == D("376")
    kept = claim.metadata_[CLAIM_LINE_SOURCES_META_KEY][str(job.lines["A"].id)]
    assert kept["percent"] == "64.0000"
    assert [s["amount"] for s in kept["sources"]] == ["100.0000", "150.0000"]


async def test_a_new_mapping_leaves_a_certified_claim_as_it_was(session, job) -> None:
    await _apply(session, job, _payload(job, *SPLIT))
    await _progress(session, job, "1.1", "100")
    claim = await _claim(session, job)
    svc = ContractsService(session)
    item = SimpleNamespace(contract_line_id=job.lines["A"].id, period_completed_pct=D("40"))
    await svc.commit_preview_to_claim(claim.id, [item])
    await svc.claim_repo.update_fields(claim.id, status="certified")
    await session.refresh(claim)

    def figures(c, ln):
        return (c.gross_amount, c.net_due, dict(c.metadata_), ln.period_completed_value, ln.period_completed_pct)

    line = (
        await session.execute(select(ProgressClaimLine).where(ProgressClaimLine.progress_claim_id == claim.id))
    ).scalar_one()
    before = figures(claim, line)

    remap = _payload(job, ("A", "1.1", "rest", None), ("B", "1.2", "rest", None), ("B", "2.1", "rest", None))
    assert "billed" in _keys(await _preview(session, job, remap))
    await _apply(session, job, remap)
    await session.refresh(claim)
    await session.refresh(line)
    await session.refresh(job.contract)
    assert figures(claim, line) == before
    assert job.contract.total_value == D("1200")

    # The next claim bills only what the new weights add over the certified one.
    second = await _claim(session, job, "PC-2")
    row = next(
        it for it in (await svc.populate_claim_from_progress(second.id))["items"] if it["contract_line_code"] == "A"
    )
    assert (row["prior_completed_value"], row["period_completed_value"]) == (D("200"), D("300"))
    entry = (
        (
            await session.execute(
                select(AuditEntry).where(
                    AuditEntry.action == "map_sov_breakdown", AuditEntry.entity_id == str(job.contract.id)
                )
            )
        )
        .scalars()
        .all()[-1]
    )
    assert {len(ln["before"]) for ln in entry.details["lines"]} == {2}


@pytest.mark.parametrize(
    ("shares", "key"),
    [
        ([("A", "1.1", "percent", "60"), ("B", "1.1", "percent", "30")], "shares"),
        ([("A", "1.1", "rest", None), ("A", "1.1", "rest", None)], "bad_target"),
        ([("A", "1", "rest", None)], "bad_target"),
        ([(str(uuid.uuid4()), "1.1", "rest", None)], "bad_target"),
    ],
)
async def test_shares_that_do_not_hold_are_refused_and_nothing_is_written(session, job, shares, key) -> None:
    payload = _payload(job, *shares, boq_ids=[job.boq.id])
    seen = await _preview(session, job, payload)
    assert key in _keys(seen)
    assert seen["can_apply"] is False
    with pytest.raises(HTTPException) as err:
        await breakdown.apply(session, job.contract.id, payload, seen["fingerprint"], actor_id=None)
    assert err.value.detail["error"] == "breakdown_blocked"
    assert (await session.execute(select(SovAllocation))).first() is None


async def test_a_bill_that_moved_after_the_preview_makes_it_stale(session, job) -> None:
    payload = _payload(job, *SPLIT)
    seen = await _preview(session, job, payload)
    job.p["1.1"].total = "150"
    await session.flush()
    with pytest.raises(HTTPException) as err:
        await breakdown.apply(session, job.contract.id, payload, seen["fingerprint"], actor_id=None)
    assert err.value.detail["error"] == "breakdown_preview_stale"


async def test_a_bill_that_moved_after_apply_is_reported_and_keeps_the_weights(session, job) -> None:
    await _apply(session, job, _payload(job, *SPLIT))
    job.p["1.1"].total = "150"
    await session.flush()
    result = await breakdown.view(breakdown.current_plan(await breakdown.load_state(session, job.contract)))
    assert _keys(result) == {"changed"}
    assert result["lines"][0]["mapped_amount"] == "250.0000"


async def test_a_single_link_works_as_before_and_reads_as_the_whole_position(session, job) -> None:
    svc = ContractsService(session)
    link = {"boq_position_id": str(job.p["1.2"].id)}
    await svc.update_line(job.lines["A"].id, ContractLineUpdate(metadata=link))
    await _progress(session, job, "1.2", "25")
    claim = await _claim(session, job)
    before = (await svc.populate_claim_from_progress(claim.id))["items"]
    assert [(it["contract_line_code"], it["period_completed_value"]) for it in before] == [("A", D("125"))]

    state = await breakdown.load_state(session, job.contract)
    assert state.current()[str(job.lines["A"].id)][0].percent == D(100)
    # Confirming the same link changes nothing on that line; mapping B alone leaves it alone.
    seen = await _preview(session, job, _payload(job, ("A", "1.2", "rest", None), ("B", "2.1", "rest", None)))
    assert [ln["code"] for ln in seen["lines"] if ln["changed"]] == ["B"]


async def test_two_lines_linked_to_one_position_are_pointed_out(session, job) -> None:
    for ln in job.lines.values():
        ln.metadata_ = {"boq_position_id": str(job.p["1.2"].id)}
    await session.flush()
    result = await breakdown.view(breakdown.current_plan(await breakdown.load_state(session, job.contract)))
    assert "linked_twice" in _keys(result)


async def test_the_link_editor_cannot_contradict_the_breakdown(session, job) -> None:
    await _apply(session, job, _payload(job, *SPLIT))
    svc = ContractsService(session)
    with pytest.raises(HTTPException) as err:
        await svc.update_line(job.lines["A"].id, ContractLineUpdate(metadata={"boq_position_id": str(job.p["2.1"].id)}))
    assert err.value.detail["error"] == "line_in_payment_breakdown"
    line = await svc.update_line(
        job.lines["A"].id, ContractLineUpdate(metadata={"boq_position_id": None, "classification": {"din276": "330"}})
    )
    assert line.metadata_["classification"] == {"din276": "330"}


async def test_a_line_not_measured_from_the_bill_is_not_pending(session, job) -> None:
    payload = _payload(job, *[(line, o, b, v) for line, o, b, v in SPLIT if line == "A" and o == "1.1"])
    payload.manual_lines = [str(job.lines["B"].id)]
    result = await _apply(session, job, payload)
    assert (result["pending_lines"], result["pending_positions"]) == (0, 2)
    assert job.lines["B"].metadata_ == {"sov_basis": "manual"}


async def test_a_draft_contract_gets_lines_that_make_up_the_contract_sum(session, job) -> None:
    job.contract.status = "draft"
    job.contract.total_value = D("1999.99")
    for ln in job.lines.values():
        await session.delete(ln)
    await session.flush()
    draft = await breakdown.suggest(session, job.contract, job.boq.id, "section")
    assert [n["code"] for n in draft["new_lines"]] == ["1", "2"]
    payload = BreakdownPayload(
        rows=draft["rows"], new_lines=draft["new_lines"], new_line_values="contract_sum", boq_ids=[job.boq.id]
    )
    result = await _apply(session, job, payload)
    assert [(ln["code"], ln["total_value"]) for ln in result["lines"]] == [("1", "800.0000"), ("2", "1199.9900")]
    assert result["difference"] == "0.0000"
    assert job.contract.total_value == D("1999.99")


async def test_one_line_per_position_keeps_unit_quantity_and_rate(session, job) -> None:
    job.contract.status = "draft"
    await session.flush()
    draft = await breakdown.suggest(session, job.contract, job.boq.id, "position")
    await _apply(
        session,
        job,
        BreakdownPayload(rows=draft["rows"], new_lines=draft["new_lines"], boq_ids=[job.boq.id]),
    )
    line = (await session.execute(select(ContractLine).where(ContractLine.code == "1.2"))).scalar_one()
    assert (line.unit, line.quantity, line.unit_rate, line.total_value) == ("m2", D(30), D(10), D(300))
    assert line.metadata_["boq_position_id"] == str(job.p["1.2"].id)


async def test_a_signed_contract_takes_no_new_lines(session, job) -> None:
    payload = _payload(job, ("new:X", "1.1", "rest", None), new_lines=[{"key": "new:X", "code": "X"}])
    seen = await _preview(session, job, payload)
    with pytest.raises(HTTPException) as err:
        await breakdown.apply(session, job.contract.id, payload, seen["fingerprint"], actor_id=None)
    assert err.value.detail["error"] == "contract_lines_frozen"
    assert (await breakdown.suggest(session, job.contract, job.boq.id, "section"))["unmatched"] == 3


async def test_export_reads_back_as_the_same_mapping(session, job) -> None:
    await _apply(session, job, _payload(job, *SPLIT))
    text = breakdown.export_csv(await breakdown.load_state(session, job.contract))
    assert len(list(csv.reader(io.StringIO(text)))) == 5
    draft = await breakdown.read_file(session, job.contract, job.boq.id, text.encode("utf-8-sig"), "map.csv")
    assert draft["problems"] == []
    seen = await _preview(session, job, BreakdownPayload(rows=draft["rows"]))
    assert seen["changed_lines"] == 0


async def test_an_import_lists_what_it_cannot_place(session, job) -> None:
    table = "line_code;boq_position;share_percent\nA;1.1;33,3\nA;9.9;\nZZ;1.2;\n"
    draft = await breakdown.read_file(session, job.contract, job.boq.id, table.encode(), "map.csv")
    assert [(p["row"], p["key"]) for p in draft["problems"]] == [(3, "position_unknown"), (4, "line_unknown")]
    assert draft["rows"][0]["value"] == "33.3"


async def test_another_projects_bill_is_never_read(session, job) -> None:
    other = Project(name="Other", owner_id=OWNER, currency="EUR", status="active", metadata_={})
    session.add(other)
    await session.flush()
    job.boq.project_id = other.id
    await session.flush()
    with pytest.raises(HTTPException) as err:
        await breakdown.suggest(session, job.contract, job.boq.id, "section")
    assert err.value.status_code == 404
    seen = await _preview(session, job, _payload(job, *SPLIT, boq_ids=[job.boq.id]))
    assert "bad_target" in _keys(seen)


async def test_routes_check_project_access_and_permissions(session, job) -> None:
    stranger = User(id=uuid.uuid4(), email="s@breakdown.io", hashed_password="x", full_name="S", role="viewer")
    session.add(stranger)
    await session.flush()
    with pytest.raises(HTTPException) as err:
        await get_breakdown(job.contract.id, session, str(stranger.id), None, True)
    assert err.value.status_code in (403, 404)
    assert len(breakdown_router.routes) == 7
    assert all(route.dependencies for route in breakdown_router.routes)


async def test_a_site_quantity_counts_against_the_positions_own_quantity(session, job) -> None:
    await _apply(session, job, _payload(job, *SPLIT))
    await _progress(session, job, "1.2", "1", measured_quantity="15", measured_unit="m2")
    claim = await _claim(session, job)
    items = (await ContractsService(session).populate_claim_from_progress(claim.id))["items"]
    # 15 of 30 m2 is 50 % of 1.2, whichever of the two lines it sits on.
    assert [it["observed_pct"] for it in items] == [D("30"), D("10")]


async def test_a_clone_keeps_the_breakdown_and_changes_find_their_line(session, job) -> None:
    await _apply(session, job, _payload(job, *SPLIT))
    found = await lines_by_position(session, job.contract.id)
    assert found[str(job.p["2.1"].id)] == [job.lines["B"].id]
    assert set(found[str(job.p["1.2"].id)]) == {job.lines["A"].id, job.lines["B"].id}
    clone = await ContractsService(session).clone_contract(job.contract.id, "CLONE-1", user_id=str(OWNER))
    copied = breakdown.current_plan(await breakdown.load_state(session, clone))
    assert sorted(len(s) for s in copied.sources.values()) == [2, 2]
    assert copied.facts == {}


async def _schedule(session, job, rows, kind: str = "master") -> None:
    """``rows`` are ``(ordinal, start, end)``."""
    plan = Schedule(project_id=job.project.id, name=kind, schedule_type=kind)
    session.add(plan)
    await session.flush()
    for ordinal, start, end in rows:
        session.add(
            Activity(
                schedule_id=plan.id,
                name=ordinal,
                start_date=start,
                end_date=end,
                boq_position_ids=[str(job.p[ordinal].id)],
            )
        )
    await session.flush()


async def test_the_spend_plan_follows_the_schedule_and_adds_up_to_the_lines(session, job) -> None:
    await _apply(session, job, _payload(job, *SPLIT))
    await _schedule(session, job, [("1.1", "2027-01-01", "2027-01-31"), ("1.2", "2027-01-22", "2027-02-10")])
    await _schedule(session, job, [("2.1", "2020-01-01", "2020-01-31")], "baseline")
    plan = await contract_spend_plan(session, job.contract)
    # A (500): 01 has (100 + 75) / 250 = 350, 02 has 150. B (700): 150 / 750 = 140 dated, half each.
    assert plan.months == {"2027-01": D("420"), "2027-02": D("220")}
    assert (plan.undated, plan.undated_lines, plan.total) == (D("560"), ["B"], D("1200"))


async def test_the_cash_forecast_takes_its_months_from_the_breakdown(session, job) -> None:
    await _apply(session, job, _payload(job, *SPLIT))
    job.contract.counterparty_type = "client"
    job.contract.start_date, job.contract.end_date = "2027-01-01", "2027-02-28"
    await _schedule(
        session,
        job,
        [("1.1", "2027-01-01", "2027-01-31"), ("1.2", "2027-01-01", "2027-01-31"), ("2.1", "2027-04-01", "2027-04-30")],
    )
    inputs = await collect_project(session, job.project.id, date(2027, 1, 1))
    billed = {ln.on.isoformat(): ln.open for ln in inputs.lines if ln.source == "billing" and ln.open}
    # January earns all of A and 150 / 750 of B; April the rest of B. Paid 30 days after the month ends.
    assert billed == {"2027-03-02": D("640.00"), "2027-05-30": D("560.00")}


async def _billing(session, job) -> dict[str, D]:
    inputs = await collect_project(session, job.project.id, date(2027, 1, 1))
    return {ln.on.isoformat(): ln.open for ln in inputs.lines if ln.source == "billing" and ln.open}


async def test_one_dated_line_does_not_pull_the_whole_contract_into_its_month(session, job) -> None:
    """A (12) is dated January; B (1,188) has no dates and keeps the even spread of the contract."""
    job.lines["A"].total_value, job.lines["B"].total_value = D("12"), D("1188")
    job.lines["A"].metadata_ = {"boq_position_id": str(job.p["1.1"].id)}
    job.contract.counterparty_type = "client"
    job.contract.start_date, job.contract.end_date = "2027-01-01", "2027-03-31"
    await _schedule(session, job, [("1.1", "2027-01-01", "2027-01-31")])
    billed = await _billing(session, job)
    # 1,188 / 3 = 396 a month, and the 12 of line A on top of January.
    assert list(billed.values()) == [D("408.00"), D("396.00"), D("396.00")]


async def test_dates_past_the_contract_end_move_only_the_dated_part(session, job) -> None:
    job.lines["A"].metadata_ = {"boq_position_id": str(job.p["1.1"].id)}
    job.contract.counterparty_type = "client"
    job.contract.start_date, job.contract.end_date = "2027-01-01", "2027-02-28"
    await _schedule(session, job, [("1.1", "2027-04-01", "2027-04-30")])
    assert list((await _billing(session, job)).values()) == [D("350.00"), D("350.00"), D("500.00")]


async def test_work_planned_before_today_is_not_forecast_by_its_past_dates(session, job) -> None:
    job.lines["A"].metadata_ = {"boq_position_id": str(job.p["1.1"].id)}
    job.contract.counterparty_type = "client"
    job.contract.start_date, job.contract.end_date = "2026-11-01", "2027-02-28"
    await _schedule(session, job, [("1.1", "2026-11-01", "2026-11-30")])
    assert list((await _billing(session, job)).values()) == [D("600.00"), D("600.00")]


async def test_a_deleted_position_stops_its_line_instead_of_counting_as_nothing_done(session, job) -> None:
    await _apply(session, job, _payload(job, *SPLIT))
    for ordinal in ("1.1", "1.2", "2.1"):
        await _progress(session, job, ordinal, "100")
    await session.delete(job.p["1.1"])
    await session.flush()
    claim = await _claim(session, job)
    svc = ContractsService(session)
    seen = await svc.populate_claim_from_progress(claim.id)
    assert [(it["contract_line_code"], it["observed_pct"]) for it in seen["items"]] == [("B", D("100"))]
    assert seen["blocked_lines"] == [
        {
            "contract_line_id": job.lines["A"].id,
            "contract_line_code": "A",
            "reason": "position_missing",
            "ordinals": ["1.1"],
        }
    ]
    item = SimpleNamespace(contract_line_id=job.lines["A"].id, period_completed_pct=D("50"))
    with pytest.raises(HTTPException) as err:
        await svc.commit_preview_to_claim(claim.id, [item])
    assert (err.value.status_code, err.value.detail["error"]) == (409, "claim_line_position_missing")
    # Mapped again without the deleted position, the line bills once more.
    await _apply(session, job, _payload(job, *SPLIT[1:]))
    seen = await svc.populate_claim_from_progress(claim.id)
    assert (seen["blocked_lines"], [it["observed_pct"] for it in seen["items"]]) == ([], [D("100"), D("100")])


def _new_line(job, code: str, ordinal: str) -> ContractLineCreate:
    return ContractLineCreate(
        contract_id=job.contract.id,
        code=code,
        quantity=D(1),
        unit_rate=D(10),
        metadata={"boq_position_id": str(job.p[ordinal].id)},
    )


@pytest.mark.parametrize("held_by", ["link", "breakdown"])
async def test_a_position_cannot_be_linked_to_a_second_line(session, job, held_by) -> None:
    svc = ContractsService(session)
    link = ContractLineUpdate(metadata={"boq_position_id": str(job.p["1.2"].id)})
    if held_by == "link":
        await svc.update_line(job.lines["A"].id, link)
    else:
        await _apply(session, job, _payload(job, ("A", "1.1", "rest", None), ("A", "1.2", "rest", None)))
    job.contract.status = "draft"
    await session.flush()
    for call in (
        lambda: svc.update_line(job.lines["B"].id, link),
        lambda: svc.create_line(_new_line(job, "C", "1.2")),
        lambda: svc.bulk_create_lines(job.contract.id, [_new_line(job, "C", "2.1"), _new_line(job, "D", "1.2")]),
        lambda: svc.bulk_create_lines(job.contract.id, [_new_line(job, "C", "2.1"), _new_line(job, "D", "2.1")]),
    ):
        with pytest.raises(HTTPException) as err:
            await call()
        assert (err.value.status_code, err.value.detail["error"]) == (409, "position_on_another_line")
    codes = (await session.execute(select(ContractLine.code).where(ContractLine.contract_id == job.contract.id))).all()
    assert len(codes) == 2


async def test_an_unchanged_double_link_a_clone_and_another_contract_are_let_through(session, job) -> None:
    link = {"boq_position_id": str(job.p["1.2"].id)}
    for ln in job.lines.values():
        ln.metadata_ = dict(link)
    job.contract.status = "draft"
    await session.flush()
    svc = ContractsService(session)
    line = await svc.update_line(job.lines["B"].id, ContractLineUpdate(description="Walls", metadata=link))
    assert line.description == "Walls"
    clone = await svc.clone_contract(job.contract.id, "CLONE-2", user_id=str(OWNER))
    other = await svc.update_line(
        (await svc.line_repo.list_for_contract(clone.id))[0].id, ContractLineUpdate(metadata=link)
    )
    assert other.metadata_["boq_position_id"] == link["boq_position_id"]


async def test_a_stored_double_link_is_named_and_does_not_block_other_lines(session, job) -> None:
    extra = ContractLine(contract_id=job.contract.id, code="C", total_value=D(0), order_index=2, metadata_={})
    session.add(extra)
    for ln in job.lines.values():
        ln.metadata_ = {"boq_position_id": str(job.p["1.2"].id)}
    await session.flush()
    job.lines["C"] = extra
    double = [("A", "1.2", "rest", None), ("B", "1.2", "rest", None)]
    seen = await _preview(session, job, _payload(job, *double, ("C", "2.1", "rest", None)))
    assert "linked_twice" in _keys(seen)
    assert "shares" not in _keys(seen)
    assert seen["can_apply"] is True
    result = await _apply(session, job, _payload(job, *double, ("C", "2.1", "rest", None)))
    assert {ln["code"]: len(ln["sources"]) for ln in result["lines"]} == {"A": 1, "B": 1, "C": 1}
    # A double nobody has stored yet is refused.
    fresh = await _preview(session, job, _payload(job, *double, ("C", "1.2", "rest", None)))
    assert "two_wholes" in _keys(fresh)
    assert fresh["can_apply"] is False


async def test_a_subcontract_takes_the_whole_of_a_shared_position(session, job) -> None:
    await _apply(session, job, _payload(job, *SPLIT))
    job.contract.counterparty_type = "client"
    await session.flush()
    svc = ContractsService(session)
    sub = await svc.split_subcontract(job.contract.id, "SUB-1", [job.lines["A"].id], user_id=str(OWNER))
    state = await breakdown.load_state(session, sub)
    copied = breakdown.current_plan(state)
    assert copied.facts.keys() <= {"pending"}
    (sources,) = copied.sources.values()
    assert [(s.percent, s.amount) for s in sources] == [(D(100), D(100)), (D(100), D(300))]
    # And the mapping saves again as it stands.
    (line,) = state.lines
    again = BreakdownPayload(
        rows=[
            {"line": str(line.id), "boq_position_id": s.position_id, "basis": s.basis, "value": s.value}
            for s in sources
        ]
    )
    seen = breakdown.build_plan(await breakdown.state_for(session, sub, again), again)
    assert (seen.changed, "shares" in seen.facts) == ([], False)


async def test_two_lines_that_share_part_of_a_position_make_up_the_whole_of_it(session, job) -> None:
    thirds = [("A", "1.2", "percent", "30"), ("B", "1.2", "percent", "15"), ("C", "1.2", "rest", None)]
    extra = ContractLine(contract_id=job.contract.id, code="C", total_value=D(0), order_index=2, metadata_={})
    session.add(extra)
    await session.flush()
    job.lines["C"] = extra
    await _apply(session, job, _payload(job, *thirds))
    job.contract.counterparty_type = "client"
    await session.flush()
    sub = await ContractsService(session).split_subcontract(
        job.contract.id, "SUB-2", [job.lines["A"].id, job.lines["B"].id], user_id=str(OWNER)
    )
    copied = breakdown.current_plan(await breakdown.load_state(session, sub))
    assert sorted(s.amount for own in copied.sources.values() for s in own) == [D(100), D(200)]
    assert "shares" not in copied.facts


async def test_a_measured_quantity_finds_the_line_that_maps_its_position(session, job) -> None:
    await _apply(session, job, _payload(job, *SPLIT))
    await _progress(session, job, "1.1", "100")
    await _claim(session, job)
    seen = await measured_preview(
        session,
        MeasuredQuantity(project_id=job.project.id, boq_position_id=job.p["1.2"].id, quantity=D("15"), unit="m2"),
    )
    assert (seen["line"]["code"], seen["can_commit"]) == ("A", True)
    # 1.1 done (100 of 250), half of 1.2 (75 of 250): 70 % of the 500 line.
    assert (seen["figures"]["percent_to_date"], seen["figures"]["period_value"]) == (D("70"), D("350"))


async def test_the_chain_compares_a_mapped_contract_with_its_shares(session, job) -> None:
    await _apply(session, job, _payload(job, *SPLIT))
    job.contract.counterparty_type = "subcontractor"
    await session.flush()
    rows = (await CostChainService(session).payload(job.project.id))["contracts"]
    assert [D(r["target"]) for r in rows if r["id"] == str(job.contract.id)] == [D("1000")]


async def test_a_second_editor_does_not_undo_the_first(session, job) -> None:
    opened = await breakdown.view(breakdown.current_plan(await breakdown.load_state(session, job.contract)))
    await _apply(session, job, _payload(job, *SPLIT))
    late = _payload(job, ("A", "1.1", "rest", None), mapping_hash=opened["mapping_hash"])
    seen = await _preview(session, job, late)
    with pytest.raises(HTTPException) as err:
        await breakdown.apply(session, job.contract.id, late, seen["fingerprint"], actor_id=None)
    assert (err.value.status_code, err.value.detail["error"]) == (409, "breakdown_mapping_moved")
    assert len((await session.execute(select(SovAllocation))).all()) == 4


async def _preview_items(svc, claim) -> dict[str, SimpleNamespace]:
    return {
        it["contract_line_code"]: SimpleNamespace(
            contract_line_id=it["contract_line_id"],
            period_completed_pct=it["observed_pct"],
            sources_hash=it["sources_hash"],
        )
        for it in (await svc.populate_claim_from_progress(claim.id))["items"]
    }


@pytest.mark.parametrize("moved", ["progress", "mapping"])
async def test_a_commit_is_refused_when_what_stood_behind_it_moved(session, job, moved) -> None:
    await _apply(session, job, _payload(job, *SPLIT))
    await _progress(session, job, "1.1", "50")
    claim = await _claim(session, job)
    svc = ContractsService(session)
    items = await _preview_items(svc, claim)
    if moved == "progress":
        await _progress(session, job, "1.1", "80")
    else:
        await _apply(session, job, _payload(job, ("A", "1.1", "rest", None)))
    with pytest.raises(HTTPException) as err:
        await svc.commit_preview_to_claim(claim.id, [items["A"]])
    assert (err.value.status_code, err.value.detail["error"]) == (409, "claim_sources_moved")


@pytest.mark.parametrize("how", ["edit", "delete", "note"])
async def test_a_claim_line_changed_by_hand_no_longer_names_its_readings(session, job, how) -> None:
    await _apply(session, job, _payload(job, *SPLIT))
    await _progress(session, job, "1.1", "50")
    await _progress(session, job, "2.1", "50")
    claim = await _claim(session, job)
    svc = ContractsService(session)
    await svc.commit_preview_to_claim(claim.id, list((await _preview_items(svc, claim)).values()))
    a, b = str(job.lines["A"].id), str(job.lines["B"].id)
    line = next(ln for ln in await svc.claim_line_repo.list_for_claim(claim.id) if str(ln.contract_line_id) == a)
    if how == "delete":
        await delete_claim_line(line.id, session, str(OWNER))
    else:
        change = {"period_completed_value": D("10")} if how == "edit" else {"materials_stored_value": D("5")}
        await update_claim_line(line.id, ProgressClaimLineUpdate(**change), session, str(OWNER))
    await session.refresh(claim)
    assert set(claim.metadata_[CLAIM_LINE_SOURCES_META_KEY]) == ({a, b} if how == "note" else {b})


async def test_a_stated_value_of_zero_is_a_missing_value(session, job) -> None:
    job.contract.status = "draft"
    await session.flush()
    new = [{"key": "new:X", "code": "X", "value": "0"}]
    assert "no_value" in _keys(await _preview(session, job, _payload(job, new_lines=new)))
    seen = await _preview(session, job, _payload(job, ("new:X", "1.1", "rest", None), new_lines=new))
    assert next(ln["total_value"] for ln in seen["lines"] if ln["code"] == "X") == "100.0000"


async def test_an_import_says_when_a_line_value_differs_from_the_contract(session, job) -> None:
    table = "line_code;line_value;boq_position\nA;500;1.1\nB;650;1.2\nB;650;2.1\n"
    draft = await breakdown.read_file(session, job.contract, job.boq.id, table.encode(), "map.csv")
    assert draft["problems"] == [
        {"row": 3, "key": "value_differs", "params": {"value": "B", "stated": "650", "stored": "700.0000"}}
    ]
    assert len(draft["rows"]) == 3


async def test_percent_cells_of_a_workbook_are_read_as_percent(session, job) -> None:
    from openpyxl import Workbook

    book = Workbook()
    sheet = book.active
    sheet.append(["line_code", "boq_position", "share_percent"])
    for code, value, style in (("A", 0.125, "0.0%"), ("B", 87.5, "0.0"), ("B", 40, '0"%"')):
        sheet.append([code, "1.1", value])
        sheet.cell(sheet.max_row, 3).number_format = style
    out = io.BytesIO()
    book.save(out)
    draft = await breakdown.read_file(session, job.contract, job.boq.id, out.getvalue(), "map.xlsx")
    assert [D(r["value"]) for r in draft["rows"]] == [D("12.5"), D("87.5"), D("40")]


async def test_a_level_of_effort_activity_does_not_date_the_work(session, job) -> None:
    await _apply(session, job, _payload(job, *SPLIT))
    await _schedule(session, job, [("1.1", "2027-01-01", "2027-01-31")])
    row = (await session.execute(select(Activity))).scalar_one()
    row.activity_type = "level_of_effort"
    await session.flush()
    assert (await contract_spend_plan(session, job.contract)).months == {}
