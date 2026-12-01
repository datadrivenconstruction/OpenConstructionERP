# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Signed file link validation rules (rule set ``file_links``).

Rules read the mint snapshot built by :func:`app.modules.file_links.service.signed_url`
(keys: ``audience``, ``disposition``, ``expires_in``, ``one_time``); they touch no database.

* ``file_links.ttl_within_limit`` - ERROR. A link may live at most seven days.
* ``file_links.external_short_lived`` - WARNING. A guest or share-link audience link
  that is reusable and lives longer than a day.
"""

from __future__ import annotations

from typing import Any

from app.core.signed_urls import MAX_TTL_SECONDS
from app.core.validation.engine import (
    RuleCategory,
    RuleResult,
    Severity,
    ValidationContext,
    ValidationRule,
    rule_registry,
)

RULE_SET = "file_links"
_EXTERNAL = frozenset({"guest", "share_link"})


def _data(context: ValidationContext) -> dict[str, Any]:
    return context.data if isinstance(context.data, dict) else {}


def _result(rule: ValidationRule, passed: bool, message: str) -> RuleResult:
    return RuleResult(
        rule_id=rule.rule_id,
        rule_name=rule.name,
        severity=rule.severity,
        category=rule.category,
        passed=passed,
        message=message,
    )


class TtlWithinLimit(ValidationRule):
    """Snapshot key: ``expires_in`` (seconds, None means the default)."""

    rule_id = "file_links.ttl_within_limit"
    name = "Signed Link Lifetime Is Bounded"
    standard = "universal"
    severity = Severity.ERROR
    category = RuleCategory.COMPLIANCE
    description = "A signed file link may live at most seven days."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        ttl = _data(context).get("expires_in")
        if ttl is None:
            return []
        ok = 0 < int(ttl) <= MAX_TTL_SECONDS
        return [_result(self, ok, "OK" if ok else f"Link lifetime must be between 1 and {MAX_TTL_SECONDS} seconds.")]


class ExternalShortLived(ValidationRule):
    """Snapshot keys: ``audience``, ``expires_in``, ``one_time``."""

    rule_id = "file_links.external_short_lived"
    name = "External Links Stay Short Or Single Use"
    standard = "universal"
    severity = Severity.WARNING
    category = RuleCategory.QUALITY
    description = "A reusable link for an outside recipient should not live longer than a day."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        d = _data(context)
        if d.get("audience") not in _EXTERNAL or d.get("one_time"):
            return []
        ok = int(d.get("expires_in") or 0) <= 86400
        return [_result(self, ok, "OK" if ok else "Reusable external link lives longer than a day.")]


_RULES: tuple[ValidationRule, ...] = (TtlWithinLimit(), ExternalShortLived())


def register_file_links_rules() -> None:
    """Register the rules with the core registry (idempotent)."""
    for rule in _RULES:
        rule_registry.register(rule, [RULE_SET])
