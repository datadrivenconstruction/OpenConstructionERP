"""Parser matrix: feet-inches, metric, locale separators, units, bad input."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.modules.takeoff.qty_parse import (
    QtyParseError,
    infer_decimal_style,
    lookup_unit,
    parse_feet_inches,
    parse_number,
    parse_quantity,
    split_header_unit,
)

D = Decimal


@pytest.mark.parametrize(
    ("text", "metres"),
    [
        ("125' 6 1/2\"", D("1506.5") * D("0.0254")),
        ("125'-6 1/2\"", D("1506.5") * D("0.0254")),
        ("125' 6-1/2\"", D("1506.5") * D("0.0254")),
        ("125ft 6in", D("1506") * D("0.0254")),
        ("125 ft 6 in", D("1506") * D("0.0254")),
        ("125\u2032 6 1/2\u2033", D("1506.5") * D("0.0254")),
        ("125\u2019-6 1/2\u201d", D("1506.5") * D("0.0254")),
        ('6 1/2"', D("6.5") * D("0.0254")),
        ('3/4"', D("0.75") * D("0.0254")),
        ('1 \u00bd"', D("1.5") * D("0.0254")),
        ('1\u00be"', D("1.75") * D("0.0254")),
        ("12.5'", D("12.5") * D("0.3048")),
        ("5'", D("5") * D("0.3048")),
        ("5' 6", D("5.5") * D("0.3048")),
        ('10"', D("10") * D("0.0254")),
        ("-3' 6\"", -D("42") * D("0.0254")),
        ("0' 0 1/16\"", D("0.0625") * D("0.0254")),
    ],
)
def test_feet_inches(text: str, metres: Decimal) -> None:
    q = parse_quantity(text)
    assert q.dimension == "length"
    assert q.unit == "m"
    assert q.value == metres


def test_feet_inches_helper_returns_none_for_plain_numbers() -> None:
    assert parse_feet_inches("1234.5") is None
    assert parse_feet_inches("12 m") is None
    assert parse_feet_inches("3/4") is None  # a bare fraction is not a length


def test_swiss_thousands_is_not_feet_and_inches() -> None:
    assert parse_quantity("1'234.50 m").value == D("1234.50")
    assert parse_quantity("1'234").value == D("1234")


@pytest.mark.parametrize(
    ("text", "style", "value", "dim", "unit"),
    [
        ("1 234,56 m\u00b2", "comma", D("1234.56"), "area", "m2"),
        ("1.234,56 m2", "comma", D("1234.56"), "area", "m2"),
        ("1,234.56 m2", "dot", D("1234.56"), "area", "m2"),
        ("1\u00a0234,56 m\u00b3", "comma", D("1234.56"), "volume", "m3"),
        ("12,5 m", "comma", D("12.5"), "length", "m"),
        ("12.5 M", "dot", D("12.5"), "length", "m"),
        ("1,234,567", "dot", D("1234567"), None, None),
        ("1.234.567", "comma", D("1234567"), None, None),
        ("250 mm", "dot", D("0.25"), "length", "m"),
        ("30 cm", "dot", D("0.3"), "length", "m"),
        ("8 pcs", "dot", D("8"), "count", "pcs"),
        ("8 Stk", "dot", D("8"), "count", "pcs"),
        ("12 \u0448\u0442", "dot", D("12"), "count", "pcs"),
        ("100 sq ft", "dot", D("100") * D("0.3048") ** 2, "area", "m2"),
        ("100 SF", "dot", D("100") * D("0.3048") ** 2, "area", "m2"),
        ("2.5 cu yd", "dot", D("2.5") * D("0.9144") ** 3, "volume", "m3"),
        ("10 lfm", "dot", D("10"), "length", "m"),
        ("(12.5) m", "dot", D("-12.5"), "length", "m"),
        ("-4,5 m", "comma", D("-4.5"), "length", "m"),
        ("12.5-", "dot", D("-12.5"), None, None),
        ("5 ha", "dot", D("50000"), "area", "m2"),
        ("1500 l", "dot", D("1.5"), "volume", "m3"),
    ],
)
def test_metric_and_locale_matrix(text: str, style: str, value: Decimal, dim: str | None, unit: str | None) -> None:
    q = parse_quantity(text, style=style)  # type: ignore[arg-type]
    assert q.value == value
    assert q.dimension == dim
    assert q.unit == unit


def test_decimal_exactness_no_float_noise() -> None:
    assert parse_quantity(0.1 + 0.2).value == D("0.30000000000000004")  # xlsx float: repr, not binary noise
    assert parse_quantity(0.3).value == D("0.3")
    assert parse_quantity("0.1", style="dot").value + parse_quantity("0.2", style="dot").value == D("0.3")


def test_default_and_hint_units() -> None:
    assert parse_quantity("12", default_unit="ft").value == D("12") * D("0.3048")
    assert parse_quantity("12", default_unit="ft").unit_assumed is True
    hinted = parse_quantity("12", unit_hint="m2", default_unit="ft")
    assert hinted.unit == "m2" and hinted.unit_assumed is False
    # the unit written in the cell beats the column hint
    assert parse_quantity("12 ft", unit_hint="m").source_unit == "ft"
    assert parse_quantity("12").dimension is None


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("", "empty"),
        ("   ", "empty"),
        ("abc", "bad_number"),
        ("12 parsecs", "unit_unknown"),
        ("1,2,3", "bad_number"),
        ("12,34,567", "bad_number"),
        ("1e400000", "unit_unknown"),
        ("999999999999999999999", "out_of_range"),
    ],
)
def test_bad_input_is_reported_not_guessed(text: str, code: str) -> None:
    with pytest.raises(QtyParseError) as err:
        parse_quantity(text)
    assert err.value.code == code


def test_bool_and_none_rejected() -> None:
    with pytest.raises(QtyParseError):
        parse_quantity(True)
    with pytest.raises(QtyParseError):
        parse_quantity(None)


@pytest.mark.parametrize(
    ("samples", "style", "certain"),
    [
        (["1,234.56", "78.9"], "dot", True),
        (["1.234,56", "78,9"], "comma", True),
        (["12,5", "7,25"], "comma", True),
        (["12.5", "7.25"], "dot", True),
        (["1,234", "5,678"], "dot", False),  # genuinely ambiguous: default, flagged uncertain
        (["1,234", "12,5"], "comma", True),  # one decisive cell settles the column
        (["1.234.567", "2"], "comma", True),
        (["1 234,5 m2", "3 m2"], "comma", True),
    ],
)
def test_column_style_inference(samples: list[str], style: str, certain: bool) -> None:
    assert infer_decimal_style(samples) == (style, certain)


def test_parse_number_group_validation() -> None:
    assert parse_number("12,345,678", "dot") == D("12345678")
    with pytest.raises(QtyParseError):
        parse_number("12,34,5", "dot")


def test_unit_lookup_and_header_units() -> None:
    for raw in ("m\u00b2", "M2", "sqm", "Sq. Ft.", "ft\u00b2", "\u043a\u0432.\u043c", "m\u00b3", "Stk.", "LFM"):
        assert lookup_unit(raw) is not None, raw
    assert lookup_unit("widgets") is None
    assert split_header_unit("Area (m\u00b2)") == "m\u00b2"
    assert split_header_unit("Length [ft]") == "ft"
    assert split_header_unit("Quantity") is None


@pytest.mark.parametrize(
    ("text", "unit", "source_value"),
    [
        ('6"', "in", Decimal("6")),
        ('3/4"', "in", Decimal("0.75")),
        ("0.5 in", "in", Decimal("0.5")),
        ("5' 6\"", "ft", Decimal("5.5")),
    ],
)
def test_source_unit_names_inches_for_inch_only_input(text, unit, source_value) -> None:
    got = parse_quantity(text)
    assert got.source_unit == unit
    assert got.source_value == source_value
