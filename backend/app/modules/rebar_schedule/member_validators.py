# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Validation rules for one reinforced member (rule set ``rebar_member``).

Each rule reads the dict built by ``RebarMemberService.page``: ``{"name", "length_mm",
"layout": tie_layout() | None, "tie_checks": [...], "drawing": {"state", "number",
"revision", "current_revision"}}``.

* ``rebar_member.tie_count_matches_zones`` (WARNING): the schedule holds the ties the zones need.
* ``rebar_member.zones_divide_evenly`` (WARNING): a zone length is a multiple of its spacing.
* ``rebar_member.zones_cover_height`` (WARNING): the zones add up to the length of the member.
* ``rebar_member.drawing_current`` (WARNING): the drawing revision used is still the current one.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from app.core.validation.engine import (
    RuleCategory,
    RuleResult,
    Severity,
    ValidationContext,
    ValidationRule,
    rule_registry,
)

RULE_SET = "rebar_member"


def _data(context: ValidationContext) -> dict[str, Any]:
    return context.data if isinstance(context.data, dict) else {}


def _plain(value: Decimal) -> str:
    return f"{value.normalize():f}"


class _Rule(ValidationRule):
    standard = RULE_SET
    severity = Severity.WARNING
    category = RuleCategory.CONSISTENCY

    def _result(self, data: dict[str, Any], passed: bool, message: str, **details: Any) -> RuleResult:
        return RuleResult(
            rule_id=self.rule_id,
            rule_name=self.name,
            severity=self.severity,
            category=self.category,
            passed=passed,
            message="OK" if passed else message,
            element_ref=str(data.get("name") or ""),
            details={k: _plain(v) if isinstance(v, Decimal) else v for k, v in details.items()},
        )


class TieCountMatchesZonesRule(_Rule):
    rule_id = "rebar_member.tie_count_matches_zones"
    name = "Tie count matches the tie zones"
    description = "The bars per member of each tie bar mark equal the ties the zones need"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        data = _data(context)
        out = []
        for check in data.get("tie_checks") or []:
            diff = check["difference"]
            word = "missing" if diff < 0 else "too many"
            out.append(
                self._result(
                    data,
                    diff == 0,
                    f"Tie {check['bar_mark']}: the zones need {check['expected']} per member, "
                    f"the schedule has {check['scheduled']}, {abs(diff)} {word}",
                    **check,
                )
            )
        return out


class ZonesDivideEvenlyRule(_Rule):
    rule_id = "rebar_member.zones_divide_evenly"
    name = "Tie zones divide evenly"
    description = "The length of each tie zone is a multiple of its spacing"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        data = _data(context)
        layout = data.get("layout") or {}
        return [
            self._result(
                data,
                zone["even"],
                f"Zone {index}: {_plain(zone['length_mm'])} mm is not a multiple of {_plain(zone['spacing_mm'])} mm; "
                f"counted as {zone['spaces']} spaces of {_plain(zone['actual_spacing_mm'])} mm",
                zone=index,
                **zone,
            )
            for index, zone in enumerate(layout.get("zones") or [], 1)
        ]


class ZonesCoverHeightRule(_Rule):
    rule_id = "rebar_member.zones_cover_height"
    name = "Tie zones cover the member"
    category = RuleCategory.COMPLETENESS
    description = "The tie zones add up to the length of the member"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        data = _data(context)
        layout, length = data.get("layout"), data.get("length_mm")
        if layout is None or length is None:
            return []
        total = layout["total_length_mm"]
        return [
            self._result(
                data,
                total == length,
                f"The tie zones add up to {_plain(total)} mm, the member is {_plain(length)} mm long",
                zones_mm=total,
                length_mm=length,
            )
        ]


class DrawingCurrentRule(_Rule):
    rule_id = "rebar_member.drawing_current"
    name = "Drawing revision is current"
    description = "The drawing revision the member was taken from has not been replaced"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        data = _data(context)
        drawing = data.get("drawing") or {}
        if drawing.get("state") not in ("current", "changed"):
            return []
        used, now = drawing.get("revision") or "-", drawing.get("current_revision") or "-"
        return [
            self._result(
                data,
                drawing["state"] == "current",
                f"Drawing {drawing.get('number') or '-'} has changed: the member uses revision {used}, current is {now}",
                number=drawing.get("number"),
                revision=drawing.get("revision"),
                current_revision=drawing.get("current_revision"),
            )
        ]


RULE_CLASSES: tuple[type[ValidationRule], ...] = (
    TieCountMatchesZonesRule,
    ZonesDivideEvenlyRule,
    ZonesCoverHeightRule,
    DrawingCurrentRule,
)
RULES: tuple[ValidationRule, ...] = tuple(rule() for rule in RULE_CLASSES)


def register_member_rules() -> None:
    """Register the ``rebar_member`` rule set."""
    for rule in RULES:
        rule_registry.register(rule, [RULE_SET])
