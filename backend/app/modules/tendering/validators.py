# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠Validation rule set ``tendering_sealed`` for the sealed submission mode.

The rules read the payload built by ``SealedTenderService.validation_payload``::

    {"mode", "deadline", "deadline_ok", "dual_opening", "first_approver_id",
     "opened_by", "opened", "bids": [{"bid_id", "has_receipt", "received_at",
     "on_time", "intact"}]}

Most of them are also enforced at write time. They exist as rules so a package
can be checked as a whole, after a deadline move or a direct database change.
"""

from __future__ import annotations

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
from app.core.validation.messages import translate as core_translate
from app.modules.tendering.messages import translate

SEALED_RULE_SET = "tendering_sealed"
PRICE_ROUND_RULE_SET = "tendering_price_round"


def _data(context: ValidationContext) -> dict[str, Any]:
    return context.data if isinstance(context.data, dict) else {}


def _locale(context: ValidationContext) -> str:
    return str((context.metadata or {}).get("locale") or "en")


def _text(context: ValidationContext, key: str, **params: object) -> str:
    """A message of the shared catalogues in the caller's locale."""
    return core_translate(key, locale=_locale(context), **params)


def _bids(context: ValidationContext) -> list[dict[str, Any]]:
    raw = _data(context).get("bids") or []
    return [b for b in raw if isinstance(b, dict)]


def _sealed(context: ValidationContext) -> bool:
    return _data(context).get("mode") == "sealed"


class _SealedRule(ValidationRule):
    standard = "tendering"
    category = RuleCategory.CONSISTENCY
    severity = Severity.ERROR

    def _result(self, passed: bool, ref: str, fail: str, suggestion: str) -> RuleResult:
        return RuleResult(
            rule_id=self.rule_id,
            rule_name=self.name,
            severity=self.severity,
            category=self.category,
            passed=passed,
            message="OK" if passed else fail,
            element_ref=ref,
            suggestion=None if passed else suggestion,
        )


class SealedDeadlineIsInstant(_SealedRule):
    rule_id = "tendering_sealed.deadline_is_instant"
    name = "Sealed deadline has time and zone"
    description = "A sealed tender needs a deadline with a clock time and a UTC offset."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        if not _sealed(context):
            return []
        ok = bool(_data(context).get("deadline_ok"))
        return [
            self._result(
                ok,
                "deadline",
                _text(context, "tendering_sealed.deadline_is_instant.fail"),
                _text(context, "tendering_sealed.deadline_is_instant.suggestion"),
            )
        ]


class SealedBidHasReceipt(_SealedRule):
    rule_id = "tendering_sealed.bid_has_receipt"
    name = "Sealed bid has a receipt"
    description = "Every bid on a sealed package came through a submission that issued a receipt."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        if not _sealed(context):
            return []
        return [
            self._result(
                bool(b.get("has_receipt")),
                str(b.get("bid_id", "")),
                _text(context, "tendering_sealed.bid_has_receipt.fail"),
                _text(context, "tendering_sealed.bid_has_receipt.suggestion"),
            )
            for b in _bids(context)
        ]


class SealedBidOnTime(_SealedRule):
    rule_id = "tendering_sealed.bid_on_time"
    name = "Sealed bid received before the deadline"
    description = "A sealed submission must be received before the deadline."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        if not _sealed(context):
            return []
        return [
            self._result(
                bool(b.get("on_time")),
                str(b.get("bid_id", "")),
                _text(context, "tendering_sealed.bid_on_time.fail"),
                _text(context, "tendering_sealed.bid_on_time.suggestion"),
            )
            for b in _bids(context)
            if b.get("has_receipt")
        ]


class SealedBidIntact(_SealedRule):
    rule_id = "tendering_sealed.bid_intact"
    name = "Sealed bid matches its receipt"
    description = "The stored content of a sealed bid still hashes to the digest on its receipt."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        if not _sealed(context):
            return []
        return [
            self._result(
                bool(b.get("intact")),
                str(b.get("bid_id", "")),
                _text(context, "tendering_sealed.bid_intact.fail"),
                _text(context, "tendering_sealed.bid_intact.suggestion"),
            )
            for b in _bids(context)
            if b.get("has_receipt")
        ]


class SealedDualOpeningDistinct(_SealedRule):
    rule_id = "tendering_sealed.dual_opening_distinct"
    name = "Two-person opening by two users"
    description = "A two-person opening is completed by a user other than the first approver."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        data = _data(context)
        if not _sealed(context) or not data.get("dual_opening") or not data.get("opened"):
            return []
        first, second = data.get("first_approver_id"), data.get("opened_by")
        ok = bool(first) and bool(second) and first != second
        return [
            self._result(
                ok,
                "opening",
                _text(context, "tendering_sealed.dual_opening_distinct.fail"),
                _text(context, "tendering_sealed.dual_opening_distinct.suggestion"),
            )
        ]


class _TenderFindingRule(ValidationRule):
    """A rule whose verdict comes from a pure function; the message key is the rule id tail."""

    standard = "universal"
    severity = Severity.WARNING
    category = RuleCategory.COMPLIANCE
    message_group = ""

    def _findings(self, data: dict[str, Any]) -> list[dict[str, str]]:
        raise NotImplementedError

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        """One failed result per finding, worded in the caller's locale."""
        data = context.data if isinstance(context.data, dict) else {}
        locale = _locale(context)
        out: list[RuleResult] = []
        for finding in self._findings(data):
            key = finding["rule_id"].rsplit(".", 1)[-1]
            params = {k: v for k, v in finding.items() if k != "rule_id"}
            out.append(
                RuleResult(
                    rule_id=self.rule_id,
                    rule_name=self.name,
                    severity=self.severity,
                    category=self.category,
                    passed=False,
                    message=translate(f"{self.message_group}.{key}.fail", locale),
                    element_ref=next(iter(params.values()), None),
                    suggestion=translate(f"{self.message_group}.{key}.suggestion", locale),
                    details={"check": finding["rule_id"], **params},
                )
            )
        return out


class ReminderPackageIsRemindable(_TenderFindingRule):
    rule_id = "tendering.reminder.remindable"
    name = "Package can be reminded"
    description = "A deadline reminder needs a package deadline and at least one invited firm with an email."
    message_group = "tendering_reminder"

    def _findings(self, data: dict[str, Any]) -> list[dict[str, str]]:
        from app.modules.tendering.reminders import findings

        if "package" not in data:  # another check of the set; nothing to remind about
            return []
        return findings(data.get("package"), list(data.get("recipients") or []))


class ExcerptsStayInScope(_TenderFindingRule):
    rule_id = "tendering.excerpt.consistent"
    name = "Drawing excerpts match the package"
    description = "Every excerpt line is a line of the package, and every excerpt document belongs to the project."
    message_group = "tendering_excerpt"

    def _findings(self, data: dict[str, Any]) -> list[dict[str, str]]:
        from app.modules.tendering.scope_excerpts import documents_missing, lines_outside_scope

        entries = list(data.get("entries") or [])
        found = lines_outside_scope(entries, set(map(str, data.get("scope_ids") or [])))
        if data.get("known_document_ids") is not None:
            found += documents_missing(entries, set(map(str, data["known_document_ids"])))
        return found


class SectionAwardIsConsistent(_TenderFindingRule):
    rule_id = "tendering.section_award.consistent"
    name = "Section award is consistent"
    description = "A section is awarded to a bid of the same package that prices at least one line of it."
    message_group = "tendering_section_award"

    def _findings(self, data: dict[str, Any]) -> list[dict[str, str]]:
        from app.modules.tendering.section_award import check_award

        return [f for entry in data.get("awards") or [] for f in check_award(entry)]


def register_tender_price_round_rules() -> None:
    """Register the price-round rules with the platform rule registry."""
    for rule in (ReminderPackageIsRemindable(), ExcerptsStayInScope(), SectionAwardIsConsistent()):
        rule_registry.register(rule, [PRICE_ROUND_RULE_SET])


async def excerpt_findings(entries: list[dict[str, Any]], scope_ids: set[str]) -> list[dict[str, Any]]:
    """Run the ``tendering_price_round`` set over a package's excerpts through the engine.

    Returns one finding per problem in the shape of :func:`scope_excerpts.lines_outside_scope`,
    plus ``message`` in the caller's language.
    """
    from app.core.i18n import get_locale  # noqa: PLC0415
    from app.core.validation.engine import validation_engine  # noqa: PLC0415

    register_tender_price_round_rules()
    report = await validation_engine.validate(
        data={"entries": entries, "scope_ids": sorted(scope_ids)},
        rule_sets=[PRICE_ROUND_RULE_SET],
        target_type="tender_excerpts",
        metadata={"locale": get_locale()},
    )
    out: list[dict[str, Any]] = []
    for r in report.results:
        if r.passed or r.is_engine_error:
            continue
        details = dict(r.details or {})
        out.append({"rule_id": details.pop("check", r.rule_id), **details, "message": r.message})
    return out


def register_tendering_validation_rules() -> None:
    """Register the sealed-mode rules with the platform rule registry."""
    for rule in (
        SealedDeadlineIsInstant(),
        SealedBidHasReceipt(),
        SealedBidOnTime(),
        SealedBidIntact(),
        SealedDualOpeningDistinct(),
    ):
        rule_registry.register(rule, [SEALED_RULE_SET])
    register_tendering_addenda_rules()
    register_tendering_parties_rules()
    register_tendering_contents_rules()
    register_award_rules()
    register_tendering_exchange_rules()
    register_tendering_award_rules()
    register_tender_price_round_rules()
    register_tendering_plan_rules()
    register_tendering_price_mirror_rules()


# ── Addenda, revisions, questions and bid bonds ─────────────────────────────
# Read the payload built by ``addenda.validation_payload``. Day thresholds come
# from the payload's ``rules`` (country data plus package overrides).

ADDENDA_RULE_SET = "tendering_addenda"


class _AddendaRule(_SealedRule):
    category = RuleCategory.COMPLIANCE


class AddendumAcknowledgedAtClosing(_AddendaRule):
    rule_id = "tendering_addenda.acknowledged_at_closing"
    name = "Every invited firm acknowledged every addendum at closing"
    description = "At closing, each published addendum is acknowledged by every firm it was issued to."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        data = _data(context)
        if not data.get("closed"):
            return []
        return [
            self._result(
                not a.get("pending_recipient_ids"),
                str(a.get("id", "")),
                _text(
                    context,
                    "tendering_addenda.acknowledged_at_closing.fail",
                    revision=a.get("revision_no"),
                    count=len(a.get("pending_recipient_ids") or []),
                ),
                _text(context, "tendering_addenda.acknowledged_at_closing.suggestion"),
            )
            for a in data.get("addenda") or []
        ]


class BidPricedCurrentRevision(_AddendaRule):
    rule_id = "tendering_addenda.bid_on_current_revision"
    name = "Bid priced on the current BOQ revision"
    description = "A bid priced on a superseded tender BOQ revision does not cover the changed lines."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        return [
            self._result(
                bool(b.get("revision_current")),
                str(b.get("bid_id", "")),
                _text(
                    context,
                    "tendering_addenda.bid_on_current_revision.fail",
                    priced=b.get("boq_revision_no"),
                    current=b.get("current_boq_revision"),
                ),
                _text(context, "tendering_addenda.bid_on_current_revision.suggestion"),
            )
            for b in _bids(context)
        ]


class QuestionAnsweredInTime(_AddendaRule):
    rule_id = "tendering_addenda.question_answered_in_time"
    name = "Bidder questions answered in time"
    description = "A question is answered no later than the configured number of days before closing."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        data = _data(context)
        need = int((data.get("rules") or {}).get("answer_min_days_before_closing") or 0)
        out = []
        for q in data.get("questions") or []:
            left = q.get("days_left")
            if left is None:
                continue
            late = left < need
            state = "answered" if q.get("answered") else "unanswered"
            out.append(
                self._result(
                    not late,
                    str(q.get("id", "")),
                    _text(
                        context,
                        f"tendering_addenda.question_answered_in_time.fail_{state}",
                        number=q.get("number"),
                        left=left,
                        required=need,
                    ),
                    _text(context, "tendering_addenda.question_answered_in_time.suggestion"),
                )
            )
        return out


class AddendumNotTooLate(_AddendaRule):
    rule_id = "tendering_addenda.addendum_not_too_late"
    name = "Addendum issued early enough before closing"
    description = "An addendum issued closer to closing than the configured minimum leaves bidders too little time."
    severity = Severity.WARNING

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        data = _data(context)
        need = int((data.get("rules") or {}).get("addendum_min_days_before_closing") or 0)
        return [
            self._result(
                a.get("days_before_closing") is None or int(a["days_before_closing"]) >= need,
                str(a.get("id", "")),
                _text(
                    context,
                    "tendering_addenda.addendum_not_too_late.fail",
                    revision=a.get("revision_no"),
                    days=a.get("days_before_closing"),
                    required=need,
                ),
                _text(context, "tendering_addenda.addendum_not_too_late.suggestion"),
            )
            for a in data.get("addenda") or []
        ]


class BidBondCoversValidity(_AddendaRule):
    rule_id = "tendering_addenda.bid_bond_covers_validity"
    name = "Bid bond runs past the bid validity"
    description = "A bid bond must not expire before the bid validity period ends, also after a deadline extension."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        data = _data(context)
        until = data.get("bid_validity_until")
        if not until:
            return []
        return [
            self._result(
                bool(b.get("expiry_date")) and str(b["expiry_date"]) >= str(until),
                str(b.get("guarantee_id", "")),
                _text(
                    context,
                    "tendering_addenda.bid_bond_covers_validity."
                    + ("fail" if b.get("expiry_date") else "fail_no_expiry"),
                    reference=b.get("reference"),
                    expiry=b.get("expiry_date"),
                    until=until,
                ),
                _text(context, "tendering_addenda.bid_bond_covers_validity.suggestion"),
            )
            for b in data.get("bonds") or []
        ]


def register_tendering_addenda_rules() -> None:
    """Register the addenda rules with the platform rule registry."""
    for rule in (
        AddendumAcknowledgedAtClosing(),
        BidPricedCurrentRevision(),
        QuestionAnsweredInTime(),
        AddendumNotTooLate(),
        BidBondCoversValidity(),
    ):
        rule_registry.register(rule, [ADDENDA_RULE_SET])


# ── Parties ─────────────────────────────────────────────────────────────────
# Reads the payload built by ``parties.validation_payload``:
# ``{"bidders": [{"id", "kind", "name", "contact_id"}]}``.

PARTIES_RULE_SET = "tendering_parties"


class BidderHasParty(_SealedRule):
    rule_id = "tendering_parties.bidder_has_party"
    name = "Bidder is linked to a party"
    description = "Every invited firm and every bid should be linked to a contact, so one firm is one identity."
    severity = Severity.WARNING

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        raw = _data(context).get("bidders") or []
        return [
            self._result(
                bool(b.get("contact_id")),
                f"{b.get('kind', 'bidder')}:{b.get('id', '')}",
                _text(
                    context,
                    "tendering_parties.bidder_has_party." + ("fail" if b.get("name") else "fail_unnamed"),
                    name=b.get("name"),
                ),
                _text(context, "tendering_parties.bidder_has_party.suggestion"),
            )
            for b in raw
            if isinstance(b, dict)
        ]


def register_tendering_parties_rules() -> None:
    """Register the party rules with the platform rule registry."""
    rule_registry.register(BidderHasParty(), [PARTIES_RULE_SET])


# ── Package contents: lines, budget, resource scope ─────────────────────────
# Reads the payload built by ``package_contents_payload``:
# ``{"item_count", "budget_computed", "budget_override",
#    "lines": [{"id", "ordinal", "split", "unsplittable", "budget_total"}]}``.

CONTENTS_RULE_SET = "tendering_contents"

#: Share by which a hand-entered budget may differ from the sum before it is flagged.
OVERRIDE_TOLERANCE = 0.25


def package_contents_payload(preview: Any) -> dict[str, Any]:
    """The rule payload of a :class:`PackagePreviewResponse`."""
    return {
        "item_count": preview.item_count,
        "budget_computed": float(preview.budget_computed),
        "budget_override": float(preview.budget_override) if preview.budget_override is not None else None,
        "scope_active": preview.scope_active,
        "lines": [
            {
                "id": line.id,
                "ordinal": line.ordinal,
                "split": line.split,
                "unsplittable": line.unsplittable,
                "budget_total": float(line.budget_total or 0),
            }
            for line in preview.lines
            if line.kind == "item"
        ],
    }


class PackageHasLines(_SealedRule):
    rule_id = "tendering_contents.has_lines"
    name = "Package has lines to price"
    description = "A package goes out with at least one line for the bidders to price."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        ok = int(_data(context).get("item_count") or 0) > 0
        return [
            self._result(
                ok,
                "package",
                _text(context, "tendering_contents.has_lines.fail"),
                _text(context, "tendering_contents.has_lines.suggestion"),
            )
        ]


class BudgetOverrideNearComputed(_SealedRule):
    rule_id = "tendering_contents.override_near_computed"
    name = "Entered budget is near the computed one"
    description = "A budget entered by hand that differs from the sum of the lines by more than 25% is flagged."
    severity = Severity.WARNING

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        data = _data(context)
        override = data.get("budget_override")
        computed = float(data.get("budget_computed") or 0)
        if override is None or computed <= 0:
            return []
        ok = abs(float(override) - computed) / computed <= OVERRIDE_TOLERANCE
        return [
            self._result(
                ok,
                "budget",
                _text(context, "tendering_contents.override_near_computed.fail"),
                _text(context, "tendering_contents.override_near_computed.suggestion"),
            )
        ]


class ScopeLeavesCostOnLine(_SealedRule):
    rule_id = "tendering_contents.scope_leaves_cost"
    name = "Every line keeps something to price"
    description = "A resource scope that takes every component of a line out leaves the bidder nothing to price."
    severity = Severity.WARNING

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        if not _data(context).get("scope_active"):
            return []
        return [
            self._result(
                not (line.get("split") and float(line.get("budget_total") or 0) <= 0),
                f"line:{line.get('id', '')}",
                _text(context, "tendering_contents.scope_leaves_cost.fail", line=line.get("ordinal") or line.get("id")),
                _text(context, "tendering_contents.scope_leaves_cost.suggestion"),
            )
            for line in _data(context).get("lines") or []
            if isinstance(line, dict) and line.get("split")
        ]


class ScopeCanSplitLine(_SealedRule):
    rule_id = "tendering_contents.scope_can_split"
    name = "Scoped lines have cost components"
    description = "A line without priced components cannot be split by cost kind and is budgeted in full."
    severity = Severity.WARNING

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        if not _data(context).get("scope_active"):
            return []
        return [
            self._result(
                False,
                f"line:{line.get('id', '')}",
                _text(context, "tendering_contents.scope_can_split.fail", line=line.get("ordinal") or line.get("id")),
                _text(context, "tendering_contents.scope_can_split.suggestion"),
            )
            for line in _data(context).get("lines") or []
            if isinstance(line, dict) and line.get("unsplittable")
        ]


def register_tendering_contents_rules() -> None:
    """Register the package-contents rules with the platform rule registry."""
    for rule in (PackageHasLines(), BudgetOverrideNearComputed(), ScopeLeavesCostOnLine(), ScopeCanSplitLine()):
        rule_registry.register(rule, [CONTENTS_RULE_SET])


# ── Award: terms, final offer, contract draft, bidder gate ──────────────────
# Reads the payload built by ``award_terms.AwardTermsService._payload``:
# ``{"rounds_count", "final_round_no", "final_round_approved", "used_round_no",
#    "revisions_count", "offer_total", "discount_percent", "expected_contract_sum",
#    "contract_sum", "contract_type", "line_totals", "gate": {"findings"},
#    "contract": {"total_value", "contract_type", "line_count", "lines_total"} | None}``.

AWARD_RULE_SET = "award"


def _dec(value: Any) -> Decimal:
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return Decimal("0")


def _findings(context: ValidationContext, rule_id: str) -> list[dict[str, Any]]:
    gate = _data(context).get("gate") or {}
    raw = gate.get("findings") if isinstance(gate, dict) else None
    return [f for f in raw or [] if isinstance(f, dict) and f.get("rule_id") == rule_id]


class _GateRule(_SealedRule):
    category = RuleCategory.COMPLIANCE

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        gate = _data(context).get("gate") or {}
        ref = f"subcontractor:{gate.get('subcontractor_id') or ''}"
        return [
            self._result(
                False,
                ref,
                _text(context, f"{self.rule_id}.fail", document=f.get("document_type") or f.get("code") or ""),
                _text(context, "award.gate.suggestion"),
            )
            for f in _findings(context, self.rule_id)
        ]


class AwardBidderBlocked(_GateRule):
    rule_id = "award.bidder_blocked"
    name = "Bidder is not blocked"
    description = "A firm the subcontractor directory blocks, or whose prequalification is rejected or suspended."


class AwardEvidenceExpired(_GateRule):
    rule_id = "award.evidence_expired"
    name = "Required certificate is valid"
    description = "A certificate the project's pack requires has expired or was revoked."


class AwardEvidenceMissing(_GateRule):
    rule_id = "award.evidence_missing"
    name = "Required certificate is on file"
    description = "A certificate the project's pack requires is not on file; payment will be held."
    severity = Severity.WARNING


class AwardContractSumMismatch(_SealedRule):
    rule_id = "award.contract_sum_mismatch"
    name = "Contract sum is the final offer minus discount"
    description = "The contract sum equals the final offer (lines sum, or lump sum) less the agreed discount."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        data = _data(context)
        expected = _dec(data.get("expected_contract_sum"))
        contract = data.get("contract")
        actual = _dec(contract.get("total_value")) if isinstance(contract, dict) else _dec(data.get("contract_sum"))
        return [
            self._result(
                actual == expected,
                f"contract:{contract.get('id')}" if isinstance(contract, dict) else "award",
                _text(context, "award.contract_sum_mismatch.fail", actual=actual, expected=expected),
                _text(context, "award.contract_sum_mismatch.suggestion"),
            )
        ]


class AwardLumpSumLinesReconcile(_SealedRule):
    rule_id = "award.lump_sum_lines_reconcile"
    name = "Lump-sum contract lines add up"
    description = "The lines of a lump-sum contract add up to the agreed lump sum."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        data = _data(context)
        contract = data.get("contract")
        if isinstance(contract, dict):
            if contract.get("contract_type") != "lump_sum" or not contract.get("line_count"):
                return []
            total, lines = _dec(contract.get("total_value")), _dec(contract.get("lines_total"))
            ref = f"contract:{contract.get('id')}"
        else:
            raw = data.get("line_totals") or []
            if data.get("contract_type") != "lump_sum" or not raw:
                return []
            total, lines = _dec(data.get("contract_sum")), sum((_dec(v) for v in raw), Decimal("0"))
            ref = "award"
        return [
            self._result(
                lines == total,
                ref,
                _text(context, "award.lump_sum_lines_reconcile.fail", lines=lines, total=total),
                _text(context, "award.lump_sum_lines_reconcile.suggestion"),
            )
        ]


class AwardNoFinalRevision(_SealedRule):
    rule_id = "award.no_final_revision"
    name = "A bid revision is marked final"
    description = "The bid was revised but no revision is marked final; the latest one is used."
    severity = Severity.WARNING

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        data = _data(context)
        if int(data.get("rounds_count") or 0) > 0 or int(data.get("revisions_count") or 0) == 0:
            return []
        return [
            self._result(
                False,
                f"bid:{data.get('bid_id', '')}",
                _text(context, "award.no_final_revision.fail"),
                _text(context, "award.no_final_revision.suggestion"),
            )
        ]


class AwardFinalOfferRequired(_SealedRule):
    rule_id = "award.final_offer_required"
    name = "Negotiated bid has a final offer"
    description = "A bid with negotiation rounds is awarded on the round marked final."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        data = _data(context)
        if int(data.get("rounds_count") or 0) == 0:
            return []
        return [
            self._result(
                data.get("final_round_no") is not None,
                f"bid:{data.get('bid_id', '')}",
                _text(context, "award.final_offer_required.fail"),
                _text(context, "award.final_offer_required.suggestion"),
            )
        ]


class AwardFinalOfferApproved(_SealedRule):
    rule_id = "award.final_offer_not_approved"
    name = "Final offer is approved"
    description = "The final offer of a negotiated bid is approved before the award."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        data = _data(context)
        if data.get("final_round_no") is None:
            return []
        return [
            self._result(
                bool(data.get("final_round_approved")),
                f"bid:{data.get('bid_id', '')}",
                _text(context, "award.final_offer_not_approved.fail"),
                _text(context, "award.final_offer_not_approved.suggestion"),
            )
        ]


def register_award_rules() -> None:
    """Register the award rules with the platform rule registry."""
    for rule in (
        AwardBidderBlocked(),
        AwardEvidenceExpired(),
        AwardEvidenceMissing(),
        AwardContractSumMismatch(),
        AwardLumpSumLinesReconcile(),
        AwardNoFinalRevision(),
        AwardFinalOfferRequired(),
        AwardFinalOfferApproved(),
    ):
        rule_registry.register(rule, [AWARD_RULE_SET])


# ── Exchange: the bill against its imported file, bidder responses ──────────
# Reads the payload built by ``award_exchange.validation_payload``:
# ``{"source": {...} | None, "changed", "differences": [...],
#    "invitations": [{"id", "company_name", "status", "decline_reason"}]}``.

EXCHANGE_RULE_SET = "tendering_exchange"


class BillChangedSinceImport(_SealedRule):
    rule_id = "tender.bill_changed_since_import"
    name = "Bill unchanged since the GAEB import"
    description = (
        "A bill imported from another party's file keeps its item numbers, units, quantities and texts; "
        "the award file (X86) is refused once they differ."
    )

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        data = _data(context)
        source = data.get("source")
        if not isinstance(source, dict):
            return []
        diffs = [d for d in data.get("differences") or [] if isinstance(d, dict)]
        first = ", ".join(f"{d.get('ordinal') or '?'} ({d.get('field')})" for d in diffs[:5])
        return [
            self._result(
                not diffs,
                f"source:{source.get('id', '')}",
                _text(
                    context,
                    "tender.bill_changed_since_import.fail",
                    file=source.get("file_name") or "",
                    count=len(diffs),
                    lines=first,
                ),
                _text(context, "tender.bill_changed_since_import.suggestion"),
            )
        ]


# ── Award: issuing company and rejection letters ────────────────────────────
# Reads the payload built by ``award_flow.award_validation_payload``:
# ``{"package_id", "active_entity_count", "issuing_entity_id", "awarded",
#    "losers_not_notified": [company names]}``.

ENTITY_AWARD_RULE_SET = "tendering_award"


class AwardMandantMissing(_SealedRule):
    rule_id = "award.mandant_missing"
    name = "Package names its company"
    description = (
        "In a group with more than one company, the package or its project names the company "
        "the contract and letters are issued in."
    )
    severity = Severity.WARNING

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        data = _data(context)
        ref = str(data.get("package_id") or "")
        if int(data.get("active_entity_count") or 0) < 2:
            return [self._result(True, ref, "", "")]
        locale = _locale(context)
        return [
            self._result(
                bool(data.get("issuing_entity_id")),
                ref,
                translate("award.mandant_missing.fail", locale),
                translate("award.mandant_missing.suggestion", locale),
            )
        ]


class DeclinedBidderHasReason(_SealedRule):
    rule_id = "tender.decline_has_reason"
    name = "A declined invitation says why"
    description = "A firm that declined to bid gave a reason the buyer can act on."
    severity = Severity.INFO

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        raw = _data(context).get("invitations") or []
        return [
            self._result(
                bool(str(row.get("decline_reason") or "").strip()),
                f"invitation:{row.get('id', '')}",
                _text(
                    context,
                    "tender.decline_has_reason." + ("fail" if row.get("company_name") else "fail_unnamed"),
                    company=row.get("company_name"),
                ),
                _text(context, "tender.decline_has_reason.suggestion"),
            )
            for row in raw
            if isinstance(row, dict) and row.get("status") == "declined"
        ]


def register_tendering_exchange_rules() -> None:
    """Register the exchange rules with the platform rule registry."""
    for rule in (BillChangedSinceImport(), DeclinedBidderHasReason()):
        rule_registry.register(rule, [EXCHANGE_RULE_SET])


class AwardLosersNotNotified(_SealedRule):
    rule_id = "award.losers_not_notified"
    name = "Unsuccessful bidders are told"
    description = "After the award every rejected bidder is sent a rejection letter."
    severity = Severity.WARNING

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        data = _data(context)
        ref = str(data.get("package_id") or "")
        pending = [str(n) for n in (data.get("losers_not_notified") or [])]
        if not data.get("awarded"):
            return [self._result(True, ref, "", "")]
        return [
            self._result(
                not pending,
                ref,
                translate("award.losers_not_notified.fail", _locale(context), n=len(pending)),
                translate("award.losers_not_notified.suggestion", _locale(context)),
            )
        ]


def register_tendering_award_rules() -> None:
    """Register the award rules with the platform rule registry."""
    for rule in (AwardMandantMissing(), AwardLosersNotNotified()):
        rule_registry.register(rule, [ENTITY_AWARD_RULE_SET])


# ── Procurement plan of a bill ──────────────────────────────────────────────
# Reads the plan built by ``procurement_plan.build_plan``.

PLAN_RULE_SET = "tendering_plan"


class PlanEveryTradePackaged(_SealedRule):
    rule_id = "tendering_plan.every_trade_packaged"
    name = "Every trade of the bill is in a package"
    description = "A trade with priced lines and no live package is bought by nobody."
    severity = Severity.WARNING

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        rows = [r for r in _data(context).get("sections") or [] if isinstance(r, dict)]
        if not rows:
            return []
        return [
            self._result(
                r.get("state") != "unpackaged",
                str(r.get("section_id") or ""),
                _text(
                    context,
                    "tendering_plan.every_trade_packaged.fail",
                    ordinal=r.get("ordinal") or "",
                    description=r.get("description") or "",
                ).strip(),
                _text(context, "tendering_plan.every_trade_packaged.suggestion"),
            )
            for r in rows
        ]


class PlanNoLineInTwoPackages(_SealedRule):
    rule_id = "tendering_plan.no_line_in_two_packages"
    name = "No line is tendered twice"
    description = "A line in two whole-line packages is bought twice unless one package is split by cost component."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        overlaps = _data(context).get("overlaps") or []
        return [
            self._result(
                not overlaps,
                "bill",
                _text(context, "tendering_plan.no_line_in_two_packages.fail", count=len(overlaps)),
                _text(context, "tendering_plan.no_line_in_two_packages.suggestion"),
            )
        ]


class PlanAwardWithinBudget(_SealedRule):
    rule_id = "tendering_plan.award_within_budget"
    name = "Awards stay within the budget of their lines"
    description = "An award more than 10% above the BOQ budget of the lines it covers is flagged."
    severity = Severity.WARNING

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        out: list[RuleResult] = []
        for pk in _data(context).get("packages") or []:
            pct = pk.get("delta_pct") if isinstance(pk, dict) else None
            if pct is None:
                continue
            out.append(
                self._result(
                    _dec(pct) <= Decimal("10"),
                    str(pk.get("package_id") or ""),
                    _text(context, "tendering_plan.award_within_budget.fail", name=pk.get("name"), pct=pct),
                    _text(context, "tendering_plan.award_within_budget.suggestion"),
                )
            )
        return out


# ── Preisspiegel of a package ───────────────────────────────────────────────
# Reads the mirror built by ``price_mirror.build_price_mirror``.

MIRROR_RULE_SET = "tendering_price_mirror"


class MirrorBidFullyPriced(_SealedRule):
    rule_id = "tendering_price_mirror.bid_fully_priced"
    name = "Every bid prices every line"
    description = "A bid with unpriced lines is cheaper on paper than it is; its total cannot be ranked."
    severity = Severity.WARNING

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        return [
            self._result(
                not b.get("missing"),
                str(b.get("bid_id") or ""),
                _text(
                    context,
                    "tendering_price_mirror.bid_fully_priced.fail",
                    company=b.get("company_name"),
                    count=b.get("missing"),
                ),
                _text(context, "tendering_price_mirror.bid_fully_priced.suggestion"),
            )
            for b in _data(context).get("bidders") or []
            if isinstance(b, dict) and b.get("comparable")
        ]


class MirrorNoOutlierPrices(_SealedRule):
    rule_id = "tendering_price_mirror.no_outlier_prices"
    name = "No price is far from the median"
    description = "A unit price 15% or more away from the median of its line is flagged for a check."
    severity = Severity.WARNING

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        return [
            self._result(
                not (b.get("high") or b.get("low")),
                str(b.get("bid_id") or ""),
                _text(
                    context,
                    "tendering_price_mirror.no_outlier_prices.fail",
                    company=b.get("company_name"),
                    high=int(b.get("high") or 0),
                    low=int(b.get("low") or 0),
                ),
                _text(context, "tendering_price_mirror.no_outlier_prices.suggestion"),
            )
            for b in _data(context).get("bidders") or []
            if isinstance(b, dict) and b.get("comparable")
        ]


def register_tendering_price_mirror_rules() -> None:
    """Register the price-mirror rules with the platform rule registry."""
    for rule in (MirrorBidFullyPriced(), MirrorNoOutlierPrices()):
        rule_registry.register(rule, [MIRROR_RULE_SET])


def register_tendering_plan_rules() -> None:
    """Register the procurement-plan rules with the platform rule registry."""
    for rule in (PlanEveryTradePackaged(), PlanNoLineInTwoPackages(), PlanAwardWithinBudget()):
        rule_registry.register(rule, [PLAN_RULE_SET])
