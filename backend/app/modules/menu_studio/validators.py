# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Menu Studio validation rules.

All rules register under the ``menu_studio`` rule set and read one payload:
``{"menu": <oe.menu/1 document as a dict>}``. ERROR rules block a publish or an
import; WARNING rules come back with the result and name what was skipped.

* ``menu_studio.schema_known``      - ERROR. The document is ``oe.menu/1``.
* ``menu_studio.core_present``      - ERROR. Dashboard and Projects stay in the menu.
* ``menu_studio.routes_unique``     - ERROR. A route sits in the menu once.
* ``menu_studio.label_length``      - ERROR. Local names are at most 40 characters.
* ``menu_studio.roles_known``       - ERROR. Role views name known job roles.
* ``menu_studio.modules_known``     - WARNING. Rows of unknown modules are skipped.
* ``menu_studio.roles_only_narrow`` - WARNING. A role view cannot add rows; adds are dropped.
* ``menu_studio.menu_size``         - WARNING. Over 30 rows people stop finding things.
"""

from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.core.validation.engine import (
    RuleCategory,
    RuleResult,
    Severity,
    ValidationContext,
    ValidationRule,
    rule_registry,
)
from app.modules.menu_studio.schemas import MENU_ROLES, MENU_SCHEMA

logger = logging.getLogger(__name__)

MENU_STUDIO_RULE_SET = "menu_studio"
MAX_LABEL_CHARS = 40
COMFORTABLE_ROWS = 30
#: Routes that always stay in a company menu (Dashboard, Projects).
CORE_ROUTES: tuple[str, ...] = ("/", "/projects")


@lru_cache(maxsize=1)
def known_module_keys() -> frozenset[str]:
    """Module keys the menu may name: installed module folders plus the onboarding catalogue."""
    from app.core.onboarding_presets import _ALL_MODULES

    here = Path(__file__).resolve().parent.parent
    folders = {p.name for p in here.iterdir() if p.is_dir() and (p / "manifest.py").is_file()}
    return frozenset(folders | set(_ALL_MODULES))


def _menu(context: ValidationContext) -> dict[str, Any]:
    data = context.data
    if isinstance(data, dict) and isinstance(data.get("menu"), dict):
        return data["menu"]
    return {}


def _items(menu: dict[str, Any]) -> list[dict[str, Any]]:
    return [i for i in menu.get("items") or [] if isinstance(i, dict)]


def _result(
    rule: ValidationRule,
    passed: bool,
    message: str,
    *,
    suggestion: str | None = None,
    details: dict[str, Any] | None = None,
) -> RuleResult:
    return RuleResult(
        rule_id=rule.rule_id,
        rule_name=rule.name,
        severity=rule.severity,
        category=rule.category,
        passed=passed,
        message=message,
        element_ref="company menu",
        details=details or {},
        suggestion=suggestion,
    )


class MenuSchemaKnown(ValidationRule):
    """Only a known schema version can be read safely."""

    rule_id = "menu_studio.schema_known"
    name = "Menu document has a known schema"
    standard = "universal"
    severity = Severity.ERROR
    category = RuleCategory.STRUCTURE
    description = "A menu written for another schema version may mean something else"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        schema = str(_menu(context).get("schema") or "")
        if schema == MENU_SCHEMA:
            return [_result(self, True, f"Schema {schema}")]
        return [
            _result(
                self,
                False,
                f"Unknown menu schema {schema!r}; expected {MENU_SCHEMA}",
                suggestion="Export the menu again from a current version",
                details={"schema": schema},
            )
        ]


class MenuCorePresent(ValidationRule):
    """Dashboard and Projects are the way back; a menu without them strands people."""

    rule_id = "menu_studio.core_present"
    name = "Core rows stay in the menu"
    standard = "universal"
    severity = Severity.ERROR
    category = RuleCategory.COMPLETENESS
    description = "Dashboard and Projects must stay in every company menu"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        routes = {str(i.get("route")) for i in _items(_menu(context))}
        missing = [r for r in CORE_ROUTES if r not in routes]
        if not missing:
            return [_result(self, True, "Dashboard and Projects are in the menu")]
        return [
            _result(
                self,
                False,
                f"Core rows missing: {', '.join(missing)}",
                suggestion="Keep Dashboard and Projects in the menu",
                details={"missing": missing},
            )
        ]


class MenuRoutesUnique(ValidationRule):
    """A route listed twice would render two identical rows."""

    rule_id = "menu_studio.routes_unique"
    name = "Each row is in the menu once"
    standard = "universal"
    severity = Severity.ERROR
    category = RuleCategory.CONSISTENCY
    description = "The same route in two places makes the order ambiguous"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        seen: set[str] = set()
        dupes: list[str] = []
        for item in _items(_menu(context)):
            route = str(item.get("route"))
            if route in seen and route not in dupes:
                dupes.append(route)
            seen.add(route)
        if not dupes:
            return [_result(self, True, "No route appears twice")]
        return [_result(self, False, f"Routes listed twice: {', '.join(dupes)}", details={"routes": dupes})]


class MenuLabelLength(ValidationRule):
    """A long local name breaks the sidebar width."""

    rule_id = "menu_studio.label_length"
    name = "Local names fit the sidebar"
    standard = "universal"
    severity = Severity.ERROR
    category = RuleCategory.CONSISTENCY
    description = f"Row and section names are at most {MAX_LABEL_CHARS} characters"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        menu = _menu(context)
        long: list[str] = []
        labels = menu.get("labels") if isinstance(menu.get("labels"), dict) else {}
        for route, per_locale in labels.items():
            if isinstance(per_locale, dict):
                long += [f"{route} ({loc})" for loc, v in per_locale.items() if len(str(v)) > MAX_LABEL_CHARS]
        for group in menu.get("groups") or []:
            if isinstance(group, dict) and isinstance(group.get("labels"), dict):
                long += [
                    f"{group.get('id')} ({loc})" for loc, v in group["labels"].items() if len(str(v)) > MAX_LABEL_CHARS
                ]
        if not long:
            return [_result(self, True, "Every local name fits")]
        return [
            _result(
                self,
                False,
                f"Names longer than {MAX_LABEL_CHARS} characters: {', '.join(long)}",
                suggestion="Shorten the name",
                details={"labels": long},
            )
        ]


class MenuRolesKnown(ValidationRule):
    """A role view for a role nobody can pick is dead weight that looks live."""

    rule_id = "menu_studio.roles_known"
    name = "Role views name known roles"
    standard = "universal"
    severity = Severity.ERROR
    category = RuleCategory.CONSISTENCY
    description = f"Roles: {', '.join(MENU_ROLES)}"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        roles = _menu(context).get("roles")
        unknown = sorted(r for r in (roles or {}) if r not in MENU_ROLES) if isinstance(roles, dict) else []
        if not unknown:
            return [_result(self, True, "Every role view names a known role")]
        return [
            _result(
                self,
                False,
                f"Unknown roles: {', '.join(unknown)}",
                suggestion=f"Use one of {', '.join(MENU_ROLES)}",
                details={"roles": unknown},
            )
        ]


class MenuModulesKnown(ValidationRule):
    """Rows naming a module this install does not have are skipped, not kept as dead rows."""

    rule_id = "menu_studio.modules_known"
    name = "Rows name installed modules"
    standard = "universal"
    severity = Severity.WARNING
    category = RuleCategory.CONSISTENCY
    description = "A menu imported from another install may name modules this one lacks"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        known = known_module_keys()
        unknown = [
            str(i.get("route")) for i in _items(_menu(context)) if i.get("module") and str(i.get("module")) not in known
        ]
        if not unknown:
            return [_result(self, True, "Every row names an installed module")]
        return [
            _result(
                self,
                False,
                f"Rows of unknown modules skipped: {', '.join(unknown)}",
                details={"routes": unknown},
            )
        ]


class MenuRolesOnlyNarrow(ValidationRule):
    """A role view only narrows the company menu (founder decision); adds are dropped."""

    rule_id = "menu_studio.roles_only_narrow"
    name = "Role views only narrow the menu"
    standard = "universal"
    severity = Severity.WARNING
    category = RuleCategory.CONSISTENCY
    description = "A role sees a subset of the company menu, never more"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        roles = _menu(context).get("roles")
        adding = (
            sorted(r for r, o in (roles or {}).items() if isinstance(o, dict) and o.get("add"))
            if isinstance(roles, dict)
            else []
        )
        if not adding:
            return [_result(self, True, "Role views only remove rows")]
        return [
            _result(
                self,
                False,
                f"Rows added by role views were dropped: {', '.join(adding)}",
                suggestion="Add the row to the company menu instead",
                details={"roles": adding},
            )
        ]


class MenuSize(ValidationRule):
    """Long menus hide what people need; suggest grouping or More modules."""

    rule_id = "menu_studio.menu_size"
    name = "Menu stays short enough to scan"
    standard = "universal"
    severity = Severity.WARNING
    category = RuleCategory.COMPLETENESS
    description = f"Over {COMFORTABLE_ROWS} rows people find things more slowly"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        n = len(_items(_menu(context)))
        if n <= COMFORTABLE_ROWS:
            return [_result(self, True, f"{n} rows")]
        return [
            _result(
                self,
                False,
                f"The menu has {n} rows",
                suggestion="Move rarely used modules to More modules",
                details={"rows": n},
            )
        ]


_RULES: tuple[type[ValidationRule], ...] = (
    MenuSchemaKnown,
    MenuCorePresent,
    MenuRoutesUnique,
    MenuLabelLength,
    MenuRolesKnown,
    MenuModulesKnown,
    MenuRolesOnlyNarrow,
    MenuSize,
)


def register_menu_studio_rules() -> None:
    """Register every Menu Studio rule; idempotent (the registry overwrites by id)."""
    for rule_cls in _RULES:
        rule_registry.register(rule_cls(), [MENU_STUDIO_RULE_SET])
    logger.debug("Registered %d menu studio validation rules", len(_RULES))


register_menu_studio_rules()


async def check_menu(menu: dict[str, Any]) -> list[RuleResult]:
    """Run every Menu Studio rule on one document and return the failing results."""
    context = ValidationContext(data={"menu": menu})
    failing: list[RuleResult] = []
    for rule_cls in _RULES:
        failing.extend(r for r in await rule_cls().validate(context) if not r.passed)
    return failing


def pack_template_unknown_modules(modules: list[str]) -> list[str]:
    """Modules a pack template names that this install does not know (must be empty)."""
    known = known_module_keys()
    return [m for m in modules if m not in known]
