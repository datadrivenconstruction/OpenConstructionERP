"""Bid line quantity and total, and the bid summary statistics, keep exact decimals."""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

from app.modules.bid_management.service import compute_bid_summary
from app.modules.tendering.bid_portal import price_lines


def _sub(amount: str) -> SimpleNamespace:
    return SimpleNamespace(total_amount=amount, currency="EUR", is_valid=True, completeness_score=100)


def test_the_summary_mean_is_exact_beyond_float_precision() -> None:
    summary = compute_bid_summary([_sub("9007199254740993.01"), _sub("9007199254740993.03")])
    assert summary["min"] == Decimal("9007199254740993.01")
    assert summary["max"] == Decimal("9007199254740993.03")
    assert summary["average"] == Decimal("9007199254740993.02")
    assert summary["std_dev"] == Decimal("0.01")


def test_a_portal_line_keeps_the_exact_product_as_a_decimal_string() -> None:
    position = SimpleNamespace(id="p1", quantity="3.3333", unit="m", description="Pipe", metadata_={})
    [item], amount, _ = price_lines({"p1": position}, {"p1": Decimal("0.1234")})
    assert item.quantity == Decimal("3.3333")
    assert item.total == Decimal("0.41132922")
    dumped = item.model_dump(mode="json")
    assert dumped["quantity"] == "3.3333"
    assert dumped["total"] == "0.41132922"
    assert dumped["unit_rate"] == "0.1234"
    assert amount == "0.41"
