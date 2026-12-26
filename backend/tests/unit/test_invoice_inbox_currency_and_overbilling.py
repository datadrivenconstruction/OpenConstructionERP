# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
"""Inbox currency read from the document, a 4xx instead of a 500 for unusable fields, and order overbilling.

No database: the services run against fakes.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException

from app.modules.finance import invoice_capture_logic as logic
from app.modules.finance.invoice_capture_service import InvoiceCaptureService
from app.modules.procurement.service import ProcurementService
from app.modules.procurement.validators import check_invoice_within_order


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Invoice 12\nTotal due: 124.59 USD", "USD"),
        ("Rechnung\nGesamt 99,00 €", "EUR"),
        ("Total £40.00", "GBP"),
        ("Total $40.00", None),
        ("Paid 10 EUR, balance 5 USD", None),
        ("TOTAL DUE 40.00", None),
    ],
)
def test_document_currency_is_read_only_when_unambiguous(text: str, expected: str | None) -> None:
    assert logic.detect_currency(text) == expected
    fields, _conf = logic.extract_fields_from_text(text)
    assert fields.get("currency_code") == expected


@pytest.mark.asyncio
async def test_an_unusable_field_at_approval_is_a_coded_422_not_a_500() -> None:
    service = InvoiceCaptureService.__new__(InvoiceCaptureService)
    service.session = SimpleNamespace()
    service.finance = SimpleNamespace()

    async def _no_document(*_a: Any, **_k: Any) -> list:
        return []

    service._register_document = _no_document  # type: ignore[method-assign]
    row = SimpleNamespace(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        booking_project_id=None,
        supplier_contact_id=None,
        supplier_name="Acme",
        invoice_number="INV-1",
        invoice_date="not-a-date",
        due_date=None,
        currency_code="USD",
        amount_net=Decimal("10"),
        booking_expense_account="5000",
        amount_tax=Decimal("0"),
        amount_gross=Decimal("10"),
        category=None,
        purchase_order_id=None,
        line_items=[],
        booking_cost_code=None,
    )
    with pytest.raises(HTTPException) as err:
        await service._create_linked_invoice(row, None, [], "AP-1")
    assert err.value.status_code == 422
    assert err.value.detail["code"] == "invoice_capture_capture_fields_invalid"
    assert err.value.detail["params"]["fields"] == ["invoice_date"]


@pytest.mark.asyncio
async def test_draft_and_blank_currency_invoices_count_towards_the_order(monkeypatch) -> None:
    po_id = uuid.uuid4()
    po = SimpleNamespace(
        id=po_id,
        project_id=uuid.uuid4(),
        po_number="PO-7",
        currency_code="USD",
        amount_subtotal="144.00",
        invoice_tolerance_pct=None,
        invoice_tolerance_abs=None,
        items=[],
        goods_receipts=[],
    )
    earlier = [
        SimpleNamespace(id=uuid.uuid4(), status="draft", currency_code="USD", amount_subtotal="21.20", line_items=[]),
        SimpleNamespace(id=uuid.uuid4(), status="pending", currency_code="", amount_subtotal="10.00", line_items=[]),
        SimpleNamespace(id=uuid.uuid4(), status="cancelled", currency_code="USD", amount_subtotal="99", line_items=[]),
    ]

    async def _linked(*_a: Any) -> list:
        return earlier

    async def _get_po(_id: Any) -> Any:
        return po

    async def _no_commitment(*_a: Any, **_k: Any) -> None:
        return None

    import app.modules.finance.commitment as commitment

    monkeypatch.setattr(commitment, "load_commitment", _no_commitment)
    service = ProcurementService.__new__(ProcurementService)
    service.session = SimpleNamespace()
    service.po_repo = SimpleNamespace(linked_payable_invoices=_linked)
    service.get_po = _get_po  # type: ignore[method-assign]
    payload = await service.invoice_match_payload(po_id, invoice_net="124.59", lines=[])
    assert Decimal(payload["invoiced_before_net"]) == Decimal("31.20")
    assert check_invoice_within_order(payload), "145.79+ invoiced against a 144.00 order must warn"
