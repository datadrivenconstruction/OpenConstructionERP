# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠Business logic for the subcontractors module.

Highlights:
    - Pure helpers (`derive_cert_status`, `compute_expiry_alerts`,
      `next_payment_blocked`, `compute_rating`, `validate_tax_id`) -
      unit-tested independently so the cron / route layer can be wired
      separately.
    - `SubcontractorService` orchestrates the lifecycle workflows
      (prequalification, payment application, retention, rating, SOV).
"""

from __future__ import annotations

import logging
import re
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.events import event_bus, publish_after_commit
from app.core.i18n import get_locale
from app.core.validation.engine import ValidationReport, validation_engine
from app.core.validation.messages import translate
from app.modules.subcontractors import finance_bridge
from app.modules.subcontractors.models import (
    Certificate,
    LienWaiver,
    PaymentApplication,
    PaymentApplicationLine,
    PrequalificationApplication,
    RetentionLedger,
    SubcontractAgreement,
    SubcontractDocument,
    Subcontractor,
    SubcontractorContact,
    SubcontractorRating,
    WorkPackage,
)
from app.modules.subcontractors.progress_service import ProgressBillingMixin
from app.modules.subcontractors.repository import (
    AgreementRepository,
    CertificateRepository,
    LienWaiverRepository,
    PaymentApplicationLineRepository,
    PaymentApplicationRepository,
    PrequalificationRepository,
    PrimeContractReader,
    RatingRepository,
    RetentionLedgerRepository,
    SubcontractDocumentPolicyRepository,
    SubcontractDocumentRepository,
    SubcontractorContactRepository,
    SubcontractorRepository,
    WorkPackageRepository,
)
from app.modules.subcontractors.schemas import (
    AgreementCreate,
    AgreementResponse,
    AgreementUpdate,
    ApprovedLineAmount,
    CertificateCreate,
    CertificateUpdate,
    ComplianceDetail,
    CurrencyAmount,
    ExpiryAlert,
    PaymentApplicationCreate,
    PaymentApplicationLineQuantities,
    PaymentApplicationLineUpdate,
    PaymentApplicationUpdate,
    PaymentBlockResult,
    PrequalificationCreate,
    PrequalificationUpdate,
    RatingCreate,
    SOVRow,
    SOVSummaryResponse,
    SubcontractorContactCreate,
    SubcontractorContactUpdate,
    SubcontractorCreate,
    SubcontractorDashboard,
    SubcontractorUpdate,
    WorkPackageCreate,
    WorkPackageUpdate,
)
from app.modules.subcontractors.tax_id import validate_tax_id  # noqa: F401 - re-exported

logger = logging.getLogger(__name__)

# The certificates a subcontractor must hold before being paid when no national
# pack says otherwise. The GC claim rollup asks the project's pack first
# (``progress_billing.sub_payment_requirements``) and falls back to this, and
# says which of the two it used, so this default is never mistaken for a
# country's rule.
REQUIRED_CERT_TYPES_FOR_PAYMENT: tuple[str, ...] = ("insurance", "license")
EXPIRY_WINDOWS: tuple[int, ...] = (60, 30, 7)

# ── R5 PII safety ──────────────────────────────────────────────────────────
# Subcontractor contacts carry e-mail + phone - GDPR Art. 5(1)(c) requires
# logs strip them before interpolation. Mirror the v4.2.4 contacts pattern.

# Fields on SubcontractorUpdate that NO caller may set directly via PATCH -
# they are derived from internal events (rating roll-up).
_DERIVED_FIELDS_ON_SUB: frozenset[str] = frozenset({"rating_score"})


def _redact_email(email: str | None) -> str:
    if not email or "@" not in email:
        return "<redacted>"
    local, _, domain = email.partition("@")
    return f"{local[:1]}***@{domain}" if local else f"***@{domain}"


def _redact_phone(phone: str | None) -> str:
    if not phone:
        return "<redacted>"
    digits = re.sub(r"\D", "", phone)
    return f"***{digits[-2:]}" if len(digits) >= 2 else "<redacted>"


# ── Pure helpers ─────────────────────────────────────────────────────────


def derive_cert_status(
    valid_until: date | None,
    revoked: bool = False,
    *,
    today: date | None = None,
) -> str:
    """Derive certificate status from validity / revocation state.

    Returns one of: valid / expired / revoked.
    """
    if revoked:
        return "revoked"
    if valid_until is None:
        return "valid"
    ref = today or date.today()
    if valid_until < ref:
        return "expired"
    return "valid"


def compute_expiry_alerts(
    certificates: list[Certificate],
    today: date | None = None,
) -> list[ExpiryAlert]:
    """Return alerts at 60 / 30 / 7 days before each certificate expires.

    A certificate emits one alert per window it has just crossed
    (e.g. a cert that expires in 5 days fires both the 7-day and lower
    windows - we emit the smallest matching window).
    """
    ref = today or date.today()
    alerts: list[ExpiryAlert] = []
    for cert in certificates:
        if cert.revoked or cert.valid_until is None:
            continue
        delta = (cert.valid_until - ref).days
        if delta < 0:
            continue
        # Pick the smallest window the cert is inside of (most urgent).
        # `EXPIRY_WINDOWS` is sorted descending in declaration; iterate ascending
        # to find the tightest band.
        matched: int | None = None
        for window in sorted(EXPIRY_WINDOWS):
            if delta <= window:
                matched = window
                break
        if matched is None:
            continue
        alerts.append(
            ExpiryAlert(
                certificate_id=cert.id,
                subcontractor_id=cert.subcontractor_id,
                cert_type=cert.cert_type,
                valid_until=cert.valid_until,
                days_until_expiry=delta,
                window=matched,
            )
        )
    return alerts


@dataclass(frozen=True)
class ComplianceFinding:
    """One required document type that fails a compliance check, and when.

    Attributes:
        document_type: The certificate type the requirement names, e.g.
            ``insurance``.
        state: ``missing`` (nothing on file), ``expired`` (on file, lapsed) or
            ``revoked`` (on file, withdrawn by the issuer). Missing and expired
            are kept apart deliberately: they are different problems and they
            ask different things of whoever has to clear them.
        source: Where the fact was read - ``certificate`` for a row in the
            per-counterparty certificate register, ``subcontractor_record`` for
            the ``insurance_expiry_date`` column on the vendor row itself.
        lapsed_on: The day the most recent document of this type stopped being
            valid. ``None`` when nothing was ever on file, or when the document
            was revoked rather than allowed to expire.
    """

    document_type: str
    state: str
    source: str = "certificate"
    lapsed_on: date | None = None


#: ``metadata_.source`` of a certificate a bidder sent through its tender link.
BID_PORTAL_CERT_SOURCE = "bid_portal"


def counts_for_compliance(cert: Certificate) -> bool:
    """Whether a register row may answer a compliance gate.

    A certificate an outside firm sent itself through its bid link is its own claim
    until a person verified it, so it covers nothing before that.
    """
    meta = getattr(cert, "metadata_", None) or {}
    if meta.get("source") != BID_PORTAL_CERT_SOURCE:
        return True
    return bool((meta.get("review") or {}).get("verified_at"))


def _has_valid_certificate(
    certificates: Sequence[Certificate],
    cert_type: str,
    as_at: date,
) -> bool:
    """Whether at least one live certificate of `cert_type` covers `as_at`.

    A certificate with no ``valid_until`` is perpetual and always covers the
    date. A certificate expiring on the 30th still covers the 30th; the
    boundary is inclusive.
    """
    return any(
        c.cert_type == cert_type and (not c.revoked) and (c.valid_until is None or c.valid_until >= as_at)
        for c in certificates
    )


def evaluate_required_certificates(
    certificates: Sequence[Certificate],
    *,
    as_at: date,
    required_types: tuple[str, ...] = REQUIRED_CERT_TYPES_FOR_PAYMENT,
) -> list[ComplianceFinding]:
    """Check each required certificate type against the register on one date.

    A type passes when at least one certificate of that type is on file, is not
    revoked, and either never expires or is still valid on ``as_at``. The
    question is asked per type and not per row, which is what makes a renewal
    work: a lapsed certificate followed by a fresh one passes on the strength of
    the fresh one. Reading the newest row, or the maximum expiry across rows,
    gets that case wrong in opposite directions.

    A document that expires on the 30th is valid on the 30th and fails from the
    31st. The boundary is inclusive on purpose, and matches every other reader
    of ``Certificate.valid_until`` in this module.

    Only calendar dates are compared: ``Certificate.valid_until`` is a ``Date``
    column and ``as_at`` is a ``date``. A timestamp never enters this
    comparison, so no timezone can shift the boundary by a day for a reader in
    a distant offset. A caller holding a datetime reduces it to a date itself,
    which makes the choice of whose midnight applies theirs and explicit.

    Args:
        certificates: Every certificate on file for the counterparty. Rows of
            other types are ignored rather than rejected.
        as_at: The date the check is made as at. Passed in rather than read off
            the clock, so that a decision can be replayed and the boundary can
            be tested.
        required_types: The certificate types the counterparty must hold.

    Returns:
        One finding per failing type, in ``required_types`` order. Empty when
        every required type is covered.
    """
    held_by_type: dict[str, list[Certificate]] = {}
    for cert in certificates:
        if counts_for_compliance(cert):
            held_by_type.setdefault(cert.cert_type, []).append(cert)

    findings: list[ComplianceFinding] = []
    for cert_type in required_types:
        held = held_by_type.get(cert_type, [])
        if not held:
            findings.append(ComplianceFinding(document_type=cert_type, state="missing"))
            continue
        if _has_valid_certificate(held, cert_type, as_at):
            continue
        # Nothing valid on this date. Where the type has both a lapsed
        # certificate and a revoked one, report the lapse: it names an action
        # the counterparty can actually take, where a revocation does not.
        lapsed = [c.valid_until for c in held if not c.revoked and c.valid_until is not None]
        if lapsed:
            findings.append(
                ComplianceFinding(document_type=cert_type, state="expired", lapsed_on=max(lapsed)),
            )
        else:
            findings.append(ComplianceFinding(document_type=cert_type, state="revoked"))
    return findings


def next_payment_blocked(
    certificates: list[Certificate],
    today: date | None = None,
    *,
    required_types: tuple[str, ...] = REQUIRED_CERT_TYPES_FOR_PAYMENT,
) -> PaymentBlockResult:
    """Return (blocked, reasons) for the next payment based on certificates.

    A payment is blocked if any required cert type is expired, revoked, or
    missing. The expiry arithmetic lives in
    :func:`evaluate_required_certificates` so that this gate and the award gate
    cannot drift apart on the same column; the reason codes here are unchanged
    and remain the flat ``<code>:<cert_type>`` pair callers already read.
    """
    ref = today or date.today()
    reasons = [
        (
            f"missing_required_certificate:{finding.document_type}"
            if finding.state == "missing"
            else f"expired_or_revoked_certificate:{finding.document_type}"
        )
        for finding in evaluate_required_certificates(certificates, as_at=ref, required_types=required_types)
    ]
    return PaymentBlockResult(blocked=bool(reasons), reasons=reasons)


# Tax forms that never release a payment - they prove vendor tax status, not
# that the sub has waived lien rights for the amount being paid. Everything in
# the waiver enum other than these (the four conditional/unconditional ×
# partial/final lien-waiver types) counts toward the gate. Matching by the
# tax-form exclusion rather than an allow-list keeps this correct if new lien
# variants are added to ``_VALID_WAIVER_TYPES``.
_TAX_FORM_WAIVER_TYPES: frozenset[str] = frozenset({"w9", "w8"})
# Waivers that release lien rights for the whole subcontract, which is what a
# retention release is paying out.
_FINAL_WAIVER_TYPES: frozenset[str] = frozenset({"conditional_final", "unconditional_final"})
_NO_FINAL_WAIVER_NOTE = "Released without a final lien waiver on file."


def _is_payment_waiver(waiver_type: str) -> bool:
    """True when a waiver type counts toward releasing a payment.

    The stored enum is compound (e.g. ``unconditional_final``); tax forms
    (``w9`` / ``w8``) are excluded. Also tolerates the bare ``conditional`` /
    ``unconditional`` bases for forward-compatibility.
    """
    return waiver_type not in _TAX_FORM_WAIVER_TYPES and (waiver_type.startswith(("conditional", "unconditional")))


def lien_waiver_blocked(
    payment_net_amount: Decimal,
    waivers: list[LienWaiver],
    *,
    required: bool,
) -> PaymentBlockResult:
    """Return whether the next payment is blocked by a missing or short waiver.

    Only applies when the agreement requires waivers. The payment is released
    only if it carries at least one lien waiver (any conditional/unconditional
    partial/final type - not a W-9/W-8 tax form) whose covered amount is at
    least the payment's net amount.
    """
    if not required:
        return PaymentBlockResult(blocked=False, reasons=[])
    payment_waivers = [w for w in waivers if _is_payment_waiver(w.waiver_type)]
    if not payment_waivers:
        return PaymentBlockResult(blocked=True, reasons=["missing_waiver"])
    covered = max((w.amount for w in payment_waivers), default=Decimal("0"))
    if covered < payment_net_amount:
        return PaymentBlockResult(blocked=True, reasons=["waiver_amount_mismatch"])
    return PaymentBlockResult(blocked=False, reasons=[])


# Prequalification states that bar awarding live work (TOP-30 #20). A
# subcontractor explicitly rejected or suspended in prequalification - or
# administratively blocked - must not be moved onto a live subcontract or paid.
# ``pending`` (the default for a new vendor) and ``approved`` are allowed; the
# UI still nudges to finish prequalification while pending.
_AWARD_BARRED_PREQUAL_STATES: frozenset[str] = frozenset({"rejected", "suspended"})


def _expired_reason(finding: ComplianceFinding) -> str:
    """Render one lapsed document as a reason string naming it and its date.

    A finding drawn from the vendor row keeps a reason code of its own, so that
    whoever reads the refusal can tell "the register holds a lapsed policy"
    apart from "the register holds nothing and the vendor row says it lapsed".
    Those need different follow-up: the first is a renewal, the second is a
    document that was never filed.

    Args:
        finding: One lapsed document.

    Returns:
        The reason string, carrying the document type and the day it lapsed.
    """
    if finding.source == "subcontractor_record":
        return f"expired_insurance_on_record:{finding.lapsed_on}"
    return f"expired_required_certificate:{finding.document_type}:{finding.lapsed_on}"


def _apply_insurance_backstop(
    findings: list[ComplianceFinding],
    subcontractor: object,
    certificates: Sequence[Certificate],
    *,
    as_at: date,
) -> list[ComplianceFinding]:
    """Let the denormalised insurance date speak only where the register is silent.

    The certificate register is the authority on insurance: it is keyed to the
    counterparty, it is typed, and it holds a row per policy.
    ``Subcontractor.insurance_expiry_date`` is a single denormalised copy of the
    same fact on the vendor row, and copies go stale. So it is consulted only
    when the register holds no insurance row **at all** - not merely no valid
    one. Where the register holds any insurance row, live or lapsed or revoked,
    it has already answered, and a second answer drawn from the copy would put
    two states and two dates on one document, which is exactly the unreadable
    refusal that gets overridden at the counter.

    Where it does apply, the finding it produces **replaces** the ``missing``
    one rather than joining it. One document gets one verdict, and "there was a
    policy and it ran out on this date" is a better answer than "nothing on
    file". A null date on the vendor row means unknown, never expired.

    Args:
        findings: What the certificate register alone concluded.
        subcontractor: The vendor row carrying the denormalised date.
        certificates: Every certificate on file for this vendor.
        as_at: The date the eligibility is judged on.

    Returns:
        The findings, carrying at most one insurance entry either way.
    """
    expiry_on_record = getattr(subcontractor, "insurance_expiry_date", None)
    if expiry_on_record is None or expiry_on_record >= as_at:
        return findings
    if any(c.cert_type == "insurance" and counts_for_compliance(c) for c in certificates):
        return findings

    on_record = ComplianceFinding(
        document_type="insurance",
        state="expired",
        source="subcontractor_record",
        lapsed_on=expiry_on_record,
    )
    replaced = [on_record if f.document_type == "insurance" else f for f in findings]
    if on_record not in replaced:
        replaced.append(on_record)
    return replaced


def _with_insurance_status(
    verdict: PaymentBlockResult, certs: Sequence[Certificate], as_at: date | None
) -> PaymentBlockResult:
    """Attach the insurance register status so tender evaluators see it next to the award verdict."""
    from app.modules.subcontractors.insurance import (  # noqa: PLC0415
        certificate_payload,
        lapsed_mandatory_reasons,
        overall_status,
    )

    ref = as_at or date.today()
    payloads = [certificate_payload(c, ref) for c in certs]
    verdict.insurance_status = overall_status(payloads, blocked=bool(lapsed_mandatory_reasons(certs, ref)))
    return verdict


def subcontractor_award_block(
    subcontractor: object,
    *,
    certificates: Sequence[Certificate],
    as_at: date,
    required_types: tuple[str, ...] = REQUIRED_CERT_TYPES_FOR_PAYMENT,
) -> PaymentBlockResult:
    """Why, if at all, a subcontractor may not be awarded live work.

    Three things can stop an award, and all three are reported together rather
    than one at a time, so that clearing the first does not simply reveal the
    second:

    * ``subcontractor_blocked`` - the vendor is administratively blocked.
    * ``prequalification_<status>`` - prequalification is rejected or suspended.
    * an expired or revoked required document. Compliance documents carry
      expiry dates, and a register whose dates nothing acts on only records
      what should have been stopped. The reason names the document and, where
      it lapsed rather than being withdrawn, the day it lapsed.

    A required document that is **missing** is reported on ``details`` and does
    not block. Missing and expired are different facts and they get different
    answers: a vendor onboarded before their paperwork arrives is the ordinary
    case - prequalification ``pending`` is explicitly awardable - and a gate
    that stopped every new vendor would be switched off within a week, after
    which nothing would be gated at all. A document that was on file and
    lapsed is the opposite case: somebody had it, it ran out, and nothing
    noticed. The payment gate is stricter and still refuses on a missing
    document, which is the right place for that line: work can be awarded
    before the certificate arrives, but it cannot be paid.

    Two sources are read for the documents, and they are told apart in the
    verdict. The certificate register is the authority: it is keyed to the
    counterparty and typed. ``Subcontractor.insurance_expiry_date`` is a single
    denormalised date on the vendor row, read only where the register holds no
    insurance row at all, and then in place of the ``missing`` finding rather
    than alongside it - see :func:`_apply_insurance_backstop`. One document
    yields one verdict from one source, never two dates for the same lapse.

    Every comparison here is a calendar date against a calendar date. No
    timestamp is involved at any point, so no timezone can move the boundary by
    a day for a reader in a distant offset; a caller holding a datetime reduces
    it to a date itself and thereby chooses whose midnight applies.

    Args:
        subcontractor: The vendor row. Read through ``getattr`` so that the
            function stays usable against a stub in tests and against a
            partially loaded row.
        certificates: Every certificate on file for this vendor. Required, not
            defaulted: a default would let a caller keep the old blind
            behaviour by simply not passing it, which is the defect this
            function exists to close.
        as_at: The date the eligibility is judged on. Compliance has to hold at
            the moment the commitment is made, so callers recording a decision
            today pass today; a caller replaying a decision taken earlier passes
            that date. Required and explicit rather than an internal call to the
            clock, because a gate that reads the wall clock cannot be tested at
            its boundary and cannot be replayed.
        required_types: The certificate types the award needs. A caller that
            knows the project's national pack passes the pack's list; the
            default is the module's built-in one.

    Returns:
        The verdict. ``reasons`` carries only what actually blocks, so
        ``blocked`` stays equal to ``bool(reasons)`` as every existing caller
        assumes. ``details`` carries every finding, blocking or not, which is
        where a missing document is reported.
    """
    reasons: list[str] = []
    details: list[ComplianceDetail] = []

    if getattr(subcontractor, "is_blocked", False):
        reasons.append("subcontractor_blocked")
    prequal = getattr(subcontractor, "prequalification_status", "") or ""
    if prequal in _AWARD_BARRED_PREQUAL_STATES:
        reasons.append(f"prequalification_{prequal}")

    # Award requires exactly what payment requires. One constant, deliberately:
    # a second one holding the same tuple would be a divergence waiting to
    # happen. If the two sets ever genuinely differ, split the constant then.
    findings = evaluate_required_certificates(certificates, as_at=as_at, required_types=required_types)
    if "insurance" in required_types:
        findings = _apply_insurance_backstop(findings, subcontractor, certificates, as_at=as_at)

    for finding in findings:
        if finding.state == "revoked":
            reasons.append(f"revoked_required_certificate:{finding.document_type}")
        elif finding.state == "expired":
            reasons.append(_expired_reason(finding))
        details.append(
            ComplianceDetail(
                document_type=finding.document_type,
                state=finding.state,
                source=finding.source,
                lapsed_on=finding.lapsed_on,
            ),
        )

    return PaymentBlockResult(blocked=bool(reasons), reasons=reasons, details=details)


@dataclass
class Rating:
    """Weighted rating components and overall score (all 0–100)."""

    quality_score: Decimal = Decimal("0")
    hse_score: Decimal = Decimal("0")
    schedule_score: Decimal = Decimal("0")
    cost_score: Decimal = Decimal("0")
    overall_score: Decimal = Decimal("0")
    basis: dict[str, Any] = field(default_factory=dict)


# Default category weights - biased toward HSE for construction.
DEFAULT_RATING_WEIGHTS: dict[str, Decimal] = {
    "quality": Decimal("0.30"),
    "hse": Decimal("0.30"),
    "schedule": Decimal("0.20"),
    "cost": Decimal("0.20"),
}


def _clamp(value: Decimal) -> Decimal:
    """Clamp a score to [0, 100] with 2-dp rounding."""
    if value < 0:
        value = Decimal("0")
    if value > 100:
        value = Decimal("100")
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def compute_rating(
    events: dict[str, Any],
    *,
    weights: dict[str, Decimal] | None = None,
) -> Rating:
    """Compute a weighted subcontractor rating from event counts / inputs.

    Input shape (all optional, integers/decimals):
        - ncr_count: int (non-conformance reports)
        - hse_incidents: int
        - schedule_deviations_days: int (signed; positive = behind)
        - cost_variance_percent: Decimal (positive = over budget)
        - direct_scores: dict with optional explicit overrides per category

    Output:
        Rating with category sub-scores and overall (0–100, higher = better).
    """
    w = weights or DEFAULT_RATING_WEIGHTS

    raw_direct = events.get("direct_scores")
    direct: dict[str, Any] = raw_direct if isinstance(raw_direct, dict) else {}

    def _safe_int(value: Any) -> int:
        """Coerce free-form event input to int; non-numeric → 0 (never raises)."""
        if value is None or value == "":
            return 0
        try:
            return int(Decimal(str(value)))
        except (InvalidOperation, ValueError, TypeError):
            return 0

    def _safe_decimal(value: Any) -> Decimal:
        """Coerce free-form event input to Decimal; non-numeric → 0."""
        if value is None or value == "":
            return Decimal("0")
        try:
            return Decimal(str(value))
        except (InvalidOperation, ValueError, TypeError):
            return Decimal("0")

    def _from_count(count: int | None, *, penalty: int = 10, base: int = 100) -> Decimal:
        if count is None:
            return Decimal(str(base))
        return _clamp(Decimal(str(base)) - Decimal(str(penalty * max(0, count))))

    quality = (
        _safe_decimal(direct["quality"])
        if "quality" in direct
        else _from_count(_safe_int(events.get("ncr_count")), penalty=15)
    )
    hse = (
        _safe_decimal(direct["hse"])
        if "hse" in direct
        else _from_count(_safe_int(events.get("hse_incidents")), penalty=20)
    )

    if "schedule" in direct:
        schedule = _safe_decimal(direct["schedule"])
    else:
        deviation_days = _safe_int(events.get("schedule_deviations_days"))
        schedule = _clamp(Decimal("100") - Decimal(str(max(0, deviation_days))) * Decimal("2"))

    if "cost" in direct:
        cost = _safe_decimal(direct["cost"])
    else:
        cost_variance = _safe_decimal(events.get("cost_variance_percent"))
        # Penalise variance in either direction (over- and under-runs both hurt).
        cost = _clamp(Decimal("100") - abs(cost_variance) * Decimal("3"))

    quality = _clamp(quality)
    hse = _clamp(hse)
    schedule = _clamp(schedule)
    cost = _clamp(cost)

    overall = quality * w["quality"] + hse * w["hse"] + schedule * w["schedule"] + cost * w["cost"]

    return Rating(
        quality_score=quality,
        hse_score=hse,
        schedule_score=schedule,
        cost_score=cost,
        overall_score=_clamp(overall),
        basis={
            "ncr_count": events.get("ncr_count"),
            "hse_incidents": events.get("hse_incidents"),
            "schedule_deviations_days": events.get("schedule_deviations_days"),
            "cost_variance_percent": str(events.get("cost_variance_percent") or 0),
            "weights": {k: str(v) for k, v in w.items()},
        },
    )


# ── Tax-ID / VAT validator ──────────────────────────────────────────────
#
# The rules table, the format validator and the identity key live in
# ``app.modules.subcontractors.tax_id`` so the repository can compare rows
# on the identity key without importing this module. ``validate_tax_id`` is
# re-exported: the router and the tests import it from here.


# ── State-machine transitions ───────────────────────────────────────────


_PREQUAL_TRANSITIONS: dict[str, set[str]] = {
    "draft": {"submitted"},
    "submitted": {"under_review", "rejected"},
    "under_review": {"approved", "rejected"},
    "approved": set(),
    "rejected": set(),
}

_PAYMENT_TRANSITIONS: dict[str, set[str]] = {
    "submitted": {"foreman_approved", "rejected"},
    "foreman_approved": {"finance_approved", "rejected"},
    "finance_approved": {"paid", "rejected"},
    "paid": set(),
    "rejected": set(),
}

_AGREEMENT_TRANSITIONS: dict[str, set[str]] = {
    "draft": {"active", "terminated"},
    "active": {"completed", "terminated"},
    "completed": set(),
    "terminated": set(),
}

#: Rule set holding this module's agreement checks. Registered in
#: ``app.core.validation.rules.register_builtin_rules`` and passed explicitly by
#: :meth:`SubcontractorService._validate_agreement`. A rule registered with
#: ``rule_sets=None`` lands in the set named by its ``standard`` and never runs
#: unless a caller asks for that set by name, so the name is stated in one place
#: and its reachability is pinned by a test rather than by convention.
SUBCONTRACT_RULE_SET = "subcontract"


def _refused_subcontractor(exc: IntegrityError) -> HTTPException:
    """The answer for a subcontractor row the database refused.

    It names the constraint when it is one we know and is otherwise a plain
    conflict. It never blames ``tax_id``: no constraint makes it unique, so a
    tax number is never the reason. The one constraint a migrated install
    carries is the foreign key from ``contact_id`` to the contacts table; its
    name holds the column whether PostgreSQL chose it or the naming
    convention truncated it, so the column is what is matched.
    """
    orig = getattr(exc, "orig", None)
    cause = getattr(orig, "__cause__", None) or orig
    sqlstate = getattr(cause, "sqlstate", None) or getattr(orig, "pgcode", None)
    # asyncpg carries the name on the error itself, psycopg on its ``diag``.
    constraint = str(
        getattr(cause, "constraint_name", None) or getattr(getattr(cause, "diag", None), "constraint_name", None) or ""
    )
    if sqlstate == "23503" and "contact_id" in constraint:
        return HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="The linked contact does not exist.",
        )
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail="This subcontractor conflicts with an existing record.",
    )


def _assert_transition(
    from_status: str,
    to_status: str,
    table: dict[str, set[str]],
    label: str,
) -> None:
    if to_status not in table.get(from_status, set()):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid {label} transition: {from_status} -> {to_status}",
        )


def _approved_payable(
    payment: Any,
    agreement: Any,
    line_amounts: Iterable[tuple[Decimal, Decimal, Decimal]],
) -> tuple[Decimal, Decimal, Decimal]:
    """``(gross, retention, net)`` finance approves to pay on a pay application.

    The gross is the claimed gross less what was not approved on the lines,
    not the sum of the approved lines: a pay application entered by the GC
    need not break its whole gross into lines, and approving it approves that
    gross. A pay application with no lines is therefore approved at its gross.
    Retention is at the agreement's rate on the approved gross, rounded like
    the retention on the claim.

    ``line_amounts`` are ``(claimed, approved before, approved after)`` per line.
    """
    not_approved = sum((max(claimed - after, Decimal("0")) for claimed, _before, after in line_amounts), Decimal("0"))
    gross = max(Decimal(str(payment.gross_amount or 0)) - not_approved, Decimal("0"))
    rate = Decimal(str(getattr(agreement, "retention_percent", 0) or 0))
    retention = (gross * rate / Decimal("100")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return gross, retention, gross - retention


# ── Service ─────────────────────────────────────────────────────────────


class SubcontractorService(ProgressBillingMixin):
    """Orchestrates the subcontractor lifecycle."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.subs = SubcontractorRepository(session)
        self.contacts = SubcontractorContactRepository(session)
        self.prequal = PrequalificationRepository(session)
        self.certs = CertificateRepository(session)
        self.agreements = AgreementRepository(session)
        self.work_packages = WorkPackageRepository(session)
        self.payments = PaymentApplicationRepository(session)
        self.payment_lines = PaymentApplicationLineRepository(session)
        self.retention = RetentionLedgerRepository(session)
        self.ratings = RatingRepository(session)
        self.lien_waivers = LienWaiverRepository(session)
        self.agreement_documents = SubcontractDocumentRepository(session)
        self.document_policy_repo = SubcontractDocumentPolicyRepository(session)

    # ── Subcontractor CRUD ─────────────────────────────────────────────

    async def create_subcontractor(
        self,
        data: SubcontractorCreate,
        user_id: str | None = None,
    ) -> Subcontractor:
        # Read-then-write duplicate guard on (country, tax_id). This read
        # is the whole uniqueness rule: no install has a unique index on
        # tax_id (see SubcontractorRepository.find_by_tax_id), it compares
        # active rows only, and two concurrent POSTs can both pass it.
        # Stub repositories in unit tests don't implement the method.
        find_by_tax_id = getattr(self.subs, "find_by_tax_id", None)
        if data.tax_id and find_by_tax_id is not None:
            existing = await find_by_tax_id(
                data.tax_id,
                country=data.country,
            )
            if existing is not None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(f"A subcontractor with this tax_id already exists for country {data.country or '?'}."),
                )
        entity = Subcontractor(
            contact_id=data.contact_id,
            legal_name=data.legal_name,
            trade_name=data.trade_name,
            party_kind=data.party_kind,
            tax_id=data.tax_id,
            trade_categories=data.trade_categories,
            prequalification_status=data.prequalification_status,
            country=data.country,
            address=data.address,
            website=data.website,
            notes=data.notes,
            created_by=user_id,
        )
        try:
            await self.subs.create(entity)
        except IntegrityError as exc:
            # Some other constraint refused the row. It is not a tax_id race:
            # nothing in the database makes tax_id unique, so two concurrent
            # POSTs with the same number both land.
            await self.session.rollback()
            raise _refused_subcontractor(exc) from None
        event_bus.publish_detached(
            "subcontractors.subcontractor.created",
            {"subcontractor_id": str(entity.id), "legal_name": entity.legal_name},
            source_module="subcontractors",
        )
        logger.info(
            "subcontractor.created id=%s name=%s by=%s",
            entity.id,
            entity.legal_name,
            user_id or "<anon>",
        )
        return entity

    async def get_subcontractor(self, sub_id: uuid.UUID) -> Subcontractor:
        entity = await self.subs.get_by_id(sub_id)
        if entity is None:
            raise HTTPException(status_code=404, detail="Subcontractor not found")
        return entity

    async def update_subcontractor(
        self,
        sub_id: uuid.UUID,
        data: SubcontractorUpdate,
    ) -> Subcontractor:
        current = await self.get_subcontractor(sub_id)
        fields = data.model_dump(exclude_unset=True)
        # Defence-in-depth: even if a future schema regression re-introduces
        # ``rating_score`` on the update payload, the service must never
        # accept it through this gate.
        for derived in _DERIVED_FIELDS_ON_SUB:
            if derived in fields:
                fields.pop(derived, None)
                logger.warning(
                    "Refusing PATCH to derived field %s on sub=%s",
                    derived,
                    sub_id,
                )
        # The same identity check as on create, so a PATCH cannot re-type
        # another firm's number in a spelling the column does not hold yet.
        # The row being edited may of course keep or re-spell its own number.
        find_by_tax_id = getattr(self.subs, "find_by_tax_id", None)
        if fields.get("tax_id") and find_by_tax_id is not None:
            country = fields.get("country", current.country)
            existing = await find_by_tax_id(fields["tax_id"], country=country)
            if existing is not None and existing.id != sub_id:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(f"A subcontractor with this tax_id already exists for country {country or '?'}."),
                )
        if fields:
            await self.subs.update_fields(sub_id, **fields)
        entity = await self.get_subcontractor(sub_id)
        return entity

    async def delete_subcontractor(self, sub_id: uuid.UUID) -> None:
        """Delete a subcontractor. Refused once they hold any agreement.

        The delete cascades, so removing a firm that is on a job takes its
        subcontract agreements with it, and with them the payment applications,
        retention ledger and ratings hanging off those agreements. That is the
        commercial history of work someone actually did. A firm you no longer
        use is marked as such through its prequalification status; deleting is
        only for a record created in error, before any agreement exists.
        """
        await self.get_subcontractor(sub_id)

        agreements = await self.agreements.list_for_subcontractor(sub_id)
        if agreements:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"This subcontractor holds {len(agreements)} agreement(s) and cannot "
                    "be deleted, because the payment applications, retention and ratings "
                    "behind them would go too. Update the prequalification status instead."
                ),
            )

        await self.subs.delete(sub_id)
        logger.info("Subcontractor deleted: %s", sub_id)

    # ── Contact CRUD ─────────────────────────────────────────────────────

    async def create_contact(
        self,
        data: SubcontractorContactCreate,
        tenant_id: str | None = None,
    ) -> SubcontractorContact:
        entity = SubcontractorContact(
            subcontractor_id=data.subcontractor_id,
            name=data.name,
            role=data.role,
            email=data.email,
            phone=data.phone,
            primary=data.primary,
        )
        await self.contacts.create(entity)
        await self._link_contact_person(entity, tenant_id)
        # PII-safe log line - never interpolate raw e-mail / phone.
        logger.info(
            "subcontractor_contact.created id=%s sub=%s role=%s email=%s phone=%s",
            entity.id,
            data.subcontractor_id,
            data.role or "<none>",
            _redact_email(data.email),
            _redact_phone(data.phone),
        )
        return entity

    async def update_contact(
        self,
        contact_id: uuid.UUID,
        data: SubcontractorContactUpdate,
        tenant_id: str | None = None,
    ) -> SubcontractorContact:
        entity = await self.contacts.get_by_id(contact_id)
        if entity is None:
            raise HTTPException(status_code=404, detail="Contact not found")
        fields = data.model_dump(exclude_unset=True)
        if fields:
            await self.contacts.update_fields(contact_id, **fields)
            await self.session.refresh(entity)
            if "email" in fields:
                entity.contact_id = None
            if "email" in fields or entity.contact_id is None:
                await self._link_contact_person(entity, tenant_id)
            # Log only field *names* - values may carry new PII the
            # operator should not see in centralised log storage.
            logger.info(
                "subcontractor_contact.updated id=%s changed=%s",
                contact_id,
                sorted(fields.keys()),
            )
        return entity

    async def _link_contact_person(self, entity: SubcontractorContact, tenant_id: str | None) -> None:
        """Point ``entity.contact_id`` at the directory contact with its email, in the caller's tenant.

        No email leaves the row unlinked. A bridge failure never blocks the save.
        """
        if not (entity.email or "").strip():
            entity.contact_id = None
            return
        from app.modules.contacts import bridge  # noqa: PLC0415

        try:
            async with self.session.begin_nested():
                contact = await bridge.ensure_contact_for_subcontractor_person(
                    self.session,
                    name=entity.name,
                    email=entity.email,
                    phone=entity.phone,
                    tenant_id=tenant_id,
                )
                entity.contact_id = contact.id if contact is not None else None
        except Exception:  # noqa: BLE001
            logger.exception("Contacts bridge failed for subcontractor contact %s; left unlinked", entity.id)
        await self.session.flush()

    async def delete_contact(self, contact_id: uuid.UUID) -> None:
        await self.contacts.delete(contact_id)

    # ── Prequalification workflow ───────────────────────────────────────

    async def create_prequalification(
        self,
        data: PrequalificationCreate,
        user_id: str | None = None,
    ) -> PrequalificationApplication:
        # Ensure parent subcontractor exists.
        await self.get_subcontractor(data.subcontractor_id)
        entity = PrequalificationApplication(
            subcontractor_id=data.subcontractor_id,
            status=data.status,
            answers=data.answers,
            created_by=user_id,
        )
        await self.prequal.create(entity)
        return entity

    async def update_prequalification(
        self,
        prequal_id: uuid.UUID,
        data: PrequalificationUpdate,
    ) -> PrequalificationApplication:
        entity = await self.prequal.get_by_id(prequal_id)
        if entity is None:
            raise HTTPException(
                status_code=404, detail=translate("errors.prequalification_not_found", locale=get_locale())
            )
        fields = data.model_dump(exclude_unset=True)
        # Status transitions go through dedicated methods.
        fields.pop("status", None)
        # Merge a partial answers patch into the existing JSON column rather than
        # replacing it wholesale, so updating one answer keeps the rest of the
        # questionnaire intact.
        if isinstance(fields.get("answers"), dict):
            fields["answers"] = {**(getattr(entity, "answers", None) or {}), **fields["answers"]}
        if fields:
            await self.prequal.update_fields(prequal_id, **fields)
            await self.session.refresh(entity)
        return entity

    async def submit_prequalification(
        self,
        prequal_id: uuid.UUID,
    ) -> PrequalificationApplication:
        entity = await self.prequal.get_by_id(prequal_id)
        if entity is None:
            raise HTTPException(
                status_code=404, detail=translate("errors.prequalification_not_found", locale=get_locale())
            )
        _assert_transition(entity.status, "submitted", _PREQUAL_TRANSITIONS, "prequalification")
        await self.prequal.update_fields(
            prequal_id,
            status="submitted",
            submitted_at=datetime.now(UTC),
        )
        await self.session.refresh(entity)
        event_bus.publish_detached(
            "subcontractors.prequalification.submitted",
            {"prequalification_id": str(entity.id), "subcontractor_id": str(entity.subcontractor_id)},
            source_module="subcontractors",
        )
        return entity

    async def approve_prequalification(
        self,
        prequal_id: uuid.UUID,
        reviewer_id: str,
        notes: str | None = None,
    ) -> PrequalificationApplication:
        entity = await self.prequal.get_by_id(prequal_id)
        if entity is None:
            raise HTTPException(
                status_code=404, detail=translate("errors.prequalification_not_found", locale=get_locale())
            )
        # Snapshot scalars up front and track the FSM status in a local rather
        # than mutating ``entity`` directly, so the transition below is driven
        # by the status this call started from without reloading the row
        # (MissingGreenlet), and every status change goes through
        # ``update_fields``.
        current_status = entity.status
        subcontractor_id = entity.subcontractor_id
        if current_status == "submitted":
            # Auto-move through `under_review` so the state machine stays linear.
            await self.prequal.update_fields(prequal_id, status="under_review")
            current_status = "under_review"
        _assert_transition(current_status, "approved", _PREQUAL_TRANSITIONS, "prequalification")
        prior_status = current_status
        await self.prequal.update_fields(
            prequal_id,
            status="approved",
            reviewer_id=reviewer_id,
            decision_at=datetime.now(UTC),
            decision_notes=notes,
        )
        # Cascade: parent subcontractor is now approved.
        await self.subs.update_fields(
            subcontractor_id,
            prequalification_status="approved",
        )
        await self.session.refresh(entity)

        # Epic H - universal audit trail.
        from app.core.audit_log import log_activity as _log_activity

        await _log_activity(
            self.session,
            actor_id=reviewer_id,
            entity_type="subcontractor_prequalification",
            entity_id=str(prequal_id),
            action="status_changed",
            from_status=prior_status,
            to_status="approved",
            reason=notes,
            module="subcontractors",
            parent_entity_type="subcontractor",
            parent_entity_id=str(subcontractor_id),
            before_state={"status": prior_status},
            after_state={"status": "approved"},
        )

        event_bus.publish_detached(
            "subcontractors.prequalification.approved",
            {"prequalification_id": str(prequal_id), "subcontractor_id": str(subcontractor_id)},
            source_module="subcontractors",
        )
        return entity

    async def reject_prequalification(
        self,
        prequal_id: uuid.UUID,
        reviewer_id: str,
        notes: str | None = None,
    ) -> PrequalificationApplication:
        entity = await self.prequal.get_by_id(prequal_id)
        if entity is None:
            raise HTTPException(
                status_code=404, detail=translate("errors.prequalification_not_found", locale=get_locale())
            )
        _assert_transition(entity.status, "rejected", _PREQUAL_TRANSITIONS, "prequalification")
        prior_status = entity.status
        # Snapshot needed scalars before update_fields() expires the ORM instance,
        # otherwise reading them later emits a sync lazy-load SELECT (MissingGreenlet on asyncpg).
        subcontractor_id = entity.subcontractor_id
        await self.prequal.update_fields(
            prequal_id,
            status="rejected",
            reviewer_id=reviewer_id,
            decision_at=datetime.now(UTC),
            decision_notes=notes,
        )
        await self.subs.update_fields(
            subcontractor_id,
            prequalification_status="rejected",
        )
        await self.session.refresh(entity)

        # Epic H - universal audit trail.
        from app.core.audit_log import log_activity as _log_activity

        await _log_activity(
            self.session,
            actor_id=reviewer_id,
            entity_type="subcontractor_prequalification",
            entity_id=str(prequal_id),
            action="status_changed",
            from_status=prior_status,
            to_status="rejected",
            reason=notes,
            module="subcontractors",
            parent_entity_type="subcontractor",
            parent_entity_id=str(subcontractor_id),
            before_state={"status": prior_status},
            after_state={"status": "rejected"},
        )

        return entity

    # ── Certificate management ──────────────────────────────────────────

    async def record_certificate(
        self,
        data: CertificateCreate,
        *,
        today: date | None = None,
    ) -> Certificate:
        await self.get_subcontractor(data.subcontractor_id)
        status_value = derive_cert_status(data.valid_until, revoked=False, today=today)
        entity = Certificate(
            subcontractor_id=data.subcontractor_id,
            cert_type=data.cert_type,
            issued_by=data.issued_by,
            issue_date=data.issue_date,
            valid_until=data.valid_until,
            document_url=data.document_url,
            status=status_value,
            revoked=False,
            notes=data.notes,
            is_mandatory=data.is_mandatory,
            policy_number=data.policy_number,
            coverage_amount=data.coverage_amount,
            coverage_currency=data.coverage_currency,
        )
        await self.certs.create(entity)
        return entity

    async def update_certificate(
        self,
        certificate_id: uuid.UUID,
        data: CertificateUpdate,
        *,
        today: date | None = None,
    ) -> Certificate:
        entity = await self.certs.get_by_id(certificate_id)
        if entity is None:
            raise HTTPException(status_code=404, detail="Certificate not found")
        fields = data.model_dump(exclude_unset=True)
        if fields:
            # Recompute status from new valid_until / revoked
            new_valid = fields.get("valid_until", entity.valid_until)
            new_revoked = fields.get("revoked", entity.revoked)
            fields["status"] = derive_cert_status(new_valid, new_revoked, today=today)
            # A verification vouches for one document and one expiry; changing either needs a new review.
            changed = any(
                k in fields and fields[k] != getattr(entity, k) for k in ("document_url", "valid_until", "cert_type")
            )
            if changed and (entity.metadata_ or {}).get("review"):
                fields["metadata_"] = {k: v for k, v in entity.metadata_.items() if k != "review"}
            await self.certs.update_fields(certificate_id, **fields)
            await self.session.refresh(entity)
        return entity

    async def verify_certificate(
        self, certificate_id: uuid.UUID, user_id: str, *, today: date | None = None
    ) -> Certificate:
        """Mark a certificate as checked by a person; refuses a lapsed or revoked one."""
        entity = await self.certs.get_by_id(certificate_id)
        if entity is None:
            raise HTTPException(status_code=404, detail="Certificate not found")
        if derive_cert_status(entity.valid_until, entity.revoked, today=today) != "valid":
            raise HTTPException(status_code=409, detail="An expired or revoked certificate cannot be verified")
        meta = dict(entity.metadata_ or {})
        meta["review"] = {"verified_at": datetime.now(UTC).isoformat(), "verified_by": user_id}
        entity.metadata_ = meta
        await self.session.flush()
        return entity

    async def unverify_certificate(self, certificate_id: uuid.UUID) -> Certificate:
        entity = await self.certs.get_by_id(certificate_id)
        if entity is None:
            raise HTTPException(status_code=404, detail="Certificate not found")
        entity.metadata_ = {k: v for k, v in (entity.metadata_ or {}).items() if k != "review"}
        await self.session.flush()
        return entity

    async def record_certificate_from_bid_file(
        self, subcontractor_id: uuid.UUID, package: Any, bid_file: Any, valid_until: date | None
    ) -> Certificate:
        """Register an insurance certificate a bidder sent through its link, awaiting review.

        One row per firm and package: a re-upload replaces the file and expiry of that row,
        and a changed file or expiry drops an earlier verification.
        """
        meta = {
            "source": BID_PORTAL_CERT_SOURCE,
            "package_id": str(package.id),
            "recipient_id": str(bid_file.recipient_id),
            "bid_file_id": str(bid_file.id),
            "sha256": bid_file.sha256,
        }
        for entity in await self.certs.list_by_subcontractor(subcontractor_id):
            old = entity.metadata_ or {}
            if old.get("source") != BID_PORTAL_CERT_SOURCE or old.get("package_id") != meta["package_id"]:
                continue
            if old.get("recipient_id") != meta["recipient_id"] or entity.cert_type != "insurance":
                continue
            same = old.get("sha256") == bid_file.sha256 and entity.valid_until == valid_until
            review = old.get("review") if same else None
            entity.metadata_ = {**meta, "review": review} if review else meta
            entity.valid_until = valid_until
            entity.status = derive_cert_status(valid_until, entity.revoked)
            await self.session.flush()
            return entity
        entity = Certificate(
            subcontractor_id=subcontractor_id,
            cert_type="insurance",
            valid_until=valid_until,
            status=derive_cert_status(valid_until, revoked=False),
            revoked=False,
            notes=f"{bid_file.company_name}: {package.name}"[:2000],
            metadata_=meta,
        )
        await self.certs.create(entity)
        return entity

    async def record_certificate_from_document(
        self, agreement: SubcontractAgreement, document: SubcontractDocument
    ) -> Certificate:
        """Register an uploaded insurance document on the subcontractor, awaiting review."""
        entity = Certificate(
            subcontractor_id=agreement.subcontractor_id,
            cert_type="insurance",
            issue_date=document.signed_date,
            valid_until=document.valid_until,
            document_url=document.document_url,
            status=derive_cert_status(document.valid_until, revoked=False),
            revoked=False,
            notes=document.notes,
            metadata_={"agreement_id": str(agreement.id), "source_document_id": str(document.id)},
        )
        await self.certs.create(entity)
        return entity

    async def delete_certificate(self, certificate_id: uuid.UUID) -> None:
        await self.certs.delete(certificate_id)

    async def list_expiring_certificates(
        self,
        days: int = 60,
        *,
        today: date | None = None,
    ) -> list[ExpiryAlert]:
        ref = today or date.today()
        # Pull anything ending within `days` (inclusive of already-expired
        # so we still surface them for cleanup actions, but `compute_expiry_alerts`
        # only emits alerts for upcoming windows).
        upper = ref + timedelta(days=days)
        candidate = await self.certs.list_expiring_within(days=days, today=ref)
        # Filter once more: keep only those not yet expired.
        future = [c for c in candidate if c.valid_until and c.valid_until >= ref and c.valid_until <= upper]
        return compute_expiry_alerts(future, today=ref)

    # ── Agreements ──────────────────────────────────────────────────────

    async def create_agreement(
        self,
        data: AgreementCreate,
        user_id: str | None = None,
    ) -> SubcontractAgreement:
        await self.get_subcontractor(data.subcontractor_id)
        if data.prime_contract_id is not None:
            await self._assert_prime_contract(data.prime_contract_id, data.project_id)
        if data.contract_id is not None:
            await self._assert_subcontract_contract(data.contract_id, data.project_id)
        if data.budget_line_id is not None:
            await self._assert_budget_line(data.budget_line_id, data.project_id)
        retention_percent, release_event, defaults_stamp = await self._agreement_retention_terms(data)
        entity = SubcontractAgreement(
            subcontractor_id=data.subcontractor_id,
            project_id=data.project_id,
            title=data.title,
            total_value=data.total_value,
            currency=data.currency,
            start_date=data.start_date,
            end_date=data.end_date,
            retention_percent=retention_percent,
            retention_release_event=release_event,
            requires_lien_waiver=data.requires_lien_waiver,
            prime_contract_id=data.prime_contract_id,
            contract_id=data.contract_id,
            budget_line_id=data.budget_line_id,
            notes=data.notes,
            metadata_={"country_defaults": defaults_stamp} if defaults_stamp else {},
            # Born unsigned. Set explicitly rather than leaning on the column
            # default so the state machine has a deterministic origin
            # regardless of the persistence layer's flush-time defaulting.
            status="draft",
            created_by=user_id,
        )
        await self.agreements.create(entity)
        return entity

    async def _agreement_retention_terms(
        self, data: AgreementCreate
    ) -> tuple[Decimal, str | None, dict[str, Any] | None]:
        """Retention rate and release event for a new agreement, with the defaults stamp.

        A subcontract under a prime contract in a country starts from the same
        usual retention the prime contract there starts from, and records it
        the same way. A figure the author sent always wins and stamps nothing.
        A country with no row keeps the platform's historical rate, stamped as
        a fallback rather than passed off as that country's figure.

        An agreement has no retention ceiling: every payment application holds
        ``gross x rate``. Where the country's usual rate runs above its usual
        cap (FIDIC in the Gulf: ten percent until five percent is held), the
        agreement starts from the cap instead, so it never holds past the
        limit (see ``subcontract_retention_default``), and the stamp names
        the cap as the figure it came from.
        """
        if data.retention_percent is not None:
            return data.retention_percent, data.retention_release_event, None
        from app.modules.contracts.country_defaults import (  # noqa: PLC0415
            PLATFORM_FALLBACK,
            apply_contract_defaults,
            contract_works,
            normalise_country,
            resolve_contract_defaults,
            subcontract_retention_default,
            subdivision_from_address,
        )
        from app.modules.projects.models import Project  # noqa: PLC0415

        project = await self.session.get(Project, data.project_id)
        country = normalise_country(getattr(project, "country_code", None)) or None
        # A state ceiling on retention reaches every tier of the chain, so the
        # agreement reads the project's state the same way the contract does.
        # A subcontract is never a public contract, whoever the project's client
        # is, so it starts from private-works law where the country has one.
        defaults = resolve_contract_defaults(
            country,
            getattr(project, "subdivision_code", None),
            ceiling_subdivision=subdivision_from_address(country, getattr(project, "address", None)),
            works=contract_works(getattr(project, "works", None), "subcontractor"),
        )
        _values, stamp = apply_contract_defaults({}, defaults, country_code=country)
        if (defaults or {}).get("works"):
            stamp["works"] = defaults["works"]
        # An agreement states a rate and one release event; the ceiling, the
        # split and the payment period belong to the contract it sits under.
        rate, from_field = subcontract_retention_default(defaults)
        stamp["applied"] = {"retention_percent": rate} if rate is not None else {}
        source = (stamp.get("sources") or {}).get(from_field) if from_field else None
        stamp["sources"] = {"retention_percent": source} if source else {}
        if from_field == "retention_cap_percent":
            # Said out loud: the rate is the country's ceiling, not its usual rate.
            stamp["retention_percent_from"] = from_field
        if rate is None:
            stamp["fallback"] = ["retention_percent"]
            rate = PLATFORM_FALLBACK["retention_percent"]
        release_event = data.retention_release_event
        split = ((defaults or {}).get("values") or {}).get("retention_release_split")
        if release_event is None and split:
            release_event = split[0]["event"]
            stamp["applied"]["retention_release_event"] = release_event
        return Decimal(str(rate)), release_event, stamp

    async def update_agreement(
        self,
        agreement_id: uuid.UUID,
        data: AgreementUpdate,
    ) -> SubcontractAgreement:
        entity = await self.agreements.get_by_id(agreement_id)
        if entity is None:
            raise HTTPException(status_code=404, detail=translate("errors.agreement_not_found", locale=get_locale()))
        fields = data.model_dump(exclude_unset=True)
        activating = False
        if "status" in fields and fields["status"] is not None:
            _assert_transition(
                entity.status,
                fields["status"],
                _AGREEMENT_TRANSITIONS,
                "agreement",
            )
            # Prequalification gate (TOP-30 #20): a draft can be drawn up while
            # a sub is still being vetted, but it cannot go live for a blocked
            # or rejected/suspended vendor.
            if fields["status"] == "active" and entity.status != "active":
                await self._assert_subcontractor_awardable(entity.subcontractor_id)
                await self.enforce_required_documents(entity, operation="activate")
                activating = True
        if fields.get("prime_contract_id") is not None:
            await self._assert_prime_contract(fields["prime_contract_id"], entity.project_id)
        linking = fields.get("contract_id") is not None and fields["contract_id"] != entity.contract_id
        if linking:
            await self._assert_subcontract_contract(fields["contract_id"], entity.project_id)
        if fields.get("budget_line_id") is not None:
            await self._assert_budget_line(fields["budget_line_id"], entity.project_id)
        if fields:
            await self.agreements.update_fields(agreement_id, **fields)
            await self.session.refresh(entity)
        if activating:
            # Guarded on the transition, not on the resulting state, so that
            # re-patching an agreement that is already active does not re-run
            # the checks and re-log the same findings on every edit.
            await self._report_agreement_validation(entity)
        if activating or linking:
            # Signing is the moment the spend is agreed, and linking a contract
            # makes the pair one subcontract, so both move the budget. Finance
            # works the commitment out from the records, once per subcontract.
            from app.modules.finance.service import FinanceService  # noqa: PLC0415

            await FinanceService(self.session).sync_project_budget(entity.project_id)
        return entity

    # ── Agreement validation ────────────────────────────────────────────

    async def _agreement_validation_payload(
        self,
        agreement: SubcontractAgreement,
    ) -> dict[str, object]:
        """Flatten an agreement, its work packages and its subcontractor.

        Rules never touch the ORM, so everything they read is copied out here.
        Money stays as it is stored and dates are rendered ISO; the rules parse
        both themselves and report an unparseable value rather than coercing it.

        ``as_of`` is the clock the date-relative rules use. It is supplied as
        data so a test can pin it; no rule in this module calls ``today()``.
        """
        packages: list[Any] = []
        lister = getattr(self.work_packages, "list_for_agreement", None)
        if lister is not None:
            packages = list(await lister(agreement.id))

        insurance_expiry: object | None = None
        try:
            subcontractor = await self.subs.get_by_id(agreement.subcontractor_id)
        except Exception:  # pragma: no cover - stub repositories in unit tests
            subcontractor = None
        if subcontractor is not None:
            insurance_expiry = getattr(subcontractor, "insurance_expiry_date", None)

        def _iso(value: object | None) -> str | None:
            return value.isoformat() if isinstance(value, date) else (str(value) if value else None)

        return {
            "id": str(agreement.id),
            "title": agreement.title,
            "status": agreement.status,
            "currency": agreement.currency or "",
            "total_value": str(agreement.total_value if agreement.total_value is not None else "0"),
            "retention_percent": str(agreement.retention_percent if agreement.retention_percent is not None else "0"),
            "start_date": _iso(agreement.start_date),
            "end_date": _iso(agreement.end_date),
            "insurance_expiry_date": _iso(insurance_expiry),
            "as_of": datetime.now(UTC).date().isoformat(),
            "contract_id": str(agreement.contract_id) if agreement.contract_id else None,
            **await self._budget_line_payload(agreement),
            "twin_candidates": await self._twin_candidates_for(agreement),
            "unlinked_contacts": await self._unlinked_contact_names(agreement.subcontractor_id),
            **await self._documents_payload(agreement),
            "work_packages": [
                {
                    "name": package.name,
                    "scope": package.scope,
                    "planned_value": str(package.planned_value if package.planned_value is not None else "0"),
                    "status": package.status,
                }
                for package in packages
            ],
        }

    async def _unlinked_contact_names(self, subcontractor_id: uuid.UUID) -> list[str]:
        """Names of the subcontractor's contact persons not linked to the directory."""
        lister = getattr(self.contacts, "list_by_subcontractor", None)
        if lister is None:
            return []
        try:
            rows = list(await lister(subcontractor_id))
        except Exception:  # pragma: no cover - stub repositories in unit tests
            return []
        return [row.name for row in rows if getattr(row, "contact_id", None) is None]

    # ── One subcontract written twice ───────────────────────────────────

    #: ``SubcontractAgreement.metadata_`` key listing the contract ids a person
    #: said are a different subcontract, so the pair is not raised again.
    TWIN_DISMISSED_KEY = "unlinked_twin_dismissed"

    async def _twin_records(self, project_id: uuid.UUID) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """The project's agreements and subcontracts, flattened for :func:`match_unlinked_twins`.

        A counterparty goes by the ids it can be written under (subcontractor
        and contact) and by its company names, read from whichever record the
        id resolves to.
        """
        from app.modules.contacts.models import Contact  # noqa: PLC0415
        from app.modules.contracts.models import Contract  # noqa: PLC0415

        agreements = (
            (
                await self.session.execute(
                    select(SubcontractAgreement).where(SubcontractAgreement.project_id == project_id)
                )
            )
            .scalars()
            .all()
        )
        contracts = (
            (
                await self.session.execute(
                    select(Contract).where(
                        Contract.project_id == project_id,
                        Contract.counterparty_type == "subcontractor",
                    )
                )
            )
            .scalars()
            .all()
        )

        async def party(raw_id: Any) -> tuple[set[str], set[str]]:
            """Ids and names for one counterparty id, whatever table it lives in."""
            try:
                wanted = raw_id if isinstance(raw_id, uuid.UUID) else uuid.UUID(str(raw_id))
            except (TypeError, ValueError):
                return set(), set()
            ids, names = {str(wanted)}, set()
            sub = await self.session.get(Subcontractor, wanted)
            if sub is not None:
                names |= {n for n in (sub.legal_name, sub.trade_name) if n}
                if sub.contact_id:
                    ids.add(str(sub.contact_id))
                    wanted = sub.contact_id
            contact = await self.session.get(Contact, wanted)
            if contact is not None:
                names |= {n for n in (contact.company_name, contact.legal_name) if n}
            return ids, names

        agreement_rows: list[dict[str, Any]] = []
        for agreement in agreements:
            ids, names = await party(agreement.subcontractor_id)
            agreement_rows.append(
                {
                    "id": str(agreement.id),
                    "title": agreement.title,
                    "status": agreement.status,
                    "currency": agreement.currency,
                    "total_value": str(agreement.total_value),
                    "contract_id": str(agreement.contract_id) if agreement.contract_id else None,
                    "dismissed_contract_ids": list((agreement.metadata_ or {}).get(self.TWIN_DISMISSED_KEY) or []),
                    "party_ids": sorted(ids),
                    "party_names": sorted(names),
                }
            )
        contract_rows: list[dict[str, Any]] = []
        for contract in contracts:
            ids, names = set(), set()
            meta = contract.metadata_ or {}
            for raw in (contract.counterparty_id, meta.get("counterparty_contact_id")):
                if raw:
                    more_ids, more_names = await party(raw)
                    ids |= more_ids
                    names |= more_names
            if meta.get("counterparty_name"):
                names.add(str(meta["counterparty_name"]))
            contract_rows.append(
                {
                    "id": str(contract.id),
                    "code": contract.code,
                    "title": contract.title,
                    "status": contract.status,
                    "currency": contract.currency,
                    "total_value": str(contract.total_value),
                    "party_ids": sorted(ids),
                    "party_names": sorted(names),
                }
            )
        return agreement_rows, contract_rows

    async def find_unlinked_twins(self, project_id: uuid.UUID) -> list[dict[str, Any]]:
        """Agreement and contract pairs on the project that look like one subcontract.

        Read-only. Linking is ``PATCH /agreements/{id}`` with ``contract_id``;
        :meth:`dismiss_unlinked_twin` records that a pair is two subcontracts.
        """
        from app.modules.subcontractors.validators import match_unlinked_twins  # noqa: PLC0415

        agreements, contracts = await self._twin_records(project_id)
        return match_unlinked_twins(agreements, contracts)

    async def _budget_line_payload(self, agreement: SubcontractAgreement) -> dict[str, Any]:
        """The budget line the agreement is booked to and its cost type, for the validation payload.

        ``budget_line_category`` is present only when the line could be read;
        a stub session in a unit test or a missing cost-control module leaves it
        out, so the type rule stays silent rather than guessing.
        """
        budget_line_id = getattr(agreement, "budget_line_id", None)
        out: dict[str, Any] = {"budget_line_id": str(budget_line_id) if budget_line_id else None}
        if not budget_line_id:
            return out
        try:
            from app.modules.costmodel.models import BudgetLine  # noqa: PLC0415

            line = await self.session.get(BudgetLine, budget_line_id)
        except Exception as exc:  # pragma: no cover - defensive
            logger.debug("Budget line lookup skipped for %s: %s", agreement.id, exc)
            return out
        out["budget_line_category"] = line.category if line is not None else None
        return out

    async def _twin_candidates_for(self, agreement: SubcontractAgreement) -> list[dict[str, Any]]:
        """The likely twins of one agreement, for its validation payload.

        Advisory, so a failure to read them (a stub session in a unit test, a
        deployment without the contracts module) reports nothing rather than
        breaking validation.
        """
        try:
            pairs = await self.find_unlinked_twins(agreement.project_id)
        except Exception as exc:  # pragma: no cover - defensive
            logger.debug("Unlinked twin check skipped for %s: %s", agreement.id, exc)
            return []
        return [pair for pair in pairs if pair["agreement_id"] == str(agreement.id)]

    async def dismiss_unlinked_twin(self, agreement_id: uuid.UUID, contract_id: uuid.UUID) -> SubcontractAgreement:
        """Record that an agreement and a contract are different subcontracts.

        Kept on the agreement, so neither the warning nor the banner raises the
        pair again. Idempotent.
        """
        entity = await self.agreements.get_by_id(agreement_id)
        if entity is None:
            raise HTTPException(status_code=404, detail=translate("errors.agreement_not_found", locale=get_locale()))
        meta = dict(entity.metadata_ or {})
        dismissed = [str(v) for v in meta.get(self.TWIN_DISMISSED_KEY) or []]
        if str(contract_id) not in dismissed:
            meta[self.TWIN_DISMISSED_KEY] = [*dismissed, str(contract_id)]
            await self.agreements.update_fields(agreement_id, metadata_=meta)
            await self.session.refresh(entity)
        return entity

    async def _validate_agreement(
        self,
        agreement: SubcontractAgreement,
        *,
        operation: str,
    ) -> ValidationReport:
        """Run the ``subcontract`` rule set against one agreement."""
        return await validation_engine.validate(
            data=await self._agreement_validation_payload(agreement),
            rule_sets=[SUBCONTRACT_RULE_SET],
            target_type="subcontract_agreement",
            target_id=str(agreement.id),
            project_id=str(agreement.project_id),
            metadata={"locale": get_locale(), "operation": operation},
        )

    async def _report_agreement_validation(self, agreement: SubcontractAgreement) -> None:
        """Validate an agreement as it goes live and record what is wrong.

        This reports, it does not refuse. Activation already has two hard gates
        (the state machine and the prequalification check) and adding a third
        that rejects would change the meaning of an endpoint other people's
        workflows depend on. The findings still have to reach somebody, so they
        land on the log with their rule ids, and the same report is available
        on demand through :meth:`validate_agreement`.

        Failures inside validation are swallowed. An advisory check that breaks
        a legitimate activation would be worse than the problem it reports.
        """
        try:
            report = await self._validate_agreement(agreement, operation="activate")
        except Exception as exc:  # pragma: no cover - defensive
            logger.debug("Agreement validation skipped for %s: %s", agreement.id, exc)
            return
        if not report.errors and not report.warnings:
            return
        logger.warning(
            "subcontract.agreement_activated_with_findings %s",
            {
                "agreement_id": str(agreement.id),
                "project_id": str(agreement.project_id),
                "errors": [r.rule_id for r in report.errors],
                "warnings": [r.rule_id for r in report.warnings],
            },
        )

    @staticmethod
    def _agreement_report_to_dict(report: ValidationReport) -> dict[str, object]:
        """Flatten a ValidationReport into the API response shape."""
        summary = report.summary()
        return {
            "status": summary["status"],
            "score": summary["score"],
            "counts": summary["counts"],
            "results": [
                {
                    "rule_id": r.rule_id,
                    "rule_name": r.rule_name,
                    "severity": r.severity.value,
                    "category": r.category.value,
                    "passed": r.passed,
                    "message": r.message,
                    "element_ref": r.element_ref,
                    "suggestion": r.suggestion,
                }
                for r in report.results
            ],
        }

    async def validate_agreement(self, agreement_id: uuid.UUID) -> dict[str, object]:
        """Run the ``subcontract`` rule set and return the report (read-only).

        Lets a contract administrator see what is wrong with an agreement before
        it goes live, rather than finding out from a payment application that
        will not reconcile weeks later.
        """
        entity = await self.agreements.get_by_id(agreement_id)
        if entity is None:
            raise HTTPException(
                status_code=404,
                detail=translate("errors.agreement_not_found", locale=get_locale()),
            )
        report = await self._validate_agreement(entity, operation="read")
        return self._agreement_report_to_dict(report)

    async def subcontractor_award_eligibility(
        self,
        subcontractor_id: uuid.UUID,
        *,
        as_at: date | None = None,
    ) -> PaymentBlockResult:
        """Report whether a subcontractor may be awarded live work (TOP-30 #20).

        Args:
            subcontractor_id: The vendor to judge.
            as_at: Date to judge compliance on; today when omitted.
        """
        sub = await self.subs.get_by_id(subcontractor_id)
        if sub is None:
            raise HTTPException(status_code=404, detail="Subcontractor not found")
        certs = await self.certs.list_by_subcontractor(subcontractor_id)
        return _with_insurance_status(
            subcontractor_award_block(sub, certificates=certs, as_at=as_at or date.today()), certs, as_at
        )

    async def award_eligibility_for_contact(
        self,
        contact_id: uuid.UUID,
        *,
        as_at: date | None = None,
    ) -> tuple[Subcontractor, PaymentBlockResult] | None:
        """Resolve a CRM contact's subcontractor + award-block verdict.

        Used by procurement (PO gating + the PO-row vendor badge) to find
        out whether the vendor behind a ``vendor_contact_id`` is a
        registered, prequalified subcontractor. Returns ``None`` when the
        contact is not linked to any active subcontractor - procurement
        treats that as "unknown vendor, no gate" rather than an error, so a
        plain ad-hoc supplier with no prequal record is never blocked.
        """
        sub = await self.subs.get_by_contact_id(contact_id)
        if sub is None:
            return None
        certs = await self.certs.list_by_subcontractor(sub.id)
        verdict = subcontractor_award_block(sub, certificates=certs, as_at=as_at or date.today())
        return sub, _with_insurance_status(verdict, certs, as_at)

    async def _assert_subcontractor_awardable(
        self,
        subcontractor_id: uuid.UUID,
        *,
        as_at: date | None = None,
    ) -> None:
        block = await self.subcontractor_award_eligibility(subcontractor_id, as_at=as_at)
        if block.blocked:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": block.reasons[0],
                    "message": (
                        "This subcontractor is not approved for award. Clear the "
                        "block, complete prequalification, or renew the expired "
                        "compliance documents named below before activating the "
                        "agreement."
                    ),
                    "reasons": block.reasons,
                    "details": [detail.model_dump(mode="json") for detail in block.details],
                },
            )

    async def delete_agreement(self, agreement_id: uuid.UUID) -> None:
        """Delete a subcontract agreement. Refused once money has moved under it.

        The delete cascades to the agreement's work packages, its payment
        applications with their lines, and its retention ledger. Those are the
        records :meth:`delete_subcontractor` refuses to take away, and they go
        just the same when the agreement is deleted instead of the firm. So an
        agreement that holds any payment application or retention entry is
        kept, and one that is over is closed through its status (completed or
        terminated). Deleting an agreement that is not there stays a no-op.
        """
        entity = await self.agreements.get_by_id(agreement_id)
        if entity is None:
            return
        payments = await self.payments.list_for_agreement(agreement_id)
        ledger = await self.retention.list_for_agreement(agreement_id)
        if payments or ledger:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"This agreement holds {len(payments)} payment application(s) and {len(ledger)} "
                    "retention entry(ies) and cannot be deleted, because they would go with it. "
                    "Close it through its status (completed or terminated) instead."
                ),
            )
        await self.agreements.delete(agreement_id)

    # ── Work packages ──────────────────────────────────────────────────

    async def create_work_package(self, data: WorkPackageCreate) -> WorkPackage:
        agreement = await self.agreements.get_by_id(data.agreement_id)
        if agreement is None:
            raise HTTPException(status_code=404, detail=translate("errors.agreement_not_found", locale=get_locale()))
        if data.contract_line_id is not None:
            await self._assert_contract_line_on_project(data.contract_line_id, agreement.project_id)
        entity = WorkPackage(
            agreement_id=data.agreement_id,
            name=data.name,
            scope=data.scope,
            planned_value=data.planned_value,
            completion_percent=data.completion_percent,
            status=data.status,
            contract_line_id=data.contract_line_id,
        )
        await self.work_packages.create(entity)
        return entity

    async def update_work_package(
        self,
        wp_id: uuid.UUID,
        data: WorkPackageUpdate,
    ) -> WorkPackage:
        entity = await self.work_packages.get_by_id(wp_id)
        if entity is None:
            raise HTTPException(status_code=404, detail="Work package not found")
        fields = data.model_dump(exclude_unset=True)
        if "contract_line_id" in fields and fields["contract_line_id"] != entity.contract_line_id:
            await self._refuse_remap_of_billed_package(wp_id)
        if fields.get("contract_line_id") is not None:
            agreement = await self.agreements.get_by_id(entity.agreement_id)
            if agreement is not None:
                await self._assert_contract_line_on_project(fields["contract_line_id"], agreement.project_id)
        if fields:
            await self.work_packages.update_fields(wp_id, **fields)
            await self.session.refresh(entity)
        return entity

    async def _refuse_remap_of_billed_package(self, wp_id: uuid.UUID) -> None:
        """Refuse to move a package's schedule-of-values line under a claim past editing.

        A pay-application line without its own ``contract_line_id`` bills
        under its package's (``rollup.resolve_contract_line``), so remapping
        the package moves that billed amount to another GC line, the change
        :meth:`update_payment_application_line` refuses once the claim has
        moved on. Lines that carry their own mapping are not moved and do
        not count.
        """
        stmt = (
            select(PaymentApplicationLine.contract_line_id, PaymentApplication.progress_claim_id)
            .join(PaymentApplication, PaymentApplication.id == PaymentApplicationLine.payment_application_id)
            .where(
                PaymentApplicationLine.work_package_id == wp_id,
                PaymentApplication.progress_claim_id.is_not(None),
            )
        )
        rows = (await self.session.execute(stmt)).all()
        claim_ids = {claim_id for own_line, claim_id in rows if own_line is None}
        if not claim_ids:
            return
        reader = PrimeContractReader(self.session)
        for claim_id in sorted(claim_ids, key=str):
            claim = await reader.get_claim(claim_id)
            if claim is not None and claim.status not in self._CLAIM_EDITABLE_STATUSES:
                raise self._refuse(
                    status.HTTP_409_CONFLICT,
                    "claim_not_editable",
                    f"The work package is billed on a claim that is {claim.status!r}, "
                    "so its schedule-of-values line can no longer change.",
                    claim_status=claim.status,
                )

    async def delete_work_package(self, wp_id: uuid.UUID) -> None:
        """Delete a work package nothing has been billed against.

        Every payment application line billed against the package cascades
        with it, which changes what an approved or paid pay application, and
        the GC claim that bills it, says it contained. That is the change
        :meth:`update_payment_application_line` refuses once the claim has
        moved on, so a package that carries any billed line is kept.
        """
        billed_lines = await self.payment_lines.count_for_work_package(wp_id)
        if billed_lines:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"This work package is billed on {billed_lines} payment application line(s) and "
                    "cannot be deleted, because those lines would go with it."
                ),
            )
        await self.work_packages.delete(wp_id)

    # ── Payment applications ───────────────────────────────────────────

    async def submit_payment_application(
        self,
        data: PaymentApplicationCreate,
        user_id: str | None = None,
        *,
        today: date | None = None,
    ) -> PaymentApplication:
        agreement = await self.agreements.get_by_id(data.agreement_id)
        if agreement is None:
            raise HTTPException(status_code=404, detail=translate("errors.agreement_not_found", locale=get_locale()))

        gross = Decimal(str(data.gross_amount))
        if gross <= 0:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Payment application gross amount must be greater than zero",
            )
        # Can only claim against an agreement that has been signed off.
        if agreement.status not in ("active", "completed"):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Cannot submit a payment application against an agreement "
                    f"in status {agreement.status!r}; agreement must be active"
                ),
            )

        # Prequalification gate (TOP-30 #20): no payment for a blocked or
        # rejected/suspended vendor, even on an already-active agreement. The
        # claim date is threaded through so this gate and the certificate gate
        # below cannot answer as at two different days on the same claim.
        await self._assert_subcontractor_awardable(agreement.subcontractor_id, as_at=today)

        # A line may name its own GC schedule-of-values line; it has to be one
        # on this project, checked before anything is written.
        for line_data in data.lines:
            if line_data.contract_line_id is not None:
                await self._assert_contract_line_on_project(line_data.contract_line_id, agreement.project_id)

        # Block submission if required certs are missing / expired.
        certs = await self.certs.list_by_subcontractor(agreement.subcontractor_id)
        block = next_payment_blocked(certs, today=today)
        if block.blocked:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": "payment_blocked",
                    "reasons": block.reasons,
                },
            )

        # Progress billing: a period percentage becomes an amount of the
        # line's scheduled value, and a claim the schedule of values cannot
        # carry (cumulative below zero, total above the agreement value plus
        # approved variations) is refused before anything is written. A line
        # over 100 percent is only a warning; the reason is recorded below.
        resolved_lines = await self.assert_submission_within_limits(
            agreement, list(data.lines), gross=gross, reason=data.overage_reason, today=today
        )
        retention_pct = Decimal(str(agreement.retention_percent))
        retention_amount = (gross * retention_pct / Decimal("100")).quantize(
            Decimal("0.01"),
            rounding=ROUND_HALF_UP,
        )
        net_amount = gross - retention_amount
        application_number = data.application_number or (await self.payments.next_application_number(data.agreement_id))
        currency = data.currency or agreement.currency

        entity = PaymentApplication(
            agreement_id=data.agreement_id,
            application_number=application_number,
            period_start=data.period_start,
            period_end=data.period_end,
            gross_amount=gross,
            retention_amount=retention_amount,
            net_amount=net_amount,
            currency=currency,
            status="submitted",
            submitted_at=datetime.now(UTC),
            created_by=user_id,
            metadata_={"override_reason": data.overage_reason.strip()} if (data.overage_reason or "").strip() else {},
        )
        await self.payments.create(entity)

        # Persist lines (if any).
        for line, resolved in zip(data.lines, resolved_lines, strict=True):
            await self.payment_lines.create(
                PaymentApplicationLine(
                    payment_application_id=entity.id,
                    work_package_id=line.work_package_id,
                    claimed_amount=resolved["claimed_amount"],
                    certified_amount=line.certified_amount,
                    approved_amount=line.approved_amount,
                    contract_line_id=line.contract_line_id,
                )
            )

        # Retention ledger: accrual entry tied to this application.
        await self.retention.create(
            RetentionLedger(
                agreement_id=data.agreement_id,
                payment_application_id=entity.id,
                accrued_amount=retention_amount,
                released_amount=Decimal("0"),
            )
        )

        event_bus.publish_detached(
            "subcontractors.payment_application.submitted",
            {
                "payment_application_id": str(entity.id),
                "agreement_id": str(data.agreement_id),
                "subcontractor_id": str(agreement.subcontractor_id),
                "gross_amount": str(gross),
                "net_amount": str(net_amount),
                "currency": currency,
            },
            source_module="subcontractors",
        )
        return entity

    async def update_payment_application(
        self,
        payment_id: uuid.UUID,
        data: PaymentApplicationUpdate,
    ) -> PaymentApplication:
        entity = await self.payments.get_by_id(payment_id)
        if entity is None:
            raise HTTPException(status_code=404, detail="Payment application not found")
        if entity.status != "submitted":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Only submitted payment applications can be edited",
            )
        # A pay application billed on a GC claim past editing is part of what
        # that claim says it contained; its period, gross, currency and the
        # retention accrued on it stay as billed, as its lines do.
        if entity.progress_claim_id is not None:
            claim = await PrimeContractReader(self.session).get_claim(entity.progress_claim_id)
            if claim is not None and claim.status not in self._CLAIM_EDITABLE_STATUSES:
                raise self._refuse(
                    status.HTTP_409_CONFLICT,
                    "claim_not_editable",
                    f"The pay application is billed on a claim that is {claim.status!r} and can no longer change.",
                    claim_status=claim.status,
                )
        fields = data.model_dump(exclude_unset=True)
        # Recompute retention if gross changes.
        if "gross_amount" in fields and fields["gross_amount"] is not None:
            gross = Decimal(str(fields["gross_amount"]))
            if gross <= 0:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="Payment application gross amount must be greater than zero",
                )
            agreement = await self.agreements.get_by_id(entity.agreement_id)
            if agreement is None:
                raise HTTPException(
                    status_code=404, detail=translate("errors.agreement_not_found", locale=get_locale())
                )
            await self.assert_gross_edit_within_limits(agreement, entity, gross=gross)
            retention_amount = (gross * Decimal(str(agreement.retention_percent)) / Decimal("100")).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
            fields["retention_amount"] = retention_amount
            fields["net_amount"] = gross - retention_amount
            # Keep the linked accrual ledger entry in lock-step - otherwise the
            # retention balance drifts away from the recomputed PA retention.
            for ledger in await self.retention.list_for_payment_application(payment_id):
                if ledger.released_amount == 0:
                    await self.retention.update_fields(
                        ledger.id,
                        accrued_amount=retention_amount,
                    )
        if fields:
            await self.payments.update_fields(payment_id, **fields)
            await self.session.refresh(entity)
        return entity

    async def _enforce_documents_for_payment(self, payment_id: uuid.UUID) -> None:
        """Approval waits for the agreement's required documents when the policy blocks."""
        entity = await self.payments.get_by_id(payment_id)
        if entity is None:
            return
        agreement = await self.agreements.get_by_id(entity.agreement_id)
        if agreement is not None:
            await self.enforce_required_documents(agreement, operation="approve_payment")

    async def approve_payment_application_foreman(
        self,
        payment_id: uuid.UUID,
        user_id: str,
    ) -> PaymentApplication:
        await self._enforce_documents_for_payment(payment_id)
        return await self._transition_payment(
            payment_id,
            "foreman_approved",
            extra={"foreman_approved_at": datetime.now(UTC), "foreman_approved_by": user_id},
        )

    async def approve_payment_application_finance(
        self,
        payment_id: uuid.UUID,
        user_id: str,
        lines: list[ApprovedLineAmount] | None = None,
    ) -> PaymentApplication:
        """Approve a pay application for payment, and the amount approved on each line.

        The per-line approved amount is what the GC claim rollup bills, so the
        approval is where it is set: ``lines`` names the amounts a person
        confirmed, and any line not named that is still at zero is approved as
        claimed (see :class:`PaymentApplicationFinanceApproval`). Every named
        line is checked before anything is written, so a refusal changes
        nothing.

        The header gross, retention and net stay as the sub claimed them,
        because the waiver gate above reads that net. What gets paid is set
        beside it, in ``approved_gross_amount`` / ``approved_retention_amount``
        / ``approved_net_amount`` (see :meth:`_approved_payable`), and the
        retention accrued for this pay application follows the approved
        figure, so a lowered line is neither paid now nor released later.

        Raises:
            HTTPException 409 when the waiver gate or the status forbids it;
            404 when the pay application or its agreement is gone;
            422 when a named line is not on this pay application, is named
            twice, or is approved above its claim.
        """
        await self._assert_insurance_ok(payment_id)
        await self._assert_lien_waiver_ok(payment_id)
        await self._enforce_documents_for_payment(payment_id)
        entity = await self.payments.get_by_id(payment_id)
        if entity is None:
            raise HTTPException(status_code=404, detail="Payment application not found")
        prior_status = entity.status
        # The status is checked before the lines, so an approval that cannot
        # happen never touches a line amount.
        _assert_transition(prior_status, "finance_approved", _PAYMENT_TRANSITIONS, "payment")
        agreement = await self.agreements.get_by_id(entity.agreement_id)
        if agreement is None:
            raise HTTPException(status_code=404, detail=translate("errors.agreement_not_found", locale=get_locale()))
        changes = await self._approved_line_amounts(payment_id, lines or [])
        gross, retention, net = _approved_payable(entity, agreement, changes.values())
        await self._assert_billed_claim_unchanged(entity, changes, retention)
        certificate = await self._hakedis_applies(agreement)
        if certificate and any(after != claimed for claimed, _before, after in changes.values()):
            # The certificate, its taxes included, was prepared and confirmed
            # on the claimed amounts. Approving less would make it a different
            # document in the same breath it is certified in, with nobody
            # having seen the new one.
            raise self._refuse(
                status.HTTP_409_CONFLICT,
                "hakedis_amounts_differ",
                "This payment application has a payment certificate prepared on the claimed amounts. "
                "Approve it as claimed, or reject it and have it submitted again at the agreed amounts.",
            )

        async def write_approval() -> PaymentApplication:
            for line_id, (_claimed, before, after) in changes.items():
                if after != before:
                    await self.payment_lines.update_fields(line_id, approved_amount=after)
            # Retention is withheld from what is paid, so the accrual booked at
            # submission on the claimed gross moves to the approved one. Only an
            # accrual nothing has been released against, the same rule an edit
            # while submitted follows.
            for ledger in await self.retention.list_for_payment_application(payment_id):
                if ledger.released_amount == 0 and ledger.accrued_amount != retention:
                    await self.retention.update_fields(ledger.id, accrued_amount=retention)
            return await self._transition_payment(
                payment_id,
                "finance_approved",
                extra={
                    "finance_approved_at": datetime.now(UTC),
                    "finance_approved_by": user_id,
                    "approved_gross_amount": gross,
                    "approved_retention_amount": retention,
                    "approved_net_amount": net,
                },
            )

        if certificate:
            # Finance approval is where this document stops moving, so it is
            # where its certificate has to be complete and is stored. The
            # approval and the certificate's gate share one savepoint: a
            # certificate that is not ready undoes the approval here and now,
            # whatever the caller then does with the session, so the
            # application is never approved with no certificate behind it.
            async with self.session.begin_nested():
                approved = await write_approval()
                await self.certify_hakedis(approved, agreement, user_id)
        else:
            approved = await write_approval()
        # What finance approved is a bill we owe: raise it as a payable with
        # the approved retention held from it, so the payables ledger and this
        # module's retention ledger carry the same figure.
        await finance_bridge.raise_payable_for_pay_app(self.session, approved, agreement, actor_id=user_id)

        from app.core.audit_log import log_activity as _log_activity

        def _figures(index: int) -> dict[str, dict[str, str]]:
            return {
                str(line_id): {"claimed": str(amounts[0]), "approved": str(amounts[index])}
                for line_id, amounts in changes.items()
            }

        # Who approved what: the approver is on the pay application, and the
        # figures per line, before and after, are in the audit trail.
        await _log_activity(
            self.session,
            actor_id=user_id,
            entity_type="subcontractor_payment_application",
            entity_id=str(payment_id),
            action="status_changed",
            from_status=prior_status,
            to_status="finance_approved",
            module="subcontractors",
            parent_entity_type="subcontract_agreement",
            parent_entity_id=str(entity.agreement_id),
            before_state={"status": prior_status, "lines": _figures(1)},
            after_state={"status": "finance_approved", "lines": _figures(2)},
            metadata={
                "claimed_total": str(sum((amounts[0] for amounts in changes.values()), Decimal("0"))),
                "approved_total": str(sum((amounts[2] for amounts in changes.values()), Decimal("0"))),
                "approved_gross_amount": str(gross),
                "approved_retention_amount": str(retention),
                "approved_net_amount": str(net),
            },
        )
        return approved

    async def _assert_billed_claim_unchanged(
        self,
        entity: PaymentApplication,
        changes: dict[uuid.UUID, tuple[Decimal, Decimal, Decimal]],
        retention: Decimal,
    ) -> None:
        """409 when approval would move figures a locked GC claim already billed.

        The GC claim rollup bills each line's approved amount, and the claim's
        retention follows the accrual. Once that claim is past editing, an
        approval that confirms the figures still goes through; one that lowers
        a line or moves the retention would change what an issued claim says
        it contained, so it is refused before anything is written.
        """
        if entity.progress_claim_id is None:
            return
        claim = await PrimeContractReader(self.session).get_claim(entity.progress_claim_id)
        if claim is None or claim.status in self._CLAIM_EDITABLE_STATUSES:
            return
        lines_move = any(after != before for _claimed, before, after in changes.values())
        retention_moves = any(
            ledger.released_amount == 0 and ledger.accrued_amount != retention
            for ledger in await self.retention.list_for_payment_application(entity.id)
        )
        if lines_move or retention_moves:
            raise self._refuse(
                status.HTTP_409_CONFLICT,
                "claim_not_editable",
                f"The pay application is billed on a claim that is {claim.status!r}, so its amounts can no "
                "longer change. Approve it as billed, or correct the claim first.",
                claim_status=claim.status,
            )

    async def _approved_line_amounts(
        self,
        payment_id: uuid.UUID,
        named: list[ApprovedLineAmount],
    ) -> dict[uuid.UUID, tuple[Decimal, Decimal, Decimal]]:
        """``{line_id: (claimed, approved before, approved after)}`` for every line.

        Validates every named line first and raises 422 on the first problem,
        so the caller writes all of them or none.
        """
        lines = {line.id: line for line in await self.payment_lines.list_for_application(payment_id)}
        amounts: dict[uuid.UUID, Decimal] = {}
        for item in named:
            line = lines.get(item.line_id)
            if line is None:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail={
                        "code": "line_not_on_payment_application",
                        "message": "That line is not on this payment application.",
                        "line_id": str(item.line_id),
                    },
                )
            if item.line_id in amounts:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail={
                        "code": "line_named_twice",
                        "message": "A line may be approved only once per approval.",
                        "line_id": str(item.line_id),
                    },
                )
            claimed = Decimal(str(line.claimed_amount or 0))
            if item.approved_amount > claimed:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail={
                        "code": "approved_above_claimed",
                        "message": "An approved amount cannot exceed what was claimed on the line.",
                        "line_id": str(item.line_id),
                        "claimed_amount": str(claimed),
                    },
                )
            amounts[item.line_id] = item.approved_amount
        result: dict[uuid.UUID, tuple[Decimal, Decimal, Decimal]] = {}
        for line_id, line in lines.items():
            claimed = Decimal(str(line.claimed_amount or 0))
            before = Decimal(str(line.approved_amount or 0))
            if line_id in amounts:
                after = amounts[line_id]
            elif before == 0:
                # Approving the pay application approves its gross, which the
                # claims make up; a line nobody set is approved as claimed.
                after = claimed
            else:
                after = before
            result[line_id] = (claimed, before, after)
        return result

    async def mark_paid(self, payment_id: uuid.UUID, user_id: str | None = None) -> PaymentApplication:
        """Record that a finance-approved pay application has been paid.

        The payment goes through finance: the pay application's payable is paid
        with its retention held back, which moves the gross from committed to
        actual. A pay application approved before payables were raised gets
        its payable here.
        """
        await self._assert_lien_waiver_ok(payment_id)
        await self._assert_insurance_ok(payment_id)
        paid = await self._transition_payment(
            payment_id,
            "paid",
            extra={"paid_at": datetime.now(UTC)},
        )
        agreement = await self.agreements.get_by_id(paid.agreement_id)
        if agreement is None:
            raise HTTPException(status_code=404, detail=translate("errors.agreement_not_found", locale=get_locale()))
        invoice = await finance_bridge.raise_payable_for_pay_app(self.session, paid, agreement, actor_id=user_id)
        await finance_bridge.settle_payable(self.session, invoice.id, actor_id=user_id)
        await self.session.refresh(paid)
        return paid

    async def lien_waiver_status(self, payment_id: uuid.UUID) -> tuple[bool, PaymentBlockResult]:
        """Return ``(required, block_result)`` for a payment application.

        Read-only sibling of :meth:`_assert_lien_waiver_ok` so the UI can show a
        waiver badge and disable approve/pay before the user clicks. ``required``
        distinguishes "no waiver needed" from "waiver on file and clear", both of
        which are ``blocked=False``.
        """
        payment = await self.payments.get_by_id(payment_id)
        if payment is None:
            raise HTTPException(status_code=404, detail="Payment application not found")
        agreement = await self.agreements.get_by_id(payment.agreement_id)
        required = bool(getattr(agreement, "requires_lien_waiver", False))
        waivers = await self.lien_waivers.list_for_payment_app(payment_id) if required else []
        return required, lien_waiver_blocked(payment.net_amount, waivers, required=required)

    async def lien_waiver_request(self, payment_id: uuid.UUID, waiver_type: str) -> dict[str, Any]:
        """The waiver to ask the subcontractor for, on the form the project's state prescribes."""
        from app.modules.projects.models import Project  # noqa: PLC0415
        from app.modules.us_pack import lien_waivers  # noqa: PLC0415

        payment = await self.payments.get_by_id(payment_id)
        if payment is None:
            raise HTTPException(status_code=404, detail={"code": "payment_application_not_found"})
        agreement = await self.agreements.get_by_id(payment.agreement_id)
        sub = await self.session.get(Subcontractor, agreement.subcontractor_id)
        project = await self.session.get(Project, agreement.project_id)
        try:
            out = lien_waivers.build_request(
                getattr(project, "subdivision_code", None),
                waiver_type,
                claimant=(sub.legal_name if sub is not None else ""),
                owner="",
                project=(project.name if project is not None else ""),
                amount=payment.net_amount,
                currency=(payment.currency or agreement.currency or ""),
                through_date=payment.period_end,
                payment_ref=payment.application_number,
            )
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
        return {**out, "subcontractor_id": agreement.subcontractor_id}

    async def _assert_insurance_ok(self, payment_id: uuid.UUID) -> None:
        """Raise 409 while a mandatory insurance certificate has lapsed and no manager override covers it."""
        from app.modules.subcontractors.insurance import (  # noqa: PLC0415
            InsuranceComplianceService,
            lapsed_mandatory_reasons,
        )

        payment = await self.payments.get_by_id(payment_id)
        agreement = await self.agreements.get_by_id(payment.agreement_id) if payment is not None else None
        if agreement is None:
            return  # the transition itself reports the missing record
        certs = await self.certs.list_by_subcontractor(agreement.subcontractor_id)
        # Only a lapse needs the rule set and the override log; the common path stays one query.
        if lapsed_mandatory_reasons(certs, date.today()):
            await InsuranceComplianceService(self.session).assert_payment_allowed(payment_id)

    async def _assert_lien_waiver_ok(self, payment_id: uuid.UUID) -> None:
        """Raise 409 if the agreement requires a lien waiver that is not on file.

        No-op for agreements that do not require waivers, so existing payment
        flows are unaffected.
        """
        _required, result = await self.lien_waiver_status(payment_id)
        if result.blocked:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": result.reasons[0] if result.reasons else "missing_waiver",
                    "message": ("This payment is blocked until a signed lien waiver covering the amount is on file."),
                    "reasons": result.reasons,
                },
            )

    async def reject_payment_application(
        self,
        payment_id: uuid.UUID,
        reason: str,
    ) -> PaymentApplication:
        entity = await self.payments.get_by_id(payment_id)
        if entity is None:
            raise HTTPException(status_code=404, detail="Payment application not found")
        if entity.status in ("paid", "rejected"):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Cannot reject a payment in status {entity.status}",
            )
        # A pay application billed on a GC claim that is past editing is part
        # of what that claim says it contained; exclude_payment_application
        # refuses to take it out for the same reason, and rejecting it would
        # also reverse its retention under a claim that already counted it.
        if entity.progress_claim_id is not None:
            claim = await PrimeContractReader(self.session).get_claim(entity.progress_claim_id)
            if claim is not None and claim.status not in self._CLAIM_EDITABLE_STATUSES:
                raise self._refuse(
                    status.HTTP_409_CONFLICT,
                    "claim_not_editable",
                    f"The pay application is billed on a claim that is {claim.status!r} and can no longer be rejected.",
                    claim_status=claim.status,
                )
        # Approval raised a payable. Unpaid, it goes with the application; once
        # money has moved on it the rejection would leave a paid bill for work
        # nobody accepts, so it is refused.
        payable, money_moved = await finance_bridge.open_payable_for_pay_app(self.session, entity)
        if money_moved:
            raise self._refuse(
                status.HTTP_409_CONFLICT,
                "payable_paid",
                "The payable raised for this payment application has been paid on, so it can no longer be rejected.",
            )
        await self.payments.update_fields(
            payment_id,
            status="rejected",
            rejection_reason=reason,
        )
        if payable is not None:
            await finance_bridge.cancel_payable(self.session, payable.id)
        # Reverse the retention accrual booked at submission - a rejected
        # payment application must not keep inflating the pending-retention
        # balance for the agreement.
        for ledger in await self.retention.list_for_payment_application(payment_id):
            if ledger.released_amount == 0 and ledger.accrued_amount != 0:
                await self.retention.update_fields(
                    ledger.id,
                    accrued_amount=Decimal("0"),
                    notes=(ledger.notes or "") + f" [reversed: payment {entity.application_number} rejected]",
                )
        await self.session.refresh(entity)
        return entity

    async def _transition_payment(
        self,
        payment_id: uuid.UUID,
        target: str,
        *,
        extra: dict[str, Any] | None = None,
    ) -> PaymentApplication:
        entity = await self.payments.get_by_id(payment_id)
        if entity is None:
            raise HTTPException(status_code=404, detail="Payment application not found")
        _assert_transition(entity.status, target, _PAYMENT_TRANSITIONS, "payment")
        payload: dict[str, Any] = {"status": target}
        if extra:
            payload.update(extra)
        await self.payments.update_fields(payment_id, **payload)
        await self.session.refresh(entity)

        if target == "paid":
            # Webhooks forward this event to outside systems, which book
            # ``net_amount`` as the money paid. That is the approved net: the
            # claimed net would overpay the sub by whatever finance did not
            # approve. A pay application approved before approved figures
            # were recorded was paid as claimed.
            paid = entity.approved_net_amount if entity.approved_net_amount is not None else entity.net_amount
            # After the commit: the payable is paid after this returns, and a
            # failure there must not leave outside systems told it was paid.
            publish_after_commit(
                self.session,
                "subcontractors.payment_application.paid",
                {
                    "payment_application_id": str(entity.id),
                    "agreement_id": str(entity.agreement_id),
                    "net_amount": str(paid),
                    "claimed_net_amount": str(entity.net_amount),
                    "currency": entity.currency,
                },
                source_module="subcontractors",
            )
        return entity

    # ── GC claim rollup ────────────────────────────────────────────────
    #
    # Rolls subcontractor pay applications up into the GC's progress claim. The
    # arithmetic is pure and lives in ``subcontractors.rollup``; these methods
    # load what it needs and guard the one thing a person writes here, which
    # pay applications a GC claim includes. Nothing below writes a GC claim
    # line: suggested amounts reach the claim only through the contracts
    # module's own preview and commit route.
    #
    # ``rollup`` is imported inside each method because it imports this module
    # for the certificate and waiver helpers the payment gate already uses, so
    # one definition of "valid certificate" and "payment waiver" serves both.

    #: GC claim statuses whose set of included pay applications may change.
    #: The same two statuses the contracts module lets a claim's lines be
    #: edited in; once a claim is approved its make-up is part of the record.
    _CLAIM_EDITABLE_STATUSES: frozenset[str] = frozenset({"draft", "submitted"})

    def _refuse(self, status_code: int, code: str, message: str, **extra: object) -> HTTPException:
        """An HTTP error the claim page can branch on by ``code``."""
        return HTTPException(status_code=status_code, detail={"code": code, "message": message, **extra})

    async def _load_claim_and_contract(self, claim_id: uuid.UUID) -> tuple[Any, Any]:
        reader = PrimeContractReader(self.session)
        claim = await reader.get_claim(claim_id)
        if claim is None:
            raise HTTPException(status_code=404, detail="Progress claim not found")
        contract = await reader.get_contract(claim.contract_id)
        if contract is None:
            raise HTTPException(status_code=404, detail="Contract not found")
        return claim, contract

    async def _assert_prime_contract(self, contract_id: uuid.UUID, project_id: uuid.UUID) -> None:
        """422 unless ``contract_id`` is a client contract on the agreement's project.

        A subcontract can only roll up into a bill to the owner of its own
        project; naming another project's contract, or another subcontract,
        would put its amounts on a bill they have nothing to do with.
        """
        contract = await PrimeContractReader(self.session).get_contract(contract_id)
        if contract is None or contract.project_id != project_id:
            raise self._refuse(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "prime_contract_not_on_project",
                "The prime contract must be a contract on the same project as the agreement.",
            )
        if getattr(contract, "counterparty_type", "client") != "client":
            raise self._refuse(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "prime_contract_not_client",
                "The prime contract must be the contract with the client, not another subcontract.",
            )

    async def _assert_budget_line(self, budget_line_id: uuid.UUID, project_id: uuid.UUID) -> None:
        """422 unless ``budget_line_id`` is a cost-control budget line on the agreement's project."""
        from app.modules.costmodel.budget_line_lookup import budget_line_on_project  # noqa: PLC0415

        if not await budget_line_on_project(self.session, budget_line_id, project_id):
            raise self._refuse(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "budget_line_not_on_project",
                "The budget line must be a budget line on the same project as the agreement.",
            )

    async def _assert_subcontract_contract(self, contract_id: uuid.UUID, project_id: uuid.UUID) -> None:
        """422 unless ``contract_id`` is a subcontract on the agreement's project.

        The link says "this agreement and that contract are one subcontract",
        so it only makes sense for a contract with a subcontractor on the same
        project, and only one agreement may claim it.
        """
        contract = await PrimeContractReader(self.session).get_contract(contract_id)
        if contract is None or contract.project_id != project_id:
            raise self._refuse(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "subcontract_not_on_project",
                "The linked contract must be a contract on the same project as the agreement.",
            )
        if getattr(contract, "counterparty_type", "client") != "subcontractor":
            raise self._refuse(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "linked_contract_not_subcontract",
                "The linked contract must be a subcontract, not the contract with the client.",
            )
        taken = (
            await self.session.execute(
                select(SubcontractAgreement.id).where(SubcontractAgreement.contract_id == contract_id).limit(1)
            )
        ).scalar_one_or_none()
        if taken is not None:
            raise self._refuse(
                status.HTTP_409_CONFLICT,
                "subcontract_already_linked",
                "That contract is already linked to another subcontract agreement.",
            )

    async def _assert_contract_line_on_project(self, line_id: uuid.UUID, project_id: uuid.UUID) -> None:
        """422 unless ``line_id`` is a schedule-of-values line of a client contract on the project."""
        reader = PrimeContractReader(self.session)
        lines = await reader.list_lines_by_ids([line_id])
        if not lines:
            raise self._refuse(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "contract_line_not_found",
                "The schedule-of-values line does not exist.",
            )
        await self._assert_prime_contract(lines[0].contract_id, project_id)

    async def _sub_payment_requirements(self, project_id: uuid.UUID) -> Any:
        """What a sub must hold before being paid on this project.

        Asked of the project's national pack through
        ``app.core.regional_packs.resolve_progress_billing``. When that resolver
        does not exist yet, the project is gone, or no pack answers, the
        module's built-in list applies and the result is labelled ``fallback``.
        """
        from app.modules.subcontractors.rollup import SubPaymentRequirements, requirements_from_pack  # noqa: PLC0415

        try:
            from app.core.regional_packs import resolve_progress_billing  # noqa: PLC0415
        except ImportError:
            return SubPaymentRequirements()
        from app.modules.projects.models import Project  # noqa: PLC0415

        project = await self.session.get(Project, project_id)
        if project is None:
            return SubPaymentRequirements()
        billing = resolve_progress_billing(
            country_code=getattr(project, "country_code", None),
            region=getattr(project, "region", None),
        )
        return requirements_from_pack(billing)

    async def _agreement_resolutions(self, contract: Any) -> list[tuple[SubcontractAgreement, Any, str]]:
        """Every agreement on the contract's project that may roll into it, with how.

        Kept: agreements that resolve to this contract, and those that resolve
        to none (ambiguous or no active prime contract), because a person can
        still include their pay applications by hand and the rollup has to be
        able to show them. Dropped: agreements that resolve to another prime
        contract on the project.
        """
        from app.modules.subcontractors.rollup import resolve_prime_contract  # noqa: PLC0415

        reader = PrimeContractReader(self.session)
        active_ids = [c.id for c in await reader.list_active_client_contracts(contract.project_id)]
        kept: list[tuple[SubcontractAgreement, Any, str]] = []
        for agreement in await self.agreements.list_for_project(contract.project_id):
            prime_id, resolution = resolve_prime_contract(agreement, active_ids)
            if prime_id is None or prime_id == contract.id:
                kept.append((agreement, prime_id, resolution))
        return kept

    async def candidate_payment_applications(
        self,
        claim: Any,
        *,
        contract: Any | None = None,
    ) -> list[PaymentApplication]:
        """Pay applications a person could include in this GC claim.

        On the claim's project, under an agreement that resolves to the claim's
        contract or to none, not rejected, and not already in a claim. When the
        claim has a period, only those whose period end falls inside it (or who
        state no period end) are offered. Without one, every open pay
        application is offered and the person chooses, because matching on a
        guessed period would include the wrong month's work.
        """
        from app.modules.subcontractors.rollup import claim_period, in_period  # noqa: PLC0415

        if contract is None:
            contract = await PrimeContractReader(self.session).get_contract(claim.contract_id)
            if contract is None:
                return []
        agreement_ids = [agreement.id for agreement, _, _ in await self._agreement_resolutions(contract)]
        period_from, period_to, _ = claim_period(claim)
        offered: list[PaymentApplication] = []
        for pay_app in await self.payments.list_for_agreements(agreement_ids):
            if pay_app.progress_claim_id is not None or pay_app.status == "rejected":
                continue
            if in_period(pay_app, period_from, period_to) is False:
                continue
            offered.append(pay_app)
        return offered

    async def _assemble_claim_rollup(self, claim: Any, contract: Any) -> tuple[dict[str, Any], list[Any], list[Any]]:
        """Load everything the pure rollup needs for one claim and run it.

        Returns the rollup together with the contract's schedule-of-values
        lines and the claim's own lines, which the suggestion step reuses.
        """
        from app.modules.subcontractors import rollup as sub_rollup  # noqa: PLC0415

        reader = PrimeContractReader(self.session)
        currency = str(getattr(claim, "currency", "") or getattr(contract, "currency", "") or "").upper()
        period_from, period_to, _ = sub_rollup.claim_period(claim)

        included = await self.payments.list_for_claims([claim.id])
        earlier = sub_rollup.earlier_claim_ids(await reader.list_claims_for_contract(contract.id), claim.id)
        prior = await self.payments.list_for_claims(earlier)
        candidates = await self.candidate_payment_applications(claim, contract=contract)

        every_pay_app = [*included, *prior, *candidates]
        agreements = await self.agreements.list_by_ids(list({pa.agreement_id for pa in every_pay_app}))
        agreements_by_id = {a.id: a for a in agreements}
        billed_ids = [pa.id for pa in (*included, *prior)]
        pay_app_lines = await self.payment_lines.list_for_applications(billed_ids)
        packages = await self.work_packages.list_by_ids(list({ln.work_package_id for ln in pay_app_lines}))
        waivers_by_pa: dict[uuid.UUID, list[LienWaiver]] = {}
        for waiver in await self.lien_waivers.list_for_payment_apps([pa.id for pa in every_pay_app]):
            waivers_by_pa.setdefault(waiver.payment_application_id, []).append(waiver)
        sub_ids = list({a.subcontractor_id for a in agreements})
        certs_by_sub: dict[uuid.UUID, list[Certificate]] = {}
        for cert in await self.certs.list_for_subcontractors(sub_ids):
            certs_by_sub.setdefault(cert.subcontractor_id, []).append(cert)
        names = {s.id: s.legal_name for s in await self.subs.list_by_ids(sub_ids)}

        sov_lines = await reader.list_contract_lines(contract.id)
        claim_lines = await reader.list_claim_lines(claim.id)
        rollup = sub_rollup.build_claim_rollup(
            sov_lines,
            claim_lines,
            included,
            pay_app_lines,
            {wp.id: wp for wp in packages},
            waivers_by_pa,
            certs_by_sub,
            as_of=period_to,
            requirements=await self._sub_payment_requirements(contract.project_id),
            currency=currency,
            agreements_by_id=agreements_by_id,
            subcontractor_names=names,
            prior_pay_apps=prior,
            candidates=candidates,
            period=(period_from, period_to),
        )
        return rollup, sov_lines, claim_lines

    async def build_claim_rollup(self, claim: Any) -> dict[str, Any]:
        """The subcontract rollup of one GC claim (the dict the rules read).

        Takes the claim row itself because the contracts module already holds
        it when it runs the claim's rules and should not have to hand over an
        id to be looked up again.
        """
        contract = await PrimeContractReader(self.session).get_contract(claim.contract_id)
        if contract is None:
            return {}
        rollup, _, _ = await self._assemble_claim_rollup(claim, contract)
        return rollup

    async def claim_rollup(self, claim_id: uuid.UUID) -> dict[str, Any]:
        """Everything the subcontractors billed under one GC claim, for the claim page."""
        from app.modules.subcontractors.rollup import claim_period  # noqa: PLC0415

        claim, contract = await self._load_claim_and_contract(claim_id)
        rollup, _, _ = await self._assemble_claim_rollup(claim, contract)
        period_from, period_to, matching = claim_period(claim)
        resolutions = await self._agreement_resolutions(contract)
        names = {
            s.id: s.legal_name
            for s in await self.subs.list_by_ids(list({a.subcontractor_id for a, _, _ in resolutions}))
        }
        return {
            **rollup,
            "claim_id": claim.id,
            "contract_id": contract.id,
            "project_id": contract.project_id,
            "claim_status": claim.status,
            "period_from": period_from,
            "period_to": period_to,
            "period_matching": matching,
            "agreements": [
                {
                    "agreement_id": agreement.id,
                    "title": agreement.title,
                    "subcontractor_id": agreement.subcontractor_id,
                    "subcontractor_name": names.get(agreement.subcontractor_id, ""),
                    "prime_contract_id": prime_id,
                    "resolution": resolution,
                }
                for agreement, prime_id, resolution in resolutions
            ],
        }

    async def include_payment_applications(
        self,
        claim_id: uuid.UUID,
        payment_application_ids: list[uuid.UUID],
        *,
        user_id: str | None = None,
    ) -> list[PaymentApplication]:
        """Record that a person rolled these pay applications into a GC claim.

        All-or-nothing: every pay application is checked before any is linked,
        so a refused one leaves the claim as it was. Including one that is
        already in this claim is a no-op.

        Raises:
            HTTPException 404: the claim, its contract or a pay application is missing.
            HTTPException 409: the claim is past editing, or a pay application is
                rejected or already in another claim.
            HTTPException 422: a pay application is on another project, sits under
                another prime contract, or is in a different currency.
        """
        from app.modules.subcontractors.rollup import currencies_differ, pay_app_currency  # noqa: PLC0415

        claim, contract = await self._load_claim_and_contract(claim_id)
        if claim.status not in self._CLAIM_EDITABLE_STATUSES:
            raise self._refuse(
                status.HTTP_409_CONFLICT,
                "claim_not_editable",
                f"Pay applications can only be included in a draft or submitted claim; this claim is {claim.status!r}.",
                claim_status=claim.status,
            )
        claim_currency = str(claim.currency or contract.currency or "").upper()
        wanted = list(dict.fromkeys(payment_application_ids))
        locked = {pa.id: pa for pa in await self.payments.lock_by_ids(wanted)}
        missing = [str(pa_id) for pa_id in wanted if pa_id not in locked]
        if missing:
            raise HTTPException(
                status_code=404,
                detail={"code": "payment_application_not_found", "payment_application_ids": missing},
            )
        agreements = {
            a.id: a for a in await self.agreements.list_by_ids(list({pa.agreement_id for pa in locked.values()}))
        }

        to_link: list[PaymentApplication] = []
        for pa_id in wanted:
            pay_app = locked[pa_id]
            agreement = agreements.get(pay_app.agreement_id)
            ref = {"payment_application_id": str(pay_app.id), "application_number": pay_app.application_number}
            if agreement is None or agreement.project_id != contract.project_id:
                raise self._refuse(
                    status.HTTP_422_UNPROCESSABLE_CONTENT,
                    "pay_application_other_project",
                    "This pay application belongs to a subcontract on another project.",
                    **ref,
                )
            if agreement.prime_contract_id is not None and agreement.prime_contract_id != contract.id:
                raise self._refuse(
                    status.HTTP_422_UNPROCESSABLE_CONTENT,
                    "pay_application_other_prime_contract",
                    "This pay application's subcontract sits under a different prime contract.",
                    **ref,
                )
            if pay_app.status == "rejected":
                raise self._refuse(
                    status.HTTP_409_CONFLICT,
                    "pay_application_rejected",
                    "A rejected pay application cannot be billed to the owner.",
                    **ref,
                )
            if pay_app.progress_claim_id is not None and pay_app.progress_claim_id != claim.id:
                raise self._refuse(
                    status.HTTP_409_CONFLICT,
                    "pay_application_in_other_claim",
                    "This pay application is already included in another progress claim.",
                    progress_claim_id=str(pay_app.progress_claim_id),
                    **ref,
                )
            pay_currency = pay_app_currency(pay_app, agreement)
            if currencies_differ(pay_currency, claim_currency):
                raise self._refuse(
                    status.HTTP_422_UNPROCESSABLE_CONTENT,
                    "currency_mismatch",
                    "The pay application is in a different currency than the claim; currencies are never blended.",
                    pay_application_currency=pay_currency,
                    claim_currency=claim_currency,
                    **ref,
                )
            if pay_app.progress_claim_id is None:
                to_link.append(pay_app)

        for pay_app in to_link:
            await self.payments.update_fields(pay_app.id, progress_claim_id=claim.id)
            agreement = agreements[pay_app.agreement_id]
            event_bus.publish_detached(
                "subcontractors.payment_application.included",
                {
                    "payment_application_id": str(pay_app.id),
                    "progress_claim_id": str(claim.id),
                    "contract_id": str(contract.id),
                    "agreement_id": str(pay_app.agreement_id),
                    "subcontractor_id": str(agreement.subcontractor_id),
                    "project_id": str(contract.project_id),
                    "included_by": user_id,
                },
                source_module="subcontractors",
            )
        return [locked[pa_id] for pa_id in wanted]

    async def exclude_payment_application(
        self,
        payment_id: uuid.UUID,
        *,
        user_id: str | None = None,
    ) -> PaymentApplication:
        """Take a pay application back out of the GC claim it was included in.

        A no-op when it is in no claim. Refused with 409 once that claim is
        past editing, because the claim's make-up is then part of the record.
        """
        pay_app = await self.payments.get_by_id(payment_id)
        if pay_app is None:
            raise HTTPException(status_code=404, detail="Payment application not found")
        claim_id = pay_app.progress_claim_id
        if claim_id is None:
            return pay_app
        claim = await PrimeContractReader(self.session).get_claim(claim_id)
        if claim is not None and claim.status not in self._CLAIM_EDITABLE_STATUSES:
            raise self._refuse(
                status.HTTP_409_CONFLICT,
                "claim_not_editable",
                f"The pay application is part of a claim that is {claim.status!r} and can no longer change.",
                claim_status=claim.status,
            )
        await self.payments.update_fields(pay_app.id, progress_claim_id=None)
        event_bus.publish_detached(
            "subcontractors.payment_application.excluded",
            {
                "payment_application_id": str(pay_app.id),
                "progress_claim_id": str(claim_id),
                "agreement_id": str(pay_app.agreement_id),
                "excluded_by": user_id,
            },
            source_module="subcontractors",
        )
        return pay_app

    async def update_payment_application_line(
        self,
        line_id: uuid.UUID,
        data: PaymentApplicationLineUpdate,
    ) -> PaymentApplicationLine:
        """Re-map one pay-application line onto a GC schedule-of-values line.

        Refused once the line's pay application sits in a GC claim that is past
        editing: moving a billed amount to another line afterwards would change
        what an approved claim says it contained.
        """
        line = await self.payment_lines.get_by_id(line_id)
        if line is None:
            raise HTTPException(status_code=404, detail="Payment application line not found")
        pay_app = await self.payments.get_by_id(line.payment_application_id)
        if pay_app is not None and pay_app.progress_claim_id is not None:
            claim = await PrimeContractReader(self.session).get_claim(pay_app.progress_claim_id)
            if claim is not None and claim.status not in self._CLAIM_EDITABLE_STATUSES:
                raise self._refuse(
                    status.HTTP_409_CONFLICT,
                    "claim_not_editable",
                    f"The line is billed on a claim that is {claim.status!r} and can no longer change.",
                    claim_status=claim.status,
                )
        fields = data.model_dump(exclude_unset=True)
        if fields.get("contract_line_id") is not None and pay_app is not None:
            agreement = await self.agreements.get_by_id(pay_app.agreement_id)
            if agreement is not None:
                await self._assert_contract_line_on_project(fields["contract_line_id"], agreement.project_id)
        if fields:
            await self.payment_lines.update_fields(line_id, **fields)
        return line

    #: A pay application past these statuses has had its quantities acted on.
    _QTY_EDITABLE_STATUSES = frozenset({"submitted", "foreman_approved"})

    async def update_payment_application_line_quantities(
        self,
        line_id: uuid.UUID,
        data: PaymentApplicationLineQuantities,
        *,
        actor_id: str | None = None,
    ) -> PaymentApplicationLine:
        """Record the claimed, assessed and certified quantity of one line.

        Open while the pay application is submitted or foreman-approved. Once
        finance has approved it, it is paid or rejected, the quantities are what
        the money was decided on and stay as they are. The change is audited.
        """
        line = await self.payment_lines.get_by_id(line_id)
        if line is None:
            raise HTTPException(status_code=404, detail="Payment application line not found")
        pay_app = await self.payments.get_by_id(line.payment_application_id)
        if pay_app is not None and pay_app.status not in self._QTY_EDITABLE_STATUSES:
            raise self._refuse(
                status.HTTP_409_CONFLICT,
                "quantities_locked",
                f"The pay application is {pay_app.status!r}; its quantities can no longer change.",
                pay_app_status=pay_app.status,
            )
        fields = {k: v for k, v in data.model_dump(exclude_unset=True).items() if v is not None}
        if not fields:
            return line
        before = {k: str(getattr(line, k)) for k in fields}
        await self.payment_lines.update_fields(line_id, **fields)
        from app.core.audit_log import log_activity  # noqa: PLC0415

        await log_activity(
            self.session,
            actor_id=actor_id,
            entity_type="subcontract_payment_line",
            entity_id=str(line_id),
            action="quantities_updated",
            module="subcontractors",
            metadata={k: {"from": before[k], "to": str(v)} for k, v in fields.items()},
        )
        refreshed = await self.payment_lines.get_by_id(line_id)
        return refreshed if refreshed is not None else line

    async def suggested_claim_lines(self, claim_id: uuid.UUID) -> dict[str, Any]:
        """Claim lines derived from the subs' approved amounts, for the preview.

        Same shape as the contracts module's populate-from-progress preview, so
        the claim page shows it in the same preview and commits it through the
        same route. Read-only.
        """
        from app.modules.subcontractors.rollup import suggest_claim_lines  # noqa: PLC0415

        claim, contract = await self._load_claim_and_contract(claim_id)
        rollup, sov_lines, claim_lines = await self._assemble_claim_rollup(claim, contract)
        items = suggest_claim_lines(rollup, sov_lines, claim_lines)
        gross = sum((item["period_completed_value"] for item in items), Decimal("0"))
        # The same retention and net arithmetic the progress preview shows,
        # so the two previews of one claim agree on what a gross implies. The
        # rate stops at the contract's agreed ceiling, as the commit's does:
        # a preview that held the full rate past it would promise less net
        # than the claim then pays.
        from app.modules.contracts.service import ContractsService  # noqa: PLC0415

        retention = await ContractsService(self.session).flat_claim_retention(contract, claim, gross)
        prior_paid = Decimal(str(await PrimeContractReader(self.session).paid_total(contract.id) or 0))
        net = max(gross - retention - prior_paid, Decimal("0"))
        return {
            "claim_id": claim.id,
            "contract_id": contract.id,
            "currency": rollup.get("currency", ""),
            "items": items,
            "skipped_unlinked": len(rollup.get("unmapped_lines", [])),
            "skipped_no_progress": 0,
            "skipped_foreign_currency": rollup.get("skipped_foreign_currency", 0),
            "gross": gross,
            "retention": retention,
            "prior_claims_total": prior_paid,
            "net_due": net,
        }

    # ── Payment certificate (hakediş) ──────────────────────────────────

    #: Pay application statuses in which its certificate may still change,
    #: and those in which the application itself no longer does.
    _HAKEDIS_EDITABLE_STATUSES = frozenset({"submitted", "foreman_approved"})
    _HAKEDIS_SETTLED_STATUSES = frozenset({"finance_approved", "paid"})

    async def _hakedis_terms(self, agreement: SubcontractAgreement) -> dict[str, Any]:
        """The certificate configuration of an agreement, in the shape contract terms have.

        The agreement's own ``metadata["hakedis"]`` first; failing that, the
        configuration of the contract it is linked to. Neither is required:
        without one the project's country decides.
        """
        own = (agreement.metadata_ or {}).get("hakedis") if isinstance(agreement.metadata_, dict) else None
        if isinstance(own, dict):
            return {"hakedis": own}
        if agreement.contract_id is not None:
            contract = await PrimeContractReader(self.session).get_contract(agreement.contract_id)
            terms = getattr(contract, "terms", None)
            if isinstance(terms, dict) and isinstance(terms.get("hakedis"), dict):
                return {"hakedis": terms["hakedis"]}
        return {}

    async def _hakedis_project(self, agreement: SubcontractAgreement) -> Any:
        from app.modules.projects.models import Project  # noqa: PLC0415

        return await self.session.get(Project, agreement.project_id) if agreement.project_id else None

    async def _hakedis_applies(self, agreement: SubcontractAgreement) -> bool:
        """Whether pay applications under this agreement have a payment certificate."""
        from app.modules.contracts import hakedis_document  # noqa: PLC0415

        project = await self._hakedis_project(agreement)
        country = str(getattr(project, "country_code", "") or "").strip().upper()
        return hakedis_document.hakedis_available(country, await self._hakedis_terms(agreement))

    async def agreement_response(self, agreement: SubcontractAgreement) -> AgreementResponse:
        """The agreement as the API returns it, saying whether it has a payment certificate."""
        response = AgreementResponse.model_validate(agreement)
        response.hakedis_available = await self._hakedis_applies(agreement)
        return response

    async def hakedis_source(
        self, payment: PaymentApplication, agreement: SubcontractAgreement, *, language: str = "tr"
    ) -> Any:
        """One pay application as the payment certificate reads it.

        A lump-sum works list with one row per work package: its planned
        value, what the applications before this one were paid on it, and what
        this one bills. Money the application's gross carries beyond its lines
        gets a row of its own, so the list totals to the gross.

        An application that finance has approved is read at its approved
        amounts, any other at its claimed ones. The applications before this
        one are every non-rejected application of the agreement that sorts
        earlier by period end, then by when it was submitted.
        """
        from app.modules.contracts import hakedis, hakedis_document  # noqa: PLC0415
        from app.modules.contracts.messages import translate as contracts_translate  # noqa: PLC0415

        settled_statuses = self._HAKEDIS_SETTLED_STATUSES
        zero = Decimal("0")

        def money(value: Any) -> Decimal:
            return Decimal(str(value or 0))

        def gross_of(application: PaymentApplication) -> Decimal:
            if application.status in settled_statuses and application.approved_gross_amount is not None:
                return money(application.approved_gross_amount)
            return money(application.gross_amount)

        def amount_of(line: PaymentApplicationLine, application: PaymentApplication) -> Decimal:
            return money(line.approved_amount if application.status in settled_statuses else line.claimed_amount)

        def order(application: PaymentApplication) -> tuple[Any, ...]:
            stamp = application.submitted_at or application.created_at
            return (
                application.period_end or date.max,
                stamp.isoformat() if stamp is not None else "",
                application.application_number or "",
                str(application.id),
            )

        siblings = [
            item
            for item in await self.payments.list_for_agreement(agreement.id)
            if item.status != "rejected" or item.id == payment.id
        ]
        earlier = sorted((item for item in siblings if order(item) < order(payment)), key=order)

        previous_by_package: dict[uuid.UUID, Decimal] = {}
        previous_outside = zero
        for item in earlier:
            billed = zero
            for line in await self.payment_lines.list_for_application(item.id):
                value = amount_of(line, item)
                billed += value
                previous_by_package[line.work_package_id] = previous_by_package.get(line.work_package_id, zero) + value
            previous_outside += max(gross_of(item) - billed, zero)

        period_by_package: dict[uuid.UUID, Decimal] = {}
        billed_now = zero
        for line in await self.payment_lines.list_for_application(payment.id):
            value = amount_of(line, payment)
            billed_now += value
            period_by_package[line.work_package_id] = period_by_package.get(line.work_package_id, zero) + value
        period_outside = max(gross_of(payment) - billed_now, zero)

        packages = await self.work_packages.list_for_agreement(agreement.id)
        planned_total = sum((money(package.planned_value) for package in packages), zero)
        hundred = Decimal("100")
        lines: list[Any] = []
        for position, package in enumerate(packages, start=1):
            planned = money(package.planned_value)
            previous = previous_by_package.get(package.id, zero)
            period = period_by_package.get(package.id, zero)
            lines.append(
                hakedis.CertificateWorkLine(
                    code=str(position),
                    description=package.name or "",
                    unit="",
                    contract_quantity=None,
                    previous_quantity=None,
                    period_quantity=None,
                    unit_price=None,
                    contract_amount=planned,
                    weight_pct=planned / planned_total * hundred if planned_total > zero else None,
                    previous_pct=previous / planned * hundred if planned > zero else None,
                    period_pct=period / planned * hundred if planned > zero else None,
                    stated_previous_amount=previous,
                    stated_period_amount=period,
                )
            )
        if previous_outside > zero or period_outside > zero:
            lines.append(
                hakedis.CertificateWorkLine(
                    code="",
                    description=contracts_translate("aia.g703.billed_not_on_a_schedule_line", locale=language),
                    unit="",
                    contract_quantity=None,
                    previous_quantity=None,
                    period_quantity=None,
                    unit_price=None,
                    contract_amount=None,
                    weight_pct=None,
                    previous_pct=None,
                    period_pct=None,
                    stated_previous_amount=previous_outside,
                    stated_period_amount=period_outside,
                )
            )

        project = await self._hakedis_project(agreement)
        subcontractor = await self.subs.get_by_id(agreement.subcontractor_id)
        settled = payment.status in settled_statuses
        tax_day = payment.period_end or (payment.submitted_at.date() if payment.submitted_at else None)
        total_value = money(agreement.total_value)
        retention = payment.approved_retention_amount if settled else payment.retention_amount
        return hakedis_document.CertificateSource(
            kind=hakedis_document.SOURCE_SUB_PAYMENT_APPLICATION,
            source_id=payment.id,
            project_id=agreement.project_id,
            reference=payment.application_number or "",
            status=payment.status,
            editable=payment.status in self._HAKEDIS_EDITABLE_STATUSES,
            settled=settled,
            country_code=str(getattr(project, "country_code", "") or "").strip().upper(),
            subdivision_code=getattr(project, "subdivision_code", None) or None,
            currency=payment.currency or agreement.currency or getattr(project, "currency", "") or "",
            flavour="lump_sum",
            position=len(earlier) + 1,
            period_start=payment.period_start,
            period_end=payment.period_end,
            tax_date=tax_day,
            project_name=str(getattr(project, "name", "") or ""),
            contract_number=str((agreement.metadata_ or {}).get("agreement_number") or ""),
            contract_title=agreement.title or "",
            employer=hakedis_document.own_company_party(),
            contractor=hakedis_document.party_from_record(subcontractor),
            lines=tuple(lines),
            retention_percent=money(agreement.retention_percent),
            terms=await self._hakedis_terms(agreement),
            # We pay the subcontractor, so we are the one withholding.
            direction="withheld_by_us",
            prior=tuple(
                hakedis_document.PriorDocument(
                    source_id=item.id,
                    reference=item.application_number or "",
                    settled=item.status in settled_statuses,
                )
                for item in earlier
            ),
            contract_value=total_value if total_value > zero else None,
            contract_start=agreement.start_date,
            contract_end=agreement.end_date,
            stored_gross=gross_of(payment),
            stored_retention=money(retention),
        )

    async def _hakedis_payment(self, payment_id: uuid.UUID) -> tuple[PaymentApplication, SubcontractAgreement]:
        """The pay application and its agreement, or 404 where there is no certificate for it."""
        from app.modules.contracts import hakedis_document  # noqa: PLC0415

        payment = await self.payments.get_by_id(payment_id)
        if payment is None:
            raise HTTPException(status_code=404, detail="Payment application not found")
        agreement = await self.agreements.get_by_id(payment.agreement_id)
        if agreement is None:
            raise HTTPException(status_code=404, detail=translate("errors.agreement_not_found", locale=get_locale()))
        if not await self._hakedis_applies(agreement):
            raise hakedis_document.not_available()
        return payment, agreement

    async def build_hakedis(self, payment_id: uuid.UUID, *, language: str = "tr") -> Any:
        """The payment certificate of one subcontractor pay application."""
        from app.modules.contracts import hakedis_document  # noqa: PLC0415

        payment, agreement = await self._hakedis_payment(payment_id)
        source = await self.hakedis_source(payment, agreement, language=language)
        return await hakedis_document.build_document(self.session, source, language=language)

    async def hakedis_view(self, payment_id: uuid.UUID, *, locale: str) -> dict[str, Any]:
        """The certificate as the screen reads it, with the findings of its rule set."""
        from app.modules.contracts import hakedis_document  # noqa: PLC0415

        document = await self.build_hakedis(payment_id, language=hakedis_document.first_language(locale))
        report = None
        if not document.frozen:
            report = await hakedis_document.run_rules(self.session, document, locale=get_locale())
        return hakedis_document.document_payload(document, locale=locale, report=report)

    async def save_hakedis_line(self, payment_id: uuid.UUID, line_key: str, data: Any, user_id: str | None) -> None:
        """Store what a person entered for one line of a pay application's certificate."""
        from app.modules.contracts import hakedis_document  # noqa: PLC0415

        payment, agreement = await self._hakedis_payment(payment_id)
        await hakedis_document.save_line(
            self.session,
            await self.hakedis_source(payment, agreement),
            line_key,
            state=data.state,
            amount=data.amount,
            pct=data.pct,
            note=data.note or "",
            user_id=user_id,
        )

    async def save_hakedis_options(self, payment_id: uuid.UUID, data: Any, user_id: str | None) -> None:
        """Store whether a pay application's certificate is the final one."""
        from app.modules.contracts import hakedis_document  # noqa: PLC0415

        payment, agreement = await self._hakedis_payment(payment_id)
        await hakedis_document.save_options(
            self.session, await self.hakedis_source(payment, agreement), is_final=data.is_final, user_id=user_id
        )

    async def save_hakedis_taxes(self, payment_id: uuid.UUID, data: Any, user_id: str) -> None:
        """Have a pay application's taxes computed on its certificate's own bases and stored."""
        from app.modules.contracts import hakedis_document  # noqa: PLC0415

        payment, agreement = await self._hakedis_payment(payment_id)
        await hakedis_document.save_taxes(
            self.session,
            await self.hakedis_source(payment, agreement),
            choices=data.choices(),
            buyer_facts=data.buyer_facts(),
            user_id=user_id,
        )

    async def certify_hakedis(
        self, payment: PaymentApplication, agreement: SubcontractAgreement, actor_id: str | None
    ) -> None:
        """Check, then freeze, the certificate of a pay application finance has just approved.

        Raises:
            HTTPException: 422 ``hakedis_not_ready`` while a line is held, a
                rule of the set fails or the taxes are not confirmed.
        """
        from app.modules.contracts import hakedis_document  # noqa: PLC0415

        source = await self.hakedis_source(payment, agreement)
        document = await hakedis_document.enforce_ready(self.session, source, locale=get_locale())
        await hakedis_document.freeze_document(self.session, source, user_id=actor_id, document=document)

    async def payment_application_project_id(self, payment_id: uuid.UUID) -> uuid.UUID | None:
        """The project a pay application belongs to, or ``None`` when there is no such application."""
        payment = await self.payments.get_by_id(payment_id)
        if payment is None:
            return None
        agreement = await self.agreements.get_by_id(payment.agreement_id)
        return agreement.project_id if agreement is not None else None

    # ── Retention ──────────────────────────────────────────────────────

    async def accrue_retention(
        self,
        agreement_id: uuid.UUID,
        amount: Decimal,
        payment_application_id: uuid.UUID | None = None,
        notes: str | None = None,
    ) -> RetentionLedger:
        entry = RetentionLedger(
            agreement_id=agreement_id,
            payment_application_id=payment_application_id,
            accrued_amount=amount,
            released_amount=Decimal("0"),
            notes=notes,
        )
        await self.retention.create(entry)
        return entry

    async def release_retention(
        self,
        agreement_id: uuid.UUID,
        amount: Decimal,
        reason: str,
    ) -> RetentionLedger:
        agreement = await self.agreements.get_by_id(agreement_id)
        if agreement is None:
            raise HTTPException(status_code=404, detail=translate("errors.agreement_not_found", locale=get_locale()))
        # Never release more than the outstanding accrued balance - releasing
        # phantom retention would push the agreement's balance negative and
        # over-pay the subcontractor.
        balance = await self.retention_balance(agreement_id)
        if amount > balance:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(f"Cannot release {amount}: exceeds the outstanding retention balance of {balance}"),
            )
        # A missing final lien waiver is a warning, not a block: the release
        # goes ahead, and the ledger row and the event say what it went ahead
        # without so the gap stays visible after the money moved.
        warnings = await self.retention_release_warnings(agreement_id)
        if warnings:
            logger.warning(
                "Retention released on agreement %s without a final lien waiver on file",
                agreement_id,
            )
        entry = RetentionLedger(
            agreement_id=agreement_id,
            payment_application_id=None,
            accrued_amount=Decimal("0"),
            released_amount=amount,
            released_at=datetime.now(UTC),
            release_reason=reason,
            notes=_NO_FINAL_WAIVER_NOTE if warnings else None,
        )
        await self.retention.create(entry)
        event_bus.publish_detached(
            "subcontractors.retention.released",
            {
                "agreement_id": str(agreement_id),
                "amount": str(amount),
                "reason": reason,
                "warnings": warnings,
            },
            source_module="subcontractors",
        )
        return entry

    async def retention_release_warnings(self, agreement_id: uuid.UUID) -> list[str]:
        """Codes for what a retention release on this agreement would go ahead without.

        Only agreements that require lien waivers are checked. For those, a
        final waiver (conditional or unconditional) filed against any of the
        agreement's own pay applications clears it; a waiver filed for another
        agreement of the same subcontractor does not.

        Returns:
            ``["no_final_lien_waiver"]`` when the waiver is missing, else ``[]``.
        """
        agreement = await self.agreements.get_by_id(agreement_id)
        if agreement is None or not getattr(agreement, "requires_lien_waiver", False):
            return []
        pay_apps = await self.payments.list_for_agreement(agreement_id)
        waivers = await self.lien_waivers.list_for_payment_apps([p.id for p in pay_apps])
        if any(w.waiver_type in _FINAL_WAIVER_TYPES for w in waivers):
            return []
        return ["no_final_lien_waiver"]

    async def retention_balance(self, agreement_id: uuid.UUID) -> Decimal:
        entries = await self.retention.list_for_agreement(agreement_id)
        accrued = sum((e.accrued_amount for e in entries), Decimal("0"))
        released = sum((e.released_amount for e in entries), Decimal("0"))
        return Decimal(accrued) - Decimal(released)

    # ── Rating ─────────────────────────────────────────────────────────

    async def update_rating(
        self,
        data: RatingCreate,
        events: dict[str, Any] | None = None,
    ) -> SubcontractorRating:
        await self.get_subcontractor(data.subcontractor_id)

        # If `events` are provided, recompute scores from them; else use
        # explicit fields from the payload.
        if events:
            rating = compute_rating(events)
            quality = rating.quality_score
            hse = rating.hse_score
            schedule = rating.schedule_score
            cost = rating.cost_score
            overall = rating.overall_score
            basis = rating.basis | (data.basis or {})
        else:
            quality = data.quality_score
            hse = data.hse_score
            schedule = data.schedule_score
            cost = data.cost_score
            overall = _clamp(
                Decimal(str(quality)) * DEFAULT_RATING_WEIGHTS["quality"]
                + Decimal(str(hse)) * DEFAULT_RATING_WEIGHTS["hse"]
                + Decimal(str(schedule)) * DEFAULT_RATING_WEIGHTS["schedule"]
                + Decimal(str(cost)) * DEFAULT_RATING_WEIGHTS["cost"]
            )
            basis = data.basis

        existing = await self.ratings.get_for_period(data.subcontractor_id, data.period)
        if existing is not None:
            await self.ratings.update_fields(
                existing.id,
                quality_score=quality,
                hse_score=hse,
                schedule_score=schedule,
                cost_score=cost,
                overall_score=overall,
                basis=basis,
            )
            await self.session.refresh(existing)
            entity = existing
        else:
            entity = SubcontractorRating(
                subcontractor_id=data.subcontractor_id,
                period=data.period,
                quality_score=quality,
                hse_score=hse,
                schedule_score=schedule,
                cost_score=cost,
                overall_score=overall,
                basis=basis,
            )
            await self.ratings.create(entity)

        # Roll-up onto the subcontractor itself.
        await self.subs.update_fields(data.subcontractor_id, rating_score=overall)
        # Reload the rating created/updated above so the response reflects the
        # roll-up just written to the subcontractor, instead of lazy-loading it
        # mid-serialise and raising MissingGreenlet.
        await self.session.refresh(entity)
        return entity

    # ── Dashboard ──────────────────────────────────────────────────────

    async def dashboard(
        self,
        sub_id: uuid.UUID,
        *,
        today: date | None = None,
        visible_project_ids: set[uuid.UUID] | None = None,
    ) -> SubcontractorDashboard:
        sub = await self.get_subcontractor(sub_id)
        agreements = await self.agreements.list_for_subcontractor(sub_id)
        # ``None`` counts every agreement; a set keeps the figures to the
        # projects the caller can open.
        if visible_project_ids is not None:
            agreements = [a for a in agreements if a.project_id in visible_project_ids]
        active_agreements = sum(1 for a in agreements if a.status == "active")

        # R5: collapse N+1 - single COUNT over all of this sub's agreements
        # and a single SUM(GROUP BY) over the retention ledger. Old code
        # fired 2 queries per agreement; for a sub with 30 agreements that
        # was 60 round-trips per dashboard hit.
        agreement_ids = [a.id for a in agreements]
        count_batched = getattr(self.payments, "count_open_for_agreements", None)
        if count_batched is not None:
            open_payments = await count_batched(agreement_ids)
        else:
            open_payments = 0
            for ag in agreements:
                payments = await self.payments.list_for_agreement(ag.id)
                open_payments += sum(
                    1
                    for p in payments
                    if p.status
                    in (
                        "submitted",
                        "foreman_approved",
                        "finance_approved",
                    )
                )
        # Money correctness: each SubcontractAgreement carries its OWN
        # currency, so retention balances must be grouped by currency rather
        # than blended into one scalar. ``pending_retention`` is kept for
        # back-compat (only meaningful when all agreements share a currency),
        # and ``retention_by_currency`` carries the per-currency breakdown.
        # A blank/unknown currency is bucketed under "" - never silently
        # treated as a hardcoded "EUR" default.
        agreement_currency: dict[uuid.UUID, str] = {a.id: (a.currency or "") for a in agreements}
        retention_by_currency: dict[str, Decimal] = {}

        def _add_retention(currency: str, value: Decimal) -> None:
            retention_by_currency[currency] = retention_by_currency.get(currency, Decimal("0")) + value

        balance_batched = getattr(self.retention, "balance_for_agreements", None)
        if balance_batched is not None:
            balances = await balance_batched(agreement_ids)
            pending_retention = Decimal("0")
            for ag_id, (accrued, released) in balances.items():
                bal = Decimal(accrued) - Decimal(released)
                pending_retention += bal
                _add_retention(agreement_currency.get(ag_id, ""), bal)
        else:
            pending_retention = Decimal("0")
            for ag in agreements:
                bal = await self.retention_balance(ag.id)
                pending_retention += bal
                _add_retention(ag.currency or "", bal)

        # Sort the breakdown deterministically (by currency code) so the
        # response is stable across calls. ``mixed_currency`` flags that the
        # scalar ``pending_retention`` blends >1 distinct currency and so
        # must not be presented as a meaningful total.
        retention_breakdown = [
            CurrencyAmount(currency=cur, amount=amt) for cur, amt in sorted(retention_by_currency.items())
        ]
        mixed_currency = len(retention_by_currency) > 1

        ref = today or date.today()
        certs = await self.certs.list_by_subcontractor(sub_id)
        expired = sum(1 for c in certs if c.valid_until is not None and c.valid_until < ref)
        expiring_soon = sum(
            1
            for c in certs
            if c.valid_until is not None and ref <= c.valid_until <= (ref + timedelta(days=60)) and not c.revoked
        )
        block = next_payment_blocked(certs, today=ref)

        return SubcontractorDashboard(
            subcontractor_id=sub.id,
            legal_name=sub.legal_name,
            prequalification_status=sub.prequalification_status,
            rating_score=sub.rating_score,
            active_agreements=active_agreements,
            open_payment_applications=open_payments,
            pending_retention=pending_retention,
            pending_retention_by_currency=retention_breakdown,
            mixed_currency=mixed_currency,
            expired_certificates=expired,
            expiring_soon_certificates=expiring_soon,
            blocked=block.blocked,
            block_reasons=block.reasons,
        )

    # ── SOV (Schedule of Values) ───────────────────────────────────────

    async def sov_summary(self, agreement_id: uuid.UUID) -> SOVSummaryResponse:
        """Build a Schedule-of-Values rollup for a subcontract agreement.

        For each work package under the agreement, sums the claimed /
        certified / approved amounts across every payment-application line
        that targets it. ``remaining = planned_value - approved_to_date``.

        The buyer (GC) uses this view to track progress payments against
        the master agreement and ensure they don't over-pay relative to
        physical completion.
        """
        agreement = await self.agreements.get_by_id(agreement_id)
        if agreement is None:
            raise HTTPException(status_code=404, detail=translate("errors.agreement_not_found", locale=get_locale()))

        work_packages = await self.work_packages.list_for_agreement(agreement_id)
        payment_apps = await self.payments.list_for_agreement(agreement_id)
        # Pull all lines for every PA in one pass.
        line_index: dict[uuid.UUID, list[Any]] = {wp.id: [] for wp in work_packages}
        for pa in payment_apps:
            lines = await self.payment_lines.list_for_application(pa.id)
            for line in lines:
                line_index.setdefault(line.work_package_id, []).append(line)

        rows: list[SOVRow] = []
        totals = {
            "planned_value": Decimal("0"),
            "claimed_to_date": Decimal("0"),
            "certified_to_date": Decimal("0"),
            "approved_to_date": Decimal("0"),
            "remaining": Decimal("0"),
        }
        for wp in work_packages:
            claimed = sum(
                (Decimal(line.claimed_amount or 0) for line in line_index.get(wp.id, [])),
                Decimal("0"),
            )
            certified = sum(
                (Decimal(line.certified_amount or 0) for line in line_index.get(wp.id, [])),
                Decimal("0"),
            )
            approved = sum(
                (Decimal(line.approved_amount or 0) for line in line_index.get(wp.id, [])),
                Decimal("0"),
            )
            planned = Decimal(wp.planned_value or 0)
            remaining = planned - approved
            if remaining < 0:
                remaining = Decimal("0")
            rows.append(
                SOVRow(
                    work_package_id=wp.id,
                    name=wp.name,
                    planned_value=planned,
                    completion_percent=Decimal(wp.completion_percent or 0),
                    claimed_to_date=claimed,
                    certified_to_date=certified,
                    approved_to_date=approved,
                    remaining=remaining,
                    status=wp.status,
                )
            )
            totals["planned_value"] += planned
            totals["claimed_to_date"] += claimed
            totals["certified_to_date"] += certified
            totals["approved_to_date"] += approved
            totals["remaining"] += remaining

        return SOVSummaryResponse(
            agreement_id=agreement.id,
            subcontractor_id=agreement.subcontractor_id,
            project_id=agreement.project_id,
            total_value=Decimal(agreement.total_value or 0),
            currency=agreement.currency or "",
            rows=rows,
            totals=totals,
        )

    # ── Rating bump from cross-module event ────────────────────────────

    async def bump_rating_from_event(
        self,
        subcontractor_id: uuid.UUID,
        kind: str,
        *,
        period: str | None = None,
    ) -> SubcontractorRating | None:
        """Recompute a subcontractor's rating after an event.

        ``kind`` is one of:
            ``ncr``         - +1 NCR for the current month
            ``hse``         - +1 HSE incident for the current month
            ``schedule``    - +1 schedule-deviation day
            ``cost_over``   - +1 cost-variance percent point

        Looks up the current period's rating row (or creates it), increments
        the relevant counter recorded in ``basis``, and recomputes the
        weighted overall score via :func:`compute_rating`.

        Returns the new rating row, or ``None`` if the subcontractor does
        not exist (silently - we don't want to block upstream events on a
        deleted-sub edge case).
        """
        sub = await self.subs.get_by_id(subcontractor_id)
        if sub is None:
            return None

        period_str = period or date.today().strftime("%Y-%m")
        existing = await self.ratings.get_for_period(subcontractor_id, period_str)

        # Pull prior basis or seed an empty one. ``basis`` is a JSON column
        # that can carry user-supplied values (via `update_rating`), so coerce
        # defensively - a poisoned counter must not 500 the event subscriber.
        def _basis_int(value: Any) -> int:
            try:
                return int(Decimal(str(value))) if value not in (None, "") else 0
            except (InvalidOperation, ValueError, TypeError):
                return 0

        def _basis_decimal(value: Any) -> Decimal:
            try:
                return Decimal(str(value)) if value not in (None, "") else Decimal("0")
            except (InvalidOperation, ValueError, TypeError):
                return Decimal("0")

        basis = dict(existing.basis or {}) if existing is not None else {}
        ncr_count = _basis_int(basis.get("ncr_count"))
        hse_incidents = _basis_int(basis.get("hse_incidents"))
        schedule_dev = _basis_int(basis.get("schedule_deviations_days"))
        cost_var = _basis_decimal(basis.get("cost_variance_percent"))

        if kind == "ncr":
            ncr_count += 1
        elif kind == "hse":
            hse_incidents += 1
        elif kind == "schedule":
            schedule_dev += 1
        elif kind == "cost_over":
            cost_var += Decimal("1")
        else:
            return existing

        events = {
            "ncr_count": ncr_count,
            "hse_incidents": hse_incidents,
            "schedule_deviations_days": schedule_dev,
            "cost_variance_percent": cost_var,
        }
        rating = compute_rating(events)

        if existing is not None:
            await self.ratings.update_fields(
                existing.id,
                quality_score=rating.quality_score,
                hse_score=rating.hse_score,
                schedule_score=rating.schedule_score,
                cost_score=rating.cost_score,
                overall_score=rating.overall_score,
                basis=rating.basis,
            )
            await self.session.refresh(existing)
            entity = existing
        else:
            entity = SubcontractorRating(
                subcontractor_id=subcontractor_id,
                period=period_str,
                quality_score=rating.quality_score,
                hse_score=rating.hse_score,
                schedule_score=rating.schedule_score,
                cost_score=rating.cost_score,
                overall_score=rating.overall_score,
                basis=rating.basis,
            )
            await self.ratings.create(entity)

        await self.subs.update_fields(subcontractor_id, rating_score=rating.overall_score)
        event_bus.publish_detached(
            "subcontractors.rating.updated",
            {
                "subcontractor_id": str(subcontractor_id),
                "period": period_str,
                "overall_score": str(rating.overall_score),
                "trigger": kind,
            },
            source_module="subcontractors",
        )
        return entity

    # ── Prequalification read model (TOP-30 #20) ───────────────────────

    async def prequal_view(self, sub_id: uuid.UUID) -> dict[str, Any]:
        """Build the current prequalification state for a subcontractor.

        Returns the persisted questionnaire + score plus a freshly recomputed
        answer-key score and the list of still-unanswered required questions,
        so the UI can render the form and the reviewer panel from one read.
        """
        sub = await self.get_subcontractor(sub_id)
        answers = sub.prequal_questionnaire or {}
        missing = validate_questionnaire(answers) if answers else []
        computed = compute_prequal_score(answers) if answers else None
        return {
            "subcontractor_id": sub.id,
            "prequalification_status": sub.prequalification_status,
            "prequal_score": sub.prequal_score,
            "prequal_questionnaire": sub.prequal_questionnaire,
            "prequal_completed_at": sub.prequal_completed_at,
            "is_blocked": bool(sub.is_blocked),
            "blocked_reason": sub.blocked_reason,
            "missing_required": missing,
            "computed_score": computed,
            "approval_threshold": PREQUAL_APPROVAL_THRESHOLD,
        }

    # ── Monthly rating rollup (TOP-30 #20) ─────────────────────────────

    async def compute_monthly_rating(
        self,
        subcontractor_id: uuid.UUID,
        period: str,
    ) -> SubcontractorRating | None:
        """Recompute and persist a subcontractor's rating for ``period``.

        ``period`` is a ``YYYY-MM`` string. The compute is the authoritative
        monthly rollup behind the cron / admin trigger. It combines two
        signal sources and takes the larger of the two per metric so neither
        a dropped event nor an un-landed cross-lane column undercounts:

        1. The counters already accumulated on the period's rating ``basis``
           by the event subscribers (``bump_rating_from_event``) - the live,
           low-latency path that is fully in this module's lane.
        2. A direct count of source rows for the period where the cross-lane
           linkage columns exist (``oe_ncr_ncr.responsible_subcontractor_id``,
           ``oe_safety_incident.responsible_subcontractor_id``, schedule
           slips on ``oe_schedule_activity.assigned_subcontractor_id``). When
           those columns are absent (the owning lanes have not shipped them
           yet) the direct count contributes zero and the event path stands
           alone - so this method is correct today and forward-compatible.

        The rollup is idempotent: it upserts the single
        ``(subcontractor_id, period)`` row (DB-unique), so a double-compute of
        the same month produces the same authoritative figures rather than a
        duplicate row (TC-10). Emits ``subcontractors.rating.updated``.

        Returns the rating row, or ``None`` if the subcontractor is unknown.
        """
        sub = await self.subs.get_by_id(subcontractor_id)
        if sub is None:
            return None

        existing = await self.ratings.get_for_period(subcontractor_id, period)

        def _basis_int(value: Any) -> int:
            try:
                return int(Decimal(str(value))) if value not in (None, "") else 0
            except (InvalidOperation, ValueError, TypeError):
                return 0

        accumulated = dict(existing.basis or {}) if existing is not None else {}
        ncr_acc = _basis_int(accumulated.get("ncr_count"))
        hse_acc = _basis_int(accumulated.get("hse_incidents"))
        sched_acc = _basis_int(accumulated.get("schedule_deviations_days"))

        direct = await self._count_source_events(subcontractor_id, period)

        events = {
            "ncr_count": max(ncr_acc, direct["ncr_count"]),
            "hse_incidents": max(hse_acc, direct["hse_incidents"]),
            "schedule_deviations_days": max(sched_acc, direct["schedule_deviations_days"]),
            # Cost variance has no cross-lane source row yet - carry whatever
            # the event path accumulated (kept as a string in basis).
            "cost_variance_percent": accumulated.get("cost_variance_percent") or 0,
        }
        rating = compute_rating(events)
        # Record where each metric came from for auditability.
        rating.basis["sources"] = {
            "ncr_count": {"event": ncr_acc, "direct": direct["ncr_count"]},
            "hse_incidents": {"event": hse_acc, "direct": direct["hse_incidents"]},
            "schedule_deviations_days": {
                "event": sched_acc,
                "direct": direct["schedule_deviations_days"],
            },
        }

        if existing is not None:
            await self.ratings.update_fields(
                existing.id,
                quality_score=rating.quality_score,
                hse_score=rating.hse_score,
                schedule_score=rating.schedule_score,
                cost_score=rating.cost_score,
                overall_score=rating.overall_score,
                basis=rating.basis,
            )
            await self.session.refresh(existing)
            entity = existing
        else:
            entity = SubcontractorRating(
                subcontractor_id=subcontractor_id,
                period=period,
                quality_score=rating.quality_score,
                hse_score=rating.hse_score,
                schedule_score=rating.schedule_score,
                cost_score=rating.cost_score,
                overall_score=rating.overall_score,
                basis=rating.basis,
            )
            try:
                await self.ratings.create(entity)
            except IntegrityError:
                # Two computes raced past the read-then-write check above and
                # both tried to INSERT the same (sub, period). The unique
                # constraint rejected the loser; reload the winner and update
                # it so the result is still the authoritative recompute.
                await self.session.rollback()
                existing = await self.ratings.get_for_period(subcontractor_id, period)
                if existing is None:
                    raise
                await self.ratings.update_fields(
                    existing.id,
                    quality_score=rating.quality_score,
                    hse_score=rating.hse_score,
                    schedule_score=rating.schedule_score,
                    cost_score=rating.cost_score,
                    overall_score=rating.overall_score,
                    basis=rating.basis,
                )
                await self.session.refresh(existing)
                entity = existing

        await self.subs.update_fields(subcontractor_id, rating_score=rating.overall_score)
        await self.session.refresh(entity)
        event_bus.publish_detached(
            "subcontractors.rating.updated",
            {
                "subcontractor_id": str(subcontractor_id),
                "period": period,
                "overall_score": str(rating.overall_score),
                "basis": rating.basis,
                "trigger": "monthly_compute",
            },
            source_module="subcontractors",
        )
        return entity

    async def _count_source_events(
        self,
        subcontractor_id: uuid.UUID,
        period: str,
    ) -> dict[str, int]:
        """Count NCR / HSE / schedule-slip source rows for the period.

        Reads the cross-lane source tables directly via raw SQL, guarded by
        runtime column reflection so a missing linkage column (owning lane has
        not shipped it) degrades to a zero count rather than erroring. The
        result feeds :meth:`compute_monthly_rating`. Counting failures never
        propagate - the event-accumulated basis remains the floor.
        """
        zero = {"ncr_count": 0, "hse_incidents": 0, "schedule_deviations_days": 0}
        # Pure-logic / stub sessions (unit tests) have no real connection;
        # bail out cleanly so the event path is used.
        run_sync = getattr(self.session, "run_sync", None)
        if run_sync is None:
            return dict(zero)

        try:
            from sqlalchemy import inspect as _sa_inspect

            def _columns(sync_conn: Any, table: str) -> set[str]:
                insp = _sa_inspect(sync_conn)
                if table not in set(insp.get_table_names()):
                    return set()
                return {c["name"] for c in insp.get_columns(table)}

            conn = await self.session.connection()
            ncr_cols = await conn.run_sync(_columns, "oe_ncr_ncr")
            safety_cols = await conn.run_sync(_columns, "oe_safety_incident")
            sched_cols = await conn.run_sync(_columns, "oe_schedule_activity")
        except Exception:  # noqa: BLE001 - reflection must never break the rollup
            logger.debug("compute_monthly_rating: column reflection failed", exc_info=True)
            return dict(zero)

        result = dict(zero)
        sub_str = str(subcontractor_id)
        like = f"{period}%"  # created_at::text starts with YYYY-MM

        # NCR - one row per non-conformance attributed to this sub in the month.
        if "responsible_subcontractor_id" in ncr_cols:
            result["ncr_count"] = await self._scalar_count(
                "oe_ncr_ncr",
                sub_str,
                like,
                sub_col="responsible_subcontractor_id",
            )
        # Safety incidents.
        if "responsible_subcontractor_id" in safety_cols:
            result["hse_incidents"] = await self._scalar_count(
                "oe_safety_incident",
                sub_str,
                like,
                sub_col="responsible_subcontractor_id",
            )
        # Schedule slips - activities assigned to this sub that finished late
        # (negative total float) within the month.
        if "assigned_subcontractor_id" in sched_cols:
            extra = ""
            if "total_float" in sched_cols:
                extra = " AND total_float IS NOT NULL AND total_float < 0"
            result["schedule_deviations_days"] = await self._scalar_count(
                "oe_schedule_activity",
                sub_str,
                like,
                sub_col="assigned_subcontractor_id",
                extra_where=extra,
            )
        return result

    async def _scalar_count(
        self,
        table: str,
        subcontractor_id: str,
        period_like: str,
        *,
        sub_col: str,
        extra_where: str = "",
    ) -> int:
        """Run a guarded ``COUNT(*)`` for one source table; 0 on any error.

        ``table`` and ``sub_col`` are internal allow-listed identifiers (never
        user input), so interpolating them into the SQL is safe; the values
        bind as parameters.
        """
        from sqlalchemy import text as _text

        sql = _text(
            f"SELECT COUNT(*) FROM {table} "  # noqa: S608 - identifiers are internal constants
            f"WHERE {sub_col} = :sid AND CAST(created_at AS TEXT) LIKE :period{extra_where}"
        )
        try:
            value = (await self.session.execute(sql, {"sid": subcontractor_id, "period": period_like})).scalar_one()
            return int(value or 0)
        except Exception:  # noqa: BLE001
            logger.debug("compute_monthly_rating: count on %s failed", table, exc_info=True)
            return 0

    # ── Wave 4 / T12 - construction management platform style prequal + insurance ─

    async def submit_prequal(
        self,
        sub_id: uuid.UUID,
        questionnaire_data: dict[str, Any],
        score: int | None = None,
        *,
        require_complete: bool = False,
    ) -> Subcontractor:
        """Persist a questionnaire payload + computed/explicit score.

        If ``score`` is ``None`` the service derives a value from the
        questionnaire answers via :func:`compute_prequal_score`, which scores
        the canonical question spec by an answer key (correct / total * 100)
        and falls back to the generic any-yes/no scorer for third-party
        questionnaires whose keys it does not recognise.

        When ``require_complete`` is true every REQUIRED question must carry
        a recognisable yes/no answer, otherwise a 400 is raised naming the
        missing keys (TC-14). The default is false so a partial draft can be
        saved and iterated on from the UI.

        ``prequal_completed_at`` is stamped to UTC now and rolls up onto
        the subcontractor row for cheap list-view rendering.
        """
        await self.get_subcontractor(sub_id)
        if require_complete:
            missing = validate_questionnaire(questionnaire_data)
            if missing:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail={
                        "code": "incomplete_questionnaire",
                        "message": "Required questions are unanswered.",
                        "missing": missing,
                    },
                )
        computed = score if score is not None else compute_prequal_score(questionnaire_data)
        completed_at = datetime.now(UTC)
        await self.subs.update_fields(
            sub_id,
            prequal_questionnaire=questionnaire_data,
            prequal_score=computed,
            prequal_completed_at=completed_at,
        )
        event_bus.publish_detached(
            "subcontractors.prequal.submitted",
            {
                "subcontractor_id": str(sub_id),
                "score": computed,
            },
            source_module="subcontractors",
        )
        # Re-fetch so the response carries the freshly written values
        # rather than the stale pre-update row.
        return await self.get_subcontractor(sub_id)

    async def flag_expiring_insurance(
        self,
        days_ahead: int = 30,
        *,
        today: date | None = None,
    ) -> list[Subcontractor]:
        """Return subcontractors with insurance expiring within ``days_ahead``.

        Past-expiry rows are also surfaced - once expired the cert keeps
        showing on the report until the sub re-uploads. Subs whose
        ``insurance_expiry_date`` is NULL are NOT surfaced here (use a
        separate "missing insurance" report for that - emitting both in
        one list would conflate two distinct workflows).

        Emits ``subcontractors.insurance.expiring`` per flagged sub so
        notifications / digest queues can fan out per-sub.
        """
        ref = today or date.today()
        upper_bound = ref + timedelta(days=max(0, days_ahead))
        rows = await self.subs.list_with_insurance_expiry_within(
            upper_bound=upper_bound,
        )
        for sub in rows:
            event_bus.publish_detached(
                "subcontractors.insurance.expiring",
                {
                    "subcontractor_id": str(sub.id),
                    "legal_name": sub.legal_name,
                    "insurance_expiry_date": (
                        sub.insurance_expiry_date.isoformat() if sub.insurance_expiry_date else None
                    ),
                    "days_until_expiry": (
                        (sub.insurance_expiry_date - ref).days if sub.insurance_expiry_date else None
                    ),
                },
                source_module="subcontractors",
            )
        return rows

    async def block_subcontractor(
        self,
        sub_id: uuid.UUID,
        reason: str,
        by_user_id: str | None = None,
    ) -> Subcontractor:
        """Hard-block a subcontractor from bidding / payment.

        Sets ``is_blocked=True`` and stores the human-readable
        ``blocked_reason``. The reason is required so audit logs and the
        UI can surface "why" without spelunking through the event bus.
        """
        await self.get_subcontractor(sub_id)
        await self.subs.update_fields(
            sub_id,
            is_blocked=True,
            blocked_reason=reason,
        )
        event_bus.publish_detached(
            "subcontractors.blocked",
            {
                "subcontractor_id": str(sub_id),
                "reason": reason,
                "by_user_id": by_user_id,
            },
            source_module="subcontractors",
        )
        return await self.get_subcontractor(sub_id)

    async def unblock_subcontractor(
        self,
        sub_id: uuid.UUID,
        by_user_id: str | None = None,
    ) -> Subcontractor:
        """Clear the block flag + reason on a subcontractor."""
        await self.get_subcontractor(sub_id)
        await self.subs.update_fields(
            sub_id,
            is_blocked=False,
            blocked_reason=None,
        )
        event_bus.publish_detached(
            "subcontractors.unblocked",
            {
                "subcontractor_id": str(sub_id),
                "by_user_id": by_user_id,
            },
            source_module="subcontractors",
        )
        return await self.get_subcontractor(sub_id)


# ── Prequal score helper ─────────────────────────────────────────────────


# ── Structured prequalification questionnaire (TOP-30 #20) ───────────────────
#
# The default questionnaire shipped with the platform. Each entry is the
# question key, whether it is required, and the answer that scores a point
# (``expected``). Real GCs author their own questionnaires; this canonical set
# keeps the feature working out of the box and gives the validator / scorer a
# deterministic shape to score against.
#
# ``expected`` semantics: a "positive" question (license current?) scores when
# answered "yes"; a "negative" question (open HSE incidents?) scores when
# answered "no". This mirrors the frontend PrequalModal question set so the
# client-side preview score matches the server-trusted score.


@dataclass(frozen=True)
class PrequalQuestion:
    """One question in a prequalification questionnaire spec."""

    key: str
    required: bool
    expected: str  # "yes" or "no" - the answer that scores a point


DEFAULT_PREQUAL_QUESTIONS: tuple[PrequalQuestion, ...] = (
    PrequalQuestion("license_current", required=True, expected="yes"),
    PrequalQuestion("wcb_coverage", required=True, expected="yes"),
    PrequalQuestion("insurance_current", required=True, expected="yes"),
    PrequalQuestion("safety_program", required=True, expected="yes"),
    PrequalQuestion("references_available", required=True, expected="yes"),
    PrequalQuestion("financial_statements", required=True, expected="yes"),
    PrequalQuestion("has_open_incidents", required=True, expected="no"),
    PrequalQuestion("has_unpaid_liens", required=True, expected="no"),
)

# Default approval threshold for the structured scorer. A prequalification at or
# above this score is eligible to be auto-flagged for approval; below it the
# reviewer must approve explicitly. Kept as a module constant so the route layer
# and the tests share one source of truth.
PREQUAL_APPROVAL_THRESHOLD: int = 70


def _normalise_yes_no(value: Any) -> str | None:
    """Coerce a free-form answer to ``"yes"`` / ``"no"`` / ``None``.

    ``None`` means "not a recognisable yes/no answer" (unanswered or a
    scale/text answer that the structured scorer cannot evaluate).
    """
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, str):
        normalised = value.strip().lower()
        if normalised in _PREQUAL_TRUTHY:
            return "yes"
        if normalised in _PREQUAL_NEGATIVE:
            return "no"
    return None


def validate_questionnaire(
    answers: dict[str, Any],
    questions: tuple[PrequalQuestion, ...] = DEFAULT_PREQUAL_QUESTIONS,
) -> list[str]:
    """Return the list of missing / unanswered REQUIRED question keys.

    A required question is satisfied when its answer normalises to a
    recognisable yes/no value. An empty list means the questionnaire is
    complete and scoreable; a non-empty list drives a 400 at the route
    boundary (TC-14).
    """
    missing: list[str] = []
    for q in questions:
        if not q.required:
            continue
        if _normalise_yes_no(answers.get(q.key)) is None:
            missing.append(q.key)
    return missing


def compute_prequal_score(
    answers: dict[str, Any],
    questions: tuple[PrequalQuestion, ...] = DEFAULT_PREQUAL_QUESTIONS,
) -> int:
    """Score a structured questionnaire against an answer key, 0-100.

    Score = correct_answers / total_questions * 100, rounded to the nearest
    integer. A "correct" answer is one that matches the question's
    ``expected`` value (yes for positive questions, no for negative ones).
    Unanswered / unrecognised answers count as incorrect - they do not
    shrink the denominator, so leaving questions blank lowers the score
    rather than inflating it.

    Example (TC-1): 6 of 8 questions correct -> 6 / 8 * 100 = 75.

    Falls back to the generic any-yes/no scorer when none of the spec's
    keys appear in ``answers`` (a custom questionnaire the platform does
    not know the answer key for).
    """
    if not questions:
        return _compute_prequal_score(answers)
    known = sum(1 for q in questions if q.key in answers)
    if known == 0:
        # The submitted answers don't use the canonical spec at all - score
        # generically so a third-party questionnaire still produces a value.
        return _compute_prequal_score(answers)
    correct = 0
    for q in questions:
        if _normalise_yes_no(answers.get(q.key)) == q.expected:
            correct += 1
    return int(round((correct / len(questions)) * 100))


_PREQUAL_TRUTHY: frozenset[str] = frozenset(
    {
        "yes",
        "true",
        "y",
        "1",
        "ok",
        "pass",
        "passed",
        "compliant",
    }
)
_PREQUAL_NEGATIVE: frozenset[str] = frozenset(
    {
        "no",
        "false",
        "n",
        "0",
        "fail",
        "failed",
        "non-compliant",
        "noncompliant",
    }
)


def _compute_prequal_score(answers: dict[str, Any]) -> int:
    """Generic Yes/No questionnaire scorer.

    Walks every value in the answers dict; truthy strings (``"yes"`` /
    ``"true"``) and Python ``True`` count as 1, negative strings
    (``"no"`` / ``"false"``) and Python ``False`` count as 0; anything
    else (numeric scales, text answers) is ignored so it doesn't poison
    the denominator. If no recognisable Yes/No answers exist the score
    is 0 - better than dividing by zero.
    """
    yes = 0
    counted = 0
    for value in answers.values():
        if isinstance(value, bool):
            counted += 1
            if value:
                yes += 1
            continue
        if isinstance(value, str):
            normalised = value.strip().lower()
            if normalised in _PREQUAL_TRUTHY:
                counted += 1
                yes += 1
                continue
            if normalised in _PREQUAL_NEGATIVE:
                counted += 1
                continue
        # Numeric / non-Yes-No answers are intentionally skipped so a
        # mixed questionnaire (some scales, some Yes/No) doesn't double-
        # count the scale slots as zeros.
    if counted == 0:
        return 0
    return int(round((yes / counted) * 100))


async def _payment_application_project(session: AsyncSession, source_id: uuid.UUID) -> uuid.UUID | None:
    """The project that owns a pay application, for the statutory tax lines."""
    return await SubcontractorService(session).payment_application_project_id(source_id)


def register_payment_application_as_tax_source() -> bool:
    """Tell the tax module that a subcontractor pay application belongs to this module.

    The statutory tax lines are filed on a document by its id and refuse every
    kind of document nobody has claimed, so without this the taxes of a pay
    application can be neither stored nor read. The tax module is optional:
    where it is absent there are no tax lines to guard and ``False`` is
    returned.
    """
    try:
        from app.modules.tax_withholding.source_owners import register_source_owner  # noqa: PLC0415
    except ModuleNotFoundError as exc:
        if exc.name not in {"app.modules.tax_withholding", "app.modules.tax_withholding.source_owners"}:
            raise
        logger.info("subcontractors: no tax module on this install, pay applications not registered as a tax source")
        return False
    register_source_owner("sub_payment_application", _payment_application_project)
    return True
