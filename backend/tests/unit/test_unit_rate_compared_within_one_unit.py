"""A unit rate is compared only with rates of the same unit (issue 968)."""

from __future__ import annotations

from typing import Any

import pytest

from app.core.validation.engine import ValidationContext
from app.core.validation.rate_comparison import MIN_COMPARABLE, comparable_unit, rate_limits
from app.core.validation.rules import UnitRateInRange

# A renovation bill: counted items from a socket to a window, areas, runs and a lump sum.
_RENOVATION = {
    "u": [6.21, 12.0, 28.0, 36.9, 52.0, 80.7, 180.0, 344.5, 415.0, 530.5, 583.67, 708.22, 722.9, 1200.0, 1245.74],
    "m2": [14.0, 22.0, 31.0, 38.0, 45.0, 55.0, 72.0],
    "ml": [8.0, 11.0, 17.0, 24.0, 33.0],
    "ens": [1500.0],
}


def _rows(by_unit: dict[str, list[float]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = [{"id": "s", "ordinal": "1", "unit": "section", "unit_rate": "0"}]
    for unit, rates in by_unit.items():
        for index, rate in enumerate(rates):
            rows.append(
                {
                    "id": f"{unit}-{index}",
                    "ordinal": f"{unit}.{index}",
                    "parent_id": "s",
                    "unit": unit,
                    "unit_rate": rate,
                }
            )
    return rows


async def _flagged(rows: list[dict[str, Any]]) -> list[str]:
    results = await UnitRateInRange().validate(ValidationContext(data={"positions": rows}))
    return [r.element_ref for r in results if not r.passed]


@pytest.mark.asyncio
async def test_an_ordinary_renovation_bill_raises_nothing() -> None:
    assert await _flagged(_rows(_RENOVATION)) == []


@pytest.mark.asyncio
async def test_a_slipped_decimal_point_is_still_flagged() -> None:
    rows = _rows({**_RENOVATION, "m2": [*_RENOVATION["m2"], 3800.0]})
    assert await _flagged(rows) == ["m2-7"]


@pytest.mark.asyncio
async def test_too_few_comparable_rows_say_nothing() -> None:
    rows = _rows({"m2": [10.0] * (MIN_COMPARABLE - 2) + [9000.0], "u": [5.0] * MIN_COMPARABLE})
    results = await UnitRateInRange().validate(ValidationContext(data={"positions": rows}))
    assert {r.element_ref.split("-")[0] for r in results} == {"u"}


def test_section_and_lump_sum_units_are_not_comparable() -> None:
    assert comparable_unit("section") is None
    assert comparable_unit("") is None
    assert comparable_unit("psch") is None
    assert comparable_unit("m2") == comparable_unit("M2")


def test_zero_rates_do_not_enter_the_sample() -> None:
    limits = rate_limits([("m", 0.0)] * 10 + [("m", 10.0)] * MIN_COMPARABLE, factor=5)
    assert limits["m"].count == MIN_COMPARABLE
    assert limits["m"].limit == 50.0
