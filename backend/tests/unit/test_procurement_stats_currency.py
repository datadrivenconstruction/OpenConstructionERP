"""Committed value is one currency, not a sum of several."""

import uuid
from decimal import Decimal
from typing import Any

import pytest

from app.modules.procurement.repository import PurchaseOrderRepository


class _Result:
    def __init__(self, value: Any) -> None:
        self.value = value

    def scalar_one(self) -> Any:
        return self.value

    def all(self) -> Any:
        return self.value

    def first(self) -> Any:
        return self.value


class _Session:
    def __init__(self, *values: Any) -> None:
        self.values = list(values)

    async def execute(self, _stmt: Any) -> _Result:
        return _Result(self.values.pop(0))


@pytest.mark.asyncio
async def test_committed_total_converts_and_names_what_it_cannot() -> None:
    orders = [("100", ""), ("100", "USD"), ("100", "CHF")]
    session = _Session(3, [], orders, ("EUR", [{"code": "USD", "rate": "0.9"}]), 0, 0)

    stats = await PurchaseOrderRepository(session).stats_for_project(uuid.uuid4())  # type: ignore[arg-type]

    assert stats["total_committed"] == "190.0000"
    assert stats["currency"] == "EUR"
    assert stats["fx_missing"] == [{"currency": "CHF", "amount": Decimal("100")}]


@pytest.mark.asyncio
async def test_without_a_project_currency_each_order_currency_is_summed_alone() -> None:
    session = _Session(2, [], [("100", "USD"), ("40", "CHF")], ("", []), 0, 0)

    stats = await PurchaseOrderRepository(session).stats_for_project(uuid.uuid4())  # type: ignore[arg-type]

    assert (stats["total_committed"], stats["currency"]) == ("0", "")
    assert [(row["currency"], row["amount"]) for row in stats["by_currency"]] == [("CHF", 40), ("USD", 100)]
