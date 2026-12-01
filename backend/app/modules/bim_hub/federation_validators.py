# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Validation rules for a federation used as a coordination workspace.

* ``federation.has_models`` - a federation with no models coordinates nothing.
* ``federation.members_aligned`` - a member whose box sits far from the set or
  has no box at all cannot be coordinated against the others.
* ``federation.no_stale_pin`` - a member pinned to a model while a newer CDE
  revision has been waiting longer than the allowed number of days.

All are WARNING: they inform the coordinator and never block work. The
threshold comes from ``context.metadata["stale_pin_days"]`` (default 14).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from app.core.validation.engine import (
    RuleCategory,
    RuleResult,
    Severity,
    ValidationContext,
    ValidationRule,
    rule_registry,
)

FEDERATION_RULE_SET = "federation"
DEFAULT_STALE_PIN_DAYS = 14


def _members(context: ValidationContext) -> list[dict[str, Any]]:
    data = context.data if isinstance(context.data, dict) else {}
    return [m for m in data.get("members") or [] if isinstance(m, dict)]


def _result(rule: ValidationRule, passed: bool, message: str, ref: str | None = None, **details: Any) -> RuleResult:
    return RuleResult(
        rule_id=rule.rule_id,
        rule_name=rule.name,
        severity=rule.severity,
        category=rule.category,
        passed=passed,
        message=message,
        element_ref=ref,
        details=details,
    )


class FederationHasModels(ValidationRule):
    rule_id = "federation.has_models"
    name = "Federation Has Models"
    standard = FEDERATION_RULE_SET
    severity = Severity.WARNING
    category = RuleCategory.COMPLETENESS
    description = "A federation needs at least one model to coordinate."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        count = len(_members(context))
        if count:
            return [_result(self, True, "OK")]
        return [_result(self, False, "The federation has no models", member_count=0)]


class FederationMembersAligned(ValidationRule):
    rule_id = "federation.members_aligned"
    name = "Federation Members Share an Origin"
    standard = FEDERATION_RULE_SET
    severity = Severity.WARNING
    category = RuleCategory.CONSISTENCY
    description = "Flags members that sit far from the set, differ wildly in size or have no bounding box."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        results: list[RuleResult] = []
        for m in _members(context):
            flags = [str(f) for f in m.get("alignment_flags") or []]
            name = str(m.get("model_name") or m.get("bim_model_id") or "")
            if flags:
                results.append(
                    _result(
                        self,
                        False,
                        f"{name} may be misaligned ({', '.join(f.replace('_', ' ') for f in flags)})",
                        str(m.get("bim_model_id") or ""),
                        flags=flags,
                        offset_from_set_m=m.get("offset_from_set_m"),
                    )
                )
            else:
                results.append(_result(self, True, "OK", str(m.get("bim_model_id") or "")))
        return results


class FederationNoStalePin(ValidationRule):
    rule_id = "federation.no_stale_pin"
    name = "Federation Member Is Not on a Superseded Revision"
    standard = FEDERATION_RULE_SET
    severity = Severity.WARNING
    category = RuleCategory.QUALITY
    description = "Flags members that stayed on an older revision for more than the allowed days."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        limit = int((context.metadata or {}).get("stale_pin_days") or DEFAULT_STALE_PIN_DAYS)
        now = (context.metadata or {}).get("now") or datetime.now(UTC)
        results: list[RuleResult] = []
        for m in _members(context):
            notice = m.get("update_notice") or {}
            raw = notice.get("detected_at") if isinstance(notice, dict) else None
            ref = str(m.get("bim_model_id") or "")
            if not raw:
                results.append(_result(self, True, "OK", ref))
                continue
            try:
                since = datetime.fromisoformat(str(raw))
            except ValueError:
                results.append(_result(self, True, "OK", ref))
                continue
            if since.tzinfo is None:
                since = since.replace(tzinfo=UTC)
            days = (now - since).days
            name = str(m.get("model_name") or ref)
            if days > limit:
                results.append(
                    _result(
                        self,
                        False,
                        f"{name} has been on a superseded revision for {days} days",
                        ref,
                        days=days,
                        limit_days=limit,
                        revision_code=notice.get("revision_code"),
                    )
                )
            else:
                results.append(_result(self, True, "OK", ref))
        return results


FEDERATION_RULES = (FederationHasModels, FederationMembersAligned, FederationNoStalePin)


def register_federation_rules() -> None:
    """Idempotently register the federation rules."""
    for rule_class in FEDERATION_RULES:
        rule_registry.register(rule_class(), [FEDERATION_RULE_SET])


__all__ = ["FEDERATION_RULE_SET", "FEDERATION_RULES", "register_federation_rules"]
