# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Quantity rejected at goods receipt is neither received nor payable.

``quantity_received`` on a receipt line is what arrived on site; the rejected
part of it goes back to the supplier. The 3-way match, the PO roll-up, the
value booked as actual cost and the over-receipt cap all count only what was
accepted, the same way the stock posting already does.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from types import SimpleNamespace

import pytest
import pytest_asyncio

from app.modules.procurement import service as procurement_service
from app.modules.procurement.schemas import GRCreate, GRItemCreate, POItemCreate
from app.modules.procurement.service import ProcurementService, _validate_3way_match
from tests._pg import transactional_session
from tests.unit.test_procurement_data_integrity import _make_service, _po_data


def _po(received: str, rejected: str) -> SimpleNamespace:
    po_item_id = uuid.uuid4()
    po_item = SimpleNamespace(id=po_item_id, description="Rebar", quantity="100")
    gr_item = SimpleNamespace(po_item_id=po_item_id, quantity_received=received, quantity_rejected=rejected)
    gr = SimpleNamespace(status="confirmed", items=[gr_item])
    return SimpleNamespace(items=[po_item], goods_receipts=[gr])


def test_invoice_cannot_bill_the_rejected_quantity() -> None:
    po = _po("100", "10")
    lines = [{"ordinal": 0, "po_item_id": po.items[0].id, "quantity": "100", "description": "Rebar"}]
    violations = _validate_3way_match(po, lines)
    assert [v["reason"] for v in violations] == ["qty_exceeds_received"]
    assert violations[0]["received_qty"] == "90"


def test_invoice_for_the_accepted_quantity_matches() -> None:
    po = _po("100", "10")
    lines = [{"ordinal": 0, "po_item_id": po.items[0].id, "quantity": "90", "description": "Rebar"}]
    assert _validate_3way_match(po, lines) == []


def test_a_line_with_rejected_goods_is_not_fully_received() -> None:
    assert ProcurementService._check_po_fully_received(_po("100", "10")) is False


async def _issued_po_with_line(svc: ProcurementService) -> tuple[uuid.UUID, uuid.UUID]:
    po = await svc.create_po(
        _po_data(items=[POItemCreate(description="Rebar", quantity="100", unit_rate="2")]),
    )
    svc.po_repo.rows[po.id].status = "issued"
    return po.id, next(iter(svc.po_item_repo.rows.values())).id


@pytest.mark.asyncio
async def test_confirmed_receipt_books_only_the_accepted_value(monkeypatch) -> None:
    published: list[tuple[str, dict]] = []

    async def _capture(name: str, data: dict, source_module: str = "oe_procurement") -> None:
        published.append((name, data))

    monkeypatch.setattr(procurement_service, "_safe_publish", _capture)
    svc = _make_service()
    po_id, line_id = await _issued_po_with_line(svc)
    gr = await svc.create_goods_receipt(
        GRCreate(
            po_id=po_id,
            receipt_date="2026-04-10",
            items=[GRItemCreate(po_item_id=line_id, quantity_received="100", quantity_rejected="10")],
        ),
    )
    svc.gr_repo.rows[gr.id].items = list(svc.gr_item_repo.rows.values())
    await svc.confirm_goods_receipt(gr.id)

    amounts = [Decimal(d["amount"]) for n, d in published if n == "procurement.gr.confirmed"]
    assert amounts == [Decimal("180")]


# ── On the database: the replacement fits under the cap, then the order completes ──


@pytest_asyncio.fixture
async def session():
    async with transactional_session(disable_fks=True) as s:
        yield s


async def _order(session) -> tuple[uuid.UUID, uuid.UUID]:
    from app.modules.procurement.models import PurchaseOrder, PurchaseOrderItem

    tag = uuid.uuid4().hex[:8]
    po = PurchaseOrder(
        project_id=uuid.uuid4(),
        vendor_contact_id=str(uuid.uuid4()),
        po_number=f"PO-{tag.upper()}",
        currency_code="EUR",
        amount_subtotal="8000.00",
        amount_total="8000.00",
        status="issued",
    )
    session.add(po)
    await session.flush()
    line = PurchaseOrderItem(
        po_id=po.id, description="Rebar", quantity="10", unit="t", unit_rate="800", amount="8000", sort_order=0
    )
    session.add(line)
    await session.flush()
    return po.id, line.id


async def _receive(session, po_id: uuid.UUID, line_id: uuid.UUID, received: str, rejected: str = "0") -> None:
    svc = ProcurementService(session)
    gr = await svc.create_goods_receipt(
        GRCreate(
            po_id=po_id,
            receipt_date="2026-10-16",
            items=[GRItemCreate(po_item_id=line_id, quantity_received=received, quantity_rejected=rejected)],
        ),
    )
    await svc.confirm_goods_receipt(gr.id)


@pytest.mark.asyncio
async def test_rejected_goods_are_replaced_and_then_the_order_completes(session, monkeypatch) -> None:
    from app.modules.procurement.models import PurchaseOrder

    published: list[tuple[str, dict]] = []

    async def _capture(name: str, data: dict, source_module: str = "oe_procurement") -> None:
        published.append((name, data))

    monkeypatch.setattr(procurement_service, "_safe_publish", _capture)
    po_id, line_id = await _order(session)
    await _receive(session, po_id, line_id, "10", "2")

    assert (await session.get(PurchaseOrder, po_id)).status == "partially_received"
    match = await ProcurementService(session).get_match_status(po_id)
    assert match["lines"][0]["received_qty"] == "8"

    await _receive(session, po_id, line_id, "2")

    session.expire_all()
    assert (await session.get(PurchaseOrder, po_id)).status == "completed"
    match = await ProcurementService(session).get_match_status(po_id)
    assert match["lines"][0]["received_qty"] == "10"
    amounts = [Decimal(d["amount"]) for n, d in published if n == "procurement.gr.confirmed"]
    assert amounts == [Decimal("6400"), Decimal("1600")]
