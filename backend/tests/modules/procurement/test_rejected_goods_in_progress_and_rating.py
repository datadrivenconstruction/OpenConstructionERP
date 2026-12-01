# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Goods rejected at receipt do not count as received in requisition progress, rating or OTIF."""

from __future__ import annotations

import uuid
from decimal import Decimal
from types import SimpleNamespace

import pytest
import pytest_asyncio

from app.modules.procurement.models import GoodsReceipt, GoodsReceiptItem, PurchaseOrder, PurchaseOrderItem
from app.modules.procurement.requisition_progress import load_progress
from app.modules.procurement.service import ProcurementService
from tests._pg import transactional_session

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def session():
    async with transactional_session(disable_fks=True) as s:
        yield s


async def _order_with_receipts(
    session, receipts: list[tuple[str, str]], *, requisition_item_id: uuid.UUID | None = None
) -> tuple[PurchaseOrder, PurchaseOrderItem]:
    po = PurchaseOrder(
        project_id=uuid.uuid4(),
        vendor_contact_id=str(uuid.uuid4()),
        po_number=f"PO-{uuid.uuid4().hex[:8].upper()}",
        currency_code="EUR",
        amount_subtotal="8000.00",
        amount_total="8000.00",
        status="partially_received",
    )
    session.add(po)
    await session.flush()
    line = PurchaseOrderItem(
        po_id=po.id,
        description="Rebar",
        quantity="100",
        unit="t",
        unit_rate="80",
        amount="8000",
        sort_order=0,
        requisition_item_id=requisition_item_id,
    )
    session.add(line)
    await session.flush()
    for received, rejected in receipts:
        gr = GoodsReceipt(po_id=po.id, receipt_date="2026-10-16", status="confirmed")
        session.add(gr)
        await session.flush()
        session.add(
            GoodsReceiptItem(
                receipt_id=gr.id,
                po_item_id=line.id,
                quantity_ordered="100",
                quantity_received=received,
                quantity_rejected=rejected,
            )
        )
    await session.flush()
    return po, line


async def test_requisition_line_progress_counts_only_accepted_goods(session) -> None:
    req_item = SimpleNamespace(id=uuid.uuid4(), quantity_requested="100", unit="t")
    await _order_with_receipts(session, [("100", "30")], requisition_item_id=req_item.id)

    progress = await load_progress(session, [req_item])

    assert progress[req_item.id].ordered == Decimal("100")
    assert progress[req_item.id].received == Decimal("70")


async def test_supplier_who_replaces_rejected_goods_delivered_in_full(session) -> None:
    # 100 ordered; 20 of the first 100 rejected and replaced: 100 accepted, no variance.
    po, _ = await _order_with_receipts(session, [("100", "20"), ("20", "0")])

    card = await ProcurementService(session).get_supplier_scorecard(po.vendor_contact_id, project_id=po.project_id)

    assert card["qty_variance_pct"] == pytest.approx(0.0)


async def test_a_receipt_with_rejected_goods_is_not_in_full(session) -> None:
    po, _ = await _order_with_receipts(session, [("100", "20")])

    perf = await ProcurementService(session).get_delivery_performance(po.project_id)

    assert perf.overall.total_receipts == 1
    assert perf.overall.in_full_count == 0
