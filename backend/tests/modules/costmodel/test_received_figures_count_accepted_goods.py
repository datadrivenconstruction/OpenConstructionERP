# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Received quantity and value per cost line leave out goods rejected at receipt."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from decimal import Decimal

import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.costmodel.commitment_grid import figures_by_cost_line
from app.modules.procurement.models import GoodsReceipt, GoodsReceiptItem
from tests._pg import transactional_session
from tests.modules.costmodel.test_commitments_against_target import _order
from tests.modules.costmodel.test_position_actuals import seed_position


@pytest_asyncio.fixture
async def session() -> AsyncIterator[AsyncSession]:
    async with transactional_session(disable_fks=True) as s:
        yield s


async def test_received_figures_are_the_accepted_quantity(session: AsyncSession) -> None:
    project_id = uuid.uuid4()
    position, cost_line = await seed_position(session, project_id)
    po = await _order(session, project_id, position.id, "PO-0001", "partially_received")
    (line,) = po.items
    gr = GoodsReceipt(po_id=po.id, receipt_date="2026-10-16", status="confirmed")
    session.add(gr)
    await session.flush()
    session.add(
        GoodsReceiptItem(
            receipt_id=gr.id,
            po_item_id=line.id,
            quantity_ordered="120",
            quantity_received="120",
            quantity_rejected="20",
        )
    )
    await session.flush()

    figures = await figures_by_cost_line(session, project_id)

    fig = figures[str(cost_line.id)]
    assert fig.received_qty == Decimal("100")
    assert fig.received_value == Decimal("16000.00")
