# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Issue anchor validation rules (rule set ``issue_anchors``).

Rules run over a plain dict context built by
:meth:`IssueAnchorService.validate_for_write`::

    {"anchor": {"sheet": {...} | None, "model": {...} | None,
                "resolution": {"document_exists", "version_exists", "model_exists",
                               "missing_element_ids", "current_document_id", ...}}}

An anchor to a deleted sheet, file version or model, or to elements that are no
longer in the model, is refused; a pin on a superseded revision is flagged.
"""

from __future__ import annotations

from app.core.validation.engine import RuleResult, Severity, ValidationContext, rule_registry
from app.core.validation.money_rules import section
from app.core.validation.quality_rules import QualityRule

ISSUE_ANCHOR_RULE_SET = "issue_anchors"


class _AnchorRule(QualityRule):
    message_section = "issue_anchors"
    standard = ISSUE_ANCHOR_RULE_SET


def _parts(context: ValidationContext) -> tuple[dict, dict, dict, dict]:
    anchor = section(context, "anchor")
    return (
        anchor,
        anchor.get("sheet") or {},
        anchor.get("model") or {},
        anchor.get("resolution") or {},
    )


class AnchorSheetExistsRule(_AnchorRule):
    """A sheet anchor points at a document and file version that still exist."""

    rule_id = "issue_anchors.sheet_exists"
    name = "Anchored sheet and file version exist"
    description = "the anchored document and file version must not be deleted"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        _, sheet, _, res = _parts(context)
        ref = str(sheet.get("document_id", ""))
        if not sheet:
            return [self.ok(ref)]
        if res.get("document_exists") is False:
            return [self.fail(context, "sheet_missing", ref=ref, document=ref)]
        if res.get("version_exists") is False:
            version = str(sheet.get("file_version_id", ""))
            return [self.fail(context, "version_missing", ref=ref, version=version)]
        return [self.ok(ref)]


class AnchorModelElementsExistRule(_AnchorRule):
    """A model anchor points at a model and elements that still exist."""

    rule_id = "issue_anchors.model_elements_exist"
    name = "Anchored model and elements exist"
    description = "the anchored model must exist and contain every anchored element"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        _, _, model, res = _parts(context)
        ref = str(model.get("bim_model_id", ""))
        if not model:
            return [self.ok(ref)]
        if res.get("model_exists") is False:
            return [self.fail(context, "model_missing", ref=ref, model=ref)]
        missing = res.get("missing_element_ids") or []
        if missing:
            return [self.fail(context, "elements_missing", ref=ref, count=len(missing), first=str(missing[0]))]
        return [self.ok(ref)]


class AnchorOnCurrentRevisionRule(_AnchorRule):
    """A new pin goes on the current revision of the sheet."""

    rule_id = "issue_anchors.sheet_current_revision"
    name = "Pin is on the current revision"
    severity = Severity.WARNING
    description = "a pin raised on a superseded revision may point at changed content"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        _, sheet, _, res = _parts(context)
        ref = str(sheet.get("document_id", ""))
        current = res.get("current_document_id")
        if sheet and current and current != ref:
            return [self.fail(context, "sheet_superseded", ref=ref, revision=str(sheet.get("revision_code") or ""))]
        return [self.ok(ref)]


ISSUE_ANCHOR_RULES = (AnchorSheetExistsRule, AnchorModelElementsExistRule, AnchorOnCurrentRevisionRule)


def register_issue_anchor_validation_rules() -> None:
    """Register the issue anchor rules with the platform rule registry."""
    for rule_class in ISSUE_ANCHOR_RULES:
        rule_registry.register(rule_class(), [ISSUE_ANCHOR_RULE_SET])


__all__ = ["ISSUE_ANCHOR_RULES", "ISSUE_ANCHOR_RULE_SET", "register_issue_anchor_validation_rules"]
