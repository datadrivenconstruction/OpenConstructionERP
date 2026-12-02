# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Site notice validation rules (rule set ``site_notices``).

Rules run over a plain dict context::

    {"notice": {"id", "status", "preset", "kind", "require_photo_evidence", "verified_by", "from_photos",
                "remarks": [{"ordinal", "status", "due_date", "evidence_count", <preset fields>}]}}

``metadata["today"]`` (ISO date) overrides the reference day for the overdue check.
"""

from __future__ import annotations

from typing import Any

from app.core.site_notice_presets import required_fields
from app.core.validation.engine import RuleResult, Severity, ValidationContext, rule_registry
from app.core.validation.money_rules import blank, section
from app.core.validation.quality_rules import QualityRule, parse_day, today_of

SITE_NOTICE_RULE_SET = "site_notices"
_LIVE = frozenset({"issued", "responded", "escalated"})
_SENT = _LIVE | {"closed"}


def _remarks(notice: dict[str, Any]) -> list[dict[str, Any]]:
    return [r for r in notice.get("remarks") or [] if isinstance(r, dict)]


class NoticeHasRemarksRule(QualityRule):
    """An issued notice lists at least one remark."""

    rule_id = "site_notices.has_remarks"
    name = "Issued notice lists its remarks"
    standard = SITE_NOTICE_RULE_SET
    description = "an issued notice requires at least one remark"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        notice = section(context, "notice")
        ref = str(notice.get("id", ""))
        if notice.get("status") in _SENT and not _remarks(notice):
            return [self.fail(context, "field_required_for_state", ref=ref, state="issued", field="remarks")]
        return [self.ok(ref)]


class NoticePresetFieldsRule(QualityRule):
    """Every remark of a sent notice carries the fields its country preset requires (e.g. the norm cited)."""

    rule_id = "site_notices.preset_fields"
    name = "Remarks carry the fields the country preset requires"
    standard = SITE_NOTICE_RULE_SET
    description = "fields required by the preset per notice kind, and a due date, on every remark"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        notice = section(context, "notice")
        ref = str(notice.get("id", ""))
        if notice.get("status") not in _SENT:
            return [self.ok(ref)]
        needed = ("due_date", *required_fields(notice.get("preset"), str(notice.get("kind") or "")))
        out = [
            self.fail(context, "field_required_for_state", ref=f"{ref}#{r.get('ordinal')}", state="issued", field=f)
            for r in _remarks(notice)
            for f in needed
            if blank(r.get(f))
        ]
        return out or [self.ok(ref)]


class NoticeClosureEvidenceRule(QualityRule):
    """A verified remark has photo evidence when the notice requires it."""

    rule_id = "site_notices.closure_evidence"
    name = "Verified remark has photo evidence"
    standard = SITE_NOTICE_RULE_SET
    description = "with require_photo_evidence a verified remark needs at least one evidence photo"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        notice = section(context, "notice")
        ref = str(notice.get("id", ""))
        if not notice.get("require_photo_evidence"):
            return [self.ok(ref)]
        out = [
            self.fail(
                context, "field_required_for_state", ref=f"{ref}#{r.get('ordinal')}", state="verified", field="evidence"
            )
            for r in _remarks(notice)
            if r.get("status") == "verified" and not int(r.get("evidence_count") or 0)
        ]
        return out or [self.ok(ref)]


class NoticeClosureVerifiedRule(QualityRule):
    """A closed notice names who verified it."""

    rule_id = "site_notices.closure_verified"
    name = "Closed notice names its verifier"
    standard = SITE_NOTICE_RULE_SET
    severity = Severity.WARNING
    description = "status closed requires verified_by"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        notice = section(context, "notice")
        ref = str(notice.get("id", ""))
        if notice.get("status") == "closed" and blank(notice.get("verified_by")):
            return [self.fail(context, "field_required_for_state", ref=ref, state="closed", field="verified_by")]
        return [self.ok(ref)]


class NoticeNotOverdueRule(QualityRule):
    """No unanswered remark of a live notice is past its due date."""

    rule_id = "site_notices.not_overdue"
    name = "Notice remarks are not overdue"
    standard = SITE_NOTICE_RULE_SET
    severity = Severity.WARNING
    description = "an open remark after its due_date is overdue"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        notice = section(context, "notice")
        ref = str(notice.get("id", ""))
        status = str(notice.get("status", ""))
        if status not in _LIVE:
            return [self.ok(ref)]
        today = today_of(context)
        out = []
        for r in _remarks(notice):
            due = parse_day(r.get("due_date"))
            if due is not None and r.get("status") == "open" and due < today:
                out.append(
                    self.fail(context, "overdue", ref=f"{ref}#{r.get('ordinal')}", status=status, date=due.isoformat())
                )
        return out or [self.ok(ref)]


class PhotoDraftCitesNormRule(QualityRule):
    """A notice drafted from photos cites a requirement on every remark before it is sent."""

    rule_id = "site_notices.photo_draft_norm"
    name = "Notice drafted from photos cites its requirements"
    standard = SITE_NOTICE_RULE_SET
    severity = Severity.WARNING
    description = "a remark proposed from a photo should cite the clause it breaches before the notice is issued"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        notice = section(context, "notice")
        ref = str(notice.get("id", ""))
        if not notice.get("from_photos") or notice.get("status") not in _SENT:
            return [self.ok(ref)]
        out = [
            self.fail(
                context, "field_required_for_state", ref=f"{ref}#{r.get('ordinal')}", state="issued", field="norm_ref"
            )
            for r in _remarks(notice)
            if blank(r.get("norm_ref"))
        ]
        return out or [self.ok(ref)]


SITE_NOTICE_RULES = (
    NoticeHasRemarksRule,
    NoticePresetFieldsRule,
    NoticeClosureEvidenceRule,
    NoticeClosureVerifiedRule,
    NoticeNotOverdueRule,
    PhotoDraftCitesNormRule,
)


def register_site_notice_validation_rules() -> None:
    """Register the site notice rules with the platform rule registry."""
    for rule_class in SITE_NOTICE_RULES:
        rule_registry.register(rule_class(), [SITE_NOTICE_RULE_SET])


def notice_state(notice: Any) -> dict[str, Any]:
    """The rule context of a stored notice."""
    return {
        "id": str(notice.id),
        "status": notice.status,
        "preset": notice.preset,
        "kind": notice.kind,
        "require_photo_evidence": bool(notice.require_photo_evidence),
        "verified_by": notice.verified_by,
        "from_photos": bool((getattr(notice, "metadata_", None) or {}).get("from_photos")),
        "remarks": [
            {
                "ordinal": r.ordinal,
                "status": r.status,
                "due_date": r.due_date.isoformat() if r.due_date else None,
                "description": r.description,
                "location": r.location,
                "norm_ref": r.norm_ref,
                "required_action": r.required_action,
                "evidence_count": len(r.evidence or []),
            }
            for r in notice.remarks or []
        ],
    }


__all__ = [
    "SITE_NOTICE_RULES",
    "SITE_NOTICE_RULE_SET",
    "notice_state",
    "register_site_notice_validation_rules",
]
