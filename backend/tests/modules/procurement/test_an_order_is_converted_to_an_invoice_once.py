"""An order is converted into its payable invoice once.

The conversion invoices the whole order under the number ``INV-<po number>``.
A second press (a double click, a second tab, a retry) used to write a second
payable for the full order under the same number, which finance itself refuses
on its own create path.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException

from app.modules.finance import repository as finance_repository
from app.modules.procurement import router as procurement_router


def _service(po: Any) -> Any:
    async def _lock(_po_id: uuid.UUID) -> None:
        return None

    async def _get_po(_po_id: uuid.UUID) -> Any:
        return po

    return SimpleNamespace(po_repo=SimpleNamespace(lock_for_update=_lock), get_po=_get_po)


@pytest.mark.asyncio
async def test_a_second_conversion_of_the_same_order_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    po = SimpleNamespace(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        po_number="PO-0007",
        status="issued",
        items=[],
        goods_receipts=[],
    )
    seen: dict[str, Any] = {}

    async def _access(*_args: Any, **_kwargs: Any) -> None:
        return None

    async def _taken(_self: Any, project_id: uuid.UUID, direction: str, number: str) -> bool:
        seen.update(project_id=project_id, direction=direction, number=number)
        return True

    monkeypatch.setattr(procurement_router, "verify_project_access", _access)
    monkeypatch.setattr(finance_repository.InvoiceRepository, "invoice_number_taken", _taken)

    with pytest.raises(HTTPException) as exc:
        await procurement_router.create_invoice_from_po(
            po.id, str(uuid.uuid4()), SimpleNamespace(), force=False, body=None, service=_service(po)
        )

    assert exc.value.status_code == 409
    assert "INV-PO-0007" in str(exc.value.detail)
    assert seen == {"project_id": po.project_id, "direction": "payable", "number": "INV-PO-0007"}
