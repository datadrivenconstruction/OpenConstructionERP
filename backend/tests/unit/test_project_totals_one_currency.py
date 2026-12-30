"""Project totals never add one currency to another."""

from decimal import Decimal

from app.core.fx_total import ProjectRates


def test_foreign_amounts_are_converted_and_unrated_ones_named() -> None:
    money = ProjectRates("EUR", [{"code": "usd", "rate": "0.5"}])

    total = money.total([(Decimal("10"), "EUR"), (Decimal("10"), "USD"), (Decimal("10"), "GBP"), (Decimal("1"), "")])

    assert total == Decimal("16")
    assert money.missing == {"GBP"}
