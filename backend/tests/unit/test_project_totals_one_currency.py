"""Project totals never add one currency to another."""

from decimal import Decimal

from app.core.fx_total import ProjectRates


def test_foreign_amounts_are_converted_and_unrated_ones_named() -> None:
    money = ProjectRates("EUR", [{"code": "usd", "rate": "0.5"}])

    total = money.total([(Decimal("10"), "EUR"), (Decimal("10"), "USD"), (Decimal("10"), "GBP"), (Decimal("1"), "")])

    assert total == Decimal("16")
    assert money.missing == {"GBP"}
    assert money.left_out([(Decimal("10"), "GBP")]) == [{"currency": "GBP", "amount": Decimal("10")}]


def test_a_project_without_a_currency_adds_nothing_across_currencies() -> None:
    amounts = [(Decimal("10"), "USD"), (Decimal("2"), "CHF"), (Decimal("5"), "USD")]
    money = ProjectRates("", [], codes=[code for _amount, code in amounts])

    assert money.separate
    assert money.total(amounts) == 0
    assert money.by_currency(amounts) == [
        {"currency": "CHF", "amount": Decimal("2")},
        {"currency": "USD", "amount": Decimal("15")},
    ]


def test_one_currency_is_added_even_without_a_project_currency() -> None:
    money = ProjectRates("", [], codes=["USD", "USD"])

    assert (money.base, money.total([(Decimal("1"), "USD")] * 2)) == ("USD", Decimal("2"))
