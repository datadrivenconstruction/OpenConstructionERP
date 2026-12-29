# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""List, detail, editor, revisions and branches answer one total, and say when it is short."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.boq.branch_service import BranchService
from app.modules.boq.models import BOQ
from app.modules.boq.revisions import RevisionService
from app.modules.boq.router import _boq_list_items, _markup_to_response
from app.modules.boq.service import BOQService
from tests._pg import transactional_session
from tests.modules.boq._bills import add_line, add_markup, make_boq, make_project, mixed_bill

GRAND = Decimal("2239.00")


@pytest_asyncio.fixture
async def session() -> AsyncSession:
    async with transactional_session(disable_fks=True) as s:
        yield s


async def _list_item(session: AsyncSession, boq_id: uuid.UUID) -> Any:
    boq = await session.get(BOQ, boq_id)
    return (await _boq_list_items(BOQService(session), [boq]))[0]


@pytest.mark.asyncio
async def test_revisions_report_the_total_of_the_editor(session: AsyncSession) -> None:
    _, boq_id = await mixed_bill(session)
    service = BOQService(session)
    assert (await service.get_boq_structured(boq_id)).grand_total == GRAND
    revision = await RevisionService(session).create_revision(boq_id, user_id=None)

    entries = (await RevisionService(session).lineage(revision.id)).revisions

    assert [e.grand_total for e in entries] == [GRAND, GRAND]
    assert entries[1].delta_vs_parent == Decimal("0.00")


@pytest.mark.asyncio
async def test_the_branch_tree_reports_the_total_of_the_editor(session: AsyncSession) -> None:
    _, boq_id = await mixed_bill(session)
    branches = BranchService(session)
    branch = await branches.create_branch(boq_id, name="Option B")

    nodes = {n["boq_id"]: n for n in (await branches.tree(boq_id))["nodes"]}

    assert nodes[boq_id]["direct_cost"] == "1990.00"
    assert nodes[boq_id]["grand_total"] == "2239.00"
    assert nodes[branch.id]["grand_total"] == "2239.00"
    assert nodes[branch.id]["delta_vs_parent"] == "0.00"


@pytest.mark.asyncio
async def test_a_branch_compare_adds_up_to_the_direct_cost(session: AsyncSession) -> None:
    _, boq_id = await mixed_bill(session)
    branches = BranchService(session)
    branch = await branches.create_branch(boq_id, name="Option B")
    await add_line(session, branch.id, "5", "1", "100", currency="USD", sort_order=50)

    result = await branches.compare(boq_id, branch.id)

    # 100 USD more at 0.90; the 5,000 line without total stays out of both sides.
    assert Decimal(result["summary"]["total_a"]) == Decimal("1990")
    assert Decimal(result["summary"]["total_b"]) == Decimal("2080")
    assert Decimal(result["summary"]["delta"]) == Decimal("90")


@pytest.mark.asyncio
async def test_a_missing_rate_is_named_beside_every_total(session: AsyncSession) -> None:
    _, boq_id = await mixed_bill(session)
    await add_line(session, boq_id, "6", "2", "250", currency="GBP", sort_order=60)
    service = BOQService(session)

    answers = {
        "list": await _list_item(session, boq_id),
        "detail": await service.get_boq_with_positions(boq_id),
        "structured": await service.get_boq_structured(boq_id),
        "breakdown": await service.get_cost_breakdown(boq_id),
        "statistics": await service.get_statistics(boq_id),
        "revision": (await RevisionService(session).lineage(boq_id)).revisions[0],
    }

    for name, answer in answers.items():
        dumped = answer.model_dump(mode="json")
        assert answer.grand_total == GRAND, name
        assert dumped["is_total_complete"] is False, name
        assert dumped["fx_missing"] == [{"currency": "GBP", "amount": "500.00", "position_count": 1}], name
    node = (await BranchService(session).tree(boq_id))["nodes"][0]
    assert node["is_total_complete"] is False
    assert node["fx_missing"][0]["currency"] == "GBP"


@pytest.mark.asyncio
async def test_a_complete_total_carries_no_warning(session: AsyncSession) -> None:
    _, boq_id = await mixed_bill(session)
    dumped = (await _list_item(session, boq_id)).model_dump(mode="json")
    assert dumped["is_total_complete"] is True
    assert (dumped["fx_missing"], dumped["blended_currencies"], dumped["unresolved_markups"]) == ([], [], [])


@pytest.mark.asyncio
async def test_currencies_added_at_face_value_are_named(session: AsyncSession) -> None:
    boq_id = await make_boq(session, await make_project(session, ""))
    await add_line(session, boq_id, "1", "1", "100", currency="USD")
    await add_line(session, boq_id, "2", "1", "100", currency="JPY")

    item = await _list_item(session, boq_id)

    assert item.grand_total == Decimal("200")
    assert item.blended_currencies == ["JPY", "USD"]
    assert item.is_total_complete is False


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("line", "reason"),
    [
        ({"percentage": "0", "markup_type": "escalation"}, "escalation_index"),
        ({"percentage": "120", "apply_to": "final_price"}, "final_price"),
    ],
)
async def test_a_markup_left_out_of_the_total_is_named(
    session: AsyncSession, line: dict[str, Any], reason: str
) -> None:
    _, boq_id = await mixed_bill(session)
    markup = await add_markup(session, boq_id, "Unpriced", sort_order=9, **line)
    service = BOQService(session)

    for answer in (await _list_item(session, boq_id), await service.get_boq_with_positions(boq_id)):
        assert answer.grand_total == GRAND
        assert answer.is_total_complete is False
        assert [(m.id, m.name, m.reason) for m in answer.unresolved_markups] == [(markup.id, "Unpriced", reason)]
        assert answer.unresolved_markups[0].detail
    with pytest.raises(HTTPException):
        await service.get_boq_structured(boq_id)


@pytest.mark.asyncio
async def test_an_unreadable_markup_rate_is_named_and_fails_no_page(session: AsyncSession) -> None:
    _, boq_id = await mixed_bill(session)
    markup = await add_markup(session, boq_id, "Broken", "ten", sort_order=9)
    service = BOQService(session)

    assert _markup_to_response(markup).percentage == 0.0
    for answer in (await _list_item(session, boq_id), await service.get_boq_structured(boq_id)):
        assert answer.grand_total == GRAND
        assert answer.is_total_complete is False
        assert [(m.name, m.reason) for m in answer.unresolved_markups] == [("Broken", "unreadable_value")]


@pytest.mark.asyncio
async def test_an_unreadable_line_is_named_and_does_not_fail_the_bill(session: AsyncSession) -> None:
    _, boq_id = await mixed_bill(session)
    await add_line(session, boq_id, "7", "1", "1", total="n/a", sort_order=70)
    await add_line(session, boq_id, "8", "1", "1", total="NaN", sort_order=80)

    detail = await BOQService(session).get_boq_with_positions(boq_id)

    assert detail.grand_total == GRAND
    assert detail.unreadable_lines == ["7", "8"]
    assert detail.is_total_complete is False
    assert [p.total for p in detail.positions if p.ordinal in ("7", "8")] == [Decimal("0"), Decimal("0")]
