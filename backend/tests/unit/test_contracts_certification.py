# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""What a certificate can rest on, decided from the claim and its lines alone."""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest

from app.modules.contracts.certification import (
    AMOUNT_DIFFERS,
    BASIS_AMOUNT,
    BASIS_LINES,
    BASIS_SUBMITTED,
    GROSS_DIFFERS,
    NOT_RECORDED,
    QUANTITY_DIFFERS,
    open_choices,
    review_certification,
)

D = Decimal
SOV = {"A": SimpleNamespace(unit_rate=D("100"), quantity=D("10"), total_value=D("1000"))}


def _line(qty: str = "5", value: str = "500", certified: str | None = None) -> Any:
    return SimpleNamespace(
        contract_line_id="A",
        period_completed_qty=D(qty),
        period_completed_value=D(value),
        certified_qty=D(certified or 0),
        certified_recorded=certified is not None,
    )


def _claim(gross: str = "500", basis: str | None = None) -> Any:
    return SimpleNamespace(gross_amount=D(gross), gross_basis=basis, currency="EUR")


@pytest.mark.parametrize(
    ("line", "finding", "choices"),
    [
        (_line(certified="5"), None, [BASIS_SUBMITTED, BASIS_AMOUNT]),
        (_line(), NOT_RECORDED, [BASIS_SUBMITTED, BASIS_AMOUNT]),
        # An explicit zero is a decision, not a gap to fill: it certifies less, never the amount.
        (_line(certified="0"), None, [BASIS_SUBMITTED]),
        (_line(certified="4"), None, [BASIS_SUBMITTED]),
        (_line(certified="6"), QUANTITY_DIFFERS, []),
        # The submission itself does not price to its amount.
        (_line(value="600", certified="5"), AMOUNT_DIFFERS, [BASIS_AMOUNT]),
        (_line(value="600"), NOT_RECORDED, [BASIS_AMOUNT]),
        # The corrected quantity is the one the amount was billed on.
        (_line(value="600", certified="6"), None, [BASIS_SUBMITTED, BASIS_AMOUNT]),
        # Billed by value alone: there is no quantity to accept, but the amount still needs a decision.
        (_line(qty="0"), NOT_RECORDED, [BASIS_AMOUNT]),
        # Nothing billed on the line, nothing to decide.
        (_line(qty="0", value="0"), None, [BASIS_AMOUNT]),
        # A negative correction is measured like any other line.
        (_line(qty="-2", value="-200", certified="-2"), None, [BASIS_SUBMITTED, BASIS_AMOUNT]),
    ],
)
def test_one_line(line: Any, finding: str | None, choices: list[str]) -> None:
    claim = _claim(str(line.period_completed_value))
    assert list(review_certification(claim, [line], SOV).findings) == ([finding] if finding else [])
    assert open_choices(claim, [line], SOV) == choices


@pytest.mark.parametrize(
    ("line", "value"),
    [
        (_line(certified="4"), "400"),
        (_line(certified="0"), "0"),
        (_line(qty="-5", value="-500", certified="-2"), "-200"),
        # Billed below the contract rate: 300 for 5 is 60 a unit, and so is the certificate.
        (_line(value="300", certified="4"), "240"),
        (_line(value="300", certified="1"), "60"),
        # Billed above it: never more than the contract pays.
        (_line(value="600", certified="4"), "400"),
        (_line(certified="6"), None),
        (_line(certified="-1"), None),
    ],
)
def test_a_lower_quantity_reduces_a_measured_claim(line: Any, value: str | None) -> None:
    claim = _claim(str(line.period_completed_value))
    review = review_certification(claim, [line], SOV)
    assert [amount for _line_, amount in review.reduced] == ([] if value is None else [D(value)])
    assert review.passed is (value is not None)
    # Certifying the amount would contradict the quantity, on any contract.
    assert not review_certification(claim, [line], SOV, basis=BASIS_AMOUNT).passed


@pytest.mark.parametrize(("certified", "value"), [("0.6", "6000"), ("0", "0"), ("0.8", None), ("0.9", None)])
def test_a_lump_sum_billed_by_value_alone_is_reduced_by_its_share(certified: str, value: str | None) -> None:
    sov = {"A": SimpleNamespace(unit_rate=D("10000"), quantity=D("1"), total_value=D("10000"))}
    line = _line(qty="0", value="8000", certified=certified)
    review = review_certification(_claim("8000"), [line], sov)
    assert [amount for _line_, amount in review.reduced] == ([] if value is None else [D(value)])
    # 0.8 is what 8 000 of 10 000 comes to; more than that is refused.
    assert review.passed is (certified != "0.9")
    # A zero may only mean "no quantity here", so its amount can still be certified.
    assert (BASIS_AMOUNT in open_choices(_claim("8000"), [line], sov)) is (certified in ("0", "0.8"))


def test_accepting_takes_only_the_lines_nobody_valued() -> None:
    valued, open_line = _line(certified="5"), _line(qty="3", value="300")
    review = review_certification(_claim("800"), [valued, open_line], SOV, basis=BASIS_SUBMITTED)
    assert review.passed
    assert review.accepted == [open_line]
    assert open_line.certified_qty == 0  # the review writes nothing


def test_accepting_the_submission_covers_a_line_billed_by_value_and_writes_no_quantity() -> None:
    measured, by_value = _line(), _line(qty="0", value="300")
    claim = _claim("800")
    assert review_certification(claim, [measured, by_value], SOV).findings == {NOT_RECORDED: [measured, by_value]}
    review = review_certification(claim, [measured, by_value], SOV, basis=BASIS_SUBMITTED)
    assert (review.passed, review.accepted) == (True, [measured])
    assert open_choices(claim, [measured, by_value], SOV) == [BASIS_SUBMITTED, BASIS_AMOUNT]


def test_a_gross_that_is_not_its_lines_needs_the_amount_choice() -> None:
    claim, lines = _claim("650"), [_line(certified="5")]
    assert list(review_certification(claim, lines, SOV).findings) == [GROSS_DIFFERS]
    assert open_choices(claim, lines, SOV) == [BASIS_AMOUNT]


def test_a_percent_rounded_to_four_digits_still_prices_to_its_value() -> None:
    sov = {"A": SimpleNamespace(unit_rate=D("90000"), quantity=D("3"), total_value=D("270000"))}
    line = _line(qty="0.9999", value="89994.6", certified="0.9999")
    assert review_certification(_claim("89994.6"), [line], sov).passed


@pytest.mark.parametrize("basis", ["cost", "milestone"])
def test_an_agreed_or_cost_gross_is_an_amount_already(basis: str) -> None:
    review = review_certification(_claim("9000", basis), [_line()], SOV)
    assert (review.passed, review.basis) == (True, BASIS_AMOUNT)
    assert list(review_certification(_claim("9000", basis), [_line(certified="1")], SOV).findings) == [QUANTITY_DIFFERS]


def test_a_claim_with_no_lines_is_certified_by_amount() -> None:
    review = review_certification(_claim(), [], {}, basis=BASIS_LINES)
    assert (review.passed, review.basis) == (True, BASIS_AMOUNT)
