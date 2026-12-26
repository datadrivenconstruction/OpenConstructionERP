# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The invoices of an order, what they leave open on it, and approving above it with a reason.

Worked example. An order for 144.00 has 21.20 booked, so 122.80 is open. A new
invoice of 124.59 brings it to 145.79, which is 1.79 above the order. It is
refused until an approver says why; the reason stays on the invoice.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.finance.commitment import load_commitment
from app.modules.finance.po_link import is_credit_note, signed_net
from app.modules.finance.schemas import InvoiceUpdate
from app.modules.finance.service import COMMITMENT_OVERRIDE_KEY, FinanceService
from app.modules.procurement.service import ProcurementService
from tests._pg import transactional_session
from tests.modules.finance.test_invoice_commitment_chain import _invoice, _order, _project

CREDIT = {"einvoice": {"type_code": "381"}}


def test_a_credit_note_gives_back_and_anything_else_adds() -> None:
    assert is_credit_note(CREDIT)
    assert is_credit_note({"credit_note": True})
    assert not is_credit_note({"einvoice": {"type_code": "380"}})
    assert not is_credit_note(None)
    assert signed_net("20.00", CREDIT) == Decimal("-20.00")
    assert signed_net("20.00", {}) == Decimal("20.00")
    assert signed_net("not a number", {}) == Decimal("0")


@pytest_asyncio.fixture
async def session() -> AsyncSession:
    async with transactional_session() as sess:
        yield sess


async def _figures(session: AsyncSession, po_id: uuid.UUID) -> dict:
    service = ProcurementService(session)
    return await service.order_invoices(await service.get_po(po_id))


async def test_going_over_the_order_needs_a_reason_that_stays_on_the_invoice(session: AsyncSession) -> None:
    project_id = await _project(session)
    po_id = await _order(session, project_id, "144.00")
    finance = FinanceService(session)
    actor = str(uuid.uuid4())
    await finance.approve_invoice(await _invoice(finance, project_id, "21.20", purchase_order_id=po_id), actor_id=actor)
    before = await _figures(session, po_id)
    assert (before["invoiced_net"], before["remaining_net"]) == ("21.20", "122.80")

    # A caller cannot smuggle the approver's record in with the invoice.
    second = await _invoice(
        finance,
        project_id,
        "124.59",
        purchase_order_id=po_id,
        metadata={COMMITMENT_OVERRIDE_KEY: {"commitment_id": str(po_id), "invoice_net": "999"}},
    )
    for reason in (None, "   "):
        with pytest.raises(HTTPException) as refused:
            await finance.approve_invoice(second, actor_id=actor, override_reason=reason)
        assert refused.value.status_code == 422
        assert refused.value.detail["override_allowed"] is True
        assert "1.79" in refused.value.detail["message"]

    approved = await finance.approve_invoice(second, actor_id=actor, override_reason="Freight agreed on site")
    stored = approved.metadata_[COMMITMENT_OVERRIDE_KEY]
    assert approved.status == "approved"
    assert (stored["reason"], stored["over_by_net"], stored["by"]) == ("Freight agreed on site", "1.79", actor)

    after = await _figures(session, po_id)
    assert (after["invoiced_net"], after["remaining_net"], after["over_by_net"]) == ("145.79", "-1.79", "1.79")
    assert [i["override_reason"] for i in after["items"] if i["id"] == second] == ["Freight agreed on site"]

    # A later patch of the metadata neither removes nor rewrites the record.
    patched = await finance.update_invoice(second, InvoiceUpdate(metadata={"note": "x"}), actor_id=actor)
    assert patched.metadata_ == {"note": "x", COMMITMENT_OVERRIDE_KEY: stored}


async def test_a_reason_does_not_pass_the_other_rules(session: AsyncSession) -> None:
    project_id = await _project(session)
    po_id = await _order(session, project_id, "100.00")
    finance = FinanceService(session)
    foreign = await _invoice(finance, project_id, "10.00", currency="EUR", purchase_order_id=po_id)
    with pytest.raises(HTTPException) as refused:
        await finance.approve_invoice(foreign, actor_id=None, override_reason="please")
    assert refused.value.detail["override_allowed"] is False


async def test_credit_notes_cancelled_and_foreign_invoices_are_told_apart(session: AsyncSession) -> None:
    project_id = await _project(session)
    po_id = await _order(session, project_id, "100.00")
    finance = FinanceService(session)
    actor = str(uuid.uuid4())

    async def _booked(net: str, **kw: object) -> uuid.UUID:
        invoice_id = await _invoice(finance, project_id, net, purchase_order_id=po_id, **kw)
        await finance.update_invoice(invoice_id, InvoiceUpdate(status="pending"), actor_id=actor)
        return invoice_id

    await _booked("80.00", number="A-1")
    await _booked("20.00", number="A-2", metadata=CREDIT)
    await _booked("50.00", number="A-3", currency="EUR")
    cancelled = await _booked("70.00", number="A-4")
    await finance.update_invoice(cancelled, InvoiceUpdate(status="cancelled"), actor_id=actor)
    await _invoice(finance, project_id, "5.00", number="A-5", purchase_order_id=po_id)

    figures = await _figures(session, po_id)
    # 80.00 less the 20.00 credit; the euro invoice, the cancelled one and the draft stay out.
    assert (figures["invoiced_net"], figures["remaining_net"]) == ("60.00", "40.00")
    assert figures["other_currencies"] == [{"currency_code": "EUR", "net": "50.00", "count": 1}]
    rows = {i["invoice_number"]: i for i in figures["items"]}
    assert {n: r["not_counted_reason"] for n, r in rows.items()} == {
        "A-1": None,
        "A-2": None,
        "A-3": "other_currency",
        "A-4": "cancelled",
        "A-5": "draft",
    }
    assert rows["A-2"]["net"] == "-20.00"
    assert rows["A-2"]["is_credit_note"] is True

    # The list column, the approval rule and the order's own list read one figure.
    service = ProcurementService(session)
    po = await service.get_po(po_id)
    assert await service.po_repo.invoiced_net_by_po(project_id, [po]) == {po_id: (Decimal("60.00"), 2)}
    commitment = await load_commitment(session, purchase_order_id=po_id)
    assert commitment is not None
    assert commitment.remaining == Decimal("40.00")


async def test_a_withdrawn_supplier_invoice_frees_its_number(session: AsyncSession) -> None:
    project_id = await _project(session)
    finance = FinanceService(session)
    first = await _invoice(finance, project_id, "10.00", number="S-77")
    with pytest.raises(HTTPException) as taken:
        await _invoice(finance, project_id, "10.00", number="S-77")
    assert taken.value.status_code == 409
    await finance.update_invoice(first, InvoiceUpdate(status="cancelled"), actor_id=None)
    assert await _invoice(finance, project_id, "10.00", number="S-77") != first
