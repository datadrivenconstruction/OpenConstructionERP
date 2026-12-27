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
from app.modules.contracts.models import Contract, ContractLine, ProgressClaim, ProgressClaimLine, SovAllocation
from app.modules.contracts.schemas import ContractLineUpdate
from app.modules.contracts.service import CLAIM_LINE_SOURCES_META_KEY, ContractsService
from app.modules.contracts.sov_breakdown_routes import BreakdownPayload, breakdown_router, get_breakdown
from app.modules.contracts.sov_posting import lines_by_position
from app.modules.contracts.sov_spend_plan import contract_spend_plan
from app.modules.costmodel.cashflow_forecast_data import collect_project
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
    state = await breakdown.load_state(session, job.contract, payload.boq_ids)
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
