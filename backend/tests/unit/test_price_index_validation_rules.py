"""A cost-index series carries validation rules (principle 4).

Escalation divides the index at one month by the index at another. A second
value for a month used to reach the database's unique constraint and come back
as a 500; it is now a 422 from the rule set. A missing month (escalation to it
fails) and an implausible month-on-month jump (usually a slipped decimal point)
are warnings.
"""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.core.validation.engine import validation_engine
from app.modules.price_index.validators import (
    PRICE_INDEX_RULE_SET,
    enforce_price_index_rules,
    register_price_index_validation_rules,
    series_payload,
)


def _series(*points: tuple[str, str]):
    return series_payload(
        "s-1", [SimpleNamespace(id=f"p-{i}", period=p, factor=Decimal(f)) for i, (p, f) in enumerate(points)]
    )


async def _failed(payload) -> list[tuple[str, str]]:
    register_price_index_validation_rules()
    report = await validation_engine.validate(data=payload, rule_sets=[PRICE_INDEX_RULE_SET], metadata={"locale": "en"})
    assert PRICE_INDEX_RULE_SET not in report.unsupported_rule_sets
    return [(r.rule_id, r.message) for r in report.results if not r.passed]


@pytest.mark.asyncio
async def test_a_continuous_series_passes() -> None:
    assert await _failed(_series(("2026-11", "118.2"), ("2026-12", "119.0"), ("2027-01", "119.4"))) == []


@pytest.mark.asyncio
async def test_a_second_value_for_a_month_is_named() -> None:
    (finding,) = await _failed(_series(("2026-11", "118.2"), ("2026-11", "118.9")))
    assert finding[0] == "price_index.period_unique"
    assert "2026-11" in finding[1]


@pytest.mark.asyncio
async def test_missing_months_are_listed_across_a_year_end() -> None:
    (finding,) = await _failed(_series(("2026-10", "118.0"), ("2027-02", "119.0")))
    assert finding[0] == "price_index.no_gaps"
    assert "2026-11, 2026-12, 2027-01" in finding[1]


@pytest.mark.asyncio
async def test_a_slipped_decimal_point_is_flagged() -> None:
    (finding,) = await _failed(_series(("2026-11", "118.2"), ("2026-12", "1190")))
    assert finding[0] == "price_index.monthly_jump"
    assert "2026-12" in finding[1] and "906.8" in finding[1] and "1190" in finding[1]


@pytest.mark.asyncio
async def test_a_jump_across_a_gap_is_not_judged_as_monthly() -> None:
    found = await _failed(_series(("2020-01", "80"), ("2026-12", "119")))
    assert [rule for rule, _ in found] == ["price_index.no_gaps"]


@pytest.mark.asyncio
async def test_duplicate_period_is_refused_with_422_not_500() -> None:
    existing = [SimpleNamespace(id="p-0", period="2026-11", factor=Decimal("118.2"))]
    added = [*existing, SimpleNamespace(id="", period="2026-11", factor=Decimal("118.9"))]
    with pytest.raises(HTTPException) as caught:
        await enforce_price_index_rules(
            series_payload("s-1", added),
            target_id="s-1",
            operation="add_point",
            before=series_payload("s-1", existing),
        )
    assert caught.value.status_code == 422


@pytest.mark.asyncio
async def test_a_gap_is_returned_as_a_warning_not_refused() -> None:
    warnings = await enforce_price_index_rules(
        _series(("2026-10", "118.0"), ("2026-12", "119.0")), target_id="s-1", operation="add_point"
    )
    assert [w["rule_id"] for w in warnings] == ["price_index.no_gaps"]
