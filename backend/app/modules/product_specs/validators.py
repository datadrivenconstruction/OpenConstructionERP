# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Product-spec validation rules (rule set ``product_specs``).

* ``product_specs.noncompliant_approval``   - ERROR. Approved item fails or was not
  verified against the spec and nobody wrote an override reason.
* ``product_specs.placeholder_past_stage``  - WARNING. Positions still priced on a
  placeholder once the project is past the configured stage (default ``tender``).
* ``product_specs.unlinked_spec``           - WARNING. A spec prices no BOQ position,
  so its cost appears nowhere.
* ``product_specs.candidate_currency``      - WARNING. A candidate quoted in another
  currency than the spec; its rate cannot be compared with the benchmark.
* ``product_specs.performance_without_params`` - ERROR. A performance spec states no
  mandatory parameter, so no candidate can be shown equivalent.
* ``product_specs.self_approval``           - ERROR. The approver proposed the candidate.
* ``product_specs.missing_evidence``        - ERROR. The approved candidate lacks or holds
  expired evidence a mandatory parameter asks for.
* ``product_specs.swap_without_variance``   - ERROR. A supplier change with no variance or reason.
* ``product_specs.derived_unsourced``       - INFO. A derived-item factor without a source.
* ``product_specs.unconfirmed_not_in_allowance`` - WARNING. Unconfirmed cost carried in no allowance.
* ``product_specs.pack_neutrality``         - pack-defined. The active market pack may declare
  (``metadata["product_specs"]["neutrality_rule"]``) that a named product without "or equal" is
  refused on public projects; rule id, severity and wording come from the pack, never from core.
* ``product_specs.variance_over_threshold`` - WARNING. A substitution moved the rate by
  more than the threshold (default 3 %); the client should sign it off.

Payload (built by ``ProductSpecService.validation_payload``)::

    {"specs": [{"id", "code", "status", "currency", "override_reason",
                "approved_compliance", "position_count",
                "candidates": [{"id", "item_sku", "currency"}]}],
     "project_phase": "construction", "placeholder_cutoff_stage": "tender"}
"""

from __future__ import annotations

import logging
from decimal import Decimal, InvalidOperation
from typing import Any

from app.core.validation.engine import (
    RuleCategory,
    RuleResult,
    Severity,
    ValidationContext,
    ValidationRule,
    rule_registry,
)

logger = logging.getLogger(__name__)

PRODUCT_SPECS_RULE_SET = "product_specs"
# Neutral lifecycle order; a phase outside it is not judged.
STAGE_ORDER: tuple[str, ...] = ("concept", "design", "tender", "construction", "handover")
DEFAULT_CUTOFF_STAGE = "tender"
# A substitution adding more than this share of the replaced rate needs client sign-off.
DEFAULT_VARIANCE_THRESHOLD_PCT = Decimal("3")


def _payload(context: ValidationContext) -> dict[str, Any]:
    data = context.data
    return data if isinstance(data, dict) else {}


def _specs(context: ValidationContext) -> list[dict[str, Any]]:
    specs = _payload(context).get("specs")
    return [s for s in specs if isinstance(s, dict)] if isinstance(specs, list | tuple) else []


def _result(rule: ValidationRule, passed: bool, message: str, **extra: Any) -> RuleResult:
    return RuleResult(
        rule_id=rule.rule_id,
        rule_name=rule.name,
        severity=rule.severity,
        category=rule.category,
        passed=passed,
        message=message,
        **extra,
    )


def stage_index(stage: str | None) -> int | None:
    """Position of ``stage`` in :data:`STAGE_ORDER`, or ``None`` when unknown."""
    key = (stage or "").strip().lower()
    return STAGE_ORDER.index(key) if key in STAGE_ORDER else None


class NoncompliantApprovalRule(ValidationRule):
    """Approved item not shown to comply, with no override on record."""

    rule_id = "product_specs.noncompliant_approval"
    name = "Approved product does not meet its spec"
    standard = "custom"
    severity = Severity.ERROR
    category = RuleCategory.COMPLIANCE
    description = "An approved or procured spec whose item failed or was not verified needs an override reason."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        results: list[RuleResult] = []
        for spec in _specs(context):
            if spec.get("status") not in ("approved", "procured"):
                continue
            if spec.get("approved_compliance") == "pass" or (spec.get("override_reason") or "").strip():
                continue
            results.append(
                _result(
                    self,
                    False,
                    f"Spec {spec.get('code')} is approved with an item whose compliance is "
                    f"'{spec.get('approved_compliance') or 'unknown'}' and no override reason.",
                    element_ref=str(spec.get("id")),
                    suggestion="Record why the item is acceptable, or approve a compliant candidate.",
                    details={"code": spec.get("code"), "compliance": spec.get("approved_compliance")},
                )
            )
        return results or [_result(self, True, "Every approved product meets its spec or has an override.")]


class PlaceholderPastStageRule(ValidationRule):
    """Positions still priced on a placeholder late in the project."""

    rule_id = "product_specs.placeholder_past_stage"
    name = "Cost still on a placeholder product"
    standard = "custom"
    severity = Severity.WARNING
    category = RuleCategory.COMPLETENESS
    description = "Once the project is past the cut-off stage, linked positions should be priced on approved products."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        payload = _payload(context)
        current = stage_index(payload.get("project_phase"))
        cutoff = stage_index(payload.get("placeholder_cutoff_stage") or DEFAULT_CUTOFF_STAGE)
        if current is None or cutoff is None or current <= cutoff:
            return [_result(self, True, "The project has not passed the placeholder cut-off stage.")]
        results = [
            _result(
                self,
                False,
                f"Spec {spec.get('code')} still prices {spec.get('position_count', 0)} position(s) "
                f"on a placeholder in phase '{payload.get('project_phase')}'.",
                element_ref=str(spec.get("id")),
                suggestion="Approve a candidate product for this spec.",
                details={"code": spec.get("code"), "status": spec.get("status")},
            )
            for spec in _specs(context)
            if spec.get("status") in ("placeholder", "candidates") and int(spec.get("position_count") or 0) > 0
        ]
        return results or [_result(self, True, "No position is still priced on a placeholder.")]


class UnlinkedSpecRule(ValidationRule):
    """A spec that prices no position."""

    rule_id = "product_specs.unlinked_spec"
    name = "Spec is not linked to any BOQ position"
    standard = "custom"
    severity = Severity.WARNING
    category = RuleCategory.CONSISTENCY
    description = "A spec without positions carries no cost and is invisible in the model."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        results = [
            _result(
                self,
                False,
                f"Spec {spec.get('code')} is not linked to any BOQ position.",
                element_ref=str(spec.get("id")),
                suggestion="Link the positions this product is priced in.",
                details={"code": spec.get("code")},
            )
            for spec in _specs(context)
            if int(spec.get("position_count") or 0) == 0
        ]
        return results or [_result(self, True, "Every spec is linked to at least one position.")]


class CandidateCurrencyRule(ValidationRule):
    """A candidate quoted in a different currency than its spec."""

    rule_id = "product_specs.candidate_currency"
    name = "Candidate currency differs from the spec"
    standard = "custom"
    severity = Severity.WARNING
    category = RuleCategory.CONSISTENCY
    description = "A rate in another currency cannot be compared with the benchmark without conversion."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        results: list[RuleResult] = []
        for spec in _specs(context):
            spec_currency = (spec.get("currency") or "").strip().upper()
            for cand in spec.get("candidates") or []:
                cand_currency = (cand.get("currency") or "").strip().upper()
                if not spec_currency or not cand_currency or cand_currency == spec_currency:
                    continue
                results.append(
                    _result(
                        self,
                        False,
                        f"Candidate {cand.get('item_sku')} for spec {spec.get('code')} is quoted in "
                        f"{cand_currency}, the spec in {spec_currency}.",
                        element_ref=str(cand.get("id")),
                        suggestion="Convert the quote to the spec currency before comparing.",
                        details={"spec_currency": spec_currency, "candidate_currency": cand_currency},
                    )
                )
        return results or [_result(self, True, "Every candidate is quoted in its spec currency.")]


class PerformanceWithoutParamsRule(ValidationRule):
    """A performance spec with nothing to perform against."""

    rule_id = "product_specs.performance_without_params"
    name = "Performance spec has no mandatory parameter"
    standard = "custom"
    severity = Severity.ERROR
    category = RuleCategory.COMPLETENESS
    description = "Equivalence is judged on mandatory parameters; a performance spec needs at least one."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        results = [
            _result(
                self,
                False,
                f"Performance spec {spec.get('code')} has no mandatory parameter.",
                element_ref=str(spec.get("id")),
                suggestion="Add the parameters a product must meet, e.g. thickness min 12.5 mm.",
                details={"code": spec.get("code")},
            )
            for spec in _specs(context)
            if (spec.get("spec_type") or "performance") == "performance"
            and int(spec.get("mandatory_param_count") or 0) == 0
        ]
        return results or [_result(self, True, "Every performance spec states its mandatory parameters.")]


class SelfApprovalRule(ValidationRule):
    """The approver proposed the approved candidate."""

    rule_id = "product_specs.self_approval"
    name = "Candidate approved by its proposer"
    standard = "custom"
    severity = Severity.ERROR
    category = RuleCategory.COMPLIANCE
    description = "Whoever proposes a product never approves it."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        results = [
            _result(
                self,
                False,
                f"Spec {spec.get('code')} was approved by the user who proposed the product.",
                element_ref=str(spec.get("id")),
                suggestion="Have another user with approval rights review the candidate.",
                details={"code": spec.get("code")},
            )
            for spec in _specs(context)
            if spec.get("approved_by")
            and spec.get("approved_proposer")
            and str(spec.get("approved_by")) == str(spec.get("approved_proposer"))
        ]
        return results or [_result(self, True, "No product was approved by its proposer.")]


def _pct(value: Any) -> Decimal | None:
    try:
        return Decimal(str(value)) if value is not None else None
    except (InvalidOperation, ValueError):
        return None


class VarianceOverThresholdRule(ValidationRule):
    """A substitution that moved the rate past the threshold."""

    rule_id = "product_specs.variance_over_threshold"
    name = "Substitution variance over threshold"
    standard = "custom"
    severity = Severity.WARNING
    category = RuleCategory.QUALITY
    description = "A supplier change above the variance threshold should be signed off by the client."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        payload = _payload(context)
        threshold = _pct(payload.get("variance_threshold_pct")) or DEFAULT_VARIANCE_THRESHOLD_PCT
        swaps = payload.get("swaps") if isinstance(payload.get("swaps"), list) else []
        results = []
        for swap in swaps:
            pct = _pct(swap.get("variance_pct"))
            if pct is None or abs(pct) <= threshold:
                continue
            results.append(
                _result(
                    self,
                    False,
                    f"Substitution on spec {swap.get('code')} changed the rate by {pct} %, over {threshold} %.",
                    element_ref=str(swap.get("spec_id")),
                    suggestion="Get the client's approval for the substitution and record it.",
                    details={"variance_pct": str(pct), "threshold_pct": str(threshold)},
                )
            )
        return results or [_result(self, True, "No substitution exceeded the variance threshold.")]


def _spec_results(rule: ValidationRule, failing: list[tuple[dict[str, Any], str, str]], ok: str) -> list[RuleResult]:
    out = [
        _result(rule, False, msg, element_ref=str(spec.get("id")), suggestion=hint, details={"code": spec.get("code")})
        for spec, msg, hint in failing
    ]
    return out or [_result(rule, True, ok)]


class MissingEvidenceRule(ValidationRule):
    """The approved product lacks a document a mandatory parameter asks for."""

    rule_id = "product_specs.missing_evidence"
    name = "Mandatory evidence missing or expired"
    standard = "custom"
    severity = Severity.ERROR
    category = RuleCategory.COMPLIANCE
    description = "Equivalence needs every mandatory evidence present and not expired."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        failing = [
            (
                spec,
                f"Spec {spec.get('code')}: approved product lacks {', '.join(spec['missing_evidence'])}.",
                "Add the document with its reference, issuer and expiry, or record an override reason.",
            )
            for spec in _specs(context)
            if spec.get("status") in ("approved", "procured")
            and spec.get("missing_evidence")
            and not (spec.get("override_reason") or "").strip()
        ]
        return _spec_results(self, failing, "Every approved product holds its mandatory evidence.")


class SwapWithoutVarianceRule(ValidationRule):
    """A supplier change recorded without its cost effect or reason."""

    rule_id = "product_specs.swap_without_variance"
    name = "Supplier change without variance and reason"
    standard = "custom"
    severity = Severity.ERROR
    category = RuleCategory.COMPLETENESS
    description = "A substitution after approval records the variance it adds and why."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        swaps = _payload(context).get("swaps")
        results = [
            _result(
                self,
                False,
                f"Supplier change on spec {swap.get('code')} has no variance or no reason.",
                element_ref=str(swap.get("spec_id")),
                suggestion="Give both rates and a reason for the change.",
                details={"code": swap.get("code")},
            )
            for swap in (swaps if isinstance(swaps, list) else [])
            if isinstance(swap, dict) and (swap.get("variance") is None or not (swap.get("reason") or "").strip())
        ]
        return results or [_result(self, True, "Every supplier change states its variance and reason.")]


class DerivedUnsourcedRule(ValidationRule):
    """A derived factor with no source is shown but never priced."""

    rule_id = "product_specs.derived_unsourced"
    name = "Derived factor without source"
    standard = "custom"
    severity = Severity.INFO
    category = RuleCategory.QUALITY
    description = "Derived-item factors without a source are shown, never applied."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        failing = [
            (
                spec,
                f"Spec {spec.get('code')}: derived item {rule.get('derived_code')} has no source and is not applied.",
                "Name the source of the factor (manufacturer guide, standard, company norm).",
            )
            for spec in _specs(context)
            for rule in spec.get("derived_rules") or []
            if isinstance(rule, dict) and not str(rule.get("source") or "").strip()
        ]
        return _spec_results(self, failing, "Every derived factor names its source.")


class UnconfirmedNotInAllowanceRule(ValidationRule):
    """Unconfirmed cost that no allowance carries."""

    rule_id = "product_specs.unconfirmed_not_in_allowance"
    name = "Unconfirmed cost not carried in an allowance"
    standard = "custom"
    severity = Severity.WARNING
    category = RuleCategory.COMPLETENESS
    description = "A placeholder priced at benchmark should be carried in an allowance until approval."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        if not _payload(context).get("price_unconfirmed_at_benchmark", True):
            return [_result(self, True, "Benchmark pricing of unconfirmed products is switched off.")]
        failing = [
            (
                spec,
                f"Spec {spec.get('code')} is unconfirmed but carried in no allowance.",
                "Set a benchmark rate and currency and link the spec to its BOQ positions.",
            )
            for spec in _specs(context)
            if spec.get("status") in ("placeholder", "candidates")
            and int(spec.get("position_count") or 0) > 0
            and not spec.get("allowance_id")
        ]
        return _spec_results(self, failing, "Every unconfirmed spec is carried in an allowance.")


class CommitmentOverAllowanceRule(ValidationRule):
    """An approved commitment that draws more than its allowance holds."""

    rule_id = "product_specs.commitment_over_allowance"
    name = "Commitment exceeds held allowance"
    standard = "custom"
    severity = Severity.WARNING
    category = RuleCategory.QUALITY
    description = "The approved product costs more than the benchmark allowance carried for it."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        failing = []
        for spec in _specs(context):
            held = _pct(spec.get("allowance_held"))
            committed = _pct(spec.get("allowance_committed"))
            if held is not None and committed is not None and committed > held:
                failing.append(
                    (
                        spec,
                        f"Spec {spec.get('code')}: committed {committed} exceeds the {held} allowance held.",
                        "Raise the allowance, draw on contingency, or choose a cheaper equal product.",
                    )
                )
        return _spec_results(self, failing, "Every approved commitment fits within its held allowance.")


def neutrality_policy_of(pack: Any, country: str | None = None) -> dict[str, Any] | None:
    """A pack's neutrality rule, e.g. a public-procurement "or equal" requirement.

    ``country`` is the project's market: a pack serving another country never applies.
    The message and suggestion are i18n keys the pack names; no sentence comes from a pack.
    """
    if pack is None:
        return None
    pack_country = getattr(pack, "market_country_code", None)
    if country and pack_country and str(pack_country).upper() != country.upper():
        return None
    policy = ((getattr(pack, "metadata", None) or {}).get("product_specs") or {}).get("neutrality_rule")
    return policy if isinstance(policy, dict) and policy.get("rule_id") else None


class PackNeutralityRule(ValidationRule):
    """Named product without "or equal" on a public project, when the project's market pack forbids it."""

    rule_id = "product_specs.pack_neutrality"
    name = "Product-neutral specification (market pack)"
    standard = "custom"
    severity = Severity.ERROR
    category = RuleCategory.COMPLIANCE
    description = "Applies only when the project's market pack declares a neutrality rule."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        policy = _payload(context).get("neutrality_policy")
        if not isinstance(policy, dict) or not policy.get("rule_id"):
            return []
        rule_id = str(policy["rule_id"])
        severity = Severity(str(policy.get("severity") or "error").lower())
        if policy.get("public_only", True) and not _payload(context).get("public_procurement"):
            return []
        message_key = policy.get("message_key")
        suggestion_key = policy.get("suggestion_key")
        citation = policy.get("citation")
        out = [
            RuleResult(
                rule_id=rule_id,
                rule_name=self.name,
                severity=severity,
                category=self.category,
                passed=False,
                message=f"{spec.get('code')}: named product without an equal-product clause.",
                element_ref=str(spec.get("id")),
                suggestion="Specify by performance, or allow an equal product.",
                details={
                    "code": spec.get("code"),
                    "citation": citation,
                    "message_key": message_key,
                    "suggestion_key": suggestion_key,
                    "params": {"code": spec.get("code"), "citation": citation},
                },
            )
            for spec in _specs(context)
            if spec.get("spec_type") == "proprietary"
        ]
        ok = RuleResult(
            rule_id=rule_id,
            rule_name=self.name,
            severity=severity,
            category=self.category,
            passed=True,
            message="Every specification is product-neutral or allows an equal product.",
        )
        return out or [ok]


PRODUCT_SPECS_RULES: tuple[type[ValidationRule], ...] = (
    NoncompliantApprovalRule,
    PlaceholderPastStageRule,
    UnlinkedSpecRule,
    CandidateCurrencyRule,
    PerformanceWithoutParamsRule,
    SelfApprovalRule,
    VarianceOverThresholdRule,
    MissingEvidenceRule,
    SwapWithoutVarianceRule,
    DerivedUnsourcedRule,
    UnconfirmedNotInAllowanceRule,
    CommitmentOverAllowanceRule,
    PackNeutralityRule,
)


def register_product_specs_rules() -> None:
    """Register every rule under the ``product_specs`` set. Idempotent."""
    for rule_cls in PRODUCT_SPECS_RULES:
        rule_registry.register(rule_cls(), [PRODUCT_SPECS_RULE_SET])
    logger.debug("Registered %d product_specs validation rules", len(PRODUCT_SPECS_RULES))
