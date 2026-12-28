# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""An outgoing invoice can charge several named sales taxes, each on the subtotal and rounded alone.

Worked example: 8,425.28 with GST 5 % and QST 9.975 % is 421.26 + 840.42 = 1,261.68, total 9,686.96.
One combined rate of 14.975 % would be 1,261.69, which is why the parts are never added up first.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from types import SimpleNamespace

import pytest
import pytest_asyncio
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.finance.invoice_taxes import charge_invoice, einvoice_block, tax_rows
from app.modules.finance.schemas import InvoiceCreate, InvoiceLineItemCreate, InvoiceUpdate
from app.modules.finance.service import FinanceService, reapply_vat_rate_to_draft_invoices
from tests._pg import transactional_session

GST_QST = [{"code": "GST", "label": "GST", "rate": "5"}, {"code": "QST_QC", "label": "QST", "rate": "9.975"}]


@pytest_asyncio.fixture
async def session() -> AsyncSession:
    async with transactional_session() as sess:
        yield sess


async def _project(session: AsyncSession, **extra: object) -> uuid.UUID:
    from app.modules.projects.models import Project
    from app.modules.users.models import User

    owner = User(
        id=uuid.uuid4(),
        email=f"taxes-{uuid.uuid4().hex[:10]}@example.com",
        hashed_password="x",
        full_name="Owner",
        role="admin",
    )
    session.add(owner)
    await session.flush()
    project = Project(id=uuid.uuid4(), name="Taxes", owner_id=owner.id, currency="CAD", fx_rates=[], **extra)
    session.add(project)
    await session.flush()
    return project.id


def _invoice(project_id: uuid.UUID, **extra: object) -> InvoiceCreate:
    return InvoiceCreate(
        **{
            "project_id": project_id,
            "invoice_direction": "receivable",
            "invoice_date": "2026-12-01",
            "currency_code": "CAD",
            "amount_subtotal": "8425.28",
            "tax_components": GST_QST,
            "line_items": [
                InvoiceLineItemCreate(
                    description="Works", quantity="1", unit_rate="8425.28", amount="8425.28", vat_rate="14.975"
                )
            ],
            **extra,
        }
    )


def test_each_tax_is_rounded_on_its_own() -> None:
    rows, total = charge_invoice(GST_QST, subtotal=Decimal("8425.28"), currency="CAD")
    assert [r["tax"] for r in rows] == ["421.26", "840.42"]
    assert total == Decimal("1261.68")


def test_one_tax_is_not_a_list_of_taxes() -> None:
    with pytest.raises(ValidationError):
        InvoiceUpdate(tax_components=GST_QST[:1])


def test_two_taxes_need_two_names() -> None:
    with pytest.raises(ValidationError):
        InvoiceUpdate(tax_components=[GST_QST[0], {**GST_QST[1], "label": "GST"}])


def test_an_ordinary_invoice_has_no_tax_rows_and_may_become_an_einvoice() -> None:
    plain = SimpleNamespace(tax_components=[])
    assert tax_rows(plain) == []
    assert einvoice_block(plain) is None
    assert "GST + QST" in (einvoice_block(SimpleNamespace(tax_components=GST_QST)) or "")


@pytest.mark.asyncio
async def test_a_new_invoice_stores_the_taxes_and_adds_up(session: AsyncSession) -> None:
    invoice = await FinanceService(session).create_invoice(_invoice(await _project(session)))
    assert Decimal(str(invoice.tax_amount)) == Decimal("1261.68")
    assert Decimal(str(invoice.amount_total)) == Decimal("9686.96")
    assert [(r[0], r[1], r[2]) for r in tax_rows(invoice)] == [
        ("GST", "5", Decimal("421.26")),
        ("QST", "9.975", Decimal("840.42")),
    ]
    fresh = await FinanceService(session).get_invoice(invoice.id)
    assert [line.vat_rate for line in fresh.line_items] == [None]


@pytest.mark.asyncio
async def test_a_tax_figure_that_is_not_the_sum_is_refused(session: AsyncSession) -> None:
    with pytest.raises(HTTPException) as refused:
        await FinanceService(session).create_invoice(_invoice(await _project(session), tax_amount="1261.69"))
    assert refused.value.status_code == 400


@pytest.mark.asyncio
async def test_a_supplier_invoice_cannot_list_taxes(session: AsyncSession) -> None:
    with pytest.raises(HTTPException) as refused:
        await FinanceService(session).create_invoice(_invoice(await _project(session), invoice_direction="payable"))
    assert refused.value.status_code == 422


@pytest.mark.asyncio
async def test_a_new_subtotal_recomputes_every_tax(session: AsyncSession) -> None:
    service = FinanceService(session)
    invoice = await service.create_invoice(_invoice(await _project(session)))
    changed = await service.update_invoice(invoice.id, InvoiceUpdate(amount_subtotal="100.00"))
    assert [r[2] for r in tax_rows(changed)] == [Decimal("5.00"), Decimal("9.98")]
    assert Decimal(str(changed.tax_amount)) == Decimal("14.98")
    assert Decimal(str(changed.amount_total)) == Decimal("114.98")


@pytest.mark.asyncio
async def test_taxes_chosen_later_replace_the_line_vat_and_can_be_dropped(session: AsyncSession) -> None:
    service = FinanceService(session)
    invoice = await service.create_invoice(
        _invoice(await _project(session), tax_components=[], tax_amount="1261.69", amount_total="9686.97")
    )
    assert invoice.tax_components == []
    assert Decimal(str(invoice.amount_total)) == Decimal("9686.97")
    changed = await service.update_invoice(invoice.id, InvoiceUpdate(tax_components=GST_QST))
    assert Decimal(str(changed.amount_total)) == Decimal("9686.96")
    assert [line.vat_rate for line in changed.line_items] == [None]
    with pytest.raises(HTTPException) as refused:
        await service.update_invoice(invoice.id, InvoiceUpdate(tax_components=[]))
    assert refused.value.status_code == 422
    back = await service.update_invoice(invoice.id, InvoiceUpdate(tax_components=[], tax_amount="1261.69"))
    assert back.tax_components == []
    assert Decimal(str(back.amount_total)) == Decimal("9686.97")


@pytest.mark.asyncio
async def test_the_project_rate_does_not_overwrite_named_taxes(session: AsyncSession) -> None:
    service = FinanceService(session)
    project_id = await _project(session)
    invoice = await service.create_invoice(_invoice(project_id))
    await reapply_vat_rate_to_draft_invoices(session, project_id, Decimal("20"), None)
    fresh = await service.get_invoice(invoice.id)
    assert Decimal(str(fresh.tax_amount)) == Decimal("1261.68")


@pytest.mark.asyncio
async def test_an_approved_invoice_keeps_its_taxes(session: AsyncSession) -> None:
    service = FinanceService(session)
    invoice = await service.create_invoice(_invoice(await _project(session)))
    invoice.status = "approved"
    await session.flush()
    with pytest.raises(HTTPException) as refused:
        await service.update_invoice(
            invoice.id, InvoiceUpdate(tax_components=[GST_QST[0], {**GST_QST[1], "rate": "10"}])
        )
    assert refused.value.status_code == 409


@pytest.mark.asyncio
async def test_the_printed_invoice_names_each_tax(session: AsyncSession) -> None:
    from app.modules.finance.layouts import invoice_layout_context, load_invoice

    invoice = await FinanceService(session).create_invoice(_invoice(await _project(session)))
    ctx = await invoice_layout_context(session, await load_invoice(session, invoice.id), "en")
    rows = ctx.breakdowns["doc.total_vat"]
    assert [label for label, _ in rows] == ["GST 5 %", "QST 9.975 %"]
    assert "421.26" in rows[0][1]
    assert "840.42" in rows[1][1]


@pytest.mark.asyncio
async def test_the_printed_invoice_carries_the_registration_number_of_each_tax(
    session: AsyncSession, tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core.company_profile import write_company_profile
    from app.modules.finance.layouts import invoice_layout_context, load_invoice

    monkeypatch.setenv("OE_DATA_DIR", str(tmp_path))
    write_company_profile({"legal_name": "Builder", "tax_registrations": "GST 111\nQST: 222"})
    invoice = await FinanceService(session).create_invoice(_invoice(await _project(session)))
    ctx = await invoice_layout_context(session, await load_invoice(session, invoice.id), "en")
    assert [label for label, _ in ctx.breakdowns["doc.total_vat"]] == ["GST 5 % (111)", "QST 9.975 % (222)"]
