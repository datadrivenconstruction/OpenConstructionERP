"""Purchase orders, receipts and their lines keep one order."""

import uuid

import pytest
from sqlalchemy.orm import configure_mappers

from app.modules.procurement.models import GoodsReceipt, PurchaseOrder
from app.modules.procurement.repository import PurchaseOrderRepository
from tests.unit.sql_capture import CaptureSession


def test_lines_are_ordered() -> None:
    configure_mappers()

    assert PurchaseOrder.items.property.order_by
    assert GoodsReceipt.items.property.order_by


@pytest.mark.asyncio
async def test_order_list_ends_with_the_id() -> None:
    session = CaptureSession()

    await PurchaseOrderRepository(session).list(project_id=uuid.uuid4())  # type: ignore[arg-type]

    assert session.order_of_last().endswith("oe_procurement_po.id DESC")
