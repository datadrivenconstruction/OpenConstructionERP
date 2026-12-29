# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Charges on the final price, line counts, foreign compares and shares agree between the readers."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.boq.branch_export import comparison_document
from app.modules.boq.branch_service import BranchService
from app.modules.boq.models import BOQ
from app.modules.boq.revisions import RevisionService
from app.modules.boq.router import _boq_list_items, get_position_price_analysis, get_sensitivity
from app.modules.boq.service import BOQService
from tests._pg import transactional_session
from tests.modules.boq._bills import add_line, add_markup, make_boq, make_project, mixed_bill

ADMIN: dict[str, Any] = {"sub": str(uuid.uuid4()), "role": "admin"}


@pytest_asyncio.fixture
async def session() -> AsyncSession:
    async with transactional_session(disable_fks=True) as s:
        yield s


async def _list_item(session: AsyncSession, boq_id: uuid.UUID) -> Any:
    return (await _boq_list_items(BOQService(session), [await session.get(BOQ, boq_id)]))[0]


@pytest.mark.asyncio
async def test_a_charge_on_the_final_price_is_the_same_everywhere(session: AsyncSession) -> None:
    """950 of cost and 5 % of the final price: the charge is 50.00 and the price 1,000.00."""
    boq_id = await make_boq(session, await make_project(session))
    await add_line(session, boq_id, "1", "1", "950")
    await add_markup(session, boq_id, "Levy", "5", apply_to="final_price")
    service = BOQService(session)

    answers = {
        "list": await _list_item(session, boq_id),
        "detail": await service.get_boq_with_positions(boq_id),
        "structured": await service.get_boq_structured(boq_id),
        "revision": (await RevisionService(session).lineage(boq_id)).revisions[0],
    }

    assert {name: a.grand_total for name, a in answers.items()} == dict.fromkeys(answers, Decimal("1000.00"))
    assert all(a.is_total_complete for a in answers.values())


@pytest.mark.asyncio
async def test_the_tree_counts_the_lines_the_list_counts(session: AsyncSession) -> None:
    """One header and four lines: 4 in the list, the detail and the tree."""
    _, boq_id = await mixed_bill(session)

    node = (await BranchService(session).tree(boq_id))["nodes"][0]

    assert (await _list_item(session, boq_id)).position_count == 4
    assert (await BOQService(session).get_boq_with_positions(boq_id)).position_count == 4
    assert node["position_count"] == 4


@pytest.mark.asyncio
async def test_an_unreadable_rate_is_not_an_unresolved_escalation(session: AsyncSession) -> None:
    _, boq_id = await mixed_bill(session)
    await add_markup(session, boq_id, "Broken", "ten", sort_order=9)

    money = (await BOQService(session).compute_boq_totals([boq_id]))[boq_id]

    assert money["has_unresolved_escalation"] is False
    assert money["is_total_complete"] is False


@pytest.mark.asyncio
async def test_a_printed_compare_names_the_currency_of_each_side(session: AsyncSession) -> None:
    """1,000 EUR against 1,000 JPY without a rate: no sum of B under a EUR total."""
    a = await make_boq(session, await make_project(session), "A")
    b = await make_boq(session, await make_project(session, "JPY"), "B")
    await add_line(session, a, "1", "1", "1000")
    await add_line(session, b, "1", "1", "1000")
    compare = await BranchService(session).compare(a, b)

    for view, expected in (("positions", 2), ("sections", 1)):
        document = comparison_document(compare, view=view, project_name="P", country=None, locale="en")
        named = [c for c in document.columns if c.header.endswith("(JPY)")]
        assert len(named) == expected
        assert not any(c.total for c in named)
    assert compare["summary"]["delta"] is None


@pytest.mark.asyncio
async def test_a_single_line_is_all_of_the_bill(session: AsyncSession) -> None:
    """One line of 499.5 yen prints as 500 and is 100 percent of the bill, not 99.9."""
    boq_id = await make_boq(session, await make_project(session, "JPY"))
    await add_line(session, boq_id, "1", "1", "499.5")

    tornado = await get_sensitivity(
        boq_id, ADMIN["sub"], ADMIN, session, variation_pct=10.0, top_n=15, service=BOQService(session)
    )

    assert tornado.base_total == Decimal("500")
    assert [item.share_pct for item in tornado.items] == [100.0]


@pytest.mark.asyncio
async def test_a_dollar_line_with_a_euro_resource_keeps_its_stored_rate(session: AsyncSession) -> None:
    """The bill reads the stored 100 as USD, so the sheet says 100.00 USD: 200 for two, 180 EUR in the bill."""
    boq_id = await make_boq(session, await make_project(session, USD="0.90"))
    resources = [{"name": "Steel", "type": "material", "quantity": 1, "unit_rate": 100, "currency": "EUR"}]
    line = await add_line(session, boq_id, "1", "2", "100", currency="USD", metadata={"resources": resources})
    service = BOQService(session)

    sheet = await get_position_price_analysis(
        line, ADMIN["sub"], ADMIN, session, fmt="json", preset="international", service=service
    )

    assert (sheet["currency"], sheet["unit_rate"], sheet["position_total"]) == ("USD", "100.00", "200.00")
    assert (await service.get_boq_with_positions(boq_id)).direct_cost_total == Decimal("180.00")
