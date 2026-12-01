# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The received value finance reads per order leaves out goods rejected at receipt."""

from __future__ import annotations

from decimal import Decimal

import pytest
import pytest_asyncio

from app.modules.finance.cost_position import received_net_by_po
from tests._pg import transactional_session
from tests.modules.procurement.test_rejected_goods_in_progress_and_rating import _order_with_receipts

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def session():
    async with transactional_session(disable_fks=True) as s:
        yield s


async def test_received_value_is_the_accepted_quantity_at_the_order_rate(session) -> None:
    po, _ = await _order_with_receipts(session, [("100", "25")])

    assert await received_net_by_po(session, [po.id]) == {po.id: Decimal("6000")}
