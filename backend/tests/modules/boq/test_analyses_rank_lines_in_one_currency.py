# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""ABC, sensitivity, cost risk, cost drivers and resources add up to the direct cost of the bill."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.boq.abc_report import build_abc_report
from app.modules.boq.risk_contingency import RiskContingencyService, RunParams
from app.modules.boq.router import get_abc_report, get_cost_risk, get_resource_summary, get_sensitivity
from app.modules.boq.schemas import CostRollupItem, LineItemResponse
from app.modules.boq.service import BOQService
from tests._pg import transactional_session
from tests.modules.boq._bills import add_line, make_boq, make_project, mixed_bill

D = Decimal
ADMIN: dict[str, Any] = {"sub": str(uuid.uuid4()), "role": "admin"}


@pytest_asyncio.fixture
async def session() -> AsyncSession:
    async with transactional_session(disable_fks=True) as s:
        yield s


async def _risk(session: AsyncSession, boq_id: uuid.UUID) -> Any:
    return await get_cost_risk(
        boq_id,
        ADMIN["sub"],
        ADMIN,
        session,
        iterations=500,
        optimistic_pct=15.0,
        pessimistic_pct=25.0,
        correlation=0.2,
        target_confidence=80,
        service=BOQService(session),
    )


async def _tornado(session: AsyncSession, boq_id: uuid.UUID) -> Any:
    return await get_sensitivity(
        boq_id, ADMIN["sub"], ADMIN, session, variation_pct=10.0, top_n=15, service=BOQService(session)
    )


@pytest.mark.asyncio
async def test_every_analysis_starts_from_the_direct_cost(session: AsyncSession) -> None:
    """1,000 EUR, 1,000 USD at 0.90 and a 2 x 50 USD pump at 0.90: 1,990.00 EUR."""
    _, boq_id = await mixed_bill(session)

    abc = await get_abc_report(boq_id, ADMIN["sub"], ADMIN, session, service=BOQService(session))
    tornado = await _tornado(session, boq_id)
    risk = await _risk(session, boq_id)

    assert [(p.ordinal, p.total) for p in abc.positions] == [("1.1", D("1000")), ("2", D("900")), ("3", D("90"))]
    assert (abc.grand_total, tornado.base_total, risk.base_total) == (D("1990"), D("1990"), D("1990"))
    assert {i.ordinal: i.total for i in tornado.items} == {"1.1": 1000.0, "2": 900.0, "3": 90.0}
    for result in (abc, tornado, risk):
        assert result.currency == "EUR"
        assert result.is_total_complete


@pytest.mark.asyncio
async def test_a_line_without_a_rate_is_named_and_not_ranked(session: AsyncSession) -> None:
    boq_id = await make_boq(session, await make_project(session))
    await add_line(session, boq_id, "1", "1", "100")
    await add_line(session, boq_id, "2", "1", "900", currency="USD")

    abc = await get_abc_report(boq_id, ADMIN["sub"], ADMIN, session, service=BOQService(session))
    tornado = await _tornado(session, boq_id)
    risk = await _risk(session, boq_id)
    contingency = await RiskContingencyService(BOQService(session)).status(boq_id, RunParams(percentile=80))

    assert [p.ordinal for p in abc.positions] == ["1"]
    assert [i.ordinal for i in tornado.items] == ["1"]
    assert [d.ordinal for d in risk.risk_drivers] == ["1"]
    for flags in (abc.fx_missing, tornado.fx_missing, risk.fx_missing):
        assert [(m.currency, m.amount, m.position_count) for m in flags] == [("USD", D("900"), 1)]
    assert not abc.is_total_complete
    assert contingency["is_total_complete"] is False


@pytest.mark.asyncio
async def test_yen_analyses_carry_no_decimals(session: AsyncSession) -> None:
    boq_id = await make_boq(session, await make_project(session, "JPY"))
    await add_line(session, boq_id, "1", "1.5", "333")  # 499.5

    abc = await get_abc_report(boq_id, ADMIN["sub"], ADMIN, session, service=BOQService(session))
    tornado = await _tornado(session, boq_id)

    assert str(abc.grand_total) == "500"
    assert tornado.items[0].total == 500.0


@pytest.mark.asyncio
async def test_cost_drivers_share_the_direct_cost(session: AsyncSession) -> None:
    project_id, _ = await mixed_bill(session)

    rows = [LineItemResponse(**r) for r in await BOQService(session).get_line_items(project_id)]

    assert [(r.total_cost, r.currency) for r in rows] == [(D("1000"), "EUR"), (D("900"), "EUR"), (D("90"), "EUR")]
    assert (rows[1].unit_rate, rows[1].unit_rate_currency) == (D("100"), "USD")
    assert sum(r.share_of_total for r in rows) == pytest.approx(1, abs=1e-5)
    assert all(r.is_share_complete for r in rows)


@pytest.mark.asyncio
async def test_cost_drivers_say_when_the_share_is_of_a_partial_total(session: AsyncSession) -> None:
    project_id = await make_project(session)
    boq_id = await make_boq(session, project_id)
    await add_line(session, boq_id, "1", "1", "100")
    await add_line(session, boq_id, "2", "1", "900", currency="USD")

    rows = [LineItemResponse(**r) for r in await BOQService(session).get_line_items(project_id)]

    assert not any(r.is_share_complete for r in rows)
    assert [(m.currency, m.amount) for m in rows[0].fx_missing] == [("USD", D("900"))]


@pytest.mark.asyncio
async def test_the_rollup_rounds_to_the_currency_and_names_missing_rates(session: AsyncSession) -> None:
    project_id = await make_project(session, "KWD")
    boq_id = await make_boq(session, project_id)
    await add_line(session, boq_id, "1", "1", "1.2345", classification={"din276": "330"})
    await add_line(session, boq_id, "2", "1", "7", currency="USD", classification={"din276": "330"})

    rows = [CostRollupItem(**r) for r in await BOQService(session).get_cost_rollup(project_id)]

    assert [(r.total, r.currency, r.position_count) for r in rows] == [(D("1.235"), "KWD", 2)]
    assert [(m.currency, m.amount) for m in rows[0].fx_missing] == [("USD", D("7"))]


@pytest.mark.asyncio
async def test_the_average_rate_keeps_the_decimals_of_its_currency(session: AsyncSession) -> None:
    boq_id = await make_boq(session, await make_project(session, "KWD"))
    await add_line(session, boq_id, "1", "1", "1.234")
    await add_line(session, boq_id, "2", "1", "1.235")

    stats = await BOQService(session).get_statistics(boq_id)

    assert str(stats.avg_unit_rate) == "1.235"  # (1.234 + 1.235) / 2 = 1.2345, half up


def _with(*resources: dict[str, Any], **metadata: Any) -> dict[str, Any]:
    return {"resources": [{"type": "material", "quantity": 1, **r} for r in resources], **metadata}


async def _summary(session: AsyncSession, boq_id: uuid.UUID) -> Any:
    return await get_resource_summary(boq_id, ADMIN["sub"], ADMIN, session, service=BOQService(session))


@pytest.mark.asyncio
async def test_resources_in_different_units_are_not_added(session: AsyncSession) -> None:
    boq_id = await make_boq(session, await make_project(session))
    sand_m3 = {"name": "Sand", "unit": "m3", "unit_rate": 30}
    sand_kg = {"name": "Sand", "unit": "kg", "unit_rate": 2}
    await add_line(session, boq_id, "1", "10", "30", metadata=_with(sand_m3))
    await add_line(session, boq_id, "2", "100", "2", metadata=_with(sand_kg))
    await add_line(session, boq_id, "3", "1", "30", metadata=_with(sand_m3, gaeb_provis="WithoutTotal"))

    summary = await _summary(session, boq_id)

    assert {(r.unit, r.total_quantity, r.total_cost) for r in summary.resources} == {
        ("m3", 10.0, D("300")),
        ("kg", 100.0, D("200")),
    }
    assert summary.grand_total == summary.direct_cost == D("500")
    assert (summary.currency, summary.is_total_complete) == ("EUR", True)


@pytest.mark.asyncio
async def test_a_resource_without_a_currency_is_in_the_currency_of_its_line(session: AsyncSession) -> None:
    boq_id = await make_boq(session, await make_project(session, USD="0.90"))
    await add_line(
        session, boq_id, "1", "10", "100", currency="USD", metadata=_with({"name": "Steel", "unit_rate": 100})
    )

    summary = await _summary(session, boq_id)

    assert summary.grand_total == summary.direct_cost == D("900")


@pytest.mark.asyncio
async def test_yen_resources_carry_no_decimals(session: AsyncSession) -> None:
    boq_id = await make_boq(session, await make_project(session, "JPY"))
    await add_line(session, boq_id, "1", "1.5", "333", metadata=_with({"name": "Tile", "unit_rate": 333}))

    summary = await _summary(session, boq_id)

    assert str(summary.grand_total) == str(summary.resources[0].total_cost) == "500"


def test_class_shares_add_up_in_a_currency_without_cents() -> None:
    """Three lines of 0.5 yen each print as 1, but together they are 1.5 yen and 100 percent."""
    report = build_abc_report([{"id": n, "total": D("0.5")} for n in range(3)], "JPY")

    assert sum(c.share_pct for c in report.classes) == D("100.00")
    assert (report.grand_total, report.classes[0].total) == (D("2"), D("2"))
