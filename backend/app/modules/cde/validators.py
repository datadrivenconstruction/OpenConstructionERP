# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""CDE validation rules (rule set ``cde_naming``): document naming compliance.

The upload check refuses (block) or flags (warn) a name as it arrives. These rules
exist because names also reach the project without passing it: files stored before
the mask was set, a mask edited later, a folder given its own mask. They read one
payload built by :func:`app.modules.cde.naming_service.check_project`::

    {"naming": {"configured": bool, "mode", "mask", "checked", "valid", "compliance",
                "files": [{"kind", "id", "name", "valid", "mode", "violations", "suggestion"}]}}
"""

from __future__ import annotations

from typing import Any

from app.core.validation.engine import RuleResult, Severity, ValidationContext, rule_registry
from app.core.validation.money_rules import MoneyRule, section

CDE_NAMING_RULE_SET = "cde_naming"


class _NamingRule(MoneyRule):
    standard = "ISO19650"
    message_section = "cde_naming"


class NameMatchesMaskRule(_NamingRule):
    """Each stored file name and container code fits the mask in force where it sits."""

    rule_id = "cde_naming.name_matches_mask"
    name = "File name follows the project naming mask"
    description = "Document names and container codes match the project's (or their folder's) naming mask"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        naming = section(context, "naming")
        files = [f for f in naming.get("files") or [] if isinstance(f, dict)]
        if not files:
            return [self.ok("")]
        out: list[RuleResult] = []
        for f in files:
            ref = f"{f.get('kind')}:{f.get('id')}"
            if f.get("valid"):
                out.append(self.ok(ref))
                continue
            fields = ", ".join(sorted({str(v.get("field")) for v in f.get("violations") or [] if v.get("field")}))
            out.append(
                self.fail(
                    context,
                    "name_matches_mask",
                    ref=ref,
                    severity=Severity.ERROR if f.get("mode") == "block" else Severity.WARNING,
                    name=f.get("name") or "",
                    fields=fields or "-",
                    suggestion=f.get("suggestion") or "-",
                )
            )
        return out


class MaskConfiguredRule(_NamingRule):
    """A project that keeps documents in the CDE has agreed a naming mask."""

    rule_id = "cde_naming.mask_configured"
    name = "Project has a document naming mask"
    severity = Severity.WARNING
    description = "ISO 19650-2 expects an agreed information container naming convention"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        naming = section(context, "naming")
        if naming.get("configured"):
            return [self.ok("")]
        return [self.fail(context, "mask_configured", ref="")]


class OriginatorMatchesOrganisationRule(_NamingRule):
    """A container's originator code is the code of the organisation that owns it."""

    rule_id = "cde_naming.originator_matches_org"
    name = "Originator code matches the owning organisation"
    severity = Severity.WARNING
    description = "ISO 19650 originator field names the organisation producing the information container"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        naming = section(context, "naming")
        rows = [r for r in naming.get("originator_mismatches") or [] if isinstance(r, dict)]
        if not rows:
            return [self.ok("")]
        return [
            self.fail(
                context,
                "originator_matches_org",
                ref=f"container:{r.get('id')}",
                name=r.get("name") or "",
                originator=r.get("originator") or "-",
                org_code=r.get("org_code") or "",
            )
            for r in rows
        ]


CDE_NAMING_RULES = (NameMatchesMaskRule, MaskConfiguredRule, OriginatorMatchesOrganisationRule)


def register_cde_validation_rules() -> None:
    """Register the CDE naming rules with the platform rule registry (idempotent)."""
    for rule_class in CDE_NAMING_RULES:
        rule_registry.register(rule_class(), [CDE_NAMING_RULE_SET])


def payload(check: dict[str, Any] | None) -> dict[str, Any]:
    """The rule input for one project from :func:`check_project` (``None`` = no active mask)."""
    if check is None:
        return {"naming": {"configured": False, "files": []}}
    return {"naming": {**check, "configured": True}}


# Registered on import as well, like the platform rule modules; registration is idempotent.
register_cde_validation_rules()


__all__ = [
    "CDE_NAMING_RULES",
    "CDE_NAMING_RULE_SET",
    "payload",
    "register_cde_validation_rules",
]
