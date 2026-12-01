# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Opening request validation rules (rule set ``openings``).

Rules run over a plain dict context built by the service::

    {"opening": {"id", "status", "shape", "width_mm", "height_mm", "diameter_mm", "clearance_mm",
                 "host_thickness_mm", "host_element_type", "host_fire_rating", "fire_rating_required",
                 "firestop_required", "decision_note", "due_date"}}

``metadata["today"]`` (ISO date) overrides the reference day for the overdue check.
"""

from __future__ import annotations

from decimal import Decimal

from app.core.validation.engine import RuleCategory, RuleResult, Severity, ValidationContext, rule_registry
from app.core.validation.money_rules import blank, section, to_dec
from app.core.validation.quality_rules import QualityRule, parse_day, today_of

OPENINGS_RULE_SET = "openings"

#: Statuses past the draft: the request is in front of the host discipline.
SUBMITTED_STATUSES = frozenset({"submitted", "under_review", "approved", "approved_with_changes", "built", "verified"})
#: Statuses in which the host discipline still owes a decision.
AWAITING_DECISION = frozenset({"submitted", "under_review"})

#: Plausible range of a single opening dimension and of a host thickness (mm).
MIN_OPENING_MM = Decimal("10")
MAX_OPENING_MM = Decimal("6000")
MIN_HOST_MM = Decimal("40")
MAX_HOST_MM = Decimal("3000")
#: A hole through a beam deeper than this share of the beam depth needs a structural check.
BEAM_DEPTH_RATIO = Decimal("0.4")


def _dims(opening: dict) -> list[Decimal]:
    if opening.get("shape") == "round":
        names = ("diameter_mm",)
    else:
        names = ("width_mm", "height_mm")
    return [d for d in (to_dec(opening.get(n)) for n in names) if d is not None]


def _gross(opening: dict) -> Decimal | None:
    """The cut size across the host's depth direction: the largest dimension plus clearance on both sides."""
    dims = _dims(opening)
    if not dims:
        return None
    clearance = to_dec(opening.get("clearance_mm")) or Decimal("0")
    return max(dims) + 2 * clearance


class OpeningRule(QualityRule):
    """Base: messages come from the ``openings`` section, the rest from ``quality``."""

    message_section = "openings"
    standard = OPENINGS_RULE_SET


class OpeningSizeRequiredRule(OpeningRule):
    """A submitted request states its size."""

    rule_id = "openings.size_required"
    name = "Submitted opening states its size"
    category = RuleCategory.COMPLETENESS
    description = "rect needs width_mm and height_mm, round needs diameter_mm, once submitted"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        opening = section(context, "opening")
        ref = str(opening.get("id", ""))
        if opening.get("status") not in SUBMITTED_STATUSES:
            return [self.ok(ref)]
        need = 1 if opening.get("shape") == "round" else 2
        if len([d for d in _dims(opening) if d > 0]) < need:
            return [self.fail(context, "size_missing", ref=ref, shape=opening.get("shape") or "rect")]
        return [self.ok(ref)]


class OpeningSizePlausibleRule(OpeningRule):
    """Sizes and host thickness are in a plausible range, and a beam is not cut through most of its depth."""

    rule_id = "openings.size_plausible"
    name = "Opening size is plausible for its host"
    severity = Severity.WARNING
    category = RuleCategory.CONSISTENCY
    description = "dimensions within 10-6000 mm, host thickness within 40-3000 mm, beam holes under 40 % of depth"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        opening = section(context, "opening")
        ref = str(opening.get("id", ""))
        out: list[RuleResult] = []
        for value in _dims(opening):
            if value < MIN_OPENING_MM or value > MAX_OPENING_MM:
                out.append(self.fail(context, "size_implausible", ref=ref, value=value, unit="mm"))
                break
        thickness = to_dec(opening.get("host_thickness_mm"))
        if thickness is not None and (thickness < MIN_HOST_MM or thickness > MAX_HOST_MM):
            out.append(self.fail(context, "host_thickness_implausible", ref=ref, value=thickness, unit="mm"))
        gross = _gross(opening)
        host_type = str(opening.get("host_element_type") or "").lower()
        if (
            thickness is not None
            and thickness > 0
            and gross is not None
            and "beam" in host_type
            and gross > thickness * BEAM_DEPTH_RATIO
        ):
            out.append(
                self.fail(
                    context,
                    "beam_depth_ratio",
                    ref=ref,
                    size=gross,
                    depth=thickness,
                    ratio=int(BEAM_DEPTH_RATIO * 100),
                )
            )
        return out or [self.ok(ref)]


class OpeningFireRatingRule(OpeningRule):
    """An opening through a fire-rated host names the rating its seal must keep."""

    rule_id = "openings.fire_rating_on_rated_host"
    name = "Opening in a rated element states its fire rating"
    category = RuleCategory.COMPLIANCE
    description = "a host with a fire rating requires fire_rating_required and firestop once submitted"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        opening = section(context, "opening")
        ref = str(opening.get("id", ""))
        host_rating = opening.get("host_fire_rating")
        if blank(host_rating):
            return [self.ok(ref)]
        if blank(opening.get("fire_rating_required")):
            severity = Severity.ERROR if opening.get("status") in SUBMITTED_STATUSES else Severity.WARNING
            return [self.fail(context, "fire_rating_missing", ref=ref, severity=severity, rating=host_rating)]
        if not opening.get("firestop_required"):
            return [self.fail(context, "firestop_missing", ref=ref, severity=Severity.WARNING, rating=host_rating)]
        return [self.ok(ref)]


class OpeningDecisionDocumentedRule(QualityRule):
    """A rejection or a conditional approval says why."""

    rule_id = "openings.decision_documented"
    name = "Rejected or conditionally approved opening has a decision note"
    standard = OPENINGS_RULE_SET
    category = RuleCategory.COMPLETENESS
    description = "rejected and approved_with_changes require decision_note"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        opening = section(context, "opening")
        ref = str(opening.get("id", ""))
        status = opening.get("status")
        if status in ("rejected", "approved_with_changes") and blank(opening.get("decision_note")):
            return [self.fail(context, "field_required_for_state", ref=ref, state=status, field="decision_note")]
        return [self.ok(ref)]


class OpeningNotOverdueRule(QualityRule):
    """A request still waiting for a decision is not past its due date."""

    rule_id = "openings.not_overdue"
    name = "Opening review is not overdue"
    standard = OPENINGS_RULE_SET
    severity = Severity.WARNING
    description = "a submitted or under-review request past its due_date is overdue"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        opening = section(context, "opening")
        ref = str(opening.get("id", ""))
        due = parse_day(opening.get("due_date"))
        status = str(opening.get("status", ""))
        if due is not None and status in AWAITING_DECISION and due < today_of(context):
            return [self.fail(context, "overdue", ref=ref, status=status, date=due.isoformat())]
        return [self.ok(ref)]


OPENINGS_RULES = (
    OpeningSizeRequiredRule,
    OpeningSizePlausibleRule,
    OpeningFireRatingRule,
    OpeningDecisionDocumentedRule,
    OpeningNotOverdueRule,
)


def register_openings_validation_rules() -> None:
    """Register the opening rules with the platform rule registry."""
    for rule_class in OPENINGS_RULES:
        rule_registry.register(rule_class(), [OPENINGS_RULE_SET])


__all__ = ["OPENINGS_RULES", "OPENINGS_RULE_SET", "register_openings_validation_rules"]
