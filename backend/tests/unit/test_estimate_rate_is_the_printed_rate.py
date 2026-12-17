"""The unit rate a position derives is the rate it prints: total = quantity x printed rate."""

from decimal import Decimal

from app.modules.boq.service import _compute_total, _derived_unit_rate_str, _rate_at_minor_unit
from app.modules.offers import pricing


def test_an_assembly_rate_of_11_0635_prints_and_multiplies_as_11_06() -> None:
    rows = [
        {"quantity": "1", "unit_rate": "8.1870", "currency": ""},
        {"quantity": "1", "unit_rate": "2.6552", "currency": ""},
        {"quantity": "1", "unit_rate": "0.2213", "currency": ""},
    ]
    rate = _derived_unit_rate_str(rows, {}, "502", {}, "USD")
    assert Decimal(rate) == Decimal("11.06")
    assert Decimal(_compute_total("502", rate)) == Decimal("5552.12")


def test_the_offer_line_matches_the_estimate_line_to_the_cent() -> None:
    rate = _rate_at_minor_unit(Decimal("11.0635"), "USD")
    built = pricing.build_lines([{"quantity": "502", "unit_rate": rate}], currency="USD", presentation="lines")
    assert built["lines"][0]["total"] == "5552.12"
    assert Decimal(_compute_total("502", rate)) == Decimal("5552.12")


def test_the_minor_unit_follows_the_currency() -> None:
    assert Decimal(_rate_at_minor_unit(Decimal("1234.5"), "JPY")) == Decimal("1235")
    assert Decimal(_rate_at_minor_unit(Decimal("1.23456"), "KWD")) == Decimal("1.235")
