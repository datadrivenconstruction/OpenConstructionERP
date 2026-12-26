# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""One received document booked over several projects, cost types and ledger accounts.

Worked example, a monthly card bill of 300.00 net plus 30.01 tax:

    project A   120.00 material (5020) and 30.00 equipment (5040)   150.00
    project B   160.00 subcontractor (5030) less a 10.00 refund     150.00

Tax follows the net, 15.00 and 15.01, so the payables are 165.00 and 165.01:
rounded on its own each half would be 15.01, one cent more than was charged.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.finance import invoice_capture_logic as logic
from app.modules.finance.invoice_capture_models import CapturedInvoice
from app.modules.finance.invoice_capture_schemas import BookingInput, CaptureUpdate
from app.modules.finance.invoice_capture_service import InvoiceCaptureService
from app.modules.finance.models import Invoice, LedgerEntry
from app.modules.finance.schemas import InvoiceCreate, InvoiceLineItemCreate
from app.modules.finance.service import FinanceService
from tests._pg import transactional_session
from tests.modules.finance.test_invoice_commitment_chain import VENDOR, _order, _project

A, B = str(uuid.uuid4()), str(uuid.uuid4())
CENT = Decimal("0.01")


def _line(amount: str, project: str | None = None, **over: str) -> dict:
    return {
        "description": "Item",
        "quantity": "1",
        "unit_rate": amount,
        "amount": amount,
        "project_id": project,
        **over,
    }


# ── the arithmetic ───────────────────────────────────────────────────────────


def test_tax_follows_the_net_and_the_parts_add_up() -> None:
    lines = [_line("120.00", A), _line("30.00", A), _line("160.00", B), _line("-10.00", B)]
    shares = logic.project_shares(lines, default_project=A, net=Decimal("300.00"), tax=Decimal("30.01"))
    assert [(s.project_id, s.net, s.tax) for s in shares] == [
        (A, Decimal("150.00"), Decimal("15.00")),
        (B, Decimal("150.00"), Decimal("15.01")),
    ]
    assert logic.allocate(Decimal("10"), [Decimal("1")] * 3, CENT) == [
        Decimal("3.34"),
        Decimal("3.33"),
        Decimal("3.33"),
    ]
    assert logic.allocate(Decimal("100"), [Decimal("1"), Decimal("2")], Decimal("1")) == [Decimal("33"), Decimal("67")]


def test_a_split_one_cent_short_is_refused() -> None:
    lines = [_line("100.00", A), _line("199.99", B)]
    [finding] = logic.split_findings(lines, default_project=A, net=Decimal("300.00"))
    assert (finding.code, finding.is_error, finding.params["difference"]) == ("split_sum", True, "0.01")
    lines[1]["amount"] = "200.00"
    assert logic.split_findings(lines, default_project=A, net=Decimal("300.00")) == []


def test_lines_nobody_coded_are_not_a_split() -> None:
    read = [{"description": "Read by OCR", "amount": "12.00"}]
    assert logic.split_findings(read, default_project=A, net=Decimal("300.00")) == []


def test_a_project_that_owes_nothing_is_refused() -> None:
    lines = [_line("310.00", A), _line("-10.00", B)]
    [finding] = logic.split_findings(lines, default_project=A, net=Decimal("300.00"))
    assert finding.code == "split_share_not_positive"


def test_the_journal_has_one_line_per_account_and_balances() -> None:
    lines = logic.build_journal_lines(
        net=Decimal("150"),
        tax=Decimal("15.01"),
        expense_account="5000",
        payable_account="2000",
        tax_account=None,
        description="x",
        by_account=[("5020", Decimal("100")), ("5040", Decimal("60")), ("5040", Decimal("-10"))],
    )
    assert [ln["account_code"] for ln in lines] == ["5020", "5040", "2000"]
    assert sum(Decimal(ln["debit"]) for ln in lines) == Decimal("165.01")
    assert sum(Decimal(ln["credit"]) for ln in lines) == Decimal("165.01")


# ── the booking, on PostgreSQL ───────────────────────────────────────────────


@pytest_asyncio.fixture
async def session() -> AsyncSession:
    async with transactional_session() as sess:
        yield sess


async def _bill(session: AsyncSession, project_id: uuid.UUID, **over: object) -> CapturedInvoice:
    fields: dict[str, object] = {
        "supplier_name": "Card issuer",
        "supplier_contact_id": VENDOR,
        "invoice_number": "2026-11",
        "invoice_date": "2026-11-30",
        "currency_code": "USD",
        "amount_net": Decimal("300.00"),
        "amount_tax": Decimal("30.01"),
        "amount_gross": Decimal("330.01"),
        **over,
    }
    row = CapturedInvoice(
        project_id=project_id,
        doc_kind="invoice",
        direction="payable",
        status="captured",
        original_filename="",
        file_size=0,
        extraction_engine="manual",
        metadata_={"currency": {"source": "document"}},
        **fields,
    )
    session.add(row)
    await session.flush()
    return row


async def _actor(session: AsyncSession, project_id: uuid.UUID) -> str:
    from app.modules.projects.models import Project

    return str((await session.get(Project, project_id)).owner_id)


BOOKING = BookingInput(expense_account="5000", payable_account="2000", tax_account="2300")


async def test_a_card_bill_becomes_one_payable_and_one_journal_per_project(session: AsyncSession) -> None:
    here, there = await _project(session), await _project(session)
    actor = await _actor(session, here)
    service = InvoiceCaptureService(session)
    bill = await _bill(session, here)
    await service.update(
        bill.id,
        CaptureUpdate(
            line_items=[
                _line("120.00", None, cost_type="material", ledger_account_code="5020"),
                _line("30.00", str(here), cost_type="equipment", ledger_account_code="5040"),
                _line("160.00", str(there), cost_type="subcontract", ledger_account_code="5030"),
                _line("-10.00", str(there), cost_type="other"),
            ]
        ),
        actor,
    )
    findings = await service.build_validation(bill)
    assert [f.params["line"] for f in findings if f.code == "line_without_account"] == [4]
    await service.code(bill.id, BOOKING, actor)
    await service.approve(bill.id, actor)

    refs = {r["project_id"]: r["invoice_id"] for r in bill.metadata_["split_invoices"]}
    assert set(refs) == {str(here), str(there)}
    finance = FinanceService(session)
    mine = await finance.get_invoice(uuid.UUID(refs[str(here)]))
    theirs = await finance.get_invoice(uuid.UUID(refs[str(there)]))
    assert bill.posted_invoice_id == mine.id
    assert [(li.amount, li.cost_type, li.ledger_account_code) for li in mine.line_items] == [
        (Decimal("120.00"), "material", "5020"),
        (Decimal("30.00"), "equipment", "5040"),
    ]
    # "subcontract" is stored under the one spelling cost control uses; no account means the header's.
    assert [(li.amount, li.cost_type, li.ledger_account_code) for li in theirs.line_items] == [
        (Decimal("160.00"), "subcontractor", "5030"),
        (Decimal("-10.00"), "other", "5000"),
    ]
    assert (mine.amount_subtotal, theirs.amount_subtotal) == (Decimal("150.00"), Decimal("150.00"))
    assert mine.amount_total + theirs.amount_total == Decimal("330.01")
    assert mine.invoice_number == theirs.invoice_number == "2026-11"

    await service.post(bill.id, actor)
    rows = (await session.execute(select(LedgerEntry).where(LedgerEntry.source_id == str(bill.id)))).scalars().all()
    for project, invoice in ((here, mine), (there, theirs)):
        own = [r for r in rows if r.project_id == project]
        assert sum(Decimal(r.debit_amount) for r in own) == sum(Decimal(r.credit_amount) for r in own)
        assert sum(Decimal(r.credit_amount) for r in own if r.account_code == "2000") == invoice.amount_total
    assert {r.account_code for r in rows if r.project_id == here} == {"5020", "5040", "2300", "2000"}
    assert {r.account_code for r in rows if r.project_id == there} == {"5030", "5000", "2300", "2000"}

    # Each project's actuals hold its own lines, once, even when posting is repeated or the payable is paid.
    from app.modules.costmodel.models import BudgetLine

    await service.post(bill.id, actor)
    budget = (await session.execute(select(BudgetLine).where(BudgetLine.project_id.in_([here, there])))).scalars().all()
    actuals = {
        (b.project_id, b.category): Decimal(str(b.actual_amount)) for b in budget if Decimal(str(b.actual_amount))
    }
    assert actuals == {
        (here, "material"): Decimal("120.00"),
        (here, "equipment"): Decimal("30.00"),
        (there, "subcontractor"): Decimal("160.00"),
        (there, "other"): Decimal("-10.00"),
    }
    assert (await service.verify_archive(bill.id))["booking_intact"] is True
    bill.line_items = [{**li, "project_id": str(here)} for li in bill.line_items]
    assert (await service.verify_archive(bill.id))["booking_intact"] is False


async def test_taking_a_split_back_cancels_every_part_and_it_can_be_approved_again(session: AsyncSession) -> None:
    here, there = await _project(session), await _project(session)
    actor = await _actor(session, here)
    service = InvoiceCaptureService(session)
    bill = await _bill(session, here, line_items=[_line("100.00", str(here)), _line("200.00", str(there))])
    await service.code(bill.id, BOOKING, actor)
    await service.approve(bill.id, actor)
    first = {r["invoice_id"] for r in bill.metadata_["split_invoices"]}
    await service.code(bill.id, BOOKING, actor)
    assert "split_invoices" not in bill.metadata_
    states = (
        await session.execute(select(Invoice.status).where(Invoice.id.in_([uuid.UUID(i) for i in first])))
    ).scalars()
    assert set(states) == {"cancelled"}
    await service.approve(bill.id, actor)
    assert len({r["invoice_id"] for r in bill.metadata_["split_invoices"]} - first) == 2


async def test_only_the_part_of_the_orders_project_bills_the_order(session: AsyncSession) -> None:
    here, there = await _project(session), await _project(session)
    actor = await _actor(session, here)
    po_id = await _order(session, here, "100.00")
    service = InvoiceCaptureService(session)
    bill = await _bill(
        session,
        here,
        purchase_order_id=po_id,
        line_items=[_line("200.00", str(there)), _line("100.00", str(here))],
    )
    await service.code(bill.id, BOOKING, actor)
    # 300.00 would be over the order; its own 100.00 is not.
    _, results = await service._po_summary_and_match(bill)
    assert not [r for r in results if r.get("rule_id", "").endswith("within_order") and not r.get("passed")]
    await service.approve(bill.id, actor, acknowledge_match=True, match_reason="No receipt kept for card purchases")
    finance = FinanceService(session)
    linked = {
        r["project_id"]: (await finance.get_invoice(uuid.UUID(r["invoice_id"]))).purchase_order_id
        for r in bill.metadata_["split_invoices"]
    }
    assert linked == {str(here): po_id, str(there): None}


async def test_an_uneven_split_and_an_unknown_account_stop_the_booking(session: AsyncSession) -> None:
    here = await _project(session)
    actor = await _actor(session, here)
    service = InvoiceCaptureService(session)
    bill = await _bill(session, here, line_items=[_line("299.99", str(here), ledger_account_code="NOPE")])
    with pytest.raises(HTTPException) as refused:
        await service.code(bill.id, BOOKING, actor)
    assert {f["code"] for f in refused.value.detail["findings"] if f["severity"] == "error"} == {
        "split_sum",
        "account_not_in_project",
    }


async def test_a_line_cannot_be_booked_to_a_project_the_user_cannot_reach(session: AsyncSession) -> None:
    # The finance router mounts the inbox router, so it has to be imported first.
    import app.modules.finance.router  # noqa: F401
    from app.modules.finance.invoice_capture_router import _require_booking_access
    from app.modules.users.models import User

    here = await _project(session)
    outsider = User(
        id=uuid.uuid4(),
        email=f"o-{uuid.uuid4().hex[:8]}@example.test",
        hashed_password="x",
        full_name="O",
        role="editor",
    )
    session.add(outsider)
    await session.flush()
    with pytest.raises(HTTPException) as denied:
        await _require_booking_access(session, str(outsider.id), [_line("1.00", str(here))])
    assert denied.value.status_code == 404
    await _require_booking_access(session, await _actor(session, here), [_line("1.00", str(here))])


async def test_a_typed_invoice_line_keeps_its_account_and_refuses_an_unknown_one(session: AsyncSession) -> None:
    here = await _project(session)
    finance = FinanceService(session)

    def _draft(account: str, number: str) -> InvoiceCreate:
        return InvoiceCreate(
            project_id=here,
            invoice_direction="payable",
            invoice_number=number,
            invoice_date="2026-11-02",
            currency_code="USD",
            amount_subtotal="10.00",
            line_items=[
                InvoiceLineItemCreate(
                    description="Pipe",
                    unit_rate="10.00",
                    amount="10.00",
                    ledger_account_code=account,
                    cost_type="Material",
                )
            ],
        )

    saved = await finance.create_invoice(_draft("5020", "L-1"))
    assert [(li.ledger_account_code, li.cost_type) for li in saved.line_items] == [("5020", "material")]
    with pytest.raises(HTTPException) as refused:
        await finance.create_invoice(_draft("99999", "L-2"))
    assert refused.value.status_code == 422
