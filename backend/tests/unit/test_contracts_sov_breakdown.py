# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The payment breakdown arithmetic, from the worked example in the module docstring."""

from __future__ import annotations

from decimal import Decimal as D

import pytest

from app.modules.contracts.sov_breakdown import (
    BAD_SHARE,
    BASIS_AMOUNT,
    BASIS_PERCENT,
    BASIS_REST,
    NOT_FULL,
    OVER,
    TWO_RESTS,
    Share,
    UnclearNumberError,
    allocate_exact,
    read_number,
    read_table,
    split_position,
    weighted_percent,
)

CENT = D("0.01")


def pct(value: str) -> Share:
    return Share(BASIS_PERCENT, D(value))


def amt(value: str) -> Share:
    return Share(BASIS_AMOUNT, D(value))


REST = Share(BASIS_REST)


def test_worked_example() -> None:
    split = split_position(D("100.00"), [pct("33.33"), pct("33.33"), pct("33.34")], CENT)
    assert split.amounts == [D("33.33"), D("33.33"), D("33.34")]
    assert weighted_percent([(D("33.33"), D("50")), (D("300"), D("20"))]) == D("22.9997")
    assert weighted_percent([(D("33.33"), D("100")), (D("300"), D("100"))]) == D("100")


@pytest.mark.parametrize(
    ("total", "weights", "expected"),
    [
        ("100.00", ["1", "1", "1"], ["33.34", "33.33", "33.33"]),
        ("0.02", ["1", "1", "1"], ["0.01", "0.01", "0.00"]),
        ("-100.00", ["1", "2"], ["-33.33", "-66.67"]),
        ("10.0001", ["1", "3"], ["2.50", "7.5001"]),
    ],
)
def test_exact_allocation(total: str, weights: list[str], expected: list[str]) -> None:
    parts = allocate_exact(D(total), [D(w) for w in weights], CENT)
    assert parts == [D(x) for x in expected]
    assert sum(parts) == D(total)


def test_a_whole_unit_currency_gets_no_decimals() -> None:
    assert allocate_exact(D("1000"), [D(1)] * 3, D(1)) == [D(334), D(333), D(333)]


def test_weights_that_say_nothing_are_refused() -> None:
    with pytest.raises(ValueError, match="weights"):
        allocate_exact(D(10), [D(0), D(0)], CENT)


def test_mixed_shares_keep_the_typed_amount_and_give_the_rest() -> None:
    split = split_position(D("1000.01"), [amt("250.00"), pct("10"), REST], CENT)
    assert split.problem == ""
    assert split.amounts[0] == D("250.00")
    assert sum(split.amounts) == D("1000.01")
    assert split.percents[1] == D("10")


@pytest.mark.parametrize(
    ("shares", "problem", "stated"),
    [
        ([pct("60"), pct("30")], NOT_FULL, "90"),
        ([pct("60"), pct("50")], OVER, "110"),
        ([pct("100"), REST], OVER, "100"),
        ([amt("499.99"), amt("500")], NOT_FULL, "99.999"),
        ([REST, REST], TWO_RESTS, "0"),
        ([pct("0"), REST], BAD_SHARE, "0"),
        ([amt("-5"), REST], BAD_SHARE, "0"),
    ],
)
def test_shares_that_do_not_make_the_whole(shares: list[Share], problem: str, stated: str) -> None:
    split = split_position(D("1000"), shares, CENT)
    assert (split.problem, split.stated_percent, split.amounts) == (problem, D(stated), [])


def test_a_credit_position_splits_with_its_sign() -> None:
    split = split_position(D("-90"), [amt("-30"), REST], CENT)
    assert split.amounts == [D("-30"), D("-60")]


def test_a_position_without_a_value_splits_by_percent_only() -> None:
    split = split_position(D(0), [pct("40"), REST], CENT)
    assert (split.amounts, split.percents) == ([D(0), D(0)], [D(40), D(60)])
    assert split_position(D(0), [amt("5"), REST], CENT).problem == BAD_SHARE


def test_a_credit_on_a_line_cannot_push_its_percent_past_what_was_measured() -> None:
    # Signed weights would read (100 x 50 - 90 x 0) / 10 = 500 %, billed as 100 %.
    assert weighted_percent([(D(100), D(50)), (D(-90), D(0))]) == D("26.3158")
    assert weighted_percent([(D(100), D(0)), (D(-90), D(50))]) == D("23.6842")
    assert weighted_percent([(D(100), D(60)), (D(-100), D(60))]) == D(60)
    assert weighted_percent([(D(-100), D(80)), (D(-300), D(0))]) == D(20)


def test_a_position_nobody_measured_counts_as_not_started() -> None:
    assert weighted_percent([(D(100), D(80)), (D(300), None)]) == D(20)
    assert weighted_percent([(D(100), None), (D(300), None)]) is None
    assert weighted_percent([(D(0), D(80)), (D(0), D(10))]) is None
    assert weighted_percent([(D(0), D(80))]) == D(80)


@pytest.mark.parametrize(
    ("raw", "value"),
    [("1 234,50", "1234.50"), ("1.234,5", "1234.5"), ("1,234.5", "1234.5"), ("33,33 %", "33.33"), (12.5, "12.5")],
)
def test_numbers_are_read_in_either_notation(raw: object, value: str) -> None:
    assert read_number(raw) == D(value)


def test_a_number_that_reads_two_ways_is_not_guessed() -> None:
    for raw in ("1,234", "12.500", "-1.234", "12.500 %", "n/a", "NaN"):
        with pytest.raises(UnclearNumberError):
            read_number(raw)
    assert read_number("  ") is None
    # A typed cell is a number already, and these texts can only be decimals.
    for raw, value in ((12.125, "12.125"), (D("12.500"), "12.5"), ("0.125", "0.125"), ("1234.500", "1234.5")):
        assert read_number(raw) == D(value)


def test_table_rows_and_their_problems() -> None:
    rows, problems = read_table(
        [
            ["Line code", "Line description", "Line value", "BOQ position", "Share percent", "Share amount"],
            ["A", "Substructure", "1000", "01.001", "60", ""],
            ["B", "", "", 1.0, "", "12.5"],
            ["", "orphan", "", "", "", ""],
            ["C", "", "", "01.002", "50", "10"],
            ["D", "", "1,234", "", "", ""],
            ["", "", "", "", "", ""],
            ["E", "Mobilisation", "500", "", "", ""],
        ]
    )
    assert [(r.line_code, r.boq_position, r.share.basis) for r in rows] == [
        ("A", "01.001", "percent"),
        ("B", "1", "amount"),
        ("E", "", "rest"),
    ]
    assert [(p["row"], p["key"]) for p in problems] == [
        (4, "no_line_code"),
        (5, "two_shares"),
        (6, "number_unclear"),
    ]
    assert read_table([["x"]])[1][0]["key"] == "no_header"
