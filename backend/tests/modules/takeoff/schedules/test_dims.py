# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Lengths, sizes, quantities and fire ratings in metric and imperial."""

from __future__ import annotations

import pytest

from app.modules.takeoff.schedules import dims


@pytest.mark.parametrize(
    ("text", "hint", "mm", "system"),
    [
        ("900", None, 900.0, "metric"),
        ("0,9 m", None, 900.0, "metric"),
        ("0.9", None, 900.0, "metric"),
        ("90 cm", None, 900.0, "metric"),
        ("1.200", "mm", 1200.0, "metric"),
        ("3'-0\"", None, 914.4, "imperial"),
        ("3' 0\"", None, 914.4, "imperial"),
        ("2'-6 1/2\"", None, 774.7, "imperial"),
        ("6'-8\"", None, 2032.0, "imperial"),
        ("7'", None, 2133.6, "imperial"),
        ("36 in", None, 914.4, "imperial"),
        ("36", "in", 914.4, "imperial"),
        ("3-0", "ft", 914.4, "imperial"),
        ('1/2"', None, 12.7, "imperial"),
    ],
)
def test_parse_length(text: str, hint: str | None, mm: float, system: str) -> None:
    got = dims.parse_length(text, hint)
    assert got is not None
    assert got.mm == pytest.approx(mm, abs=0.1)
    assert got.system == system


@pytest.mark.parametrize("text", ["", "n/a", "36", "door", "12 apples", None])
def test_parse_length_refuses_what_it_cannot_be_sure_of(text: str | None) -> None:
    # a bare 36 could be inches, centimetres or a count: no unit anywhere, so no value
    assert dims.parse_length(text) is None


def test_bare_numbers_are_flagged_as_assumed() -> None:
    assert dims.parse_length("900").assumed is True  # type: ignore[union-attr]
    assert dims.parse_length("900", "mm").assumed is False  # type: ignore[union-attr]
    assert dims.parse_length("3'-0\"").assumed is False  # type: ignore[union-attr]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("900 x 2100", (900.0, 2100.0)),
        ("900x2100x45", (900.0, 2100.0, 45.0)),
        ("0.9 \u00d7 2.1", (900.0, 2100.0)),
        ("900 x 2100 mm", (900.0, 2100.0)),
        ("3'-0\" x 6'-8\"", (914.4, 2032.0)),
        ('36" x 80"', (914.4, 2032.0)),
    ],
)
def test_parse_size(text: str, expected: tuple[float, ...]) -> None:
    got = dims.parse_size(text)
    assert got is not None
    assert tuple(round(x.mm, 1) for x in got) == pytest.approx(expected, abs=0.1)


def test_parse_size_refuses_mixed_systems_and_unitless_small_pairs() -> None:
    assert dims.parse_size("900 x 6'-8\"") is None
    assert dims.parse_size("36 x 80") is None


@pytest.mark.parametrize(
    ("header", "unit"),
    [
        ("WIDTH (mm)", "mm"),
        ("Height [in]", "in"),
        ("Breite (cm)", "cm"),
        ("Ширина (м)", None),
        ("SIZE ft-in", "ft"),
        ("QTY", None),
    ],
)
def test_unit_hint(header: str, unit: str | None) -> None:
    assert dims.unit_hint(header) == unit


@pytest.mark.parametrize(
    ("text", "minutes"),
    [
        ("EI30", 30),
        ("FD60", 60),
        ("60 min", 60),
        ("1 hr", 60),
        ("1.5 h", 90),
        ("2 HR", 120),
        ("-", None),
        ("none", None),
        ("", None),
    ],
)
def test_fire_minutes(text: str, minutes: int | None) -> None:
    assert dims.parse_fire_minutes(text) == minutes


@pytest.mark.parametrize(
    ("text", "n"), [("12", 12), ("x4", 4), ("4 EA", 4), ("4 pcs", 4), ("a", None), ("", None), ("1.5", None)]
)
def test_quantity(text: str, n: int | None) -> None:
    assert dims.parse_quantity(text) == n
