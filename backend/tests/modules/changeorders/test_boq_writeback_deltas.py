"""Applying a change order writes delta lines whose qty x rate equals their total.

The original bill line stays in place, so a CO line carrying the full new
quantity and rate next to a delta total would jump to the gross amount on any
recompute and double count the original scope.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import app.modules.boq.models  # noqa: F401
import app.modules.changeorders.models  # noqa: F401
import app.modules.projects.models  # noqa: F401
from app.modules.boq.models import BOQ, Position
from app.modules.changeorders.models import ChangeOrder, ChangeOrderItem
from app.modules.changeorders.service import ChangeOrderService
from app.modules.projects.models import Project
from tests._pg import transactional_session

# (change_type, orig_qty, orig_rate, new_qty, new_rate)
_ITEMS = [
    ("modified", "10", "100", "12", "110"),  # both change: 1200 -> 1320
    ("modified", "5", "40", "8", "40"),  # quantity only: 200 -> 320
    ("modified", "3", "50", "3", "55"),  # rate only: 150 -> 165
    ("removed", "4", "25", "0", "0"),  # omitted: 100 -> 0
    ("added", "0", "0", "2", "7.5"),  # new scope: 0 -> 15
    ("modified", "6", "30", "4", "30"),  # quantity decrease: 180 -> 120
    ("modified", "2", "90", "2", "80"),  # rate decrease: 180 -> 160
    ("added", "0", "0", "0", "0"),  # priced as a lump sum only (cost_delta below)
]
_LUMP_SUM = Decimal("500")


@pytest_asyncio.fixture
async def session() -> AsyncSession:
    async with transactional_session(disable_fks=True) as sess:
        yield sess


async def _seed(session: AsyncSession) -> tuple[BOQ, ChangeOrder, Decimal]:
    project = Project(name="Depot", owner_id=uuid.uuid4(), currency="EUR", budget_estimate="100000")
    session.add(project)
    await session.flush()
    boq = BOQ(project_id=project.id, name="Main bill", is_locked=False)
    session.add(boq)
    await session.flush()
    order = ChangeOrder(project_id=project.id, code="CO-007", title="Rework", status="approved", currency="EUR")
    session.add(order)
    await session.flush()
    cost_impact = Decimal("0")
    for idx, (kind, oq, orate, nq, nrate) in enumerate(_ITEMS):
        if kind != "added":
            session.add(
                Position(
                    boq_id=boq.id,
                    ordinal=f"01.{idx:03d}",
                    description=f"Original {idx}",
                    unit="m3",
                    quantity=oq,
                    unit_rate=orate,
                    total=str(Decimal(oq) * Decimal(orate)),
                    sort_order=idx,
                )
            )
        delta = Decimal(nq) * Decimal(nrate) - Decimal(oq) * Decimal(orate) or _LUMP_SUM
        cost_impact += delta
        session.add(
            ChangeOrderItem(
                change_order_id=order.id,
                description=f"Item {idx}",
                change_type=kind,
                original_quantity=Decimal(oq),
                original_rate=Decimal(orate),
                new_quantity=Decimal(nq),
                new_rate=Decimal(nrate),
                cost_delta=delta,
                unit="m3",
                sort_order=idx,
            )
        )
    await session.flush()
    return boq, order, cost_impact


async def _leaves(session: AsyncSession, boq_id: uuid.UUID) -> list[Position]:
    rows = (await session.execute(select(Position).where(Position.boq_id == boq_id))).scalars().all()
    return [p for p in rows if p.unit != "section"]


def _stored(rows: list[Position]) -> Decimal:
    return sum((Decimal(str(p.total)) for p in rows), Decimal("0"))


def _recomputed(rows: list[Position]) -> Decimal:
    return sum((Decimal(str(p.quantity)) * Decimal(str(p.unit_rate)) for p in rows), Decimal("0"))


@pytest.mark.asyncio
async def test_change_order_lines_agree_and_move_the_bill_by_cost_delta(session: AsyncSession) -> None:
    boq, order, cost_impact = await _seed(session)
    before = _stored(await _leaves(session, boq.id))
    service = ChangeOrderService(session)

    result = await service._apply_to_boq(order)

    assert result["applied"] is True
    leaves = await _leaves(session, boq.id)
    co_lines = [p for p in leaves if (p.metadata_ or {}).get("change_order_id") == str(order.id)]
    for line in co_lines:
        assert Decimal(str(line.quantity)) * Decimal(str(line.unit_rate)) == Decimal(str(line.total)), line.description
    assert Decimal(result["section_total"]) == cost_impact
    assert _stored(leaves) == before + cost_impact
    # What any BOQ recompute derives must not jump to the gross new value.
    assert _recomputed(leaves) == before + cost_impact

    again = await service._apply_to_boq(order)
    assert again["applied"] is False
    assert again["reason"] == "already_applied"
    after = await _leaves(session, boq.id)
    assert len(after) == len(leaves)
    assert _stored(after) == before + cost_impact
