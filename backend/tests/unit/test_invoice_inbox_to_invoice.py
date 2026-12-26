# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
"""Inbox to Invoices: approval creates the one payable invoice, category, attachments, supplier pick.

No database: the services are driven with fakes, so what is created, cancelled or refused is asserted exactly.
"""

from __future__ import annotations

import io
import uuid
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.core.validation.engine import ValidationContext
from app.modules.finance import invoice_capture_service as svc_mod
from app.modules.finance import router as finance_router
from app.modules.finance.invoice_capture_schemas import CaptureUpdate
from app.modules.finance.invoice_capture_service import InvoiceCaptureService
from app.modules.finance.schemas import INVOICE_CATEGORIES, InvoiceCreate, InvoiceUpdate
from app.modules.finance.service import FinanceService
from app.modules.finance.validators import InvoiceCategoryKnown


class _Session:
    def __init__(self, contact: Any = None, scalar: Any = None) -> None:
        self.contact, self.scalar_value = contact, scalar

    async def get(self, _model: Any, _pk: Any) -> Any:
        return self.contact

    async def scalar(self, _stmt: Any) -> Any:
        return self.scalar_value

    async def execute(self, _stmt: Any) -> Any:
        return SimpleNamespace(all=lambda: [])

    async def flush(self) -> None:
        return None

    def begin_nested(self) -> Any:
        import contextlib

        @contextlib.asynccontextmanager
        async def _savepoint() -> Any:
            yield

        return _savepoint()


class _Finance:
    def __init__(self, existing: Any = None) -> None:
        self.created: list[Any] = []
        self.updates: list[tuple[Any, Any]] = []
        self.existing = existing

    async def create_invoice(
        self, data: Any, user_id: Any = None, *, enforce_line_sum: bool = True, override_reason: Any = None
    ) -> Any:
        self.created.append(data)
        return SimpleNamespace(id=uuid.uuid4(), status="approved", payments=[])

    async def get_invoice(self, invoice_id: Any) -> Any:
        if self.existing is None:
            raise HTTPException(404, "Invoice not found")
        return self.existing

    async def update_invoice(self, invoice_id: Any, data: Any, *, actor_id: Any = None) -> Any:
        self.updates.append((invoice_id, data))


def _service(session: Any, finance: Any) -> InvoiceCaptureService:
    s = InvoiceCaptureService.__new__(InvoiceCaptureService)
    s.session = session
    s.finance = finance
    return s


def _row(**kw: Any) -> SimpleNamespace:
    base = {
        "id": uuid.uuid4(),
        "project_id": uuid.uuid4(),
        "doc_kind": "invoice",
        "status": "coded",
        "invoice_number": "INV-1042",
        "invoice_date": "2026-11-03",
        "due_date": "2026-12-03",
        "currency_code": "USD",
        "booking_cost_code": "03.10",
        "booking_project_id": None,
        "booking_expense_account": "5000",
        "line_items": [],
        "metadata_": {},
        "purchase_order_id": None,
        "posted_invoice_id": None,
        "amount_net": Decimal("1000.00"),
        "amount_tax": Decimal("82.50"),
        "amount_gross": Decimal("1082.50"),
        "supplier_contact_id": "c1",
        "supplier_name": "",
        "supplier_tax_id": None,
        "category": "material",
        "storage_key": None,
        "original_filename": "scan.pdf",
        "mime_type": "application/pdf",
        "approver_id": None,
        "approved_at": None,
    }
    base.update(kw)
    return SimpleNamespace(**base)


def _approving(service: InvoiceCaptureService, row: Any) -> None:
    async def _get(_id: Any) -> Any:
        return row

    async def _validate(*_a: Any, **_k: Any) -> list:
        return []

    async def _log(*_a: Any, **_k: Any) -> None:
        return None

    service.get = _get  # type: ignore[method-assign]
    service._validate = _validate  # type: ignore[method-assign]
    service._log = _log  # type: ignore[method-assign]


@pytest.mark.asyncio
async def test_approval_creates_the_payable_invoice_once_with_category_and_supplier() -> None:
    finance = _Finance()
    row = _row()
    service = _service(_Session(), finance)
    _approving(service, row)
    await service.approve(row.id, str(uuid.uuid4()))
    assert row.status == "approved"
    assert len(finance.created) == 1
    invoice = finance.created[0]
    assert (invoice.category, invoice.contact_id, invoice.status) == ("material", "c1", "approved")
    assert invoice.amount_total == "1082.50"
    assert invoice.metadata["captured_invoice_id"] == str(row.id)
    assert row.posted_invoice_id is not None


@pytest.mark.asyncio
async def test_an_approved_capture_with_an_invoice_does_not_create_a_second_one() -> None:
    finance = _Finance()
    row = _row(posted_invoice_id=uuid.uuid4())
    service = _service(_Session(), finance)
    _approving(service, row)
    await service.approve(row.id, None)
    assert finance.created == []


@pytest.mark.asyncio
async def test_rejecting_an_approved_capture_cancels_its_invoice() -> None:
    linked = SimpleNamespace(id=uuid.uuid4(), status="approved", payments=[])
    finance = _Finance(existing=linked)
    row = _row(status="approved", posted_invoice_id=linked.id)
    service = _service(_Session(), finance)
    _approving(service, row)
    await service.reject(row.id, "wrong project", None)
    assert [(i, d.status) for i, d in finance.updates] == [(linked.id, "cancelled")]
    assert row.posted_invoice_id is None
    assert row.status == "rejected"


@pytest.mark.asyncio
async def test_an_invoice_that_has_moved_on_in_finance_cannot_be_withdrawn() -> None:
    linked = SimpleNamespace(id=uuid.uuid4(), status="paid", payments=[object()])
    finance = _Finance(existing=linked)
    row = _row(status="approved", posted_invoice_id=linked.id)
    service = _service(_Session(), finance)
    _approving(service, row)
    with pytest.raises(HTTPException) as err:
        await service.reject(row.id, "x", None)
    assert err.value.status_code == 409
    assert row.status == "approved"
    assert finance.updates == []


# ── Supplier from Contacts ───────────────────────────────────────────────────

USER = str(uuid.uuid4())


@pytest.fixture
def plain_user(monkeypatch) -> None:
    async def no(*_a) -> bool:
        return False

    monkeypatch.setattr("app.modules.contacts.router._is_admin", no)


@pytest.mark.asyncio
async def test_picking_a_contact_fills_the_blank_name_and_tax_id(plain_user) -> None:
    contact = SimpleNamespace(
        id=uuid.uuid4(), company_name="Lone Star Steel LLC", legal_name=None, vat_number="75-1234567", tenant_id=USER
    )
    row = _row(supplier_contact_id=None)
    await _service(_Session(contact), _Finance())._set_supplier_contact(row, str(contact.id), {}, USER)
    assert (row.supplier_contact_id, row.supplier_name, row.supplier_tax_id) == (
        str(contact.id),
        "Lone Star Steel LLC",
        "75-1234567",
    )


@pytest.mark.asyncio
async def test_a_typed_tax_id_and_name_are_kept_when_a_contact_is_picked(plain_user) -> None:
    contact = SimpleNamespace(
        id=uuid.uuid4(), company_name="Lone Star Steel LLC", legal_name=None, vat_number="75-1234567", tenant_id=USER
    )
    row = _row(supplier_contact_id=None, supplier_name="Lone Star", supplier_tax_id="99-0000000")
    await _service(_Session(contact), _Finance())._set_supplier_contact(
        row, str(contact.id), {"supplier_tax_id": "99-0000000"}, USER
    )
    assert (row.supplier_name, row.supplier_tax_id) == ("Lone Star", "99-0000000")


@pytest.mark.asyncio
async def test_an_unknown_contact_is_refused_and_null_clears_the_pick() -> None:
    service = _service(_Session(None), _Finance())
    with pytest.raises(HTTPException) as err:
        await service._set_supplier_contact(_row(), str(uuid.uuid4()), {}, USER)
    assert err.value.status_code == 422
    row = _row()
    await service._set_supplier_contact(row, None, {}, USER)
    assert row.supplier_contact_id is None


# ── Cost code ────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_a_cost_code_without_a_cost_line_warns() -> None:
    found = await _service(_Session(scalar=None), _Finance())._cost_code_findings("03.10", uuid.uuid4())
    assert [(f.severity, f.code, f.field) for f in found] == [("warning", "cost_code_unknown", "cost_code")]
    assert await _service(_Session(scalar=uuid.uuid4()), _Finance())._cost_code_findings("03.10", uuid.uuid4()) == []
    assert await _service(_Session(), _Finance())._cost_code_findings(None, uuid.uuid4()) == []


# ── Category and attachments ─────────────────────────────────────────────────


def test_category_is_a_neutral_enum_on_every_entry_point() -> None:
    assert INVOICE_CATEGORIES == ("material", "equipment", "subcontractor", "other")
    for name in INVOICE_CATEGORIES:
        assert InvoiceUpdate(category=name).category == name
        assert CaptureUpdate(category=name).category == name
    for bad in ("labour", "Material", ""):
        with pytest.raises(ValidationError):
            InvoiceUpdate(category=bad)
        with pytest.raises(ValidationError):
            CaptureUpdate(category=bad)
    created = InvoiceCreate(project_id=uuid.uuid4(), invoice_direction="payable", category="equipment")
    assert created.category == "equipment"
    assert created.document_ids == []


@pytest.mark.asyncio
async def test_the_category_rule_flags_an_unknown_value() -> None:
    rule = InvoiceCategoryKnown()

    async def run(category: str) -> bool:
        ctx = ValidationContext(data={"record_type": "invoice", "invoice_number": "A", "category": category})
        return (await rule.validate(ctx))[0].passed

    assert await run("subcontractor") is True
    assert await run("") is True
    assert await run("labour") is False


class _DocSession:
    def __init__(self, ids: list[uuid.UUID]) -> None:
        self.ids = ids

    async def execute(self, _stmt: Any) -> Any:
        return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: self.ids))


@pytest.mark.asyncio
async def test_attachments_must_be_documents_of_the_invoices_own_project() -> None:
    mine, foreign = uuid.uuid4(), uuid.uuid4()
    service = FinanceService.__new__(FinanceService)
    service.session = _DocSession([mine])
    await service._require_project_documents(uuid.uuid4(), [mine])
    await service._require_project_documents(uuid.uuid4(), [])
    with pytest.raises(HTTPException) as err:
        await service._require_project_documents(uuid.uuid4(), [mine, foreign])
    assert err.value.status_code == 422
    assert str(foreign) in err.value.detail


def test_the_export_carries_the_category_column() -> None:
    from openpyxl import load_workbook

    rows = [("A-1", "payable", "2026-11-03", "", "c1", "10", "1", "11", "approved", "equipment")]
    wb = load_workbook(io.BytesIO(finance_router._render_invoices_xlsx(rows).read()))
    sheet = wb.active
    cells = {c.value for row in sheet.iter_rows() for c in row if c.value}
    assert "Category" in cells and "equipment" in cells


def test_posting_reuses_the_helper_names_the_router_expects() -> None:
    assert hasattr(svc_mod.InvoiceCaptureService, "_create_linked_invoice")
    assert hasattr(svc_mod.InvoiceCaptureService, "_withdraw_invoice")


@pytest.mark.asyncio
async def test_approval_attaches_the_stored_file_as_a_project_document(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.modules.documents import service as documents_service

    doc_id = uuid.uuid4()
    calls: list[dict[str, Any]] = []

    async def _register(self: Any, project_id: Any, **kw: Any) -> Any:
        calls.append({"project_id": project_id, **kw})
        return SimpleNamespace(id=doc_id)

    monkeypatch.setattr(documents_service.DocumentService, "register_stored_file", _register)
    finance = _Finance()
    row = _row(storage_key="invoice-capture/x/scan.pdf")
    service = _service(_Session(), finance)
    _approving(service, row)
    await service.approve(row.id, str(uuid.uuid4()))
    assert [str(d) for d in finance.created[0].document_ids] == [str(doc_id)]
    assert calls[0]["project_id"] == row.project_id
    assert calls[0]["source_ref"] == f"captured_invoice:{row.id}"
    assert calls[0]["name"] == "scan.pdf"


@pytest.mark.asyncio
async def test_a_failing_document_registration_does_not_block_approval(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.modules.documents import service as documents_service

    async def _boom(self: Any, project_id: Any, **kw: Any) -> Any:
        raise OSError("disk full")

    monkeypatch.setattr(documents_service.DocumentService, "register_stored_file", _boom)
    finance = _Finance()
    row = _row(storage_key="invoice-capture/x/scan.pdf")
    service = _service(_Session(), finance)
    _approving(service, row)
    await service.approve(row.id, str(uuid.uuid4()))
    assert row.status == "approved"
    assert finance.created[0].document_ids == []


@pytest.mark.asyncio
async def test_a_manual_capture_without_a_file_attaches_nothing() -> None:
    finance = _Finance()
    row = _row()
    service = _service(_Session(), finance)
    _approving(service, row)
    await service.approve(row.id, str(uuid.uuid4()))
    assert finance.created[0].document_ids == []
