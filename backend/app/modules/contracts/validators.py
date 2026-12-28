# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠Contracts validation rules.

Ships five first-class rules registered with the platform rule registry under
the ``contracts`` rule set, of which the first three are:

* ``ContractPartyRolesRule`` (ERROR) - a contract must name the two parties
  that execute it.
* ``ContractPerformanceBondRule`` (WARNING) - a contract whose terms require a
  performance bond should have an active security row of that type.
* ``EOTDaysRule`` (ERROR) - a decided extension-of-time claim must never grant
  more days than were claimed.

The rules run against a plain dict context (no ORM), shaped by the service /
caller as::

    {
        "contract": {"id", "status", "contract_type", "terms": {...}},
        "parties": [{"party_role", "party_type", "display_name", ...}],
        "securities": [{"security_type", "status", ...}],
        "eot_claims": [{"eot_number", "days_claimed", "days_granted", "status"}],
    }

``display_name`` is the name the party would appear under on a signature
block, which is not always the stored one: a party entered as a link to a
contact, a subcontractor or a user carries no stored name at all. The service
resolves that before it builds the context, so a rule reading the field never
has to know which of the two it got.

Keeping the rules pure and dict-driven makes them trivially unit-testable and
satisfies the platform "no module without validation rules" requirement.

A second rule set, ``pay_application``, checks one progress claim as the
payment application it becomes. It runs when a claim is submitted (errors
block) and on ``GET /progress-claims/{id}/validation``, over a context the
service builds in ``ContractsService.claim_rule_context``::

    {
        "claim": {"id", "number", "status", "period_start", "period_end",
                  "claim_date", "period_from", "period_to", "application_date"},
        "previous_claim": {"id", "number", "period_from", "period_to"} | None,
        "lines": [{"contract_line_id", "code", "description", "scheduled_value",
                   "total_completed_stored", ...}],
        "percent_regressed": [{"contract_line_id", "code", "observed_pct",
                               "requested_value", "previous_value"}],
        "currency": "USD",
        "as_of": "2026-03-31" | None,
        "retention": {"held", "expected_held", "accrual", "expected_accrual",
                      "accrued_to_date", "released_to_date"} | None,
        "<key>": ...,   # one entry per provider in contracts.claim_context
    }

``retention`` is None on a claim whose retention the engine has not worked
out, so the two retention rules have nothing to compare there.

A third rule set, ``retention_release``, gates the approval of a retention
release (``ContractsService.approve_retention_release``)::

    {
        "release": {"id", "event", "status", "amount"},
        "currency": "USD",
        "available": "7500.00",   # free to release, this release included
        "required_documents": ["certificate_substantial_completion", ...],
        "documents": [{"id", "doc_role", "title"}],   # attached to the release
    }

A fourth, ``payment_plan``, reads a contract's instalments as a whole, over a
context built by ``ContractsService.run_payment_plan_rules``::

    {
        "contract": {"id", "status", "currency", "total_value"},
        "project": {"subdivision_code": "US-CA" | None},
        "milestones": [{"id", "code", "name", "kind", "trigger", "status",
                        "amount", "activity_id", "activity_name",
                        "activity_completed", "client_visible"}],
    }

``amount`` is the instalment's resolved money (its value, or its percent of
the contract sum). ``activity_completed`` is the linked activity's state in
the schedule now. The findings are shown with the plan; none of them gates a
transition yet.

Dates arrive as ISO strings and amounts as decimal strings, so the context is
plain data. ``as_of`` is the claim's period end: "the clock is data", so a
check about what was valid at the end of the period gives the same answer when
it is re-run a year later. The findings are worded through the module's own
message bundle in the caller's language. Keys past the core ones come from
other modules through :mod:`app.modules.contracts.claim_context`; with none
registered they are absent, and rules that read one treat absence as "nothing
to check".
"""

from __future__ import annotations

import logging
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from app.core.currency_registry import sentence_amount
from app.core.validation.engine import (
    RuleCategory,
    RuleResult,
    Severity,
    ValidationContext,
    ValidationRule,
    rule_registry,
)
from app.modules.contracts.messages import translate
from app.modules.contracts.payment_plan import (
    GROSS_FIXED_BASES,
    SCHEDULE_DRIVEN_TRIGGERS,
    check_deposit,
    deposit_limit_for,
)
from app.modules.contracts.retention import LIEN_PERIOD_EVENTS
from app.modules.contracts.signing_bridge import SIGNING_PARTY_ROLES

logger = logging.getLogger(__name__)

#: Rule set this module's rules register under.
CONTRACTS_RULE_SET = "contracts"

#: Rule set that checks one progress claim as a payment application. Other
#: modules register rules into it too (subcontractor pay apps rolled into the
#: claim register from the subcontractors module), which is why it is a name
#: callers import rather than a literal each of them spells.
PAY_APPLICATION_RULE_SET = "pay_application"

#: Rule set that gates the approval of a retention release.
RETENTION_RELEASE_RULE_SET = "retention_release"

#: Rule set that checks a contract's payment plan, its instalments as a whole.
PAYMENT_PLAN_RULE_SET = "payment_plan"

#: Contract statuses whose instalments the client portal may show.
PLAN_CLIENT_VISIBLE_CONTRACT_STATUSES: frozenset[str] = frozenset({"active", "completed"})

#: How many parties have to be nameable before a contract can be executed. Two,
#: because a contract is an agreement between two sides and a document only one
#: side has signed is not a contract.
#:
#: Which roles those two sides go by is deliberately *not* stated here. It is
#: :data:`~app.modules.contracts.signing_bridge.SIGNING_PARTY_ROLES`, imported
#: rather than restated, so that "this rule passed" and "there is somebody for
#: the signature block to address" are one fact rather than two lists that
#: happen to agree until one of them is edited.
REQUIRED_SIGNATORY_COUNT = 2


def _data(context: ValidationContext) -> dict[str, Any]:
    return context.data if isinstance(context.data, dict) else {}


def _contract(context: ValidationContext) -> dict[str, Any]:
    contract = _data(context).get("contract")
    return contract if isinstance(contract, dict) else {}


def _rows(context: ValidationContext, key: str) -> list[dict[str, Any]]:
    rows = _data(context).get(key, [])
    if not isinstance(rows, list):
        return []
    return [r for r in rows if isinstance(r, dict)]


def _truthy(value: Any) -> bool:
    """Coerce a JSON-ish flag (bool / "true" / 1 / "yes") to a bool."""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "y", "required")
    return False


def _signing_roles(parties: list[dict[str, Any]], *, named: bool) -> set[str]:
    """Signing roles on a party register, counted the way the signature block counts them.

    ``named=True`` returns the roles a signature block could actually address;
    ``named=False`` returns every signing role present, named or not. Roles are
    a set in both cases because ``signatory_map_from_parties`` takes one party
    per role: a second row in a role already taken is dropped, so two
    contractor rows are one signatory and counting rows would overstate the
    register.
    """
    roles: set[str] = set()
    for party in parties:
        role = str(party.get("party_role", "") or "").strip()
        if role not in SIGNING_PARTY_ROLES:
            continue
        if named and not str(party.get("display_name", "") or "").strip():
            continue
        roles.add(role)
    return roles


class ContractPartyRolesRule(ValidationRule):
    """A contract must name the two parties that execute it.

    Two *distinct signing roles*, each carrying a name - not a named employer
    and a named contractor. Which two roles sign depends on the contract: a
    main contract runs employer to contractor, a subcontract runs contractor to
    subcontractor, and the same firm is the buying side of one and the selling
    side of the other. An earlier version of this rule asked for an employer
    and a contractor by name, which is true of a main contract and false of
    every subcontract in the register - the employer is not a party to those
    and deliberately does not appear on them. That rule reported the whole
    subcontract register as incomplete for a party it should never have.

    Distinct roles rather than two rows, because the signature block takes one
    party per role. Two contractor rows and nobody else produce a single
    signatory, which is a contract with itself.

    Applies at every status, including ``draft``. An earlier version applied
    only to a signed contract, on the reasoning that a draft may still be
    assembling its register - but the moment the register has to be complete
    is the moment somebody puts the contract up for signature, and that only
    ever happens on a draft. So the rule that checked the party register could
    never fire while there was still something a person could do about it, and
    the check that actually stopped the press was a hardcoded refusal in the
    service with no rule id, no suggestion and no way to see it coming.

    Reporting an incomplete register on a brand-new draft is not noise: the
    panel this feeds is a completeness traffic light, "incomplete" is the true
    answer for a contract with nobody on it, and the finding carries the
    suggestion that fixes it. Nothing blocks on the finding except the signing
    gate, which is exactly the moment it should.
    """

    rule_id = "contracts.parties_complete"
    name = "Contract names the parties that sign it"
    standard = CONTRACTS_RULE_SET
    severity = Severity.ERROR
    category = RuleCategory.COMPLETENESS
    description = "A contract must name two parties in different signing roles"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        contract = _contract(context)
        # A context with no contract in it is not a contract with no parties.
        # The compliance gate runs the same engine over a schedule of values
        # and passes positions only, so without this guard the rule would
        # report a missing party against a payload that has no register in it.
        if not contract:
            return []
        parties = _rows(context, "parties")
        named = _signing_roles(parties, named=True)
        nameless = _signing_roles(parties, named=False) - named
        passed = len(named) >= REQUIRED_SIGNATORY_COUNT
        if passed:
            message, suggestion = "OK", None
        else:
            message = f"Contract names {len(named)} of the {REQUIRED_SIGNATORY_COUNT} parties that sign it"
            if nameless:
                # The rows are there and the signature block still cannot
                # address them, which reads on screen as a register already
                # full. Say which ones rather than asking for a party that is
                # sitting in front of the reader.
                message += f", and the register carries no name for: {', '.join(sorted(nameless))}"
                suggestion = "Name every party that signs, or link it to a company on the register"
            else:
                roles = ", ".join(SIGNING_PARTY_ROLES)
                suggestion = f"Add both sides to the contract's party register, using the roles that sign: {roles}"
        return [
            RuleResult(
                rule_id=self.rule_id,
                rule_name=self.name,
                severity=self.severity,
                category=self.category,
                passed=passed,
                message=message,
                element_ref=str(contract.get("id", "")),
                suggestion=suggestion,
            )
        ]


#: Security types that secure the performance of the works, alone or together with payment.
PERFORMANCE_BOND_TYPES = ("performance_bond", "payment_performance_bond")


class ContractPerformanceBondRule(ValidationRule):
    """A contract that requires a performance bond should hold an active one."""

    rule_id = "contracts.performance_bond_active"
    name = "Required performance bond is active"
    standard = CONTRACTS_RULE_SET
    severity = Severity.WARNING
    category = RuleCategory.COMPLETENESS
    description = "A contract whose terms require a performance bond should have an active bond"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        contract = _contract(context)
        terms = contract.get("terms") if isinstance(contract.get("terms"), dict) else {}
        securities = _rows(context, "securities")
        # "Required" is signalled either by a terms flag or by a tracked bond
        # row still sitting in the "required" state.
        flagged = _truthy(terms.get("requires_performance_bond"))
        tracked = any(
            s.get("security_type") in PERFORMANCE_BOND_TYPES and s.get("status") == "required" for s in securities
        )
        if not (flagged or tracked):
            return []
        has_active = any(
            s.get("security_type") in PERFORMANCE_BOND_TYPES and s.get("status") == "active" for s in securities
        )
        return [
            RuleResult(
                rule_id=self.rule_id,
                rule_name=self.name,
                severity=self.severity,
                category=self.category,
                passed=has_active,
                message="OK" if has_active else "Required performance bond is not active",
                element_ref=str(contract.get("id", "")),
                suggestion=(None if has_active else "Record an active performance bond security"),
            )
        ]


class ContractRetentionPolicySingleRule(ValidationRule):
    """A contract should carry one retention policy, because only one is applied.

    The engine takes the newest schedule that carries tiers and ignores every
    other row without a word. That is a reasonable rule and a poor surprise:
    two schedules on a contract are usually somebody's correction sitting
    beside the thing it was meant to correct, and the money follows whichever
    was written last, which is not always the one being read on screen.
    """

    rule_id = "contracts.retention_policy_single"
    name = "One retention policy on the contract"
    standard = CONTRACTS_RULE_SET
    severity = Severity.WARNING
    category = RuleCategory.CONSISTENCY
    description = "A contract with more than one retention schedule applies only the newest one carrying tiers"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        contract = _contract(context)
        schedules = _rows(context, "retention_schedules")
        if not schedules:
            return []
        passed = len(schedules) == 1
        tiered = sum(1 for s in schedules if _truthy(s.get("has_tiers")))
        return [
            RuleResult(
                rule_id=self.rule_id,
                rule_name=self.name,
                severity=self.severity,
                category=self.category,
                passed=passed,
                message=(
                    "OK"
                    if passed
                    else (
                        f"The contract carries {len(schedules)} retention schedules, "
                        f"{tiered} of them with tiers, and only the newest one with tiers is applied"
                    )
                ),
                element_ref=str(contract.get("id", "")),
                suggestion=(None if passed else "Delete the schedules that are not in force, or fold them into one"),
            )
        ]


class EOTDaysRule(ValidationRule):
    """An EOT claim must never grant more days than were claimed."""

    rule_id = "contracts.eot_days_valid"
    name = "EOT granted days within claimed days"
    standard = CONTRACTS_RULE_SET
    severity = Severity.ERROR
    category = RuleCategory.CONSISTENCY
    description = "An extension-of-time claim cannot grant more days than were claimed"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        results: list[RuleResult] = []
        for claim in _rows(context, "eot_claims"):
            try:
                claimed = int(claim.get("days_claimed", 0) or 0)
                granted = int(claim.get("days_granted", 0) or 0)
            except (TypeError, ValueError):
                # A non-numeric value is itself a data fault; flag it.
                claimed, granted = 0, 1
            passed = granted <= claimed
            number = claim.get("eot_number") or claim.get("id") or "claim"
            results.append(
                RuleResult(
                    rule_id=self.rule_id,
                    rule_name=self.name,
                    severity=self.severity,
                    category=self.category,
                    passed=passed,
                    message=("OK" if passed else f"EOT {number} grants {granted} day(s) but only {claimed} claimed"),
                    element_ref=str(claim.get("id", "")),
                    suggestion=None if passed else "Reduce granted days to at most the claimed days",
                )
            )
        return results


class ContractTemplatePinnedRule(ValidationRule):
    """A contract that names a clause template must pin the version it used."""

    rule_id = "contracts.template_version_pinned"
    name = "Clause template reference pins a version"
    standard = CONTRACTS_RULE_SET
    severity = Severity.ERROR
    category = RuleCategory.CONSISTENCY
    description = "A contract drawn from a clause template must record which version of it"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        contract = _contract(context)
        code = contract.get("template_code")
        version = contract.get("template_version")
        # No template at all is a legitimate state: most contracts predate the
        # feature and plenty are written from scratch. The rule is about the
        # pair being half filled, not about having one.
        if not code and version is None:
            return []
        # Version 0 is the built-in standard forms, which carry no versions of
        # their own, so zero is a complete answer and not a missing one.
        passed = bool(code) and version is not None
        if passed:
            message = "OK"
            suggestion = None
        elif code:
            message = f"Contract names clause template '{code}' without a version"
            suggestion = "Re-resolve the template so the version it was drawn from is stored"
        else:
            message = f"Contract carries clause template version {version} with no template code"
            suggestion = "Clear the version, or record the template code it belongs to"
        return [
            RuleResult(
                rule_id=self.rule_id,
                rule_name=self.name,
                severity=self.severity,
                category=self.category,
                passed=passed,
                message=message,
                element_ref=str(contract.get("id", "")),
                suggestion=suggestion,
            )
        ]


class ContractTemplateClausesRule(ValidationRule):
    """A published clause template version must actually hold clauses."""

    rule_id = "contracts.template_has_clauses"
    name = "Published clause template is not empty"
    standard = CONTRACTS_RULE_SET
    severity = Severity.ERROR
    category = RuleCategory.COMPLETENESS
    description = "A published clause template version must hold at least one clause"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        results: list[RuleResult] = []
        for template in _rows(context, "templates"):
            # A draft is allowed to be empty; that is what drafting is. Only a
            # published version makes a promise, because that is the one a
            # contract can name.
            if str(template.get("status", "")) != "published":
                continue
            try:
                count = int(template.get("clause_count", 0) or 0)
            except (TypeError, ValueError):
                count = 0
            passed = count > 0
            label = f"{template.get('code', 'template')} v{template.get('version', '?')}"
            results.append(
                RuleResult(
                    rule_id=self.rule_id,
                    rule_name=self.name,
                    severity=self.severity,
                    category=self.category,
                    passed=passed,
                    message=("OK" if passed else f"Published clause template {label} holds no clauses"),
                    element_ref=str(template.get("id", "")),
                    suggestion=(None if passed else "Add clauses to the template, or archive the version"),
                )
            )
        return results


# ── pay_application: one progress claim as a payment application ─────────

#: Below this, two money figures are the same number. The G703 figures the
#: line rule compares are rounded to cents before they reach it.
_MONEY_EPSILON = Decimal("0.01")

#: Two consecutive periods may touch (March 31 then April 1) without a gap.
#: Anything wider leaves days that no claim bills.
_ADJACENT_DAYS = 1

#: The period strings a claim carries and the message key naming each one.
#: Spelled out rather than built from the column name, so every key the rules
#: can ask for is a literal the message coverage test can find.
_PERIOD_FIELDS: tuple[tuple[str, str, str], ...] = (
    ("period_start", "period_from", "pay_application.period_unparsed.fields.period_start"),
    ("period_end", "period_to", "pay_application.period_unparsed.fields.period_end"),
    ("claim_date", "application_date", "pay_application.period_unparsed.fields.claim_date"),
)


def _locale(context: ValidationContext) -> str:
    """The caller's locale, defaulting to English."""
    meta = getattr(context, "metadata", None) or {}
    return str(meta.get("locale") or "en")


def _section(context: ValidationContext, key: str) -> dict[str, Any]:
    value = _data(context).get(key)
    return value if isinstance(value, dict) else {}


def _iso_day(value: Any) -> date | None:
    """A context date back to a ``date``; anything unreadable is absent."""
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)) if value else None
    except ValueError:
        return None


def _money(value: Any) -> Decimal:
    try:
        return Decimal(str(value)) if value not in (None, "") else Decimal("0")
    except (InvalidOperation, ValueError, TypeError):
        return Decimal("0")


def _percent(value: Any) -> str:
    """A stored percent as a person writes it: 60 rather than 60.0000."""
    return format(_money(value).normalize(), "f")


def _claim_label(claim: dict[str, Any]) -> str:
    return str(claim.get("number") or claim.get("id") or "")


class _ClaimRule(ValidationRule):
    """Shared result builder for the pay_application rules."""

    standard = PAY_APPLICATION_RULE_SET

    def _result(
        self,
        context: ValidationContext,
        *,
        passed: bool,
        element_ref: str,
        fail_key: str = "",
        suggestion_key: str = "",
        severity: Severity | None = None,
        **params: Any,
    ) -> RuleResult:
        locale = _locale(context)
        return RuleResult(
            rule_id=self.rule_id,
            rule_name=self.name,
            # A rule usually speaks at one severity, and one of them does not:
            # the cap rule blocks on a cap it can read and only remarks where
            # it cannot read one at all. The report reads severity off the
            # result, so this is what decides whether a finding blocks.
            severity=severity or self.severity,
            category=self.category,
            passed=passed,
            message=translate("common.ok", locale=locale) if passed else translate(fail_key, locale=locale, **params),
            element_ref=element_ref,
            suggestion=None if passed else translate(suggestion_key, locale=locale),
            details={} if passed else {k: str(v) for k, v in params.items()},
        )


class ClaimPeriodPresentRule(_ClaimRule):
    """A claim has to say when its period ends.

    The period end is what orders a claim among the contract's claims, and
    that order decides what counts as previously certified, which is G702
    line 7 and therefore what the owner is asked to pay. It blocks rather
    than warns: an undated claim certified at forty per cent, followed by a
    dated one at sixty, billed the job for both in full, because the dated
    claim read nothing before it. A warning is not enough for a figure that
    goes out on a certificate.

    Only a blank period end is reported here; a period end that was entered
    and cannot be read is ``period_unparsed``'s finding, so one mistake does
    not show up twice.
    """

    rule_id = "pay_application.period_present"
    name = "Claim period has an end date"
    severity = Severity.ERROR
    category = RuleCategory.COMPLETENESS
    description = "A progress claim must record the last day of the period it bills"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        claim = _section(context, "claim")
        if not claim:
            return []
        if claim.get("period_to") is None and str(claim.get("period_end") or "").strip():
            return []
        passed = claim.get("period_to") is not None
        return [
            self._result(
                context,
                passed=passed,
                element_ref=str(claim.get("id", "")),
                fail_key="pay_application.period_present.fail",
                suggestion_key="pay_application.period_present.suggestion",
                claim=_claim_label(claim),
            )
        ]


class ClaimPeriodOrderRule(_ClaimRule):
    """A claim's period cannot end before it begins."""

    rule_id = "pay_application.period_order"
    name = "Claim period starts before it ends"
    severity = Severity.ERROR
    category = RuleCategory.CONSISTENCY
    description = "A progress claim's period start must not fall after its period end"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        claim = _section(context, "claim")
        start, end = _iso_day(claim.get("period_from")), _iso_day(claim.get("period_to"))
        if start is None or end is None:
            # Nothing to order. A missing end is period_present's finding.
            return []
        return [
            self._result(
                context,
                passed=start <= end,
                element_ref=str(claim.get("id", "")),
                fail_key="pay_application.period_order.fail",
                suggestion_key="pay_application.period_order.suggestion",
                claim=_claim_label(claim),
                period_from=start.isoformat(),
                period_to=end.isoformat(),
            )
        ]


class ClaimPeriodOverlapRule(_ClaimRule):
    """A claim should not bill days the previous claim already billed.

    "Previous" is the claim immediately before this one in period order that
    was not rejected. A rejected claim billed nothing, so a period that
    overlaps it is not billed twice.
    """

    rule_id = "pay_application.period_overlap"
    name = "Claim period does not overlap the previous claim"
    severity = Severity.WARNING
    category = RuleCategory.CONSISTENCY
    description = "A progress claim's period should start after the previous claim's period ends"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        claim = _section(context, "claim")
        previous = _section(context, "previous_claim")
        start = _iso_day(claim.get("period_from"))
        previous_end = _iso_day(previous.get("period_to"))
        if start is None or previous_end is None:
            return []
        return [
            self._result(
                context,
                passed=start > previous_end,
                element_ref=str(claim.get("id", "")),
                fail_key="pay_application.period_overlap.fail",
                suggestion_key="pay_application.period_overlap.suggestion",
                claim=_claim_label(claim),
                period_from=start.isoformat(),
                previous=_claim_label(previous),
                previous_to=previous_end.isoformat(),
            )
        ]


class ClaimPeriodGapRule(_ClaimRule):
    """Consecutive claims should leave no days unbilled between them."""

    rule_id = "pay_application.period_gap"
    name = "Claim period follows on from the previous claim"
    severity = Severity.WARNING
    category = RuleCategory.COMPLETENESS
    description = "A progress claim's period should start the day after the previous claim's period ends"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        claim = _section(context, "claim")
        previous = _section(context, "previous_claim")
        start = _iso_day(claim.get("period_from"))
        previous_end = _iso_day(previous.get("period_to"))
        if start is None or previous_end is None or start <= previous_end:
            # No pair to compare, or an overlap, which is the other rule's.
            return []
        gap = (start - previous_end).days
        return [
            self._result(
                context,
                passed=gap <= _ADJACENT_DAYS,
                element_ref=str(claim.get("id", "")),
                fail_key="pay_application.period_gap.fail",
                suggestion_key="pay_application.period_gap.suggestion",
                claim=_claim_label(claim),
                period_from=start.isoformat(),
                days=gap - 1,
                previous=_claim_label(previous),
                previous_to=previous_end.isoformat(),
            )
        ]


class ClaimPeriodUnparsedRule(_ClaimRule):
    """A period string was entered and no date can be read from it.

    Every write path takes ``YYYY-MM-DD``, so this fires on data that arrived
    some other way, and the boot repair leaves such a date NULL rather than
    guessing between day-month and month-day orders.
    """

    rule_id = "pay_application.period_unparsed"
    name = "Claim period dates can be read"
    severity = Severity.WARNING
    category = RuleCategory.CONSISTENCY
    description = "Every period date a progress claim records must be a readable date"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        claim = _section(context, "claim")
        if not claim:
            return []
        locale = _locale(context)
        results: list[RuleResult] = []
        for text_field, date_field, label_key in _PERIOD_FIELDS:
            raw = str(claim.get(text_field) or "").strip()
            if not raw or claim.get(date_field) is not None:
                continue
            results.append(
                self._result(
                    context,
                    passed=False,
                    element_ref=str(claim.get("id", "")),
                    fail_key="pay_application.period_unparsed.fail",
                    suggestion_key="pay_application.period_unparsed.suggestion",
                    claim=_claim_label(claim),
                    field=translate(label_key, locale=locale),
                    value=raw,
                )
            )
        if not results:
            results.append(self._result(context, passed=True, element_ref=str(claim.get("id", ""))))
        return results


class ClaimLineOverbilledRule(_ClaimRule):
    """No line may bill more to date than its scheduled value (G above C).

    G is work completed from previous applications, plus this period, plus
    materials presently stored, exactly as the continuation sheet adds it up.
    A credit line (negative scheduled value) is overbilled when its total
    runs past the credit in the negative direction.
    """

    rule_id = "pay_application.line_overbilled"
    name = "No line is billed beyond its scheduled value"
    severity = Severity.ERROR
    category = RuleCategory.CONSISTENCY
    description = "Work and stored materials billed to date on a line must not exceed its scheduled value"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        claim = _section(context, "claim")
        lines = _rows(context, "lines")
        if not lines:
            return []
        currency = str(_data(context).get("currency") or "")
        results: list[RuleResult] = []
        for line in lines:
            scheduled = _money(line.get("scheduled_value"))
            billed = _money(line.get("total_completed_stored"))
            if scheduled >= 0:
                over = billed - scheduled > _MONEY_EPSILON
            else:
                over = scheduled - billed > _MONEY_EPSILON
            if not over:
                continue
            results.append(
                self._result(
                    context,
                    passed=False,
                    element_ref=str(line.get("contract_line_id", "")),
                    fail_key="pay_application.line_overbilled.fail",
                    suggestion_key="pay_application.line_overbilled.suggestion",
                    line=str(line.get("code") or line.get("description") or line.get("contract_line_id") or ""),
                    billed=sentence_amount(billed, currency),
                    scheduled=sentence_amount(scheduled, currency),
                )
            )
        if not results:
            results.append(self._result(context, passed=True, element_ref=str(claim.get("id", ""))))
        return results


class ClaimPercentRegressedRule(_ClaimRule):
    """A line's percent complete to date fell below what was already billed.

    A claim bills percent to date less what the earlier claims billed. When
    the percent comes in lower, the difference would be a credit; the
    generator bills nothing on the line instead and records it, because
    either the new figure is wrong or an earlier claim overstated the work,
    and only a person can say which.
    """

    rule_id = "pay_application.percent_regressed"
    name = "Percent complete does not go backwards"
    severity = Severity.WARNING
    category = RuleCategory.CONSISTENCY
    description = "A line's percent complete to date must not fall below what earlier claims already billed on it"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        claim = _section(context, "claim")
        if not claim:
            return []
        currency = str(_data(context).get("currency") or "")
        results: list[RuleResult] = []
        for entry in _rows(context, "percent_regressed"):
            results.append(
                self._result(
                    context,
                    passed=False,
                    element_ref=str(entry.get("contract_line_id", "")),
                    fail_key="pay_application.percent_regressed.fail",
                    suggestion_key="pay_application.percent_regressed.suggestion",
                    line=str(entry.get("code") or entry.get("contract_line_id") or ""),
                    percent=_percent(entry.get("observed_pct")),
                    requested=sentence_amount(_money(entry.get("requested_value")), currency),
                    previous=sentence_amount(_money(entry.get("previous_value")), currency),
                )
            )
        if not results:
            results.append(self._result(context, passed=True, element_ref=str(claim.get("id", ""))))
        return results


class ClaimRetentionMatchesPolicyRule(_ClaimRule):
    """The retention a claim stores is what its policy gives now.

    A claim's retention is worked out whenever its lines or its releases
    change. Something outside the claim can still move it: an earlier claim
    regenerated, a release billed or voided on one, the policy edited. The
    stored figures are then what the application would print, and they are
    wrong, so the claim must not go out until they are worked out again.
    """

    rule_id = "pay_application.retention_matches_policy"
    name = "Retention on the claim is what the policy gives"
    severity = Severity.ERROR
    category = RuleCategory.CONSISTENCY
    description = "The retention held and accrued on a claim must match its retention policy worked out now"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        claim = _section(context, "claim")
        retention = _section(context, "retention")
        if not claim or not retention:
            return []
        currency = str(_data(context).get("currency") or "")
        held, expected_held = _money(retention.get("held")), _money(retention.get("expected_held"))
        accrual, expected_accrual = _money(retention.get("accrual")), _money(retention.get("expected_accrual"))
        if abs(held - expected_held) <= _MONEY_EPSILON and abs(accrual - expected_accrual) <= _MONEY_EPSILON:
            return [self._result(context, passed=True, element_ref=str(claim.get("id", "")))]
        return [
            self._result(
                context,
                passed=False,
                element_ref=str(claim.get("id", "")),
                fail_key="pay_application.retention_matches_policy.fail",
                suggestion_key="pay_application.retention_matches_policy.suggestion",
                claim=_claim_label(claim),
                held=sentence_amount(held, currency),
                expected=sentence_amount(expected_held, currency),
            )
        ]


class ClaimRetentionAboveCapRule(_ClaimRule):
    """Retention held above the ceiling its policy sets, and a word where no ceiling can be read.

    A cap is the last thing the engine applies, so a claim it worked out is
    never over one. A claim gets its figures from elsewhere too: the header
    edited by hand, a policy whose cap was tightened after the claim was
    written, a contract sum that fell. The check is on the stored figure for
    that reason, not on a fresh computation.

    The second branch is about a cap this module cannot read at all. Several
    states of the United States limit retainage by statute and the state packs
    carry those limits, but reading one needs an ISO 3166-2 code and nothing
    on a project holds one. On a contract in a country whose packs declare
    such limits, that is said once per claim as information rather than
    passed over: a check that is silent about the law it cannot see is
    indistinguishable from a contract that has no law to meet.
    """

    rule_id = "pay_application.retention_above_cap"
    name = "Retention within the cap"
    severity = Severity.ERROR
    category = RuleCategory.COMPLIANCE
    description = "Retention held on a claim stays within the cap its retention policy sets"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        claim = _section(context, "claim")
        cap = _section(context, "retention_cap")
        if not claim or not cap:
            return []
        ref = str(claim.get("id", ""))
        currency = str(_data(context).get("currency") or "")
        percent = cap.get("cap_percent")
        if percent in (None, ""):
            if not cap.get("subdivision_caps_declared"):
                # No cap in the policy and none in the country's law either.
                # Nothing to check, and saying so on every claim in the world
                # would bury the countries where there is something to say.
                return []
            return [
                self._result(
                    context,
                    passed=False,
                    severity=Severity.INFO,
                    element_ref=ref,
                    fail_key="pay_application.retention_above_cap.state_cap_unread",
                    suggestion_key="pay_application.retention_above_cap.state_cap_suggestion",
                    claim=_claim_label(claim),
                    country=str(cap.get("country_code") or ""),
                )
            ]
        held = cap.get("held")
        if held in (None, ""):
            # Nothing stored to measure. The claim has not been worked out.
            return []
        held_amount = _money(held)
        ceiling = _money(cap.get("contract_sum")) * _money(percent) / Decimal("100")
        if held_amount <= ceiling + _MONEY_EPSILON:
            return [self._result(context, passed=True, element_ref=ref)]
        return [
            self._result(
                context,
                passed=False,
                element_ref=ref,
                fail_key="pay_application.retention_above_cap.fail",
                suggestion_key="pay_application.retention_above_cap.suggestion",
                claim=_claim_label(claim),
                held=sentence_amount(held_amount, currency),
                cap=sentence_amount(ceiling, currency),
                percent=_percent(percent),
            )
        ]


class ClaimRetentionReleaseWithinHeldRule(_ClaimRule):
    """The releases billed up to a claim do not pay back more than was held.

    Line 5 cannot go below zero, so the figure the application prints would
    hide the difference; this says where the money went.
    """

    rule_id = "pay_application.retention_release_within_held"
    name = "Releases do not pay back more retention than was held"
    severity = Severity.ERROR
    category = RuleCategory.CONSISTENCY
    description = "Retention released up to a claim must not exceed the retention accrued up to it"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        claim = _section(context, "claim")
        retention = _section(context, "retention")
        if not claim or not retention:
            return []
        currency = str(_data(context).get("currency") or "")
        accrued, released = _money(retention.get("accrued_to_date")), _money(retention.get("released_to_date"))
        if released - accrued <= _MONEY_EPSILON:
            return [self._result(context, passed=True, element_ref=str(claim.get("id", "")))]
        return [
            self._result(
                context,
                passed=False,
                element_ref=str(claim.get("id", "")),
                fail_key="pay_application.retention_release_within_held.fail",
                suggestion_key="pay_application.retention_release_within_held.suggestion",
                claim=_claim_label(claim),
                released=sentence_amount(released, currency),
                accrued=sentence_amount(accrued, currency),
            )
        ]


class ClaimTotalsMatchLinesRule(_ClaimRule):
    """A claim asks for what its own lines add up to.

    The header carries the money: gross, retention and net are what the
    invoice is raised from and what every later claim reads as previously
    certified. They were written by the generator alone, so a line written
    by hand moved the continuation sheet and left the certificate asking for
    the old figure. Both are now written together, and this says so out loud
    for any row that predates the fix or was changed by a path nobody
    remembered.

    A claim with no lines behind it is not checked: cost-plus and time and
    materials bill actual cost, and there is nothing here to add up.

    What the equality means depends on what the gross is made of, and the
    claim now records that rather than leaving it to be guessed from the
    presence of lines. A claim made of lines, which is every claim that does
    not say otherwise and every claim written before the basis was recorded,
    must equal them exactly. A claim billed off recorded cost, or raised for a
    payment-plan instalment, may carry lines as a partial breakdown of a gross
    that did not come from them, so it is
    held to the weaker statement that the breakdown cannot exceed the money.

    The weaker half still blocks, and it is not decoration. A gross below its
    own lines is a contradiction in the claim's money: the continuation sheet
    draws its columns from the lines while the header asks for less than they
    add up to, so line 4 and net due stop agreeing and the certificate goes
    out saying two things. It is reported rather than corrected upward,
    because correcting it would be the same re-read of the gross from the
    lines that the basis exists to stop, arriving under a different name.
    """

    rule_id = "pay_application.totals_match_lines"
    name = "Claim totals match its lines"
    severity = Severity.ERROR
    category = RuleCategory.CONSISTENCY
    description = "A progress claim's gross must equal the period values of the lines behind it"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        claim = _section(context, "claim")
        totals = _section(context, "totals")
        if not claim or not totals or not totals.get("has_lines"):
            return []
        currency = str(_data(context).get("currency") or "")
        gross, lines_total = _money(totals.get("gross_amount")), _money(totals.get("lines_total"))
        if str(totals.get("gross_basis") or "") in GROSS_FIXED_BASES:
            if lines_total - gross <= _MONEY_EPSILON:
                return [self._result(context, passed=True, element_ref=str(claim.get("id", "")))]
            return [
                self._result(
                    context,
                    passed=False,
                    element_ref=str(claim.get("id", "")),
                    fail_key="pay_application.totals_below_lines.fail",
                    suggestion_key="pay_application.totals_below_lines.suggestion",
                    claim=_claim_label(claim),
                    gross=sentence_amount(gross, currency),
                    lines_total=sentence_amount(lines_total, currency),
                )
            ]
        if abs(gross - lines_total) <= _MONEY_EPSILON:
            return [self._result(context, passed=True, element_ref=str(claim.get("id", "")))]
        return [
            self._result(
                context,
                passed=False,
                element_ref=str(claim.get("id", "")),
                fail_key="pay_application.totals_match_lines.fail",
                suggestion_key="pay_application.totals_match_lines.suggestion",
                claim=_claim_label(claim),
                gross=sentence_amount(gross, currency),
                lines_total=sentence_amount(lines_total, currency),
            )
        ]


class ClaimPriorMatchesEarlierClaimsRule(_ClaimRule):
    """What the claim says came before it is what the earlier claims bill now.

    A claim stores column D per line and the previous certificates total, both
    read when it was generated. Regenerating an earlier claim, or correcting a
    line on one, moves what came before without touching this claim, and then
    the continuation sheet counts work twice or not at all while line 8 asks
    for a figure nobody can reconstruct.

    Nothing rewrites this claim on its own: a claim a person has read is not
    changed under them. This blocks it instead, and regenerating it is the
    one action that clears the finding.
    """

    rule_id = "pay_application.prior_matches_earlier_claims"
    name = "Previous values match the earlier claims"
    severity = Severity.ERROR
    category = RuleCategory.CONSISTENCY
    description = "A claim's previous column and previous certificates must match what the earlier claims bill"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        claim = _section(context, "claim")
        totals = _section(context, "totals")
        if not claim:
            return []
        currency = str(_data(context).get("currency") or "")
        results: list[RuleResult] = []
        for line in _data(context).get("lines") or []:
            if not isinstance(line, dict) or line.get("prior_billed_now") is None:
                continue
            stored, now = _money(line.get("previous_value")), _money(line.get("prior_billed_now"))
            if abs(stored - now) <= _MONEY_EPSILON:
                continue
            results.append(
                self._result(
                    context,
                    passed=False,
                    element_ref=str(line.get("contract_line_id", "")),
                    fail_key="pay_application.prior_matches_earlier_claims.line_fail",
                    suggestion_key="pay_application.prior_matches_earlier_claims.suggestion",
                    claim=_claim_label(claim),
                    line=str(line.get("code") or line.get("description") or ""),
                    stored=sentence_amount(stored, currency),
                    now=sentence_amount(now, currency),
                )
            )
        if totals:
            stored = _money(totals.get("prior_claims_total"))
            now = _money(totals.get("previous_certificates_now"))
            if abs(stored - now) > _MONEY_EPSILON:
                results.append(
                    self._result(
                        context,
                        passed=False,
                        element_ref=str(claim.get("id", "")),
                        fail_key="pay_application.prior_matches_earlier_claims.total_fail",
                        suggestion_key="pay_application.prior_matches_earlier_claims.suggestion",
                        claim=_claim_label(claim),
                        stored=sentence_amount(stored, currency),
                        now=sentence_amount(now, currency),
                    )
                )
        if not results:
            results.append(self._result(context, passed=True, element_ref=str(claim.get("id", ""))))
        return results


class ClaimScheduleReconcilesContractSumRule(_ClaimRule):
    """The schedule of values adds up to the contract sum to date.

    Column C of the continuation sheet is the schedule of values, and line 3
    of the certificate is the contract sum to date. An approved change moves
    the sum, and before change orders reached the schedule it moved nothing
    else, so the part of the contract the change added had no line to be
    billed against. A warning, not a block: the claim is still right about the
    lines it has, and the gap is the contract's to close, by the reconcile when
    approved changes are missing and by hand otherwise.
    """

    rule_id = "pay_application.sov_reconciles_contract_sum"
    name = "Schedule of values adds up to the contract sum"
    severity = Severity.WARNING
    category = RuleCategory.CONSISTENCY
    description = "The schedule of values lines must add up to the contract sum to date"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        claim = _section(context, "claim")
        schedule = _section(context, "schedule")
        if not claim or not schedule or not schedule.get("has_lines"):
            return []
        currency = str(_data(context).get("currency") or "")
        scheduled = _money(schedule.get("scheduled_total"))
        contract_sum = _money(schedule.get("contract_sum"))
        if abs(contract_sum - scheduled) <= _MONEY_EPSILON:
            return [self._result(context, passed=True, element_ref=str(claim.get("id", "")))]
        count = int(schedule.get("unreconciled_changes") or 0)
        result = self._result(
            context,
            passed=False,
            element_ref=str(claim.get("id", "")),
            fail_key="pay_application.sov_reconciles_contract_sum.fail",
            suggestion_key="pay_application.sov_reconciles_contract_sum.suggestion",
            scheduled=sentence_amount(scheduled, currency),
            contract_sum=sentence_amount(contract_sum, currency),
            difference=sentence_amount(contract_sum - scheduled, currency),
        )
        if count:
            result.suggestion = translate(
                "pay_application.sov_reconciles_contract_sum.suggestion_reconcile",
                locale=_locale(context),
                count=count,
            )
        return [result]


class ClaimWithinNTECapRule(_ClaimRule):
    """A T&M claim bills within the not-to-exceed cap, counting the others.

    The cap was checked where the claim is worked out, and there it can only
    see the claim in front of it. Two drafts raised in the same week each fit
    under the cap alone, neither counted the other, and both went out over it.
    This asks the same question at submission, where the other draft has
    usually gone first and does count.

    Only a claim on a contract that carries ``tm_nte_cap`` is checked; the
    context is None for every other contract.
    """

    rule_id = "pay_application.within_nte_cap"
    name = "Claim within the not-to-exceed cap"
    severity = Severity.ERROR
    category = RuleCategory.COMPLIANCE
    description = "A T&M claim plus everything already billed must stay within the contract's NTE cap"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        claim = _section(context, "claim")
        cap = _section(context, "cap")
        if not claim or not cap:
            return []
        currency = str(_data(context).get("currency") or "")
        limit, would_be = _money(cap.get("limit")), _money(cap.get("would_be"))
        if would_be - limit <= _MONEY_EPSILON:
            return [self._result(context, passed=True, element_ref=str(claim.get("id", "")))]
        return [
            self._result(
                context,
                passed=False,
                element_ref=str(claim.get("id", "")),
                fail_key="pay_application.within_nte_cap.fail",
                suggestion_key="pay_application.within_nte_cap.suggestion",
                claim=_claim_label(claim),
                billed=sentence_amount(_money(cap.get("billed_elsewhere")), currency),
                this=sentence_amount(_money(cap.get("this_claim")), currency),
                cap=sentence_amount(limit, currency),
            )
        ]


#: The contracts-owned half of the pay_application rule set, in the order a
#: reader meets the findings: the period first, then the lines, then the
#: claim's own totals, then the cap it bills under, then retention.
PAY_APPLICATION_RULES: tuple[type[ValidationRule], ...] = (
    ClaimPeriodPresentRule,
    ClaimPeriodOrderRule,
    ClaimPeriodOverlapRule,
    ClaimPeriodGapRule,
    ClaimPeriodUnparsedRule,
    ClaimLineOverbilledRule,
    ClaimPercentRegressedRule,
    ClaimTotalsMatchLinesRule,
    ClaimPriorMatchesEarlierClaimsRule,
    ClaimScheduleReconcilesContractSumRule,
    ClaimWithinNTECapRule,
    ClaimRetentionMatchesPolicyRule,
    ClaimRetentionAboveCapRule,
    ClaimRetentionReleaseWithinHeldRule,
)


#: The documents a release can ask for, and the message key naming each one.
#: Literal keys, so the message coverage test finds every one of them.
_RELEASE_DOCUMENT_LABELS: dict[str, str] = {
    "certificate_substantial_completion": "retention_release.document_roles.certificate_substantial_completion",
    "acceptance_protocol": "retention_release.document_roles.acceptance_protocol",
    "affidavit_payment_of_debts": "retention_release.document_roles.affidavit_payment_of_debts",
    "affidavit_release_of_liens": "retention_release.document_roles.affidavit_release_of_liens",
    "consent_of_surety": "retention_release.document_roles.consent_of_surety",
    "final_lien_waiver": "retention_release.document_roles.final_lien_waiver",
    "final_invoice": "retention_release.document_roles.final_invoice",
}


class _ReleaseRule(_ClaimRule):
    """Shared result builder for the retention_release rules."""

    standard = RETENTION_RELEASE_RULE_SET


class RetentionReleaseDocumentsRule(_ReleaseRule):
    """A release carries the documents its event needs before it is approved.

    Which documents is the release rule's list for the event, plus the ones
    it needs when the contract is bonded (in the US, the surety's consent).
    One finding per missing document, so the reader sees what to fetch.
    """

    rule_id = "retention_release.documents_attached"
    name = "The documents the release needs are attached"
    severity = Severity.ERROR
    category = RuleCategory.COMPLETENESS
    description = "A retention release must carry every document its event requires before it is approved"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        release = _section(context, "release")
        if not release:
            return []
        locale = _locale(context)
        attached = {str(doc.get("doc_role") or "") for doc in _rows(context, "documents")}
        results: list[RuleResult] = []
        for role in _data(context).get("required_documents") or []:
            if role in attached:
                continue
            label_key = _RELEASE_DOCUMENT_LABELS.get(str(role))
            results.append(
                self._result(
                    context,
                    passed=False,
                    element_ref=str(release.get("id", "")),
                    fail_key="retention_release.documents_attached.fail",
                    suggestion_key="retention_release.documents_attached.suggestion",
                    document=translate(label_key, locale=locale) if label_key else str(role),
                )
            )
        if not results:
            results.append(self._result(context, passed=True, element_ref=str(release.get("id", ""))))
        return results


class RetentionReleaseWithinAvailableRule(_ReleaseRule):
    """A release pays back no more than the retention still free to release.

    Other releases proposed or billed since this one was sized may have
    committed part of the same money.
    """

    rule_id = "retention_release.within_available"
    name = "The release is within the retention still held"
    severity = Severity.ERROR
    category = RuleCategory.CONSISTENCY
    description = "A retention release must not exceed the retention held and not committed to another release"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        release = _section(context, "release")
        if not release:
            return []
        currency = str(_data(context).get("currency") or "")
        amount = _money(release.get("amount"))
        available = _money(_data(context).get("available"))
        if amount - available <= _MONEY_EPSILON:
            return [self._result(context, passed=True, element_ref=str(release.get("id", "")))]
        return [
            self._result(
                context,
                passed=False,
                element_ref=str(release.get("id", "")),
                fail_key="retention_release.within_available.fail",
                suggestion_key="retention_release.within_available.suggestion",
                amount=sentence_amount(amount, currency),
                available=sentence_amount(available, currency),
            )
        ]


class RetentionReleasePeriodElapsedRule(_ReleaseRule):
    """A completion release waits out the jurisdiction's lien period.

    Where the province or state makes the owner hold the money until the lien
    period after the event has run (60 days after the certificate of
    substantial performance is published in Ontario), paying it earlier leaves
    the owner liable to lien claimants for the same money twice. The release
    has to say when the period started, and is approved from the day it ends.
    Whether a lien was preserved meanwhile is for the person approving to
    check; the rule only keeps the date.
    """

    rule_id = "retention_release.release_period_elapsed"
    name = "The lien period before the release has run"
    severity = Severity.ERROR
    category = RuleCategory.COMPLIANCE
    description = "A completion release is approved only after the lien period its jurisdiction sets has run"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        release = _section(context, "release")
        period = _section(context, "release_period")
        ref = str(release.get("id", ""))
        if not release or not period or str(release.get("event") or "") not in LIEN_PERIOD_EVENTS:
            return []
        days = int(period.get("days") or 0)
        reference = str(period.get("reference") or "")
        started = _iso_day(_data(context).get("period_started_on"))
        if started is None:
            return [
                self._result(
                    context,
                    passed=False,
                    element_ref=ref,
                    fail_key="retention_release.release_period_elapsed.fail_no_start",
                    suggestion_key="retention_release.release_period_elapsed.suggestion_no_start",
                    days=days,
                    reference=reference,
                )
            ]
        ends = started + timedelta(days=days)
        today = _iso_day(_data(context).get("today")) or date.today()
        if today >= ends:
            return [self._result(context, passed=True, element_ref=ref)]
        return [
            self._result(
                context,
                passed=False,
                element_ref=ref,
                fail_key="retention_release.release_period_elapsed.fail_early",
                suggestion_key="retention_release.release_period_elapsed.suggestion_early",
                days=days,
                reference=reference,
                started=started.isoformat(),
                ends=ends.isoformat(),
            )
        ]


RETENTION_RELEASE_RULES: tuple[type[ValidationRule], ...] = (
    RetentionReleaseDocumentsRule,
    RetentionReleaseWithinAvailableRule,
    RetentionReleasePeriodElapsedRule,
)


# ── payment_plan: a contract's instalments ───────────────────────────────


def _milestone_label(milestone: dict[str, Any]) -> str:
    return str(milestone.get("code") or milestone.get("name") or milestone.get("id") or "")


def _plan_totals(context: ValidationContext) -> tuple[Decimal, Decimal, str]:
    """The contract sum, what the instalments add up to, and the currency."""
    contract = _contract(context)
    scheduled = sum((_money(m.get("amount")) for m in _rows(context, "milestones")), Decimal("0"))
    return _money(contract.get("total_value")), scheduled, str(contract.get("currency") or "")


#: Message keys spelled out rather than built, so the bundle test can see
#: every key the rules ask for.
_TRIGGER_KEYS: dict[str, str] = {
    "completion": "payment_plan.triggers.completion",
    "approval": "payment_plan.triggers.approval",
}
_UNCHECKED_DEPOSIT_KEYS: dict[str, str] = {
    "below_threshold": "payment_plan.consumer_deposit_cap.below_threshold.fail",
    "other_currency": "payment_plan.consumer_deposit_cap.other_currency.fail",
}


class _PlanRule(_ClaimRule):
    """Shared result builder for the payment_plan rules."""

    standard = PAYMENT_PLAN_RULE_SET


class PaymentPlanTotalWithinContractRule(_PlanRule):
    """A payment plan cannot ask for more than the contract sum."""

    rule_id = "payment_plan.total_within_contract"
    name = "Instalments stay within the contract sum"
    severity = Severity.ERROR
    category = RuleCategory.CONSISTENCY
    description = "The instalments of a payment plan must not add up to more than the contract sum"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        total, scheduled, currency = _plan_totals(context)
        if not _rows(context, "milestones") or total <= 0:
            return []
        return [
            self._result(
                context,
                passed=scheduled - total <= _MONEY_EPSILON,
                element_ref=str(_contract(context).get("id", "")),
                fail_key="payment_plan.total_within_contract.fail",
                suggestion_key="payment_plan.total_within_contract.suggestion",
                scheduled=sentence_amount(scheduled, currency),
                total=sentence_amount(total, currency),
            )
        ]


class PaymentPlanPercentSumRule(_PlanRule):
    """A payment plan should schedule the whole contract sum.

    Only the shortfall is reported here; a plan over the sum is
    ``total_within_contract``'s finding, so one mistake is not shown twice.
    """

    rule_id = "payment_plan.percent_sum"
    name = "Instalments cover the contract sum"
    severity = Severity.WARNING
    category = RuleCategory.COMPLETENESS
    description = "The instalments of a payment plan should add up to the whole contract sum"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        total, scheduled, currency = _plan_totals(context)
        if not _rows(context, "milestones") or total <= 0:
            return []
        return [
            self._result(
                context,
                passed=total - scheduled <= _MONEY_EPSILON,
                element_ref=str(_contract(context).get("id", "")),
                fail_key="payment_plan.percent_sum.fail",
                suggestion_key="payment_plan.percent_sum.suggestion",
                percent=_percent((scheduled * 100 / total).quantize(Decimal("0.01"))),
                scheduled=sentence_amount(scheduled, currency),
                total=sentence_amount(total, currency),
            )
        ]


class PaymentPlanCompletionTriggerLinkedRule(_PlanRule):
    """An instalment due on completion should follow the schedule activity it waits for.

    Unlinked, its date is the one typed into the contract and stays there
    however far the work slips, so the client is shown a date that has
    already passed. Only instalments still pending are read: once reached,
    the date is history.
    """

    rule_id = "payment_plan.completion_trigger_linked"
    name = "Completion instalments follow the schedule"
    severity = Severity.WARNING
    category = RuleCategory.COMPLETENESS
    description = "An instalment triggered by completion or approval should be linked to a schedule activity"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        results: list[RuleResult] = []
        locale = _locale(context)
        for milestone in _rows(context, "milestones"):
            trigger = str(milestone.get("trigger") or "")
            if trigger not in SCHEDULE_DRIVEN_TRIGGERS or milestone.get("status") != "pending":
                continue
            results.append(
                self._result(
                    context,
                    passed=bool(milestone.get("activity_id")),
                    element_ref=str(milestone.get("id", "")),
                    fail_key="payment_plan.completion_trigger_linked.fail",
                    suggestion_key="payment_plan.completion_trigger_linked.suggestion",
                    milestone=_milestone_label(milestone),
                    trigger=translate(_TRIGGER_KEYS[trigger], locale=locale),
                )
            )
        return results


class PaymentPlanScheduleDonePlanPendingRule(_PlanRule):
    """The schedule says the work is done, the instalment still waits for it.

    The schedule reaches an instalment only while its contract is active, and
    only one triggered by completion. An instalment linked before activation
    is caught up when the contract goes active; one the schedule could not
    move (approval, a contract never activated, a missed event) stays pending
    with nothing to show for it, and cannot be claimed. Read for instalments
    linked to an activity the schedule reports complete.
    """

    rule_id = "payment_plan.schedule_done_plan_pending"
    name = "Completed milestones release their instalments"
    severity = Severity.WARNING
    category = RuleCategory.CONSISTENCY
    description = "An instalment linked to a completed schedule milestone should not still be pending"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        return [
            self._result(
                context,
                passed=milestone.get("status") != "pending",
                element_ref=str(milestone.get("id", "")),
                fail_key="payment_plan.schedule_done_plan_pending.fail",
                suggestion_key="payment_plan.schedule_done_plan_pending.suggestion",
                milestone=str(milestone.get("activity_name") or milestone.get("activity_id") or ""),
                instalment=_milestone_label(milestone),
            )
            for milestone in _rows(context, "milestones")
            if milestone.get("activity_id") and _truthy(milestone.get("activity_completed"))
        ]


class PaymentPlanClientVisibleRequiresActiveRule(_PlanRule):
    """An instalment is shown to the client only once the contract is in force.

    The portal shows the plan of an active or completed contract; marking an
    instalment of a draft visible promises the client dates and amounts that
    are still being negotiated.
    """

    rule_id = "payment_plan.client_visible_requires_active"
    name = "Client sees instalments of a contract in force only"
    severity = Severity.ERROR
    category = RuleCategory.CONSISTENCY
    description = "An instalment shown to the client must belong to an active or completed contract"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        status = str(_contract(context).get("status") or "")
        return [
            self._result(
                context,
                passed=status in PLAN_CLIENT_VISIBLE_CONTRACT_STATUSES,
                element_ref=str(milestone.get("id", "")),
                fail_key="payment_plan.client_visible_requires_active.fail",
                suggestion_key="payment_plan.client_visible_requires_active.suggestion",
                milestone=_milestone_label(milestone),
                status=status,
            )
            for milestone in _rows(context, "milestones")
            if _truthy(milestone.get("client_visible"))
        ]


class PaymentPlanConsumerDepositCapRule(_PlanRule):
    """What a plan asks up front, against the statutory ceiling where the project is.

    The ceiling comes from :data:`~app.modules.contracts.payment_plan.DEPOSIT_LIMITS`,
    found by the project's ISO 3166-2 subdivision. It warns rather than blocks:
    the table is research nobody has checked for a given contract, a statute
    covers consumer work of one kind only, and some carry exemptions (a bond,
    special-order materials) the plan cannot see. Where it cannot compare at
    all, because the contract is in another currency or below the threshold,
    it says so as information rather than passing in silence.
    """

    rule_id = "payment_plan.consumer_deposit_cap"
    name = "Deposit within the statutory limit"
    severity = Severity.WARNING
    category = RuleCategory.COMPLIANCE
    description = "The deposit a plan asks for should not exceed the statutory limit where the project is"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        limit = deposit_limit_for(_section(context, "project").get("subdivision_code"))
        deposits = [m for m in _rows(context, "milestones") if m.get("kind") == "deposit"]
        if limit is None or not deposits:
            return []
        total, _scheduled, currency = _plan_totals(context)
        deposit = sum((_money(m.get("amount")) for m in deposits), Decimal("0"))
        check = check_deposit(limit, price=total, deposit=deposit, currency=currency)
        element_ref = str(_contract(context).get("id", ""))
        source = {
            "jurisdiction": limit.jurisdiction,
            "reference": limit.reference,
            "source_url": limit.source_url,
            "checked_on": limit.checked_on,
            "verified": limit.verified,
        }
        if check.outcome in ("other_currency", "below_threshold"):
            return [
                self._result(
                    context,
                    passed=False,
                    element_ref=element_ref,
                    fail_key=_UNCHECKED_DEPOSIT_KEYS[check.outcome],
                    suggestion_key="payment_plan.consumer_deposit_cap.unchecked.suggestion",
                    severity=Severity.INFO,
                    currency=currency,
                    limit_currency=limit.currency,
                    **source,
                )
            ]
        return [
            self._result(
                context,
                passed=check.outcome == "within",
                element_ref=element_ref,
                fail_key="payment_plan.consumer_deposit_cap.fail",
                suggestion_key="payment_plan.consumer_deposit_cap.suggestion",
                deposit=sentence_amount(deposit, currency),
                ceiling=sentence_amount(check.ceiling or Decimal("0"), currency),
                exemption=limit.exemption,
                **source,
            )
        ]


PAYMENT_PLAN_RULES: tuple[type[ValidationRule], ...] = (
    PaymentPlanTotalWithinContractRule,
    PaymentPlanPercentSumRule,
    PaymentPlanCompletionTriggerLinkedRule,
    PaymentPlanScheduleDonePlanPendingRule,
    PaymentPlanClientVisibleRequiresActiveRule,
    PaymentPlanConsumerDepositCapRule,
)


async def _claim_project(session: Any, source_id: Any) -> Any:
    """The project that owns a progress claim, for the statutory tax lines."""
    from app.modules.contracts.service import ContractsService  # noqa: PLC0415

    return await ContractsService(session).claim_project_id(source_id)


def _register_claim_as_tax_source() -> None:
    """Tell the tax module that a progress claim belongs to this module.

    The statutory tax lines are filed on a document by its id, and refuse
    every kind of document nobody has claimed. Without this a claim's taxes
    could be neither stored nor read. The tax module is optional, so its
    absence is not an error: there are then no tax lines to guard.
    """
    try:
        from app.modules.tax_withholding.source_owners import register_source_owner  # noqa: PLC0415
    except ModuleNotFoundError as exc:
        if exc.name not in {"app.modules.tax_withholding", "app.modules.tax_withholding.source_owners"}:
            raise
        logger.info("contracts: no tax module on this install, progress claims not registered as a tax source")
        return
    register_source_owner("progress_claim", _claim_project)


# ── Public works limits ──────────────────────────────────────────────────────
#
# Two rules in the ``contracts`` set read the statutory limits of
# :mod:`app.modules.contracts.public_procurement`. Both are silent unless the
# context carries ``project: {"country_code", "works": "public"}`` for a
# country that has a row there, and the contract is not a subcontract (a main
# contractor letting work is not a public buyer). The context the service adds
# for them::
#
#     "project": {"country_code": "EG", "works": "public" | "private" | None},
#     "contract": {..., "counterparty_type", "total_value", "retention_percent",
#                  "start_date", "end_date"},
#     "securities": [{"security_type", "status", "amount", "percent_of_contract"}],
#     "ld_clauses": [{"id", "per_day_amount", "max_amount"}],


#: Message keys of the public works findings, written out whole so the bundle
#: tests can see every key the rules ask for.
_PUBLIC_WORKS_KEYS: dict[str, tuple[str, str]] = {
    "retention_above_limit": (
        "public_works.retention_above_limit.fail",
        "public_works.retention_above_limit.suggestion",
    ),
    "advance_above_cap": (
        "public_works.advance_above_cap.fail",
        "public_works.advance_above_cap.suggestion",
    ),
    "delay_damages_uncapped": (
        "public_works.delay_damages_uncapped.fail",
        "public_works.delay_damages_uncapped.suggestion",
    ),
    "delay_damages_above_cap": (
        "public_works.delay_damages_above_cap.fail",
        "public_works.delay_damages_above_cap.suggestion",
    ),
    "performance_security_missing": (
        "public_works.performance_security_missing.fail",
        "public_works.performance_security_missing.suggestion",
    ),
    "performance_security_below": (
        "public_works.performance_security_below.fail",
        "public_works.performance_security_below.suggestion",
    ),
    "advance_below_minimum": (
        "public_works.advance_below_minimum.fail",
        "public_works.advance_below_minimum.suggestion",
    ),
    "advance_above_maximum": (
        "public_works.advance_above_maximum.fail",
        "public_works.advance_above_maximum.suggestion",
    ),
    "delay_damages_rate_differs": (
        "public_works.delay_damages_rate_differs.fail",
        "public_works.delay_damages_rate_differs.suggestion",
    ),
    "delay_damages_above_general_conditions": (
        "public_works.delay_damages_above_general_conditions.fail",
        "public_works.delay_damages_above_general_conditions.suggestion",
    ),
}
_PRICE_ADJUSTMENT_KEYS: dict[str, tuple[str, str]] = {
    "no_coefficients": (
        "public_works.price_adjustment.no_coefficients.fail",
        "public_works.price_adjustment.no_coefficients.suggestion",
    ),
    "duplicate_item": (
        "public_works.price_adjustment.duplicate_item.fail",
        "public_works.price_adjustment.duplicate_item.suggestion",
    ),
    "coefficient_not_a_number": (
        "public_works.price_adjustment.coefficient_not_a_number.fail",
        "public_works.price_adjustment.coefficient_not_a_number.suggestion",
    ),
    "coefficient_not_positive": (
        "public_works.price_adjustment.coefficient_not_positive.fail",
        "public_works.price_adjustment.coefficient_not_positive.suggestion",
    ),
    "coefficient_negative": (
        "public_works.price_adjustment.coefficient_negative.fail",
        "public_works.price_adjustment.coefficient_negative.suggestion",
    ),
    "coefficient_sum_not_below_one": (
        "public_works.price_adjustment.coefficient_sum_not_below_one.fail",
        "public_works.price_adjustment.coefficient_sum_not_below_one.suggestion",
    ),
    "coefficient_sum_above_one": (
        "public_works.price_adjustment.coefficient_sum_above_one.fail",
        "public_works.price_adjustment.coefficient_sum_above_one.suggestion",
    ),
    "no_coefficients_advisory": (
        "public_works.price_adjustment.no_coefficients_advisory.fail",
        "public_works.price_adjustment.no_coefficients_advisory.suggestion",
    ),
    "coefficient_sum_not_one": (
        "public_works.price_adjustment.coefficient_sum_not_one.fail",
        "public_works.price_adjustment.coefficient_sum_not_one.suggestion",
    ),
    "unknown_regime": (
        "public_works.price_adjustment.unknown_regime.fail",
        "public_works.price_adjustment.unknown_regime.suggestion",
    ),
    "non_adjustable_portion_out_of_range": (
        "public_works.price_adjustment.non_adjustable_portion_out_of_range.fail",
        "public_works.price_adjustment.non_adjustable_portion_out_of_range.suggestion",
    ),
    "not_a_number": (
        "public_works.price_adjustment.non_adjustable_portion_out_of_range.fail",
        "public_works.price_adjustment.non_adjustable_portion_out_of_range.suggestion",
    ),
}
_SUBCONTRACT_KEYS: dict[str, tuple[str, str]] = {
    "direct_payment_waived": (
        "works_contract.direct_payment_waived.fail",
        "works_contract.direct_payment_waived.suggestion",
    ),
    "direct_payment_unstated": (
        "works_contract.direct_payment_unstated.fail",
        "works_contract.direct_payment_unstated.suggestion",
    ),
    "payment_guarantee_missing": (
        "works_contract.payment_guarantee_missing.fail",
        "works_contract.payment_guarantee_missing.suggestion",
    ),
    "private_retention_above_limit": (
        "works_contract.private_retention_above_limit.fail",
        "works_contract.private_retention_above_limit.suggestion",
    ),
}


def _public_works_country(context: ValidationContext) -> str | None:
    """The country whose public works law binds this contract, or ``None``."""
    from app.modules.contracts.public_procurement import has_public_works_limits  # noqa: PLC0415

    project = _data(context).get("project")
    if not isinstance(project, dict) or str(project.get("works") or "").strip().lower() != "public":
        return None
    contract = _contract(context)
    if not contract or str(contract.get("counterparty_type") or "").strip().lower() == "subcontractor":
        return None
    country = str(project.get("country_code") or "").strip().upper()
    return country if has_public_works_limits(country) else None


def _tender_day(contract: dict[str, Any]) -> date | None:
    """The day the contract's tender was floated, which picks the law that governs it.

    Read from ``terms.tender_date``; a contract that does not record it falls
    back to its start date, the latest day the tender can have been floated,
    and then to the law in force today.
    """
    terms = contract.get("terms") if isinstance(contract.get("terms"), dict) else {}
    for raw in (terms.get("tender_date"), contract.get("start_date")):
        day = _iso_day(str(raw or "")[:10])
        if day is not None:
            return day
    return None


def _dec_or_none(raw: Any) -> Decimal | None:
    if raw in (None, ""):
        return None
    try:
        value = Decimal(str(raw))
    except (InvalidOperation, ValueError):
        return None
    return value if value.is_finite() else None


def _pct_text(value: Decimal) -> str:
    return format(value.quantize(Decimal("0.01")).normalize(), "f")


class _PublicWorksRule(_ClaimRule):
    """Shared plumbing for the public works rules: the ``contracts`` set and the limits row."""

    standard = CONTRACTS_RULE_SET
    category = RuleCategory.COMPLIANCE


class PublicWorksLimitsRule(_PublicWorksRule):
    """A public works contract stays within its country's statutory limits."""

    rule_id = "contracts.public_works_limits"
    name = "Public works contract within the statutory limits"
    severity = Severity.ERROR
    description = (
        "On public works, retention, the advance payment and the cap on delay damages stay within the "
        "procurement law's limits, and the performance security is recorded."
    )

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        from app.modules.contracts.public_procurement import (  # noqa: PLC0415
            is_derogable,
            limit_value,
            limit_value_on,
            public_works_limits,
        )

        country = _public_works_country(context)
        if country is None:
            return []
        contract = _contract(context)
        limits = public_works_limits(country, tender_date=_tender_day(contract))
        ref = str(contract.get("id", ""))
        terms = contract.get("terms") if isinstance(contract.get("terms"), dict) else {}
        value = _dec_or_none(contract.get("total_value"))
        out: list[RuleResult] = []

        def fail(fail_key: str, severity: Severity | None = None, **params: Any) -> None:
            out.append(
                self._result(
                    context,
                    passed=False,
                    element_ref=ref,
                    fail_key=_PUBLIC_WORKS_KEYS[fail_key][0],
                    suggestion_key=_PUBLIC_WORKS_KEYS[fail_key][1],
                    severity=severity,
                    country=country,
                    **params,
                )
            )

        sme = _truthy(terms.get("contractor_is_sme"))
        buyer = str(terms.get("public_buyer_category") or "").strip().lower()
        # The SME tiers bind procedures launched after they took effect; the
        # contract start stands in when the launch date was not recorded.
        launched = _iso_day(str(terms.get("procedure_launch_date") or contract.get("start_date") or "")[:10])
        sme_large_buyer = sme and buyer in ("state", "large_public_body")

        retention_limit = limit_value(limits, "retention_percent")
        if sme_large_buyer:
            retention_limit = limit_value_on(limits, "retention_percent_sme", launched) or retention_limit
        retention = _dec_or_none(contract.get("retention_percent"))
        if retention_limit is not None and retention is not None and retention > retention_limit:
            fail("retention_above_limit", percent=_pct_text(retention), limit=_pct_text(retention_limit))

        def percent_of_contract(security: dict[str, Any]) -> Decimal | None:
            stated = _dec_or_none(security.get("percent_of_contract"))
            if stated is not None:
                return stated
            amount = _dec_or_none(security.get("amount"))
            if amount is None or not value:
                return None
            return amount / value * Decimal("100")

        live = [s for s in _rows(context, "securities") if s.get("status") not in ("released", "expired")]
        approved = _truthy(terms.get("advance_payment_mof_approval"))
        # The advance as the terms state it, else as the advance bonds cover it.
        stated_advance = _dec_or_none(terms.get("advance_payment_percent"))
        if stated_advance is not None:
            advances = [stated_advance]
        else:
            advances = [
                p
                for p in (percent_of_contract(s) for s in live if s.get("security_type") == "advance_payment_bond")
                if p is not None
            ]
        advance_cap = (limit_value(limits, "advance_payment_max_percent_sme") if sme else None) or limit_value(
            limits, "advance_payment_max_percent"
        )
        if advance_cap is not None and not approved:
            derogable = is_derogable(limits, "advance_payment_max_percent")
            for percent in advances:
                if percent > advance_cap:
                    fail(
                        "advance_above_maximum" if derogable else "advance_above_cap",
                        severity=Severity.WARNING if derogable else None,
                        percent=_pct_text(percent),
                        limit=_pct_text(advance_cap),
                    )
        advance_floor = limit_value_on(limits, "advance_payment_min_percent", launched)
        if sme and buyer == "state":
            advance_floor = limit_value_on(limits, "advance_payment_min_percent_sme", launched) or advance_floor
        elif sme and buyer == "large_public_body":
            advance_floor = (
                limit_value_on(limits, "advance_payment_min_percent_sme_large_body", launched) or advance_floor
            )
        if advance_floor is not None:
            # Zero is an advance the contractor renounced, which the law allows.
            for percent in advances:
                if Decimal("0") < percent < advance_floor:
                    fail("advance_below_minimum", percent=_pct_text(percent), limit=_pct_text(advance_floor))

        damages_cap = limit_value(limits, "delay_damages_cap_percent_works_long_delay")
        cap_derogable = is_derogable(limits, "delay_damages_cap_percent_works_long_delay")
        divisor = limit_value(limits, "delay_damages_daily_divisor")
        for clause in _rows(context, "ld_clauses"):
            cap_amount = _dec_or_none(clause.get("max_amount"))
            if damages_cap is not None and cap_amount is None:
                fail("delay_damages_uncapped", severity=Severity.WARNING, limit=_pct_text(damages_cap))
            elif damages_cap is not None and value and cap_amount is not None:
                percent = cap_amount / value * Decimal("100")
                if percent > damages_cap:
                    fail(
                        "delay_damages_above_general_conditions" if cap_derogable else "delay_damages_above_cap",
                        severity=Severity.WARNING if cap_derogable else None,
                        percent=_pct_text(percent),
                        limit=_pct_text(damages_cap),
                    )
            per_day = _dec_or_none(clause.get("per_day_amount"))
            if divisor and value and per_day is not None:
                expected = (value / divisor).quantize(Decimal("0.01"))
                if abs(per_day - expected) > Decimal("0.01"):
                    fail(
                        "delay_damages_rate_differs",
                        severity=Severity.WARNING,
                        amount=_pct_text(per_day),
                        expected=_pct_text(expected),
                        divisor=str(int(divisor)),
                    )

        security_rate = limit_value(limits, "performance_security_percent")
        if security_rate is not None:
            performance = [s for s in live if s.get("security_type") in (*PERFORMANCE_BOND_TYPES, "bank_guarantee")]
            if not performance:
                fail("performance_security_missing", severity=Severity.WARNING, limit=_pct_text(security_rate))
            else:

                def performance_percent(security: dict[str, Any]) -> Decimal:
                    # A combined bond may cover performance for less than its face amount.
                    cover = _dec_or_none(security.get("performance_cover"))
                    if cover is not None and value:
                        return cover / value * Decimal("100")
                    return percent_of_contract(security) or Decimal("0")

                best = max((performance_percent(s) for s in performance), default=Decimal("0"))
                if best < security_rate:
                    fail(
                        "performance_security_below",
                        severity=Severity.WARNING,
                        percent=_pct_text(best),
                        limit=_pct_text(security_rate),
                    )
        if out:
            return out
        return [self._result(context, passed=True, element_ref=ref)]


class PriceAdjustmentTermsRule(_PublicWorksRule):
    """Public works long enough to be price-adjusted by law carry valid coefficients."""

    rule_id = "contracts.price_adjustment_terms"
    name = "Price adjustment coefficients on qualifying public works"
    severity = Severity.ERROR
    description = (
        "Where the procurement law makes price adjustment mandatory for works of a minimum duration, the "
        "contract states the coefficients of its variable items and they satisfy the law."
    )

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        from app.modules.contracts.price_adjustment import (  # noqa: PLC0415
            coefficient_problems,
            qualifies,
            regime_for,
        )
        from app.modules.contracts.public_procurement import PUBLIC_WORKS_PRICE_ADJUSTMENT  # noqa: PLC0415

        country = _public_works_country(context)
        regime_code = PUBLIC_WORKS_PRICE_ADJUSTMENT.get(country or "")
        regime = regime_for(regime_code)
        if regime is None:
            return []
        contract = _contract(context)
        ref = str(contract.get("id", ""))
        # Contract dates are stored as text and may carry a time; the day is what counts.
        start = _iso_day(str(contract.get("start_date") or "")[:10])
        end = _iso_day(str(contract.get("end_date") or "")[:10])
        if qualifies(str(regime_code), start, end) is not True:
            return []
        terms = contract.get("terms") if isinstance(contract.get("terms"), dict) else {}
        block = terms.get("price_adjustment") if isinstance(terms.get("price_adjustment"), dict) else {}
        mandatory = bool(regime.get("mandatory"))
        if not mandatory and _truthy(block.get("firm_price")):
            # Where revision is a judgement (France: only with a significant
            # raw-material share), a contract that recorded a firm price chose.
            return [self._result(context, passed=True, element_ref=ref)]
        rows = [r for r in block.get("coefficients") or [] if isinstance(r, dict)]
        problems = coefficient_problems(regime, [(str(r.get("item") or ""), r.get("coefficient")) for r in rows])
        if not problems:
            return [self._result(context, passed=True, element_ref=ref)]
        months = str(regime.get("min_duration_months") or "")
        out: list[RuleResult] = []
        for p in problems:
            key = p["problem"]
            severity = None
            if key == "no_coefficients" and not mandatory:
                key, severity = "no_coefficients_advisory", Severity.WARNING
            out.append(
                self._result(
                    context,
                    passed=False,
                    element_ref=ref,
                    fail_key=_PRICE_ADJUSTMENT_KEYS[key][0],
                    suggestion_key=_PRICE_ADJUSTMENT_KEYS[key][1],
                    severity=severity,
                    country=country,
                    months=months,
                    item=p["item"],
                )
            )
        return out


class ContractPriceAdjustmentFormulaRule(_PublicWorksRule):
    """A contract that names a price adjustment regime carries a formula that regime accepts.

    Contract price adjustment is often chosen by the contract rather than
    imposed by law (South Africa's CPAP, a FIDIC indexation clause). Where
    ``terms.price_adjustment.regime`` names one, its coefficients and its
    non-adjustable portion are checked. Public works already checked by
    ``contracts.price_adjustment_terms`` under the same regime are skipped.
    """

    rule_id = "contracts.price_adjustment_formula"
    name = "Price adjustment formula the named regime accepts"
    severity = Severity.ERROR
    description = (
        "A contract that names a price adjustment regime states coefficients that regime accepts and, where "
        "the regime has one, a portion not subject to adjustment between zero and one."
    )

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        from app.modules.contracts.price_adjustment import (  # noqa: PLC0415
            PriceAdjustmentError,
            coefficient_problems,
            non_adjustable_portion_for,
            regime_for,
        )
        from app.modules.contracts.public_procurement import PUBLIC_WORKS_PRICE_ADJUSTMENT  # noqa: PLC0415

        contract = _contract(context)
        terms = contract.get("terms") if isinstance(contract.get("terms"), dict) else {}
        block = terms.get("price_adjustment") if isinstance(terms.get("price_adjustment"), dict) else {}
        code = str(block.get("regime") or "").strip()
        if not code or _truthy(block.get("firm_price")):
            return []
        if code == PUBLIC_WORKS_PRICE_ADJUSTMENT.get(_public_works_country(context) or ""):
            return []
        ref = str(contract.get("id", ""))
        regime = regime_for(code)
        problems: list[dict[str, str]]
        if regime is None:
            problems = [{"problem": "unknown_regime", "item": code}]
        else:
            rows = [r for r in block.get("coefficients") or [] if isinstance(r, dict)]
            problems = coefficient_problems(regime, [(str(r.get("item") or ""), r.get("coefficient")) for r in rows])
            try:
                non_adjustable_portion_for(regime, block.get("non_adjustable_portion"))
            except PriceAdjustmentError as exc:
                problems.append({"problem": exc.problem, "item": str(block.get("non_adjustable_portion"))})
        if not problems:
            return [self._result(context, passed=True, element_ref=ref)]
        return [
            self._result(
                context,
                passed=False,
                element_ref=ref,
                fail_key=_PRICE_ADJUSTMENT_KEYS[p["problem"]][0],
                suggestion_key=_PRICE_ADJUSTMENT_KEYS[p["problem"]][1],
                months="",
                item=p["item"],
            )
            for p in problems
        ]


# ── Subcontractors and private works ────────────────────────────────────────
#
# Three rules read :mod:`app.modules.contracts.subcontract_protection` and the
# private works variant of :mod:`app.modules.contracts.country_defaults`. They
# speak only where the project records its works and the country has a row.


def _project_works(context: ValidationContext) -> tuple[str, str]:
    project = _data(context).get("project")
    if not isinstance(project, dict):
        return "", ""
    works = str(project.get("works") or "").strip().lower()
    return works, str(project.get("country_code") or "").strip().upper()


def _is_subcontract(contract: dict[str, Any]) -> bool:
    return str(contract.get("counterparty_type") or "").strip().lower() == "subcontractor"


def _terms(contract: dict[str, Any]) -> dict[str, Any]:
    return contract.get("terms") if isinstance(contract.get("terms"), dict) else {}


class SubcontractDirectPaymentRule(_PublicWorksRule):
    """On public works, a subcontract above the threshold is paid by the buyer directly."""

    rule_id = "contracts.subcontract_direct_payment"
    name = "Direct payment of a subcontractor on public works"
    severity = Severity.ERROR
    description = (
        "On public works, an accepted subcontractor whose share reaches the statutory amount is paid directly "
        "by the public buyer, and the right cannot be waived."
    )

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        from app.modules.contracts.subcontract_protection import protection_for  # noqa: PLC0415

        works, country = _project_works(context)
        contract = _contract(context)
        row = protection_for(country)
        if works != "public" or row is None or not contract or not _is_subcontract(contract):
            return []
        threshold = row["public_direct_payment_min_amount"]["value"]
        amount = _dec_or_none(contract.get("total_value"))
        if threshold is None or amount is None or amount < Decimal(str(threshold)):
            return []
        ref = str(contract.get("id", ""))
        stated = _terms(contract).get("direct_payment")
        if stated is None or stated == "":
            key, severity = "direct_payment_unstated", Severity.WARNING
        elif _truthy(stated):
            return [self._result(context, passed=True, element_ref=ref)]
        else:
            key, severity = "direct_payment_waived", None
        return [
            self._result(
                context,
                passed=False,
                element_ref=ref,
                fail_key=_SUBCONTRACT_KEYS[key][0],
                suggestion_key=_SUBCONTRACT_KEYS[key][1],
                severity=severity,
                country=country,
                amount=_pct_text(amount),
                limit=str(threshold),
            )
        ]


class SubcontractPaymentGuaranteeRule(_PublicWorksRule):
    """On private works, a subcontract carries the payment guarantee the law asks of the main contractor."""

    rule_id = "contracts.subcontract_payment_guarantee"
    name = "Payment guarantee for a subcontractor on private works"
    severity = Severity.WARNING
    description = (
        "On private works, the main contractor guarantees the subcontractor's payment by a bank guarantee or "
        "a delegation of payment, without which the subcontract can be voided."
    )

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        from app.modules.contracts.subcontract_protection import protection_for  # noqa: PLC0415

        works, country = _project_works(context)
        contract = _contract(context)
        row = protection_for(country)
        if works != "private" or row is None or not contract or not _is_subcontract(contract):
            return []
        accepted = row["private_payment_guarantee_kinds"]["value"]
        if not accepted:
            return []
        ref = str(contract.get("id", ""))
        kind = str(_terms(contract).get("payment_guarantee") or "").strip().lower()
        if kind in accepted:
            return [self._result(context, passed=True, element_ref=ref)]
        return [
            self._result(
                context,
                passed=False,
                element_ref=ref,
                fail_key=_SUBCONTRACT_KEYS["payment_guarantee_missing"][0],
                suggestion_key=_SUBCONTRACT_KEYS["payment_guarantee_missing"][1],
                country=country,
            )
        ]


class PrivateWorksRetentionCapRule(_PublicWorksRule):
    """On private works, retention stays within a ceiling the country's statute sets."""

    rule_id = "contracts.private_works_retention_cap"
    name = "Retention on private works within the statutory ceiling"
    severity = Severity.ERROR
    description = (
        "Where a country's law caps retention on private works, a contract on a project recorded as private "
        "holds no more than that."
    )

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        from app.modules.contracts.country_defaults import resolve_contract_defaults  # noqa: PLC0415

        works, country = _project_works(context)
        contract = _contract(context)
        if works != "private" or not country or not contract:
            return []
        defaults = resolve_contract_defaults(country, works="private")
        # Only a country with its own private works variant whose ceiling is a
        # statute: a usual figure, or a ceiling written for all works, is not
        # this rule's to enforce.
        if defaults is None or defaults.get("works") != "private":
            return []
        source = (defaults.get("sources") or {}).get("retention_cap_percent") or {}
        limit = _dec_or_none((defaults.get("values") or {}).get("retention_cap_percent"))
        if source.get("source") != "statute" or limit is None:
            return []
        ref = str(contract.get("id", ""))
        retention = _dec_or_none(contract.get("retention_percent"))
        if retention is None or retention <= limit:
            return [self._result(context, passed=True, element_ref=ref)]
        return [
            self._result(
                context,
                passed=False,
                element_ref=ref,
                fail_key=_SUBCONTRACT_KEYS["private_retention_above_limit"][0],
                suggestion_key=_SUBCONTRACT_KEYS["private_retention_above_limit"][1],
                country=country,
                percent=_pct_text(retention),
                limit=_pct_text(limit),
            )
        ]


PUBLIC_WORKS_RULES: tuple[type[ValidationRule], ...] = (
    PublicWorksLimitsRule,
    PriceAdjustmentTermsRule,
    ContractPriceAdjustmentFormulaRule,
    SubcontractDirectPaymentRule,
    SubcontractPaymentGuaranteeRule,
    PrivateWorksRetentionCapRule,
)


class _CompletionRule(_ClaimRule):
    """A finding about the contractual completion date; silent on a contract that states none."""

    standard = CONTRACTS_RULE_SET
    severity = Severity.WARNING
    category = RuleCategory.CONSISTENCY
    fail_key = ""
    suggestion_key = ""

    def problem(self, completion: dict[str, Any], contract: dict[str, Any]) -> dict[str, Any] | None:
        """What the message names when something is wrong, else None."""
        raise NotImplementedError

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        completion = _section(context, "completion")
        if not completion.get("completion_date"):
            return []
        contract = _contract(context)
        found = self.problem(completion, contract)
        return [
            self._result(
                context,
                passed=found is None,
                element_ref=str(contract.get("id", "")),
                fail_key=self.fail_key,
                suggestion_key=self.suggestion_key,
                **(found or {}),
            )
        ]


class CompletionAfterStartRule(_CompletionRule):
    """The works cannot be due before the contract starts."""

    rule_id = "contracts.completion_after_start"
    name = "Completion date after the contract start"
    description = "The contractual completion date should not be earlier than the start of the contract"
    fail_key = "completion.after_start.fail"
    suggestion_key = "completion.after_start.suggestion"

    def problem(self, completion: dict[str, Any], contract: dict[str, Any]) -> dict[str, Any] | None:
        start, due = _iso_day(contract.get("start_date")), _iso_day(completion["completion_date"])
        return {"date": due, "start": start} if start and due and due < start else None


class CompletionMatchesDecisionRule(_CompletionRule):
    """The date worked out from the granted days should be the one the latest decision states."""

    rule_id = "contracts.completion_matches_decision"
    name = "Revised completion date agrees with the decision"
    description = "The date worked out from the granted days should match the date the latest decision states"
    fail_key = "completion.matches_decision.fail"
    suggestion_key = "completion.matches_decision.suggestion"

    def problem(self, completion: dict[str, Any], contract: dict[str, Any]) -> dict[str, Any] | None:
        revised, stated = completion.get("revised_date"), str(completion.get("stated_date") or "")[:10]
        if not revised or not stated or revised == stated:
            return None
        return {"date": revised, "stated": stated, "source": completion.get("stated_source") or ""}


class ExtensionCountedOnceRule(_CompletionRule):
    """Two registers granting the same days may hold one extension twice."""

    rule_id = "contracts.extension_counted_once"
    name = "An extension of time is counted once"
    description = "Extensions of the same length from different registers may be one extension recorded twice"
    fail_key = "completion.counted_once.fail"
    suggestion_key = "completion.counted_once.suggestion"

    def problem(self, completion: dict[str, Any], contract: dict[str, Any]) -> dict[str, Any] | None:
        rows = [e for e in completion.get("extensions") or [] if e.get("may_repeat")]
        return {"records": ", ".join(str(e.get("code") or e.get("title") or "") for e in rows)} if rows else None


COMPLETION_RULES: tuple[type[ValidationRule], ...] = (
    CompletionAfterStartRule,
    CompletionMatchesDecisionRule,
    ExtensionCountedOnceRule,
)


def register_contracts_validation_rules() -> None:
    """Register the contracts rules with the platform rule registry."""
    for rule_class in COMPLETION_RULES:
        rule_registry.register(rule_class(), [CONTRACTS_RULE_SET])
    rule_registry.register(ContractPartyRolesRule(), [CONTRACTS_RULE_SET])
    for rule_class in PUBLIC_WORKS_RULES:
        rule_registry.register(rule_class(), [CONTRACTS_RULE_SET])
    rule_registry.register(ContractPerformanceBondRule(), [CONTRACTS_RULE_SET])
    rule_registry.register(ContractRetentionPolicySingleRule(), [CONTRACTS_RULE_SET])
    rule_registry.register(EOTDaysRule(), [CONTRACTS_RULE_SET])
    rule_registry.register(ContractTemplatePinnedRule(), [CONTRACTS_RULE_SET])
    rule_registry.register(ContractTemplateClausesRule(), [CONTRACTS_RULE_SET])
    # The VAT regime a contract is taxed under, read against the country data
    # in app.core.vat_regimes; their own file because they are about tax law.
    from app.modules.contracts.vat_regime_rules import (  # noqa: PLC0415
        ClaimVatRegimeInForceRule,
        ContractVatRegimeEligibleRule,
        ContractVatRegimeKnownRule,
    )

    rule_registry.register(ContractVatRegimeKnownRule(), [CONTRACTS_RULE_SET])
    rule_registry.register(ContractVatRegimeEligibleRule(), [CONTRACTS_RULE_SET])
    rule_registry.register(ClaimVatRegimeInForceRule(), [PAY_APPLICATION_RULE_SET])
    for rule_class in PAY_APPLICATION_RULES:
        rule_registry.register(rule_class(), [PAY_APPLICATION_RULE_SET])
    for rule_class in RETENTION_RELEASE_RULES:
        rule_registry.register(rule_class(), [RETENTION_RELEASE_RULE_SET])
    for rule_class in PAYMENT_PLAN_RULES:
        rule_registry.register(rule_class(), [PAYMENT_PLAN_RULE_SET])
    # The payment certificate has its own rule set and its own file. It is
    # registered from here because this is the one registration the module's
    # startup already calls, so the gate at certification cannot find the set
    # missing on an install where everything else of this module is loaded.
    from app.modules.contracts.hakedis_rules import register_hakedis_rules  # noqa: PLC0415

    register_hakedis_rules()
    from app.modules.contracts.sov_breakdown_rules import register_sov_breakdown_rules  # noqa: PLC0415

    register_sov_breakdown_rules()
    _register_claim_as_tax_source()
    logger.debug(
        "contracts: registered 11 contract rules, %d payment application rules, %d retention release rules "
        "and %d payment plan rules",
        len(PAY_APPLICATION_RULES),
        len(RETENTION_RELEASE_RULES),
        len(PAYMENT_PLAN_RULES),
    )
