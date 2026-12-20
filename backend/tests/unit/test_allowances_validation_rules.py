"""The allowances register carries money, so it carries validation rules (principle 4).

Errors refuse the write: an allowance with no label or a negative held amount, a
drawdown of nothing, releases that hand back more than was drawn. Warnings ride
back with the record: no currency on money held, or drawn beyond the held sum,
which stays allowed so a provisional sum that turned out too small is still
tracked honestly.
"""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.core.validation.engine import validation_engine
from app.modules.allowances.validators import (
    ALLOWANCES_RULE_SET,
    allowance_payload,
    enforce_allowance_rules,
    register_allowances_validation_rules,
)

PROJECT = "7d6f3c1e-0000-4000-8000-000000000001"


def _payload(*, label="PC sum: ironmongery", held="12000.00", currency="EUR", draws=()):
    allowance = SimpleNamespace(
        id="a-1", project_id=PROJECT, label=label, allowance_type="pc_sum", held_amount=Decimal(held), currency=currency
    )
    drawdowns = [
        SimpleNamespace(id=f"d-{i}", amount=Decimal(amount), kind=kind) for i, (amount, kind) in enumerate(draws)
    ]
    return allowance_payload(allowance, drawdowns)


async def _failed(payload) -> dict[str, str]:
    register_allowances_validation_rules()
    report = await validation_engine.validate(data=payload, rule_sets=[ALLOWANCES_RULE_SET], target_type="allowance")
    assert ALLOWANCES_RULE_SET not in report.unsupported_rule_sets
    return {r.rule_id: r.severity.value for r in report.results if not r.passed}


@pytest.mark.asyncio
async def test_a_clean_allowance_passes() -> None:
    assert await _failed(_payload(draws=[("4000.00", "drawdown"), ("500.00", "release")])) == {}


@pytest.mark.asyncio
async def test_missing_label_is_an_error() -> None:
    assert await _failed(_payload(label="  ")) == {"allowances.references_present": "error"}


@pytest.mark.asyncio
async def test_zero_drawdown_is_an_error() -> None:
    assert await _failed(_payload(draws=[("0", "drawdown")])) == {"allowances.values_in_range": "error"}


@pytest.mark.asyncio
async def test_releases_beyond_drawdowns_are_an_error() -> None:
    found = await _failed(_payload(draws=[("1000.00", "drawdown"), ("1500.00", "release")]))
    assert found == {"allowances.release_within_drawn": "error"}


@pytest.mark.asyncio
async def test_overdrawn_and_no_currency_are_warnings() -> None:
    found = await _failed(_payload(currency="", draws=[("12500.00", "drawdown")]))
    assert found == {"allowances.not_overdrawn": "warning", "allowances.currency_present": "warning"}


@pytest.mark.asyncio
async def test_overdrawn_message_quotes_both_amounts() -> None:
    register_allowances_validation_rules()
    report = await validation_engine.validate(
        data=_payload(draws=[("12500.00", "drawdown")]), rule_sets=[ALLOWANCES_RULE_SET], metadata={"locale": "en"}
    )
    (warning,) = report.warnings
    assert "12" in warning.message and "500" in warning.message
    assert "allowances.overdrawn" not in warning.message


@pytest.mark.asyncio
async def test_enforce_refuses_an_error_and_returns_warnings() -> None:
    with pytest.raises(HTTPException) as caught:
        await enforce_allowance_rules(_payload(label=""), target_id="", project_id=PROJECT, operation="create")
    assert caught.value.status_code == 422

    warnings = await enforce_allowance_rules(
        _payload(draws=[("13000.00", "drawdown")]), target_id="a-1", project_id=PROJECT, operation="drawdown"
    )
    assert [w["rule_id"] for w in warnings] == ["allowances.not_overdrawn"]


@pytest.mark.asyncio
async def test_an_edit_is_not_blocked_by_an_error_the_record_already_had() -> None:
    legacy = _payload(label="")
    edited = _payload(label="", held="13000.00")
    assert (
        await enforce_allowance_rules(edited, target_id="a-1", project_id=PROJECT, operation="update", before=legacy)
        == []
    )
