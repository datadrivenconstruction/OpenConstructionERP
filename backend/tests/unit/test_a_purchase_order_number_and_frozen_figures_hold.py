"""A renumbering race ends in the translated 409, and a frozen order compares its figures at the currency's minor unit."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError

from app.modules.procurement import service as procurement_service
from app.modules.procurement.schemas import POCreate, POItemCreate, POUpdate
from tests.unit.test_procurement import PROJECT_ID, _make_service


@pytest.fixture(autouse=True)
def _no_project_rate(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _lookup(_session: Any, _project_id: Any) -> str | None:
        return None

    monkeypatch.setattr(procurement_service, "_project_default_vat_rate", _lookup)


def _order(currency: str, rate: str) -> POCreate:
    return POCreate(
        project_id=PROJECT_ID,
        currency_code=currency,
        tax_rate_pct="0",
        items=[POItemCreate(description="Cement", quantity="1", unit="t", unit_rate=rate, amount="0")],
    )


@pytest.mark.asyncio
async def test_a_concurrent_rename_to_a_taken_number_is_a_409() -> None:
    svc = _make_service()
    po = await svc.create_po(_order("EUR", "100"))
    rolled_back: list[bool] = []

    async def _rollback() -> None:
        rolled_back.append(True)

    async def _update(_po_id: Any, **fields: Any) -> None:
        raise IntegrityError("UPDATE", {}, Exception("uq_procurement_po_project_number"))

    svc.session.rollback = _rollback
    svc.po_repo.update = _update

    with pytest.raises(HTTPException) as exc:
        await svc.update_po(po.id, POUpdate(po_number="SITE-9"))

    assert exc.value.status_code == 409
    assert "SITE-9" in exc.value.detail
    assert rolled_back == [True]


@pytest.mark.asyncio
async def test_a_frozen_dinar_order_refuses_a_one_fils_change() -> None:
    svc = _make_service()
    po = await svc.create_po(_order("KWD", "10.005"))
    svc.po_repo.rows[po.id].status = "approved"

    with pytest.raises(HTTPException) as exc:
        await svc.update_po(po.id, POUpdate(amount_subtotal="10.004"))

    assert exc.value.status_code == 409
    assert svc.po_repo.rows[po.id].amount_subtotal == "10.005"
