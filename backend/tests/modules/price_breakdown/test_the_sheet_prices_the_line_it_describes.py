# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""A unit price analysis uses the markups and the currency of the line it is printed for."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.boq.router import get_position_price_analysis
from app.modules.boq.service import BOQService
from tests._pg import transactional_session
from tests.modules.boq._bills import add_line, add_markup, make_boq, make_project

ADMIN: dict[str, Any] = {"sub": str(uuid.uuid4()), "role": "admin"}


@pytest_asyncio.fixture
async def session() -> AsyncSession:
    async with transactional_session(disable_fks=True) as s:
        yield s


async def _sheet(session: AsyncSession, position_id: uuid.UUID, fmt: str = "json") -> Any:
    return await get_position_price_analysis(
        position_id, ADMIN["sub"], ADMIN, session, fmt=fmt, preset="international", service=BOQService(session)
    )


@pytest.mark.asyncio
async def test_only_the_markups_that_price_the_line_are_stacked(session: AsyncSession) -> None:
    """Overhead 10 %, replaced by 20 % in section 1; 7 % switched off; 5 % only in section 2."""
    boq_id = await make_boq(session, await make_project(session))
    one = await add_line(session, boq_id, "1", unit="section")
    two = await add_line(session, boq_id, "2", unit="section")
    in_one = await add_line(session, boq_id, "1.1", "1", "100", parent_id=one)
    in_two = await add_line(session, boq_id, "2.1", "1", "100", parent_id=two)
    overhead = await add_markup(session, boq_id, "Overhead", "10", sort_order=1)
    await add_markup(session, boq_id, "Overhead 1", "20", scope_position_id=one, overrides_id=overhead.id)
    await add_markup(session, boq_id, "Old overhead", "7", sort_order=2, is_active=False)
    await add_markup(session, boq_id, "Site 2", "5", sort_order=3, scope_position_id=two)

    first, second = await _sheet(session, in_one), await _sheet(session, in_two)

    assert (first["overhead_pct"], first["unit_rate"]) == ("20.00", "120.00")
    assert (second["overhead_pct"], second["unit_rate"]) == ("15.00", "115.00")


@pytest.mark.asyncio
async def test_a_dollar_project_prints_dollars(session: AsyncSession) -> None:
    boq_id = await make_boq(session, await make_project(session, "USD"))
    line = await add_line(session, boq_id, "1", "2", "50")

    sheet = await _sheet(session, line)

    assert (sheet["currency"], sheet["position_total"]) == ("USD", "100.00")


@pytest.mark.asyncio
async def test_a_project_without_a_currency_prints_none(session: AsyncSession) -> None:
    boq_id = await make_boq(session, await make_project(session, ""))
    line = await add_line(session, boq_id, "1", "2", "50")

    assert (await _sheet(session, line))["currency"] == ""


@pytest.mark.asyncio
async def test_a_foreign_resource_is_converted_like_in_the_bill(session: AsyncSession) -> None:
    """Labour 10 EUR and a 50 USD pump at 0.90: 55.00 EUR per unit, 110.00 for two."""
    boq_id = await make_boq(session, await make_project(session, USD="0.90"))
    resources = [
        {"name": "Mason", "type": "labor", "quantity": 1, "unit_rate": 10},
        {"name": "Pump", "type": "machinery", "quantity": 1, "unit_rate": 50, "total": 50, "currency": "USD"},
    ]
    line = await add_line(session, boq_id, "1", "2", "60", metadata={"resources": resources})

    sheet = await _sheet(session, line)

    assert [c["amount"] for c in sheet["components"]] == ["10.00", "45.00"]
    assert (sheet["currency"], sheet["unit_rate"], sheet["position_total"]) == ("EUR", "55.00", "110.00")
    assert sheet["is_total_complete"] is True
    bill = await BOQService(session).get_boq_with_positions(boq_id)
    assert str(bill.direct_cost_total) == sheet["position_total"]


@pytest.mark.asyncio
async def test_a_line_priced_in_dollars_keeps_its_dollars(session: AsyncSession) -> None:
    boq_id = await make_boq(session, await make_project(session, USD="0.90"))
    resources = [{"name": "Steel", "type": "material", "quantity": 1, "unit_rate": 100, "currency": "USD"}]
    line = await add_line(session, boq_id, "1", "2", "100", currency="USD", metadata={"resources": resources})

    sheet = await _sheet(session, line)

    assert (sheet["currency"], sheet["unit_rate"]) == ("USD", "100.00")


@pytest.mark.asyncio
async def test_a_resource_without_a_rate_is_named_on_the_sheet(session: AsyncSession) -> None:
    boq_id = await make_boq(session, await make_project(session))
    resources = [
        {"name": "Mason", "type": "labor", "quantity": 1, "unit_rate": 10},
        {"name": "Pump", "type": "machinery", "quantity": 2, "unit_rate": 50, "currency": "USD"},
    ]
    line = await add_line(session, boq_id, "1", "1", "110", metadata={"resources": resources})

    sheet = await _sheet(session, line)

    assert sheet["unit_rate"] == "10.00"
    assert sheet["is_total_complete"] is False
    assert sheet["fx_missing"] == [{"currency": "USD", "amount_per_unit": "100.00"}]
    text = b"".join([chunk async for chunk in (await _sheet(session, line, "markdown")).body_iterator]).decode()
    assert "Not in the total, no exchange rate: 100.00 USD per unit" in text
