# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The comparison of two bills drops no line and subtracts no foreign money."""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.boq.service import BOQService
from tests._pg import transactional_session
from tests.modules.boq._bills import add_line, make_boq, make_project

D = Decimal


@pytest_asyncio.fixture
async def session() -> AsyncSession:
    async with transactional_session(disable_fks=True) as s:
        yield s


async def _bill(session: AsyncSession, project_id: uuid.UUID, *lines: tuple[str, str]) -> uuid.UUID:
    """One bill of ``(ordinal, rate)`` lines that all carry the reference R-1 and quantity 1."""
    boq_id = await make_boq(session, project_id)
    for order, (ordinal, rate) in enumerate(lines):
        await add_line(session, boq_id, ordinal, "1", rate, reference_code="R-1", sort_order=order)
    return boq_id


@pytest.mark.asyncio
async def test_repeated_references_are_paired_by_ordinal_then_in_order(session: AsyncSession) -> None:
    """100 + 200 + 300 against 200 + 150 + 300 + 40: 600 becomes 690."""
    project_id = await make_project(session)
    old = await _bill(session, project_id, ("1", "100"), ("2", "200"), ("3", "300"))
    new = await _bill(session, project_id, ("2", "200"), ("1", "150"), ("9", "300"), ("8", "40"))

    result = await BOQService(session).compare_boqs(old, new)

    assert D(result.summary.old_direct_cost_base) == D("600")
    assert D(result.summary.new_direct_cost_base) == D("690")
    assert D(result.summary.direct_cost_delta_base) == D("90")
    assert [(r.change_type, D(r.total_delta_base)) for r in result.rows] == [
        ("rate_changed", D("50")),
        ("unchanged", D("0")),
        ("unchanged", D("0")),
        ("added", D("40")),
    ]
    assert len({r.match_key for r in result.rows}) == 4
    assert result.summary.duplicate_keys == 5


@pytest.mark.asyncio
async def test_a_bill_in_another_currency_is_converted_first(session: AsyncSession) -> None:
    """1,000 EUR against 1,000 USD at 0.90 is 100 EUR less, not the same price."""
    old = await _bill(session, await make_project(session, USD="0.90"), ("1", "1000"))
    new = await _bill(session, await make_project(session, "USD"), ("1", "1000"))

    result = await BOQService(session).compare_boqs(old, new)

    assert result.summary.comparable is True
    assert (result.summary.base_currency, result.summary.other_currency) == ("EUR", "EUR")
    assert D(result.summary.new_direct_cost_base) == D("900")
    assert D(result.summary.direct_cost_delta_base) == D("-100")
    assert result.rows[0].change_type == "rate_changed"
    assert D(result.rows[0].total_delta_base) == D("-100")


@pytest.mark.asyncio
async def test_without_a_rate_there_is_no_difference_to_show(session: AsyncSession) -> None:
    old = await _bill(session, await make_project(session), ("1", "1000"))
    new = await _bill(session, await make_project(session, "USD"), ("1", "1000"))

    result = await BOQService(session).compare_boqs(old, new)

    assert result.summary.comparable is False
    assert result.summary.other_currency == "USD"
    assert result.summary.direct_cost_delta_base is None
    assert [r.total_delta_base for r in result.rows] == [None]
    assert D(result.summary.new_direct_cost_base) == D("1000")


@pytest.mark.asyncio
async def test_a_line_without_a_rate_is_named_on_its_side(session: AsyncSession) -> None:
    project_id = await make_project(session)
    old = await make_boq(session, project_id)
    new = await make_boq(session, project_id)
    await add_line(session, old, "1", "1", "100")
    await add_line(session, new, "1", "1", "100", currency="GBP")

    result = await BOQService(session).compare_boqs(old, new)

    assert result.summary.old_fx_missing == []
    assert [(m.currency, m.amount) for m in result.summary.new_fx_missing] == [("GBP", D("100"))]
    assert result.rows[0].change_type == "rate_changed"
