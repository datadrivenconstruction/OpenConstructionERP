# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Location validation rules (rule set ``locations``).

Rules judge the location being written::

    {"location": {"code", "kind", "parent_kind", "polygon", "duplicate_code"}}

* ``locations.hierarchy_order`` (ERROR): a location sits deeper than its parent (a zone is never above a level).
* ``locations.polygon_valid`` (ERROR): a sheet outline has at least three points, all within the page (0..1).
* ``locations.code_unique`` (ERROR): a code is used once per project.
"""

from __future__ import annotations

from app.core.validation.control_rules import ControlRule
from app.core.validation.engine import RuleResult, ValidationContext, rule_registry
from app.core.validation.money_rules import section
from app.modules.locations.models import KIND_RANK


class HierarchyOrderRule(ControlRule):
    rule_id = "locations.hierarchy_order"
    name = "Location sits below a coarser parent"
    standard = "locations"
    description = "Site > building > level > zone > room / grid area; a child is always finer than its parent"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        loc = section(context, "location")
        ref = str(loc.get("code", ""))
        parent_kind, kind = loc.get("parent_kind"), loc.get("kind")
        if not parent_kind or not kind:
            return [self.ok(ref)]
        if KIND_RANK.get(str(kind), 99) > KIND_RANK.get(str(parent_kind), -1):
            return [self.ok(ref)]
        return [self.fail(context, "location_hierarchy", ref=ref, kind=kind, parent_kind=parent_kind)]


class PolygonValidRule(ControlRule):
    rule_id = "locations.polygon_valid"
    name = "Sheet outline is a polygon on the page"
    standard = "locations"
    description = "At least three points, each within the normalised page (0..1)"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        loc = section(context, "location")
        ref = str(loc.get("code", ""))
        polygon = loc.get("polygon")
        if polygon is None or polygon == []:
            return [self.ok(ref)]
        try:
            points = [(float(p[0]), float(p[1])) for p in polygon]
        except (TypeError, ValueError, IndexError):
            return [self.fail(context, "location_polygon", ref=ref, points=0)]
        if len(points) < 3 or any(not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0) for x, y in points):
            return [self.fail(context, "location_polygon", ref=ref, points=len(points))]
        return [self.ok(ref)]


class CodeUniqueRule(ControlRule):
    rule_id = "locations.code_unique"
    name = "Location code is unique in the project"
    standard = "locations"
    description = "Codes identify locations on drawings, in registers and in exports"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        loc = section(context, "location")
        ref = str(loc.get("code", ""))
        if loc.get("duplicate_code"):
            return [self.fail(context, "location_code_taken", ref=ref, code=ref)]
        return [self.ok(ref)]


LOCATIONS_RULE_SET = "locations"
LOCATIONS_RULES = (HierarchyOrderRule, PolygonValidRule, CodeUniqueRule)


def register_locations_validation_rules() -> None:
    """Register the location rules with the platform rule registry."""
    for rule_class in LOCATIONS_RULES:
        rule_registry.register(rule_class(), [LOCATIONS_RULE_SET])
