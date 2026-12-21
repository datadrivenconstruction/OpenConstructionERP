"""A purchase order's figures are rounded to its own currency's minor unit.

The tax used to be cut to two decimals whatever the currency, so a yen order
carried sub-yen tax and a dinar order lost a fils. A line's amount kept the
unrounded ``quantity x rate`` in the subtotal while the line showed it rounded,
so the header and the sum of its lines disagreed.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest

from app.modules.procurement import service as procurement_service
from app.modules.procurement.schemas import POCreate, POItemCreate, POUpdate
from tests.unit.test_procurement import PROJECT_ID, _make_service


@pytest.fixture(autouse=True)
def _no_project_rate(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _lookup(_session: Any, _project_id: Any) -> str | None:
        return None

    monkeypatch.setattr(procurement_service, "_project_default_vat_rate", _lookup)


def _order(currency: str, quantity: str, rate: str, vat: str) -> POCreate:
    return POCreate(
        project_id=PROJECT_ID,
        currency_code=currency,
        tax_rate_pct=vat,
        items=[POItemCreate(description="Cement", quantity=quantity, unit="t", unit_rate=rate, amount="0")],
    )


@pytest.mark.asyncio
async def test_a_yen_order_has_whole_yen_tax() -> None:
    po = await _make_service().create_po(_order("JPY", "3", "335", "10"))

    assert Decimal(po.tax_amount) == Decimal("101")
    assert Decimal(po.amount_total) == Decimal("1106")


@pytest.mark.asyncio
async def test_a_dinar_order_keeps_its_fils() -> None:
    po = await _make_service().create_po(_order("KWD", "1", "10.01", "5"))

    assert Decimal(po.tax_amount) == Decimal("0.501")


@pytest.mark.asyncio
async def test_the_subtotal_is_the_sum_of_the_rounded_lines() -> None:
    service = _make_service()
    po = await service.create_po(_order("EUR", "3", "1.333", "0"))

    line_amounts = [Decimal(i.amount) for i in service.po_item_repo.rows.values()]
    assert line_amounts == [Decimal("4.00")]
    assert Decimal(po.amount_subtotal) == Decimal("4.00")


@pytest.mark.asyncio
async def test_replacing_lines_rounds_them_the_same_way() -> None:
    service = _make_service()
    po = await service.create_po(_order("EUR", "1", "1", "19"))

    await service.update_po(
        po.id,
        POUpdate(items=[POItemCreate(description="Cement", quantity="3", unit="t", unit_rate="1.333", amount="0")]),
    )

    updated = await service.po_repo.get(po.id)
    assert [Decimal(i.amount) for i in service.po_item_repo.rows.values()] == [Decimal("4.00")]
    assert Decimal(updated.amount_subtotal) == Decimal("4.00")
    assert Decimal(updated.tax_amount) == Decimal("0.76")
    assert Decimal(updated.amount_total) == Decimal("4.76")
