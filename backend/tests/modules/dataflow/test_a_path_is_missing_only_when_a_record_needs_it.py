# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Issue #953: not applicable, not yet due and missing are three different answers.

The project below is built from real rows and read through the same service calls the
drawer and the platform map use, so both the need of a path and the health list are checked.
"""

from __future__ import annotations

import importlib
import uuid
from decimal import Decimal

import pytest
from sqlalchemy import text

from app.core.module_loader import ModuleLoader
from app.modules.changeorders.models import ChangeOrder
from app.modules.contracts.models import Contract, ContractLine, ProgressClaim, SovAdjustment
from app.modules.contracts.sov_posting import EXCLUSIONS_KEY
from app.modules.dataflow import applicability, live, service
from app.modules.dataflow.graph import build_graph, module_dir
from app.modules.finance.models import Invoice
from app.modules.tendering.models import TenderBid, TenderPackage

TENDER_VIA = "Contract.metadata_.tender_package_id"


@pytest.fixture(scope="module")
def graph():
    found = {m.name: m for m in ModuleLoader().discover()}
    for name in found:
        try:
            importlib.import_module(f"app.modules.{module_dir(name)}.models")
        except ImportError:
            continue
    return build_graph(found, frozenset(found))


@pytest.fixture(autouse=True)
def _clean_cache(monkeypatch):
    # A read cut off by the live time limit rolls the session back, and these rows were never committed.
    async def _no_limit(*_args) -> None:
        return None

    monkeypatch.setattr(live, "_set_timeout", _no_limit)
    service.clear_cache()
    yield
    service.clear_cache()


async def _add(session, *rows):
    for row in rows:
        session.add(row)
        await session.flush()
    return rows[0]


def _contract(project_id, status="active", **meta) -> Contract:
    contract = Contract(
        code=f"C-{uuid.uuid4().hex[:8]}",
        title="Main works",
        project_id=project_id,
        counterparty_type="client",
        total_value=Decimal("100000"),
        currency="EUR",
        status=status,
    )
    contract.metadata_ = meta
    return contract


def _line(contract) -> ContractLine:
    return ContractLine(contract_id=contract.id, code="1", description="Works", total_value=Decimal("100000"))


def _change(project_id, amount: str, status="approved", days=0, **meta) -> ChangeOrder:
    order = ChangeOrder(
        project_id=project_id,
        code=f"CO-{uuid.uuid4().hex[:6]}",
        title="Change",
        status=status,
        cost_impact=Decimal(amount),
        schedule_impact_days=days,
        approved_time_days=days or None,
    )
    order.metadata_ = meta
    return order


async def _path(session, graph, module: str, via: str, project_id):
    service.clear_cache()
    data = await service.module_paths(session, graph, module, project_id, lambda _m: True, lambda _m: True)
    return next(p for p in data.paths if p.via == via).live


async def _health(session, graph, project_id, reader=lambda _m: True) -> dict[tuple[str, str], int | None]:
    service.clear_cache()
    data = await service.platform_map(session, graph, project_id, reader, lambda _m: True)
    return {(h.upstream, h.downstream): h.missing_count for h in data.health}


SOV = ("oe_changeorders", "SovAdjustment.source_id")


async def test_a_time_only_change_needs_no_schedule_of_values_adjustment(session, graph, project_id) -> None:
    contract = await _add(session, _contract(project_id))
    await _add(session, _line(contract), _change(project_id, "0", days=14, contract_id=str(contract.id)))
    live = await _path(session, graph, *SOV, project_id)
    assert (live.count, live.need, live.missing_count) == (0, "not_applicable", None)


async def test_an_approved_monetary_change_without_an_adjustment_is_missing(session, graph, project_id) -> None:
    contract = await _add(session, _contract(project_id))
    await _add(session, _line(contract))
    change = await _add(session, _change(project_id, "5000", contract_id=str(contract.id)))
    await _add(session, _change(project_id, "0", days=5, contract_id=str(contract.id)))
    live = await _path(session, graph, *SOV, project_id)
    assert (live.need, live.missing_count) == ("missing", 1)

    line = await _add(session, _line(contract))
    await _add(
        session,
        SovAdjustment(
            contract_id=contract.id,
            contract_line_id=line.id,
            source_key=f"change_order:{change.id}",
            source_kind="change_order",
            source_id=change.id,
            delta_value=Decimal("5000"),
        ),
    )
    assert (await _path(session, graph, *SOV, project_id)).need == "met"

    # One posted change does not hide another that is not.
    await _add(session, _change(project_id, "700", contract_id=str(contract.id)))
    live = await _path(session, graph, *SOV, project_id)
    assert (live.count, live.need, live.missing_count) == (1, "missing", 1)


async def test_a_change_set_aside_as_already_scheduled_is_met(session, graph, project_id) -> None:
    contract = await _add(session, _contract(project_id))
    await _add(session, _line(contract))
    change = await _add(session, _change(project_id, "5000", contract_id=str(contract.id)))
    assert (await _path(session, graph, *SOV, project_id)).need == "missing"
    contract.metadata_ = {EXCLUSIONS_KEY: {f"change_order:{change.id}": {"reason": "added by hand"}}}
    await session.flush()
    assert (await _path(session, graph, *SOV, project_id)).need == "met"


async def test_a_directly_awarded_contract_needs_no_tender(session, graph, project_id) -> None:
    await _add(session, _contract(project_id))
    live = await _path(session, graph, "oe_contracts", TENDER_VIA, project_id)
    assert (live.count, live.need) == (0, "not_applicable")
    assert ("oe_tendering", "oe_contracts") not in await _health(session, graph, project_id)


async def test_an_awarded_tender_without_a_contract_is_missing(session, graph, project_id) -> None:
    await _add(session, _contract(project_id))
    package = await _add(session, TenderPackage(project_id=project_id, name="Main contract", status="collecting"))
    assert (await _path(session, graph, "oe_tendering", TENDER_VIA, project_id)).need == "not_yet_due"
    assert ("oe_tendering", "oe_contracts") not in await _health(session, graph, project_id)

    package.status = "awarded"
    await session.flush()
    for module in ("oe_tendering", "oe_contracts"):
        assert (await _path(session, graph, module, TENDER_VIA, project_id)).need == "missing"
    assert (await _health(session, graph, project_id))[("oe_tendering", "oe_contracts")] == 1

    await _add(session, _contract(project_id, "draft", tender_package_id=str(package.id)))
    assert (await _path(session, graph, "oe_contracts", TENDER_VIA, project_id)).need == "met"
    assert ("oe_tendering", "oe_contracts") not in await _health(session, graph, project_id)


async def test_a_closed_tender_is_missing_a_contract_only_when_it_was_won(session, graph, project_id) -> None:
    package = await _add(session, TenderPackage(project_id=project_id, name="Roof", status="closed"))
    assert (await _path(session, graph, "oe_tendering", TENDER_VIA, project_id)).need == "not_applicable"
    await _add(session, TenderBid(package_id=package.id, company_name="Roofer", status="accepted"))
    assert (await _path(session, graph, "oe_tendering", TENDER_VIA, project_id)).need == "missing"


async def test_a_supply_tender_is_awarded_to_an_order_not_a_contract(session, graph, project_id) -> None:
    await _add(
        session,
        TenderPackage(project_id=project_id, name="Doors", status="awarded", metadata_={"package_type": "supply"}),
    )
    assert (await _path(session, graph, "oe_tendering", TENDER_VIA, project_id)).need == "not_applicable"


async def test_an_invoice_is_due_from_certification_on(session, graph, project_id) -> None:
    contract = await _add(session, _contract(project_id))
    invoice_path = ("oe_contracts", "Invoice.source_claim_id")
    assert (await _path(session, graph, *invoice_path, project_id)).need == "not_yet_due"

    claim = await _add(
        session,
        ProgressClaim(contract_id=contract.id, claim_number="1", status="approved", gross_amount=Decimal("1000")),
    )
    assert (await _path(session, graph, *invoice_path, project_id)).need == "not_yet_due"
    assert ("oe_contracts", "oe_finance") not in await _health(session, graph, project_id)

    claim.status = "certified"
    await session.flush()
    live = await _path(session, graph, *invoice_path, project_id)
    assert (live.need, live.missing_count) == ("missing", 1)
    assert (await _health(session, graph, project_id))[("oe_contracts", "oe_finance")] == 1
    # Someone who cannot read finance learns nothing about its invoices.
    hidden = await _health(session, graph, project_id, lambda m: m != "oe_finance")
    assert ("oe_contracts", "oe_finance") not in hidden

    await _add(
        session,
        Invoice(
            project_id=project_id,
            invoice_direction="receivable",
            invoice_number="R-1",
            invoice_date="2026-12-01",
            currency_code="EUR",
            amount_total=Decimal("1000"),
            source_claim_id=claim.id,
        ),
    )
    assert (await _path(session, graph, *invoice_path, project_id)).need == "met"
    assert (await _path(session, graph, "oe_finance", "Invoice.source_claim_id", project_id)).need == "met"


async def test_an_empty_project_and_a_path_without_a_rule_read_as_before(session, graph, project_id) -> None:
    assert (await _path(session, graph, "oe_contracts", TENDER_VIA, project_id)).need is None
    await _add(session, TenderPackage(project_id=project_id, name="No bill", status="draft"))
    assert (await _path(session, graph, "oe_tendering", "TenderPackage.boq_id", project_id)).need is None
    assert ("oe_boq", "oe_tendering") in await _health(session, graph, project_id)


async def _awarded_and_certified(session, project_id) -> None:
    contract = await _add(session, _contract(project_id))
    await _add(
        session,
        TenderPackage(project_id=project_id, name="Main contract", status="awarded"),
        ProgressClaim(contract_id=contract.id, claim_number="1", status="certified", gross_amount=Decimal("1000")),
    )


async def test_a_check_that_fails_is_neither_a_gap_nor_an_all_clear(session, graph, project_id, monkeypatch) -> None:
    await _awarded_and_certified(session, project_id)

    async def _broken(_session, _project_id):
        raise RuntimeError("no answer")

    monkeypatch.setitem(applicability.RULES, TENDER_VIA, _broken)
    for module in ("oe_tendering", "oe_contracts"):
        live_out = await _path(session, graph, module, TENDER_VIA, project_id)
        assert (live_out.count, live_out.need, live_out.missing_count) == (0, "unknown", None)

    service.clear_cache()
    data = await service.platform_map(session, graph, project_id, lambda _m: True, lambda _m: True)
    gaps = {(h.upstream, h.downstream) for h in data.health}
    unchecked = {(u.upstream, u.downstream) for u in data.unchecked}
    assert ("oe_tendering", "oe_contracts") in unchecked - gaps
    # The other rule still answers.
    assert ("oe_contracts", "oe_finance") in gaps - unchecked

    # Someone who cannot read the other module is not told about it.
    service.clear_cache()
    hidden = await service.platform_map(session, graph, project_id, lambda m: m != "oe_tendering", lambda _m: True)
    assert ("oe_tendering", "oe_contracts") not in {(u.upstream, u.downstream) for u in hidden.unchecked}


async def test_a_check_cut_off_by_the_time_limit_reads_as_not_checked(
    session, graph, project_id, monkeypatch, caplog
) -> None:
    await _awarded_and_certified(session, project_id)

    async def _slow(slow_session, _project_id):
        await slow_session.execute(text("SET LOCAL statement_timeout = 20"))
        await slow_session.execute(text("SELECT pg_sleep(5)"))
        return []

    monkeypatch.setitem(applicability.RULES, TENDER_VIA, _slow)
    with caplog.at_level("INFO", logger=service.logger.name):
        live_out = await _path(session, graph, "oe_tendering", TENDER_VIA, project_id)
    assert (live_out.count, live_out.need) == (0, "unknown")
    assert "QueryCanceledError" in caplog.text
    assert "statement timeout" in caplog.text


async def test_nothing_is_unchecked_when_every_check_answers(session, graph, project_id) -> None:
    await _awarded_and_certified(session, project_id)
    service.clear_cache()
    data = await service.platform_map(session, graph, project_id, lambda _m: True, lambda _m: True)
    assert data.unchecked == []


@pytest.mark.parametrize(
    ("status", "contracts", "expected"),
    [
        ("submitted", [("active", True)], "not_yet_due"),
        ("rejected", [("active", True)], "not_applicable"),
        ("approved", [("draft", True)], "not_yet_due"),
        ("approved", [("active", False)], "not_applicable"),
        ("approved", [("completed", True)], "not_applicable"),
        ("approved", [], "not_yet_due"),
        ("executed", [("draft", False), ("active", True)], "missing"),
    ],
)
def test_a_monetary_change_follows_the_conditions_of_the_posting(status, contracts, expected) -> None:
    assert applicability.change_order_need(status, Decimal("10"), posted=False, contracts=contracts) == expected
