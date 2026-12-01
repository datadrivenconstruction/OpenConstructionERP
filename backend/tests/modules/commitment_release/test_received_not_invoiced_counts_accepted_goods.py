# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Received-not-invoiced on a linked order is the accepted goods only."""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
import pytest_asyncio

from app.modules.commitment_release.figures import LinkFigure, sunk_by_link
from tests._pg import transactional_session
from tests.modules.procurement.test_rejected_goods_in_progress_and_rating import _order_with_receipts

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def session():
    async with transactional_session(disable_fks=True) as s:
        yield s


async def test_rejected_goods_are_not_received_not_invoiced(session) -> None:
    po, _ = await _order_with_receipts(session, [("100", "25")])
    fig = LinkFigure(
        link_id=uuid.uuid4(), item_id=uuid.uuid4(), kind="purchase_order", document_id=po.id, currency="EUR"
    )

    sunk = await sunk_by_link(session, po.project_id, [fig], basis="net")

    assert sunk == {fig.link_id: [("received_not_invoiced", Decimal("6000"), "EUR")]}
