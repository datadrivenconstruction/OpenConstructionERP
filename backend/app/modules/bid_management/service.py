# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠Bid Management service - business logic, state machines, pure helpers.

The pure helpers (``compute_*`` / ``validate_*`` / ``rank_*`` /
``recommend_*``) operate on plain dataclass-like objects (anything with
the right attribute names) and have no I/O - they are easy to unit test
without a database. The :class:`BidManagementService` wraps them with
persistence and event emission.
"""

from __future__ import annotations

import logging
import statistics
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.event_effects import bid_award_key
from app.core.events import event_bus, publish_after_commit
from app.core.i18n import get_locale
from app.core.json_merge import merge_metadata
from app.core.unit_conversion import display_unit_for
from app.core.validation.engine import ValidationReport, validation_engine
from app.core.validation.messages import translate
from app.modules.bid_management.award_selection import select_awarded_submission
from app.modules.bid_management.models import (
    BidAward,
    BidComparison,
    Bidder,
    BidInvitation,
    BidLeveling,
    BidLevelingPlug,
    BidPackage,
    BidPackageLineItem,
    BidQA,
    BidRejection,
    BidSubmission,
    BidSubmissionLine,
)
from app.modules.bid_management.plugs import Plug, compute_plugs, plug_summary
from app.modules.bid_management.repository import (
    BidAwardRepository,
    BidComparisonRepository,
    BidderRepository,
    BidInvitationRepository,
    BidLevelingRepository,
    BidPackageLineItemRepository,
    BidPackageRepository,
    BidQARepository,
    BidRejectionRepository,
    BidSubmissionLineRepository,
    BidSubmissionRepository,
)
from app.modules.bid_management.schemas import (
    BidAwardCreate,
    BidAwardUpdate,
    BidComparisonCreate,
    BidComparisonUpdate,
    BidderCreate,
    BidderUpdate,
    BidInvitationCreate,
    BidInvitationUpdate,
    BidLevelingPlugSet,
    BidPackageCreate,
    BidPackageLineItemCreate,
    BidPackageLineItemUpdate,
    BidPackageLinesFromBOQ,
    BidPackageUpdate,
    BidQAAnswer,
    BidQACreate,
    BidQAUpdate,
    BidRejectionCreate,
    BidRejectionUpdate,
    BidSubmissionCreate,
    BidSubmissionLineCreate,
    BidSubmissionLineUpdate,
    BidSubmissionUpdate,
    SubmissionAnalyticsResponse,
)

logger = logging.getLogger(__name__)


# ── State machine definitions ─────────────────────────────────────────────


PACKAGE_TRANSITIONS: dict[str, set[str]] = {
    "draft": {"published", "cancelled"},
    "published": {"open", "cancelled"},
    "open": {"closed", "cancelled"},
    "closed": {"awarded", "cancelled"},
    "awarded": set(),
    "cancelled": set(),
}

#: Package states in which the contest is decided. A bid on a package in one of
#: these is frozen: it cannot be edited, withdrawn or deleted
#: (``_assert_submission_mutable``).
DECIDED_PACKAGE_STATES: frozenset[str] = frozenset({"awarded", "cancelled"})

#: Package states in which a NEW bid may be recorded: the tender window, from
#: publication until the package is closed. A draft package has not gone out to
#: bidders yet, and closing a package ends the bidding so the bids can be
#: levelled and one awarded; a bid recorded after that would enter a contest
#: that is already being decided. The decided states are outside it as well, so
#: ``record_submission`` reads this set alone.
OPEN_FOR_SUBMISSION_STATES: frozenset[str] = frozenset({"published", "open"})

INVITATION_TRANSITIONS: dict[str, set[str]] = {
    "pending": {"sent", "expired"},
    "sent": {"opened", "declined", "submitted", "expired"},
    "opened": {"submitted", "declined", "expired"},
    "submitted": set(),
    "declined": set(),
    "expired": set(),
}


def allowed_package_transitions(current: str) -> set[str]:
    """Return the set of legal next statuses for a package."""
    return PACKAGE_TRANSITIONS.get(current, set())


def allowed_invitation_transitions(current: str) -> set[str]:
    """Return the set of legal next statuses for an invitation."""
    return INVITATION_TRANSITIONS.get(current, set())


# ── Pure helpers ──────────────────────────────────────────────────────────


def _to_decimal(value: Any) -> Decimal:
    """Coerce DB / schema scalars to :class:`Decimal`. Empty/None -> 0."""
    if value is None or value == "":
        return Decimal("0")
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def compute_submission_total(lines: list[Any]) -> Decimal:
    """Sum of ``unit_price * quantity_priced`` across all lines.

    Lines may be ORM objects, Pydantic models, or anything else with the
    right attribute names - only attribute access is used.
    """
    total = Decimal("0")
    for line in lines:
        unit = _to_decimal(getattr(line, "unit_price", 0))
        qty = _to_decimal(getattr(line, "quantity_priced", 0))
        total += unit * qty
    return total.quantize(Decimal("0.01"))


def compute_completeness_score(submission_lines: list[Any], package_lines: list[Any]) -> Decimal:
    """Return percentage (0-100) of *mandatory* lines that are priced.

    A line is considered "priced" if a matching submission line exists
    AND its ``unit_price`` (or ``total_price``) is non-zero.
    """
    mandatory = [ln for ln in package_lines if getattr(ln, "is_mandatory", True)]
    if not mandatory:
        return Decimal("100.00")

    priced_ids: set[uuid.UUID] = set()
    for line in submission_lines:
        unit = _to_decimal(getattr(line, "unit_price", 0))
        total_price = _to_decimal(getattr(line, "total_price", 0))
        if unit > 0 or total_price > 0:
            line_item_id = getattr(line, "line_item_id", None)
            if line_item_id is not None:
                priced_ids.add(line_item_id)

    mandatory_ids = {ln.id for ln in mandatory}  # type: ignore[arg-type]
    matched = mandatory_ids & priced_ids
    pct = (Decimal(len(matched)) / Decimal(len(mandatory_ids))) * Decimal("100")
    return pct.quantize(Decimal("0.01"))


def _parse_iso(dt_str: str | None) -> datetime | None:
    if not dt_str:
        return None
    try:
        # Tolerate trailing Z
        normalized = dt_str.replace("Z", "+00:00")
        parsed = datetime.fromisoformat(normalized)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        return parsed
    except (TypeError, ValueError):
        return None


def _parse_deadline(dt_str: str | None) -> datetime | None:
    """A submission deadline as an instant; a date-only value (the form sends one) runs to the end of that day."""
    parsed = _parse_iso(dt_str)
    if parsed is not None and dt_str and "T" not in dt_str.upper() and ":" not in dt_str:
        return parsed.replace(hour=23, minute=59, second=59, microsecond=999999)
    return parsed


def validate_submission_pre_open(
    submission: Any,
    package: Any,
    submission_lines: list[Any],
    package_lines: list[Any],
    *,
    now: datetime,
) -> tuple[bool, list[str]]:
    """Validate a submission *before* the bid-opening event.

    Returns ``(is_valid, errors)``. Errors are human-readable codes:
        - "submission_after_deadline"
        - "missing_mandatory_line:<line_code>"
        - "currency_mismatch"
        - "zero_total"
    """
    errors: list[str] = []

    deadline = _parse_deadline(getattr(package, "submission_deadline", None))
    submitted_at = _parse_iso(getattr(submission, "submitted_at", None))
    if deadline is not None and submitted_at is not None and submitted_at > deadline:
        errors.append("submission_after_deadline")

    package_currency = (getattr(package, "currency", "") or "").strip().upper()
    submission_currency = (getattr(submission, "currency", "") or "").strip().upper()
    if not package_currency or not submission_currency or package_currency != submission_currency:
        errors.append("currency_mismatch")

    priced_line_ids = {
        getattr(line, "line_item_id", None)
        for line in submission_lines
        if _to_decimal(getattr(line, "unit_price", 0)) > 0 or _to_decimal(getattr(line, "total_price", 0)) > 0
    }

    for line in package_lines:
        if not getattr(line, "is_mandatory", True):
            continue
        if getattr(line, "id", None) not in priced_line_ids:
            code = getattr(line, "code", str(getattr(line, "id", "?")))
            errors.append(f"missing_mandatory_line:{code}")

    total = compute_submission_total(submission_lines)
    if total <= Decimal("0"):
        errors.append("zero_total")

    return (len(errors) == 0, errors)


def validate_late_submission(submission: Any, package: Any, *, grace_minutes: int = 0) -> bool:
    """Return True if the submission is late (beyond deadline + grace)."""
    deadline = _parse_deadline(getattr(package, "submission_deadline", None))
    submitted_at = _parse_iso(getattr(submission, "submitted_at", None))
    if deadline is None or submitted_at is None:
        return False
    from datetime import timedelta

    return submitted_at > (deadline + timedelta(minutes=grace_minutes))


def normalize_submission_for_leveling(
    submission: Any,
    package: Any,
    *,
    exclusion_penalty_pct: Decimal = Decimal("5"),
    qualification_penalty_pct: Decimal = Decimal("2"),
) -> Decimal:
    """Adjust a raw total by applying penalties for each declared exclusion
    or qualification.

    Penalties are expressed as percentage of the raw total, applied
    additively. The default rule of thumb (5% per exclusion, 2% per
    qualification) matches the contract-comparison conventions used by
    public procurement guidelines.
    """
    raw_total = _to_decimal(getattr(submission, "total_amount", 0))
    exclusions = getattr(submission, "exclusions", []) or []
    qualifications = getattr(submission, "qualifications", []) or []

    exclusion_count = Decimal(len(exclusions))
    qualification_count = Decimal(len(qualifications))

    penalty = (
        raw_total * (exclusion_penalty_pct / Decimal("100")) * exclusion_count
        + raw_total * (qualification_penalty_pct / Decimal("100")) * qualification_count
    )
    normalized = raw_total + penalty
    return normalized.quantize(Decimal("0.01"))


def rank_bids(levelings: list[Any]) -> list[Any]:
    """Sort by ``total_score`` desc (tie-break ``normalized_total`` asc),
    assign ``rank`` (1-based). Mutates and returns the input list for
    chainability.
    """

    def _key(row: Any) -> tuple[Decimal, Decimal]:
        # Higher total_score is better; lower normalized_total is the
        # tie-breaker. Wrap with -score so ``sorted`` ascending DTRT.
        score = _to_decimal(getattr(row, "total_score", 0))
        normalized = _to_decimal(getattr(row, "normalized_total", 0))
        return (-score, normalized)

    levelings.sort(key=_key)
    for idx, row in enumerate(levelings, start=1):
        row.rank = idx
    return levelings


def recommend_bidder(
    comparison: Any,
    levelings: list[Any],
    bidders: list[Any],
) -> Bidder | None:
    """Pick the bidder of rank 1 from the supplied levelings.

    Tie-break: when two rows share the same score, the one with the
    earliest submission wins. ``recommend_bidder`` does not query the DB -
    callers pass the relevant rows in.
    """
    if not levelings:
        return None

    rank_one = [row for row in levelings if getattr(row, "rank", 0) == 1]
    if not rank_one:
        # Levelings haven't been ranked yet - pick the top by score.
        top_score = max(_to_decimal(getattr(r, "total_score", 0)) for r in levelings)
        rank_one = [r for r in levelings if _to_decimal(getattr(r, "total_score", 0)) == top_score]

    bidder_lookup = {b.id: b for b in bidders}  # type: ignore[arg-type]
    chosen = rank_one[0]
    return bidder_lookup.get(getattr(chosen, "bidder_id", None))


def detect_bid_outliers(
    submissions: list[Any],
    sigma_threshold: Decimal | float | int | str = Decimal("2"),
) -> dict[str, Any]:
    """Flag submissions outside ±N·σ of the mean total amount.

    Returns a dict with the underlying mean / σ + per-submission flag.
    ``low_outliers`` are likely scope-misunderstanding bids; ``high_outliers``
    are conservative or padded.  Public procurement guidance (e.g. EU Dir
    2014/24 Art 69 abnormally-low-tender screen) typically uses ±2σ.

    Pure: no DB.
    """
    threshold = Decimal(str(sigma_threshold or 0))
    totals: list[Decimal] = []
    for s in submissions:
        amt = _to_decimal(getattr(s, "total_amount", 0))
        if amt > 0:
            totals.append(amt)
    if len(totals) < 2:
        return {
            "mean": Decimal("0"),
            "std_dev": Decimal("0"),
            "low_threshold": Decimal("0"),
            "high_threshold": Decimal("0"),
            "low_outliers": [],
            "high_outliers": [],
            "sigma_threshold": threshold,
        }
    mean = sum(totals, Decimal("0")) / Decimal(len(totals))
    # Population standard deviation (matches statistics.pstdev rounding).
    variance = sum(((t - mean) ** 2 for t in totals), Decimal("0")) / Decimal(len(totals))
    # Decimal lacks sqrt; iterate Newton's method for stability.
    if variance > 0:
        x = variance
        for _ in range(40):
            x = (x + variance / x) / Decimal("2")
        sigma = x
    else:
        sigma = Decimal("0")
    low_thr = mean - threshold * sigma
    high_thr = mean + threshold * sigma
    low_outliers: list[Any] = []
    high_outliers: list[Any] = []
    for s in submissions:
        amt = _to_decimal(getattr(s, "total_amount", 0))
        if amt <= 0:
            continue
        sid = str(getattr(s, "id", "") or "")
        if amt < low_thr:
            low_outliers.append({"id": sid, "total_amount": amt})
        elif amt > high_thr:
            high_outliers.append({"id": sid, "total_amount": amt})
    q = Decimal("0.01")
    return {
        "mean": mean.quantize(q),
        "std_dev": sigma.quantize(q),
        "low_threshold": low_thr.quantize(q),
        "high_threshold": high_thr.quantize(q),
        "low_outliers": low_outliers,
        "high_outliers": high_outliers,
        "sigma_threshold": threshold,
    }


def compute_bid_summary(submissions: list[Any]) -> dict[str, Any]:
    """Aggregate stats across a list of submissions.

    Returns a dict ready to drop into :class:`SubmissionAnalyticsResponse`.

    The headline price statistics (min, max, average, std dev) run over the
    valid submissions only. A submission that failed bid opening (late,
    incomplete, currency mismatch, zero total), or was withdrawn or
    disqualified afterwards, carries ``is_valid=False`` and is held out of
    the price maths, the same way the leveling matrix and the award already
    hold it out. Otherwise a disqualified low bid still sets the lowest
    price the tender board shows. The two exclusion counters are disjoint and
    both reported, never conflated:

    * ``excluded_invalid_count``: submissions with ``is_valid=False``,
      whatever their currency. Always ``count - valid_count``.
    * ``excluded_off_currency``: valid priced submissions in a currency
      other than the reporting one.

    ``count``, ``completeness_avg``, ``valid_count`` and ``late_count`` stay
    over the full set, so the reader can tell "min of 5" from "min of 5
    where 2 were thrown out".
    """
    valid_subs = [s for s in submissions if getattr(s, "is_valid", False)]
    valid_count = len(valid_subs)
    excluded_invalid_count = len(submissions) - valid_count

    # Group positive bid totals of the VALID bids by currency so we never blend
    # (e.g. EUR vs JPY) into one min/max/avg. The dominant currency (most
    # priced valid bids) is the reporting currency; valid bids in any other
    # currency are excluded from the price stats and counted separately - the
    # FX-never-blend rule the tendering leveling path also enforces. The vote
    # runs over the valid bids only, so a rejected bid cannot decide the
    # currency label stamped on the bids that remain. completeness / late are
    # currency-agnostic so they stay over the full set.
    totals_by_currency: dict[str, list[Decimal]] = {}
    for s in valid_subs:
        amt = _to_decimal(getattr(s, "total_amount", 0))
        if amt <= 0:
            continue
        cur = (getattr(s, "currency", "") or "").strip().upper()
        totals_by_currency.setdefault(cur, []).append(amt)

    report_currency = ""
    totals: list[Decimal] = []
    if totals_by_currency:
        # Dominant currency = the one with the most priced bids (max() returns
        # the first maximal key, i.e. stable over insertion order on ties).
        report_currency = max(totals_by_currency, key=lambda c: len(totals_by_currency[c]))
        totals = totals_by_currency[report_currency]
    excluded_off_currency = sum(len(v) for c, v in totals_by_currency.items() if c != report_currency)

    completeness = [float(_to_decimal(getattr(s, "completeness_score", 0))) for s in submissions]
    late_count = sum(1 for s in submissions if getattr(s, "open_after_deadline", False))

    if totals:
        count = Decimal(len(totals))
        avg = sum(totals, Decimal("0")) / count
        sd = (sum(((x - avg) ** 2 for x in totals), Decimal("0")) / count).sqrt() if len(totals) > 1 else Decimal("0")
        cents = Decimal("0.01")
        result_min: Decimal | None = min(totals).quantize(cents)
        result_max: Decimal | None = max(totals).quantize(cents)
        result_avg: Decimal | None = avg.quantize(cents)
        result_sd: Decimal | None = sd.quantize(cents)
    else:
        result_min = result_max = result_avg = result_sd = None

    comp_avg: Decimal | None = (
        Decimal(str(statistics.mean(completeness))).quantize(Decimal("0.01")) if completeness else None
    )

    return {
        "count": len(submissions),
        "min": result_min,
        "max": result_max,
        "average": result_avg,
        "std_dev": result_sd,
        "completeness_avg": comp_avg,
        "valid_count": valid_count,
        "late_count": late_count,
        "excluded_invalid_count": excluded_invalid_count,
        "currency": report_currency,
        "excluded_off_currency": excluded_off_currency,
        "mixed_currency": excluded_off_currency > 0,
    }


# ── International bid-comparison helpers (pure, no DB) ─────────────────────
#
# These helpers extend the analytics above with the side-by-side comparison
# functions a bid reviewer needs anywhere in the world. Design rules that keep
# them safe for every market:
#   * No hardcoded currency, tax rate, unit or locale. The reporting currency
#     is always the dominant one in the data, never assumed.
#   * Money stays Decimal-exact and is never summed across different currency
#     codes. Off-currency bids are excluded from price maths and counted so a
#     mixed-currency field is visible, never silently blended.
#   * Division by zero, empty and single-bid inputs return well-defined values
#     (usually ``None`` fields with a zero count), never NaN, inf or a crash.
#   * A negative bid total is impossible in the real world, so it is rejected
#     up front as a clean ``ValueError`` rather than skewing an average.


def _group_totals_by_currency(submissions: list[Any]) -> dict[str, list[tuple[Any, Decimal]]]:
    """Group positive-total submissions by upper-cased currency code.

    Returns ``{currency: [(submission, amount), ...]}``. Zero totals are
    skipped (an un-priced bid carries no comparable amount). A negative total
    is invalid input and raises :class:`ValueError` with a clear message.
    """
    grouped: dict[str, list[tuple[Any, Decimal]]] = {}
    for s in submissions:
        amt = _to_decimal(getattr(s, "total_amount", 0))
        if amt < 0:
            raise ValueError("bid total_amount cannot be negative")
        if amt <= 0:
            continue
        cur = (getattr(s, "currency", "") or "").strip().upper()
        grouped.setdefault(cur, []).append((s, amt))
    return grouped


def _dominant_currency(
    grouped: dict[str, list[tuple[Any, Decimal]]],
) -> tuple[str, list[tuple[Any, Decimal]], int]:
    """Pick the reporting currency (most priced bids) and count the rest.

    Returns ``(currency, kept_rows, excluded_off_currency)``. On empty input
    returns ``("", [], 0)``. Ties resolve to the first maximal key, which is
    stable over insertion order.
    """
    if not grouped:
        return ("", [], 0)
    report = max(grouped, key=lambda c: len(grouped[c]))
    kept = grouped[report]
    excluded = sum(len(v) for c, v in grouped.items() if c != report)
    return (report, kept, excluded)


def _labelled_currency_vote(
    grouped: dict[str, list[tuple[Any, Decimal]]],
) -> tuple[str, set[Any], int]:
    """Pick the reporting currency from the labelled bids and name the rest.

    ``BidSubmission.currency`` is ``nullable=False, default=""``, so an
    unlabelled bid carries an *unknown* currency rather than a different one.
    It therefore neither votes for the reporting currency nor counts as
    off-currency: calling a bid foreign because nobody recorded its currency is
    a stronger claim than the data supports, and it lets the unlabelled bids
    outvote the one bidder who did say.

    Returns ``(currency, off_currency_bidder_ids, off_currency_count)``. The
    ids are the *complement* - only bidders positively identified as carrying a
    different code. A bid absent from ``grouped`` entirely (an un-priced bid,
    whose header total is zero) is left alone rather than dropped, so a caller
    filtering on this set can narrow the field but never silently empty it.

    Pure: no DB.
    """
    labelled = {code: rows for code, rows in grouped.items() if code}
    if not labelled:
        return ("", set(), 0)
    report = max(labelled, key=lambda c: len(labelled[c]))
    off_rows = [row for code, rows in labelled.items() if code != report for row in rows]
    off_ids = {getattr(sub, "bidder_id", None) for sub, _ in off_rows}
    off_ids.discard(None)
    return (report, off_ids, len(off_rows))


def _drop_off_currency_cells(
    matrix: dict[str, Any],
    off_currency_bidder_ids: set[Any],
) -> tuple[dict[str, Any], int]:
    """Copy ``matrix`` without the cells of the named off-currency bidders.

    Returns ``(filtered_matrix, dropped_cell_count)``. The input is never
    mutated: the leveling view and the parity analytics read the same matrix
    and only the latter is filtered, so leveling keeps showing every bid in its
    own currency while the parity maths stays inside one.

    Pure: no DB.
    """
    if not off_currency_bidder_ids:
        return (matrix, 0)
    dropped = 0
    rows_out: list[dict[str, Any]] = []
    for row in matrix.get("rows", []) or []:
        cells = row.get("cells", []) or []
        kept_cells = [c for c in cells if c.get("bidder_id") not in off_currency_bidder_ids]
        dropped += len(cells) - len(kept_cells)
        rows_out.append({**row, "cells": kept_cells})
    filtered = {**matrix, "rows": rows_out}
    ids = list(matrix.get("bidder_ids") or [])
    names = list(matrix.get("bidder_names") or [])
    if ids:
        keep = [i for i, b in enumerate(ids) if b not in off_currency_bidder_ids]
        filtered["bidder_ids"] = [ids[i] for i in keep]
        filtered["bidder_names"] = [names[i] if i < len(names) else "" for i in keep]
    return (filtered, dropped)


def compute_price_spread(submissions: list[Any]) -> dict[str, Any]:
    """Price spread of a bid field: lowest, median and highest in one currency.

    "Price spread" is simply how far apart the bids are. A wide spread means
    the bidders read the scope very differently and the numbers deserve a
    second look. Stats are computed in the dominant currency only; bids in any
    other currency are excluded and counted so the field is never blended.

    Empty or all-off-currency input returns ``None`` price fields with a zero
    count. ``spread_pct`` guards against a zero lowest bid.
    """
    q = Decimal("0.01")
    _currency, kept, excluded = _dominant_currency(_group_totals_by_currency(submissions))
    empty = {
        "currency": _currency,
        "count": len(kept),
        "min": None,
        "median": None,
        "max": None,
        "spread": None,
        "spread_pct": None,
        "excluded_off_currency": excluded,
        "mixed_currency": excluded > 0,
    }
    if not kept:
        return empty
    amounts = sorted(amt for _, amt in kept)
    n = len(amounts)
    mid = n // 2
    median = amounts[mid] if n % 2 == 1 else (amounts[mid - 1] + amounts[mid]) / Decimal("2")
    low = amounts[0]
    high = amounts[-1]
    spread = high - low
    spread_pct = (spread / low * Decimal("100")) if low > 0 else Decimal("0")
    return {
        "currency": _currency,
        "count": n,
        "min": low.quantize(q),
        "median": median.quantize(q),
        "max": high.quantize(q),
        "spread": spread.quantize(q),
        "spread_pct": spread_pct.quantize(q),
        "excluded_off_currency": excluded,
        "mixed_currency": excluded > 0,
    }


def normalize_bids_for_comparison(submissions: list[Any]) -> dict[str, Any]:
    """Put every bid on the same footing against the lowest bid.

    Each returned row shows the bid total, the amount it sits above the lowest
    bid, the percent above the lowest, and an index where the lowest bid is
    100. That makes a field of bids comparable at a glance without blending
    currencies: only the dominant currency is normalized, the rest are counted
    as excluded. Rows are sorted cheapest first.

    Empty or all-off-currency input returns an empty ``rows`` list and a
    ``None`` ``lowest``. All percentages guard against a zero lowest bid.
    """
    q = Decimal("0.01")
    currency, kept, excluded = _dominant_currency(_group_totals_by_currency(submissions))
    if not kept:
        return {
            "currency": currency,
            "count": 0,
            "lowest": None,
            "rows": [],
            "excluded_off_currency": excluded,
            "mixed_currency": excluded > 0,
        }
    lowest = min(amt for _, amt in kept)
    rows: list[dict[str, Any]] = []
    for s, amt in kept:
        above = amt - lowest
        pct_above = (above / lowest * Decimal("100")) if lowest > 0 else Decimal("0")
        index = (amt / lowest * Decimal("100")) if lowest > 0 else Decimal("100")
        rows.append(
            {
                "submission_id": str(getattr(s, "id", "") or ""),
                "bidder_id": getattr(s, "bidder_id", None),
                "total_amount": amt.quantize(q),
                "amount_above_lowest": above.quantize(q),
                "pct_above_lowest": pct_above.quantize(q),
                "index_vs_lowest": index.quantize(q),
            }
        )
    rows.sort(key=lambda r: r["total_amount"])
    return {
        "currency": currency,
        "count": len(rows),
        "lowest": lowest.quantize(q),
        "rows": rows,
        "excluded_off_currency": excluded,
        "mixed_currency": excluded > 0,
    }


def flag_abnormally_low_bids(
    submissions: list[Any],
    threshold_pct: Decimal | float | int | str = Decimal("15"),
) -> dict[str, Any]:
    """Flag bids that sit more than ``threshold_pct`` below the field average.

    This is the abnormally-low-tender screen used across public procurement: a
    bid far under the average of the field may signal a scope misunderstanding
    and usually warrants a written explanation from the bidder before any
    award. The threshold is a plain percentage of the average, so it fits any
    market and currency. It differs from :func:`detect_bid_outliers`, which
    uses a statistical sigma band; this one is the simpler, contract-style
    "X percent below the average" rule.

    Needs at least two priced bids in one currency to have a field to compare
    against; fewer returns an empty ``flagged`` list. A negative threshold is
    rejected as a clean ``ValueError``.
    """
    q = Decimal("0.01")
    threshold = Decimal(str(threshold_pct or 0))
    if threshold < 0:
        raise ValueError("threshold_pct cannot be negative")
    currency, kept, excluded = _dominant_currency(_group_totals_by_currency(submissions))
    base = {
        "currency": currency,
        "count": len(kept),
        "average": None,
        "threshold_pct": threshold,
        "threshold_amount": None,
        "flagged": [],
        "excluded_off_currency": excluded,
        "mixed_currency": excluded > 0,
    }
    if len(kept) < 2:
        return base
    amounts = [amt for _, amt in kept]
    average = sum(amounts, Decimal("0")) / Decimal(len(amounts))
    threshold_amount = average * (Decimal("1") - threshold / Decimal("100"))
    flagged: list[dict[str, Any]] = []
    for s, amt in kept:
        if amt < threshold_amount:
            shortfall = average - amt
            pct_below = (shortfall / average * Decimal("100")) if average > 0 else Decimal("0")
            flagged.append(
                {
                    "submission_id": str(getattr(s, "id", "") or ""),
                    "bidder_id": getattr(s, "bidder_id", None),
                    "total_amount": amt.quantize(q),
                    "pct_below_average": pct_below.quantize(q),
                }
            )
    base["average"] = average.quantize(q)
    base["threshold_amount"] = threshold_amount.quantize(q)
    base["flagged"] = flagged
    return base


def compute_bid_coverage(package_lines: list[Any], submission_lines: list[Any]) -> dict[str, Any]:
    """Coverage of one bid: which scope lines it actually priced, and the gap.

    Coverage answers "did this bidder price everything we asked for?". A line
    counts as priced when a matching submission line carries a non-zero unit or
    total price. The result lists the codes of any un-priced lines (the
    coverage gap) so a reviewer sees exactly what was left out, and flags
    whether any missing line was mandatory.

    A package with no lines returns 100 percent coverage with an empty gap
    (there is nothing to price), which keeps the percentage well defined.
    """
    q = Decimal("0.01")
    priced_ids: set[Any] = set()
    for line in submission_lines:
        unit = _to_decimal(getattr(line, "unit_price", 0))
        total_price = _to_decimal(getattr(line, "total_price", 0))
        if unit > 0 or total_price > 0:
            lid = getattr(line, "line_item_id", None)
            if lid is not None:
                priced_ids.add(lid)

    total = len(package_lines)
    if total == 0:
        return {
            "total_lines": 0,
            "priced_lines": 0,
            "coverage_pct": Decimal("100.00"),
            "missing_line_ids": [],
            "missing_line_codes": [],
            "mandatory_gap": False,
        }

    priced = 0
    missing_ids: list[Any] = []
    missing_codes: list[str] = []
    mandatory_gap = False
    for line in package_lines:
        lid = getattr(line, "id", None)
        if lid in priced_ids:
            priced += 1
            continue
        missing_ids.append(lid)
        missing_codes.append(getattr(line, "code", "") or str(lid))
        if getattr(line, "is_mandatory", True):
            mandatory_gap = True

    coverage = (Decimal(priced) / Decimal(total) * Decimal("100")).quantize(q)
    return {
        "total_lines": total,
        "priced_lines": priced,
        "coverage_pct": coverage,
        "missing_line_ids": missing_ids,
        "missing_line_codes": missing_codes,
        "mandatory_gap": mandatory_gap,
    }


def explain_award_recommendation(
    recommended_bidder: Any,
    levelings: list[Any],
    bidders: list[Any],
    *,
    currency: str = "",
) -> dict[str, Any]:
    """Explain, numbers first, why one bidder is the recommended award.

    Returns the winner name, its rank and scores, the size of the field, and
    the gap to the next-best normalized total, plus a one-paragraph plain
    summary. Exposing these numbers keeps the decision auditable: a user can
    see the winner really is rank 1 and by how much. Pure, no DB.

    When there is no recommended bidder or no leveling rows, the summary says
    so plainly and the numeric fields stay ``None``.
    """
    q = Decimal("0.01")
    empty = {
        "summary": "No bid meets the award criteria yet.",
        "bidder_id": None,
        "company_name": "",
        "rank": None,
        "total_score": None,
        "normalized_total": None,
        "field_size": len(levelings),
        "gap_to_next": None,
        "pct_ahead_of_next": None,
        "currency": (currency or "").strip().upper(),
    }
    if recommended_bidder is None or not levelings:
        return empty

    bidder_id = getattr(recommended_bidder, "id", None)
    company_name = getattr(recommended_bidder, "company_name", "") or ""
    winner_row = next(
        (r for r in levelings if getattr(r, "bidder_id", None) == bidder_id),
        None,
    )
    if winner_row is None:
        return {**empty, "bidder_id": bidder_id, "company_name": company_name}

    rank = int(getattr(winner_row, "rank", 0) or 0)
    total_score = _to_decimal(getattr(winner_row, "total_score", 0))
    normalized_total = _to_decimal(getattr(winner_row, "normalized_total", 0))

    # Next-best row = the one immediately behind the winner by normalized total
    # (lower is better), so the gap reflects what the runner-up would have cost.
    others = [
        _to_decimal(getattr(r, "normalized_total", 0)) for r in levelings if getattr(r, "bidder_id", None) != bidder_id
    ]
    gap_to_next: Decimal | None = None
    pct_ahead_of_next: Decimal | None = None
    if others:
        next_best = min(others)
        gap_to_next = (next_best - normalized_total).quantize(q)
        if normalized_total > 0:
            pct_ahead_of_next = ((next_best - normalized_total) / normalized_total * Decimal("100")).quantize(q)

    cur = (currency or "").strip().upper()
    cur_label = f" {cur}" if cur else ""
    parts = [
        f"Recommended {company_name or 'this bidder'}: rank {rank} of {len(levelings)}",
        f"total score {total_score.quantize(q)}",
        f"normalized total {normalized_total.quantize(q)}{cur_label}",
    ]
    if gap_to_next is not None:
        parts.append(f"ahead of the next bid by {gap_to_next}{cur_label}")
    summary = ", ".join(parts) + "."

    return {
        "summary": summary,
        "bidder_id": bidder_id,
        "company_name": company_name,
        "rank": rank,
        "total_score": total_score.quantize(q),
        "normalized_total": normalized_total.quantize(q),
        "field_size": len(levelings),
        "gap_to_next": gap_to_next,
        "pct_ahead_of_next": pct_ahead_of_next,
        "currency": cur,
    }


# One-line, plain-language definitions of the bid-analysis concepts this module
# exposes. Kept deliberately short and jargon-free so a site engineer or
# estimator anywhere can understand a result in a few seconds. World-applicable
# wording: no currency, standard or region is assumed.
_BID_CONCEPTS: dict[str, str] = {
    "bid_leveling": (
        "Bid leveling puts every bid on the same basis, adjusting for exclusions and "
        "qualifications, so you compare like for like instead of raw headline prices."
    ),
    "coverage": (
        "Coverage is the share of the scope lines a bidder actually priced. Full coverage "
        "means nothing in the request was left blank."
    ),
    "coverage_gap": (
        "A coverage gap is a scope line a bidder did not price. Each gap is a hidden cost "
        "you may have to carry or re-tender later."
    ),
    "price_spread": (
        "Price spread is how far apart the bids are, from lowest to highest. A wide spread "
        "usually means the bidders understood the scope differently."
    ),
    "abnormally_low": (
        "An abnormally low bid sits well below the average of the field. It can be a great "
        "price or a misread of the scope, so it is worth a written explanation before award."
    ),
    "outlier": (
        "An outlier is a bid that stands far away from the rest of the field, high or low, "
        "beyond normal variation, and is worth checking before you rely on it."
    ),
    "normalized_comparison": (
        "A normalized comparison indexes every bid against the lowest one, showing how much "
        "more each bid costs in percent, so a mixed field is easy to read at a glance."
    ),
}


def explain_bid_concept(concept: str) -> str:
    """Return a one-line plain-language definition of a bid-analysis concept.

    Known concepts: ``bid_leveling``, ``coverage``, ``coverage_gap``,
    ``price_spread``, ``abnormally_low``, ``outlier``,
    ``normalized_comparison``. Lookup is case-insensitive. An unknown concept
    raises :class:`ValueError` listing the valid keys, so a caller never gets a
    silent empty string.
    """
    key = (concept or "").strip().lower()
    try:
        return _BID_CONCEPTS[key]
    except KeyError:
        known = ", ".join(sorted(_BID_CONCEPTS))
        raise ValueError(f"unknown bid concept {concept!r}; known concepts: {known}") from None


# ── Orchestration service ─────────────────────────────────────────────────


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


class BidManagementService:
    """Coordinates the bid_management workflow."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.package_repo = BidPackageRepository(session)
        self.line_repo = BidPackageLineItemRepository(session)
        self.invitation_repo = BidInvitationRepository(session)
        self.bidder_repo = BidderRepository(session)
        self.submission_repo = BidSubmissionRepository(session)
        self.submission_line_repo = BidSubmissionLineRepository(session)
        self.qa_repo = BidQARepository(session)
        self.comparison_repo = BidComparisonRepository(session)
        self.leveling_repo = BidLevelingRepository(session)
        self.award_repo = BidAwardRepository(session)
        self.rejection_repo = BidRejectionRepository(session)

    # ── Packages ──────────────────────────────────────────────────────

    async def create_package(self, data: BidPackageCreate, user_id: str | None = None) -> BidPackage:
        currency = self._require_package_currency(data.currency)
        existing = await self.package_repo.get_by_code(data.code)
        if existing is not None:
            raise HTTPException(status_code=409, detail="Package code already exists")
        await self._require_tender_package_in_project(data.tender_id, data.project_id)

        package = BidPackage(
            project_id=data.project_id,
            tender_id=data.tender_id,
            code=data.code,
            title=data.title,
            scope_description=data.scope_description,
            instructions_to_bidders=data.instructions_to_bidders,
            submission_deadline=data.submission_deadline,
            decision_due_by=data.decision_due_by,
            currency=currency,
            total_budget_estimate=str(data.total_budget_estimate),
            status=data.status,
            confidentiality_level=data.confidentiality_level,
            package_type=data.package_type,
            created_by=user_id,
            metadata_=data.metadata,
            boq_id=data.boq_id,
            legal_entity_id=data.legal_entity_id,
            cost_line_ids=data.cost_line_ids,
            evaluation_method=data.evaluation_method,
            require_full_scope=data.require_full_scope,
        )
        return await self.package_repo.create(package)

    async def _require_tender_package_in_project(self, tender_id: uuid.UUID | None, project_id: uuid.UUID) -> None:
        """``tender_id`` names a ``tendering.TenderPackage`` (``oe_tendering_package``) of the same project.

        The column is a plain UUID without a foreign key (the modules stay
        decoupled), so nothing else stops a dangling or foreign id. The award
        bridge keys its idempotency on it (``events.py``): an id of another
        project's tender package would make that project's award skip this
        project's contract.
        """
        if tender_id is None:
            return
        from app.modules.tendering.models import TenderPackage  # noqa: PLC0415

        tender = await self.session.get(TenderPackage, tender_id)
        if tender is None or tender.project_id != project_id:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"code": "tender_package_not_found", "message": "Tender package not found in this project."},
            )

    async def get_package(self, package_id: uuid.UUID) -> BidPackage:
        package = await self.package_repo.get_by_id(package_id)
        if package is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Bid package not found")
        return package

    async def list_packages(
        self,
        project_id: uuid.UUID,
        *,
        offset: int = 0,
        limit: int = 50,
        status_filter: str | None = None,
    ) -> tuple[list[BidPackage], int]:
        return await self.package_repo.list_for_project(project_id, offset=offset, limit=limit, status=status_filter)

    async def update_package(self, package_id: uuid.UUID, data: BidPackageUpdate) -> BidPackage:
        package = await self.get_package(package_id)
        fields: dict[str, Any] = data.model_dump(exclude_unset=True)
        if fields.get("tender_id") is not None:
            await self._require_tender_package_in_project(fields["tender_id"], package.project_id)
        if "currency" in fields:
            fields["currency"] = self._require_package_currency(fields["currency"])
        if fields.get("package_type") not in (None, package.package_type) and package.status == "awarded":
            # The award already committed as one kind; switching would orphan that commitment.
            raise HTTPException(status_code=409, detail="The package type cannot change after award")
        # Lifecycle status is owned by the state machine. A generic PATCH
        # must not be able to jump (e.g. draft → awarded) bypassing the
        # transition guards, timestamp stamping, auto-rejections and
        # events. Status changes go through the dedicated endpoints
        # (publish / open-bids / close / cancel / award).
        new_status = fields.pop("status", None)
        if new_status is not None and new_status != package.status:
            if new_status not in allowed_package_transitions(package.status):
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"Illegal transition: {package.status} -> "
                        f"{new_status}. Use the lifecycle endpoints "
                        f"(publish/open-bids/close/cancel/award)."
                    ),
                )
            raise HTTPException(
                status_code=409,
                detail=(
                    "Package status cannot be changed via PATCH - use "
                    "the lifecycle endpoints "
                    "(publish/open-bids/close/cancel/award)."
                ),
            )
        if "metadata" in fields:
            _incoming = fields.pop("metadata")
            fields["metadata_"] = (
                merge_metadata(getattr(package, "metadata_", None), _incoming)
                if isinstance(_incoming, dict)
                else _incoming
            )
        if "total_budget_estimate" in fields and fields["total_budget_estimate"] is not None:
            fields["total_budget_estimate"] = str(fields["total_budget_estimate"])
        if not fields:
            return package
        await self.package_repo.update_fields(package_id, **fields)
        await self.session.refresh(package)
        return package

    async def delete_package(self, package_id: uuid.UUID) -> None:
        """Delete a package with everything under it.

        Raises:
            HTTPException 404: Package not found.
            HTTPException 409: The package is awarded or cancelled. Every child
                row cascades on ``package_id``, so deleting it would take the
                frozen bids and the award with it.
        """
        package = await self.get_package(package_id)
        if package.status in DECIDED_PACKAGE_STATES:
            raise HTTPException(
                status_code=409,
                detail=f"Package is '{package.status}' and can no longer be deleted",
            )
        await self.package_repo.delete(package_id)

    async def _assert_package_parts_deletable(self, package_id: uuid.UUID, what: str) -> None:
        """Refuse removing a line item, bidder or invitation of a decided package.

        Each of them cascades into the bids recorded against it: a line item
        into every bid's priced line for it, an invitation into its submission,
        a bidder into its submission, award and rejection. On an awarded or
        cancelled package that would remove frozen bids and the award, the
        same removal ``_assert_submission_mutable`` refuses for
        ``delete_submission``.
        """
        package = await self.package_repo.get_by_id(package_id)
        if package is not None and package.status in DECIDED_PACKAGE_STATES:
            raise HTTPException(
                status_code=409,
                detail=f"Package is '{package.status}' and its {what} can no longer be deleted",
            )

    async def _assert_package_parts_editable(self, package_id: uuid.UUID, what: str) -> None:
        """Refuse adding or changing a line item, bidder or invitation of a decided package.

        The sibling of ``_assert_package_parts_deletable``. Once a package is
        awarded or cancelled its scope and its field of bidders are what the
        decision was taken on: a line added afterwards was never priced by any
        bid, and a bidder added, renamed or disqualified afterwards rewrites
        who competed and why they lost. Bookkeeping on invitations (opened,
        declined, sent, resend) stays open and does not go through here.
        """
        package = await self.package_repo.get_by_id(package_id)
        if package is not None and package.status in DECIDED_PACKAGE_STATES:
            raise HTTPException(
                status_code=409,
                detail=f"Package is '{package.status}' and its {what} can no longer be changed",
            )

    async def _transition_package(self, package: BidPackage, new_status: str) -> None:
        if new_status not in allowed_package_transitions(package.status):
            raise HTTPException(
                status_code=409,
                detail=f"Illegal transition: {package.status} -> {new_status}",
            )
        package.status = new_status
        await self.session.flush()

    @staticmethod
    def _require_package_currency(currency: str | None) -> str:
        normalized = (currency or "").strip().upper()
        if not normalized:
            raise HTTPException(
                status_code=409,
                detail={"code": "bid_package_currency_required", "message": "Set the bid package currency first."},
            )
        return normalized

    async def publish_package(self, package_id: uuid.UUID, user_id: str | None = None) -> BidPackage:
        package = await self.get_package(package_id)
        self._require_package_currency(package.currency)
        await self._transition_package(package, "published")
        package.published_at = _now_iso()
        await self.session.flush()
        event_bus.publish_detached(
            "bid_management.package.published",
            {
                "package_id": str(package.id),
                "project_id": str(package.project_id),
                "code": package.code,
                "user_id": user_id,
            },
            source_module="bid_management",
        )
        return package

    async def open_bids(self, package_id: uuid.UUID, *, now: datetime | None = None) -> BidPackage:
        """Move a published package to ``open`` and flip invitation flags."""
        package = await self.get_package(package_id)
        self._require_package_currency(package.currency)
        # Allow open from either ``published`` or ``open`` (idempotent).
        if package.status == "published":
            await self._transition_package(package, "open")
        elif package.status != "open":
            raise HTTPException(
                status_code=409,
                detail=f"Cannot open bids from status '{package.status}'",
            )

        cutoff = now or datetime.now(UTC)
        deadline = _parse_deadline(package.submission_deadline)

        invitations = await self.invitation_repo.list_for_package(package_id)
        package_lines = await self.line_repo.list_for_package(package_id)

        for invitation in invitations:
            submission = await self.submission_repo.get_by_invitation(invitation.id)
            if submission is None:
                # Mark invitation as expired if past deadline & no submission.
                if (
                    deadline
                    and cutoff > deadline
                    and invitation.status
                    not in (
                        "submitted",
                        "declined",
                        "expired",
                    )
                ):
                    invitation.status = "expired"
                continue
            submission_lines = await self.submission_line_repo.list_for_submission(submission.id)
            is_valid, _errors = validate_submission_pre_open(
                submission,
                package,
                submission_lines,
                package_lines,
                now=cutoff,
            )
            submission.is_valid = is_valid
            submission.open_after_deadline = validate_late_submission(submission, package)
            submission.completeness_score = str(compute_completeness_score(submission_lines, package_lines))
            if "submitted" in allowed_invitation_transitions(invitation.status):
                invitation.status = "submitted"

        await self.session.flush()

        event_bus.publish_detached(
            "bid_management.bids.opened",
            {
                "package_id": str(package.id),
                "project_id": str(package.project_id),
                "invitation_count": len(invitations),
                "opened_at": cutoff.isoformat(),
            },
            source_module="bid_management",
        )
        return package

    async def close_package(self, package_id: uuid.UUID) -> BidPackage:
        package = await self.get_package(package_id)
        await self._transition_package(package, "closed")
        package.closed_at = _now_iso()
        await self.session.flush()
        return package

    async def cancel_package(self, package_id: uuid.UUID, *, reason: str = "") -> BidPackage:
        package = await self.get_package(package_id)
        await self._transition_package(package, "cancelled")
        if reason:
            md = dict(package.metadata_ or {})
            md["cancel_reason"] = reason
            package.metadata_ = md
        await self.session.flush()
        return package

    async def award_package(self, package_id: uuid.UUID, data: BidAwardCreate, user_id: str | None = None) -> BidAward:
        package = await self.get_package(package_id)
        self._require_package_currency(package.currency)
        if package.status != "closed":
            raise HTTPException(
                status_code=409,
                detail=f"Package must be 'closed' before award (got '{package.status}')",
            )

        # The awarded bidder must belong to this package and still be
        # active - you cannot award a disqualified/withdrawn bidder, nor a
        # bidder record from a different package.
        winner = await self.bidder_repo.get_by_id(data.awarded_bidder_id)
        if winner is None or winner.package_id != package_id:
            raise HTTPException(
                status_code=404,
                detail="Awarded bidder not found for this package",
            )
        if winner.status != "active":
            raise HTTPException(
                status_code=409,
                detail=(f"Cannot award a '{winner.status}' bidder (must be 'active')"),
            )

        # The winner must have at least one VALID submission. Late /
        # currency-mismatched / incomplete bids are flagged is_valid=False
        # by open_bids and must never be awardable - otherwise a manager
        # could award a disqualified-on-technicality offer that the leveling
        # matrix deliberately excludes from the competitive comparison.
        package_submissions = await self.submission_repo.submissions_for_package(package_id)
        if not any(s.bidder_id == winner.id and s.is_valid for s in package_submissions):
            raise HTTPException(
                status_code=409,
                detail=(
                    "Cannot award a bidder without a valid submission "
                    "(late, currency-mismatched or incomplete bids are excluded)"
                ),
            )

        # Award row (upsert)
        existing = await self.award_repo.get_for_package(package_id)
        if existing is not None:
            raise HTTPException(status_code=409, detail="Package is already awarded")

        # The award's currency, resolved once here and stored, so that every
        # record describing this award carries the same label. The package
        # declares the tender's currency and wins whenever it has one; a
        # package created without one - the default, and not prevented by the
        # validation at open_bids, which needs both operands truthy before it
        # will call a currency a mismatch - falls through to the submission
        # being awarded, the only other place this money is named.
        #
        # Subscribers of the published event each ran a fallback chain of their
        # own and did not agree: the purchase order reached the winning
        # submission and read EUR, the contract stopped at the blank package
        # and read nothing, for one award. They are left as they are. With a
        # resolved value in the payload they take its first term and never
        # reach their own fallbacks.
        awarded_submission = await select_awarded_submission(self.session, bidder_id=data.awarded_bidder_id)
        currency = data.currency or package.currency or (awarded_submission.currency if awarded_submission else "")

        # The award is the owner's earliest legal commitment: the release check
        # of the commitment matrix runs here, before any write (``ok`` when no
        # matrix is installed or the package is not linked to an item; ``block``
        # raises 409; ``warn`` proceeds and is on the audit trail).
        from app.core import commitment_guard

        await commitment_guard.enforce(
            self.session,
            project_id=package.project_id,
            kind="bid_package",
            document_id=package_id,
            new_amount=Decimal(str(data.awarded_amount)),
            currency=(currency or "").strip().upper(),
            actor_id=user_id,
        )

        award = BidAward(
            package_id=package_id,
            awarded_bidder_id=data.awarded_bidder_id,
            awarded_amount=str(data.awarded_amount),
            currency=currency,
            decision_summary=data.decision_summary,
            decision_signed_by=data.decision_signed_by or user_id,
            decision_signed_at=data.decision_signed_at or _now_iso(),
            contract_template_ref=data.contract_template_ref,
        )
        await self.award_repo.create(award)

        # Transition package to awarded
        await self._transition_package(package, "awarded")
        package.awarded_at = _now_iso()

        # Auto-reject every other *active* bidder. Bidders already
        # disqualified or withdrawn are out for a recorded reason and must
        # not receive a duplicate "not selected" rejection.
        bidders = await self.bidder_repo.list_for_package(package_id)
        for bidder in bidders:
            if bidder.id == data.awarded_bidder_id:
                continue
            if bidder.status != "active":
                continue
            rejection = BidRejection(
                package_id=package_id,
                bidder_id=bidder.id,
                rejection_code="other",
                rejection_reason="Not selected - package awarded to another bidder",
            )
            await self.rejection_repo.create(rejection)

        await self.session.flush()

        # Advisory, like agreement activation: an award without leveling, or one
        # resting on large plugs, is logged with its rule ids, never refused.
        try:
            report = await self.leveling_check(package_id, operation="award")
            if report.warnings or report.errors:
                logger.warning(
                    "bid_management.award_with_findings %s",
                    {"package_id": str(package_id), "rules": [r.rule_id for r in report.warnings + report.errors]},
                )
        except Exception as exc:  # pragma: no cover - an advisory check never blocks an award
            logger.debug("Award leveling check skipped for %s: %s", package_id, exc)

        # Deferred to the commit: the award bridge inserts
        # BidPackage(project_id=...) from its own session.
        publish_after_commit(
            self.session,
            "bid_management.package.awarded",
            {
                "package_id": str(package.id),
                "project_id": str(package.project_id),
                "awarded_bidder_id": str(data.awarded_bidder_id),
                "awarded_amount": str(data.awarded_amount),
                "currency": award.currency,
                # Recipients. The award notification subscriber reads these and
                # notified nobody until they were published, because a handler
                # that resolves no recipient sends nothing and raises nothing.
                # It also reads winner_user_id, which is deliberately absent:
                # see the note on _on_bid_awarded for why there is no such
                # value to publish.
                "buyer_user_id": package.created_by or "",
                "actor_id": user_id or "",
                # Body text for the same subscriber, which named the package in
                # its notification and had nothing to name it with.
                "package_name": package.title or package.code,
                "award_id": str(award.id),
                "idempotency_key": bid_award_key(award.id),
            },
            source_module="bid_management",
        )
        return award

    # ── Lines ─────────────────────────────────────────────────────────

    async def _load_project_positions(
        self, project_id: uuid.UUID, position_ids: list[uuid.UUID]
    ) -> dict[uuid.UUID, Any]:
        """Load bill positions by id, refusing any outside ``project_id``.

        A scope line carries its position to the contract on award, where the
        progress bridge bills against it, so a position from another project
        would put that project's progress on this contract.
        """
        if not position_ids:
            return {}
        from sqlalchemy import select  # noqa: PLC0415

        from app.modules.boq.models import BOQ, Position  # noqa: PLC0415

        rows = (
            await self.session.execute(
                select(Position, BOQ.project_id)
                .join(BOQ, BOQ.id == Position.boq_id)
                .where(Position.id.in_(set(position_ids))),
            )
        ).all()
        found = {pos.id: pos for pos, pos_project in rows if pos_project == project_id}
        missing = [str(pid) for pid in dict.fromkeys(position_ids) if pid not in found]
        if missing:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={
                    "code": "boq_position_not_in_project",
                    "message": "Bill position not found in the project of this package",
                    "position_ids": missing,
                },
            )
        return found

    async def add_lines_from_boq(self, package_id: uuid.UUID, data: BidPackageLinesFromBOQ) -> list[BidPackageLineItem]:
        """Copy bill positions into the package as scope lines.

        Each line takes the position's ordinal, description, unit and quantity
        and keeps ``boq_position_id``, which the award carries onto the
        contract line. A position already in the package is skipped, so adding
        the same selection twice adds nothing. Section headers carry no
        quantity to price and are skipped too.
        """
        from app.modules.boq.service import _is_section  # noqa: PLC0415

        package = await self.get_package(package_id)
        await self._assert_package_parts_editable(package_id, "line items")
        positions = await self._load_project_positions(package.project_id, data.position_ids)
        existing = await self.line_repo.list_for_package(package_id)
        already = {line.boq_position_id for line in existing if line.boq_position_id is not None}
        next_index = max((line.order_index for line in existing), default=-1) + 1
        rows: list[BidPackageLineItem] = []
        for pid in dict.fromkeys(data.position_ids):
            pos = positions[pid]
            if pid in already or _is_section(pos) or (pos.unit or "").strip().lower() == "section":
                continue
            rows.append(
                BidPackageLineItem(
                    package_id=package_id,
                    code=(pos.ordinal or "")[:64],
                    description=pos.description or "",
                    unit=(pos.unit or "")[:20],
                    quantity=str(_to_decimal(pos.quantity)),
                    order_index=next_index + len(rows),
                    boq_position_id=pid,
                ),
            )
        if not rows:
            return []
        created = await self.line_repo.bulk_create(rows)
        await self._inherit_cost_lines(package.project_id, created)
        return created

    async def _inherit_cost_lines(self, project_id: uuid.UUID, lines: list[BidPackageLineItem]) -> None:
        """Give lines made from bill positions the position's cost line and split (see costmodel.inheritance)."""
        try:
            from app.modules.costmodel.inheritance_service import inherit_bid_lines  # noqa: PLC0415
        except ImportError:  # pragma: no cover - the cost model is a core module
            return
        await inherit_bid_lines(self.session, project_id, lines)
        for line in lines:
            await self.session.refresh(line)

    async def create_line(self, data: BidPackageLineItemCreate) -> BidPackageLineItem:
        package = await self.get_package(data.package_id)  # 404 if missing
        await self._assert_package_parts_editable(data.package_id, "line items")
        if data.boq_position_id is not None:
            await self._load_project_positions(package.project_id, [data.boq_position_id])
        line = BidPackageLineItem(
            package_id=data.package_id,
            code=data.code,
            description=data.description,
            unit=data.unit,
            quantity=str(data.quantity),
            alternative_allowed=data.alternative_allowed,
            order_index=data.order_index,
            parent_line_id=data.parent_line_id,
            spec_attachment_url=data.spec_attachment_url,
            is_mandatory=data.is_mandatory,
            boq_position_id=data.boq_position_id,
        )
        line = await self.line_repo.create(line)
        await self._inherit_cost_lines(package.project_id, [line])
        return line

    async def bulk_create_lines(
        self, package_id: uuid.UUID, items: list[BidPackageLineItemCreate]
    ) -> list[BidPackageLineItem]:
        package = await self.get_package(package_id)
        await self._assert_package_parts_editable(package_id, "line items")
        await self._load_project_positions(
            package.project_id, [item.boq_position_id for item in items if item.boq_position_id is not None]
        )
        rows = [
            BidPackageLineItem(
                package_id=package_id,
                code=item.code,
                description=item.description,
                unit=item.unit,
                quantity=str(item.quantity),
                alternative_allowed=item.alternative_allowed,
                order_index=item.order_index,
                parent_line_id=item.parent_line_id,
                spec_attachment_url=item.spec_attachment_url,
                is_mandatory=item.is_mandatory,
                boq_position_id=item.boq_position_id,
            )
            for item in items
        ]
        created = await self.line_repo.bulk_create(rows)
        await self._inherit_cost_lines(package.project_id, created)
        return created

    async def update_line(self, line_id: uuid.UUID, data: BidPackageLineItemUpdate) -> BidPackageLineItem:
        line = await self.line_repo.get_by_id(line_id)
        if line is None:
            raise HTTPException(status_code=404, detail="Line not found")
        await self._assert_package_parts_editable(line.package_id, "line items")
        fields: dict[str, Any] = data.model_dump(exclude_unset=True)
        if "quantity" in fields and fields["quantity"] is not None:
            fields["quantity"] = str(fields["quantity"])
        package = None
        if fields.get("boq_position_id") is not None:
            package = await self.get_package(line.package_id)
            await self._load_project_positions(package.project_id, [fields["boq_position_id"]])
        if not fields:
            return line
        await self.line_repo.update_fields(line_id, **fields)
        await self.session.refresh(line)
        if package is not None and line.cost_line_id is None:
            await self._inherit_cost_lines(package.project_id, [line])
        return line

    async def delete_line(self, line_id: uuid.UUID) -> None:
        line = await self.line_repo.get_by_id(line_id)
        if line is None:
            raise HTTPException(status_code=404, detail="Line not found")
        await self._assert_package_parts_deletable(line.package_id, "line items")
        await self.line_repo.delete(line_id)

    # ── Bidders ───────────────────────────────────────────────────────

    async def _resolve_bidder_links(
        self,
        subcontractor_id: uuid.UUID | None,
        contact_id: uuid.UUID | None,
    ) -> tuple[uuid.UUID | None, uuid.UUID | None]:
        """Check a bidder's directory links and fill the contact from the subcontractor.

        A link is what an award turns into the contract counterparty, so one
        that points at nothing is refused here rather than discovered there.
        When only the subcontractor is given, its own contact stands for it.
        """
        if subcontractor_id is not None:
            from app.modules.subcontractors.models import Subcontractor  # noqa: PLC0415

            sub = await self.session.get(Subcontractor, subcontractor_id)
            if sub is None:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Subcontractor not found")
            if contact_id is None:
                contact_id = sub.contact_id
        if contact_id is not None:
            from app.modules.contacts.models import Contact  # noqa: PLC0415

            if await self.session.get(Contact, contact_id) is None:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Contact not found")
        return subcontractor_id, contact_id

    async def create_bidder(self, data: BidderCreate) -> Bidder:
        await self.get_package(data.package_id)
        await self._assert_package_parts_editable(data.package_id, "bidders")
        subcontractor_id, contact_id = await self._resolve_bidder_links(data.subcontractor_id, data.contact_id)
        bidder = Bidder(
            package_id=data.package_id,
            company_name=data.company_name,
            contact_name=data.contact_name,
            contact_email=data.contact_email,
            contact_phone=data.contact_phone,
            country=data.country,
            status=data.status,
            notes=data.notes,
            subcontractor_id=subcontractor_id,
            contact_id=contact_id,
        )
        return await self.bidder_repo.create(bidder)

    async def update_bidder(self, bidder_id: uuid.UUID, data: BidderUpdate) -> Bidder:
        bidder = await self.bidder_repo.get_by_id(bidder_id)
        if bidder is None:
            raise HTTPException(status_code=404, detail=translate("errors.bidder_not_found", locale=get_locale()))
        await self._assert_package_parts_editable(bidder.package_id, "bidders")
        fields = data.model_dump(exclude_unset=True)
        if "subcontractor_id" in fields or "contact_id" in fields:
            # A new subcontractor brings its own contact unless one is given;
            # keeping the old contact would pair the new firm with the old one.
            sub_id = fields.get("subcontractor_id", bidder.subcontractor_id)
            if "contact_id" in fields:
                contact_id = fields["contact_id"]
            elif "subcontractor_id" in fields:
                contact_id = None
            else:
                contact_id = bidder.contact_id
            fields["subcontractor_id"], fields["contact_id"] = await self._resolve_bidder_links(sub_id, contact_id)
        if not fields:
            return bidder
        await self.bidder_repo.update_fields(bidder_id, **fields)
        await self.session.refresh(bidder)
        return bidder

    async def delete_bidder(self, bidder_id: uuid.UUID) -> None:
        bidder = await self.bidder_repo.get_by_id(bidder_id)
        if bidder is None:
            raise HTTPException(status_code=404, detail=translate("errors.bidder_not_found", locale=get_locale()))
        await self._assert_package_parts_deletable(bidder.package_id, "bidders")
        await self.bidder_repo.delete(bidder_id)

    async def disqualify_bidder(self, bidder_id: uuid.UUID, reason: str) -> Bidder:
        bidder = await self.bidder_repo.get_by_id(bidder_id)
        if bidder is None:
            raise HTTPException(status_code=404, detail=translate("errors.bidder_not_found", locale=get_locale()))
        await self._assert_package_parts_editable(bidder.package_id, "bidders")
        bidder.status = "disqualified"
        bidder.disqualification_reason = reason
        await self.session.flush()

        event_bus.publish_detached(
            "bid_management.bidder.disqualified",
            {
                "package_id": str(bidder.package_id),
                "bidder_id": str(bidder.id),
                "company_name": bidder.company_name,
                "reason": reason,
            },
            source_module="bid_management",
        )
        return bidder

    # ── Invitations ───────────────────────────────────────────────────

    async def create_invitation(self, data: BidInvitationCreate) -> BidInvitation:
        await self.get_package(data.package_id)
        await self._assert_package_parts_editable(data.package_id, "invitations")
        invitation = BidInvitation(
            package_id=data.package_id,
            bidder_ref_id=data.bidder_ref_id,
            invitee_email=data.invitee_email,
            invitee_company_name=data.invitee_company_name,
            status=data.status,
        )
        return await self.invitation_repo.create(invitation)

    async def send_invitations(self, package_id: uuid.UUID) -> int:
        invitations = await self.invitation_repo.list_for_package(package_id, status="pending")
        sent_at = _now_iso()
        for inv in invitations:
            inv.status = "sent"
            inv.sent_at = sent_at
        await self.session.flush()

        if invitations:
            event_bus.publish_detached(
                "bid_management.invitation.sent",
                {
                    "package_id": str(package_id),
                    "count": len(invitations),
                    "sent_at": sent_at,
                },
                source_module="bid_management",
            )
        return len(invitations)

    async def update_invitation(self, invitation_id: uuid.UUID, data: BidInvitationUpdate) -> BidInvitation:
        inv = await self.invitation_repo.get_by_id(invitation_id)
        if inv is None:
            raise HTTPException(status_code=404, detail=translate("errors.invitation_not_found", locale=get_locale()))
        await self._assert_package_parts_editable(inv.package_id, "invitations")
        fields = data.model_dump(exclude_unset=True)
        new_status = fields.get("status")
        if new_status is not None and new_status != inv.status:
            if new_status not in allowed_invitation_transitions(inv.status):
                raise HTTPException(
                    status_code=409,
                    detail=f"Illegal invitation transition: {inv.status} -> {new_status}",
                )
        if not fields:
            return inv
        await self.invitation_repo.update_fields(invitation_id, **fields)
        await self.session.refresh(inv)
        return inv

    async def mark_invitation_opened(self, invitation_id: uuid.UUID) -> BidInvitation:
        inv = await self.invitation_repo.get_by_id(invitation_id)
        if inv is None:
            raise HTTPException(status_code=404, detail=translate("errors.invitation_not_found", locale=get_locale()))
        if "opened" not in allowed_invitation_transitions(inv.status):
            # No-op when already in a terminal state.
            return inv
        inv.status = "opened"
        inv.opened_at = _now_iso()
        await self.session.flush()
        return inv

    async def decline_invitation(self, invitation_id: uuid.UUID, reason: str = "") -> BidInvitation:
        inv = await self.invitation_repo.get_by_id(invitation_id)
        if inv is None:
            raise HTTPException(status_code=404, detail=translate("errors.invitation_not_found", locale=get_locale()))
        if "declined" not in allowed_invitation_transitions(inv.status):
            raise HTTPException(status_code=409, detail=f"Cannot decline from '{inv.status}'")
        inv.status = "declined"
        inv.declined_at = _now_iso()
        inv.decline_reason = reason
        await self.session.flush()
        return inv

    async def resend_invitation(self, invitation_id: uuid.UUID) -> BidInvitation:
        inv = await self.invitation_repo.get_by_id(invitation_id)
        if inv is None:
            raise HTTPException(status_code=404, detail=translate("errors.invitation_not_found", locale=get_locale()))
        inv.sent_at = _now_iso()
        inv.status = "sent" if inv.status == "pending" else inv.status
        await self.session.flush()
        return inv

    async def delete_invitation(self, invitation_id: uuid.UUID) -> None:
        inv = await self.invitation_repo.get_by_id(invitation_id)
        if inv is None:
            raise HTTPException(status_code=404, detail=translate("errors.invitation_not_found", locale=get_locale()))
        await self._assert_package_parts_deletable(inv.package_id, "invitations")
        await self.invitation_repo.delete(invitation_id)

    # ── Submissions ───────────────────────────────────────────────────

    async def record_submission(self, data: BidSubmissionCreate) -> BidSubmission:
        """Record a bid submission, guarding against concurrent duplicates.

        The application-level check (``get_by_invitation``) provides a
        fast early-out for the common single-request path.  However, two
        concurrent POSTs for the same ``invitation_id`` can both pass the
        check before either commits, resulting in two submission rows for
        the same invitation - corrupting the leveling matrix and
        potentially exposing competing prices to both bidders.

        Defence-in-depth: the ``oe_bid_management_submission.invitation_id``
        column carries a UNIQUE constraint (see models.py).  We wrap the
        insert + flush in a try/except so the DB-level uniqueness violation
        is surfaced as a clean HTTP 409, not a 500 Internal Server Error.
        The application-level check is kept as a pre-flight to avoid
        hitting the DB error path on the most common replay attempt.
        """
        from sqlalchemy.exc import IntegrityError

        # Application-level pre-flight (fast path for serialised requests).
        existing = await self.submission_repo.get_by_invitation(data.invitation_id)
        if existing is not None:
            raise HTTPException(status_code=409, detail="Submission already exists for this invitation")
        # Bidder-impersonation guard: the bidder row referenced by the
        # submission MUST belong to the same package as the invitation. A
        # caller with manager access on project A who knows a bidder UUID
        # on project B's package could otherwise forge a submission row
        # linking project-A invitation -> project-B bidder snapshot. Use a
        # 404 (not 403) for the leak-safe policy mandated by R5/R6.
        inv_for_bidder = await self.invitation_repo.get_by_id(data.invitation_id)
        if inv_for_bidder is None:
            raise HTTPException(status_code=404, detail="Invitation not found")
        bidder_row = await self.bidder_repo.get_by_id(data.bidder_id)
        if bidder_row is None or bidder_row.package_id != inv_for_bidder.package_id:
            raise HTTPException(
                status_code=404,
                detail="Bidder not found for this invitation's package",
            )
        # A bid is recorded only inside the tender window: not on a draft that
        # has not gone out, not on a closed package whose bids are being
        # levelled, and not on a decided one. Same 409 for all of them.
        package = await self.package_repo.get_by_id(inv_for_bidder.package_id)
        if package is not None and package.status not in OPEN_FOR_SUBMISSION_STATES:
            raise HTTPException(
                status_code=409,
                detail=f"Package is '{package.status}' and accepts no new submissions",
            )
        sub = BidSubmission(
            invitation_id=data.invitation_id,
            bidder_id=data.bidder_id,
            submitted_at=data.submitted_at or _now_iso(),
            total_amount=str(data.total_amount),
            currency=data.currency,
            notes_to_owner=data.notes_to_owner,
            exclusions=list(data.exclusions),
            qualifications=list(data.qualifications),
            envelope_payload=data.envelope_payload,
        )
        try:
            created = await self.submission_repo.create(sub)

            # Stamp invitation
            inv = await self.invitation_repo.get_by_id(data.invitation_id)
            if inv is not None:
                inv.submission_received_at = sub.submitted_at
                if "submitted" in allowed_invitation_transitions(inv.status):
                    inv.status = "submitted"

            await self.session.flush()
        except IntegrityError:
            # Concurrent duplicate - the UNIQUE constraint on invitation_id
            # fired. Roll back the partial work and surface a clean 409.
            await self.session.rollback()
            raise HTTPException(
                status_code=409,
                detail="Submission already exists for this invitation (concurrent request)",
            )

        event_bus.publish_detached(
            "bid_management.submission.received",
            {
                "package_id": str(inv.package_id) if inv else "",
                "invitation_id": str(data.invitation_id),
                "submission_id": str(created.id),
                "bidder_id": str(data.bidder_id),
                "total_amount": str(data.total_amount),
                "currency": data.currency,
            },
            source_module="bid_management",
        )
        return created

    async def _package_for_submission(self, submission_id: uuid.UUID) -> BidPackage | None:
        """Resolve the owning package for a submission (sub → inv → pkg)."""
        sub = await self.submission_repo.get_by_id(submission_id)
        if sub is None:
            return None
        inv = await self.invitation_repo.get_by_id(sub.invitation_id)
        if inv is None:
            return None
        return await self.package_repo.get_by_id(inv.package_id)

    async def _assert_submission_mutable(self, submission_id: uuid.UUID) -> None:
        """Forbid editing a submission once its package is in a terminal
        commercial state. Rewriting a bid's figures after the package has
        been awarded or cancelled breaks the audit trail / award integrity.
        """
        package = await self._package_for_submission(submission_id)
        if package is not None and package.status in DECIDED_PACKAGE_STATES:
            raise HTTPException(
                status_code=409,
                detail=(f"Submission is locked - package is '{package.status}'"),
            )

    async def update_submission(self, submission_id: uuid.UUID, data: BidSubmissionUpdate) -> BidSubmission:
        sub = await self.submission_repo.get_by_id(submission_id)
        if sub is None:
            raise HTTPException(status_code=404, detail=translate("errors.submission_not_found", locale=get_locale()))
        await self._assert_submission_mutable(submission_id)
        fields = data.model_dump(exclude_unset=True)
        if "total_amount" in fields and fields["total_amount"] is not None:
            fields["total_amount"] = str(fields["total_amount"])
        if not fields:
            return sub
        await self.submission_repo.update_fields(submission_id, **fields)
        await self.session.refresh(sub)
        return sub

    async def withdraw_submission(self, submission_id: uuid.UUID) -> BidSubmission:
        sub = await self.submission_repo.get_by_id(submission_id)
        if sub is None:
            raise HTTPException(status_code=404, detail=translate("errors.submission_not_found", locale=get_locale()))
        # Withdrawing flips is_valid - the very field award integrity hinges on -
        # so it must respect the same awarded/cancelled lock as every other
        # submission mutation (mirrors update_submission / *_line).
        await self._assert_submission_mutable(submission_id)
        sub.is_valid = False
        envelope = dict(sub.envelope_payload or {})
        envelope["withdrawn"] = True
        envelope["withdrawn_at"] = _now_iso()
        sub.envelope_payload = envelope
        await self.session.flush()
        return sub

    async def delete_submission(self, submission_id: uuid.UUID) -> None:
        sub = await self.submission_repo.get_by_id(submission_id)
        if sub is None:
            raise HTTPException(status_code=404, detail=translate("errors.submission_not_found", locale=get_locale()))
        # Deleting a bid removes its figures outright, which is more than an
        # edit does, so it honours the same awarded/cancelled lock as
        # update_submission and withdraw_submission.
        await self._assert_submission_mutable(submission_id)
        await self.submission_repo.delete(submission_id)

    # ── Submission lines ──────────────────────────────────────────────

    async def create_submission_line(self, data: BidSubmissionLineCreate) -> BidSubmissionLine:
        await self._assert_submission_mutable(data.submission_id)
        # Cross-package line-item guard: the line_item must belong to the
        # same package as the submission. Otherwise a caller could price
        # a project-B line_item against a project-A submission row,
        # cross-polluting the leveling matrix.
        sub_pkg = await self._package_for_submission(data.submission_id)
        if sub_pkg is None:
            raise HTTPException(status_code=404, detail="Submission not found")
        line_item = await self.line_repo.get_by_id(data.line_item_id)
        if line_item is None or line_item.package_id != sub_pkg.id:
            raise HTTPException(
                status_code=404,
                detail="Line item not found for this submission's package",
            )
        total_price = _to_decimal(data.unit_price) * _to_decimal(data.quantity_priced)
        line = BidSubmissionLine(
            submission_id=data.submission_id,
            line_item_id=data.line_item_id,
            unit_price=str(data.unit_price),
            quantity_priced=str(data.quantity_priced),
            total_price=str(total_price.quantize(Decimal("0.01"))),
            alternative_offered=data.alternative_offered,
            alternative_description=data.alternative_description,
            comment=data.comment,
            inclusion_status=getattr(data, "inclusion_status", "included"),
            prevailing_wage_applicable=getattr(
                data,
                "prevailing_wage_applicable",
                False,
            ),
        )
        return await self.submission_line_repo.create(line)

    async def bulk_create_submission_lines(
        self, submission_id: uuid.UUID, items: list[BidSubmissionLineCreate]
    ) -> list[BidSubmissionLine]:
        await self._assert_submission_mutable(submission_id)
        rows = []
        for item in items:
            total = _to_decimal(item.unit_price) * _to_decimal(item.quantity_priced)
            rows.append(
                BidSubmissionLine(
                    submission_id=submission_id,
                    line_item_id=item.line_item_id,
                    unit_price=str(item.unit_price),
                    quantity_priced=str(item.quantity_priced),
                    total_price=str(total.quantize(Decimal("0.01"))),
                    alternative_offered=item.alternative_offered,
                    alternative_description=item.alternative_description,
                    comment=item.comment,
                    # Carry the bid-leveling taxonomy + prevailing-wage flag
                    # through bulk import - without these the leveling
                    # matrix (which keys off inclusion_status) is corrupt.
                    inclusion_status=item.inclusion_status,
                    prevailing_wage_applicable=item.prevailing_wage_applicable,
                )
            )
        return await self.submission_line_repo.bulk_create(rows)

    async def update_submission_line(self, line_id: uuid.UUID, data: BidSubmissionLineUpdate) -> BidSubmissionLine:
        line = await self.submission_line_repo.get_by_id(line_id)
        if line is None:
            raise HTTPException(status_code=404, detail="Submission line not found")
        await self._assert_submission_mutable(line.submission_id)
        fields = data.model_dump(exclude_unset=True)
        if "unit_price" in fields and fields["unit_price"] is not None:
            fields["unit_price"] = str(fields["unit_price"])
        if "quantity_priced" in fields and fields["quantity_priced"] is not None:
            fields["quantity_priced"] = str(fields["quantity_priced"])
        # Recompute total_price if either changed
        if "unit_price" in fields or "quantity_priced" in fields:
            new_unit = _to_decimal(fields.get("unit_price", line.unit_price))
            new_qty = _to_decimal(fields.get("quantity_priced", line.quantity_priced))
            fields["total_price"] = str((new_unit * new_qty).quantize(Decimal("0.01")))
        if not fields:
            return line
        await self.submission_line_repo.update_fields(line_id, **fields)
        await self.session.refresh(line)
        return line

    async def delete_submission_line(self, line_id: uuid.UUID) -> None:
        line = await self.submission_line_repo.get_by_id(line_id)
        if line is None:
            raise HTTPException(status_code=404, detail="Submission line not found")
        # Same lock as update_submission_line: a priced line of a bid on a
        # decided package is part of the record the award was made on.
        await self._assert_submission_mutable(line.submission_id)
        await self.submission_line_repo.delete(line_id)

    # ── Q&A ───────────────────────────────────────────────────────────

    async def create_qa(self, data: BidQACreate) -> BidQA:
        await self.get_package(data.package_id)
        # Bidder consistency: when the Q&A is attributed to a bidder, that
        # bidder row MUST belong to the same package - otherwise the Q&A
        # board would attribute questions from project-B's bidder to
        # project-A's package, breaking the audit trail.
        if data.bidder_id is not None:
            bidder_row = await self.bidder_repo.get_by_id(data.bidder_id)
            if bidder_row is None or bidder_row.package_id != data.package_id:
                raise HTTPException(
                    status_code=404,
                    detail="Bidder not found for this package",
                )
        qa = BidQA(
            package_id=data.package_id,
            bidder_id=data.bidder_id,
            question=data.question,
            asked_at=data.asked_at or _now_iso(),
            asked_by_email=data.asked_by_email,
            is_public=data.is_public,
            visible_to_bidder_ids=list(data.visible_to_bidder_ids),
        )
        return await self.qa_repo.create(qa)

    async def answer_qa(self, qa_id: uuid.UUID, data: BidQAAnswer) -> BidQA:
        qa = await self.qa_repo.get_by_id(qa_id)
        if qa is None:
            raise HTTPException(status_code=404, detail="Q&A entry not found")
        qa.answer = data.answer
        qa.answered_by = data.answered_by
        qa.answered_at = _now_iso()
        if data.is_public is not None:
            qa.is_public = data.is_public
        if data.visible_to_bidder_ids is not None:
            qa.visible_to_bidder_ids = list(data.visible_to_bidder_ids)
        await self.session.flush()
        return qa

    async def update_qa(self, qa_id: uuid.UUID, data: BidQAUpdate) -> BidQA:
        qa = await self.qa_repo.get_by_id(qa_id)
        if qa is None:
            raise HTTPException(status_code=404, detail="Q&A entry not found")
        fields = data.model_dump(exclude_unset=True)
        if not fields:
            return qa
        await self.qa_repo.update_fields(qa_id, **fields)
        await self.session.refresh(qa)
        return qa

    async def delete_qa(self, qa_id: uuid.UUID) -> None:
        await self.qa_repo.delete(qa_id)

    # ── Comparison + leveling ─────────────────────────────────────────

    async def create_comparison(self, data: BidComparisonCreate) -> BidComparison:
        await self.get_package(data.package_id)
        existing = await self.comparison_repo.get_for_package(data.package_id)
        if existing is not None:
            raise HTTPException(status_code=409, detail="Comparison already exists for this package")
        comparison = BidComparison(
            package_id=data.package_id,
            technical_scoring_rule=data.technical_scoring_rule,
            commercial_weight_pct=data.commercial_weight_pct,
            technical_weight_pct=data.technical_weight_pct,
        )
        return await self.comparison_repo.create(comparison)

    async def get_comparison_for_package(self, package_id: uuid.UUID) -> BidComparison | None:
        """Return the single comparison for a package, or ``None``.

        There is at most one comparison per package (``create_comparison``
        enforces uniqueness with a 409). The leveling UI uses this to make
        "Compute Leveling" idempotent: get-or-create instead of always
        POSTing a new comparison (which would 409 on every re-run).
        """
        await self.get_package(package_id)
        return await self.comparison_repo.get_for_package(package_id)

    async def get_or_create_comparison(self, data: BidComparisonCreate) -> BidComparison:
        """Fetch the package's comparison, creating it on first use.

        Idempotent companion to :meth:`create_comparison`. Re-running the
        leveling flow returns the existing header (so its computed rows can
        be recomputed) instead of raising 409.
        """
        await self.get_package(data.package_id)
        existing = await self.comparison_repo.get_for_package(data.package_id)
        if existing is not None:
            return existing
        comparison = BidComparison(
            package_id=data.package_id,
            technical_scoring_rule=data.technical_scoring_rule,
            commercial_weight_pct=data.commercial_weight_pct,
            technical_weight_pct=data.technical_weight_pct,
        )
        return await self.comparison_repo.create(comparison)

    async def update_comparison(self, comparison_id: uuid.UUID, data: BidComparisonUpdate) -> BidComparison:
        comparison = await self.comparison_repo.get_by_id(comparison_id)
        if comparison is None:
            raise HTTPException(status_code=404, detail="Comparison not found")
        fields = data.model_dump(exclude_unset=True)
        if not fields:
            return comparison
        # Enforce commercial + technical weights == 100 against the merged
        # values. The schema validator only fires when BOTH are present in
        # one request; here we cover the partial-update path (one weight
        # supplied, the other taken from the persisted row).
        if "commercial_weight_pct" in fields or "technical_weight_pct" in fields:
            commercial = fields.get("commercial_weight_pct", comparison.commercial_weight_pct)
            technical = fields.get("technical_weight_pct", comparison.technical_weight_pct)
            if commercial + technical != 100:
                raise HTTPException(
                    status_code=422,
                    detail=(
                        f"commercial_weight_pct + technical_weight_pct must equal 100 (got {commercial + technical})"
                    ),
                )
        await self.comparison_repo.update_fields(comparison_id, **fields)
        await self.session.refresh(comparison)
        return comparison

    async def delete_comparison(self, comparison_id: uuid.UUID) -> None:
        await self.comparison_repo.delete(comparison_id)

    async def compute_leveling(self, comparison_id: uuid.UUID) -> list[BidLeveling]:
        """Recompute the leveling rows for a comparison."""
        comparison = await self.comparison_repo.get_by_id(comparison_id)
        if comparison is None:
            raise HTTPException(status_code=404, detail="Comparison not found")

        package = await self.get_package(comparison.package_id)
        submissions = await self.submission_repo.submissions_for_package(package.id)
        bidders = await self.bidder_repo.list_for_package(package.id)
        bidder_lookup = {b.id: b for b in bidders}

        # Clear old rows
        await self.leveling_repo.delete_for_comparison(comparison_id)

        # Normalize the two weights by their own sum (not a hard-coded 100)
        # so legacy rows where commercial+technical != 100 still produce a
        # convex blend instead of inflating or deflating total_score. New
        # rows are validated to sum to 100 at the schema layer, where this
        # divisor is simply 100.
        weight_sum = Decimal(comparison.commercial_weight_pct) + Decimal(comparison.technical_weight_pct)
        if weight_sum <= Decimal("0"):
            # Degenerate config (0/0) - fall back to pure-commercial scoring
            # rather than dividing by zero or zeroing every score.
            commercial_w = Decimal("1")
            technical_w = Decimal("0")
        else:
            commercial_w = Decimal(comparison.commercial_weight_pct) / weight_sum
            technical_w = Decimal(comparison.technical_weight_pct) / weight_sum

        # Filter valid submissions from non-disqualified bidders
        valid = [
            s
            for s in submissions
            if s.is_valid
            and bidder_lookup.get(s.bidder_id) is not None
            and bidder_lookup[s.bidder_id].status == "active"
        ]

        # Plugs price the scope each bidder left out; with line-level plugs the
        # flat per-exclusion penalty would count the same gap twice, so it drops out.
        level_plugs = await self._level_plugs(comparison_id, package, valid)
        has_lines = level_plugs is not None
        plugs_by_submission = level_plugs or {}
        plug_stats = {s.id: plug_summary(plugs_by_submission.get(s.id, [])) for s in valid}

        # Normalize and compute commercial score: lowest normalized total gets 100.
        normalized_totals = {
            s.id: (
                normalize_submission_for_leveling(
                    s, package, exclusion_penalty_pct=Decimal("0") if has_lines else Decimal("5")
                )
                + plug_stats[s.id][0]
            ).quantize(Decimal("0.01"))
            for s in valid
        }
        if normalized_totals:
            best = min(normalized_totals.values())
        else:
            best = Decimal("0")

        rows: list[BidLeveling] = []
        for sub in valid:
            normalized = normalized_totals[sub.id]
            raw_total = _to_decimal(sub.total_amount)
            if normalized > Decimal("0"):
                commercial_score = (best / normalized) * Decimal("100")
            else:
                commercial_score = Decimal("0")
            commercial_score = commercial_score.quantize(Decimal("0.0001"))

            # Technical score lives in envelope or scoring rule for now.
            technical_score = _to_decimal((sub.envelope_payload or {}).get("technical_score", 0)).quantize(
                Decimal("0.0001")
            )

            total_score = (commercial_score * commercial_w + technical_score * technical_w).quantize(Decimal("0.0001"))

            row = BidLeveling(
                comparison_id=comparison_id,
                bidder_id=sub.bidder_id,
                raw_total=str(raw_total),
                normalized_total=str(normalized),
                commercial_score=str(commercial_score),
                technical_score=str(technical_score),
                total_score=str(total_score),
                rank=0,
                manual_adjustment="0",
                manual_adjustment_reason="",
                plug_total=str(plug_stats[sub.id][0]),
                plugged_total=str((raw_total + plug_stats[sub.id][0]).quantize(Decimal("0.01"))),
                gap_lines=plug_stats[sub.id][1],
                unpriced_gap_lines=plug_stats[sub.id][2],
            )
            rows.append(row)

        rank_bids(rows)
        for row in rows:
            self.session.add(row)

        comparison.computed_at = _now_iso()
        if normalized_totals:
            comparison.normalized_low = str(min(normalized_totals.values()))
            comparison.normalized_high = str(max(normalized_totals.values()))
        recommended = recommend_bidder(comparison, rows, bidders)
        comparison.recommended_bidder_id = recommended.id if recommended else None
        # Store a stable, translatable token instead of baking English into
        # the DB. The recommended bidder's company name is resolvable from
        # ``recommended_bidder_id`` at render time, so the UI maps this key
        # through i18n (see frontend leveling-table rendering).
        comparison.recommended_reason = "leveling.top_rank" if recommended else ""

        await self.session.flush()
        return rows

    async def _estimate_rates(self, lines: list[BidPackageLineItem]) -> dict[uuid.UUID, Decimal]:
        """Unit rate of each line's BOQ position, the estimate a plug can fall back on."""
        by_position = {line.boq_position_id: line.id for line in lines if line.boq_position_id is not None}
        if not by_position:
            return {}
        from app.modules.boq.models import Position  # noqa: PLC0415

        rows = (
            await self.session.execute(
                select(Position.id, Position.unit_rate).where(Position.id.in_(list(by_position)))
            )
        ).all()
        rates: dict[uuid.UUID, Decimal] = {}
        for position_id, rate in rows:
            value = _to_decimal(rate)
            if value > 0:
                rates[by_position[position_id]] = value
        return rates

    async def _level_plugs(
        self, comparison_id: uuid.UUID, package: BidPackage, valid: list[BidSubmission]
    ) -> dict[uuid.UUID, list[Plug]] | None:
        """Recompute the plugs of a comparison; manual plugs are kept as typed.

        Returns plugs per submission id, or ``None`` when the package has no
        mandatory scope lines to plug against (the leveling then stays penalty based).
        """
        lines = await self.line_repo.list_for_package(package.id)
        stored = list(
            (await self.session.execute(select(BidLevelingPlug).where(BidLevelingPlug.comparison_id == comparison_id)))
            .scalars()
            .all()
        )
        manual_rows = {(p.bidder_id, p.line_item_id): p for p in stored if p.source == "manual"}
        await self.session.execute(
            delete(BidLevelingPlug).where(
                BidLevelingPlug.comparison_id == comparison_id, BidLevelingPlug.source != "manual"
            )
        )
        if not any(line.is_mandatory for line in lines):
            return None
        grouped = await self.submission_line_repo.list_for_submissions([s.id for s in valid])
        priced = {
            s.id: {ln.line_item_id: (ln.total_price, ln.inclusion_status) for ln in grouped.get(s.id, [])}
            for s in valid
        }
        bidder_of = {s.id: s.bidder_id for s in valid}
        manual = {
            (sub_id, line_id): (_to_decimal(row.amount), row.note)
            for sub_id, bidder_id in bidder_of.items()
            for (m_bidder, line_id), row in manual_rows.items()
            if m_bidder == bidder_id
        }
        plugs = compute_plugs(lines, priced, estimate_rates=await self._estimate_rates(lines), manual=manual)
        seen: set[tuple[uuid.UUID, uuid.UUID]] = set(manual_rows)
        for sub_id, items in plugs.items():
            for plug in items:
                key = (bidder_of[sub_id], plug.line_item_id)
                if key in seen:  # manual rows stay as stored; one plug per bidder and line
                    if key in manual_rows:
                        manual_rows[key].reason = plug.reason
                    continue
                seen.add(key)
                self.session.add(
                    BidLevelingPlug(
                        comparison_id=comparison_id,
                        bidder_id=key[0],
                        line_item_id=plug.line_item_id,
                        amount=str(plug.amount),
                        source=plug.source,
                        reason=plug.reason,
                        note=plug.note,
                    )
                )
        await self.session.flush()
        return plugs

    async def list_plugs(self, comparison_id: uuid.UUID) -> list[BidLevelingPlug]:
        """Every plug of a comparison, with its source."""
        stmt = select(BidLevelingPlug).where(BidLevelingPlug.comparison_id == comparison_id)
        return list((await self.session.execute(stmt)).scalars().all())

    async def list_plugs_page(
        self, comparison_id: uuid.UUID, *, offset: int, limit: int
    ) -> tuple[list[BidLevelingPlug], int]:
        cond = BidLevelingPlug.comparison_id == comparison_id
        total = (await self.session.execute(select(func.count()).select_from(BidLevelingPlug).where(cond))).scalar_one()
        stmt = (
            select(BidLevelingPlug)
            .where(cond)
            .order_by(BidLevelingPlug.bidder_id, BidLevelingPlug.line_item_id)
            .offset(offset)
            .limit(limit)
        )
        return list((await self.session.execute(stmt)).scalars().all()), int(total)

    async def set_manual_plug(self, comparison_id: uuid.UUID, data: BidLevelingPlugSet) -> list[BidLevelingPlug]:
        """Type a plug for one gap (or clear it, ``amount`` null) and recompute the leveling."""
        comparison = await self.comparison_repo.get_by_id(comparison_id)
        if comparison is None:
            raise HTTPException(status_code=404, detail="Comparison not found")
        bidder = await self.bidder_repo.get_by_id(data.bidder_id)
        line = await self.line_repo.get_by_id(data.line_item_id)
        if bidder is None or bidder.package_id != comparison.package_id:
            raise HTTPException(status_code=404, detail="Bidder not found for this package")
        if line is None or line.package_id != comparison.package_id:
            raise HTTPException(status_code=404, detail="Line not found for this package")
        await self.session.execute(
            delete(BidLevelingPlug).where(
                BidLevelingPlug.comparison_id == comparison_id,
                BidLevelingPlug.bidder_id == data.bidder_id,
                BidLevelingPlug.line_item_id == data.line_item_id,
            )
        )
        if data.amount is not None:
            self.session.add(
                BidLevelingPlug(
                    comparison_id=comparison_id,
                    bidder_id=data.bidder_id,
                    line_item_id=data.line_item_id,
                    amount=str(data.amount),
                    source="manual",
                    reason="missing",
                    note=data.note,
                )
            )
        await self.session.flush()
        await self.compute_leveling(comparison_id)
        return await self.list_plugs(comparison_id)

    async def leveling_check(self, package_id: uuid.UUID, *, operation: str = "read") -> ValidationReport:
        """Run the plug-share and gap checks, and for an award the leveled-before-award check."""
        package = await self.get_package(package_id)
        comparison = await self.get_comparison_for_package(package_id)
        rows = await self.leveling_repo.levelings_for_comparison(comparison.id) if comparison else []
        bidders = {b.id: b for b in await self.bidder_repo.list_for_package(package_id)}
        payload = {
            "package": package.code,
            "currency": package.currency or "",
            "threshold_pct": str((package.metadata_ or {}).get("plug_share_threshold_pct") or ""),
            "leveling_computed": bool(comparison is not None and comparison.computed_at and rows),
            "status": package.status,
            "linked_tender": await self._linked_tender_label(package.tender_id),
            "bidders": [
                {
                    "name": bidders[r.bidder_id].company_name if r.bidder_id in bidders else str(r.bidder_id),
                    "plug_total": str(r.plug_total),
                    "plugged_total": str(r.plugged_total),
                    "unpriced_gap_lines": r.unpriced_gap_lines,
                }
                for r in rows
            ],
        }
        return await validation_engine.validate(
            data=payload,
            rule_sets=["bid_award" if operation == "award" else "bid_leveling"],
            target_type="bid_package",
            target_id=str(package.id),
            project_id=str(package.project_id),
            metadata={"locale": get_locale(), "operation": operation},
        )

    async def _linked_tender_label(self, tender_id: uuid.UUID | None) -> str | None:
        if tender_id is None:
            return None
        from app.modules.tendering.models import TenderPackage

        tender = await self.session.get(TenderPackage, tender_id)
        if tender is None:
            return str(tender_id)
        return getattr(tender, "name", None) or getattr(tender, "code", None) or str(tender_id)

    async def leveling_table(self, comparison_id: uuid.UUID) -> list[BidLeveling]:
        return await self.leveling_repo.levelings_for_comparison(comparison_id)

    # ── Awards / rejections ───────────────────────────────────────────

    async def update_award(self, award_id: uuid.UUID, data: BidAwardUpdate) -> BidAward:
        award = await self.award_repo.get_by_id(award_id)
        if award is None:
            raise HTTPException(status_code=404, detail="Award not found")
        fields = data.model_dump(exclude_unset=True)
        if "awarded_amount" in fields and fields["awarded_amount"] is not None:
            fields["awarded_amount"] = str(fields["awarded_amount"])
        if not fields:
            return award
        await self.award_repo.update_fields(award_id, **fields)
        await self.session.refresh(award)
        return award

    async def delete_award(self, award_id: uuid.UUID) -> None:
        """Delete an award record and revert the package to 'closed'.

        Deleting the BidAward row without reverting the BidPackage FSM
        state would leave the package permanently stuck in 'awarded'
        (which has no outgoing transitions), making re-award impossible
        and breaking the audit trail. We therefore atomically step the
        package back to 'closed' - the last valid pre-award state - so the
        full award → compare → re-award cycle can be restarted.
        """
        award = await self.award_repo.get_by_id(award_id)
        if award is None:
            return
        package = await self.package_repo.get_by_id(award.package_id)
        # Procurement raises a purchase order from the award. Stepping the
        # package back while that PO stands would let a re-award to another
        # bidder leave the first supplier's order in place.
        if package is not None:
            po = await self._live_po_from_award(package)
            if po is not None:
                remedy = (
                    "Cancel it in procurement first, then withdraw the award."
                    if po.status != "completed"
                    else "A completed order cannot be cancelled, so the award is kept."
                )
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Purchase order {po.po_number} was raised from this award and is {po.status}. {remedy}",
                )
        await self.award_repo.delete(award_id)
        # Revert FSM: awarded → closed so the package can be re-awarded.
        if package is not None and package.status == "awarded":
            package.status = "closed"
            package.awarded_at = None
            await self.session.flush()
            event_bus.publish_detached(
                "bid_management.award.deleted",
                {
                    "package_id": str(award.package_id),
                    "award_id": str(award_id),
                    "reverted_to": "closed",
                },
                source_module="bid_management",
            )

    async def _live_po_from_award(self, package: Any) -> Any:
        """The purchase order procurement raised from this package's award, unless cancelled.

        Procurement stamps ``metadata.bid_package_id`` on the PO it creates
        from a bid_management award. Returns ``None`` when the procurement
        module is not installed.
        """
        try:
            from sqlalchemy import select

            from app.modules.procurement.models import PurchaseOrder
        except ImportError:
            return None
        rows = (
            (await self.session.execute(select(PurchaseOrder).where(PurchaseOrder.project_id == package.project_id)))
            .scalars()
            .all()
        )
        wanted = str(package.id)
        for po in rows:
            md = po.metadata_ if isinstance(po.metadata_, dict) else {}
            if md.get("bid_package_id") == wanted and po.status != "cancelled":
                return po
        return None

    async def create_rejection(self, data: BidRejectionCreate) -> BidRejection:
        await self.get_package(data.package_id)
        # Bidder-impersonation guard: the bidder being rejected must
        # belong to the same package as the rejection. Without this, a
        # manager on project A could file a rejection record naming a
        # project-B bidder, polluting cross-tenant audit history.
        bidder_row = await self.bidder_repo.get_by_id(data.bidder_id)
        if bidder_row is None or bidder_row.package_id != data.package_id:
            raise HTTPException(
                status_code=404,
                detail="Bidder not found for this package",
            )
        rejection = BidRejection(
            package_id=data.package_id,
            bidder_id=data.bidder_id,
            rejection_code=data.rejection_code,
            rejection_reason=data.rejection_reason,
        )
        created = await self.rejection_repo.create(rejection)
        event_bus.publish_detached(
            "bid_management.package.rejected",
            {
                "package_id": str(data.package_id),
                "bidder_id": str(data.bidder_id),
                "rejection_code": data.rejection_code,
                "reason": data.rejection_reason,
            },
            source_module="bid_management",
        )
        return created

    async def update_rejection(self, rejection_id: uuid.UUID, data: BidRejectionUpdate) -> BidRejection:
        rejection = await self.rejection_repo.get_by_id(rejection_id)
        if rejection is None:
            raise HTTPException(status_code=404, detail=translate("errors.rejection_not_found", locale=get_locale()))
        fields = data.model_dump(exclude_unset=True)
        if not fields:
            return rejection
        await self.rejection_repo.update_fields(rejection_id, **fields)
        await self.session.refresh(rejection)
        return rejection

    async def notify_rejection(self, rejection_id: uuid.UUID) -> BidRejection:
        rejection = await self.rejection_repo.get_by_id(rejection_id)
        if rejection is None:
            raise HTTPException(status_code=404, detail=translate("errors.rejection_not_found", locale=get_locale()))
        rejection.notified_at = _now_iso()
        await self.session.flush()
        # stub fix (audit #5): previously this only stamped notified_at and
        # returned, so "notify bidder of rejection" did nothing observable.
        # Publish a domain event (mirroring dispatch_invitation_emails) so the
        # notifications module can deliver the rejection. The timestamp records
        # that the notification was dispatched.
        event_bus.publish_detached(
            "bid_management.bidder.rejected",
            {
                "package_id": str(rejection.package_id),
                "bidder_id": str(rejection.bidder_id),
                "rejection_id": str(rejection.id),
                "rejection_code": rejection.rejection_code,
                "reason": rejection.rejection_reason,
                "notified_at": rejection.notified_at,
            },
            source_module="bid_management",
        )
        return rejection

    async def delete_rejection(self, rejection_id: uuid.UUID) -> None:
        await self.rejection_repo.delete(rejection_id)

    # ── Dashboards / analytics ────────────────────────────────────────

    async def package_dashboard(self, package_id: uuid.UUID) -> dict[str, Any]:
        package = await self.get_package(package_id)
        invitations = await self.invitation_repo.list_for_package(package_id)
        submissions = await self.submission_repo.submissions_for_package(package_id)
        qa_rows = await self.qa_repo.q_and_a_for_package(package_id)
        comparison = await self.comparison_repo.get_for_package(package_id)
        award = await self.award_repo.get_for_package(package_id)

        return {
            "package_id": package.id,
            "code": package.code,
            "title": package.title,
            "status": package.status,
            "invitations_count": len(invitations),
            "submissions_count": len(submissions),
            "declined_count": sum(1 for i in invitations if i.status == "declined"),
            "open_questions_count": sum(1 for q in qa_rows if not q.answer),
            "answered_questions_count": sum(1 for q in qa_rows if q.answer),
            "leveling_computed": comparison is not None and comparison.computed_at is not None,
            "awarded_bidder_id": award.awarded_bidder_id if award else None,
        }

    async def submission_analytics(self, package_id: uuid.UUID) -> SubmissionAnalyticsResponse:
        submissions = await self.submission_repo.submissions_for_package(package_id)
        summary = compute_bid_summary(submissions)
        return SubmissionAnalyticsResponse(
            package_id=package_id,
            count=summary["count"],
            min_total=summary["min"],
            max_total=summary["max"],
            average_total=summary["average"],
            std_dev_total=summary["std_dev"],
            completeness_avg=summary["completeness_avg"],
            valid_count=summary["valid_count"],
            late_count=summary["late_count"],
            excluded_invalid_count=summary["excluded_invalid_count"],
            currency=summary["currency"],
            excluded_off_currency=summary["excluded_off_currency"],
            mixed_currency=summary["mixed_currency"],
        )

    async def bid_parity_analytics(
        self,
        package_id: uuid.UUID,
        *,
        unit_price_threshold_pct: Decimal = Decimal("20"),
        high_dispersion_cv_pct: Decimal = Decimal("30"),
        sigma_threshold: Decimal = Decimal("2"),
        top_drivers: int = 5,
    ) -> dict[str, Any]:
        """Line-level parity and per-bid fairness analytics for a package.

        Builds the leveling matrix once and runs the pure analytics over its
        cells (no re-query), so the parity numbers can never drift from the
        leveling view.

        The reporting currency is the dominant one across the package's priced
        and labelled bids, and bids in any other currency are held out of the
        maths and counted into ``excluded_off_currency`` rather than converted:
        a rate table we cannot guarantee is complete would trade a visibly
        wrong answer for an invisible one. A line median, a dispersion score
        and an abnormally-low verdict are all comparisons, and comparing two
        currencies without a rate does not produce a weaker answer, it produces
        a meaningless one that reads like a strong one.

        The count is drawn from the *valid* submissions, the same population
        ``leveling_matrix`` builds its cells from, so it will not always equal
        the ``excluded_off_currency`` that ``compute_price_spread`` reports for
        the same package: that one counts every submission it is handed. Both
        are right about their own population, and each says which it is.
        """
        # Local import keeps ``analytics`` -> ``service`` acyclic.
        from app.modules.bid_management.analytics import compute_bid_parity_analytics

        matrix = await self.leveling_matrix(package_id)
        submissions = await self.submission_repo.submissions_for_package(package_id)
        # leveling_matrix builds its cells from the valid submissions only, so the
        # currency vote has to run over that same population. Counting every
        # submission lets a bid that was rejected - and that therefore appears
        # nowhere in the matrix - decide the currency label stamped on the bids
        # that remain.
        valid_subs = [s for s in submissions if getattr(s, "is_valid", True)]
        report_currency, off_currency_bidders, excluded = _labelled_currency_vote(
            _group_totals_by_currency(valid_subs),
        )
        # The dropped-cell count is asserted in the tests as the filter's own
        # evidence that it did something; it is deliberately not surfaced,
        # because what the reader needs to know is how many BIDS were held out,
        # not how many cells those bids happened to occupy.
        priced_matrix, _dropped_cells = _drop_off_currency_cells(matrix, off_currency_bidders)
        return compute_bid_parity_analytics(
            priced_matrix,
            unit_price_threshold_pct=unit_price_threshold_pct,
            high_dispersion_cv_pct=high_dispersion_cv_pct,
            sigma_threshold=sigma_threshold,
            top_drivers=top_drivers,
            currency=report_currency,
            excluded_off_currency=excluded,
        )

    # ── Leveling matrix (line-level side-by-side) ─────────────────────

    async def leveling_matrix(self, package_id: uuid.UUID) -> dict[str, Any]:
        """Build the bid-leveling matrix for one package.

        Rows = package line items, columns = bidders. Each cell carries
        the priced line (with inclusion_status / alternative / prevailing
        wage flag) and the ``is_low`` marker for the lowest non-excluded
        bid on that line.
        """
        await self.get_package(package_id)
        lines = await self.line_repo.list_for_package(package_id)
        bidders = await self.bidder_repo.list_for_package(package_id)
        active_bidders = [b for b in bidders if b.status == "active"]
        submissions = await self.submission_repo.submissions_for_package(package_id)
        valid_subs = [s for s in submissions if s.is_valid]
        # Map bidder_id → submission for column lookup
        sub_by_bidder = {s.bidder_id: s for s in valid_subs}

        # Pre-fetch every line for every submission in a single query.
        lines_by_sub: dict[uuid.UUID, list[BidSubmissionLine]] = await self.submission_line_repo.list_for_submissions(
            [s.id for s in valid_subs]
        )

        rows: list[dict[str, Any]] = []
        for line in lines:
            cells: list[dict[str, Any]] = []
            excluded_count = 0
            clarification_count = 0
            # Find each bidder's priced row (if any) for this line
            for bidder in active_bidders:
                sub = sub_by_bidder.get(bidder.id)
                if sub is None:
                    cells.append(
                        {
                            "bidder_id": bidder.id,
                            "company_name": bidder.company_name,
                            "unit_price": Decimal("0"),
                            "quantity_priced": Decimal("0"),
                            "total_price": Decimal("0"),
                            "inclusion_status": "excluded",
                            "alternative_offered": False,
                            "comment": "No submission",
                            "prevailing_wage_applicable": False,
                            "is_low": False,
                        }
                    )
                    excluded_count += 1
                    continue
                priced = next(
                    (ln for ln in lines_by_sub.get(sub.id, []) if ln.line_item_id == line.id),
                    None,
                )
                if priced is None:
                    cells.append(
                        {
                            "bidder_id": bidder.id,
                            "company_name": bidder.company_name,
                            "unit_price": Decimal("0"),
                            "quantity_priced": Decimal("0"),
                            "total_price": Decimal("0"),
                            "inclusion_status": "excluded",
                            "alternative_offered": False,
                            "comment": "Line not priced",
                            "prevailing_wage_applicable": False,
                            "is_low": False,
                        }
                    )
                    excluded_count += 1
                    continue
                if priced.inclusion_status == "excluded":
                    excluded_count += 1
                elif priced.inclusion_status == "clarification_needed":
                    clarification_count += 1
                cells.append(
                    {
                        "bidder_id": bidder.id,
                        "company_name": bidder.company_name,
                        "unit_price": _to_decimal(priced.unit_price),
                        "quantity_priced": _to_decimal(priced.quantity_priced),
                        "total_price": _to_decimal(priced.total_price),
                        "inclusion_status": priced.inclusion_status or "included",
                        "alternative_offered": priced.alternative_offered,
                        "comment": priced.comment or "",
                        "prevailing_wage_applicable": (priced.prevailing_wage_applicable),
                        "is_low": False,
                    }
                )

            # Mark the cell with the lowest non-zero total_price among
            # "included" / "alternative" / "noted" rows as is_low. Excluded
            # and clarification_needed rows do NOT participate (they are not
            # competitive bids on this scope).
            competitive = [
                c
                for c in cells
                if c["inclusion_status"] in ("included", "alternative", "noted") and c["total_price"] > Decimal("0")
            ]
            if competitive:
                low_total = min(c["total_price"] for c in competitive)
                for c in cells:
                    if c["total_price"] == low_total and c["inclusion_status"] in (
                        "included",
                        "alternative",
                        "noted",
                    ):
                        c["is_low"] = True

            rows.append(
                {
                    "line_item_id": line.id,
                    "line_item_code": line.code,
                    "description": line.description,
                    "unit": line.unit,
                    "unit_label": display_unit_for(line.unit),
                    "quantity": _to_decimal(line.quantity),
                    "is_mandatory": line.is_mandatory,
                    "cells": cells,
                    "excluded_count": excluded_count,
                    "clarification_count": clarification_count,
                }
            )

        return {
            "package_id": package_id,
            "bidder_ids": [b.id for b in active_bidders],
            "bidder_names": [b.company_name for b in active_bidders],
            "rows": rows,
        }

    # ── Q&A board per bidder (filtered view) ──────────────────────────

    async def qa_board_for_bidder(
        self,
        package_id: uuid.UUID,
        bidder_id: uuid.UUID | None = None,
    ) -> dict[str, Any]:
        """Return Q&A entries the given bidder is permitted to see.

        Visibility rules (construction CDE platform style):
        * is_public=True   → visible to everyone (anonymised question).
        * is_public=False  → visible only if bidder_id appears in
          ``visible_to_bidder_ids`` OR if the bidder asked the question.
        * If bidder_id is None (owner view) → returns everything.
        """
        await self.get_package(package_id)
        all_qa = await self.qa_repo.q_and_a_for_package(package_id)

        visible: list[dict[str, Any]] = []
        for qa in all_qa:
            if bidder_id is None:
                # Owner perspective - all entries
                allow = True
            else:
                allow = False
                if qa.is_public:
                    allow = True
                elif qa.bidder_id is not None and qa.bidder_id == bidder_id:
                    # Always show the questioner their own thread
                    allow = True
                else:
                    vis = qa.visible_to_bidder_ids or []
                    if str(bidder_id) in {str(b) for b in vis}:
                        allow = True
            if not allow:
                continue
            visible.append(
                {
                    "id": qa.id,
                    "question": qa.question,
                    "answer": qa.answer or "",
                    "asked_at": qa.asked_at,
                    "answered_at": qa.answered_at,
                    "is_public": qa.is_public,
                }
            )

        return {
            "package_id": package_id,
            "bidder_id": bidder_id,
            "entries": visible,
        }

    # ── Invitation email pipeline ─────────────────────────────────────

    @staticmethod
    def render_invitation_email(
        template_subject: str,
        template_body: str,
        *,
        package_code: str,
        package_title: str,
        invitee_email: str,
        invitee_company_name: str,
        sender_name: str = "",
        deadline: str = "",
        action_url: str = "",
    ) -> tuple[str, str]:
        """Merge an invitation-email template with the bidder context.

        Pure function - no I/O. Substitutes ``{placeholder}`` tokens.
        Unknown tokens are left literal so missing context is auditable.
        """
        context = {
            "package_code": package_code,
            "package_title": package_title,
            "invitee_email": invitee_email,
            "invitee_company_name": invitee_company_name,
            "sender_name": sender_name,
            "deadline": deadline,
            "action_url": action_url,
        }
        subj = template_subject
        body = template_body
        for key, value in context.items():
            subj = subj.replace("{" + key + "}", str(value))
            body = body.replace("{" + key + "}", str(value))
        return subj, body

    async def dispatch_invitation_emails(
        self,
        package_id: uuid.UUID,
        *,
        templates: list[dict[str, str]],
        invitation_ids: list[uuid.UUID] | None = None,
        sender_name: str = "",
        sender_email: str = "",
        default_language: str = "en",
    ) -> dict[str, Any]:
        """Render + mark invitations sent. Returns previews per invitee.

        Templates are picked by language with fallback to ``default_language``.
        When the matching template can't be found, the dispatch is skipped
        for that invitee (the caller receives `skipped` counter).
        """
        package = await self.get_package(package_id)
        invitations = await self.invitation_repo.list_for_package(package_id)
        if invitation_ids is not None:
            wanted = {str(i) for i in invitation_ids}
            invitations = [i for i in invitations if str(i.id) in wanted]

        if not templates:
            raise HTTPException(
                status_code=400,
                detail="At least one invitation email template is required",
            )

        tpl_by_lang = {t.get("language", "en"): t for t in templates}
        default_tpl = tpl_by_lang.get(default_language) or tpl_by_lang.get("en") or templates[0]

        previews: list[dict[str, Any]] = []
        sent_count = 0
        skipped = 0
        deadline = package.submission_deadline or ""
        action_url = f"/projects/{package.project_id}/bid-management?highlight={package.id}"

        for inv in invitations:
            if inv.status in ("submitted", "declined", "expired"):
                skipped += 1
                continue
            # We don't store per-invitation language yet, so use the default.
            tpl = default_tpl
            subj, body = self.render_invitation_email(
                tpl.get("subject", ""),
                tpl.get("body", ""),
                package_code=package.code,
                package_title=package.title,
                invitee_email=inv.invitee_email,
                invitee_company_name=inv.invitee_company_name,
                sender_name=sender_name,
                deadline=deadline,
                action_url=action_url,
            )
            # Persist the "sent" markers; the actual SMTP send is done by
            # the notifications module / external mail gateway. We record
            # the dispatch envelope into invitation_log for audit.
            inv.sent_at = _now_iso()
            if inv.status == "pending":
                inv.status = "sent"
            sent_count += 1
            previews.append(
                {
                    "invitee_email": inv.invitee_email,
                    "invitee_company_name": inv.invitee_company_name,
                    "subject": subj,
                    "body": body,
                    "language": tpl.get("language", default_language),
                }
            )

        await self.session.flush()

        # Fire a single event the notifications module subscribes to.
        if sent_count > 0:
            event_bus.publish_detached(
                "bid_management.invitations.dispatched",
                {
                    "package_id": str(package.id),
                    "project_id": str(package.project_id),
                    "count": sent_count,
                    "sender_email": sender_email,
                },
                source_module="bid_management",
            )

        return {
            "package_id": package_id,
            "invitations_sent": sent_count,
            "previews": previews,
            "skipped": skipped,
        }

    # ── Subcontractor scorecard ingestion ─────────────────────────────

    async def record_subcontractor_scorecard(
        self,
        package_id: uuid.UUID,
        bidder_id: uuid.UUID,
        *,
        on_time_score: Decimal,
        quality_score: Decimal,
        safety_score: Decimal,
        commercial_score: Decimal,
        notes: str = "",
    ) -> dict[str, Any]:
        """Capture a post-award performance scorecard against the awarded bid.

        Persists the scorecard payload onto the package metadata and emits
        ``bid_management.subcontractor.scored`` so the subcontractors
        module can update the long-term bidder rating in its own table.
        """
        package = await self.get_package(package_id)
        # Bidder-impersonation guard: the bidder being scored must belong
        # to this package - otherwise a manager on project A could plant
        # a score against project-B's subcontractor in project-A's
        # metadata trail.
        bidder_row = await self.bidder_repo.get_by_id(bidder_id)
        if bidder_row is None or bidder_row.package_id != package_id:
            raise HTTPException(
                status_code=404,
                detail="Bidder not found for this package",
            )
        # The scorecard ranges 0..100 per pillar; the composite is the
        # straight average. Anything outside [0, 100] is clamped, then
        # quantized to 2 dp for deterministic persistence.

        def _clamp(v: Decimal) -> Decimal:
            if v < Decimal("0"):
                return Decimal("0")
            if v > Decimal("100"):
                return Decimal("100")
            return v.quantize(Decimal("0.01"))

        on_time = _clamp(_to_decimal(on_time_score))
        quality = _clamp(_to_decimal(quality_score))
        safety = _clamp(_to_decimal(safety_score))
        commercial = _clamp(_to_decimal(commercial_score))
        composite = ((on_time + quality + safety + commercial) / Decimal("4")).quantize(Decimal("0.01"))

        scorecard = {
            "bidder_id": str(bidder_id),
            "on_time_score": str(on_time),
            "quality_score": str(quality),
            "safety_score": str(safety),
            "commercial_score": str(commercial),
            "composite_score": str(composite),
            "notes": notes,
            "recorded_at": _now_iso(),
        }
        md = dict(package.metadata_ or {})
        scorecards = list(md.get("scorecards") or [])
        scorecards.append(scorecard)
        md["scorecards"] = scorecards
        package.metadata_ = md
        await self.session.flush()

        event_bus.publish_detached(
            "bid_management.subcontractor.scored",
            {
                "package_id": str(package_id),
                "bidder_id": str(bidder_id),
                "composite_score": str(composite),
                "on_time_score": str(on_time),
                "quality_score": str(quality),
                "safety_score": str(safety),
                "commercial_score": str(commercial),
            },
            source_module="bid_management",
        )
        return scorecard
