# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The local_charges rule set: each rule fires on its case and stays quiet on a sound table."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from app.core.validation.engine import Severity, ValidationContext
from app.modules.local_charges.charge_math import Bracket, ChargeRule, Place
from app.modules.local_charges.validators import LOCAL_CHARGES_RULES

D = Decimal
TODAY = date(2026, 6, 1)


def _rule(**over: object) -> ChargeRule:
    fields: dict = {
        "id": "r1",
        "chain_id": "c1",
        "version": 1,
        "place": Place("ZZ", "", "Exampleton"),
        "charge_code": "levy",
        "charge_name": "Levy",
        "base": "construction_cost",
        "currency": "EUR",
        "method": "marginal",
        "brackets": (Bracket(D("10"), D("5")), Bracket(None, D("7"))),
        "valid_from": date(2026, 1, 1),
        "source_title": "Test ordinance",
        "reviewed": True,
        "entered_by": "a",
        "reviewed_by": "b",
    }
    return ChargeRule(**{**fields, **over})


async def _failing(rules: list[ChargeRule]) -> dict[str, list[str | None]]:
    context = ValidationContext(data={"rules": rules, "today": TODAY})
    out: dict[str, list[str | None]] = {}
    for rule_cls in LOCAL_CHARGES_RULES:
        for result in await rule_cls().validate(context):
            if not result.passed:
                out.setdefault(result.rule_id.removeprefix("local_charges."), []).append(result.element_ref)
    return out


async def test_a_sound_table_and_an_empty_one_have_no_findings() -> None:
    assert await _failing([_rule()]) == {}
    assert await _failing([]) == {}


@pytest.mark.parametrize(
    ("over", "finding"),
    [
        ({"source_title": " "}, "source_required"),
        ({"method": None}, "method_required"),
        ({"method": "flat", "brackets": ()}, "method_required"),
        ({"method": "fixed", "brackets": ()}, "method_required"),
        ({"brackets": (Bracket(D("10"), D("5")),)}, "brackets_gap"),
        ({"reviewed": False, "reviewed_by": None}, "not_reviewed"),
        ({"valid_until": date(2026, 5, 31)}, "expired"),
        ({"reviewed_by": "a"}, "self_reviewed"),
    ],
)
async def test_each_rule_fires_on_its_case_alone(over: dict, finding: str) -> None:
    assert await _failing([_rule(**over)]) == {finding: ["r1"]}


async def test_overlap_names_both_rules() -> None:
    found = await _failing([_rule(), _rule(id="r2", chain_id="c2", valid_from=date(2026, 3, 1))])
    assert found == {"overlap": ["r1", "r2"]}


async def test_an_expired_charge_with_a_successor_is_fine() -> None:
    old = _rule(valid_until=date(2026, 5, 31))
    assert await _failing([old, _rule(id="r2", version=2, valid_from=date(2026, 6, 1))]) == {}


async def test_replaced_and_withdrawn_versions_are_not_judged() -> None:
    broken = _rule(source_title="", reviewed=False, reviewed_by=None)
    assert await _failing([broken, _rule(id="r2", version=2)]) == {}
    assert await _failing([_rule(source_title="", withdrawn=True)]) == {}


def test_severities_follow_the_specification() -> None:
    errors = {c.rule_id for c in LOCAL_CHARGES_RULES if c.severity == Severity.ERROR}
    assert errors == {
        f"local_charges.{name}" for name in ("source_required", "method_required", "overlap", "brackets_gap")
    }
    assert len(LOCAL_CHARGES_RULES) == 7
