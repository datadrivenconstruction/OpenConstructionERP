"""Preliminaries lines carry money, so they carry validation rules (principle 4).

A line is priced as rate x periods (time-related) or as its fixed amount; the
roll-up ignores the other figures. The warnings name a time-related line with a
rate but no duration (it adds nothing) and a figure the line's type does not
count. A line without a project, or a unit slip, refuses the write.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from fastapi import HTTPException

from app.core.validation.engine import validation_engine
from app.modules.preliminaries.validators import (
    PRELIMINARIES_RULE_SET,
    enforce_prelim_rules,
    prelim_payload,
    register_preliminaries_validation_rules,
)

PROJECT = "7d6f3c1e-0000-4000-8000-000000000002"


def _line(item_type="time_related", rate="2500", periods="40", fixed="0", label="Site manager", project=PROJECT):
    return prelim_payload(
        {
            "id": "p-1",
            "label": label,
            "item_type": item_type,
            "rate_per_period": Decimal(rate),
            "periods": Decimal(periods),
            "fixed_amount": Decimal(fixed),
        },
        project,
    )


async def _failed(payload) -> dict[str, str]:
    register_preliminaries_validation_rules()
    report = await validation_engine.validate(
        data=payload, rule_sets=[PRELIMINARIES_RULE_SET], metadata={"locale": "en"}
    )
    assert PRELIMINARIES_RULE_SET not in report.unsupported_rule_sets
    return {r.rule_id: r.severity.value for r in report.results if not r.passed}


@pytest.mark.asyncio
async def test_priced_lines_pass() -> None:
    assert await _failed(_line()) == {}
    assert await _failed(_line(item_type="fixed", rate="0", periods="0", fixed="18000")) == {}


@pytest.mark.asyncio
async def test_a_blank_new_line_is_not_a_finding() -> None:
    assert await _failed(_line(rate="0", periods="0")) == {}


@pytest.mark.asyncio
async def test_rate_without_duration_warns_that_the_line_adds_nothing() -> None:
    assert await _failed(_line(periods="0")) == {"preliminaries.time_related_priced": "warning"}


@pytest.mark.asyncio
async def test_figures_the_type_ignores_are_named() -> None:
    assert await _failed(_line(item_type="fixed", fixed="18000")) == {"preliminaries.no_ignored_figures": "warning"}
    assert await _failed(_line(fixed="500")) == {"preliminaries.no_ignored_figures": "warning"}


@pytest.mark.asyncio
async def test_unit_slip_and_missing_project_are_errors() -> None:
    assert await _failed(_line(rate="5e12")) == {"preliminaries.values_in_range": "error"}
    assert await _failed(_line(project=None)) == {"preliminaries.references_present": "error"}


@pytest.mark.asyncio
async def test_the_warning_text_names_the_line() -> None:
    register_preliminaries_validation_rules()
    report = await validation_engine.validate(
        data=_line(fixed="500"), rule_sets=[PRELIMINARIES_RULE_SET], metadata={"locale": "en"}
    )
    (warning,) = report.warnings
    assert "Site manager" in warning.message and "500.00" in warning.message


@pytest.mark.asyncio
async def test_enforce_refuses_errors_and_returns_warnings() -> None:
    with pytest.raises(HTTPException) as caught:
        await enforce_prelim_rules(_line(rate="5e12"), target_id="", project_id=PROJECT, operation="create")
    assert caught.value.status_code == 422
    warnings = await enforce_prelim_rules(_line(periods="0"), target_id="p-1", project_id=PROJECT, operation="update")
    assert [w["rule_id"] for w in warnings] == ["preliminaries.time_related_priced"]
