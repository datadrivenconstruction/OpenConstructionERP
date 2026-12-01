# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The supplier portal shows rejected goods as still open on the order line."""

from __future__ import annotations

from decimal import Decimal

import pytest
import pytest_asyncio

from app.modules.portal.deliveries import PortalDeliveryService
from tests._pg import transactional_session
from tests.modules.procurement.test_rejected_goods_in_progress_and_rating import _order_with_receipts

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def session():
    async with transactional_session(disable_fks=True) as s:
        yield s


async def test_received_per_line_is_the_accepted_quantity(session) -> None:
    _, line = await _order_with_receipts(session, [("100", "25")])

    received = await PortalDeliveryService(session)._received_by_item([line.id])

    assert received == {line.id: Decimal("75")}
