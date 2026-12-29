# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""A total is the sum of the rounded lines a person sees, and money without a rate stays out of it."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.boq.models import BOQ, Position
from app.modules.boq.router import _boq_list_items
from app.modules.boq.service import BOQService
from app.modules.dashboard.service import compute_boq_summary
from app.modules.projects.models import Project
from tests._pg import transactional_session
from tests.modules.boq._bills import add_line, add_markup, make_boq, make_project, mixed_bill


@pytest_asyncio.fixture
async def session() -> AsyncSession:
    async with transactional_session(disable_fks=True) as s:
        yield s


def _pump(rate: str = "50", currency: str = "USD", **fields: Any) -> dict[str, Any]:
    row = {"name": "Pump", "type": "machinery", "quantity": 1, "unit_rate": rate, "currency": currency}
    return {"resources": [row | fields]}


async def _readers(session: AsyncSession, boq_id: uuid.UUID) -> dict[str, tuple[str, str]]:
    """``(direct cost, grand total)`` as the API prints them, by reader."""
    service = BOQService(session)
    boq = await session.get(BOQ, boq_id)
    listed = (await _boq_list_items(service, [boq]))[0].model_dump(mode="json")
    detail = (await service.get_boq_with_positions(boq_id)).model_dump(mode="json")
    structured = (await service.get_boq_structured(boq_id)).model_dump(mode="json")
    breakdown = (await service.get_cost_breakdown(boq_id)).model_dump(mode="json")
    totals = (await service.compute_boq_totals([boq_id]))[boq_id]
    return {
        "list": (listed["direct_cost_total"], listed["grand_total"]),
        "detail": (detail["direct_cost_total"], detail["grand_total"]),
        "structured": (structured["direct_cost"], structured["grand_total"]),
        "breakdown": (breakdown["direct_cost"], breakdown["grand_total"]),
        "roll-up": (str(totals["direct_cost"]), str(totals["grand_total"])),
        "priced lines": (str((await service.priced_lines(boq_id)).direct_cost), detail["grand_total"]),
    }


async def _assert_all(session: AsyncSession, boq_id: uuid.UUID, direct: str, grand: str) -> None:
    answers = await _readers(session, boq_id)
    assert answers == dict.fromkeys(answers, (direct, grand))


@pytest.mark.asyncio
async def test_markups_are_added_as_they_are_printed(session: AsyncSession) -> None:
    """100.00 with two markups of 0.005 prints 0.01 twice, so the total is 100.02."""
    boq_id = await make_boq(session, await make_project(session))
    await add_line(session, boq_id, "1", "1", "100")
    for i in (1, 2):
        await add_markup(session, boq_id, f"Fee {i}", "0.005", sort_order=i)
    await _assert_all(session, boq_id, "100.00", "100.02")


@pytest.mark.asyncio
async def test_lines_are_added_as_they_are_printed(session: AsyncSession) -> None:
    """Three lines of 0.335 print 0.34 each: 1.02, not 1.01."""
    boq_id = await make_boq(session, await make_project(session))
    for i in (1, 2, 3):
        await add_line(session, boq_id, str(i), "1", "0.335")
    await add_markup(session, boq_id, "Overhead", "10", sort_order=1)
    await add_markup(session, boq_id, "Profit", "5", sort_order=2, apply_to="cumulative")
    # 0.102 prints 0.10; 5 % of 1.12 is 0.056 and prints 0.06.
    await _assert_all(session, boq_id, "1.02", "1.18")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("currency", "rate", "direct", "grand"),
    [("JPY", "1000.5", "2002", "2202"), ("KWD", "1.2345", "2.470", "2.717"), ("EUR", "10250", "20500.00", "22550.00")],
)
async def test_the_minor_unit_of_the_currency_decides(
    session: AsyncSession, currency: str, rate: str, direct: str, grand: str
) -> None:
    boq_id = await make_boq(session, await make_project(session, currency))
    for i in (1, 2):
        await add_line(session, boq_id, str(i), "1", rate)
    await add_markup(session, boq_id, "Overhead", "10")
    await _assert_all(session, boq_id, direct, grand)


@pytest.mark.asyncio
async def test_a_large_total_keeps_every_digit(session: AsyncSession) -> None:
    boq_id = await make_boq(session, await make_project(session))
    await add_line(session, boq_id, "1", "1", "98765432109876543.21")
    await add_line(session, boq_id, "2", "1", "0.02")
    await _assert_all(session, boq_id, "98765432109876543.23", "98765432109876543.23")


@pytest.mark.asyncio
async def test_a_foreign_resource_counts_at_its_rate(session: AsyncSession) -> None:
    boq_id = await make_boq(session, await make_project(session, USD="0.90"))
    await add_line(session, boq_id, "1", "2", "45", metadata=_pump())

    await _assert_all(session, boq_id, "90.00", "90.00")
    row = (await BOQService(session).get_boq_with_positions(boq_id)).positions[0]
    assert (row.unit_rate, row.total, row.fx_missing) == (Decimal("45"), Decimal("90"), [])


@pytest.mark.asyncio
async def test_resources_entered_for_the_whole_line_give_one_total(session: AsyncSession) -> None:
    """10 USD for 3 units at 0.90 is 9.00 a line: a rate of 3.00, the same in every reader."""
    boq_id = await make_boq(session, await make_project(session, USD="0.90"))
    metadata = _pump("10", quantity="0.333", quantity_for_position="1") | {"resource_quantity_basis": "per_position"}
    await add_line(session, boq_id, "1", "3", "3", metadata=metadata)
    await _assert_all(session, boq_id, "9.00", "9.00")


@pytest.mark.asyncio
async def test_a_foreign_resource_without_a_rate_is_left_out_and_named(session: AsyncSession) -> None:
    """2 x (10 EUR + 50 USD) without a USD rate: 20.00 counts, 100.00 USD is named on row and total."""
    boq_id = await make_boq(session, await make_project(session))
    metadata = _pump()
    metadata["resources"].append({"name": "Crew", "type": "labor", "quantity": 1, "unit_rate": 10, "currency": "EUR"})
    await add_line(session, boq_id, "1", "2", "60", metadata=metadata)

    await _assert_all(session, boq_id, "20.00", "20.00")
    detail = (await BOQService(session).get_boq_with_positions(boq_id)).model_dump(mode="json")
    missing = [{"currency": "USD", "amount": "100.00", "position_count": 1}]
    assert detail["fx_missing"] == missing
    assert detail["positions"][0]["fx_missing"] == missing
    assert Decimal(detail["positions"][0]["total"]) == Decimal("20")
    assert detail["is_total_complete"] is False


@pytest.mark.asyncio
async def test_reading_a_bill_writes_nothing(session: AsyncSession) -> None:
    boq_id = await make_boq(session, await make_project(session))
    line_id = await add_line(session, boq_id, "1", "2", "50", metadata=_pump())
    await _readers(session, boq_id)
    session.expire_all()
    line = await session.get(Position, line_id)
    assert (line.unit_rate, line.total) == ("50", "100")


@pytest.mark.asyncio
async def test_a_manual_price_survives_an_empty_foreign_row(session: AsyncSession) -> None:
    """A foreign row with quantity zero prices nothing, so the typed price stands."""
    boq_id = await make_boq(session, await make_project(session))
    await add_line(session, boq_id, "1", "2", "75", metadata=_pump(quantity=0))
    await _assert_all(session, boq_id, "150.00", "150.00")


@pytest.mark.asyncio
async def test_the_mixed_bill_and_the_dashboard_agree(session: AsyncSession) -> None:
    project_id, boq_id = await mixed_bill(session)
    await add_line(session, boq_id, "6", "2", "250", currency="GBP", sort_order=60)
    await _assert_all(session, boq_id, "1990.00", "2239.00")

    summary = await compute_boq_summary(session, [await session.get(Project, project_id)])
    assert summary["by_project"][0]["total_value"] == "1990.00"
    assert summary["last_boq"]["grand_total"] == "1990.00"
