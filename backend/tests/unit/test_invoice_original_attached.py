# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
"""The original file of a received invoice reaches the payable, also when it could not be stored at approval."""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

import pytest

from app.modules.finance.invoice_capture_logic import credit_note_findings
from app.modules.finance.invoice_capture_service import InvoiceCaptureService


class _Invoices:
    def __init__(self) -> None:
        self.updates: list[tuple[Any, dict]] = []

    async def update(self, invoice_id: Any, **fields: Any) -> None:
        self.updates.append((invoice_id, fields))


def _service(document_id: uuid.UUID) -> tuple[InvoiceCaptureService, _Invoices, list]:
    service = InvoiceCaptureService.__new__(InvoiceCaptureService)
    invoices, registered = _Invoices(), []
    service.finance = SimpleNamespace(invoices=invoices)

    async def _register(row: Any, project_id: Any, user_id: Any) -> list[uuid.UUID]:
        registered.append(project_id)
        return [document_id]

    service._register_document = _register  # type: ignore[method-assign]
    return service, invoices, registered


@pytest.mark.asyncio
async def test_an_invoice_without_its_original_gets_it() -> None:
    document_id, project_id = uuid.uuid4(), uuid.uuid4()
    service, invoices, registered = _service(document_id)
    linked = SimpleNamespace(id=uuid.uuid4(), document_ids=[])
    await service._attach_original(SimpleNamespace(storage_key="inbox/a.xml"), linked, project_id, None)
    assert registered == [project_id]
    assert invoices.updates == [(linked.id, {"document_ids": [str(document_id)]})]


@pytest.mark.asyncio
@pytest.mark.parametrize(("key", "present"), [(None, []), ("inbox/a.pdf", ["already"])])
async def test_nothing_is_attached_twice_or_without_a_file(key: str | None, present: list[str]) -> None:
    service, invoices, registered = _service(uuid.uuid4())
    linked = SimpleNamespace(id=uuid.uuid4(), document_ids=present)
    await service._attach_original(SimpleNamespace(storage_key=key), linked, uuid.uuid4(), None)
    assert (registered, invoices.updates) == ([], [])


def test_a_ubl_credit_note_is_recognised_and_stopped_at_approval() -> None:
    ubl = (
        b'<CreditNote xmlns="urn:oasis:names:specification:ubl:schema:xsd:CreditNote-2"'
        b' xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2">'
        b"<cbc:ID>CN-7</cbc:ID><cbc:DocumentCurrencyCode>USD</cbc:DocumentCurrencyCode></CreditNote>"
    )
    _engine, _text, fields, _conf = InvoiceCaptureService._extract_einvoice(ubl)
    assert fields["is_credit_note"] is True
    (stopped,) = credit_note_findings({"is_credit_note": True}, blocking=True)
    assert (stopped.severity, stopped.code) == ("error", "credit_note_document")
    assert credit_note_findings({}, blocking=True) == []
