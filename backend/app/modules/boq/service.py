# OpenConstructionERP - DataDrivenConstruction (DDC)
# CWICR Cost Database Engine · BOQ Module
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
# AGPL-3.0 License · DDC-CWICR-OE-2026
"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠BOQ service - business logic for Bill of Quantities management.

Stateless service layer. Handles:
- BOQ CRUD with project scoping
- Position management with auto-calculated totals
- Section (header row) management
- Markup/overhead CRUD and calculation
- Structured BOQ retrieval with sections, subtotals, and markups
- Default markup template application per region
- Grand total computation
- Event publishing for inter-module communication
- BOQ creation from built-in templates
- Activity log queries
"""

import copy
import logging
import math
import re
import uuid
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import ROUND_HALF_EVEN, Context, Decimal, InvalidOperation
from fractions import Fraction
from functools import cache
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, Final, Literal, NamedTuple

from fastapi import HTTPException, status

if TYPE_CHECKING:
    from app.modules.boq.schemas import PositionLinksResponse
from sqlalchemy import inspect as sa_inspect
from sqlalchemy import not_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import cost_scope
from app.core.currency_registry import money_quantum
from app.core.events import event_bus, publish_after_commit
from app.core.i18n import get_locale
from app.core.i18n import t as i18n_t
from app.core.optimistic_lock import VERSION_CONFLICT_CODE, check_version, lock_current_row
from app.core.stats import percentile
from app.core.validation.messages import translate
from app.database import GUID

# ── CWICR variant snapshot helpers ───────────────────────────────────────
#
# When a BOQ position is applied from a CostItem that carries CWICR
# abstract-resource variants (e.g. concrete C25 / C30 / C35), the position
# stores either the picked variant under ``metadata.variant`` (with
# ``{label, price, index}``) or - when the user accepted the auto-suggested
# average - under ``metadata.variant_default = "mean" | "median"``.
#
# To make the relationship immutable from the position's side, we also write
# ``metadata.variant_snapshot`` with a frozen copy at the moment of choice:
#
#     {
#         "label": str,            # variant label or "average"/"median"
#         "rate": float,           # numeric unit rate captured at this point
#         "currency": str,         # ISO 4217 currency code
#         "captured_at": str,      # UTC ISO-8601 timestamp
#         "source": "user_pick" | "default_mean" | "default_median",
#     }
#
# The snapshot is computed deterministically from the incoming metadata
# (``variant`` / ``variant_default`` / ``variant_stats`` / ``unit_rate``
# / ``currency``) so any later import / cost-DB rate change cannot silently
# rewrite the BOQ position's price.  Callers re-stamp the snapshot only when
# ``variant`` or ``variant_default`` actually changes - a no-op patch leaves
# the existing snapshot intact.


# Same bound as app.core.decimal_types.FiniteDecimal (|v| < 1e22).
_FX_RATE_LIMIT = Decimal(10) ** 22
_SNAPSHOT_RATE_TOLERANCE = Decimal("0.005")
_SNAPSHOT_RATE_QUANTUM = Decimal("0.0001")
# Default context (28 digits) makes quantize raise on rates above ~1e24.
_SNAPSHOT_RATE_CONTEXT = Context(prec=80, rounding=ROUND_HALF_EVEN)
# Position columns a snapshot does not copy: restore owns the row identity, the
# tree and the peer link, and the stamps belong to the row, not to the bill.
_SNAPSHOT_POSITION_SKIP = frozenset(
    {"id", "boq_id", "parent_id", "created_at", "updated_at", "version", "link_group_id", "link_role"}
)
# Required columns without a model default, for snapshots that predate them.
_SNAPSHOT_POSITION_FALLBACKS: dict[str, Any] = {"unit": "pcs", "classification": {}, "metadata": {}}


def _snapshot_rate(value: object) -> float:
    """Unit rate for a variant snapshot: exact Decimal, 4dp half-even, float only for the JSON edge."""
    return float(_to_decimal(value).quantize(_SNAPSHOT_RATE_QUANTUM, context=_SNAPSHOT_RATE_CONTEXT))


def _snapshot_rate_unchanged(stored: object, new_rate: float) -> bool:
    """Whether a stored snapshot rate is within half a cent of the new one."""
    return abs(_to_decimal(stored) - _to_decimal(new_rate)) < _SNAPSHOT_RATE_TOLERANCE


def _stamp_variant_snapshot(
    metadata: dict[str, Any],
    *,
    unit_rate: float | str | Decimal | None,
    currency: str | None,
) -> dict[str, Any]:
    """Add or refresh ``metadata.variant_snapshot`` when the metadata carries
    a ``variant`` (user pick) or ``variant_default`` (auto-average) marker.

    Idempotent: when ``variant_snapshot`` already exists and matches the
    current ``variant`` / ``variant_default``, the existing snapshot is
    preserved (we don't move ``captured_at`` forward on a no-op patch).

    Returns the same metadata dict (mutated in-place) so it can be fed back
    into the SQL UPDATE without an extra alloc.

    Args:
        metadata: BOQ position metadata dict.  Must be safe to mutate.
        unit_rate: The numeric unit rate the caller is about to persist.
            Accepts string / Decimal / float to mirror ``_quantize_money_str``.
        currency: ISO 4217 code captured alongside the rate.  ``None`` is
            allowed; falls back to ``"USD"`` to avoid losing the snapshot.
    """
    variant = metadata.get("variant")
    variant_default = metadata.get("variant_default")

    has_user_pick = (
        isinstance(variant, dict)
        and isinstance(variant.get("label"), str)
        and isinstance(variant.get("price"), int | float)
    )
    has_default = isinstance(variant_default, str) and variant_default in {
        "mean",
        "median",
    }

    if not (has_user_pick or has_default):
        return metadata

    # Numeric rate - quantise lightly so the snapshot never carries a
    # full-precision Decimal that won't survive JSON round-trip.
    rate_val = _snapshot_rate(unit_rate)

    if has_user_pick:
        label = str(variant["label"])
        source = "user_pick"
    else:
        label = "average" if variant_default == "mean" else "median"
        source = f"default_{variant_default}"

    existing = metadata.get("variant_snapshot")
    if (
        isinstance(existing, dict)
        and existing.get("label") == label
        and existing.get("source") == source
        and _snapshot_rate_unchanged(existing.get("rate"), rate_val)
    ):
        # No-op patch - preserve the original captured_at timestamp so the
        # immutability marker doesn't drift on every unrelated metadata
        # update.
        return metadata

    metadata["variant_snapshot"] = {
        "label": label,
        "rate": rate_val,
        "currency": currency or "",
        "captured_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "source": source,
    }
    return metadata


def _stamp_resource_variant_snapshots(
    metadata: dict[str, Any],
    *,
    position_currency: str | None,
) -> dict[str, Any]:
    """Walk ``metadata.resources`` and stamp ``variant_snapshot`` on every
    resource entry that carries a per-resource ``variant`` or
    ``variant_default`` marker.

    Mirrors the position-level helper but operates on each resource dict
    independently so a position composed of multiple variant-bearing CWICR
    items (e.g. concrete C30 + rebar 8mm) keeps an immutable record per
    resource. Currency falls back to the per-resource ``currency`` field
    first, then ``position_currency``, then ``"USD"``.

    Idempotent: a no-op patch leaves existing snapshots intact.
    """
    resources = metadata.get("resources")
    if not isinstance(resources, list):
        return metadata

    for resource in resources:
        if not isinstance(resource, dict):
            continue
        variant = resource.get("variant")
        variant_default = resource.get("variant_default")

        has_user_pick = (
            isinstance(variant, dict)
            and isinstance(variant.get("label"), str)
            and isinstance(variant.get("price"), int | float)
        )
        has_default = isinstance(variant_default, str) and variant_default in {
            "mean",
            "median",
        }

        if not (has_user_pick or has_default):
            continue

        rate_val = _snapshot_rate(resource.get("unit_rate"))

        if has_user_pick:
            label = str(variant["label"])
            source = "user_pick"
        else:
            label = "average" if variant_default == "mean" else "median"
            source = f"default_{variant_default}"

        existing = resource.get("variant_snapshot")
        if (
            isinstance(existing, dict)
            and existing.get("label") == label
            and existing.get("source") == source
            and _snapshot_rate_unchanged(existing.get("rate"), rate_val)
        ):
            continue

        resource_currency = resource.get("currency")
        # Resource currency wins; fall back to position currency; finally
        # leave empty rather than stamping "USD" / "EUR" - both lie when
        # the project is in another currency. The variant_snapshot reader
        # tolerates empty currency and renders the rate as a bare number.
        currency = (
            resource_currency if isinstance(resource_currency, str) and resource_currency else (position_currency or "")
        )

        resource["variant_snapshot"] = {
            "label": label,
            "rate": rate_val,
            "currency": currency,
            "captured_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "source": source,
        }

    return metadata


logger_events = logging.getLogger(__name__ + ".events")
_logger_audit = logging.getLogger(__name__ + ".audit")


async def _safe_publish(
    name: str,
    data: dict[str, Any],
    source_module: str = "oe_boq",
    *,
    session: AsyncSession | None = None,
) -> None:
    """Publish event safely, deferring until after commit when possible.

    When *session* is provided and a transaction is open, the event is
    deferred via ``publish_after_commit`` so that subscribers who open
    their own session can actually see the row the event describes.
    Without this, notification handlers (and any other subscriber that
    opens a fresh session) hit an FK violation on the still-uncommitted
    parent and silently lose the child record.
    """
    try:
        if session is not None:
            publish_after_commit(session, name, data, source_module=source_module)
        else:
            event_bus.publish_detached(name, data, source_module=source_module)
    except Exception:
        logger_events.debug("Event publish skipped (SQLite async): %s", name)


async def _safe_audit(
    session: AsyncSession,
    *,
    action: str,
    entity_type: str,
    entity_id: str | None = None,
    user_id: str | None = None,
    details: dict | None = None,
) -> None:
    """Best-effort audit log - never blocks the caller on failure."""
    try:
        from app.core.audit import audit_log

        await audit_log(
            session,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            user_id=user_id,
            details=details,
        )
    except Exception:
        _logger_audit.debug("Audit log write skipped for %s %s", action, entity_type)


# Re-exported under its own name so ``from app.modules.boq.service import
# DEFAULT_MARKUP_TEMPLATES`` keeps resolving for the readers that predate the
# move. The table itself lives in a module the methodology catalogue can import.
from app.modules.boq.activity_text import activity_description
from app.modules.boq.base_date import ACCEPTED_SHAPES, price_base_day, tax_point
from app.modules.boq.branch_diff import LINEAGE_KEY, lineage_of
from app.modules.boq.budget_basis import is_priced_leaf, is_section_row
from app.modules.boq.final_price import (
    CENT,
    DEDUCTION_KEY,
    FINAL_PRICE,
    MINIMUM_KEY,
    RATE_CARD_KEY,
    ROUNDING_STEP_KEY,
    SOLVABLE_TYPES,
    FinalPriceError,
    charge_of,
    check_solvable,
    is_final_price,
    is_tax_on_top,
    percent_text,
    positive_or_none,
    round_to_step,
    settlement_order,
    tariff_amount,
)
from app.modules.boq.final_price import solve as solve_final_price
from app.modules.boq.gaeb_common import is_excluded_from_total
from app.modules.boq.markup_templates import (
    CONSTRUCTION_TIER_COUNTRIES,
    CONSTRUCTION_TIER_TAX_CODE,
    EDITION_REGIONS,
    region_key_for_country,
    resolve_region_lines,
)
from app.modules.boq.markup_templates import DEFAULT_MARKUP_TEMPLATES as DEFAULT_MARKUP_TEMPLATES
from app.modules.boq.models import (
    BOQ,
    BOQActivityLog,
    BOQMarkup,
    BOQSnapshot,
    Position,
    QuantityLink,
)
from app.modules.boq.peer_lines import (
    MAX_PEER_LINK_IDS,
    PEER,
    PEER_FIELDS,
    PEER_META_KEYS,
    changed_meta_keys,
    peer_metadata,
    same_rate,
    same_unit,
)
from app.modules.boq.price_list_carry import PRICE_LIST_KEY, carry_from_link, linked_cost_item_id
from app.modules.boq.priced_rows import section_row_clause
from app.modules.boq.pricing_mode import MODE_UNIT_PRICE, pricing_mode_of
from app.modules.boq.quantity_factor import BOQ_FACTOR_KEY, parse_factor, priced_quantity, resolve_factor, section_chain
from app.modules.boq.repository import (
    ActivityLogRepository,
    BOQRepository,
    MarkupRepository,
    MoneyRow,
    PositionRepository,
    QuantityLinkRepository,
)
from app.modules.boq.resource_basis import (
    BASIS_KEY,
    PER_POSITION,
    ROW_POSITION_QUANTITY_KEY,
    apply_resource_basis,
    resource_basis,
    rows_at_position_quantities,
)
from app.modules.boq.resource_norms import (
    clear_unit_rate_kept,
    stamp_unit_rate_kept,
    untrusted_buildup_reason,
)
from app.modules.boq.restructure import plan_restructure, to_position_fields, to_section_fields
from app.modules.boq.schemas import (
    TENDER_ADJUSTMENT_CATEGORY,
    ActivityLogList,
    ActivityLogResponse,
    BOQCompareResponse,
    BOQCreate,
    BOQFromTemplateRequest,
    BOQStatisticsResponse,
    BOQUpdate,
    BOQWithPositions,
    BOQWithSections,
    BulkPositionUpdate,
    BulkUpdateResult,
    ComparePositionRow,
    CompareSummary,
    CostBreakdownCategory,
    CostBreakdownMarkup,
    CostBreakdownResource,
    CostBreakdownResponse,
    EstimateClassificationMetrics,
    EstimateClassificationResponse,
    FxMissingAmount,
    MarkupCalculated,
    MarkupCreate,
    MarkupResponse,
    MarkupUpdate,
    PositionCreate,
    PositionResponse,
    PositionUpdate,
    QuantityLinkApplyResponse,
    QuantityLinkApplyResultRow,
    QuantityLinkCreate,
    QuantityLinkRefreshResponse,
    QuantityLinkRefreshRow,
    QuantityLinkResponse,
    QuantityLinkUpdate,
    ResourceCodeLookupResponse,
    ResourceCodeMatch,
    RestructureRequest,
    RestructureResult,
    ScenarioCreate,
    SectionCreate,
    SectionResponse,
    SheetEditRequest,
    TemplateInfo,
    UnitRateAverage,
    check_markup_sign,
)
from app.modules.boq.templates import TEMPLATES
from app.modules.costs.repository import CostItemRepository
from app.modules.i18n_foundation.repository import TaxConfigRepository
from app.modules.i18n_foundation.tax_rules import TaxRateRow, TaxRuleError, active_rows
from app.modules.i18n_foundation.tax_rules import format_rate as format_tax_rate
from app.modules.i18n_foundation.tax_rules import resolve as resolve_tax
from app.modules.i18n_foundation.tax_rules import row_from_orm as tax_row_from_orm

logger = logging.getLogger(__name__)


# The regional markup templates moved to app.modules.boq.markup_templates.
# They are re-exported above so every existing reader keeps working, and they
# left this file because the methodology catalogue now derives its country
# templates from them and cannot import a module that pulls in SQLAlchemy.


def _float_or_none(value: object) -> float | None:
    """Read a stored percentage string as a float, None when it is not a number."""
    try:
        return float(str(value))
    except (TypeError, ValueError):
        return None


def _to_decimal(
    value: str | int | float | Decimal | None,
    default: Decimal = Decimal("0"),
) -> Decimal:
    """Safely coerce a numeric-ish value to Decimal (precision-preserving).

    - Strings are parsed verbatim (so "12.345" stays exact).
    - Floats go through ``repr`` to preserve their true representation
      rather than the display-truncated ``str(float)`` that drops digits.
    - NaN / ±Infinity are rejected - money never uses those - and the
      default is returned instead so downstream arithmetic stays well-defined.
    """
    if value is None:
        return default
    try:
        if isinstance(value, Decimal):
            d = value
        elif isinstance(value, bool):
            # bool is a subclass of int - reject so we don't quietly
            # accept True/False where a number is expected.
            return default
        elif isinstance(value, int):
            d = Decimal(value)
        elif isinstance(value, float):
            d = Decimal(repr(value))
        elif isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                return default
            d = Decimal(stripped)
        else:
            return default
    except (InvalidOperation, ValueError, TypeError):
        return default
    if not d.is_finite():
        return default
    return d


# BUG-MATH01: enforce a fixed 4-decimal-place precision boundary at the
# storage layer.  the architecture guide specifies decimal arithmetic with explicit
# rounding; previously we wrote whatever Decimal multiplication produced
# (e.g. ``99.99 * 0.1 = 9.999``), which leaked binary-float drift in for
# any caller that fed floats in via ``repr``.  Quantising at write time
# turns the column into a NUMERIC(18,4) equivalent regardless of the
# underlying String-vs-Numeric storage choice.
_MONEY_QUANTUM = Decimal("0.0001")


def _quantize_money(value: Decimal) -> Decimal:
    """Round a Decimal to 4 fractional digits using banker's rounding.

    Returns the input unchanged when the value is non-finite - callers
    upstream already guarded those.  ROUND_HALF_EVEN ("banker's rounding")
    is the regulated default for monetary aggregations and avoids the
    upward bias of HALF_UP over millions of line items.
    """
    from decimal import ROUND_HALF_EVEN

    if not value.is_finite():
        return value
    return value.quantize(_MONEY_QUANTUM, rounding=ROUND_HALF_EVEN)


def _quantize_money_str(value: str | int | float | Decimal | None) -> str:
    """Coerce → Decimal → quantize(4dp) → canonical string.

    Used at every write boundary for ``quantity``, ``unit_rate``, and
    ``total`` so the DB never holds more than 4 fractional digits.
    """
    return str(_quantize_money(_to_decimal(value)))


# BUG-B-001 / BUG-B-012: rollup figures (direct_cost, markup amounts,
# net_total, grand_total, section subtotals) must be returned quantised to
# the currency minor unit using *commercial* rounding (ROUND_HALF_UP), not
# the 4dp banker's rounding used for per-line storage and not raw
# full-precision Decimal. Storage stays at 4dp (q×r identity preserved
# per-line); only the aggregate read boundary is snapped to cents so the
# editor (structured), the list endpoint, statistics and cost-breakdown all
# return ONE canonical number for the same BOQ.
_CURRENCY_QUANTUM = Decimal("0.01")


def _round_currency(value: Decimal | float | int | str | None, currency: str | None = None) -> Decimal:
    """Quantise an aggregate monetary value to the currency's minor unit, ROUND_HALF_UP.

    Whole yen, three-decimal dinar; cents when ``currency`` is blank.

    v3 §10 - returns a ``Decimal`` so downstream Pydantic schemas
    typed as ``Decimal`` don't round-trip through float and re-introduce
    precision drift. Non-finite / unparseable input collapses to
    ``Decimal('0.00')`` so a corrupt intermediate never serialises as
    ``NaN`` / ``Infinity``.
    """
    from decimal import ROUND_HALF_UP

    d = value if isinstance(value, Decimal) else _to_decimal(value)
    if not d.is_finite():
        return Decimal("0.00")
    quantum = _CURRENCY_QUANTUM
    if (currency or "").strip():
        quantum = money_quantum(currency)
    return d.quantize(quantum, rounding=ROUND_HALF_UP)


def _coerce_audit_value(value: Any) -> Any:
    """Convert a Position attribute to a JSON-safe primitive (BUG-AUDIT01).

    Activity-log ``changes`` is stored as a JSON column; raw UUID /
    datetime / Decimal instances trip the SQLite JSON serialiser and
    break the diff write entirely.  Stringify them; primitives, dicts
    and lists pass through unchanged.
    """
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, (list, tuple)):
        return [_coerce_audit_value(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _coerce_audit_value(v) for k, v in value.items()}
    return str(value)


def _compute_total(
    quantity: str | int | float | Decimal | None,
    unit_rate: str | int | float | Decimal | None,
) -> str:
    """Compute ``quantity * unit_rate`` preserving exact decimal precision.

    Returns a canonical string representation safe for SQLite storage.
    The product is quantised to 4 decimal places (BUG-MATH01) so aggregate
    drift cannot compound across thousands of lines.
    """
    q = _to_decimal(quantity)
    r = _to_decimal(unit_rate)
    return str(_quantize_money(q * r))


def _resource_line_total(
    quantity: str | int | float | Decimal | None, rate: str | int | float | Decimal | None
) -> Decimal:
    """One resource line total (qty x rate) in exact Decimal, 4dp like a position total."""
    return _quantize_money(_to_decimal(quantity) * _to_decimal(rate))


def _str_to_float(value: str | None) -> float:
    """Convert a string-stored numeric value to float, defaulting to 0.0.

    Used only in section-detection comparisons where exact precision is not
    required. For money arithmetic, use ``_to_decimal`` instead.
    """
    if value is None:
        return 0.0
    try:
        f = float(value)
    except (ValueError, TypeError):
        return 0.0
    # Reject NaN/Infinity - section detection compares against 0.0 and a
    # non-finite value there would make ``_is_section`` misbehave.
    if f != f or f in (float("inf"), float("-inf")):
        return 0.0
    return f


#: The spellings a section header's ``unit`` is stored with. The demo seeders
#: write ``""``; ``create_section`` and every file importer write ``"section"``.
#: One concept written two ways, so both readers of it below take their
#: vocabulary from here rather than each carrying a literal of its own.
SECTION_UNITS: tuple[str, ...] = ("", "section")


def _is_zero(value: object) -> bool:
    """Whether a stored money string (or number) is zero; blank reads as zero."""
    try:
        return Decimal(str(value if value not in (None, "") else "0")) == 0
    except (InvalidOperation, ValueError):
        return False


def _factor_str(value: Any) -> str | None:
    """Store a quantity factor as a plain decimal string; None stays None."""
    factor = parse_factor(value)
    return None if factor is None else format(factor.normalize(), "f")


def _ordinal_between(previous: str | None, following: str | None) -> str | None:
    """A number strictly between two siblings (``01.20`` + ``01.30`` -> ``01.25``), or None without clean room."""
    prev_prefix, prev_dot, prev_tail = (previous or "").rpartition(".")
    next_prefix, next_dot, next_tail = (following or "").rpartition(".")
    if prev_prefix != next_prefix or not (prev_tail.isdecimal() and next_tail.isdecimal()):
        return None
    low, high = int(prev_tail), int(next_tail)
    middle = (low + high) // 2
    if not low < middle < high:
        return None
    return f"{prev_prefix}{prev_dot}{str(middle).zfill(max(len(prev_tail), len(next_tail)))}"


def _is_section(position: Position) -> bool:
    """Determine whether a position is a section/sub-section header.

    A section is any position whose unit is one of :data:`SECTION_UNITS`
    and whose quantity and unit_rate are both zero.
    Sections can exist at any depth (top-level or nested under another section).
    This enables multi-level BOQ hierarchies (3-4+ levels).
    """
    return is_section_row(position)


@dataclass
class _LinkComputation:
    """One evaluation of a quantity-link rule against one model."""

    quantity: Decimal
    contributing: list[str]
    missing: list[str]
    # Variables the left-out elements lacked (Issue #592), never a silent zero.
    missing_variables: list[str]
    values: list[Decimal]


def _as_uuid(value: Any) -> uuid.UUID | None:
    """A UUID out of a UUID or its string; None for anything else."""
    if value is None or isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError):
        return None


@cache
def _snapshot_position_columns() -> tuple[tuple[str, str, bool], ...]:
    """(attribute, snapshot key, holds a UUID) for every Position column a snapshot carries."""
    return tuple(
        (attr.key, attr.columns[0].name, isinstance(attr.columns[0].type, GUID))
        for attr in sa_inspect(Position).column_attrs
        if attr.columns[0].name not in _SNAPSHOT_POSITION_SKIP
    )


def _decimal_overrides(raw: Mapping[str, Any] | None) -> dict[str, Decimal]:
    """Imposed formula variables as exact Decimals; unreadable entries are ignored."""
    out: dict[str, Decimal] = {}
    for key, value in (raw or {}).items():
        try:
            number = Decimal(str(value).strip())
        except (InvalidOperation, ValueError, TypeError):
            continue
        if number.is_finite():
            out[str(key)] = number
    return out


def _snapshot_row_in_total(row: Mapping[str, Any]) -> bool:
    """Whether a serialized snapshot position enters the bill total, as every live rollup decides."""
    meta = row.get("metadata")
    return not is_excluded_from_total(SimpleNamespace(metadata_=meta if isinstance(meta, dict) else {}))


def is_empty_position(position: Any) -> bool:
    """Determine whether a position is a placeholder nobody has filled in yet.

    "Add Position" in the editor creates the row on the server straight away
    and opens its description cell for typing, so a bill legitimately holds
    rows that carry nothing yet. Such a row is not a priced line: it must not
    be counted as one and it must not reach an export. It becomes a real line
    the moment it carries a description or a quantity, which is the first
    thing the estimator types into it.

    Section headers are a separate concept and are never empty in this sense -
    they carry no quantity by definition - so they are excluded here and stay
    subject to :func:`_is_section` alone. Without that guard every seeded
    header (unit ``""``, and often no description) would read as empty and
    vanish from the exports that render it.

    ``total`` is always ``quantity x unit_rate`` (:func:`_compute_total`), so a
    row this returns ``True`` for provably carries no money: dropping it from
    an export can never change what that export sums to.

    Args:
        position: An ORM ``Position`` or any response object exposing
            ``description``, ``quantity``, ``unit`` and ``unit_rate``.

    Returns:
        True when the row carries neither a description nor a quantity.
    """
    if _is_section(position):
        return False
    description = (getattr(position, "description", "") or "").strip()
    return not description and _to_decimal(getattr(position, "quantity", 0)) == 0


def exportable_positions(positions: Iterable[Any]) -> list[Any]:
    """Narrow a position list to the rows an export is allowed to emit.

    Drops the placeholder rows :func:`is_empty_position` identifies and keeps
    everything else, section headers included - a header is structure an
    export needs, an untouched blank line is not.
    """
    return [p for p in positions if not is_empty_position(p)]


def _stamp_resource_breakdown(metadata: dict[str, Any]) -> None:
    """Stamp ``metadata['resource_breakdown']`` from ``metadata['resources']``.

    Canonical server-side M/L/E rollup: ``{type: {"total": float, "pct": float}}``
    mirroring the shape written by the assembly apply path
    (``assemblies/service.py``) and the demo seeder's
    ``_resource_breakdown_rollup``. Each resource contributes its ``total``
    when present, else ``quantity * unit_rate`` (the per-unit norm convention).
    When resources are absent/empty or the rolled subtotal is not positive,
    any previously stamped ``resource_breakdown`` is removed so a stale split
    never survives a resources wipe (audit m5).
    ``float`` values in JSONB metadata follow the existing convention there.
    """
    resources = metadata.get("resources")
    if not isinstance(resources, list) or not resources:
        metadata.pop("resource_breakdown", None)
        return
    totals: dict[str, Decimal] = {}
    for res in resources:
        if not isinstance(res, dict):
            continue
        rtype = str(res.get("type") or "other")
        if res.get("total") is not None:
            try:
                ttl = Decimal(str(res.get("total")))
            except (ArithmeticError, ValueError):
                ttl = Decimal("0")
        else:
            try:
                ttl = Decimal(str(res.get("quantity") or 0)) * Decimal(str(res.get("unit_rate") or 0))
            except (ArithmeticError, ValueError):
                ttl = Decimal("0")
        if not ttl.is_finite():
            ttl = Decimal("0")
        totals[rtype] = totals.get(rtype, Decimal("0")) + ttl
    subtotal = sum(totals.values(), Decimal("0"))
    if subtotal <= 0:
        metadata.pop("resource_breakdown", None)
        return
    metadata["resource_breakdown"] = {
        rtype: {
            "total": float(ttl),
            "pct": float((ttl / subtotal) * Decimal("100")),
        }
        for rtype, ttl in totals.items()
    }


def _has_contributing_resources(resources: Any) -> bool:
    """True when ``resources`` holds a resource that actually prices the line.

    A position's ``unit_rate`` is derived (``Σ quantity × unit_rate``) and its
    grid cell is locked ONLY when it carries a *contributing* resource: a
    non-empty list with at least one entry whose ``quantity`` is a finite,
    non-zero number. An empty list, an absent list, or a list whose every
    entry has a zero / blank / non-numeric quantity counts as HAVING NO
    RESOURCES - the ``unit_rate`` stays a directly-editable manual value and is
    never auto-derived (and, critically, is never overwritten with a 0 sum when
    a blank/zero-quantity resource row is added).

    Mirrors the frontend ``hasContributingResources`` so the editable predicate
    and this derive decision agree on what "resource-driven" means. Pure - no
    DB I/O.
    """
    if not isinstance(resources, list):
        return False
    for r in resources:
        if not isinstance(r, dict):
            continue
        try:
            qty = Decimal(str(r.get("quantity", 0)))
        except (InvalidOperation, ValueError, TypeError):
            continue
        if qty != 0:
            return True
    return False


def _resource_total_in_base(
    resources: list[dict[str, Any]],
    fx_rates_map: dict[str, str] | None,
    base_currency: str,
) -> Decimal:
    """Sum convertible resource subtotals in base currency.

    Missing or unusable foreign FX excludes that amount from the base total.
    The resource-summary response reports excluded amounts by source currency.
    """
    if not resources:
        return Decimal("0")
    base = (base_currency or "").upper()
    total = Decimal("0")
    for r in resources:
        if not isinstance(r, dict):
            continue
        qty = _to_decimal(r.get("quantity"))
        rate = _to_decimal(r.get("unit_rate"))
        sub = qty * rate
        code = str(r.get("currency") or "").strip().upper()
        sub = _position_total_in_base(str(sub), code, fx_rates_map, base)
        total += sub
    return total


def _derived_unit_rate_str(
    resources: list[dict[str, Any]],
    metadata: Any,
    quantity: Any,
    fx_rates_map: dict[str, str] | None,
    base_currency: str,
) -> str:
    """The unit rate a position's resource rows derive, quantised for storage.

    Per-unit rows (the default): ``sum(quantity * unit_rate)``. Rows entered for
    the whole position (``resource_basis.PER_POSITION``): their total divided
    by the position quantity, computed from the entered quantities so a norm
    that does not terminate never enters the sum. A quantity of zero falls back
    to the per-unit sum, which the stored norms still carry.

    The rate is rounded half up to the base currency's minor unit: the rate the
    grid, the offer and the export print is the rate the total multiplies.
    """
    qty = _to_decimal(quantity)
    if resource_basis(metadata) == PER_POSITION and qty > 0:
        position_sum = _resource_total_in_base(rows_at_position_quantities(resources), fx_rates_map, base_currency)
        return _rate_at_minor_unit(position_sum / qty, base_currency)
    return _rate_at_minor_unit(_resource_total_in_base(resources, fx_rates_map, base_currency), base_currency)


def _rate_at_minor_unit(rate: Decimal, currency: str | None) -> str:
    """A derived unit rate rounded half up to the currency's minor unit, 2 places when unknown."""
    from decimal import ROUND_HALF_UP

    from app.core.money import minor_units

    if not rate.is_finite():
        return _quantize_money_str(rate)
    places = minor_units(currency) if currency else 2
    return _quantize_money_str(rate.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP))


def _detect_resource_fx_warnings(
    resources: list[dict[str, Any]] | None,
    fx_rates_map: dict[str, str] | None,
    base_currency: str,
) -> list[str]:
    """Collect foreign resource currencies with missing or unusable FX.

    The base rollup excludes these amounts; callers surface the codes so the
    user can add or repair rates in Project Settings. Pure function, no DB I/O.
    """
    if not isinstance(resources, list) or not resources:
        return []
    base = (base_currency or "").strip().upper()
    missing: list[str] = []
    seen: set[str] = set()
    for r in resources:
        if not isinstance(r, dict):
            continue
        raw = r.get("currency")
        if not isinstance(raw, str):
            # Mirror ``_resource_total_in_base`` permissiveness elsewhere
            # but reject non-string currency fields here: they almost
            # always indicate malformed input (an int leaking in from a
            # bad parser) and rolling them up as warnings would surface
            # noise instead of actionable codes in the UI badge.
            continue
        code = raw.strip().upper()
        if not code or code == base:
            continue
        if resource_fx_factor(code, base, fx_rates_map) is not None:
            continue
        if code in seen:
            continue
        seen.add(code)
        missing.append(code)
    return missing


def resource_fx_factor(
    currency: str | None,
    base_currency: str | None,
    fx_rates_map: dict[str, str] | None,
) -> Decimal | None:
    """The multiplier that converts ``currency`` into ``base_currency``.

    This is the project's FX policy stated once, so callers stop restating it.
    It was written out by hand in at least four places, and an inline copy of a
    shared rule is a thing that can drift on its own without anybody grepping
    for it, because there is no shared name to grep.

    Deliberately numeric-type agnostic: it returns a factor rather than a
    converted amount, so a ``Decimal`` caller and a ``float`` caller can share
    the decision without either changing its arithmetic.

    Args:
        currency: The amount's own ISO code. Blank means "already base".
        base_currency: The project's base ISO code. Blank means "no base
            declared", in which case nothing can be said to need converting.
        fx_rates_map: ``{code: rate}``, units of base per 1 unit of foreign.

    Returns:
        ``1.0`` when no conversion is needed - blank currency, no declared
        base, or the amount is already in the base currency.

        The rate when a usable one exists. Usable means finite and strictly
        positive: a zero, negative, infinite or unparseable rate is not a
        conversion, it is a corrupt table entry.

        ``None`` when a conversion IS needed and no usable rate exists. That
        is the case the caller has to make a decision about, and returning
        ``None`` rather than ``1.0`` is the whole point of this function: the
        two are numerically identical and mean opposite things. Silently
        multiplying by one is how an unconvertible amount joins a base-currency
        total without anybody noticing.
    """
    code = (currency or "").strip().upper()
    base = (base_currency or "").strip().upper()
    if not code or not base or code == base:
        return Decimal("1")

    raw = (fx_rates_map or {}).get(code)
    if raw is None:
        return None
    rate = _to_decimal(raw, default=Decimal("-1"))
    if rate <= 0 or rate >= _FX_RATE_LIMIT:
        return None
    return rate


def _project_fx_map(project: object | None) -> dict[str, str]:
    """Project the ``Project.fx_rates`` JSON list into ``{code: rate}``.

    Defensive against missing attribute / malformed entries - returns an
    empty dict in any error path so callers can pass it through
    ``_resource_total_in_base`` without further guards.
    """
    if project is None:
        return {}
    raw = getattr(project, "fx_rates", None)
    if not isinstance(raw, list):
        return {}
    out: dict[str, str] = {}
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        code = str(entry.get("code") or "").strip().upper()
        rate = str(entry.get("rate") or "").strip()
        if code and rate:
            out[code] = rate
    return out


def _position_currency(pos: Position) -> str:
    """Resolve a position's home currency from its metadata.

    Mirrors the grid path (``groupPositionsIntoSections`` in the frontend
    ``api.ts``, the Issue #131 fix the user verified): the per-position
    ``metadata.currency`` is authoritative. ``project_currency`` /
    ``position_currency`` are accepted as legacy fallbacks so older
    imported rows keep converting. Empty → "" (caller treats as base).
    """
    return _currency_of_line(getattr(pos, "metadata_", None))


def _currency_of_line(meta: object) -> str:
    """:func:`_position_currency` for a caller that holds the metadata only."""
    if not isinstance(meta, dict):
        return ""
    for key in ("currency", "position_currency", "project_currency"):
        val = meta.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip().upper()
    return ""


def _position_total_in_base(
    total: str | None,
    currency_code: str | None,
    fx_rates_map: dict[str, str] | None,
    base_currency: str,
) -> Decimal:
    """Convert one position's stored ``total`` into the project BASE currency.

    Issue #111 - sibling of #131, which fixed this exact defect in the grid
    path (``groupPositionsIntoSections``). ``get_boq_structured`` powers the
    CSV / Excel / PDF exports and was summing foreign-currency ``total``
    strings straight into the base-currency Direct Cost / Grand Total.

    Missing currency is treated as base. A foreign amount with no usable
    positive rate is excluded from the base total and reported separately by
    the resource summary. Negative amounts remain valid credits.
    """
    amount = _to_decimal(total)
    base = (base_currency or "").strip().upper()
    code = (currency_code or "").strip().upper()
    factor = resource_fx_factor(code, base, fx_rates_map)
    if factor is None:
        return Decimal("0")
    if code and base and code != base:
        amount *= factor
    return amount


def _leaf_total_base_with_resources(
    pos: object,
    fx_rates_map: dict[str, str] | None,
    base_currency: str,
) -> Decimal:
    """Convert a leaf position's total into the project BASE currency.

    Issue #111 (skolodi follow-up) - ``_position_total_in_base`` only ever
    converted a position whose ``metadata.currency`` was set.  The
    contributor's real data (``Prueba_2.csv``) is the shape that path can
    never catch: the position carries NO ``metadata.currency`` but its
    ``metadata.resources`` are priced in a foreign currency.  At write
    time ``update_position`` derives ``unit_rate = Σ(r.quantity ×
    r.unit_rate)`` with no FX conversion, so the stored position ``total``
    silently mixes foreign-resource money into the base-currency rollup -
    a USD 25 000 resource in an ARS project rolled up as 25 000 ARS.

    Resolution order:

    * If the position has ``metadata.resources``, the per-unit ``unit_rate``
      is the sum of each resource's ``quantity × unit_rate`` converted
      from its own currency (``_resource_total_in_base`` semantics).  The
      position total is then ``position.quantity × that converted
      per-unit rate`` - exactly mirroring how ``update_position`` builds
      ``total`` from ``unit_rate``, but now currency-correct.  This fixes
      BOTH places the contributor circled (the per-position resource
      subtotal AND the section subtotal that sums these leaves).

    * Otherwise fall back to the established position-level
      ``_position_total_in_base`` / ``_position_currency`` path so legacy
      ``metadata.currency`` positions keep their verified #131 behaviour.

    Pure function - no DB I/O.  Safe to call from the structured rollup,
    compare, and export paths.
    """
    if is_excluded_from_total(pos):
        # A Bedarfsposition ohne Gesamtbetrag is priced but never summed.
        return Decimal("0")
    meta = getattr(pos, "metadata_", None)
    if not isinstance(meta, dict):
        meta = getattr(pos, "metadata", None)
    resources = meta.get("resources") if isinstance(meta, dict) else None

    has_priced_resources = (
        isinstance(resources, list) and len(resources) > 0 and any(isinstance(r, dict) for r in resources)
    )
    if has_priced_resources:
        # If NONE of the resources carries a foreign currency the
        # position total is already wholly in base - keep the stored
        # decimal (preserves the exact 4 dp string the editor wrote and
        # avoids a float roundtrip through the resource sum).
        base = (base_currency or "").strip().upper()
        any_foreign = any(
            isinstance(r, dict) and str(r.get("currency") or "").strip().upper() not in ("", base) for r in resources
        )
        if not any_foreign:
            return _position_total_in_base(
                getattr(pos, "total", "0"),
                _position_currency(pos) if hasattr(pos, "metadata_") or hasattr(pos, "metadata") else "",
                fx_rates_map,
                base_currency,
            )
        # Per-unit rate, currency-converted across mixed resource
        # currencies, then scaled by the position quantity (resources
        # are per-unit norms - same convention update_position uses to
        # build unit_rate then total).
        per_unit_base = _to_decimal(str(_resource_total_in_base(resources, fx_rates_map, base_currency)))
        qty = _to_decimal(getattr(pos, "quantity", "0"))
        return per_unit_base * qty

    return _position_total_in_base(
        getattr(pos, "total", "0"),
        _position_currency(pos),
        fx_rates_map,
        base_currency,
    )


def _own_currency_amounts(pos: object, base_currency: str) -> dict[str, Decimal]:
    """One line's money in its own currencies, split as :func:`_leaf_total_base_with_resources` adds it up.

    The key ``""`` is money without a currency code, which counts as the project's.
    """
    if is_excluded_from_total(pos):
        return {}
    base = (base_currency or "").strip().upper()
    meta = getattr(pos, "metadata_", None)
    resources = meta.get("resources") if isinstance(meta, dict) else None
    rows = [r for r in resources if isinstance(r, dict)] if isinstance(resources, list) else []
    codes = [str(r.get("currency") or "").strip().upper() for r in rows]
    if not any(code not in ("", base) for code in codes):
        return {_position_currency(pos): _to_decimal(getattr(pos, "total", "0"))}  # type: ignore[arg-type]
    quantity = _to_decimal(getattr(pos, "quantity", "0"))
    amounts: dict[str, Decimal] = {}
    for row, code in zip(rows, codes, strict=True):
        amount = quantity * _to_decimal(row.get("quantity")) * _to_decimal(row.get("unit_rate"))
        amounts[code] = amounts.get(code, Decimal("0")) + amount
    return amounts


def _readable(value: Any, fallback: str | None) -> Any:
    """The stored number as written, or ``fallback`` where it is none, so one bad cell cannot fail a bill."""
    return fallback if value is None or _is_unreadable(value) else value


def _is_unreadable(value: Any) -> bool:
    """Whether a stored number is neither blank nor a finite number."""
    return value is not None and str(value).strip() != "" and not _to_decimal(value, Decimal("NaN")).is_finite()


#: Where ``BOQSnapshot.snapshot_data`` says how ``total_value`` was computed; absent on older snapshots.
SNAPSHOT_TOTALS_KEY: Final = "totals"

_TOTAL_FLAG_KEYS = ("is_total_complete", "fx_missing", "blended_currencies", "unresolved_markups", "unreadable_lines")


def total_flags(money: Mapping[str, Any]) -> dict[str, Any]:
    """The completeness fields of one :meth:`BOQService.compute_boq_totals` entry."""
    return {key: money[key] for key in _TOTAL_FLAG_KEYS if key in money}


class _TotalAudit:
    """Collects what a base-currency sum over a bill's lines leaves out or adds up unconverted."""

    def __init__(self, base_currency: str, fx_map: dict[str, str] | None) -> None:
        self._base = (base_currency or "").strip().upper()
        self._fx_map = fx_map
        self._missing: dict[str, tuple[Decimal, int]] = {}
        self._codes: set[str] = set()
        self._unreadable: list[str] = []

    def add(self, pos: Position) -> None:
        """Look at one line; a section header or a line outside the total is ignored."""
        if _is_section(pos) or is_excluded_from_total(pos):
            return
        if any(_is_unreadable(value) for value in (pos.quantity, pos.unit_rate, pos.total)):
            self._unreadable.append(pos.ordinal or "")
        for code, amount in _own_currency_amounts(pos, self._base).items():
            if not amount:
                continue
            self._codes.add(code)
            if resource_fx_factor(code, self._base, self._fx_map) is None:
                known, count = self._missing.get(code, (Decimal("0"), 0))
                self._missing[code] = (known + amount, count + 1)

    def flags(self, unresolved_markups: Sequence[dict[str, Any]] = ()) -> dict[str, Any]:
        """The fields of :class:`~app.modules.boq.schemas.TotalFlags`."""
        missing = [
            {"currency": code, "amount": _round_currency(amount, code), "position_count": count}
            for code, (amount, count) in sorted(self._missing.items())
        ]
        named = sorted(self._codes - {""})
        blended = named if not self._base and len(named) > 1 else []
        return {
            "is_total_complete": not (missing or blended or unresolved_markups or self._unreadable),
            "fx_missing": missing,
            "blended_currencies": blended,
            "unresolved_markups": list(unresolved_markups),
            "unreadable_lines": list(self._unreadable),
        }


@dataclass(frozen=True)
class PricedLine:
    """One line that enters the bill total, with its amount in the project currency."""

    id: uuid.UUID
    ordinal: str
    description: str
    unit: str
    quantity: str
    unit_rate: str
    total: Decimal


@dataclass(frozen=True)
class PricedBill:
    """The lines an analysis may rank or simulate: they add up to ``direct_cost``."""

    project_id: uuid.UUID
    currency: str
    lines: list[PricedLine]
    direct_cost: Decimal
    #: Fields of ``TotalFlags``; a line whose whole amount has no rate is named here, not in ``lines``.
    flags: dict[str, Any]


def _pair_repeated(olds: Sequence[Position], news: Sequence[Position]) -> list[tuple[Position | None, Position | None]]:
    """Pair the lines two bills hold under one match key: equal ordinals first, the rest in order."""
    left = list(news)
    matched: dict[int, Position] = {}
    for index, old in enumerate(olds):
        same = next((new for new in left if new.ordinal == old.ordinal), None)
        if same is not None:
            matched[index] = same
            left.remove(same)
    for index in range(len(olds)):
        if index not in matched and left:
            matched[index] = left.pop(0)
    return [*((old, matched.get(index)) for index, old in enumerate(olds)), *((None, new) for new in left)]


def _unresolved_markup(markup: BOQMarkup, reason: str, detail: str) -> dict[str, Any]:
    return {"id": markup.id, "name": markup.name or "", "reason": reason, "detail": detail}


def _unreadable_markups(markups: Iterable[BOQMarkup]) -> list[dict[str, Any]]:
    """Active lines whose stored rate or amount is not a number; the cascade prices them at zero."""
    out: list[dict[str, Any]] = []
    for markup in markups:
        kind = (markup.markup_type or "percentage").lower()
        value = {"percentage": markup.percentage, "fixed": markup.fixed_amount}.get(kind)
        if markup.is_active and _is_unreadable(value):
            out.append(_unresolved_markup(markup, "unreadable_value", str(value)))
    return out


#: Word-shaped ``confidence`` values persisted by older seeds and importers,
#: which the numeric 0-1 contract has no room for. Read back as representative
#: floats rather than dropped, because a PATCH that answered 422 on one of these
#: rows stopped the whole grid saving. ``estimate_basis.derivation`` folds the
#: same three words and says why it repeats the map instead of importing it.
_CONFIDENCE_LABELS: dict[str, float] = {"high": 0.9, "medium": 0.6, "med": 0.6, "low": 0.3}


def _coerce_confidence(raw: object) -> float | None:
    """Best-effort coerce a stored confidence value to a float in 0.0-1.0.

    Args:
        raw: Whatever the column holds - a number, a numeric string, one of the
            legacy labels, or something unparseable.

    Returns:
        The confidence as a float, or None when the row claims none and when the
        stored value cannot be read as one. Non-finite values come back None
        too: NaN and Infinity are not JSON, and a response that carries them is
        rejected by the client rather than merely wrong.
    """
    if raw is None or raw == "":
        return None
    if isinstance(raw, (int, float)):
        value = float(raw)
    else:
        text = str(raw).strip().lower()
        if text in _CONFIDENCE_LABELS:
            return _CONFIDENCE_LABELS[text]
        try:
            value = float(text)
        except ValueError:
            return None
    if value != value or value in (float("inf"), float("-inf")):
        return None
    return value


def _cost_item_id_of(pos: object) -> uuid.UUID | None:
    """Issue #79: the CostItem this line is linked to, from its metadata.

    Args:
        pos: A Position ORM instance, or any row-shaped object standing in for
            one.

    Returns:
        The linked cost item id, or None for rows that pre-date the linkage.
        A non-UUID string is data rather than a programming error - metadata is
        written by clients too - so it reads as None instead of breaking a GET.
    """
    raw_meta = getattr(pos, "metadata_", None)
    if not isinstance(raw_meta, dict):
        return None
    raw_cid = raw_meta.get("cost_item_id")
    if not raw_cid:
        return None
    try:
        return uuid.UUID(str(raw_cid))
    except (ValueError, TypeError):
        return None


def build_position_response(pos: Position) -> PositionResponse:
    """Build a PositionResponse from a Position ORM instance.

    The single builder for this entity. It used to have a twin in the router,
    and the twin is how issue #457 shipped half-done in v16.8.1: the whole-bill
    read answered the norm provenance and every single-position read answered
    null about the same row. Six fields had drifted, in both directions, so a
    client's answer depended on which endpoint it asked. Adding a field here now
    reaches every endpoint that returns a position.

    ``linked_instance_count`` is the one thing deliberately left unset. It needs
    a project-wide query per row, so the list paths do not pay for it and
    ``router._position_to_response_with_links`` fills it in for the single-
    position endpoints that can afford it.

    Args:
        pos: The position to render. Read with ``getattr`` throughout, because
            this also runs over rows built by fixtures and by importers that
            construct a Position without touching every column.

    Returns:
        The position as the API returns it, from any endpoint.
    """
    return PositionResponse(
        id=pos.id,
        boq_id=pos.boq_id,
        parent_id=pos.parent_id,
        ordinal=pos.ordinal,
        description=pos.description,
        unit=pos.unit,
        # BUG-B-011: pass the exact stored 4 dp decimal strings straight
        # through - PositionResponse now types these as Decimal and
        # serialises a plain string, so large totals round-trip exactly
        # instead of being truncated by a float coercion here.
        quantity=_readable(pos.quantity, "0"),
        net_quantity=_readable(getattr(pos, "net_quantity", None), None),
        quantity_factor=_readable(getattr(pos, "quantity_factor", None), None),
        quantity_factor_note=getattr(pos, "quantity_factor_note", None),
        unit_rate=_readable(pos.unit_rate, "0"),
        total=_readable(pos.total, "0"),
        net_cost_rate=_readable(getattr(pos, "net_cost_rate", None), None),
        target_rate=_readable(getattr(pos, "target_rate", None), None),
        sale_rate=_readable(getattr(pos, "sale_rate", None), None),
        wbs_id=getattr(pos, "wbs_id", None),
        cost_code_id=getattr(pos, "cost_code_id", None),
        classification=pos.classification,
        source=pos.source,
        # Label-tolerant: a seed row storing "high" reads back 0.9 rather than
        # the 0.0 a plain float coercion produced, which is what the single-
        # position endpoints already answered for the same row.
        confidence=_coerce_confidence(pos.confidence),
        # Issue #453.
        risk_dispersion=(
            _str_to_float(pos.risk_dispersion) if getattr(pos, "risk_dispersion", None) is not None else None
        ),
        price_basis=getattr(pos, "price_basis", None),
        cad_element_ids=pos.cad_element_ids,
        # Issue #347: surface the owning BIM model so the grid picker resolves
        # against the right model in multi-model projects.
        cad_model_id=getattr(pos, "cad_model_id", None),
        validation_status=pos.validation_status,
        metadata_=pos.metadata_,
        sort_order=pos.sort_order,
        created_at=pos.created_at,
        updated_at=pos.updated_at,
        # Issue #79: the CostItem linkage, read back out of the metadata the
        # client sent it in.
        cost_item_id=_cost_item_id_of(pos),
        # BUG-CONCURRENCY01: the row's optimistic-concurrency token, so clients
        # can echo it on the next PATCH.
        version=int(getattr(pos, "version", 0) or 0),
        # Issue #127: surface the reuse-group fields read-only.
        reference_code=getattr(pos, "reference_code", None),
        link_role=getattr(pos, "link_role", None),
        link_group_id=getattr(pos, "link_group_id", None),
        # Issue #457: the production norm this line was priced from, read-only.
        # Written at the storage boundary from the metadata, not accepted from a
        # client: it is provenance, and a caller that could set it could claim a
        # norm predicted a price it never saw.
        norm_id=getattr(pos, "norm_id", None),
        norm_work_key=getattr(pos, "norm_work_key", None),
        image_document_id=getattr(pos, "image_document_id", None),
    )


def _build_markup_response(markup: BOQMarkup) -> MarkupResponse:
    """Build a MarkupResponse from a BOQMarkup ORM instance."""
    return MarkupResponse(
        id=markup.id,
        boq_id=markup.boq_id,
        name=markup.name,
        markup_type=markup.markup_type,
        category=markup.category,
        percentage=_str_to_float(markup.percentage),
        fixed_amount=_str_to_float(markup.fixed_amount),
        apply_to=markup.apply_to,
        sort_order=markup.sort_order,
        is_active=markup.is_active,
        scope_position_id=markup.scope_position_id,
        overrides_id=markup.overrides_id,
        metadata_=markup.metadata_,
        created_at=markup.created_at,
        updated_at=markup.updated_at,
    )


# ── AACE 18R-97 classification table ─────────────────────────────────────────

_AACE_CLASSES: dict[int, dict[str, str | int]] = {
    5: {
        "label": "Screening / Order of Magnitude",
        "accuracy_low": "-50%",
        "accuracy_high": "+100%",
        "definition_low": 0,
        "definition_high": 2,
        "methodology": (
            "Capacity-factored, parametric models, judgment, or analogy. Based on very limited project information."
        ),
    },
    4: {
        "label": "Feasibility / Study",
        "accuracy_low": "-30%",
        "accuracy_high": "+50%",
        "definition_low": 1,
        "definition_high": 15,
        "methodology": (
            "Equipment-factored or parametric models. Based on schematic or conceptual design information."
        ),
    },
    3: {
        "label": "Budget / Authorization",
        "accuracy_low": "-20%",
        "accuracy_high": "+30%",
        "definition_low": 10,
        "definition_high": 40,
        "methodology": (
            "Semi-detailed unit costs with assembly-level line items. Based on preliminary design or developed design."
        ),
    },
    2: {
        "label": "Control / Bid / Tender",
        "accuracy_low": "-15%",
        "accuracy_high": "+20%",
        "definition_low": 30,
        "definition_high": 75,
        "methodology": (
            "Detailed unit costs with forced detailed takeoff. Based on detailed design or tender documentation."
        ),
    },
    1: {
        "label": "Definitive / Check / Bid",
        "accuracy_low": "-10%",
        "accuracy_high": "+15%",
        "definition_low": 65,
        "definition_high": 100,
        "methodology": (
            "Detailed unit costs with detailed takeoff and resource-loaded schedule. "
            "Based on complete or near-complete design."
        ),
    },
}

# ── Canadian CCA estimate classification ─────────────────────────────────────
# Based on the Canadian Construction Association / Treasury Board practice.
# Classes use letters (D least defined through A most defined) rather than
# AACE's reverse-numbered 5-to-1 scale.

_CA_CCA_CLASSES: dict[str, dict[str, str | int]] = {
    "D": {
        "label": "Order of Magnitude",
        "accuracy_low": "-30%",
        "accuracy_high": "+50%",
        "definition_low": 0,
        "definition_high": 5,
        "methodology": (
            "High-level estimate based on gross floor area or capacity, used for initial project screening. "
            "Comparable to AACE Class 5/4."
        ),
    },
    "C": {
        "label": "Substantive Estimate",
        "accuracy_low": "-15%",
        "accuracy_high": "+30%",
        "definition_low": 5,
        "definition_high": 30,
        "methodology": (
            "Based on schematic design with elemental unit rates and outline specification. Comparable to AACE Class 3."
        ),
    },
    "B": {
        "label": "Detailed Estimate",
        "accuracy_low": "-10%",
        "accuracy_high": "+15%",
        "definition_low": 30,
        "definition_high": 70,
        "methodology": (
            "Based on developed design with detailed quantity takeoff and trade-level pricing. "
            "Comparable to AACE Class 2."
        ),
    },
    "A": {
        "label": "Pre-tender Estimate",
        "accuracy_low": "-5%",
        "accuracy_high": "+10%",
        "definition_low": 65,
        "definition_high": 100,
        "methodology": (
            "Based on complete or near-complete tender documentation with firm subcontractor and supplier pricing. "
            "Comparable to AACE Class 1."
        ),
    },
}

# ── Classification system registry ───────────────────────────────────────────
# Maps a system key to (classes_dict, determiner_function). Country packs
# register their own system here so the service resolves the right table
# at runtime from the project's country_code.

_ClassesTable = dict[int, dict[str, str | int]] | dict[str, dict[str, str | int]]
_Determiner = Callable[..., int | str]

ESTIMATE_CLASSIFICATION_SYSTEMS: dict[str, tuple[_ClassesTable, _Determiner]] = {}


def _determine_aace_class(
    total_positions: int,
    rate_pct: float,
    resource_pct: float,
) -> int:
    """Determine AACE class from position count and completeness percentages.

    Rules (evaluated top-to-bottom, first match wins):
    - Class 5: < 5 positions or < 20% have rates
    - Class 4: < 20 positions or < 50% complete
    - Class 3: < 50 positions or < 75% complete
    - Class 2: < 100 positions or < 90% complete with resources
    - Class 1: 100+ positions, 90%+ complete with resources
    """
    if total_positions < 5 or rate_pct < 20:
        return 5
    if total_positions < 20 or rate_pct < 50:
        return 4
    if total_positions < 50 or rate_pct < 75:
        return 3
    if total_positions < 100 or resource_pct < 90:
        return 2
    return 1


def _determine_ca_class(
    total_positions: int,
    rate_pct: float,
    resource_pct: float,
) -> str:
    """Determine Canadian CCA estimate class (D/C/B/A) from completeness.

    Mirrors the AACE thresholds mapped onto the four-letter Canadian scale.
    """
    if total_positions < 10 or rate_pct < 30:
        return "D"
    if total_positions < 50 or rate_pct < 70:
        return "C"
    if total_positions < 100 or resource_pct < 85:
        return "B"
    return "A"


# Register both systems after the functions are defined.
ESTIMATE_CLASSIFICATION_SYSTEMS["aace"] = (_AACE_CLASSES, _determine_aace_class)
ESTIMATE_CLASSIFICATION_SYSTEMS["ca_cca"] = (_CA_CCA_CLASSES, _determine_ca_class)

# Country code to classification system. Extend this mapping when a new
# jurisdiction ships its own estimate class taxonomy.
_COUNTRY_CLASSIFICATION_SYSTEM: dict[str, str] = {
    "CA": "ca_cca",
}


def _resolve_classification_system(country_code: str | None) -> str:
    """Return the classification system key for a country, defaulting to AACE."""
    if country_code:
        return _COUNTRY_CLASSIFICATION_SYSTEM.get(country_code.strip().upper(), "aace")
    return "aace"


def _build_classification(
    total_positions: int,
    positions_with_rates: int,
    positions_with_resources: int,
    positions_with_classification: int,
    system: str = "aace",
) -> EstimateClassificationResponse:
    """Build an EstimateClassificationResponse from raw metric counts."""
    rate_pct = (positions_with_rates / total_positions * 100) if total_positions > 0 else 0.0
    resource_pct = (positions_with_resources / total_positions * 100) if total_positions > 0 else 0.0
    classification_pct = (positions_with_classification / total_positions * 100) if total_positions > 0 else 0.0

    classes_table, determiner = ESTIMATE_CLASSIFICATION_SYSTEMS.get(system, ESTIMATE_CLASSIFICATION_SYSTEMS["aace"])
    est_class = determiner(total_positions, rate_pct, resource_pct)
    class_info = classes_table[est_class]  # type: ignore[index]

    return EstimateClassificationResponse(
        estimate_class=est_class,
        classification_system=system,
        class_label=str(class_info["label"]),
        accuracy_low=str(class_info["accuracy_low"]),
        accuracy_high=str(class_info["accuracy_high"]),
        definition_level_low=int(class_info["definition_low"]),
        definition_level_high=int(class_info["definition_high"]),
        methodology=str(class_info["methodology"]),
        metrics=EstimateClassificationMetrics(
            total_positions=total_positions,
            positions_with_rates=positions_with_rates,
            positions_with_resources=positions_with_resources,
            positions_with_classification=positions_with_classification,
            rate_completeness_pct=round(rate_pct, 1),
            resource_completeness_pct=round(resource_pct, 1),
            classification_completeness_pct=round(classification_pct, 1),
        ),
    )


def _stamp_cost_item_compat(
    metadata: dict[str, Any],
    *,
    cost_item: Any,
    position_unit: str | None,
    project_currency: str | None = None,
) -> bool:
    """Record the linked CostItem's unit/currency and flag a mismatch.

    BUG-B-013: applying a matched cost-database rate previously stored no
    provenance and ran no compatibility check - a EUR / m³ catalogue rate
    could be silently applied to a GBP / m² position. We can't FX-convert
    here (rates live in the finance module - cross-module), and a hard
    block would over-restrict legitimate cross-unit assemblies. Instead we
    follow the architecture guide principle #7 (AI-augmented, human-confirmed): stamp
    ``cost_item_currency`` / ``cost_item_unit`` so the value is never lost
    and raise a non-blocking warning the traffic-light dashboard surfaces
    when the units disagree.

    Returns ``True`` when a compatibility warning was recorded so the
    caller can set ``validation_status='warnings'``.
    """
    ci_unit = (str(getattr(cost_item, "unit", "") or "")).strip()
    ci_currency = (str(getattr(cost_item, "currency", "") or "")).strip()
    if ci_unit:
        metadata["cost_item_unit"] = ci_unit
    if ci_currency:
        metadata["cost_item_currency"] = ci_currency

    warnings: list[str] = []
    pos_unit = (position_unit or "").strip()
    if ci_unit and pos_unit and ci_unit.lower() != pos_unit.lower():
        warnings.append(
            f"Cost item is priced per '{ci_unit}' but this position is "
            f"measured in '{pos_unit}' - verify the rate applies to the "
            f"position's quantity basis.",
        )
    # Currency mismatch. We never auto-convert (no FX in this module) -
    # we only flag. The position's home currency is resolved in priority
    # order: an explicit per-position/metadata currency first, then the
    # caller-supplied project currency (BUG-B-013 - neither PositionCreate
    # nor PositionUpdate populate metadata currency, so without the
    # project-currency fallback a EUR rate applied to a USD project was
    # never flagged). ``project_currency`` is NOT persisted into metadata
    # - it is only used for the comparison.
    pos_currency = ""
    for key in ("currency", "project_currency", "position_currency"):
        val = metadata.get(key)
        if isinstance(val, str) and val.strip():
            pos_currency = val.strip()
            break
    if not pos_currency and isinstance(project_currency, str) and project_currency.strip():
        pos_currency = project_currency.strip()
    if ci_currency and pos_currency and ci_currency.upper() != pos_currency.upper():
        warnings.append(
            f"Cost item rate is in {ci_currency} but this position is in "
            f"{pos_currency} - no FX conversion was applied.",
        )

    if warnings:
        metadata["cost_apply_warnings"] = warnings
        return True
    # No mismatch - drop any stale warning marker from a prior bad link.
    metadata.pop("cost_apply_warnings", None)
    return False


def _content_text_key(description: str | None, unit: str | None) -> tuple[str, str]:
    """The text half of the content fingerprint, cheap enough to test on every row."""
    return " ".join((description or "").split()).casefold(), (unit or "").strip().casefold()


def _content_fingerprint(
    description: str | None,
    unit: str | None,
    quantity: Any,
    unit_rate: Any,
) -> tuple[str, str, str, str]:
    """Normalised (description, unit, qty, rate) key for duplicate detection.

    BUG-B-014 / boq_quality: two positions that describe the same work at
    the same unit, quantity and rate under different ordinals are almost
    always a copy-paste mistake (double-counted scope). Description is
    case-folded and whitespace-collapsed; unit is case-folded; numerics
    are compared at the stored 4 dp precision so "100" and "100.0000"
    collide. This is a *warning* signal only - never a hard block.
    """
    desc, u = _content_text_key(description, unit)
    q = _quantize_money_str(quantity)
    r = _quantize_money_str(unit_rate)
    return (desc, u, q, r)


_DUPLICATE_WARNING_PREFIX = "Duplicate content: "


def _apply_duplicate_warning(metadata: dict[str, Any], dup_ordinal: str) -> None:
    """Attach a non-blocking boq_quality duplicate warning to metadata.

    Mirrors the ``cost_apply_warnings`` convention so the traffic-light
    dashboard surfaces it. Idempotent - re-applying the same ordinal does
    not stack duplicate strings.
    """
    msg = (
        f"{_DUPLICATE_WARNING_PREFIX}description, unit, quantity and unit "
        f"rate are identical to position '{dup_ordinal}' in this BOQ - "
        f"verify this scope is not double-counted."
    )
    existing = metadata.get("boq_quality_warnings")
    warnings: list[str] = list(existing) if isinstance(existing, list) else []
    # Drop any previous duplicate marker (the matched ordinal may change)
    # before re-adding so we never accumulate stale entries.
    warnings = [w for w in warnings if not str(w).startswith(_DUPLICATE_WARNING_PREFIX)]
    warnings.append(msg)
    metadata["boq_quality_warnings"] = warnings


def _coerce_uuid_or_none(value: object) -> uuid.UUID | None:
    """Read a UUID out of user-supplied JSON, or None when it is not one.

    Markup metadata is written by clients, so a malformed id is data, not a
    programming error, and it must not raise out of a money rollup.
    """
    if isinstance(value, uuid.UUID):
        return value
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return uuid.UUID(value.strip())
    except ValueError:
        return None


def _norm_provenance_from_metadata(metadata: object) -> tuple[uuid.UUID | None, str | None]:
    """Read the production-norm identity out of a position's metadata.

    Issue #457. The path that applies an assembly to a bill already writes
    ``norm_id`` and ``work_key`` into the metadata when the assembly was itself
    built from a production norm. Lifting them onto their own columns here, at
    the one storage boundary every create goes through, means the writer needs
    no change and every writer benefits: an importer, a template expansion or a
    module that has not been written yet all get the column for free as soon as
    they put the identity in the metadata, which is the shape the platform
    already agreed on.

    Metadata is a free-form dict written by clients as well as by us, so a
    malformed id is data rather than a programming error and comes back as None
    instead of raising out of a create. The key is only returned when the id
    resolved, so the two columns can never disagree about whether this row was
    priced from a norm.
    """
    if not isinstance(metadata, dict):
        return None, None
    norm_id = _coerce_uuid_or_none(metadata.get("norm_id"))
    if norm_id is None:
        return None, None
    raw_key = metadata.get("work_key")
    work_key = raw_key.strip()[:120] if isinstance(raw_key, str) and raw_key.strip() else None
    return norm_id, work_key


def _norm_provenance_of_copy(source: object, metadata: object) -> tuple[uuid.UUID | None, str | None]:
    """Norm provenance for a position copied from an existing one.

    A copy of a line priced from a norm was priced from that same norm, so the
    identity travels with the copy. It has to be lifted explicitly at every copy
    site because these paths build the row field by field rather than going
    through ``add_position``: without this a duplicated line, a linked instance,
    a bill revision and a restored snapshot would each carry the identity in
    their copied metadata against a NULL column. This coalesce is the only one
    in the feature. The read side has none - both readers take the column and
    only the column - so a copy that missed it would not merely be untidy: it
    would report no norm at all, on exactly the bills that have been worked on
    most, and a GROUP BY over the column would give a fraction of the work as
    the whole of it.

    The source's own columns come first because they are already normalised;
    a row written before the column existed carries nothing there and its
    copied metadata still answers.
    """
    norm_id = _coerce_uuid_or_none(getattr(source, "norm_id", None))
    if norm_id is None:
        return _norm_provenance_from_metadata(metadata)
    raw_key = getattr(source, "norm_work_key", None)
    if isinstance(raw_key, str) and raw_key.strip():
        return norm_id, raw_key.strip()[:120]
    return norm_id, _norm_provenance_from_metadata(metadata)[1]


def _read_bands(metadata: object) -> list[tuple[Decimal | None, Decimal]]:
    """Read a banded rate card out of a markup's metadata.

    A surety does not quote one number. The rate card reads "the first million
    at two and a half percent, the next four at one and a half, the rest at
    one", and each tranche is charged at its own rate rather than the whole
    contract sum falling into a single band. That is what this shape holds:
    an ordered list of ``{"up_to": <ceiling or null>, "percentage": <rate>}``
    where the ceiling is the top of the tranche and the last entry, with no
    ceiling, takes everything above the one before it.

    Args:
        metadata: The markup row's ``metadata_`` JSON, or anything at all; a
            shape this cannot read yields no bands rather than an exception,
            because a markup row is user data and a malformed one must not take
            down the rollup for the whole bill.

    Returns:
        Bands as ``(ceiling or None, rate)`` sorted by ceiling with the
        open-ended band last. Unreadable entries are dropped.
    """
    if not isinstance(metadata, dict):
        return []
    raw = metadata.get("bands")
    if not isinstance(raw, list):
        return []

    bands: list[tuple[Decimal | None, Decimal]] = []
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        try:
            rate = Decimal(str(entry.get("percentage", "0") or "0"))
        except (InvalidOperation, ValueError):
            continue
        ceiling_raw = entry.get("up_to")
        if ceiling_raw is None or str(ceiling_raw).strip() == "":
            bands.append((None, rate))
            continue
        try:
            bands.append((Decimal(str(ceiling_raw)), rate))
        except (InvalidOperation, ValueError):
            continue

    # Ceilings ascending, the open-ended band last however it was written.
    return sorted(bands, key=lambda band: (band[0] is None, band[0] or Decimal("0")))


def _banded_amount(base: Decimal, metadata: object) -> Decimal:
    """Charge each tranche of ``base`` at its own band rate and add them up.

    Progressive, not flat: a base of 1,500,000 against "first 1,000,000 at
    2.5 %, rest at 1 %" pays 25,000 on the first million and 5,000 on the
    remainder, never 15,000 on the whole sum. A base sitting exactly on a band
    edge belongs entirely to the lower band, which is how a rate card that
    says "up to" is read.

    Args:
        base: The amount the bond is written against.
        metadata: The markup row's ``metadata_`` JSON carrying ``bands``.

    Returns:
        The premium as an exact ``Decimal``; zero when there are no bands,
        which is the same thing a rate card with no rates would charge. A
        ``minimum_amount`` and a ``rounding_step`` in the metadata are applied
        last; a line without them keeps every digit.
    """
    if isinstance(metadata, dict) and (metadata.get(ROUNDING_STEP_KEY) or metadata.get(MINIMUM_KEY)):
        bands = _read_bands(metadata)
        line = SimpleNamespace(markup_type="banded", metadata_=metadata)
        return tariff_amount(charge_of(line, bands), base) if bands else Decimal("0")
    total = Decimal("0")
    lower = Decimal("0")
    for ceiling, rate in _read_bands(metadata):
        top = base if ceiling is None else min(base, ceiling)
        if top <= lower:
            continue
        total += (top - lower) * rate / Decimal("100")
        lower = top
        if lower >= base:
            break
    return total


@dataclass(frozen=True)
class EscalationResolution:
    """What the index lookup found, and what it could not find.

    Kept as two fields rather than one dictionary because the absence of a
    factor used to be indistinguishable from an escalation of zero percent, and
    that is precisely the confusion the split exists to end. A caller that has
    to produce a number an estimator will sign holds the unresolved lines and
    refuses; a caller assembling a list of many bills holds them and leaves them
    out of the cascade entirely. Neither prices them at nothing.

    Attributes:
        factors: ``{markup id: factor}`` for every line the index answered.
        unresolved: ``{markup id: reason}`` for every line it did not. The
            reason names the series and the period so it is actionable in a log
            line, an error body or a support ticket without a second lookup.
    """

    factors: dict[uuid.UUID, Decimal]
    unresolved: dict[uuid.UUID, str]


def _escalation_unresolved_detail(series_id: object, base_period: str, target_period: str, reason: str) -> str:
    """Say which series and which periods failed, in one sentence.

    "Escalation could not be resolved" is a sentence nobody can act on. The
    estimator needs to know whether the series is gone or one of the two months
    is missing from it, and which month, because the fix is different in each
    case and neither is visible from the markup row.

    Args:
        series_id: The cost-index series the line names.
        base_period: The starting month, ``YYYY-MM``.
        target_period: The month being escalated to, ``YYYY-MM``.
        reason: The underlying failure text.

    Returns:
        A single line naming all three, safe to put in a 409 body.
    """
    return (
        f"Cost-index series {series_id} cannot escalate from {base_period} to {target_period}: {reason}. "
        f"Point the markup at a series that carries both periods, or correct the periods."
    )


def _without_unresolved_escalation(markups: list[BOQMarkup], unresolved: Mapping[uuid.UUID, str]) -> list[BOQMarkup]:
    """Drop the escalation lines no index could answer, before the cascade runs.

    "Never enter the cascade with an unresolvable step" is the rule, and this is
    where a caller that cannot raise obeys it. A dropped line and a line priced
    at zero move the same money, so this is not about the arithmetic. It is
    about what the code says: a stack that never contained the line cannot be
    read later as a stack where the escalation came to nothing.

    Args:
        markups: The bill's markup lines.
        unresolved: Ids from :class:`EscalationResolution.unresolved`.

    Returns:
        The same list when nothing is unresolved, otherwise a filtered copy.
    """
    if not unresolved:
        return markups
    return [m for m in markups if m.id is None or m.id not in unresolved]


#: ``metadata.role`` of the one fixed line an import writes to take the bill's
#: deduction items (negative amounts) off its total. Shared with the router,
#: which writes the line, and :meth:`BOQService.apply_default_markups`, which
#: must keep it.
IMPORT_DEDUCTIONS_ROLE = "import_deductions"


def _markup_meta(markup: BOQMarkup) -> dict:
    """A markup's ``metadata_`` dict, or ``{}`` when the row has none (or is a lightweight stand-in)."""
    meta = getattr(markup, "metadata_", None)
    return meta if isinstance(meta, dict) else {}


def _is_import_deductions_line(markup: BOQMarkup) -> bool:
    """Whether a markup is the bill-wide deductions line an import wrote."""
    meta = _markup_meta(markup)
    return meta.get("role") == IMPORT_DEDUCTIONS_ROLE and getattr(markup, "scope_position_id", None) is None


def _markup_threshold(markup: BOQMarkup) -> Decimal | None:
    """The value a line's base must exceed before the line charges anything, or None.

    A statutory levy charged only on works above a value (``metadata.threshold_amount``)
    is zero at or below it and charged on the whole base above it, not on the excess.
    """
    meta = _markup_meta(markup)
    raw = meta.get("threshold_amount")
    if raw in (None, ""):
        return None
    try:
        return Decimal(str(raw))
    except (InvalidOperation, ValueError, TypeError):
        return None


def _settle_final_price(
    before: Decimal, group: Sequence[BOQMarkup], money_step: Decimal
) -> dict[int, tuple[Decimal, Decimal]]:
    """``{id(markup): (amount, base)}`` for every charge on the final price.

    Raises:
        HTTPException 409: When the rates leave no final price to find.
    """
    charges = [charge_of(m, _read_bands(_markup_meta(m)), _markup_threshold(m)) for m in group]
    try:
        solution = solve_final_price(before, charges, money_step)
    except FinalPriceError as exc:
        raise _final_price_refusal(exc, status.HTTP_409_CONFLICT) from exc
    return {id(m): pair for m, pair in zip(group, zip(solution.amounts, solution.bases, strict=True), strict=True)}


def _final_price_refusal(exc: FinalPriceError, status_code: int) -> HTTPException:
    """The solver's refusal in the reader's language."""
    if exc.code == "negative_rate":
        detail = i18n_t("boq.final_price_line_rules", locale=get_locale())
    else:
        detail = i18n_t("boq.final_price_too_high", locale=get_locale(), percent=percent_text(exc.percent))
    return HTTPException(status_code=status_code, detail=detail)


def _calculate_markup_amounts(
    direct_cost: Decimal,
    markups: list[BOQMarkup],
    escalation_factors: Mapping[uuid.UUID, Decimal] | None = None,
    tax_inclusive_cost: Decimal = Decimal("0"),
    threshold_bases: Mapping[int, Decimal] | None = None,
    bases_out: dict[int, Decimal] | None = None,
    fixed_shares: Mapping[int, Decimal] | None = None,
    banded_totals: Mapping[int, tuple[Decimal, Decimal]] | None = None,
    settled: Mapping[int, tuple[Decimal, Decimal]] | None = None,
    money_step: Decimal = CENT,
    round_lines: bool = True,
) -> list[tuple[BOQMarkup, Decimal]]:
    """Compute the dollar amount for each active markup line.

    OWNERSHIP. This function is authoritative for the markup stack of a bill.
    Every figure a bill puts its name to (the structured view, the cost
    breakdown, the exports, the bulk list rollup) resolves its markup amounts
    here, and :class:`~app.modules.boq.models.BOQMarkup` is the row it reads.
    The platform has a second markup engine,
    :func:`app.modules.methodology.cascade.compute_cascade`, and that one is
    the reusable pricing methodology of a company or a project. It is not the
    bill's stack. The bridge runs one way: a methodology may seed a bill's
    markup lines, which is what the regional templates in this file already do
    in spirit. Nothing computes a bill's total from a cascade. This paragraph
    exists because neither engine said which was which, and a reader who found
    the other one first had no way to tell.

    ROUNDING. This cascade carries full ``Decimal`` precision through the whole
    stack and is quantized once, by the caller, at the rollup. ``compute_cascade``
    does the opposite: it quantizes every step immediately with ``ROUND_HALF_UP``
    and feeds the already rounded amount forward. The two therefore disagree by
    cents on the same numbers, deliberately and knowingly, and they are not
    reconciled here. Reconciling them changes the total of every estimate
    already stored in every customer database, so it is its own decision with
    its own migration, not a side effect of a markup change. Do not "align" one
    to the other while passing through.

    The client mirrors PART of this. The ``calcMap`` memo in
    ``frontend/src/features/boq/MarkupPanel.tsx`` needs a per-markup amount
    keyed by markup id (something the ``/cost-breakdown/`` payload does not
    carry) and has to react to a toggle before the round-trip lands. It
    reproduces ``percentage`` and ``fixed`` exactly: same running sum,
    ``cumulative``/``subtotal`` based on direct cost + preceding markups,
    inactive lines contributing zero. It does NOT reproduce ``banded`` or
    ``escalation`` and must not try. A band table is the surety's rate card and
    an escalation factor comes from an index series the browser does not hold,
    so the panel shows the amount the server computed for those and the parity
    claim is limited to the two types it can actually reproduce. When the two
    disagree on a type both compute, this one is right.

    ``escalation`` is where this stack meets time. ``apply_to`` still says only
    what the base is, exactly as before; what changes is the type, and the
    factor comes from :func:`app.modules.price_index.index_math.resolve_factor`
    rather than a percentage the estimator types. That is deliberate. Making
    ``apply_to`` carry "index this line from period A to period B" would turn a
    one-word statement about a base into a small language, which is the second
    cascade this module exists to not have. The date-to-date arithmetic is not
    reimplemented here and must not be: this function receives the resolved
    factor and multiplies.

    Args:
        direct_cost: Sum of all position totals.
        markups: Ordered list of BOQMarkup ORM objects.
        escalation_factors: Resolved index factors keyed by markup id, from
            :meth:`BOQService._resolve_escalation_factors`. Every active
            escalation line reaching this function has a factor, because that
            method resolves before the cascade runs and either refuses or drops
            the lines it could not answer. The zero fallback below is the guard
            behind that promise, not a pricing rule: an escalation nobody could
            resolve is not an escalation of zero percent, it is an unknown, and
            a total that quietly absorbs an unknown is a number nobody can
            check. If this ever produces a zero for a live line, the caller
            skipped the resolution step.
        tax_inclusive_cost: The part of ``direct_cost`` priced with its tax
            already in it (a position flagged ``tax_inclusive``, such as a
            specialist prime-cost sum). It stays in every base except the base
            of a ``tax`` line, so tax is not charged on it a second time. Zero,
            the default, is the bill exactly as before the flag.
        settled: Amount and base of each line charged on the final price
            (``apply_to = "final_price"``), keyed by ``id(markup)``. Left out,
            they are solved here, see :mod:`app.modules.boq.final_price`. A
            stack without such a line never reorders and never rounds here.
        money_step: Smallest unit of the bill's currency. On a bill with such
            lines every line is rounded to it, so the final price they are
            charged on is the sum of the printed lines.
        round_lines: False for one bucket of a scoped bill, whose caller rounds
            the sums over all buckets instead.

    Returns:
        List of (markup, computed_amount) tuples preserving input order.
    """
    if settled is None and (group := [m for m in markups if is_final_price(m)]):
        first = _calculate_markup_amounts(
            direct_cost,
            markups,
            escalation_factors,
            tax_inclusive_cost,
            settled={id(m): (Decimal("0"), Decimal("0")) for m in group},
            money_step=money_step,
        )
        before = direct_cost + sum((a for m, a in first if not is_tax_on_top(m)), Decimal("0"))
        settled = _settle_final_price(before, group, money_step)

    results: list[tuple[BOQMarkup, Decimal]] = []
    running_sum = Decimal("0")

    for markup in settlement_order(markups) if settled else markups:
        if not markup.is_active:
            results.append((markup, Decimal("0")))
            continue

        if settled and id(markup) in settled:
            amount, base = settled[id(markup)]
            amount = (fixed_shares or {}).get(id(markup), amount)
            if bases_out is not None:
                bases_out[id(markup)] = base
            if not _markup_meta(markup).get("not_compounded"):
                running_sum += amount
            results.append((markup, amount))
            continue

        # Determine the base for calculation.
        # BUG-B-005: ``subtotal`` must base the markup on
        # direct_cost + Σ(preceding markups) - same as ``cumulative``.
        # Treating it as ``direct_cost`` systematically under-states any
        # tax-on-subtotal line (VAT on contractor price incl. overhead &
        # profit), the exact use case the schema offers ``subtotal`` for.
        apply_to = (markup.apply_to or "direct_cost").lower()
        if apply_to in ("cumulative", "subtotal"):
            base = direct_cost + running_sum
        else:
            base = direct_cost
        if tax_inclusive_cost and (markup.category or "").lower() == "tax":
            base -= tax_inclusive_cost

        # Calculate amount based on type
        markup_type = (markup.markup_type or "percentage").lower()
        if markup_type == "percentage":
            pct = _to_decimal(markup.percentage)
            amount = base * pct / Decimal("100")
        elif markup_type == "fixed":
            # A scoped bill hands each bucket its share of the lump sum (``fixed_shares``).
            share = (fixed_shares or {}).get(id(markup))
            amount = share if share is not None else _to_decimal(markup.fixed_amount)
        elif markup_type == "banded":
            # A scoped bill charges the rate card once on the line's whole base
            # (``banded_totals``: premium, base) and gives this bucket its pro-rata part.
            whole = (banded_totals or {}).get(id(markup))
            if whole is None:
                amount = _banded_amount(base, _markup_meta(markup))
            else:
                premium, whole_base = whole
                amount = premium * base / whole_base if whole_base else Decimal("0")
        elif markup_type == "escalation":
            # ``factor - 1`` because the markup line IS the increase. The base
            # is already in the bill; multiplying by the factor outright would
            # add the original money a second time.
            factor = (escalation_factors or {}).get(markup.id) if markup.id is not None else None
            amount = Decimal("0") if factor is None else base * (Decimal(str(factor)) - Decimal("1"))
        else:
            # per_unit and unknown types default to zero
            amount = Decimal("0")

        if bases_out is not None:
            bases_out[id(markup)] = base
        threshold = _markup_threshold(markup)
        if threshold is not None:
            # A scoped bill measures the threshold against the whole bill's base for the line.
            measured = (threshold_bases or {}).get(id(markup), base)
            if measured <= threshold:
                amount = Decimal("0")
        if settled and round_lines:
            amount = round_to_step(Fraction(amount), money_step)

        # A levy on the contract value is not part of the value a later line is a
        # percentage of (``metadata.not_compounded``).
        meta = _markup_meta(markup)
        if not meta.get("not_compounded"):
            running_sum += amount
        results.append((markup, amount))

    if settled:
        place = {id(m): i for i, m in enumerate(markups)}
        results.sort(key=lambda row: place[id(row[0])])
    return results


def _is_tax_inclusive(position: Position) -> bool:
    """Whether a position is priced with its tax already in it (``metadata.tax_inclusive``)."""
    meta = getattr(position, "metadata_", None)
    return isinstance(meta, dict) and meta.get("tax_inclusive") is True


def _scope_chain(
    position_id: uuid.UUID,
    parent_of: dict[uuid.UUID, uuid.UUID | None],
    scope_ids: set[uuid.UUID],
) -> tuple[uuid.UUID, ...]:
    """Return the scoping ancestors of a position, outermost first.

    Walks from the position up to the root and keeps every ancestor (the
    position itself included) that some markup line is scoped to. The result is
    the bucket key: two leaves share a bucket exactly when the same set of
    scoped lines applies to both, in the same nesting order.

    Args:
        position_id: The leaf position to place.
        parent_of: ``{position id: parent id or None}`` for the whole bill.
        scope_ids: Position ids that at least one active scoped markup names.

    Returns:
        A tuple of scoping ancestor ids ordered outermost to innermost. Empty
        when nothing on the chain is scoped, which is the bill-wide bucket.
    """
    chain: list[uuid.UUID] = []
    seen: set[uuid.UUID] = set()
    current: uuid.UUID | None = position_id
    # A corrupt tree can point a position at one of its own descendants. The
    # ``seen`` guard stops the walk instead of spinning, matching how the
    # section rollup in ``get_boq_structured`` handles the same hazard.
    while current is not None and current not in seen:
        seen.add(current)
        if current in scope_ids:
            chain.append(current)
        current = parent_of.get(current)
    chain.reverse()
    return tuple(chain)


def _effective_stack(
    bill_wide: list[BOQMarkup],
    overrides_by_scope: dict[uuid.UUID, list[BOQMarkup]],
    chain: tuple[uuid.UUID, ...],
) -> list[BOQMarkup]:
    """Build the markup stack that applies inside one scope chain.

    The bill-wide stack is the starting point. Every scope on the chain is then
    applied in turn, outermost first, so a nearer scope wins on a line an outer
    scope also overrode. A scoped line that names an ``overrides_id`` stands in
    for that bill-wide line and inherits its place in the compounding order; a
    scoped line that names nothing is an addition and takes its own
    ``sort_order``.

    Args:
        bill_wide: Markup lines with no scope, in repository order.
        overrides_by_scope: Scoped lines grouped by the position they name.
        chain: Scoping ancestors, outermost first (see :func:`_scope_chain`).

    Returns:
        The ordered stack to hand to :func:`_calculate_markup_amounts`.
    """
    if not chain:
        return list(bill_wide)

    by_id = {m.id: m for m in bill_wide if m.id is not None}
    replacement: dict[uuid.UUID, BOQMarkup] = {}
    additions: list[BOQMarkup] = []

    for scope_id in chain:
        for scoped in overrides_by_scope.get(scope_id, []):
            target = scoped.overrides_id
            if target is not None and target in by_id:
                # Nearer scope last, so it overwrites the outer one's choice.
                replacement[target] = scoped
            else:
                # An override pointing at a line that is not bill-wide on this
                # bill (deleted, or scoped itself) is treated as an addition
                # rather than dropped. Money the estimator entered stays in the
                # stack; the validation rules are where that gets flagged.
                additions.append(scoped)

    entries: list[tuple[int, int, BOQMarkup]] = []
    for index, line in enumerate(bill_wide):
        chosen = replacement.get(line.id) if line.id is not None else None
        entries.append((line.sort_order, index, chosen or line))
    for offset, extra in enumerate(additions):
        entries.append((extra.sort_order, len(bill_wide) + offset, extra))

    # Sorting on (sort_order, arrival index) reproduces the repository order
    # exactly when there are no additions, so a bill whose overrides only
    # change rates keeps the compounding order it had.
    entries.sort(key=lambda entry: (entry[0], entry[1]))
    return [entry[2] for entry in entries]


def _calculate_markup_amounts_scoped(
    direct_cost: Decimal,
    markups: list[BOQMarkup],
    positions: Sequence[Position] = (),
    leaf_amount: Callable[[Position], Decimal] | None = None,
    escalation_factors: Mapping[uuid.UUID, Decimal] | None = None,
    *,
    money_step: Decimal = CENT,
    settled: Mapping[int, tuple[Decimal, Decimal]] | None = None,
    bases_out: dict[int, Decimal] | None = None,
    buckets_out: dict[tuple[uuid.UUID, ...], list[tuple[BOQMarkup, Decimal]]] | None = None,
) -> list[tuple[BOQMarkup, Decimal]]:
    """Compute markup amounts honouring per-position and per-section overrides.

    The bill-wide stack is the company standard. A markup line that names a
    ``scope_position_id`` applies only inside that position's subtree, and when
    it also names an ``overrides_id`` it stands in there for the bill-wide line
    it points at. To price that, the direct cost is partitioned into buckets of
    leaves that see the same set of overrides, and
    :func:`_calculate_markup_amounts` is run once per bucket. Each line's
    reported amount is the sum of what it earned across the buckets it applied
    in, so a bill-wide line overridden in one section still reports the money it
    made everywhere else.

    The partition composes over the existing cascade rather than restating it.
    That is the whole reason this lives in the BOQ module: a second markup
    engine would either reimplement the compounding order, and drift the first
    time one of the two is fixed, or reach into this module's internals.

    A bill with no active scoped line takes a single call with the whole direct
    cost and the whole stack, byte for byte what it took before the columns
    existed. Every estimate stored today is in that case.

    Args:
        direct_cost: The bill's direct cost, as the caller computed it. This
            figure is authoritative: the buckets are made to sum to it exactly,
            with any difference against the walked tree landing in the
            bill-wide bucket, so no rollup moves because of the partition.
        markups: All markup lines of the bill in repository order, bill-wide
            and scoped together.
        positions: Every position of the bill, sections included. Needed to
            resolve which leaf sits under which scope; ignored when no line is
            scoped.
        leaf_amount: The caller's own money function for one leaf position, so
            an FX-converting rollup and a raw one each partition the figure
            they actually reported. Defaults to the raw position total.
        escalation_factors: Passed straight through to the cascade; an
            escalation line indexes each bucket's own base.
        money_step: Smallest unit of the bill's currency. Lines are rounded to
            it here only on a bill with charges on the final price.
        settled: Amount and base of the lines charged on the final price when
            the caller already has them. Left out, they are solved once on the
            price of the whole bill, never per bucket.
        bases_out: Filled with the base each line was charged on.
        buckets_out: Filled with the amounts per bucket.

    Returns:
        List of (markup, computed_amount) tuples in the input order.
    """
    if settled is None and (group := [m for m in markups if is_final_price(m)]):
        first = _calculate_markup_amounts_scoped(
            direct_cost,
            markups,
            positions,
            leaf_amount,
            escalation_factors,
            settled={id(m): (Decimal("0"), Decimal("0")) for m in group},
            money_step=money_step,
        )
        before = direct_cost + sum((a for m, a in first if not is_tax_on_top(m)), Decimal("0"))
        settled = _settle_final_price(before, group, money_step)

    scope_ids: set[uuid.UUID] = {
        m.scope_position_id for m in markups if m.scope_position_id is not None and m.is_active
    }
    amount_of = leaf_amount or (lambda p: Decimal(str(_str_to_float(p.total))))
    if not scope_ids:
        inclusive = sum((amount_of(p) for p in positions if not _is_section(p) and _is_tax_inclusive(p)), Decimal("0"))
        rows = _calculate_markup_amounts(
            direct_cost,
            markups,
            escalation_factors,
            inclusive,
            bases_out=bases_out,
            settled=settled,
            money_step=money_step,
        )
        if buckets_out is not None:
            buckets_out[()] = rows
        return rows

    bill_wide = [m for m in markups if m.scope_position_id is None]
    overrides_by_scope: dict[uuid.UUID, list[BOQMarkup]] = {}
    for markup in markups:
        if markup.scope_position_id is not None and markup.is_active:
            overrides_by_scope.setdefault(markup.scope_position_id, []).append(markup)

    parent_of: dict[uuid.UUID, uuid.UUID | None] = {p.id: p.parent_id for p in positions}

    buckets: dict[tuple[uuid.UUID, ...], Decimal] = {}
    inclusive_by_bucket: dict[tuple[uuid.UUID, ...], Decimal] = {}
    walked = Decimal("0")
    for position in positions:
        if _is_section(position):
            continue
        amount = amount_of(position)
        key = _scope_chain(position.id, parent_of, scope_ids)  # type: ignore[arg-type]
        buckets[key] = buckets.get(key, Decimal("0")) + amount
        if _is_tax_inclusive(position):
            inclusive_by_bucket[key] = inclusive_by_bucket.get(key, Decimal("0")) + amount
        walked += amount

    # The caller's direct cost wins over the tree walk. They can legitimately
    # disagree (a caller that filtered positions, or one that has no tree at
    # all), and when they do the remainder belongs to the bill-wide bucket:
    # money nobody scoped is money the company standard prices.
    residual = direct_cost - walked
    if residual != 0 or not buckets:
        buckets[()] = buckets.get((), Decimal("0")) + residual

    # Keyed on object identity, not ``markup.id``: the same rows are shared
    # across bucket stacks, and a caller may hand us lines that were never
    # flushed and so have no id yet.
    earned: dict[int, Decimal] = {id(m): Decimal("0") for m in markups}
    bill_bases: dict[int, Decimal] = {}
    _calculate_markup_amounts(
        direct_cost,
        bill_wide,
        escalation_factors,
        sum(inclusive_by_bucket.values(), Decimal("0")),
        bases_out=bill_bases,
        settled=settled,
        money_step=money_step,
    )
    stacks = {key: _effective_stack(bill_wide, overrides_by_scope, key) for key in buckets}
    # A fixed line is a lump sum, not a share of a base: it is charged once and
    # spread over the buckets it applies in by their direct cost, instead of in full per bucket.
    cost_under: dict[int, Decimal] = {}
    first_bucket: dict[int, tuple[uuid.UUID, ...]] = {}
    for key, stack in stacks.items():
        for markup in stack:
            lump_sum = (markup.markup_type or "percentage").lower() == "fixed" or id(markup) in (settled or {})
            if markup.is_active and lump_sum:
                cost_under[id(markup)] = cost_under.get(id(markup), Decimal("0")) + buckets[key]
                first_bucket.setdefault(id(markup), key)
    shares_by_bucket: dict[tuple[uuid.UUID, ...], dict[int, Decimal]] = {}
    for key, bucket_cost in buckets.items():
        shares: dict[int, Decimal] = {}
        for markup in stacks[key]:
            if id(markup) not in cost_under:
                continue
            known = (settled or {}).get(id(markup))
            lump = known[0] if known is not None else _to_decimal(markup.fixed_amount)
            under = cost_under[id(markup)]
            if under != 0:
                shares[id(markup)] = lump * bucket_cost / under
            else:
                shares[id(markup)] = lump if first_bucket[id(markup)] == key else Decimal("0")
        shares_by_bucket[key] = shares

    # A banded line applies its rate card once, to its whole base (the bill for a
    # bill-wide line, the section for a scoped one), not once per bucket. Each pass
    # fixes the base of the next banded line in the stack, so it settles in n + 1.
    banded = {
        id(m): m
        for stack in stacks.values()
        for m in stack
        if m.is_active and (m.markup_type or "percentage").lower() == "banded" and id(m) not in (settled or {})
    }
    banded_totals: dict[int, tuple[Decimal, Decimal]] = {}
    for _ in range(len(banded) + 2):
        earned = {id(m): Decimal("0") for m in markups}
        base_sum: dict[int, Decimal] = {}
        line_bases: dict[int, Decimal] = {}
        for key, bucket_cost in buckets.items():
            bucket_bases: dict[int, Decimal] = {}
            rows = _calculate_markup_amounts(
                bucket_cost,
                stacks[key],
                escalation_factors,
                inclusive_by_bucket.get(key, Decimal("0")),
                bill_bases,
                bases_out=bucket_bases,
                fixed_shares=shares_by_bucket[key],
                banded_totals=banded_totals,
                settled=settled,
                round_lines=False,
            )
            if buckets_out is not None:
                buckets_out[key] = rows
            for ident, base in bucket_bases.items():
                line_bases[ident] = line_bases.get(ident, Decimal("0")) + base
            for markup, amount in rows:
                earned[id(markup)] = earned.get(id(markup), Decimal("0")) + amount
            for ident in banded:
                if ident in bucket_bases:
                    base_sum[ident] = base_sum.get(ident, Decimal("0")) + bucket_bases[ident]
        charged = {ident: (_banded_amount(base, _markup_meta(banded[ident])), base) for ident, base in base_sum.items()}
        if charged == banded_totals:
            break
        banded_totals = charged

    # The shares of a charge on the final price were divided over the buckets; the
    # line itself reports the settled figure, not a sum of divisions.
    if settled:
        earned = {ident: round_to_step(Fraction(amount), money_step) for ident, amount in earned.items()}
        earned.update({ident: pair[0] for ident, pair in settled.items() if ident in earned})
    if bases_out is not None:
        bases_out.update({**line_bases, **{ident: pair[1] for ident, pair in (settled or {}).items()}})
    return [(m, earned.get(id(m), Decimal("0"))) for m in markups]


# ── Issue #127: BOQ code reuse / linked positions ────────────────────────
#
# A ``reference_code`` is the user-facing reusable code (Sección/Partida/
# Recurso). It is DISTINCT from ``ordinal`` (the line number): ``ordinal``
# stays unique within a BOQ (GAEB X83 RNoPart/ID identity +
# ``boq_quality.no_duplicate_ordinals``) while the SAME ``reference_code``
# may be reused across many positions in the project. Positions sharing one
# master definition all carry the same ``link_group_id`` and have
# ``link_role='instance'``; the definition-owner is ``link_role='master'``.

# Definition fields a master propagates to every linked instance. NEVER
# includes quantity / ordinal / sort_order / link_* - those are per-instance
# (the architecture guide: AI-augmented, human-confirmed; quantities never propagate).
_LINK_DEFINITION_FIELDS: tuple[str, ...] = (
    "description",
    "unit",
    "unit_rate",
    "classification",
    "source",
    "cad_element_ids",
)
# A copy of the master's metadata (resources / assembly sub-structure) is
# propagated too, but quantity-derived / per-instance keys are stripped.
# ``_link_src`` (Issue #132) records the id of the MASTER node each linked
# instance node was cloned from - it is the per-node correspondence key that
# lets a master CHILD edit reach the matching instance children (the group
# id alone is too coarse: every node in a subtree shares it). It is
# per-instance and must never be carried by a master→instance metadata copy.
_LINK_INSTANCE_ONLY_META_KEYS: tuple[str, ...] = (
    "bim_qty_source",
    "pdf_measurement_source",
    "dwg_annotation_source",
    "_link_src",
    # Estimate-branch identity (``branch_diff.LINEAGE_KEY``): a copy inside one
    # bill is a new line, not the same line twice.
    "branch_lineage",
)
# Fields whose direct edit on an INSTANCE means "diverge from the master"
# → unlink + warn. Quantity / ordinal / sort_order / version / validation
# are explicitly NOT here (a quantity edit must never unlink).
_LINK_UNLINK_TRIGGER_FIELDS: tuple[str, ...] = (
    "description",
    "unit",
    "unit_rate",
    "classification",
    "source",
    "cad_element_ids",
    "metadata_",
)

_AUTO_CODE_PREFIX = "R-"

# ── Issue #133 (full): resource code dedup + master→instance propagation ──
#
# Resources are JSON leaves on ``Position.metadata.resources`` - there is
# no resource row / link_role. The canonical (master) definition for a
# resource ``code`` is the OLDEST position carrying that code (same rule
# ``find_resource_by_code`` uses for the reuse prompt). When that master
# resource's DEFINITION fields change, the change propagates to every
# OTHER position whose resource carries the same code - EXCEPT a target
# resource the user explicitly diverged (``_code_overridden`` marker).
# Quantity is NEVER propagated (per-instance, mirrors #127). This extends
# the existing reuse plumbing - it does not introduce a parallel model.
_RESOURCE_DEFINITION_FIELDS: tuple[str, ...] = (
    "name",
    "description",
    "type",
    "unit",
    "unit_rate",
    "currency",
)


def _same_resource_value(field: str, old: Any, new: Any) -> bool:
    """Whether a resource definition field kept its value across an edit.

    ``unit_rate`` compares by amount. The editor coerces every resource rate
    it reads to a number, so a rate stored as ``"12.3400"`` comes back as
    ``12.34`` on the next resource edit of that position, and a textual
    comparison read every untouched rate beside the edited one as a new master
    definition. Any other field, and a rate that is not a number on both sides,
    compares as stored.
    """
    if old == new:
        return True
    if field != "unit_rate":
        return False
    try:
        return Decimal(str(old)) == Decimal(str(new))
    except (InvalidOperation, ValueError, TypeError):
        return False


# ── Issue #136: multi-level section / partida hierarchy ──────────────────
#
# Historically a BOQ had exactly 3 fixed tiers: Section → Partida → Resource.
# Real estimating practice nests far deeper - the issue reports up to ~8
# tiers ("a veces se utilizan hasta 8 niveles"). We therefore allow
# generous deep nesting of Sections-within-Sections and Partidas-within-
# Partidas, capped by a SINGLE configurable constant so the limit is easy
# to tune and cycles / runaway recursion are still impossible.
#
# ``MAX_NESTING_DEPTH`` is the maximum number of *position* tiers (1-based:
# a top-level row is tier 1). Resources are JSON leaves on a position and
# are NOT counted here. The cap is enforced on BOTH create (add_position /
# bulk_add_positions / create_section) and the parent_id-move path of
# update_position so a deep tree can never be assembled by either route.
MAX_NESTING_DEPTH = 8


class BulkCreateNotApplicable(Exception):
    """The rows passed to :meth:`BOQService.add_positions_in_document_order` need the per-row path.

    Raised before anything is written; the argument names the first row that
    could not go in the batch.
    """


def _generate_internal_reference_code() -> str:
    """Generate a stable, collision-resistant internal reusable code.

    Resources/positions created WITHOUT a code still need to be
    referenceable (Issue #127), so we stamp ``R-XXXXXXXX`` derived from a
    fresh uuid4 base32 slice. Project-level uniqueness is verified by the
    caller (it retries on the astronomically unlikely collision).
    """
    import base64

    raw = base64.b32encode(uuid.uuid4().bytes).decode("ascii").rstrip("=")
    return f"{_AUTO_CODE_PREFIX}{raw[:8].upper()}"


def _copy_definition_metadata(master_meta: dict[str, Any] | None) -> dict[str, Any]:
    """Deep-ish copy a master's metadata for a linked instance.

    Carries the reusable sub-structure (resources / assembly / variant
    snapshots / cost_item_id / classification helpers) but strips the
    per-instance link artefacts (BIM/PDF/DWG quantity-source markers)
    which are quantity-bound and must never be shared.
    """
    if not isinstance(master_meta, dict):
        return {}
    out: dict[str, Any] = {}
    for k, v in master_meta.items():
        if k in _LINK_INSTANCE_ONLY_META_KEYS:
            continue
        if isinstance(v, dict):
            out[k] = dict(v)
        elif isinstance(v, list):
            out[k] = [dict(i) if isinstance(i, dict) else i for i in v]
        else:
            out[k] = v
    return out


class _LockedSkips:
    """Linked lines one definition edit left alone because their bill is locked.

    A shared code reaches every bill of the project, but a locked bill keeps
    its approved figures until someone unlocks or revises it. The #127, #132
    and #133 passes of one edit each report the lines they skipped here, and
    ``update_position`` puts the total on the response so the editor can say
    which bills still carry the old definition. A line is counted once even
    when two passes would both have rewritten it.
    """

    def __init__(self) -> None:
        self._lines: set[uuid.UUID] = set()
        self._bills: dict[uuid.UUID, str] = {}

    def add(self, position_id: uuid.UUID, boq_id: uuid.UUID, name: str) -> None:
        self._lines.add(position_id)
        self._bills[boq_id] = name

    def as_info(self) -> dict[str, Any]:
        """``locked_skipped`` and ``locked_boqs`` (sorted by name), or nothing."""
        if not self._lines:
            return {}
        ordered = sorted(self._bills.items(), key=lambda kv: (kv[1], str(kv[0])))
        return {
            "locked_skipped": len(self._lines),
            "locked_boqs": [{"id": str(boq_id), "name": name} for boq_id, name in ordered],
        }


class _SeededVat(NamedTuple):
    """What the tax seed answered for a bill.

    Attributes:
        rate: The rate as a decimal-string percentage, or ``None`` when the
            region's own line has to stand.
        unanswered_on: Set only when the country HAS rates on file and none of
            them answers the day the bill is priced on, to that day. ``None``
            when there was an answer, and also when the country simply has no
            rows, which is the ordinary state and is not reported.
    """

    rate: str | None
    unanswered_on: str | None = None


_NO_SEEDED_VAT: Final = _SeededVat(None)

#: Resolver statuses that mean "nothing on file is in force on that day", as
#: opposed to a country that needs a subdivision or whose rows contradict each
#: other. Only these are a gap in the dated history.
_DATE_GAP_STATUSES: Final = frozenset({"no_configuration", "default_rate_not_in_force"})


def _report_unanswered_day(boq_id: uuid.UUID, country_code: str, day: str, rows_on_file: int) -> str:
    """Log that a bill's own date has no rate although the country has rates, and return the day."""
    logger.warning(
        "BOQ %s is priced on %s, and none of the %d %s tax rate(s) on file is in force that day; the "
        "region's own VAT line stands in, which is today's rate or a neighbour's, not the rate of %s",
        boq_id,
        day,
        rows_on_file,
        country_code.upper(),
        day,
    )
    return day


def _construction_tier_rate(
    rows: Sequence[TaxRateRow], country: str, tax_code: str, on_date: str, boq_id: uuid.UUID
) -> str | None:
    """The construction tier a country's bill is charged on ``on_date``, or ``None``.

    Read straight off the tier's own row rather than through ``resolve``,
    because ``resolve`` answers which rate is the STANDARD one and a tier is
    by definition not. The window rule is still not written twice: the rows
    in force come from :func:`active_rows`, the same comparison the resolver
    and the repository use.

    Args:
        rows: The country's rows as the resolver reads them.
        country: ISO 3166-1 alpha-2, upper case.
        tax_code: The tier row's ``tax_code``, from ``CONSTRUCTION_TIER_TAX_CODE``.
        on_date: The bill's own price-base day as an ISO date.
        boq_id: The bill, so a broken row is reported against it.

    Returns:
        The rate as a decimal-string percentage. ``None`` when the tier is not
        on file for that date, which is the ordinary state of an unseeded
        install and leaves the region's own line standing, and ``None`` with a
        warning when the rows on file cannot be read as one rate.
    """
    in_force = [
        row
        for row in active_rows(rows, country, on_date)
        if row.tax_code == tax_code and row.combination in ("national", "federal")
    ]
    if not in_force:
        return None
    if len(in_force) > 1:
        logger.warning(
            "BOQ %s: %s has %d %s rows in force on %s, so which construction rate applies cannot be "
            "told; the region's own VAT line stands",
            boq_id,
            country,
            len(in_force),
            tax_code,
            on_date,
        )
        return None
    try:
        rate = Decimal(in_force[0].rate_pct)
    except (InvalidOperation, TypeError):
        rate = None
    if rate is None or not rate.is_finite() or rate < 0:
        logger.warning(
            "BOQ %s: the %s %s row carries rate_pct %r, which is not a rate; the region's own VAT line stands",
            boq_id,
            country,
            tax_code,
            in_force[0].rate_pct,
        )
        return None
    return format_tax_rate(rate)


def _next_suffix(suffixes: list[str]) -> str:
    """The number after the sibling ``suffixes``, counted and padded the way they are.

    Twin of ``nextSuffix`` in ``nextOrdinal.ts``: mostly multiples of five is the
    gap-of-ten scheme, anything else counts one by one.
    """
    numbers = [int(x) for x in suffixes]
    sequential = sum(1 for n in numbers if n % 5) * 2 > len(numbers)
    width = max([2, *(len(x) for x in suffixes)])
    return str(max(numbers, default=0) + (1 if sequential else 10)).zfill(width)


class BOQService:
    """Business logic for BOQ, Position, and Markup operations."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.boq_repo = BOQRepository(session)
        self.position_repo = PositionRepository(session)
        self.markup_repo = MarkupRepository(session)
        self.activity_repo = ActivityLogRepository(session)
        self.quantity_link_repo = QuantityLinkRepository(session)

    async def lock_boq(self, boq_id: uuid.UUID, user_id: Any, *, reason: str = "Locked via /boqs/{id}/lock") -> bool:
        """Lock a bill: approver, final status, audit row, quantity baseline and budget lines.

        A single compare-and-swap UPDATE closes the race of two concurrent lockers (audit B7 / CC4).
        Returns ``False`` without side effects when the bill is missing or already locked.
        """
        from sqlalchemy import update as sa_update

        now_iso = datetime.now(UTC).isoformat()
        stmt = (
            sa_update(BOQ)
            .where(BOQ.id == boq_id)
            .where(BOQ.is_locked == False)  # noqa: E712 - SQLAlchemy needs explicit ==
            .values(is_locked=True, approved_by=user_id, approved_at=now_iso, status="final")
        )
        result = await self.session.execute(stmt)
        await self.session.flush()
        self.session.expire_all()
        if result.rowcount == 0:  # type: ignore[union-attr]
            return False

        try:
            from app.core.audit_log import log_activity

            await log_activity(
                self.session,
                actor_id=str(user_id),
                entity_type="boq",
                entity_id=str(boq_id),
                action="status_changed",
                from_status="draft",
                to_status="final",
                reason=reason,
                metadata={"approved_at": now_iso, "approved_by": str(user_id)},
            )
        except Exception:
            logger.exception("FSM audit write skipped for BOQ %s lock", boq_id)

        # The first lock freezes the contract quantities the quantity check reads; a bill that
        # already names a baseline keeps it, and a failed capture leaves the lock standing.
        from app.modules.boq.quantity_baseline import capture_baseline_on_lock

        await capture_baseline_on_lock(self.session, boq_id, user_id=user_id)

        boq = await self.boq_repo.get_by_id(boq_id)
        try:
            from app.modules.costmodel.service import CostModelService

            await CostModelService(self.session).generate_budget_from_boq(boq.project_id, boq_id)
        except Exception:
            logger.exception("Budget line generation skipped for BOQ %s lock", boq_id)
        return True

    async def _ensure_not_locked(self, boq_id: uuid.UUID) -> BOQ:
        """Load a BOQ and raise 409 Conflict if it is locked.

        All mutation methods that modify positions or markups on a BOQ
        should call this before proceeding.  Read-only methods do not
        need the guard.

        Deliberately unguarded: the writers that build a NEW bill
        (``create_boq``, ``duplicate_boq``, ``create_scenario``,
        ``create_boq_from_template``), ``update_boq`` for header fields (it
        refuses a status change on a locked bill, since status and lock move
        together through the lock and unlock endpoints),
        ``refresh_quantity_links`` (records drift, applies nothing), and the
        writers of snapshots, quantity links and activity rows. ``delete_boq``
        is guarded: it would remove a locked bill with all its positions and
        markups. The linked-master and resource-code propagation reached from
        ``update_position`` writes into OTHER bills of the project; it does not
        refuse the edit but skips every line in a locked bill and reports the
        skip on the response (:meth:`_locked_bills_among`, ``_LockedSkips``).
        The link bookkeeping that also reaches other bills never writes into a
        locked one either: a master leaving its group hands over to a line in
        an open bill (:meth:`_hand_over_link_group`), and a new link that would
        promote an owner in a locked bill is refused.

        Returns:
            The loaded BOQ (so callers can reuse it instead of fetching twice).

        Raises:
            HTTPException 404: BOQ not found.
            HTTPException 409: BOQ is locked and cannot be modified.
        """
        boq = await self.get_boq(boq_id)
        if boq.is_locked:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=translate("errors.boq_locked", locale=get_locale()),
            )
        return boq

    async def _checked_image(self, boq_id: uuid.UUID, image_id: uuid.UUID | None) -> uuid.UUID | None:
        """``image_id`` once it is known to be an image of the BOQ's own project (422 otherwise)."""
        if image_id is None:
            return None
        from app.modules.boq.position_images import get_project_image

        project_id = (await self.session.execute(select(BOQ.project_id).where(BOQ.id == boq_id))).scalar_one_or_none()
        if project_id is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=translate("errors.boq_not_found", locale=get_locale()),
            )
        return (await get_project_image(self.session, project_id, image_id)).id

    async def _ensure_boq_writable(self, boq_id: uuid.UUID) -> None:
        """Raise exactly as :meth:`_ensure_not_locked` does, reading one column.

        ``_ensure_not_locked`` hands back the BOQ, and loading a BOQ loads every
        position and markup it has (both collections are ``selectin``). A
        caller that only needs the guard pays for the whole bill: on a 2,000
        line BOQ that was seconds of every single-position price edit. This
        asks for ``is_locked`` alone.

        Raises:
            HTTPException 404: BOQ not found.
            HTTPException 409: BOQ is locked and cannot be modified.
        """
        row = (await self.session.execute(select(BOQ.is_locked).where(BOQ.id == boq_id))).first()
        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=translate("errors.boq_not_found", locale=get_locale()),
            )
        if row[0]:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=translate("errors.boq_locked", locale=get_locale()),
            )

    async def _locked_bills_among(self, boq_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, str]:
        """The locked bills among ``boq_ids``, as ``{id: name}``, in one query.

        For the writers that reach into OTHER bills of the project (linked
        definition propagation, link bookkeeping) and must leave a locked one
        alone. An empty input asks nothing of the database.
        """
        ids = {boq_id for boq_id in boq_ids if boq_id is not None}
        if not ids:
            return {}
        rows = await self.session.execute(select(BOQ.id, BOQ.name).where(BOQ.id.in_(ids), BOQ.is_locked.is_(True)))
        return {boq_id: name or "" for boq_id, name in rows.all()}

    async def _hand_over_link_group(self, survivors: Sequence[Position]) -> uuid.UUID | None:
        """Give a link group whose master is leaving a new master, sparing locked bills.

        ``survivors`` are the members that stay, oldest first. The oldest one in
        a bill that is NOT locked becomes the master, or, when it is the only
        member left, a plain line with no group. A line in a locked bill is
        never written: a lone survivor there keeps its role and group, and a
        group whose every survivor is locked is left without a master, so a new
        link to that code is refused until the bill is unlocked.

        Returns:
            The id of the line that was rewritten, or None when none was.
        """
        if not survivors:
            return None
        locked = await self._locked_bills_among({p.boq_id for p in survivors})
        heir = next((p for p in survivors if p.boq_id not in locked), None)
        if heir is None:
            return None
        if len(survivors) == 1:
            await self.position_repo.update_fields(heir.id, link_role=None, link_group_id=None)
        else:
            await self.position_repo.update_fields(heir.id, link_role="master")
        return heir.id

    async def _validate_parent_id(
        self,
        *,
        boq_id: uuid.UUID,
        position_id: uuid.UUID | None,
        new_parent_id: uuid.UUID | None,
    ) -> None:
        """Validate a candidate ``parent_id`` for a position to prevent cycles.

        Guards three classes of corruption that would crash hierarchical
        traversal (total recompute, PDF/Excel/GAEB exports):

        1. **Self-cycle** - ``parent_id == position_id``.
        2. **Descendant cycle** - ``parent_id`` is a direct or transitive
           descendant of ``position_id``. Walks the descendant chain by
           repeatedly fetching children until the candidate is found or the
           tree is exhausted. A visited-set guard prevents an infinite loop
           on already-corrupt data; if the guard ever trips we log a warning
           - under normal operation it never should.
        3. **Cross-BOQ parent** - ``parent_id`` belongs to a different BOQ.

        Args:
            boq_id: BOQ that the (current or candidate) position lives in.
            position_id: ID of the position being updated, or ``None`` for
                creates where the row does not exist yet.
            new_parent_id: Candidate parent UUID, or ``None`` for a top-level
                position. ``None`` is always valid and short-circuits.

        Raises:
            HTTPException 400: Any of the three invariants is violated.
        """
        if new_parent_id is None:
            return

        # 1. Self-cycle. Cheap pre-check before any DB round-trip.
        # BUG-CYCLE02: validation errors return 422 (FastAPI convention),
        # not 400. Bogus parent_id used to surface as a generic 400 or
        # leak a 500 from FK violation; now consistent across all
        # parent-validation failures.
        if position_id is not None and new_parent_id == position_id:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Position cannot be its own parent (self-referencing parent_id).",
            )

        # 3. Cross-BOQ parent - validated up front so we don't follow
        #    descendant chains across BOQ boundaries.
        parent = await self.position_repo.get_by_id(new_parent_id)
        if parent is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Parent position {new_parent_id} does not exist.",
            )
        if parent.boq_id != boq_id:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=(
                    f"Parent position belongs to a different BOQ ({parent.boq_id}); cross-BOQ parents are not allowed."
                ),
            )

        # 2. Descendant cycle. Only meaningful for updates (position_id
        #    is not None). For creates the row has no descendants yet.
        if position_id is None:
            return

        visited: set[uuid.UUID] = set()
        frontier: list[uuid.UUID] = [position_id]
        while frontier:
            current = frontier.pop()
            if current in visited:
                logger.warning(
                    "Cycle guard: revisited position %s while walking descendants of %s - data may already be corrupt.",
                    current,
                    position_id,
                )
                continue
            visited.add(current)

            children = await self.position_repo.list_children(current)
            for child in children:
                if child.id == new_parent_id:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=(
                            "Cannot set parent_id to a descendant of this position "
                            "- would create a cycle in the BOQ hierarchy."
                        ),
                    )
                frontier.append(child.id)

    async def _parent_chain_depth(self, parent_id: uuid.UUID | None) -> int:
        """Return the 1-based tier of the position identified by ``parent_id``.

        Issue #136. Walks ``parent_id`` → root counting hops, INCLUDING the
        node itself: a top-level position returns 1, its direct child's
        parent returns 1 (so the child is tier 2), and so on. ``None``
        returns 0 (a row with no parent is tier 1, computed by the caller).
        A ``visited`` guard makes a pre-existing corrupt cycle terminate
        instead of looping forever (defence-in-depth - ``_validate_parent_id``
        already blocks cycle *creation*).
        """
        if parent_id is None:
            return 0
        depth = 0
        visited: set[uuid.UUID] = set()
        current: uuid.UUID | None = parent_id
        while current is not None:
            if current in visited:
                logger.warning(
                    "Depth guard: cycle detected walking ancestors of %s",
                    parent_id,
                )
                break
            visited.add(current)
            node = await self.position_repo.get_by_id(current)
            if node is None:
                break
            depth += 1
            current = getattr(node, "parent_id", None)
            if depth > MAX_NESTING_DEPTH + 4:
                # Hard stop well past the cap - a chain this long is
                # already over-deep; the caller's cap check will reject it.
                break
        return depth

    async def _validate_nesting_depth(
        self,
        *,
        new_parent_id: uuid.UUID | None,
        moving_subtree_root: uuid.UUID | None = None,
    ) -> None:
        """Reject a placement that would exceed ``MAX_NESTING_DEPTH`` tiers.

        Issue #136. ``new_parent_id`` is the candidate parent.
        ``_parent_chain_depth`` returns the parent's OWN 1-based tier
        (it counts the parent itself plus all of its ancestors), so the
        created / moved node lands at tier ``parent_tier + 1``. When
        ``moving_subtree_root`` is given (the update / move path) the
        DEEPEST descendant of that subtree must also stay within the cap,
        so the whole branch is depth-checked, not just its root.

        Raises:
            HTTPException 422: the placement would create tier
                ``> MAX_NESTING_DEPTH``.
        """
        if new_parent_id is None:
            base_tier = 1  # top-level row
        else:
            parent_tier = await self._parent_chain_depth(new_parent_id)
            base_tier = parent_tier + 1

        # On a move, account for the moved subtree's own internal depth so
        # a deep branch can't be re-parented just below the cap and then
        # silently overflow at its leaves.
        extra = 0
        if moving_subtree_root is not None:
            extra = await self._subtree_height(moving_subtree_root)

        deepest_tier = base_tier + extra
        if deepest_tier > MAX_NESTING_DEPTH:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=(
                    f"Maximum nesting depth of {MAX_NESTING_DEPTH} tiers "
                    f"reached - cannot place this item {deepest_tier} "
                    f"levels deep. Flatten the structure or use fewer "
                    f"sub-levels."
                ),
            )

    async def _subtree_height(self, root_id: uuid.UUID) -> int:
        """Return the height of the subtree rooted at ``root_id``.

        0 when ``root_id`` is a leaf, 1 when it has children but no
        grandchildren, etc. Breadth-first with a ``visited`` guard so a
        corrupt cycle terminates. Used by the move path so re-parenting a
        deep branch is rejected if ANY leaf would exceed the cap.

        v4.2.2 Round 2 Wave C: was O(nodes_in_subtree) DB roundtrips via
        ``list_children`` per node. Now one ``list_all_for_boq`` plus an
        in-memory parent→children index - every walk is single-query.
        The traversal cap (``MAX_NESTING_DEPTH + 4``) is preserved exactly
        so semantics are unchanged for a corrupt/over-deep branch.
        """
        # Resolve the BOQ owning ``root_id``. A missing root is treated as
        # a height of 0 (matches the prior behaviour where ``list_children``
        # on an unknown id returned an empty list).
        root_node = await self.position_repo.get_by_id(root_id)
        if root_node is None:
            return 0
        all_positions = await self.position_repo.list_all_for_boq(root_node.boq_id)
        # Build parent→children index honouring the same sort_order the
        # original ``list_children`` query used.
        children_by_parent: dict[uuid.UUID, list[Position]] = {}
        for pos in all_positions:
            pid = pos.parent_id
            if pid is None:
                continue
            children_by_parent.setdefault(pid, []).append(pos)
        # ``list_all_for_boq`` already orders by ``sort_order, ordinal`` so
        # each bucket inherits the same ordering ``list_children`` returned.

        height = 0
        visited: set[uuid.UUID] = set()
        frontier: list[tuple[uuid.UUID, int]] = [(root_id, 0)]
        while frontier:
            node_id, level = frontier.pop()
            if node_id in visited:
                continue
            visited.add(node_id)
            if level > height:
                height = level
            if level > MAX_NESTING_DEPTH + 4:
                break
            for child in children_by_parent.get(node_id, ()):
                frontier.append((child.id, level + 1))
        return height

    # ── Issue #127: linked-position helpers ───────────────────────────────

    async def _resolve_create_reference_code(
        self,
        project_id: uuid.UUID | None,
        supplied: str | None,
    ) -> str:
        """Return the reference_code to stamp on a new position.

        * A non-empty supplied code is used verbatim (collision with an
          existing code is the *intended* reuse trigger - handled by the
          caller, not rejected here).
        * Empty / None → generate a stable internal ``R-XXXXXXXX`` code
          that is unique within the project so the position is always
          referenceable.
        """
        code = (supplied or "").strip()
        if code:
            return code[:64]
        # Auto-generate; verify project-uniqueness with a tiny retry budget.
        for _ in range(8):
            candidate = _generate_internal_reference_code()
            if project_id is None:
                return candidate
            if not await self.position_repo.reference_code_exists_in_project(project_id, candidate):
                return candidate
        # Astronomically unlikely fallthrough - append more entropy.
        return f"{_generate_internal_reference_code()}{uuid.uuid4().hex[:4].upper()}"[:64]

    async def next_child_ordinal(
        self, boq_id: uuid.UUID, parent_id: uuid.UUID | None, *, after: Position | None = None
    ) -> str:
        """Number for a new line in a section, as the BOQ editor numbers an added child.

        Twin of ``frontend/src/features/boq/nextOrdinal.ts``. Inside a section:
        the siblings' own scheme (``01.10``, ``01.20`` or ``01.001``, ``01.002``),
        ten above the largest suffix when there is none to follow. At top
        level: a four-digit multiple of ten above the largest leading number
        (``0010``, ``0020``). Placed ``after`` a line: halfway to the next
        sibling when there is room (``01.20`` + ``01.30`` -> ``01.25``), else the
        same append number. Never renumbers an existing line; a taken number
        gets a ``.1`` suffix.
        """
        from sqlalchemy import select

        rows = (
            await self.session.execute(
                select(Position.id, Position.ordinal, Position.parent_id, Position.sort_order).where(
                    Position.boq_id == boq_id
                )
            )
        ).all()
        siblings = sorted((r for r in rows if r.parent_id == parent_id), key=lambda r: int(r.sort_order or 0))

        if after is not None:
            index = next((i for i, r in enumerate(siblings) if r.id == after.id), -1)
            following = siblings[index + 1] if 0 <= index < len(siblings) - 1 else None
            between = _ordinal_between(after.ordinal, following.ordinal) if following is not None else None
            if between and not await self.position_repo.ordinal_exists(boq_id, between):
                return between

        parent_ordinal = next((r.ordinal for r in rows if r.id == parent_id), None) if parent_id is not None else None
        if parent_ordinal:
            prefix = f"{parent_ordinal}."
            matches = (
                re.match(r"\d+", r.ordinal[len(prefix) :]) for r in siblings if (r.ordinal or "").startswith(prefix)
            )
            candidate = prefix + _next_suffix([m.group(0) for m in matches if m])
        else:
            highest = 0
            for row in rows:
                match = re.match(r"\d+", row.ordinal or "")
                highest = max(highest, int(match.group(0)) if match else 0)
            candidate = f"{(highest // 10 + 1) * 10:04d}"
        candidate = candidate[:50]
        if await self.position_repo.ordinal_exists(boq_id, candidate):
            return await self._next_free_ordinal(boq_id, candidate)
        return candidate

    async def _next_free_ordinal(self, boq_id: uuid.UUID, base: str) -> str:
        """Derive a fresh, BOQ-unique ordinal from ``base``.

        Linked instances / duplicates must NOT collide on ``ordinal``
        (GAEB X83 RNoPart/ID + ``boq_quality.no_duplicate_ordinals``
        invariant). Tries ``base.1``, ``base.2`` … then falls back to a
        uuid-suffixed form so this can never raise or loop forever.
        """
        for i in range(1, 1000):
            candidate = f"{base}.{i}"
            if not await self.position_repo.ordinal_exists(boq_id, candidate):
                return candidate
        fallback = f"{base}.{uuid.uuid4().hex[:6]}"
        return fallback[:50]

    async def _clone_subtree(
        self,
        source: Position,
        *,
        boq_id: uuid.UUID,
        new_parent_id: uuid.UUID | None,
        ordinal: str,
        quantity: str | None,
        link_group_id: uuid.UUID | None,
        link_role: str | None,
        reference_code: str | None,
    ) -> Position:
        """Deep-copy ``source`` and its descendant positions.

        Shared by ``duplicate_position`` (one-time clone) and the
        reuse-by-code linked-instance path. Each cloned node gets a
        BOQ-unique ordinal so the ordinal-uniqueness invariant always
        holds; the root takes the caller-supplied ``ordinal`` /
        ``quantity`` / link fields, descendants keep the source's own
        quantities and inherit the same link_group_id but
        ``link_role='instance'`` (children of an instance are themselves
        instances of their source children - quantities are still
        per-instance and never back-propagate).

        Returns the newly created ROOT position.

        The caller MUST pass a live (non-expired) ``source`` - the async
        engine cannot lazy-refresh expired ORM attributes on access
        (``MissingGreenlet``). The reuse path re-fetches the master after
        promoting it; ``duplicate_position`` fetches the source fresh.
        """
        max_order = await self.position_repo.get_max_sort_order(boq_id)

        # Issue #132: when this clone joins a link group, stamp the master
        # node it mirrors so a later master-CHILD edit can find exactly the
        # matching instance children (group id alone can't - every node in
        # the subtree shares it). Standalone copies (no group) get no marker.
        _root_meta = _copy_definition_metadata(source.metadata_)
        if link_group_id is not None and link_role != PEER:
            _root_meta["_link_src"] = str(source.id)

        # Issue #457: a clone of a norm-priced line was priced from that norm.
        _root_norm_id, _root_norm_key = _norm_provenance_of_copy(source, _root_meta)

        root = Position(
            boq_id=boq_id,
            parent_id=new_parent_id,
            ordinal=ordinal,
            description=source.description,
            unit=source.unit,
            quantity=(_quantize_money_str(quantity) if quantity is not None else source.quantity),
            unit_rate=source.unit_rate,
            total=_compute_total(
                quantity if quantity is not None else source.quantity,
                source.unit_rate,
            ),
            classification=dict(source.classification) if source.classification else {},
            source=source.source,
            confidence=source.confidence,
            # Issue #453: a duplicated line carries the judgement that was made
            # about it. Dropping these would leave the copy looking unjudged,
            # and an unjudged line is excluded from the dispersion average
            # rather than counted as certain - so the copy would quietly
            # improve the risk picture of the bill it was added to.
            risk_dispersion=getattr(source, "risk_dispersion", None),
            price_basis=getattr(source, "price_basis", None),
            image_document_id=getattr(source, "image_document_id", None),
            cad_element_ids=list(source.cad_element_ids) if source.cad_element_ids else [],
            # Issue #347: carry the owning model so a duplicate resolves its BIM
            # links against the same model as the original.
            cad_model_id=getattr(source, "cad_model_id", None),
            norm_id=_root_norm_id,
            norm_work_key=_root_norm_key,
            validation_status="pending",
            metadata_=_root_meta,
            sort_order=max_order + 1,
            reference_code=reference_code,
            link_group_id=link_group_id,
            link_role=link_role,
        )
        root = await self.position_repo.create(root)

        # Recursively clone descendants (breadth-first, parent before child
        # so FK is always satisfiable).
        queue: list[tuple[Position, uuid.UUID]] = [(source, root.id)]
        while queue:
            src_node, new_parent = queue.pop()
            children = await self.position_repo.list_children(src_node.id)
            for child in children:
                max_order += 1
                child_ordinal = await self._next_free_ordinal(boq_id, child.ordinal)
                # Issue #132: each cloned child records ITS OWN master child
                # as the correspondence key (not the root's) so master-child
                # edits fan out to the matching instance children only.
                _child_meta = _copy_definition_metadata(child.metadata_)
                if link_group_id is not None:
                    _child_meta["_link_src"] = str(child.id)
                _child_norm_id, _child_norm_key = _norm_provenance_of_copy(child, _child_meta)
                cloned_child = Position(
                    boq_id=boq_id,
                    parent_id=new_parent,
                    ordinal=child_ordinal,
                    description=child.description,
                    unit=child.unit,
                    quantity=child.quantity,
                    unit_rate=child.unit_rate,
                    total=child.total,
                    classification=(dict(child.classification) if child.classification else {}),
                    source=child.source,
                    confidence=child.confidence,
                    risk_dispersion=getattr(child, "risk_dispersion", None),
                    price_basis=getattr(child, "price_basis", None),
                    image_document_id=getattr(child, "image_document_id", None),
                    cad_element_ids=(list(child.cad_element_ids) if child.cad_element_ids else []),
                    # Issue #347: carry the owning model onto the cloned child.
                    cad_model_id=getattr(child, "cad_model_id", None),
                    norm_id=_child_norm_id,
                    norm_work_key=_child_norm_key,
                    validation_status="pending",
                    metadata_=_child_meta,
                    sort_order=max_order,
                    # Children inherit the group when the root is linked so
                    # the whole sub-structure stays addressable; they keep
                    # their own (auto / source) reference code.
                    reference_code=(
                        child.reference_code
                        if child.reference_code
                        else await self._resolve_create_reference_code(
                            await self.position_repo.project_id_for_boq(boq_id),
                            None,
                        )
                    ),
                    link_group_id=link_group_id,
                    link_role=("instance" if link_group_id is not None else None),
                )
                cloned_child = await self.position_repo.create(cloned_child)
                queue.append((child, cloned_child.id))

        return root

    async def _recompute_position_total(self, position: Position) -> None:
        """Recompute one position's ``total`` from its stored qty × rate."""
        new_total = _compute_total(position.quantity, position.unit_rate)
        if new_total != position.total:
            await self.position_repo.update_fields(position.id, total=new_total)

    # ── BOQ operations ────────────────────────────────────────────────────

    async def create_boq(self, data: BOQCreate) -> BOQ:
        """Create a new Bill of Quantities.

        Args:
            data: BOQ creation payload with project_id, name, description.

        Returns:
            The newly created BOQ.

        Raises:
            HTTPException: If the referenced project does not exist.
        """
        # Validate project exists
        from app.modules.projects.models import Project

        result = await self.session.execute(select(Project.id).where(Project.id == data.project_id))
        if result.scalar_one_or_none() is None:
            raise HTTPException(status_code=404, detail=translate("errors.project_not_found", locale=get_locale()))

        default_display_columns = ["ordinal", "description", "unit", "quantity", "unit_rate", "total"]
        boq = BOQ(
            project_id=data.project_id,
            name=data.name,
            description=data.description,
            status="draft",
            estimate_type=data.estimate_type,
            base_date=data.base_date,
            tax_date=data.tax_date,
            metadata_={"display_columns": default_display_columns},
        )
        boq = await self.boq_repo.create(boq)

        # BUG-B-009 (user decision: opt-out): a freshly created BOQ now
        # starts with ZERO markups. Auto-stamping regional BGK/AGK/Wagnis/
        # Gewinn/MwSt (or any other) defaults silently inflated every
        # estimate's grand total before the estimator had reviewed a single
        # line - a violation of the architecture guide principle #7 (AI-augmented,
        # human-confirmed) and the global-copy policy. The explicit path is
        # ``POST /boqs/{boq_id}/markups/apply-defaults`` which still calls
        # ``apply_default_markups`` on demand.

        await _safe_publish(
            "boq.boq.created",
            {"boq_id": str(boq.id), "project_id": str(data.project_id)},
            source_module="oe_boq",
            session=self.session,
        )

        await _safe_audit(
            self.session,
            action="create",
            entity_type="boq",
            entity_id=str(boq.id),
            details={"name": boq.name, "project_id": str(data.project_id)},
        )

        logger.info("BOQ created: %s (project=%s)", boq.name, data.project_id)
        return boq

    async def get_boq(self, boq_id: uuid.UUID) -> BOQ:
        """Get BOQ by ID. Raises 404 if not found."""
        boq = await self.boq_repo.get_by_id(boq_id)
        if boq is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=translate("errors.boq_not_found", locale=get_locale()),
            )
        return boq

    async def _resolve_project_currency(self, boq_id: uuid.UUID) -> str:
        """Resolve the project currency for a BOQ (BUG-B-013).

        ``_stamp_cost_item_compat`` can only flag a EUR-rate-into-USD
        application when it knows the position's home currency. Neither
        ``PositionCreate`` nor ``PositionUpdate`` carry one, so without
        resolving it here a foreign-currency cost-database rate was
        applied silently. We join BOQ → Project to obtain the
        authoritative currency. Best-effort: any failure returns an empty
        string (no currency assumption - never stamp a wrong "EUR").
        """
        try:
            from app.modules.projects.models import Project

            row = (
                await self.session.execute(
                    select(Project.currency).join(BOQ, BOQ.project_id == Project.id).where(BOQ.id == boq_id),
                )
            ).first()
        except Exception:  # noqa: BLE001 - never break a write on this lookup
            logger.debug("Project currency lookup failed for BOQ %s", boq_id, exc_info=True)
            return ""
        if not row or not row[0]:
            return ""
        return str(row[0]).strip()[:3].upper()

    async def _resolve_project_fx(
        self,
        boq_id: uuid.UUID,
    ) -> tuple[str, dict[str, str]]:
        """Resolve ``(base_currency, {code: rate})`` for a BOQ's project.

        Issue #111 - the structured/export rollup needs the project's FX
        table, not just its base currency, to convert foreign-currency
        position totals before summing. Best-effort: any failure returns
        ``("", {})`` so the export never breaks and degrades to raw sums
        (the pre-#111 behaviour) rather than a 500.
        """
        try:
            from app.modules.projects.models import Project

            row = (
                await self.session.execute(
                    select(Project.currency, Project.fx_rates)
                    .join(BOQ, BOQ.project_id == Project.id)
                    .where(BOQ.id == boq_id),
                )
            ).first()
        except Exception:  # noqa: BLE001 - never break an export on this lookup
            logger.debug("Project FX lookup failed for BOQ %s", boq_id, exc_info=True)
            return "", {}
        if not row:
            return "", {}
        base = str(row[0]).strip()[:3].upper() if row[0] else ""
        raw = row[1] if isinstance(row[1], list) else []
        fx_map: dict[str, str] = {}
        for entry in raw:
            if not isinstance(entry, dict):
                continue
            code = str(entry.get("code") or "").strip().upper()
            rate = str(entry.get("rate") or "").strip()
            if code and rate:
                fx_map[code] = rate
        return base, fx_map

    async def _resolve_project_fx_by_project(
        self,
        project_id: uuid.UUID,
    ) -> tuple[str, dict[str, str]]:
        """Resolve ``(base_currency, {code: rate})`` keyed by ``project_id``.

        Sibling of :meth:`_resolve_project_fx` for the project-scoped rollups
        (Project Intelligence widgets) that already hold a project id rather
        than a BOQ id, so they can convert foreign-currency position totals to
        the project BASE before summing. Best-effort: any failure returns
        ``("", {})`` so the widget degrades to raw sums rather than a 500.
        """
        try:
            from app.modules.projects.models import Project

            row = (
                await self.session.execute(
                    select(Project.currency, Project.fx_rates).where(Project.id == project_id),
                )
            ).first()
        except Exception:  # noqa: BLE001 - never break a widget on this lookup
            logger.debug("Project FX lookup failed for project %s", project_id, exc_info=True)
            return "", {}
        if not row:
            return "", {}
        base = str(row[0]).strip()[:3].upper() if row[0] else ""
        raw = row[1] if isinstance(row[1], list) else []
        fx_map: dict[str, str] = {}
        for entry in raw:
            if not isinstance(entry, dict):
                continue
            code = str(entry.get("code") or "").strip().upper()
            rate = str(entry.get("rate") or "").strip()
            if code and rate:
                fx_map[code] = rate
        return base, fx_map

    async def _resolve_project_fx_for_projects(
        self,
        project_ids: list[uuid.UUID],
    ) -> dict[uuid.UUID, tuple[str, dict[str, str]]]:
        """Resolve ``(base_currency, {code: rate})`` for a set of projects in one query.

        Batched sibling of :meth:`_resolve_project_fx_by_project`, for a rollup
        that spans several projects at once (the bill register of many
        projects), which would otherwise pay one lookup per project. Same
        best-effort contract: a project that is missing, or every project when
        the lookup fails, is absent from the mapping, and callers default an
        absent project to ``("", {})``.
        """
        wanted = list(dict.fromkeys(project_ids))
        if not wanted:
            return {}
        try:
            from app.modules.projects.models import Project

            rows = (
                await self.session.execute(
                    select(Project.id, Project.currency, Project.fx_rates).where(Project.id.in_(wanted)),
                )
            ).all()
        except Exception:  # noqa: BLE001 - never break a widget on this lookup
            logger.debug("Project FX lookup failed for projects %s", wanted, exc_info=True)
            return {}
        resolved: dict[uuid.UUID, tuple[str, dict[str, str]]] = {}
        for project_id, currency, fx_rates in rows:
            base = str(currency).strip()[:3].upper() if currency else ""
            raw = fx_rates if isinstance(fx_rates, list) else []
            fx_map: dict[str, str] = {}
            for entry in raw:
                if not isinstance(entry, dict):
                    continue
                code = str(entry.get("code") or "").strip().upper()
                rate = str(entry.get("rate") or "").strip()
                if code and rate:
                    fx_map[code] = rate
            resolved[project_id] = (base, fx_map)
        return resolved

    async def _find_content_duplicate(
        self,
        boq_id: uuid.UUID,
        *,
        description: str | None,
        unit: str | None,
        quantity: Any,
        unit_rate: Any,
        exclude_id: uuid.UUID | None = None,
    ) -> str | None:
        """Return the ordinal of an existing position with identical content.

        BUG-B-014: ``boq_quality`` advertises duplicate detection but only
        ordinal collisions were checked. Two positions with the same
        description+unit+quantity+unit_rate under different ordinals are a
        likely double-count. We scan all positions in the BOQ (rollups
        already use ``list_all_for_boq`` so this is consistent) and return
        the first colliding ordinal, or ``None``. Never raises - duplicate
        detection is advisory and must not break a write.
        """
        # PERF: single query, then an in-memory fingerprint scan. It reads the
        # four compared columns plus id and ordinal, not whole positions:
        # ``list_all_for_boq`` built an ORM object and decoded the metadata of
        # every row in the bill on every price edit. The comparison itself
        # stays in Python, because it case-folds and collapses whitespace in
        # the description and quantises legacy numeric strings, and no SQL
        # expression agrees with that on every database locale. A DB-side
        # filter would need a ``content_hash`` column + backfill - deferred
        # (model refactor).
        try:
            target = _content_fingerprint(description, unit, quantity, unit_rate)
            # Text first: the money columns are quantised only for the few rows
            # that already read the same, not for every row of the bill.
            for pos in await self.position_repo.list_content_keys_for_boq(boq_id, exclude_id=exclude_id):
                if _content_text_key(pos.description, pos.unit) != target[:2]:
                    continue
                if (_quantize_money_str(pos.quantity), _quantize_money_str(pos.unit_rate)) == target[2:]:
                    return pos.ordinal
        except Exception:  # noqa: BLE001 - advisory only, never break the write
            logger.debug("Duplicate-content scan failed for BOQ %s", boq_id, exc_info=True)
        return None

    async def list_boqs_for_project(
        self,
        project_id: uuid.UUID,
        *,
        offset: int = 0,
        limit: int = 50,
    ) -> tuple[list[BOQ], int]:
        """List BOQs for a given project with pagination."""
        return await self.boq_repo.list_for_project(project_id, offset=offset, limit=limit)

    async def list_boqs_for_projects(
        self,
        project_ids: list[uuid.UUID],
        *,
        offset: int = 0,
        limit: int = 50,
    ) -> dict[uuid.UUID, list[BOQ]]:
        """List the BOQs of several projects, paginated per project, in one query.

        Each project's page is the one :meth:`list_boqs_for_project` returns for
        the same ``offset`` and ``limit``. A project with no BOQ on its page is
        absent from the mapping.
        """
        return await self.boq_repo.list_for_projects(project_ids, offset=offset, limit=limit)

    async def count_line_items(self, boq_ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
        """Count the priced line items of each BOQ, excluding section headers.

        This is the figure a bill's card shows in the list. It has to be the
        same figure ``get_boq_with_positions`` reports for the same bill, and
        that endpoint counts by calling ``_is_section`` on every loaded row.
        A list of bills must not load every row of every bill to answer, so
        the exclusion is pushed into SQL here rather than being open-coded by
        each caller that needs it.

        Args:
            boq_ids: BOQs to count. An empty list returns an empty mapping.

        Returns:
            ``{boq_id: line_item_count}``. A BOQ with no line items is absent
            from the mapping rather than present with a zero.
        """
        if not boq_ids:
            return {}

        from sqlalchemy import func

        rows = (
            await self.session.execute(
                select(Position.boq_id, func.count())
                .where(Position.boq_id.in_(boq_ids))
                .where(not_(section_row_clause()))
                .group_by(Position.boq_id)
            )
        ).all()
        counts: dict[uuid.UUID, int] = {boq_id: count for boq_id, count in rows}

        # Subtract the placeholder rows "Add Position" leaves behind, so a
        # blank line the estimator has not typed into yet does not inflate the
        # figure the listing shows.
        #
        # The emptiness test stays in Python (``is_empty_position``) because
        # ``quantity`` is a String column: "0", "0.00" and "" are three
        # spellings of one zero and no portable comparison catches all of
        # them. Restating the predicate in SQL is the mistake ``SECTION_UNITS``
        # exists to prevent, so the query only narrows to the rows that could
        # possibly be empty - a row carrying a description never is - and
        # Python decides each candidate. That candidate set is precisely the
        # blank rows we are trying to stop counting, so it stays small even on
        # a bill with thousands of priced lines.
        blank = (
            await self.session.execute(
                select(Position.boq_id, Position.quantity)
                .where(Position.boq_id.in_(boq_ids))
                .where(not_(section_row_clause()))
                .where(func.trim(func.coalesce(Position.description, "")) == "")
            )
        ).all()
        for boq_id, quantity in blank:
            if _str_to_float(quantity) == 0.0:
                counts[boq_id] = counts.get(boq_id, 0) - 1

        # A BOQ whose every line item turned out to be a placeholder drops out
        # of the mapping rather than reporting a zero, matching the contract
        # above for a BOQ with no line items at all.
        return {boq_id: count for boq_id, count in counts.items() if count > 0}

    async def compute_boq_totals(
        self,
        boq_ids: list[uuid.UUID],
        *,
        positions_by_boq: dict[uuid.UUID, list[Position]] | None = None,
    ) -> dict[uuid.UUID, dict[str, Any]]:
        """Currency-aware money breakdown per BOQ for list / detail endpoints.

        Issue #111 sibling - a SQL ``SUM(Position.total)`` blends per-position
        currencies into a single meaningless number whenever a BOQ mixes (e.g.)
        EUR and USD lines. This converts every leaf position into the project BASE
        currency BEFORE summing, using exactly the same helper the
        CSV/Excel/PDF export path uses (``_leaf_total_base_with_resources`` via
        ``get_boq_structured``), so list / detail / export all report one
        FX-correct figure.

        For a single-currency BOQ (no position carries a foreign currency code
        and no foreign-currency resource) the conversion is an identity, so the
        returned ``direct_cost`` / ``markups_total`` / ``grand_total`` are
        byte-identical to the previous raw-SQL behaviour - no regression.

        Returns ``{boq_id: {direct_cost, markups_total, grand_total,
        base_currency, currencies, is_mixed_currency, has_unresolved_escalation}}``
        plus the fields of :class:`~app.modules.boq.schemas.TotalFlags`, which
        name what the total leaves out. The three money keys keep their historical ``float`` type and meaning;
        the trailing keys are additive metadata the callers may surface.

        ``positions_by_boq`` lets a caller that has just read every position of
        a bill (``list_all_for_boq`` order and contract) hand them over instead
        of having them read a second time; bills it does not cover are read. Both
        flags mean the same kind of thing, that the total below is not safe to
        read as final: one because it blends currencies, the other because an
        escalation line named an index nobody could resolve and was therefore
        left out of the cascade instead of being priced at zero.
        """
        if not boq_ids:
            return {}

        breakdown: dict[uuid.UUID, dict[str, Any]] = {}

        # Batched loads to keep this hot list path O(1) round trips instead of
        # O(BOQs). Previously this looped per BOQ firing ``_resolve_project_fx``
        # (an identical Project JOIN BOQ query) AND an unbounded
        # ``list_all_for_boq`` per iteration - up to ~2xN queries plus a full
        # position-table load for a 100-BOQ page on the 1-core VPS.
        #
        #  * Active markups for the whole set in one query (sort_order applied),
        #    so per-BOQ markup arithmetic reuses the canonical helper that
        #    powers get_boq_structured / the editor.
        #  * Every position for the whole set in one ``boq_id IN (...)`` query,
        #    grouped by BOQ (same no-limit / no-eager-load rollup contract as
        #    ``list_all_for_boq``).
        #  * The owning project id per BOQ in one query, then the FX tables of
        #    every distinct project in one more (Issue #111 conversion is
        #    unchanged, it only stops re-running the identical FX lookup per
        #    BOQ, and per project when the bills span several projects, as the
        #    many-project bill register does).
        markups_by_boq = await self.boq_repo.active_markups_for_boqs(boq_ids)
        # A bill the caller did not hand over is read here, so a partial dict
        # can never report a bill as empty.
        handed = positions_by_boq or {}
        missing = [b for b in boq_ids if b not in handed]
        positions_by_boq = {**handed, **(await self.position_repo.list_all_for_boqs(missing) if missing else {})}
        fx_by_boq = await self._fx_of_boqs(boq_ids)

        for boq_id in boq_ids:
            base, fx_map = fx_by_boq[boq_id]
            breakdown[boq_id] = await self._bill_money(
                positions_by_boq.get(boq_id, []), markups_by_boq.get(boq_id, []), base, fx_map
            )
        return breakdown

    async def _fx_of_boqs(self, boq_ids: list[uuid.UUID]) -> dict[uuid.UUID, tuple[str, dict[str, str]]]:
        """``(base currency, rates)`` of every bill in two queries; blank for a bill without a project."""
        project_by_boq = await self.position_repo.project_ids_for_boqs(boq_ids)
        by_project = await self._resolve_project_fx_for_projects(list(set(project_by_boq.values())))
        out: dict[uuid.UUID, tuple[str, dict[str, str]]] = {}
        for boq_id in boq_ids:
            project_id = project_by_boq.get(boq_id)
            code, rates = by_project.get(project_id, ("", {})) if project_id else ("", {})
            out[boq_id] = ((code or "").strip().upper(), rates)
        return out

    async def _bill_money(
        self,
        positions: Sequence[Position] | Sequence[MoneyRow],
        markups: list[BOQMarkup],
        base: str,
        fx_map: dict[str, str],
    ) -> dict[str, Any]:
        """The :meth:`compute_boq_totals` entry of one bill."""
        direct_cost = Decimal("0")
        currencies: set[str] = set()
        audit = _TotalAudit(base, fx_map)
        for pos in positions:
            if _is_section(pos):
                continue
            audit.add(pos)
            # Same conversion the export/structured rollup applies.
            direct_cost += _leaf_total_base_with_resources(pos, fx_map, base)
            # Record every currency that actually contributes money so the
            # caller can flag a genuinely mixed-currency BOQ. A position
            # priced in base (or with no explicit code) counts as base.
            pos_code = _position_currency(pos)
            meta = pos.metadata_ if isinstance(getattr(pos, "metadata_", None), dict) else {}
            res = meta.get("resources") if isinstance(meta, dict) else None
            if isinstance(res, list):
                for r in res:
                    if isinstance(r, dict):
                        rc = str(r.get("currency") or "").strip().upper()
                        if rc:
                            currencies.add(rc)
            currencies.add(pos_code or base or "")

        # This rollup cannot refuse: one bill pointing at a deleted index
        # series would take down a list several other bills are riding on.
        # So it resolves without raising, keeps the lines that did not
        # resolve out of the cascade rather than letting them price at zero,
        # and flags the total as incomplete alongside the mixed-currency
        # flag that exists for the same reason.
        escalation = await self._resolve_escalation_factors(markups, strict=False)
        priced = _without_unresolved_escalation(markups, escalation.unresolved)
        left_out = [
            _unresolved_markup(m, "escalation_index", escalation.unresolved[m.id])
            for m in markups
            if m.id in escalation.unresolved
        ]
        left_out += _unreadable_markups(markups)

        def _amounts(
            stack: list[BOQMarkup], _pos=positions, _dc=direct_cost, _fx=fx_map, _base=base, _esc=escalation
        ) -> list[tuple[BOQMarkup, Decimal]]:
            return _calculate_markup_amounts_scoped(
                _dc,
                stack,
                _pos,
                lambda pos: _leaf_total_base_with_resources(pos, _fx, _base),
                _esc.factors,
                money_step=money_quantum(_base) if _base else CENT,
            )

        try:
            markup_results = _amounts(priced)
        except HTTPException as exc:
            # Charges on the final price that no price satisfies: left out and
            # flagged like an index that did not resolve, for the same reason.
            left_out += [_unresolved_markup(m, "final_price", str(exc.detail)) for m in priced if is_final_price(m)]
            markup_results = _amounts([m for m in priced if not is_final_price(m)])
        markup_total = sum((amount for _, amount in markup_results), Decimal("0"))
        grand_total = direct_cost + markup_total

        non_base = {c for c in currencies if c and c != base}
        return {
            "direct_cost": float(_round_currency(direct_cost, base)),
            "markups_total": float(_round_currency(markup_total, base)),
            "grand_total": float(_round_currency(grand_total, base)),
            "base_currency": base,
            "currencies": sorted(c for c in currencies if c),
            # Mixed only when a foreign code is present alongside the base
            # (or alongside another foreign code) - a wholly single-currency
            # BOQ is never flagged.
            "is_mixed_currency": bool(non_base) and len(currencies - {""}) > 1,
            # True when an escalation index or a charge on the final price
            # could not be resolved. The money below is then short by that line, and a
            # caller that prints it as a final figure is printing a number
            # the bill itself would refuse to produce.
            "has_unresolved_escalation": any(m["reason"] in ("escalation_index", "final_price") for m in left_out),
            **audit.flags(left_out),
        }

    async def total_of_each_boq(self, boq_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, dict[str, Any]]:
        """:meth:`compute_boq_totals` for whole lineages, with the money as Decimal in the project's precision.

        One bill is in memory at a time, with the columns its total needs, so
        thirty revisions of a large bill cost no more memory than one.
        """
        ids = list(dict.fromkeys(boq_ids))
        if not ids:
            return {}
        markups_by_boq = await self.boq_repo.active_markups_for_boqs(ids)
        fx_by_boq = await self._fx_of_boqs(ids)
        out: dict[uuid.UUID, dict[str, Any]] = {}
        for boq_id in ids:
            base, fx_map = fx_by_boq[boq_id]
            # Not bound to a name, or the lines would live on while the next bill is read.
            money = await self._bill_money(
                await self.position_repo.money_rows_for_boq(boq_id), markups_by_boq.get(boq_id, []), base, fx_map
            )
            exact = {key: _round_currency(money[key], base) for key in ("direct_cost", "markups_total", "grand_total")}
            out[boq_id] = {**money, **exact}
        return out

    async def update_boq(self, boq_id: uuid.UUID, data: BOQUpdate) -> BOQ:
        """Update BOQ metadata fields.

        Args:
            boq_id: Target BOQ identifier.
            data: Partial update payload.

        Returns:
            Updated BOQ.

        Raises:
            HTTPException 404 if BOQ not found.
            HTTPException 409 if the BOQ is locked and the status would change.
        """
        boq = await self.get_boq(boq_id)

        fields = data.model_dump(exclude_unset=True)
        # Status and lock move together, and only through the lock and unlock
        # endpoints: locking approves the bill and sets it ``final``, unlocking
        # (admin or manager only) puts it back to ``draft``. Moving a LOCKED
        # bill's status here would make it read as a draft or an archive while
        # every writer still refuses it, and would skip the unlock endpoint's
        # role check. An echo of the current status is not a change and passes,
        # and so do the other header fields. On an unlocked bill the editor's
        # review flow (draft to final and back) is untouched.
        if "status" in fields and fields["status"] != boq.status:
            await self._ensure_boq_writable(boq_id)
        # Map 'metadata' key to the model's 'metadata_' column.
        # MERGE the incoming metadata into the row's existing JSON instead of
        # replacing the whole column - a PATCH that carries only a couple of
        # keys must not wipe every other key (silent JSON data loss). Mirrors
        # the merge pattern used in update_position above.
        tax_included = fields.pop("tax_included_in_prices", None)
        if "metadata" in fields:
            incoming_meta = fields.pop("metadata")
            existing_meta = boq.metadata_ if isinstance(boq.metadata_, dict) else {}
            if isinstance(incoming_meta, dict):
                fields["metadata_"] = {**existing_meta, **incoming_meta}
            else:
                fields["metadata_"] = incoming_meta
        if tax_included is not None:
            base_meta = fields.get("metadata_")
            if not isinstance(base_meta, dict):
                base_meta = boq.metadata_ if isinstance(boq.metadata_, dict) else {}
            fields["metadata_"] = {**base_meta, "tax_included_in_prices": bool(tax_included)}

        if fields:
            await self.boq_repo.update_fields(boq_id, **fields)

            await _safe_publish(
                "boq.boq.updated",
                {"boq_id": str(boq_id), "fields": list(fields.keys())},
                session=self.session,
            )

        # Re-fetch to return fresh data
        return await self.get_boq(boq_id)

    async def delete_boq(self, boq_id: uuid.UUID) -> None:
        """Delete a BOQ and all its positions.

        A locked bill is refused like every other write to it: deleting it
        would remove its approved figures in one step. Unlock it first.

        Raises:
            HTTPException 404: BOQ not found.
            HTTPException 409: BOQ is locked and cannot be modified.
        """
        boq = await self.get_boq(boq_id)
        await self._ensure_boq_writable(boq_id)
        project_uuid = boq.project_id
        project_id = str(project_uuid)

        # Capture the soon-to-be-deleted position IDs BEFORE the cascade so
        # we can scrub them out of any Schedule Activity.boq_position_ids JSON
        # arrays - the same orphan-reference guard ``delete_position`` applies.
        # The DB CASCADE removes the position rows but leaves those JSON
        # references dangling (they would point at IDs that no longer exist).
        # Done while the rows are still present and using the project id
        # captured up front (the BOQ row is gone after the delete, so the
        # helper could not re-resolve it).
        deleted_position_ids = [
            str(pid)
            for pid in (await self.session.execute(select(Position.id).where(Position.boq_id == boq_id)))
            .scalars()
            .all()
        ]
        if deleted_position_ids:
            await self._scrub_activity_position_refs(
                boq_id,
                deleted_position_ids,
                project_id=project_uuid,
            )
        await self._release_generated_budgets(boq_id, project_uuid, deleted_position_ids)

        await self.boq_repo.delete(boq_id)

        await _safe_publish(
            "boq.boq.deleted",
            {"boq_id": str(boq_id), "project_id": project_id},
            source_module="oe_boq",
            session=self.session,
        )

        logger.info("BOQ deleted: %s", boq_id)

    async def _release_generated_budgets(
        self,
        boq_id: uuid.UUID,
        project_id: uuid.UUID,
        position_ids: Sequence[str],
    ) -> None:
        """Remove or detach the budgets "Create budget" generated from this bill.

        That endpoint writes finance budgets stamped with ``boq_id`` in their
        metadata and one cost model budget line per position. Neither has a
        foreign key to the bill, so deleting the bill left both behind as budget
        that no bill stands behind. A generated row nobody has worked on goes
        with the bill. A row with money recorded against it since (committed,
        actual, earned, or a revised finance budget) is a record in its own
        right and is kept, detached from the bill: the finance row notes which
        bill it came from, the budget line drops its position link.
        """
        from app.modules.finance.models import ProjectBudget

        budgets = (
            (await self.session.execute(select(ProjectBudget).where(ProjectBudget.project_id == project_id)))
            .scalars()
            .all()
        )
        for budget in budgets:
            meta = budget.metadata_ if isinstance(budget.metadata_, dict) else {}
            if meta.get("boq_id") != str(boq_id):
                continue
            untouched = (
                _is_zero(budget.committed)
                and _is_zero(budget.actual)
                and Decimal(str(budget.revised_budget or 0)) == Decimal(str(budget.original_budget or 0))
            )
            if untouched:
                await self.session.delete(budget)
            else:
                detached = {k: v for k, v in meta.items() if k != "boq_id"}
                detached["deleted_boq_id"] = str(boq_id)
                budget.metadata_ = detached

        await self._release_position_budget_lines(position_ids)
        await self.session.flush()

    async def _release_position_budget_lines(self, position_ids: Sequence[str]) -> None:
        """Remove or detach the cost model budget lines of deleted positions.

        One line per position is generated by "Create budget", linked by
        ``boq_position_id`` with no foreign key behind it. A line with no money
        recorded goes with its position; a line with committed, actual or earned
        money is kept and drops the link, so the record survives the position.
        Shared by ``delete_boq`` and ``delete_position``.
        """
        if not position_ids:
            return
        from app.modules.costmodel.models import BudgetLine

        lines = (
            (
                await self.session.execute(
                    select(BudgetLine).where(
                        BudgetLine.boq_position_id.in_([uuid.UUID(pid) for pid in position_ids]),
                    )
                )
            )
            .scalars()
            .all()
        )
        for line in lines:
            untouched = _is_zero(line.committed_amount) and _is_zero(line.actual_amount) and line.earned_amount is None
            if untouched:
                await self.session.delete(line)
            else:
                line.boq_position_id = None

    # ── Position operations ───────────────────────────────────────────────

    async def add_position(self, data: PositionCreate) -> Position:
        """Add a new position to a BOQ.

        Auto-calculates total = quantity * unit_rate.
        Assigns sort_order to place the position at the end.

        Args:
            data: Position creation payload.

        Returns:
            The newly created position.

        Raises:
            HTTPException 404 if the target BOQ doesn't exist.
            HTTPException 409 if the BOQ is locked.
            HTTPException 422 if ``cost_item_id`` was supplied but does not
                reference an active CostItem (Issue #79).
        """
        await self._ensure_not_locked(data.boq_id)

        # ── Issue #127: reuse-by-code (linked instance) ──────────────────
        # If a reusable code was supplied AND a master/owner of that code
        # already exists ANYWHERE in the project, do NOT dead-end with
        # "código ya existe": create a REUSED instance carrying the
        # master's definition + sub-structure. The instance gets its OWN
        # auto-assigned BOQ-unique ordinal and its own per-instance
        # quantity, so the ordinal-uniqueness invariant (GAEB X83 +
        # boq_quality.no_duplicate_ordinals) is never violated.
        supplied_code = (getattr(data, "reference_code", None) or "").strip()
        link_mode = getattr(data, "link_mode", None)
        project_id = await self.position_repo.project_id_for_boq(data.boq_id)
        if supplied_code and link_mode != "standalone":
            # Cross-BOQ lookup only when the user explicitly requested
            # linked reuse ("link" or "copy").  Default (link_mode is None)
            # restricts to the SAME BOQ so a matching reference_code in a
            # sibling BOQ cannot silently donate its description/resources.
            scope_boq_id = data.boq_id if link_mode not in ("link", "copy") else None
            master = (
                await self.position_repo.find_master_by_reference_code(project_id, supplied_code, boq_id=scope_boq_id)
                if project_id is not None
                else None
            )
            if master is not None and str(master.boq_id) and master.id is not None:
                return await self._create_reused_position(
                    data=data,
                    master=master,
                    project_id=project_id,
                    reference_code=supplied_code,
                    as_copy=(link_mode == "copy"),
                )

        # Check ordinal uniqueness within the BOQ
        if await self.position_repo.ordinal_exists(data.boq_id, data.ordinal):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Position with ordinal '{data.ordinal}' already exists in this BOQ",
            )

        # Cycle / cross-BOQ guard. The (rare) client-supplied id case where
        # parent_id == id would otherwise create an immediate self-loop.
        await self._validate_parent_id(
            boq_id=data.boq_id,
            position_id=None,
            new_parent_id=data.parent_id,
        )
        # Issue #136: enforce the configurable deep-nesting cap.
        await self._validate_nesting_depth(new_parent_id=data.parent_id)

        # Issue #79: validate and stamp ``metadata.cost_item_id`` so a position
        # created with ``source='cwicr'`` (or any source) can carry a typed
        # link back to the cost database.  No DB migration - we piggyback
        # on the existing JSON metadata column.
        merged_metadata: dict[str, Any] = dict(data.metadata) if isinstance(data.metadata, dict) else {}
        if data.cost_item_id is not None:
            try:
                cost_repo = CostItemRepository(self.session)
                cost_item = await cost_repo.get_by_id(data.cost_item_id)
            except HTTPException:
                raise
            except Exception as exc:  # noqa: BLE001 - surface any DB failure as 422
                logger.exception("add_position cost_item lookup failed for %s", data.cost_item_id)
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=(f"cost_item_id does not reference an active CostItem ({type(exc).__name__})"),
                ) from exc
            if cost_item is None or not getattr(cost_item, "is_active", False):
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="cost_item_id does not reference an active CostItem",
                )
            merged_metadata["cost_item_id"] = str(data.cost_item_id)
            # BUG-B-013: stamp cost-item unit/currency provenance and flag
            # a non-blocking warning on unit / currency mismatch.
            _cost_compat_warned = _stamp_cost_item_compat(
                merged_metadata,
                cost_item=cost_item,
                position_unit=data.unit,
                project_currency=await self._resolve_project_currency(data.boq_id),
            )
        else:
            _cost_compat_warned = False
        # A line made from a regional price list keeps the list's region,
        # edition and shares. The editor's add-from-database modal names its
        # item inside the metadata rather than at the top level.
        await carry_from_link(
            self.session, merged_metadata, cost_item=cost_item if data.cost_item_id is not None else None
        )

        # Stamp the CWICR variant snapshot so the position's unit_rate is
        # immutable from the cost-database side: a later re-import or rate
        # update on the source CostItem cannot rewrite it silently.  Only
        # active when the caller actually attached a ``variant`` or
        # ``variant_default`` marker (no-op for plain manual positions).
        currency_hint = merged_metadata.get("currency") if isinstance(merged_metadata, dict) else None
        _stamp_variant_snapshot(
            merged_metadata,
            unit_rate=data.unit_rate,
            currency=currency_hint if isinstance(currency_hint, str) else None,
        )
        _stamp_resource_variant_snapshots(
            merged_metadata,
            position_currency=currency_hint if isinstance(currency_hint, str) else None,
        )
        # Canonical M/L/E rollup: keep ``resource_breakdown`` in sync with the
        # resources list so the BOQ grid split columns / pill never go stale.
        _stamp_resource_breakdown(merged_metadata)

        if data.net_quantity is not None:
            factor = await self._effective_quantity_factor(data.boq_id, data.parent_id, data.quantity_factor)
            data = data.model_copy(update={"quantity": priced_quantity(data.net_quantity, factor)})

        total = _compute_total(data.quantity, data.unit_rate)
        max_order = await self.position_repo.get_max_sort_order(data.boq_id)

        # ── Issue #139: insert directly below the selected row ────────────
        # When the client passes ``after_position_id`` (the row the user had
        # selected when they hit "Add position"), slot the new partida
        # immediately after that sibling instead of at the end of the
        # section: open a one-slot gap by bumping every later position down
        # by one, then take ``target.sort_order + 1``. The target must live
        # in the SAME BOQ - a stale / cross-BOQ id silently falls back to
        # the append-at-end behaviour rather than scrambling order.
        new_sort_order = max_order + 1
        if data.after_position_id is not None:
            anchor = await self.position_repo.get_by_id(data.after_position_id)
            if anchor is not None and anchor.boq_id == data.boq_id:
                await self.position_repo.shift_sort_order_after(data.boq_id, int(anchor.sort_order))
                new_sort_order = int(anchor.sort_order) + 1
        elif data.parent_id is not None:
            # ── Issue #149: keep the partida INSIDE the clicked section ──────
            # A position added via a specific section's "Add position" button
            # (explicit ``parent_id``, no ``after_position_id``) must land
            # inside *that* section - grouped with the section's own line
            # items and ahead of any sub-sections. Without this it inherits
            # the global-max ``sort_order`` and the grid (which walks
            # ``parent_id`` then orders siblings by ``sort_order``) renders it
            # after the last sub-section's entire subtree, so it looks as if
            # it were filed under that sub-section. We slot it right after the
            # section's existing direct line items but strictly before its
            # first sub-section, which is unambiguous regardless of any
            # legacy interleaving created before this fix.
            parent_pos = await self.position_repo.get_by_id(data.parent_id)
            if parent_pos is not None and parent_pos.boq_id == data.boq_id:
                direct_children = await self.position_repo.list_children(data.parent_id)
                leaf_so = [int(c.sort_order) for c in direct_children if not _is_section(c)]
                sub_so = [int(c.sort_order) for c in direct_children if _is_section(c)]
                anchor_so = max(leaf_so) if leaf_so else int(parent_pos.sort_order)
                if sub_so:
                    anchor_so = min(anchor_so, min(sub_so) - 1)
                anchor_so = max(anchor_so, int(parent_pos.sort_order))
                await self.position_repo.shift_sort_order_after(data.boq_id, anchor_so)
                new_sort_order = anchor_so + 1

        # BUG-B-014: non-blocking boq_quality duplicate-content check.
        _dup_ordinal = await self._find_content_duplicate(
            data.boq_id,
            description=data.description,
            unit=data.unit,
            quantity=data.quantity,
            unit_rate=data.unit_rate,
        )
        if _dup_ordinal is not None:
            _apply_duplicate_warning(merged_metadata, _dup_ordinal)

        # Issue #127: every position carries a reusable ``reference_code``.
        # Supplied code used verbatim (no collision here - either none, or
        # link_mode='standalone' which intentionally re-uses the literal
        # code without linking); otherwise stamp a stable internal code so
        # the position is always referenceable.
        resolved_reference_code = await self._resolve_create_reference_code(project_id, supplied_code or None)

        # Issue #457 - lift the production-norm identity out of the metadata
        # onto its own columns so a per-norm rollup can group by it instead of
        # matching the serialised JSON by string shape.
        norm_id, norm_work_key = _norm_provenance_from_metadata(merged_metadata)

        position = Position(
            boq_id=data.boq_id,
            parent_id=data.parent_id,
            ordinal=data.ordinal,
            description=data.description,
            unit=data.unit,
            # BUG-MATH01: quantise inputs to 4 dp at the storage boundary.
            quantity=_quantize_money_str(data.quantity),
            net_quantity=(_quantize_money_str(data.net_quantity) if data.net_quantity is not None else None),
            quantity_factor=_factor_str(data.quantity_factor),
            quantity_factor_note=data.quantity_factor_note or None,
            unit_rate=_quantize_money_str(data.unit_rate),
            total=total,
            classification=data.classification,
            source=data.source,
            confidence=str(data.confidence) if data.confidence is not None else None,
            risk_dispersion=(str(data.risk_dispersion) if data.risk_dispersion is not None else None),
            price_basis=data.price_basis,
            image_document_id=await self._checked_image(data.boq_id, data.image_document_id),
            cad_element_ids=data.cad_element_ids,
            metadata_=merged_metadata,
            norm_id=norm_id,
            norm_work_key=norm_work_key,
            # BUG-B-013 (cost-item unit/currency) + BUG-B-014 (duplicate
            # content) both surface on the validation traffic-light.
            validation_status=("warnings" if (_cost_compat_warned or _dup_ordinal is not None) else "pending"),
            sort_order=new_sort_order,
            reference_code=resolved_reference_code,
            # Standalone: no link group yet. The first reuse promotes this
            # row to 'master' and assigns a group (see _create_reused_position).
            link_group_id=None,
            link_role=None,
        )
        position = await self.position_repo.create(position)

        # Record a usage-ledger entry so the Cost Database "used in N
        # estimates" indicator (and the certainty badge frequency) reflect
        # this add immediately. Append-only; gated on a real cost_item link
        # and a resolvable project. Wrapped so a ledger failure never blocks
        # the position create - the indicator is informational, not a gate.
        if data.cost_item_id is not None and project_id is not None:
            try:
                from app.modules.costs.intelligence import CostUsageRecorder

                await CostUsageRecorder(self.session).record(
                    data.cost_item_id,
                    project_id=project_id,
                    unit_rate_at_use=position.unit_rate,
                    currency_at_use=_position_currency(position) or await self._resolve_project_currency(data.boq_id),
                    context="boq",
                )
            except Exception:  # noqa: BLE001 - ledger is best-effort
                logger.warning(
                    "Failed to record cost-item usage for %s on BOQ %s",
                    data.cost_item_id,
                    data.boq_id,
                    exc_info=True,
                )

        await _safe_publish(
            "boq.position.created",
            {
                "position_id": str(position.id),
                "boq_id": str(data.boq_id),
                "ordinal": data.ordinal,
            },
            source_module="oe_boq",
            session=self.session,
        )

        await _safe_audit(
            self.session,
            action="create",
            entity_type="position",
            entity_id=str(position.id),
            details={
                "boq_id": str(data.boq_id),
                "ordinal": data.ordinal,
                "description": (data.description or "")[:100],
            },
        )

        logger.info("Position added: %s to BOQ %s", data.ordinal, data.boq_id)
        return position

    async def add_positions_in_document_order(
        self,
        boq_id: uuid.UUID,
        items: Sequence[tuple[uuid.UUID, PositionCreate]],
        *,
        chunk_size: int = 500,
    ) -> list[uuid.UUID]:
        """Create an imported bill's rows in the order the file lists them, in one transaction.

        The import path for a bill whose rows arrive in tree order: every
        section before the rows filed under it, a section's own items before
        its sub-sections. Each item carries the id it will be stored under, so
        a row can name a section created in the same call as its parent.

        It writes what :meth:`add_position` writes for the same payload (the
        duplicate-content warning, the internal reference code, the variant
        and resource stamps, the nesting cap), but with a fixed number of
        queries instead of about a dozen per row: ``add_position`` re-reads
        the parent's children, shifts the sort order of every later row and
        rescans the bill for duplicates on each call, so a bill of a few
        thousand rows did not finish inside a request. Rows are flushed in
        chunks and leave the session's identity map once written, so the
        session does not grow with the bill (the payloads passed in still
        do). One ``boq.positions.bulk_created`` event names every created id,
        for the search index.

        Raises:
            BulkCreateNotApplicable: The rows need what only the per-row path
                does (a cost-item link, a reference code to reuse, an anchor
                row), an ordinal is taken or repeated, a parent is not a
                section created earlier in the same call, or a row would sit
                deeper than the nesting cap. Nothing has been written; the
                caller creates the rows one by one instead.
        """
        if not items:
            return []
        await self._ensure_not_locked(boq_id)

        seen: set[str] = set()
        tier: dict[uuid.UUID, int] = {}
        for position_id, data in items:
            if (
                data.boq_id != boq_id
                or data.cost_item_id is not None
                or (getattr(data, "reference_code", None) or "").strip()
                or getattr(data, "after_position_id", None) is not None
                or data.ordinal in seen
            ):
                raise BulkCreateNotApplicable(data.ordinal)
            seen.add(data.ordinal)
            if data.parent_id is None:
                tier[position_id] = 1
            elif data.parent_id in tier:
                tier[position_id] = tier[data.parent_id] + 1
            else:
                raise BulkCreateNotApplicable(data.ordinal)
            if tier[position_id] > MAX_NESTING_DEPTH:
                raise BulkCreateNotApplicable(data.ordinal)
        if await self.position_repo.ordinals_taken(boq_id, seen):
            raise BulkCreateNotApplicable("ordinal taken")

        project_id = await self.position_repo.project_id_for_boq(boq_id)
        max_order = await self.position_repo.get_max_sort_order(boq_id)
        # First ordinal per content fingerprint, existing rows first: the row
        # ``_find_content_duplicate`` would name, as the rows are added in order.
        first_with: dict[tuple[str, str, str, str], str] = {}
        for row in await self.position_repo.list_content_keys_for_boq(boq_id):
            first_with.setdefault(
                _content_fingerprint(row.description, row.unit, row.quantity, row.unit_rate), row.ordinal
            )
        codes = await self._fresh_reference_codes(project_id, len(items))

        created: list[uuid.UUID] = []
        pending: list[Position] = []
        for offset, ((position_id, data), code) in enumerate(zip(items, codes, strict=True), start=1):
            metadata: dict[str, Any] = dict(data.metadata) if isinstance(data.metadata, dict) else {}
            currency_hint = metadata.get("currency")
            _stamp_variant_snapshot(
                metadata,
                unit_rate=data.unit_rate,
                currency=currency_hint if isinstance(currency_hint, str) else None,
            )
            _stamp_resource_variant_snapshots(
                metadata,
                position_currency=currency_hint if isinstance(currency_hint, str) else None,
            )
            _stamp_resource_breakdown(metadata)
            fingerprint = _content_fingerprint(data.description, data.unit, data.quantity, data.unit_rate)
            duplicate_of = first_with.setdefault(fingerprint, data.ordinal)
            if duplicate_of != data.ordinal:
                _apply_duplicate_warning(metadata, duplicate_of)
            norm_id, norm_work_key = _norm_provenance_from_metadata(metadata)
            pending.append(
                Position(
                    id=position_id,
                    boq_id=boq_id,
                    parent_id=data.parent_id,
                    ordinal=data.ordinal,
                    description=data.description,
                    unit=data.unit,
                    quantity=_quantize_money_str(data.quantity),
                    unit_rate=_quantize_money_str(data.unit_rate),
                    total=_compute_total(data.quantity, data.unit_rate),
                    classification=data.classification,
                    source=data.source,
                    confidence=str(data.confidence) if data.confidence is not None else None,
                    risk_dispersion=(str(data.risk_dispersion) if data.risk_dispersion is not None else None),
                    price_basis=data.price_basis,
                    image_document_id=await self._checked_image(data.boq_id, data.image_document_id),
                    cad_element_ids=data.cad_element_ids,
                    metadata_=metadata,
                    norm_id=norm_id,
                    norm_work_key=norm_work_key,
                    validation_status="warnings" if duplicate_of != data.ordinal else "pending",
                    sort_order=max_order + offset,
                    reference_code=code,
                    link_group_id=None,
                    link_role=None,
                )
            )
            if len(pending) >= chunk_size:
                created.extend(await self._flush_and_release(pending))
                pending = []
        created.extend(await self._flush_and_release(pending))

        await _safe_publish(
            "boq.positions.bulk_created",
            {"boq_id": str(boq_id), "count": len(created), "position_ids": [str(pid) for pid in created]},
            source_module="oe_boq",
            session=self.session,
        )
        await _safe_audit(
            self.session,
            action="bulk_create",
            entity_type="position",
            entity_id=str(boq_id),
            details={"count": len(created)},
        )
        logger.info("Imported %d positions into BOQ %s in document order", len(created), boq_id)
        return created

    async def _flush_and_release(self, positions: list[Position]) -> list[uuid.UUID]:
        """Write ``positions`` and drop them from the identity map; their ids in order."""
        if not positions:
            return []
        self.session.add_all(positions)
        await self.session.flush()
        ids = [position.id for position in positions]
        for position in positions:
            self.session.expunge(position)
        return ids

    async def _fresh_reference_codes(self, project_id: uuid.UUID | None, count: int) -> list[str]:
        """``count`` internal reference codes no position of the project uses yet, in one query per round."""
        codes: list[str] = []
        for _ in range(8):
            wanted = count - len(codes)
            if wanted <= 0:
                break
            candidates = list(dict.fromkeys(_generate_internal_reference_code() for _ in range(wanted)))
            candidates = [c for c in candidates if c not in codes]
            if project_id is not None:
                used = await self.position_repo.reference_codes_used_in_project(project_id, candidates)
                candidates = [c for c in candidates if c not in used]
            codes.extend(candidates)
        while len(codes) < count:
            # Astronomically unlikely: the same fallback as a single create.
            codes.append(f"{_generate_internal_reference_code()}{uuid.uuid4().hex[:4].upper()}"[:64])
        return codes[:count]

    async def _create_reused_position(
        self,
        *,
        data: PositionCreate,
        master: Position,
        project_id: uuid.UUID | None,
        reference_code: str,
        as_copy: bool,
    ) -> Position:
        """Create a reused position from an existing code's master.

        Issue #127. Deep-copies the master's definition + child subtree
        (via the shared ``_clone_subtree`` helper), assigns a fresh
        BOQ-unique ordinal (NEVER reuses the master's - the
        ordinal-uniqueness invariant holds) and the client-supplied
        quantity (default 0). When ``as_copy`` is False (the default 'link'
        path) the new position joins the master's link group as an
        ``instance``; the master is promoted to ``master`` and assigned a
        group id if it was still standalone. ``as_copy=True`` is a one-time
        clone with link fields left NULL (no future propagation).
        """
        target_boq = data.boq_id

        # ``PositionRepository.update_fields`` copies the values it wrote onto
        # the row it touched and leaves every other loaded instance alone, but
        # anything it does expire has to be reloaded, and that read raises
        # MissingGreenlet under the async session. These locals hold the
        # pre-promote identity the deep-copy needs; a live copy is re-fetched
        # afterwards for the definition values.
        master_id = master.id
        master_ordinal = master.ordinal
        master_link_group_id = master.link_group_id
        master_link_role = master.link_role
        master_boq_id = master.boq_id

        # The owner may sit in another bill of the project. Linking to a plain
        # owner promotes it to master, and linking to a group member that lost
        # its role gives the role back; both write into the owner's bill. A
        # locked bill does not change at all, so that link is refused here,
        # before anything is written. Joining a group whose owner is already
        # the master writes nothing into its bill and goes ahead, as does a copy.
        if not as_copy and (master_link_group_id is None or master_link_role != "master"):
            locked = await self._locked_bills_among({master_boq_id})
            if master_boq_id in locked:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=translate(
                        "errors.boq_link_owner_locked",
                        locale=get_locale(),
                        code=reference_code,
                        bill=locked[master_boq_id],
                    ),
                )

        # Resolve / create the link group (only for the linked path).
        link_group_id: uuid.UUID | None = None
        link_role: str | None = None
        if not as_copy:
            if master_link_group_id is not None:
                link_group_id = master_link_group_id
                # Master may currently be a bare 'master' (group existed) -
                # nothing to do. If it lost its role, restore it.
                if master_link_role != "master":
                    await self.position_repo.update_fields(master_id, link_role="master")
            else:
                # Promote the standalone owner to master + open a group.
                link_group_id = uuid.uuid4()
                await self.position_repo.update_fields(
                    master_id,
                    link_group_id=link_group_id,
                    link_role="master",
                    # Ensure the master carries the shared code (it should
                    # already, but a standalone owner found by code is
                    # authoritative).
                    reference_code=reference_code,
                )
            link_role = "instance"

        # Fresh unique ordinal derived from the client-supplied ordinal
        # (fallback to the master's). NEVER the master's own ordinal.
        base_ordinal = (data.ordinal or master_ordinal or "REUSE").strip() or "REUSE"
        if await self.position_repo.ordinal_exists(target_boq, base_ordinal):
            new_ordinal = await self._next_free_ordinal(target_boq, base_ordinal)
        else:
            new_ordinal = base_ordinal

        # Per-instance quantity (client-supplied, default 0). Quantities
        # are NEVER inherited from the master.
        qty = data.quantity if data.quantity is not None else 0

        # Re-fetch the master so the deep-copy reads the definition values as
        # they stand after the promote above, not the pre-promote ones.
        live_master = await self.position_repo.get_by_id(master_id)
        new_position = await self._clone_subtree(
            live_master if live_master is not None else master,
            boq_id=target_boq,
            new_parent_id=data.parent_id,
            ordinal=new_ordinal,
            quantity=str(qty),
            link_group_id=link_group_id,
            link_role=link_role,
            reference_code=reference_code,
        )

        await _safe_publish(
            "boq.position.created",
            {
                "position_id": str(new_position.id),
                "boq_id": str(target_boq),
                "ordinal": new_ordinal,
                "reference_code": reference_code,
                "reused_from": str(master_id),
                "linked": not as_copy,
            },
            source_module="oe_boq",
            session=self.session,
        )
        await _safe_audit(
            self.session,
            action="reuse_code" if not as_copy else "copy_code",
            entity_type="position",
            entity_id=str(new_position.id),
            details={
                "boq_id": str(target_boq),
                "ordinal": new_ordinal,
                "reference_code": reference_code,
                "master_id": str(master_id),
                "linked": not as_copy,
            },
        )
        logger.info(
            "Position %s code '%s' from master %s → %s (BOQ %s)",
            "linked" if not as_copy else "copied",
            reference_code,
            master_id,
            new_position.id,
            target_boq,
        )
        return new_position

    async def bulk_add_positions(
        self,
        boq_id: uuid.UUID,
        items: list[PositionCreate],
    ) -> list[Position]:
        """Add many positions to a BOQ in a single flush (Probe-A perf).

        This is the high-throughput path used by Takeoff, Excel-import,
        and AI-Smart-Import. Compared to calling ``add_position`` in a
        loop:

        * one ``get_max_sort_order`` query (was N)
        * one ordinal-uniqueness DB check (was N)
        * one ``session.add_all`` + flush (was N flushes)
        * no per-row event publish - a single ``boq.positions.bulk_created``
          fires at the end with the count
        * audit log writes a single ``bulk_create`` entry; per-row audit
          would dominate insert time at 100+ rows

        Validation parity with ``add_position``:

        * BOQ lock check fires once
        * Ordinals must be unique inside the supplied batch AND against
          existing rows
        * cost_item_id linkage validated per row (one CostItem lookup
          each - could be batched further but rarely > 5/100 in practice)
        * Variant snapshots stamped per row

        Returns the inserted ``Position`` objects in input order.
        """
        if not items:
            return []
        await self._ensure_not_locked(boq_id)

        # Single DB hit for the next sort_order base.
        max_order = await self.position_repo.get_max_sort_order(boq_id)

        # Dedupe ordinals inside the batch first; reject the whole
        # batch on collision so the caller doesn't get partial inserts.
        seen_ordinals: set[str] = set()
        for it in items:
            if it.ordinal in seen_ordinals:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        f"Duplicate ordinal '{it.ordinal}' inside the bulk "
                        f"payload - every position must have a unique ordinal."
                    ),
                )
            seen_ordinals.add(it.ordinal)

        # One DB check for collisions against existing rows.
        existing_stmt = select(Position.ordinal).where(
            Position.boq_id == boq_id,
            Position.ordinal.in_(seen_ordinals),
        )
        existing_ordinals = {row[0] for row in (await self.session.execute(existing_stmt)).all()}
        if existing_ordinals:
            sample = next(iter(existing_ordinals))
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Position with ordinal '{sample}' already exists "
                    f"in this BOQ ({len(existing_ordinals)} collision"
                    f"{'s' if len(existing_ordinals) != 1 else ''} total)."
                ),
            )

        cost_repo: CostItemRepository | None = None
        new_positions: list[Position] = []
        # BUG-B-013: resolve the project currency once for the whole batch
        # so a foreign-currency cost-database rate is flagged on every line.
        _bulk_project_currency = await self._resolve_project_currency(boq_id)
        for offset, data in enumerate(items, start=1):
            await self._validate_parent_id(
                boq_id=boq_id,
                position_id=None,
                new_parent_id=data.parent_id,
            )
            # Issue #136: deep-nesting cap also guards the bulk path.
            await self._validate_nesting_depth(new_parent_id=data.parent_id)

            merged_metadata: dict[str, Any] = dict(data.metadata) if isinstance(data.metadata, dict) else {}
            if data.cost_item_id is not None:
                if cost_repo is None:
                    cost_repo = CostItemRepository(self.session)
                cost_item = await cost_repo.get_by_id(data.cost_item_id)
                if cost_item is None or not getattr(cost_item, "is_active", False):
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        detail=(f"cost_item_id {data.cost_item_id} does not reference an active CostItem"),
                    )
                merged_metadata["cost_item_id"] = str(data.cost_item_id)
                _bulk_cost_warned = _stamp_cost_item_compat(
                    merged_metadata,
                    cost_item=cost_item,
                    position_unit=data.unit,
                    project_currency=_bulk_project_currency,
                )
            else:
                _bulk_cost_warned = False
            await carry_from_link(
                self.session, merged_metadata, cost_item=cost_item if data.cost_item_id is not None else None
            )

            currency_hint = merged_metadata.get("currency") if isinstance(merged_metadata, dict) else None
            _stamp_variant_snapshot(
                merged_metadata,
                unit_rate=data.unit_rate,
                currency=currency_hint if isinstance(currency_hint, str) else None,
            )
            _stamp_resource_variant_snapshots(
                merged_metadata,
                position_currency=currency_hint if isinstance(currency_hint, str) else None,
            )

            # Issue #457, same derivation as the single-position create: the
            # bulk path builds its rows directly rather than calling through it.
            _bulk_norm_id, _bulk_norm_key = _norm_provenance_from_metadata(merged_metadata)

            new_positions.append(
                Position(
                    boq_id=boq_id,
                    parent_id=data.parent_id,
                    ordinal=data.ordinal,
                    description=data.description,
                    unit=data.unit,
                    quantity=_quantize_money_str(data.quantity),
                    unit_rate=_quantize_money_str(data.unit_rate),
                    total=_compute_total(data.quantity, data.unit_rate),
                    classification=data.classification,
                    source=data.source,
                    confidence=(str(data.confidence) if data.confidence is not None else None),
                    cad_element_ids=data.cad_element_ids,
                    norm_id=_bulk_norm_id,
                    norm_work_key=_bulk_norm_key,
                    image_document_id=await self._checked_image(boq_id, data.image_document_id),
                    metadata_=merged_metadata,
                    validation_status="warnings" if _bulk_cost_warned else "pending",
                    sort_order=max_order + offset,
                ),
            )

        # Single flush - the perf win lives here.
        inserted = await self.position_repo.bulk_create(new_positions)

        await _safe_publish(
            "boq.positions.bulk_created",
            {"boq_id": str(boq_id), "count": len(inserted), "position_ids": [str(p.id) for p in inserted]},
            source_module="oe_boq",
            session=self.session,
        )
        await _safe_audit(
            self.session,
            action="bulk_create",
            entity_type="position",
            entity_id=str(boq_id),
            details={"count": len(inserted)},
        )

        logger.info("Bulk-added %d positions to BOQ %s", len(inserted), boq_id)
        return inserted

    async def create_section(self, boq_id: uuid.UUID, data: SectionCreate) -> Position:
        """Create a section header row in a BOQ.

        A section is stored as a Position with unit="section", quantity=0,
        unit_rate=0.  This distinguishes it from regular items. Issue #136:
        a section may nest under another section via ``data.parent_id``,
        bounded by ``MAX_NESTING_DEPTH``.

        Args:
            boq_id: Target BOQ identifier.
            data: Section creation payload (ordinal, description, parent_id).

        Returns:
            The newly created section (Position).

        Raises:
            HTTPException 404 if the target BOQ doesn't exist.
            HTTPException 409 if the BOQ is locked.
            HTTPException 422 if ``parent_id`` is invalid or the placement
                would exceed ``MAX_NESTING_DEPTH`` (Issue #136).
        """
        await self._ensure_not_locked(boq_id)

        # Check ordinal uniqueness within the BOQ
        if await self.position_repo.ordinal_exists(boq_id, data.ordinal):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Section with ordinal '{data.ordinal}' already exists in this BOQ",
            )

        # Issue #136: validate the (optional) parent + enforce the cap.
        parent_id = getattr(data, "parent_id", None)
        await self._validate_parent_id(
            boq_id=boq_id,
            position_id=None,
            new_parent_id=parent_id,
        )
        await self._validate_nesting_depth(new_parent_id=parent_id)

        max_order = await self.position_repo.get_max_sort_order(boq_id)

        section = Position(
            boq_id=boq_id,
            parent_id=parent_id,
            ordinal=data.ordinal,
            description=data.description,
            unit="section",
            quantity="0",
            unit_rate="0",
            total="0",
            classification={},
            source="manual",
            confidence=None,
            cad_element_ids=[],
            metadata_=data.metadata,
            sort_order=max_order + 1,
        )
        section = await self.position_repo.create(section)

        await _safe_publish(
            "boq.section.created",
            {
                "section_id": str(section.id),
                "boq_id": str(boq_id),
                "ordinal": data.ordinal,
            },
            source_module="oe_boq",
            session=self.session,
        )

        logger.info("Section created: %s in BOQ %s", data.ordinal, boq_id)
        return section

    # ── Quantity factor ───────────────────────────────────────────────────

    async def _effective_quantity_factor(
        self, boq_id: uuid.UUID, parent_id: uuid.UUID | None, own_factor: Any
    ) -> Decimal:
        """Effective factor of a line: own > nearest section > bill default > 1."""
        if parse_factor(own_factor) is not None:
            return resolve_factor(own_factor)[0]
        by_id = {p.id: p for p in await self.position_repo.list_all_for_boq(boq_id)}
        boq = await self.boq_repo.get_by_id(boq_id)
        meta = boq.metadata_ if boq is not None and isinstance(boq.metadata_, dict) else {}
        chain = section_chain(SimpleNamespace(parent_id=parent_id), by_id)
        return resolve_factor(None, chain, meta.get(BOQ_FACTOR_KEY))[0]

    async def _apply_quantity_factor_fields(self, position: Position, fields: dict[str, Any]) -> bool:
        """Turn net quantity / factor edits into the priced ``quantity`` in ``fields``.

        A direct ``quantity`` write leaves factor mode, unless it carries a
        takeoff link source and the line is in factor mode: a linked
        measurement is a net quantity. Returns True when only the factor
        changed, so the write is not treated as a manual quantity override.
        """
        if _is_section(position):
            if "quantity_factor" in fields:
                fields["quantity_factor"] = _factor_str(fields["quantity_factor"])
            return True
        meta = fields.get("metadata") if isinstance(fields.get("metadata"), dict) else {}
        from_link = any(k in meta for k in ("bim_qty_source", "pdf_measurement_source", "dwg_annotation_source"))
        if "quantity" in fields and "net_quantity" not in fields:
            if position.net_quantity is not None and from_link:
                fields["net_quantity"] = fields.pop("quantity")
            elif "quantity_factor" not in fields:
                fields["net_quantity"] = None
                return False
        if "quantity_factor" in fields:
            fields["quantity_factor"] = _factor_str(fields["quantity_factor"])
        if "quantity_factor_note" in fields:
            fields["quantity_factor_note"] = fields["quantity_factor_note"] or None
        if "net_quantity" not in fields and "quantity_factor" not in fields:
            return False
        factor_only = "net_quantity" not in fields and "quantity" not in fields
        net = fields.get("net_quantity", position.net_quantity)
        if net is None and "quantity_factor" in fields and fields["quantity_factor"] is not None:
            net = fields.get("quantity", position.quantity)
        if net is None:
            return False
        fields["net_quantity"] = _quantize_money_str(net)
        factor = await self._effective_quantity_factor(
            position.boq_id,
            fields.get("parent_id", position.parent_id),
            fields.get("quantity_factor", position.quantity_factor),
        )
        fields["quantity"] = priced_quantity(fields["net_quantity"], factor)
        return factor_only

    async def recompute_factored_quantities(self, boq_id: uuid.UUID) -> int:
        """Re-price every factor-mode line of a bill after a section or bill default changed.

        Returns:
            Number of lines whose quantity changed.
        """
        positions = await self.position_repo.list_all_for_boq(boq_id)
        # Locked and reloaded in place: a net quantity being saved right now counts.
        await self.position_repo.list_by_ids([p.id for p in positions if p.net_quantity is not None], lock=True)
        by_id = {p.id: p for p in positions}
        boq = await self.boq_repo.get_by_id(boq_id)
        meta = boq.metadata_ if boq is not None and isinstance(boq.metadata_, dict) else {}
        rows: list[dict[str, object]] = []
        for p in positions:
            if p.net_quantity is None or _is_section(p):
                continue
            factor, _src = resolve_factor(p.quantity_factor, section_chain(p, by_id), meta.get(BOQ_FACTOR_KEY))
            qty = priced_quantity(p.net_quantity, factor)
            if _to_decimal(qty) != _to_decimal(p.quantity):
                rows.append(
                    {
                        "id": p.id,
                        "quantity": qty,
                        "total": _compute_total(qty, p.unit_rate),
                        "version": int(p.version or 0) + 1,
                    }
                )
        await self.position_repo.update_many(rows)
        return len(rows)

    async def set_boq_quantity_factor(self, boq_id: uuid.UUID, factor: Decimal | None) -> int:
        """Set or clear the bill's default quantity factor and re-price factor-mode lines."""
        await self._ensure_boq_writable(boq_id)
        await self._lock_fan_out(boq_id)
        boq = await self.boq_repo.get_by_id(boq_id)
        if boq is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="BOQ not found")
        meta = dict(boq.metadata_) if isinstance(boq.metadata_, dict) else {}
        if factor is None:
            meta.pop(BOQ_FACTOR_KEY, None)
        else:
            meta[BOQ_FACTOR_KEY] = _factor_str(factor)
        await self.boq_repo.update_fields(boq_id, metadata_=meta)
        return await self.recompute_factored_quantities(boq_id)

    async def _lock_fan_out(self, boq_id: uuid.UUID) -> None:
        project_id = await self.position_repo.project_id_for_boq(boq_id)
        if project_id is not None:
            await self.position_repo.lock_fan_out(project_id)

    async def _save_fans_out(self, position: Position, data: PositionUpdate) -> bool:
        """Whether saving ``data`` can rewrite other lines than ``position``."""
        sent = data.model_fields_set
        if position.link_group_id is not None:
            return True
        if isinstance(data.metadata, dict) and isinstance(data.metadata.get("resources"), list):
            return True
        if "quantity_factor" in sent and _is_section(position):
            return True
        # A line inside a master section reaches its copies in the instances.
        edits_definition = "metadata" in sent or "long_text" in sent or bool(sent & set(_LINK_DEFINITION_FIELDS))
        return (
            position.parent_id is not None and edits_definition and await self.position_repo.has_master(position.boq_id)
        )

    async def update_position(
        self,
        position_id: uuid.UUID,
        data: PositionUpdate,
        *,
        actor_id: uuid.UUID | None = None,
    ) -> Position:
        """Update a position and recalculate total if quantity or unit_rate changed.

        Args:
            position_id: Target position identifier.
            data: Partial update payload.  May include ``version`` for
                optimistic-concurrency control (BUG-CONCURRENCY01).
            actor_id: Optional caller user-id to attribute the audit-log
                entry to.  When ``None`` the service falls back to the
                system zero-UUID; routers should always pass it explicitly
                so ``BOQActivityLog.user_id`` resolves to a real user
                (PG/SQLite both enforce the FK).

        Returns:
            Updated position.

        Raises:
            HTTPException 404 if position not found.
            HTTPException 409 if the owning BOQ is locked, the ordinal
                collides, OR the supplied ``version`` does not match the
                row's current value (lost-update protection).
        """
        position = await self.position_repo.get_by_id(position_id)
        if position is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=translate("errors.position_not_found", locale=get_locale()),
            )
        # Everything below derives from the row, so it is locked first: a save
        # that arrives meanwhile waits here and is compared with what this one stored.
        if await self._save_fans_out(position, data):
            await self._lock_fan_out(position.boq_id)
        await lock_current_row(self.session, position)
        await self._ensure_boq_writable(position.boq_id)
        # BUG-CONCURRENCY01: refuse an edit made on an older version of the line.
        current_version = int(position.version or 0)
        if data.version is not None and data.version != current_version:
            check_version(current_version, data.version, build_position_response(position).model_dump(mode="json"))

        # ── Issue #127: capture pre-update link state ────────────────────
        # Needed AFTER the write to decide master-propagation vs
        # instance-unlink. A snapshot of which definition fields the
        # client touched drives both branches.
        _link_role_before = getattr(position, "link_role", None)
        _link_group_before = getattr(position, "link_group_id", None)
        _ref_code_before = getattr(position, "reference_code", None)
        # Issue #593: a peer sends the other lines what the write changed, so
        # the definition before the write is kept as plain values.
        _peer_before: dict[str, Any] | None = None
        if _link_role_before == PEER and _link_group_before is not None:
            _peer_before = {f: copy.deepcopy(getattr(position, f, None)) for f in PEER_FIELDS}
            _peer_before["metadata_"] = copy.deepcopy(
                position.metadata_ if isinstance(position.metadata_, dict) else {}
            )

        fields = data.model_dump(exclude_unset=True)

        # ``link_mode`` is a create-time decision only - never persisted on
        # update (PositionUpdate documents it as ignored). Drop it before it
        # reaches the column writer.
        fields.pop("link_mode", None)
        factor_only = await self._apply_quantity_factor_fields(position, fields)
        if "image_document_id" in fields:
            fields["image_document_id"] = await self._checked_image(position.boq_id, fields["image_document_id"])
        # Langtext lives in ``metadata.gaeb_long_text`` (GAEB export, bid portal
        # read it there); the top-level field saves it without a metadata echo.
        if "long_text" in fields:
            long_text = (fields.pop("long_text") or "").replace("\r\n", "\n").strip()
            sent_meta = fields.get("metadata")
            stored_meta = position.metadata_ if isinstance(position.metadata_, dict) else {}
            merged_meta = dict(sent_meta if isinstance(sent_meta, dict) else stored_meta)
            if long_text:
                merged_meta["gaeb_long_text"] = long_text
            else:
                merged_meta.pop("gaeb_long_text", None)
            if merged_meta != stored_meta or isinstance(sent_meta, dict):
                fields["metadata"] = merged_meta
        # Which DEFINITION fields did the client explicitly set? (used for
        # propagate-from-master / unlink-instance). Snapshot the *requested*
        # keys now, before the metadata/cost-item merge logic mutates
        # ``fields`` and adds derived keys (total/version/validation_status).
        _requested_def_fields: set[str] = {k for k in fields if k in _LINK_UNLINK_TRIGGER_FIELDS}
        if "metadata" in fields:
            _requested_def_fields.add("metadata_")

        # ── Issue #133: which resources did the CLIENT send? ─────────────
        # Snapshot them now, as sent, before the code below derives metadata
        # of its own: OC-21 rescales every resource rate when only unit_rate
        # is patched, and the duplicate, link-strip and cost-item steps write
        # metadata the client never touched. None of that is a person editing
        # a master resource definition, so none of it may fan out to the other
        # positions sharing a code. ``None`` means the request carried no
        # resource list, and then nothing propagates.
        _res_requested: list[dict[str, Any]] | None = None
        _req_meta = fields.get("metadata")
        if isinstance(_req_meta, dict) and isinstance(_req_meta.get("resources"), list):
            _res_requested = [dict(r) if isinstance(r, dict) else {} for r in _req_meta["resources"]]

        # ── Issue #79: cost_item_id linkage ─────────────────────────────
        # The client doesn't see ``metadata.cost_item_id`` directly - they
        # send a top-level ``cost_item_id`` field.  Pop it out, validate
        # the target exists, then merge into ``metadata`` so the existing
        # JSON-column write path persists it without a schema migration.
        client_cost_item_id = fields.pop("cost_item_id", None)
        if client_cost_item_id is not None:
            try:
                cost_repo = CostItemRepository(self.session)
                cost_item = await cost_repo.get_by_id(client_cost_item_id)
            except HTTPException:
                raise
            except Exception as exc:  # noqa: BLE001 - surface any DB failure as 422
                logger.exception(
                    "update_position cost_item lookup failed for %s",
                    client_cost_item_id,
                )
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=(f"cost_item_id does not reference an active CostItem ({type(exc).__name__})"),
                ) from exc
            if cost_item is None or not getattr(cost_item, "is_active", False):
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="cost_item_id does not reference an active CostItem",
                )
            # Merge into the metadata field that the rest of the function
            # already knows how to persist.  Preserve any other keys the
            # caller patched (or, when they didn't touch metadata, the
            # existing stored values).
            base_meta: dict[str, Any]
            if "metadata" in fields and isinstance(fields["metadata"], dict):
                base_meta = dict(fields["metadata"])
            else:
                existing_meta = position.metadata_ if isinstance(position.metadata_, dict) else {}
                base_meta = dict(existing_meta)
            base_meta["cost_item_id"] = str(client_cost_item_id)
            # BUG-B-013: stamp unit/currency provenance + flag mismatch.
            # ``data.unit`` (if the same patch changes the unit) takes
            # precedence over the stored unit.
            _new_unit = fields.get("unit", position.unit)
            if (
                _stamp_cost_item_compat(
                    base_meta,
                    cost_item=cost_item,
                    position_unit=_new_unit,
                    project_currency=await self._resolve_project_currency(position.boq_id),
                )
                and "validation_status" not in fields
            ):
                fields["validation_status"] = "warnings"
            fields["metadata"] = base_meta

        # Linking a line to a cost item, or to another one, carries that
        # item's price-list block and drops the one the previous item left.
        if isinstance(fields.get("metadata"), dict):
            _new_link = linked_cost_item_id(fields["metadata"])
            _old_link = linked_cost_item_id(position.metadata_ if isinstance(position.metadata_, dict) else None)
            if _new_link is not None and (_new_link != _old_link or PRICE_LIST_KEY not in fields["metadata"]):
                fields["metadata"] = dict(fields["metadata"])
                await carry_from_link(
                    self.session,
                    fields["metadata"],
                    cost_item=cost_item if client_cost_item_id is not None else None,
                    replace=_new_link != _old_link,
                )

        # The client's ``version`` was checked above and never reaches the SQL
        # UPDATE; the row's own counter is bumped below.
        fields.pop("version", None)

        # ── BUG-AUDIT01: snapshot before-state for the audit-log diff ──
        # Capture *before* mutation so the audit row carries old/new pairs
        # for every column the patch touches.  We only snapshot fields the
        # client actually set, mirroring ``exclude_unset`` above.
        _audit_before: dict[str, Any] = {}
        for key in fields:
            attr = "metadata_" if key == "metadata" else key
            try:
                _audit_before[key] = getattr(position, attr)
            except AttributeError:
                _audit_before[key] = None

        # ── Issue #133: snapshot resources BEFORE the write so a master
        # resource definition edit can be diffed + propagated afterwards.
        # Always from the stored row, whatever the request carries: the diff
        # below compares what was stored with what the client sent.
        _res_before: list[dict[str, Any]] | None = None
        _existing_meta = position.metadata_ if isinstance(position.metadata_, dict) else {}
        _rb = _existing_meta.get("resources")
        if isinstance(_rb, list):
            _res_before = [dict(r) if isinstance(r, dict) else {} for r in _rb]

        # If ordinal is being changed, check uniqueness within the BOQ
        if "ordinal" in fields and fields["ordinal"] != position.ordinal:
            if await self.position_repo.ordinal_exists(position.boq_id, fields["ordinal"], exclude_id=position_id):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Position with ordinal '{fields['ordinal']}' already exists in this BOQ",
                )

        # If parent_id is being changed, validate it doesn't create a cycle
        # or cross BOQ boundaries. Skip the walk when the value is unchanged
        # so untouched edits don't pay the descendant-traversal cost.
        if "parent_id" in fields and fields["parent_id"] != position.parent_id:
            await self._validate_parent_id(
                boq_id=position.boq_id,
                position_id=position_id,
                new_parent_id=fields["parent_id"],
            )
            # Issue #136: re-parenting must keep the WHOLE moved subtree
            # within the configurable depth cap, not just its root.
            await self._validate_nesting_depth(
                new_parent_id=fields["parent_id"],
                moving_subtree_root=position_id,
            )

        # Convert float values to strings for storage and quantise to 4dp
        # so storage drift cannot accumulate (BUG-MATH01).
        if "quantity" in fields:
            fields["quantity"] = _quantize_money_str(fields["quantity"])
        if "unit_rate" in fields:
            fields["unit_rate"] = _quantize_money_str(fields["unit_rate"])
        if "confidence" in fields:
            val = fields["confidence"]
            fields["confidence"] = str(val) if val is not None else None
        if "risk_dispersion" in fields:
            val = fields["risk_dispersion"]
            fields["risk_dispersion"] = str(val) if val is not None else None

        # Map 'metadata' key to the model's 'metadata_' column
        if "metadata" in fields:
            fields["metadata_"] = fields.pop("metadata")
            # A client replacing the blob does not get to drop the line's
            # estimate-branch identity, which it never sees.
            _stored = position.metadata_ if isinstance(position.metadata_, dict) else {}
            if isinstance(fields["metadata_"], dict) and "branch_lineage" in _stored:
                fields["metadata_"] = {**fields["metadata_"], "branch_lineage": _stored["branch_lineage"]}

        # ── Unit provenance dies with the value it described ──────────────
        # A GAEB import records the source file's own <QU> in
        # ``metadata['gaeb_unit_original']``, writing the empty string when the
        # file stated no unit (an X84 item cannot carry one). The importer then
        # guesses a unit so the row can be stored, and the empty key is what
        # marks that stored unit as ours rather than the file's.
        #
        # The key is therefore making two claims at once: what the source said,
        # and whether the current value is still our guess. They agree at import
        # and come apart the moment a person edits the row. An estimator who
        # corrects an invented "lsum" to "m3" has stated a unit; leaving the key
        # empty would keep asserting nobody did, and every reader of the claim -
        # the GAEB export among them - would go on discarding a value a human
        # deliberately supplied, on exactly the rows somebody cared enough to
        # fix. So a real change to the unit retires the claim.
        #
        # The claim is dropped rather than rewritten. It says this unit came
        # from our fallback because the file could not state one, and once a
        # person types "m3" that is not superseded, it is false. Storing the new
        # unit under the same key would keep a slot alive that reads as
        # provenance and no longer is, for the next person to interpret or write
        # into. Absence is the honest form of "we have no claim about where this
        # value came from", and every reader already handles it: an absent key
        # means the row is not one we guessed for, which is exactly true.
        #
        # Only a change counts. Re-submitting the identical unit is not a person
        # stating anything - it is a form round-tripping, a bulk update touching
        # every row, an import re-running - and if those cleared the claim the
        # provenance would evaporate on any workflow that rewrites rows
        # wholesale, invisibly.
        if "unit" in fields:
            _new_unit = str(fields["unit"] or "").strip()
            _old_unit = str(position.unit or "").strip()
            if _new_unit and _new_unit.casefold() != _old_unit.casefold():
                _meta_now = fields.get("metadata_")
                if not isinstance(_meta_now, dict):
                    _stored_meta = position.metadata_ if isinstance(position.metadata_, dict) else {}
                    _meta_now = dict(_stored_meta)
                if "gaeb_unit_original" in _meta_now:
                    _meta_now.pop("gaeb_unit_original", None)
                    fields["metadata_"] = _meta_now

        # If metadata contains resources, derive unit_rate from resource totals.
        #
        # IMPORTANT: only re-derive when this update was *triggered by* a change
        # to quantity or to the resources themselves. Otherwise - for example
        # when the user edits an unrelated custom column and the frontend
        # echoes back the existing metadata - we'd silently rewrite unit_rate
        # and total even though nothing meaningful changed.
        meta = fields.get("metadata_", None)
        if meta is None and "metadata" in fields:
            meta = fields.get("metadata")
        new_quantity = fields.get("quantity", position.quantity)
        new_unit_rate = fields.get("unit_rate", position.unit_rate)

        # Resource model: each resource entry is a PER-UNIT norm
        # (quantity per 1 unit of position) - same convention as
        # mainstream estimating and 5D takeoff tools. Therefore:
        #   unit_rate (of position) = Σ(r.quantity × r.unit_rate)   [no division by qty]
        #   total    (of position) = position.quantity × unit_rate
        #
        # That means a pure position-quantity edit must leave unit_rate
        # AND the per-unit resource norms untouched; only the total
        # scales. unit_rate is re-derived from resources only when the
        # resources list itself changed AND the new list actually prices the
        # line (``_has_contributing_resources`` - at least one non-zero
        # quantity). Adding a blank / zero-quantity resource row therefore
        # does NOT overwrite a manual unit_rate with a 0 sum: such a line is
        # treated as resource-less and stays directly price-editable, exactly
        # like the frontend editable predicate.
        triggered_by_qty = "quantity" in fields and not factor_only
        triggered_by_resources = False
        if meta and isinstance(meta, dict) and isinstance(meta.get("resources"), list):
            existing_meta = position.metadata_ if isinstance(position.metadata_, dict) else {}
            existing_resources = existing_meta.get("resources") if isinstance(existing_meta, dict) else None
            if existing_resources != meta["resources"]:
                triggered_by_resources = True

        # ── Resource quantity basis (issue #555) ──────────────────────────
        # Rows entered as totals for the whole position keep those totals as
        # entered and store norms derived from them (see ``resource_basis``),
        # so every reader of the norms stays right. A quantity edit on such a
        # position re-derives the norms and the unit rate, it does not scale
        # the resources; a switch of basis converts the rows once.
        _stored_meta_basis = position.metadata_ if isinstance(position.metadata_, dict) else {}
        _basis = resource_basis(meta if isinstance(meta, dict) else _stored_meta_basis)
        _basis_switched = isinstance(meta, dict) and _basis != resource_basis(_stored_meta_basis)
        if _basis == PER_POSITION and triggered_by_qty and not isinstance(meta, dict):
            _stored_rows = _stored_meta_basis.get("resources")
            if isinstance(_stored_rows, list) and _has_contributing_resources(_stored_rows):
                meta = {
                    **_stored_meta_basis,
                    "resources": [dict(r) if isinstance(r, dict) else r for r in _stored_rows],
                }
                fields["metadata_"] = meta
        # Issue #593: a peer shares its norms with the group, so a new quantity
        # rescales its whole-line resource quantities and keeps the group's
        # price, unless the same request changed the resources themselves.
        _peer_keep_rate = False
        if (
            _peer_before is not None
            and _basis == PER_POSITION
            and triggered_by_qty
            and isinstance(meta, dict)
            and isinstance(meta.get("resources"), list)
            and meta["resources"] == _stored_meta_basis.get("resources")
        ):
            meta["resources"] = [
                {k: v for k, v in r.items() if k != ROW_POSITION_QUANTITY_KEY} if isinstance(r, dict) else r
                for r in meta["resources"]
            ]
            _peer_keep_rate = "unit_rate" not in fields
        if (
            isinstance(meta, dict)
            and (_basis == PER_POSITION or _basis_switched)
            and apply_resource_basis(meta, new_quantity)
        ):
            triggered_by_resources = True
        if _basis == PER_POSITION and triggered_by_qty and isinstance(meta, dict):
            triggered_by_resources = True
        # A position priced as a unit price keeps its rate; its parked resource
        # rows are not allowed to re-derive it (see ``pricing_mode``).
        _unit_price_mode = pricing_mode_of(position.metadata_) == MODE_UNIT_PRICE
        if _unit_price_mode:
            triggered_by_resources = False

        # ── FX context (resolved once, reused below for warning detection) ──
        # Resolving the project FX table here lets the resource→unit_rate
        # derivation convert each foreign-currency resource into the project
        # BASE currency BEFORE summing, instead of blending currencies into a
        # single base-denominated figure. Best-effort: a lookup failure
        # returns ("", {}) so the derivation degrades to a raw sum rather
        # than a 500 (mirrors the read/rollup path's tolerance).
        _fx_base_ccy: str | None = None
        _fx_map: dict[str, str] | None = None

        if (
            triggered_by_resources
            and meta
            and isinstance(meta, dict)
            and _has_contributing_resources(meta.get("resources"))
        ):
            resources = meta["resources"]
            # ── Rows that are not per-unit norms must not re-price the line ──
            # The sum below is only a unit rate when every row's quantity is
            # per ONE unit of the position. The AI estimator stores rows whose
            # quantity is ``factor * position_quantity`` (a whole-position
            # total), fallback allowance rows flagged ``estimated`` whose
            # quantity is the position quantity itself, and rows flagged
            # ``factor_estimated`` whose norm is an assumed 1.0. Positions
            # booked before the estimator read the catalogue norm hold the
            # position quantity on every row. All of them price correctly at
            # apply time, because the rate is written from the chosen
            # candidate, and summing them here on an ordinary edit overwrote a
            # correct rate with roughly quantity times the correct value. So
            # when the rows cannot be trusted the stored rate stands, the
            # position is stamped, and a boq_quality warning names the reason
            # for a person to review; nothing is repaired silently.
            _stored_meta_for_check = position.metadata_ if isinstance(position.metadata_, dict) else {}
            _untrusted_reason = untrusted_buildup_reason(
                source=position.source,
                metadata={**_stored_meta_for_check, **meta},
                quantity=new_quantity,
                resources=resources,
            )
            if _untrusted_reason is not None:
                stamp_unit_rate_kept(meta, reason=_untrusted_reason, unit_rate=new_unit_rate)
                if "validation_status" not in fields:
                    fields["validation_status"] = "warnings"
                logger.info(
                    "update_position kept unit_rate %s on %s: resource rows %s",
                    new_unit_rate,
                    position_id,
                    _untrusted_reason,
                )
            else:
                clear_unit_rate_kept(meta)
                _fx_base_ccy, _fx_map = await self._resolve_project_fx(position.boq_id)
                # Sum of per-unit subtotals == position unit_rate (NO division by
                # qty). Each resource is converted from its own ``currency`` to the
                # project base via the FX table before summing - never blend
                # currencies into the stored rate (Issue #88 / #157). Mirrors the
                # read-side ``_resource_total_in_base`` so the persisted value and
                # the FX-aware rollup agree.
                # Rows entered for the whole position divide by the position
                # quantity instead (issue #555, ``_derived_unit_rate_str``).
                new_unit_rate = _derived_unit_rate_str(resources, meta, new_quantity, _fx_map, _fx_base_ccy or "")
                if _peer_keep_rate:
                    # The norms did not change, so the rate is the group's;
                    # re-deriving it through whole-line quantities only adds rounding.
                    new_unit_rate = position.unit_rate
                fields["unit_rate"] = new_unit_rate

        # OC-21: when the user directly patches unit_rate WITHOUT changing
        # the resource list, proportionally scale each resource's unit_rate
        # so the resource breakdown and the position total stay in sync.
        # Without this, the cost breakdown reads stale resource subtotals
        # that diverge from the position's new unit_rate (e.g. +5% on the
        # position but unchanged resource rows).
        if "unit_rate" in fields and not triggered_by_resources and not _unit_price_mode:
            existing_meta = position.metadata_ if isinstance(position.metadata_, dict) else {}
            existing_resources = existing_meta.get("resources")
            if isinstance(existing_resources, list) and _has_contributing_resources(existing_resources):
                old_rate = _to_decimal(position.unit_rate)
                new_rate = _to_decimal(new_unit_rate)
                if old_rate > 0 and new_rate > 0 and old_rate != new_rate:
                    ratio = new_rate / old_rate
                    scaled = []
                    for r in existing_resources:
                        if not isinstance(r, dict):
                            scaled.append(r)
                            continue
                        r_copy = dict(r)
                        r_rate = _to_decimal(r_copy.get("unit_rate"))
                        r_copy["unit_rate"] = str(_quantize_money(r_rate * ratio))
                        r_qty = _to_decimal(r_copy.get("quantity"))
                        r_copy["total"] = str(_quantize_money(r_qty * _to_decimal(r_copy["unit_rate"])))
                        scaled.append(r_copy)
                    if "metadata_" not in fields or not isinstance(fields.get("metadata_"), dict):
                        fields["metadata_"] = dict(existing_meta)
                    fields["metadata_"]["resources"] = scaled
                    _stamp_resource_breakdown(fields["metadata_"])

        # Recalculate total only when something pricing-related actually changed.
        # A pure metadata patch (e.g. setting a custom column value) leaves the
        # existing total intact.
        if "quantity" in fields or "unit_rate" in fields or triggered_by_resources:
            # Probe-A scenario 11: enforce the overflow cap on the
            # post-merge values - covers the partial-update path where
            # the schema validator only saw one side of (quantity,
            # unit_rate). Mirrors ``POSITION_TOTAL_CAP`` from
            # ``boq/schemas.py`` so the message is identical.
            try:
                _q = Decimal(str(new_quantity)) * Decimal(str(new_unit_rate))
            except (InvalidOperation, ValueError):
                _q = None
            if _q is not None and _q > Decimal("1e15"):
                raise ValueError(
                    "Position total exceeds reasonable limit. Check quantity and unit rate.",
                )
            # Pass raw string values straight through - ``_compute_total`` now
            # uses Decimal and handles strings directly, so we avoid the
            # str → float → str roundtrip that was losing precision.
            fields["total"] = _compute_total(new_quantity, new_unit_rate)

        # Manual quantity override: drop BIM/PDF/DWG link artifacts and reset
        # validation. When the user hand-edits the quantity, any previously-
        # linked source is no longer authoritative - unit-column badges
        # disappear and the red validation border clears until re-validation
        # runs.
        #
        # Exception: when the caller (BIM Quantity Picker, PDF takeoff "Use
        # as quantity", or DWG popover "Apply") explicitly includes the
        # relevant ``*_source`` key in the incoming metadata, that key is the
        # authoritative new link and must be preserved through the strip
        # pass. Without this carve-out the picker's own provenance was wiped
        # on the same request that set it.
        if triggered_by_qty:
            existing_meta = position.metadata_ if isinstance(position.metadata_, dict) else {}
            incoming_meta = fields.get("metadata_")
            base_meta = dict(incoming_meta) if isinstance(incoming_meta, dict) else dict(existing_meta)
            stripped = False
            for link_key in (
                "bim_qty_source",
                "pdf_measurement_source",
                "dwg_annotation_source",
            ):
                if isinstance(incoming_meta, dict) and link_key in incoming_meta:
                    continue
                if link_key in base_meta:
                    base_meta.pop(link_key)
                    stripped = True
            if stripped or isinstance(incoming_meta, dict):
                fields["metadata_"] = base_meta
            if "validation_status" not in fields:
                fields["validation_status"] = "pending"

        # ── CWICR variant snapshot ───────────────────────────────────────
        # When the incoming metadata sets ``variant`` or ``variant_default``,
        # stamp ``variant_snapshot`` so the position's unit_rate is frozen
        # against later cost-database changes.  We only mutate metadata when
        # the snapshot is actually missing or stale - the helper is a no-op
        # for plain manual positions.
        #
        # Idempotency: a no-op metadata patch (same variant payload, no
        # snapshot in the incoming dict) must not advance ``captured_at``.
        # We pre-seed the incoming metadata with the existing snapshot so
        # ``_stamp_variant_snapshot`` can short-circuit when nothing changed.
        if "metadata_" in fields and isinstance(fields["metadata_"], dict):
            # Resolve the rate that's about to be persisted; falls back to
            # the new_unit_rate computed above when the patch only touches
            # metadata.
            snapshot_rate = fields.get("unit_rate", new_unit_rate)
            existing_meta = position.metadata_ if isinstance(position.metadata_, dict) else {}
            currency = fields["metadata_"].get("currency") or (
                existing_meta.get("currency") if isinstance(existing_meta, dict) else None
            )
            existing_snapshot = existing_meta.get("variant_snapshot") if isinstance(existing_meta, dict) else None
            if isinstance(existing_snapshot, dict) and "variant_snapshot" not in fields["metadata_"]:
                # Carry the existing snapshot forward so the idempotency
                # check inside ``_stamp_variant_snapshot`` can compare
                # against it.  If the new variant choice still matches,
                # ``captured_at`` stays stable.  If it has changed, the
                # helper overwrites this seed with a fresh entry below.
                fields["metadata_"]["variant_snapshot"] = existing_snapshot
            _stamp_variant_snapshot(
                fields["metadata_"],
                unit_rate=snapshot_rate,
                currency=currency if isinstance(currency, str) else None,
            )
            # Per-resource snapshots - preserve any existing snapshots on
            # incoming resources that didn't include one, so the idempotency
            # check inside ``_stamp_resource_variant_snapshots`` can compare
            # against them. Without this seeding, every metadata patch would
            # bump ``captured_at`` on resources whose pick is unchanged.
            existing_resources = existing_meta.get("resources") if isinstance(existing_meta, dict) else None
            incoming_resources = fields["metadata_"].get("resources")
            if isinstance(existing_resources, list) and isinstance(incoming_resources, list):
                # Match by code+name pair to survive reorder; positional fall-
                # back for anonymous resources. Existing snapshots are seeded
                # only when the incoming entry lacks one.
                lookup: dict[tuple[str, str], dict[str, Any]] = {}
                for er in existing_resources:
                    if isinstance(er, dict) and isinstance(er.get("variant_snapshot"), dict):
                        key = (str(er.get("code", "")), str(er.get("name", "")))
                        lookup[key] = er["variant_snapshot"]
                for idx, ir in enumerate(incoming_resources):
                    if not isinstance(ir, dict) or "variant_snapshot" in ir:
                        continue
                    key = (str(ir.get("code", "")), str(ir.get("name", "")))
                    seeded = lookup.get(key)
                    if seeded is None and idx < len(existing_resources):
                        prev = existing_resources[idx]
                        if isinstance(prev, dict) and isinstance(prev.get("variant_snapshot"), dict):
                            seeded = prev["variant_snapshot"]
                    if seeded is not None:
                        ir["variant_snapshot"] = seeded
            _stamp_resource_variant_snapshots(
                fields["metadata_"],
                position_currency=currency if isinstance(currency, str) else None,
            )
            # Canonical M/L/E rollup: re-stamp ``resource_breakdown`` whenever
            # a metadata patch carries resources, so the grid split columns
            # and the pill read fresh per-type totals/percentages.
            _stamp_resource_breakdown(fields["metadata_"])

        # BUG-B-014: re-evaluate the boq_quality duplicate-content signal
        # whenever the patch touches description / unit / quantity /
        # unit_rate. We compare the post-merge effective values against
        # the other positions in the same BOQ (excluding this row). The
        # warning is non-blocking - it only flags the traffic-light.
        if any(k in fields for k in ("description", "unit", "quantity", "unit_rate")):
            eff_desc = fields.get("description", position.description)
            eff_unit = fields.get("unit", position.unit)
            eff_qty = fields.get("quantity", position.quantity)
            eff_rate = fields.get("unit_rate", position.unit_rate)
            dup_ordinal = await self._find_content_duplicate(
                position.boq_id,
                description=eff_desc,
                unit=eff_unit,
                quantity=eff_qty,
                unit_rate=eff_rate,
                exclude_id=position_id,
            )
            # Resolve the metadata dict that will actually be persisted so
            # the warning isn't lost: prefer an in-flight metadata patch,
            # else carry the existing stored metadata forward.
            if "metadata_" in fields and isinstance(fields["metadata_"], dict):
                _dup_meta = fields["metadata_"]
            else:
                _existing = position.metadata_ if isinstance(position.metadata_, dict) else {}
                _dup_meta = dict(_existing)
            _had_marker = any(
                str(w).startswith(_DUPLICATE_WARNING_PREFIX)
                for w in (
                    _dup_meta.get("boq_quality_warnings")
                    if isinstance(_dup_meta.get("boq_quality_warnings"), list)
                    else []
                )
            )
            if dup_ordinal is not None:
                _apply_duplicate_warning(_dup_meta, dup_ordinal)
                fields["metadata_"] = _dup_meta
                if "validation_status" not in fields:
                    fields["validation_status"] = "warnings"
            elif _had_marker:
                # The edit resolved a former duplicate - clear the stale
                # marker so the traffic-light stops flagging it.
                _remaining = [
                    w
                    for w in _dup_meta.get("boq_quality_warnings", [])
                    if not str(w).startswith(_DUPLICATE_WARNING_PREFIX)
                ]
                if _remaining:
                    _dup_meta["boq_quality_warnings"] = _remaining
                else:
                    _dup_meta.pop("boq_quality_warnings", None)
                fields["metadata_"] = _dup_meta

        # ── Issue #127: instance definition edit → unlink + warn ─────────
        # If THIS position is a linked instance and the caller directly
        # edited a DEFINITION field (description / unit / unit_rate /
        # classification / source / cad_element_ids / metadata sub-
        # structure), it must NOT back-propagate to the master. Instead it
        # diverges: clear its link fields and attach a clear warning
        # (mirrors the customer's "si no quisiera cambiarlo, alertar").
        # A pure quantity / ordinal / sort_order edit NEVER unlinks.
        _did_unlink_instance = False
        _unlink_siblings_remaining = 0
        if _link_role_before == "instance" and _link_group_before is not None:
            _changed_def = False
            for _df in _requested_def_fields:
                if _df == "metadata_":
                    _new_meta = fields.get("metadata_")
                    _old_meta = position.metadata_ if isinstance(position.metadata_, dict) else {}
                    if isinstance(_new_meta, dict) and _new_meta != _old_meta:
                        _changed_def = True
                else:
                    if _df in fields and fields[_df] != getattr(position, _df, None):
                        _changed_def = True
            if _changed_def:
                # Count the OTHER positions still sharing the code so the
                # warning is actionable.
                try:
                    _grp = await self.position_repo.list_link_group(_link_group_before)
                    _unlink_siblings_remaining = max(0, len([p for p in _grp if p.id != position_id]) - 0)
                except Exception:  # noqa: BLE001 - advisory count only
                    _unlink_siblings_remaining = 0
                fields["link_group_id"] = None
                fields["link_role"] = None
                # Keep the code so the position stays referenceable, but it
                # no longer follows the master.
                _warn_meta: dict[str, Any]
                if "metadata_" in fields and isinstance(fields["metadata_"], dict):
                    _warn_meta = fields["metadata_"]
                else:
                    _existing_wm = position.metadata_ if isinstance(position.metadata_, dict) else {}
                    _warn_meta = dict(_existing_wm)
                _code_label = _ref_code_before or "(internal)"
                _msg = (
                    f"Editing this position's definition unlinked it from "
                    f"code '{_code_label}'; {_unlink_siblings_remaining} "
                    f"other position(s) still share '{_code_label}'."
                )
                _w = _warn_meta.get("boq_quality_warnings")
                _wl: list[str] = list(_w) if isinstance(_w, list) else []
                _wl = [x for x in _wl if "unlinked it from code" not in str(x)]
                _wl.append(_msg)
                _warn_meta["boq_quality_warnings"] = _wl
                _warn_meta["link_unlinked_from"] = _code_label
                fields["metadata_"] = _warn_meta
                if "validation_status" not in fields:
                    fields["validation_status"] = "warnings"
                _did_unlink_instance = True

        if fields:
            # BUG-CONCURRENCY01: bump the version counter atomically with the
            # rest of the field set so any concurrent reader observing the
            # post-write state also sees the incremented token.
            fields["version"] = int(position.version or 0) + 1
            # Bug 1 (v2.5.4): wrap the DB write in a defensive try/except so
            # any unexpected SQLAlchemy/IntegrityError surfaces as a 422 with
            # a useful detail instead of a bare 500. Common trigger: undo
            # replay against a position whose parent_id, ordinal, or numeric
            # field is no longer valid relative to current DB state.
            try:
                await self.position_repo.update_fields(position_id, **fields)
                # Flush to DB, then refresh ORM state from DB (avoids MissingGreenlet on lazy load)
                await self.session.flush()
                await self.session.refresh(position)
            except HTTPException:
                raise
            except Exception as exc:  # noqa: BLE001 - surface any DB failure as 422
                logger.exception(
                    "update_position DB write failed for %s; fields=%s",
                    position_id,
                    {k: type(v).__name__ for k, v in fields.items()},
                )
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=(
                        "Position update could not be applied. The row may have "
                        "been deleted or modified concurrently - reload and retry. "
                        f"({type(exc).__name__})"
                    ),
                ) from exc

        # ── Issue #127: master definition edit → propagate to instances ──
        # If THIS position is a master and a DEFINITION field actually
        # changed, propagate ONLY those definition fields to every linked
        # instance in the group across the WHOLE project, in this same
        # transaction. NEVER propagate quantity / ordinal / sort_order /
        # link fields - those stay per-instance (the architecture guide: quantities
        # never propagate). Each affected position + its BOQ totals are
        # recomputed, the position-changed event fires per instance, and
        # ONE audit entry records the fan-out.
        #
        # A line in a LOCKED bill is never rewritten here or in the two passes
        # below: an approved bill keeps its figures until someone unlocks or
        # revises it. The edit itself goes through (its own bill passed the lock
        # guard); the skipped lines are collected and reported on the response.
        _propagated_count = 0
        _locked_skips = _LockedSkips()
        _editor_boq_id = position.boq_id
        if _link_role_before == "master" and _link_group_before is not None and not _did_unlink_instance and fields:
            # Resolve the definition fields whose persisted value changed.
            _changed_def_payload: dict[str, Any] = {}
            for _df in _LINK_DEFINITION_FIELDS:
                if _df not in _requested_def_fields:
                    continue
                _new = getattr(position, _df, None)
                _changed_def_payload[_df] = _new
            # Metadata sub-structure (resources / assembly) propagates too.
            _propagate_meta = "metadata_" in _requested_def_fields and isinstance(position.metadata_, dict)
            if _changed_def_payload or _propagate_meta:
                try:
                    # ``repo.update_fields`` only touches the row it writes, so
                    # the master ``position`` and the rest of ``group`` stay
                    # loaded. Snapshot the master's metadata once here and each
                    # instance's fields at the top of its iteration so the loop
                    # works from plain values: an ORM read that has to go back to
                    # the database raises MissingGreenlet on the async session.
                    _master_meta_snapshot = position.metadata_ if isinstance(position.metadata_, dict) else {}
                    group = await self.position_repo.list_link_group(_link_group_before, lock_except=position_id)
                    # Snapshot EVERY group member into plain values BEFORE
                    # the first per-instance write, so the loop reads a
                    # consistent view of the group rather than re-reading a row
                    # mid-propagation, where a reload raises MissingGreenlet.
                    # The original per-iteration snapshot only happened to be
                    # safe when the group had one propagation target; #132
                    # subtree groups have several.
                    _grp_snap: list[dict[str, Any]] = [
                        {
                            "id": g.id,
                            "role": g.link_role,
                            "boq_id": g.boq_id,
                            "ordinal": g.ordinal,
                            "quantity": g.quantity,
                            "unit_rate": g.unit_rate,
                            "version": int(g.version or 0),
                            "meta": (dict(g.metadata_) if isinstance(g.metadata_, dict) else {}),
                        }
                        for g in group
                    ]
                    # Issue #132: groups created with the per-node
                    # correspondence key (``_link_src``) propagate a ROOT
                    # edit ONLY to instance ROOTS (those whose ``_link_src``
                    # points back at this master root) - never blanket-
                    # overwriting instance CHILDREN with the root's
                    # definition. Legacy groups predating #132 carry no
                    # ``_link_src`` anywhere; they keep the original
                    # group-flat behaviour so existing links never regress.
                    _group_has_src = any("_link_src" in s["meta"] for s in _grp_snap)
                    # The editor's own bill passed the lock guard; ask about the others.
                    _grp_locked = await self._locked_bills_among(
                        {s["boq_id"] for s in _grp_snap if s["boq_id"] != _editor_boq_id}
                    )
                    affected_boqs: set[uuid.UUID] = set()
                    for _snap in _grp_snap:
                        _inst_id = _snap["id"]
                        _inst_role = _snap["role"]
                        _inst_boq_id = _snap["boq_id"]
                        _inst_ordinal = _snap["ordinal"]
                        _inst_quantity = _snap["quantity"]
                        _inst_unit_rate = _snap["unit_rate"]
                        _inst_version = _snap["version"]
                        _inst_meta = _snap["meta"]
                        if _inst_id == position_id:
                            continue
                        if _inst_role != "instance":
                            continue
                        # Correspondence guard (Issue #132): on #132-era
                        # groups a ROOT edit only reaches the instance
                        # ROOTS that mirror THIS master root. Instance
                        # children (``_link_src`` = their own master child)
                        # are handled by the master-child pass below.
                        if _group_has_src and str(_inst_meta.get("_link_src")) != str(position_id):
                            continue
                        if _inst_boq_id in _grp_locked:
                            _locked_skips.add(_inst_id, _inst_boq_id, _grp_locked[_inst_boq_id])
                            continue
                        inst_fields: dict[str, Any] = {}
                        for k, v in _changed_def_payload.items():
                            if k == "classification":
                                inst_fields[k] = dict(v) if isinstance(v, dict) else v
                            elif k == "cad_element_ids":
                                inst_fields[k] = list(v) if isinstance(v, list) else v
                            else:
                                inst_fields[k] = v
                        if _propagate_meta:
                            # Carry the master's reusable sub-structure but
                            # preserve each instance's own per-instance
                            # quantity-bound markers (BIM/PDF/DWG sources).
                            inst_meta = _copy_definition_metadata(_master_meta_snapshot)
                            for _k in _LINK_INSTANCE_ONLY_META_KEYS:
                                if _k in _inst_meta:
                                    inst_meta[_k] = _inst_meta[_k]
                            inst_fields["metadata_"] = inst_meta
                        # Recompute the instance total against ITS OWN
                        # quantity and the (possibly new) unit_rate.
                        _eff_rate = inst_fields.get("unit_rate", _inst_unit_rate)
                        inst_fields["total"] = _compute_total(_inst_quantity, _eff_rate)
                        inst_fields["version"] = _inst_version + 1
                        await self.position_repo.update_fields(_inst_id, **inst_fields)
                        affected_boqs.add(_inst_boq_id)
                        _propagated_count += 1
                        await _safe_publish(
                            "boq.position.updated",
                            {
                                "position_id": str(_inst_id),
                                "boq_id": str(_inst_boq_id),
                                "ordinal": _inst_ordinal,
                                "changes": {"propagated_from": str(position_id)},
                                "kind": "linked_master_propagation",
                            },
                            source_module="oe_boq",
                            session=self.session,
                        )
                    await self.session.flush()
                    # The per-instance update_fields() calls wrote through other
                    # rows, not this one; re-hydrate the master so the
                    # activity-log here and the audit-diff / event / response
                    # reads below see the database values, including any column
                    # the propagation recomputed, without a lazy-load that would
                    # raise MissingGreenlet.
                    if _propagated_count:
                        await self.session.refresh(position)
                    if _propagated_count and actor_id is not None:
                        try:
                            _proj_id: uuid.UUID | None = None
                            try:
                                # The project id only: ``get_boq`` would load
                                # every position and markup of the bill.
                                _proj_id = await self.position_repo.project_id_for_boq(position.boq_id)
                            except Exception:  # noqa: BLE001
                                _proj_id = None
                            await self.log_activity(
                                user_id=actor_id,
                                action="position.linked_propagation",
                                target_type="position",
                                description=(
                                    f"Propagated master definition of "
                                    f"'{_ref_code_before}' to "
                                    f"{_propagated_count} linked instance(s)"
                                ),
                                project_id=_proj_id,
                                boq_id=position.boq_id,
                                target_id=position.id,
                                changes={
                                    "fields": sorted(_changed_def_payload),
                                    "metadata_propagated": _propagate_meta,
                                    "instance_count": _propagated_count,
                                },
                                metadata_={
                                    "reference_code": _ref_code_before,
                                    "link_group_id": str(_link_group_before),
                                },
                            )
                        except Exception:  # noqa: BLE001 - best-effort
                            logger.debug(
                                "Activity-log for linked propagation failed",
                                exc_info=True,
                            )
                except Exception:  # noqa: BLE001 - never break the master PATCH
                    logger.exception(
                        "Linked-position propagation failed for master %s (group=%s)",
                        position_id,
                        _link_group_before,
                    )

        # ── Issue #132: master CHILD edit → propagate to instance children ─
        # The block above only fires when the edited row is the master
        # ROOT (``link_role='master'``). A master's CHILDREN carry no
        # link_role (they are originals, not instances), so editing one
        # used to propagate to nothing - the customer's "reuse a whole
        # partida, fix a sub-line on the master, instances stay stale"
        # bug. Here: if the edited row is a non-link node whose subtree
        # ROOT is a master, fan the changed DEFINITION fields out to the
        # instance nodes that were cloned from THIS exact node
        # (``metadata._link_src == position_id``). Quantities / ordinals
        # never propagate (the architecture guide). Instance-side direct edits still
        # diverge+unlink via the block far above - unchanged.
        if _link_role_before is None and not _did_unlink_instance and fields and _requested_def_fields:
            try:
                # Snapshot the edited node's post-write definition BEFORE any
                # per-instance update_fields(), so the propagation below works
                # from the value that was actually saved rather than reloading it
                # and raising MissingGreenlet.
                _mc_changed: dict[str, Any] = {}
                for _df in _LINK_DEFINITION_FIELDS:
                    if _df in _requested_def_fields:
                        _mc_changed[_df] = getattr(position, _df, None)
                _mc_prop_meta = "metadata_" in _requested_def_fields and isinstance(position.metadata_, dict)
                _mc_meta_snapshot = position.metadata_ if isinstance(position.metadata_, dict) else {}
                if _mc_changed or _mc_prop_meta:
                    # Walk parent chain to the subtree root (depth-capped -
                    # a cycle would otherwise loop forever).
                    _walk_id = getattr(position, "parent_id", None)
                    _root_node: Position | None = None
                    _hops = 0
                    while _walk_id is not None and _hops < 256:
                        _node = await self.position_repo.get_by_id(_walk_id)
                        if _node is None:
                            break
                        _root_node = _node
                        _walk_id = getattr(_node, "parent_id", None)
                        _hops += 1
                    if (
                        _root_node is not None
                        and _root_node.link_role == "master"
                        and _root_node.link_group_id is not None
                        and _root_node.id != position_id
                    ):
                        # Snapshot the master root's link identity NOW so the
                        # activity-log below records the group it belonged to at
                        # the start of the propagation and never reloads it
                        # afterwards (MissingGreenlet on the async session).
                        _mc_root_group_id = _root_node.link_group_id
                        _mc_root_code = _root_node.reference_code
                        _mc_group = await self.position_repo.list_link_group(_mc_root_group_id, lock_except=position_id)
                        # Pre-snapshot the whole group before any write so a
                        # later iteration reads plain values rather than a row
                        # the loop has written through, where a reload raises
                        # MissingGreenlet.
                        _mc_snap: list[dict[str, Any]] = [
                            {
                                "id": _c.id,
                                "role": _c.link_role,
                                "boq_id": _c.boq_id,
                                "ordinal": _c.ordinal,
                                "quantity": _c.quantity,
                                "unit_rate": _c.unit_rate,
                                "version": int(_c.version or 0),
                                "meta": (dict(_c.metadata_) if isinstance(_c.metadata_, dict) else {}),
                            }
                            for _c in _mc_group
                        ]
                        _mc_locked = await self._locked_bills_among(
                            {s["boq_id"] for s in _mc_snap if s["boq_id"] != _editor_boq_id}
                        )
                        _mc_affected: set[uuid.UUID] = set()
                        for _cs in _mc_snap:
                            _ci_id = _cs["id"]
                            _ci_role = _cs["role"]
                            _ci_boq_id = _cs["boq_id"]
                            _ci_ordinal = _cs["ordinal"]
                            _ci_quantity = _cs["quantity"]
                            _ci_unit_rate = _cs["unit_rate"]
                            _ci_version = _cs["version"]
                            _ci_meta = _cs["meta"]
                            if _ci_id == position_id:
                                continue
                            if _ci_role != "instance":
                                continue
                            # Per-node correspondence: only the instance
                            # children cloned from THIS master child.
                            if str(_ci_meta.get("_link_src")) != str(position_id):
                                continue
                            if _ci_boq_id in _mc_locked:
                                _locked_skips.add(_ci_id, _ci_boq_id, _mc_locked[_ci_boq_id])
                                continue
                            _ci_fields: dict[str, Any] = {}
                            for k, v in _mc_changed.items():
                                if k == "classification":
                                    _ci_fields[k] = dict(v) if isinstance(v, dict) else v
                                elif k == "cad_element_ids":
                                    _ci_fields[k] = list(v) if isinstance(v, list) else v
                                else:
                                    _ci_fields[k] = v
                            if _mc_prop_meta:
                                _ci_new_meta = _copy_definition_metadata(_mc_meta_snapshot)
                                # Preserve the instance child's own
                                # per-instance keys - crucially ``_link_src``
                                # so the correspondence survives the copy.
                                for _k in _LINK_INSTANCE_ONLY_META_KEYS:
                                    if _k in _ci_meta:
                                        _ci_new_meta[_k] = _ci_meta[_k]
                                _ci_fields["metadata_"] = _ci_new_meta
                            _ci_rate = _ci_fields.get("unit_rate", _ci_unit_rate)
                            _ci_fields["total"] = _compute_total(_ci_quantity, _ci_rate)
                            _ci_fields["version"] = _ci_version + 1
                            await self.position_repo.update_fields(_ci_id, **_ci_fields)
                            _mc_affected.add(_ci_boq_id)
                            _propagated_count += 1
                            await _safe_publish(
                                "boq.position.updated",
                                {
                                    "position_id": str(_ci_id),
                                    "boq_id": str(_ci_boq_id),
                                    "ordinal": _ci_ordinal,
                                    "changes": {"propagated_from": str(position_id)},
                                    "kind": "linked_master_child_propagation",
                                },
                                source_module="oe_boq",
                                session=self.session,
                            )
                        await self.session.flush()
                        if _mc_affected:
                            await self.session.refresh(position)
                        if _mc_affected and actor_id is not None:
                            try:
                                _mc_proj: uuid.UUID | None = None
                                try:
                                    _mc_proj = await self.position_repo.project_id_for_boq(position.boq_id)
                                except Exception:  # noqa: BLE001
                                    _mc_proj = None
                                await self.log_activity(
                                    user_id=actor_id,
                                    action="position.linked_propagation",
                                    target_type="position",
                                    description=(
                                        f"Propagated master sub-line "
                                        f"'{position.ordinal}' to "
                                        f"{len(_mc_affected)} linked "
                                        f"instance child(ren)"
                                    ),
                                    project_id=_mc_proj,
                                    boq_id=position.boq_id,
                                    target_id=position.id,
                                    changes={
                                        "fields": sorted(_mc_changed),
                                        "metadata_propagated": _mc_prop_meta,
                                        "kind": "master_child",
                                    },
                                    metadata_={
                                        "reference_code": _mc_root_code,
                                        "link_group_id": str(_mc_root_group_id),
                                    },
                                )
                            except Exception:  # noqa: BLE001 - best-effort
                                logger.debug(
                                    "Activity-log for master-child propagation failed",
                                    exc_info=True,
                                )
            except Exception:  # noqa: BLE001 - never break the child PATCH
                logger.exception(
                    "Master-child linked propagation failed for %s",
                    position_id,
                )

        # ── Issue #593: a peer edit reaches the other lines of its group ──
        # Only what this write changed travels: the definition columns whose
        # stored value moved and the definition metadata keys that differ.
        _peer_propagated = 0
        if _peer_before is not None and fields:
            _peer_cols = {
                f
                for f in PEER_FIELDS
                if not (
                    same_rate(getattr(position, f, None), _peer_before[f])
                    if f == "unit_rate"
                    else getattr(position, f, None) == _peer_before[f]
                )
            }
            _peer_keys = changed_meta_keys(_peer_before["metadata_"], position.metadata_)
            # No catch-all here: a group left half rewritten would price the
            # same work twice in one bill, so a failure fails the edit.
            if _peer_cols or _peer_keys:
                _peer_propagated = await self._propagate_to_peers(
                    position, group_id=_link_group_before, columns=_peer_cols, meta_keys=_peer_keys
                )
                if _peer_propagated:
                    await self.session.refresh(position)

        # ── BUG-AUDIT01: build the field-level diff payload ──────────────
        # ``_audit_before`` snapshotted attributes BEFORE the UPDATE; we
        # snapshot again now to compose ``{"field": {"old": ..., "new": ...}}``
        # entries.  Stringify everything so the JSON column never receives
        # an opaque Decimal/UUID/datetime that would break dict equality
        # downstream.  ``version`` is embedded in metadata so consumers can
        # reconstruct the row history without joining back to ``Position``.
        changes_diff: dict[str, dict[str, Any]] = {}
        if fields:
            for key in _audit_before:
                attr = "metadata_" if key == "metadata" else key
                try:
                    new_val = getattr(position, attr)
                except AttributeError:
                    new_val = None
                old_val = _audit_before[key]
                if old_val != new_val:
                    changes_diff[key] = {
                        "old": _coerce_audit_value(old_val),
                        "new": _coerce_audit_value(new_val),
                    }

        await _safe_publish(
            "boq.position.updated",
            {
                "position_id": str(position.id),
                "boq_id": str(position.boq_id),
                "ordinal": position.ordinal,
                # Diff payload picked up by the activity-log wildcard
                # handler in ``boq.events`` (BUG-AUDIT01).
                "changes": changes_diff,
                "version": int(position.version or 0),
            },
            source_module="oe_boq",
            session=self.session,
        )

        # ── BUG-AUDIT01: direct activity-log write ──────────────────────
        # The wildcard event handler in ``boq.events`` is *not* registered
        # on SQLite (greenlet-bridge issue) so dev / test instances would
        # otherwise lose every position-update audit entry.  Writing
        # in-line here, in the same session as the update, guarantees
        # coverage on every dialect.  Skipped when the caller did not
        # supply a real user-id (FK-bound column).
        if changes_diff and actor_id is not None:
            try:
                project_id: uuid.UUID | None = None
                try:
                    # One column, not ``get_boq``: loading the BOQ loads every
                    # position and markup it has, on every single edit.
                    project_id = await self.position_repo.project_id_for_boq(position.boq_id)
                except Exception:  # noqa: BLE001 - best-effort
                    project_id = None
                await self.log_activity(
                    user_id=actor_id,
                    action="position.updated",
                    target_type="position",
                    description=f"Updated position {position.ordinal}",
                    project_id=project_id,
                    boq_id=position.boq_id,
                    target_id=position.id,
                    changes=changes_diff,
                    metadata_={"version": int(position.version or 0)},
                )
            except Exception:  # noqa: BLE001 - best-effort, never break PATCH
                logger.debug("Activity-log write for position.updated failed", exc_info=True)

        # ── Issue #133: master resource definition edit → propagate ──────
        # If the patch changed a coded resource the editor owns the master
        # definition for, fan the changed DEFINITION fields out to every
        # other position's resource sharing that code (never the quantity,
        # never a user-diverged instance). Mirrors the #127 contract.
        #
        # Only a change the CLIENT made counts. The diff is taken between the
        # stored resources and the ones the request carried; a request with no
        # resource list propagates nothing. The metadata this method derives
        # itself does not count: OC-21 rescales every resource rate on a plain
        # unit_rate edit, and treating that as a master edit re-priced every
        # other position sharing a code whenever someone typed, pasted or
        # bulk-factored a price on the oldest carrier of that code.
        _resource_propagated = 0
        if _res_requested is not None and not _did_unlink_instance and isinstance(position.metadata_, dict):
            _res_after_raw = position.metadata_.get("resources")
            if isinstance(_res_after_raw, list):
                # Snapshot the after-state into a plain list NOW, before the
                # propagation helper starts rewriting sibling rows, so the delta
                # below compares the editor's own before/after without a reload
                # that would raise MissingGreenlet.
                _res_after = [dict(r) if isinstance(r, dict) else r for r in _res_after_raw]
                # What the client changed, carried at the value that was stored
                # for it. A field the write path put back to its stored value
                # drops out, and so does anything derived for fields the client
                # left alone.
                _res_delta: dict[str, dict[str, Any]] = {}
                _requested_delta = self._resource_def_changed(_res_before, _res_requested)
                if _requested_delta:
                    _stored_delta = self._resource_def_changed(_res_before, _res_after)
                    for _code, _req_fields in _requested_delta.items():
                        _kept = {f: v for f, v in _stored_delta.get(_code, {}).items() if f in _req_fields}
                        if _kept:
                            _res_delta[_code] = _kept
                if _res_delta:
                    _resource_propagated = await self._propagate_resource_definitions(
                        editor_position=position,
                        changed_by_code=_res_delta,
                        actor_id=actor_id,
                        locked_skips=_locked_skips,
                    )
                    # The propagation rewrote sibling rows and may have rolled
                    # a value back onto this one; re-hydrate ``position`` so the
                    # response serialisation
                    # (``_position_to_response_with_links``) reports the database
                    # state and never lazy-loads mid-serialise, which would raise
                    # MissingGreenlet.
                    if _resource_propagated:
                        try:
                            await self.session.refresh(position)
                        except Exception:  # noqa: BLE001 - best-effort
                            logger.debug(
                                "Refresh after resource propagation failed",
                                exc_info=True,
                            )

        # ── Issue #127/#133: surface the link outcome on the response ────
        # Stashed on a NON-mapped attribute so the request-session commit
        # in ``get_session`` never persists it (mutating the mapped
        # ``metadata_`` column here would flush the transient key into the
        # DB). The router merges it into the response metadata. A skip in a
        # locked bill is reported even when nothing else was written, so the
        # editor never reads silence as "every bill took the change".
        _skip_info = _locked_skips.as_info()
        if _propagated_count or _did_unlink_instance or _resource_propagated or _skip_info or _peer_propagated:
            try:
                position._link_propagation_info = {  # type: ignore[attr-defined]
                    "propagated_to": _propagated_count,
                    "unlinked": _did_unlink_instance,
                    "resource_propagated_to": _resource_propagated,
                    "peer_propagated_to": _peer_propagated,
                    **_skip_info,
                }
            except Exception:  # noqa: BLE001 - purely cosmetic
                pass

        # ── Issue #157 (skolodi): surface missing-FX warnings ────────────
        # Detect resources priced in a currency the project has no rate
        # for. Silent no-op at ``_resource_total_in_base`` makes the bug
        # invisible (section sum unchanged → user reports "EUR→USD didn't
        # update"). Stash on a NON-mapped attribute; router merges into
        # response metadata as ``fx_warnings: list[str]``.
        try:
            meta_now = position.metadata_ if isinstance(position.metadata_, dict) else {}
            resources_now = meta_now.get("resources") if isinstance(meta_now, dict) else None
            # Reuse the FX table already resolved for the unit_rate derivation
            # when available, so a single update issues at most one FX lookup.
            if _fx_map is not None and _fx_base_ccy is not None:
                base_ccy, fx_map = _fx_base_ccy, _fx_map
            else:
                base_ccy, fx_map = await self._resolve_project_fx(position.boq_id)
            fx_warnings = _detect_resource_fx_warnings(
                resources_now if isinstance(resources_now, list) else None,
                fx_map,
                base_ccy,
            )
            if fx_warnings:
                position._fx_warnings = fx_warnings  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001 - warning is best-effort
            logger.debug("FX warning detection failed", exc_info=True)

        if "quantity_factor" in fields and _is_section(position):
            await self.recompute_factored_quantities(position.boq_id)

        return position

    # ── v3.12.0 Stream A - bulk update & per-field restore ───────────────────

    async def apply_sheet_edits(
        self,
        boq_id: uuid.UUID,
        payload: SheetEditRequest,
        *,
        actor_id: uuid.UUID | None = None,
    ) -> tuple[list[Position], uuid.UUID | None]:
        """Write a spreadsheet-mode batch of cell edits all or nothing.

        Every row's version is checked before the first write, so a stale
        batch is refused whole with 409 and nothing is half applied. Each row
        then goes through :meth:`update_position` (total recompute, audit
        diff, version bump, link propagation) inside one savepoint. Metadata
        keys are merged into the stored metadata, never replace it.

        Args:
            boq_id: BOQ every edited position must belong to.
            payload: Validated sheet edit.
            actor_id: User the audit rows are attributed to.

        Returns:
            The updated positions in request order and the umbrella log id.

        Raises:
            HTTPException 409: BOQ locked, or a row was changed by someone else.
            HTTPException 404: A position is not in this BOQ.
        """
        boq = await self._ensure_not_locked(boq_id)
        ids = [e.id for e in payload.edits]
        await self.position_repo.lock_fan_out(boq.project_id)
        loaded = {row.id: row for row in await self.position_repo.list_by_ids(ids, lock=True)}
        stale: list[str] = []
        for edit in payload.edits:
            row = loaded.get(edit.id)
            if row is None or row.boq_id != boq_id:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Position {edit.id} not found in BOQ {boq_id}",
                )
            if int(row.version or 0) != edit.version:
                stale.append(str(edit.id))
        if stale:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": VERSION_CONFLICT_CODE,
                    "message": "Positions were changed by another writer. Reload and retry.",
                    "ids": stale,
                    "current": [build_position_response(loaded[uuid.UUID(i)]).model_dump(mode="json") for i in stale],
                },
            )

        updated: list[Position] = []
        async with self.session.begin_nested():
            for edit in payload.edits:
                fields = dict(edit.fields)
                if "metadata" in fields:
                    stored = loaded[edit.id].metadata_ if isinstance(loaded[edit.id].metadata_, dict) else {}
                    fields["metadata"] = {**stored, **(fields["metadata"] or {})}
                if fields.get("quantity") is not None:
                    fields["quantity"] = float(_quantize_money(_to_decimal(fields["quantity"], default=Decimal("0"))))
                if fields.get("unit_rate") is not None:
                    fields["unit_rate"] = _quantize_money(_to_decimal(fields["unit_rate"], default=Decimal("0")))
                # Every version was checked above; a row whose version moved since
                # was rewritten by an earlier edit of this batch (a linked
                # occurrence, issue #593), not by another writer.
                _version = edit.version if int(loaded[edit.id].version or 0) == edit.version else None
                data = PositionUpdate(**fields, version=_version)
                updated.append(await self.update_position(edit.id, data, actor_id=actor_id))

        log_id: uuid.UUID | None = None
        if actor_id is not None:
            entry = await self.log_activity(
                user_id=actor_id,
                action="position.sheet_edit",
                target_type="boq",
                description=f"Sheet edit on {len(updated)} position(s)",
                project_id=boq.project_id,
                boq_id=boq_id,
                changes={"ids": [str(i) for i in ids], "fields": sorted({k for e in payload.edits for k in e.fields})},
            )
            log_id = entry.id
        await _safe_publish(
            "boq.positions.sheet_edited",
            {"boq_id": str(boq_id), "project_id": str(boq.project_id), "position_ids": [str(i) for i in ids]},
            session=self.session,
        )
        return updated, log_id

    async def bulk_update_positions(
        self,
        boq_id: uuid.UUID,
        payload: BulkPositionUpdate,
        *,
        actor_id: uuid.UUID | None = None,
    ) -> BulkUpdateResult:
        """Apply one of four bulk mutations to many positions atomically.

        See :class:`BulkPositionUpdate` for the payload contract. Each
        referenced position is loaded, its membership in ``boq_id`` is
        verified, and the per-row :meth:`update_position` is invoked so
        every downstream invariant fires (total recompute, validation
        reset, optimistic concurrency bump, master-propagation, audit
        log). Failed rows are collected and returned in
        :class:`BulkUpdateResult.failed_ids`; the umbrella action is
        always logged so the bulk action shows in the activity feed
        even when some rows skipped.

        For the ``find_replace`` style, rows whose text held no match are
        counted in ``unchanged`` (a benign no-op), kept apart from
        ``failed_ids`` so the caller can word the two differently.

        Args:
            boq_id: BOQ that every supplied position must belong to.
            payload: Validated bulk request.
            actor_id: User id to attribute the activity log to.

        Returns:
            :class:`BulkUpdateResult` with counts and the umbrella log id.

        Raises:
            HTTPException 409: BOQ is locked.
            HTTPException 404: Position id not found / not in BOQ.
        """
        boq = await self._ensure_not_locked(boq_id)

        updated = 0
        unchanged = 0
        failed_ids: list[uuid.UUID] = []
        # Pre-load all positions in a single batch query to surface 404s early
        # (was an N+1: one ``get_by_id`` per id). The membership check still
        # protects against cross-BOQ id smuggling, and validating in
        # ``payload.ids`` order keeps the 404 detail pointing at the same
        # offending id the per-row loop would have reported first.
        # They are locked, because a factor is applied to the value read here.
        await self.position_repo.lock_fan_out(boq.project_id)
        loaded = await self.position_repo.list_by_ids(list(payload.ids), lock=True)
        loaded_by_id: dict[uuid.UUID, Position] = {row.id: row for row in loaded}
        positions: dict[uuid.UUID, Position] = {}
        for pid in payload.ids:
            row = loaded_by_id.get(pid)
            if row is None or row.boq_id != boq_id:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Position {pid} not found in BOQ {boq_id}",
                )
            positions[pid] = row

        # A link-group master propagates its rate to its instances, so an
        # instance whose master is in the same request must not be written twice.
        master_groups = {
            row.link_group_id
            for row in positions.values()
            if getattr(row, "link_role", None) == "master" and row.link_group_id is not None
        }

        # Issue #593: an edit of one occurrence already reached its linked
        # occurrences, so a definition change is applied once per peer group
        # (a rate factor applied per line would compound). Quantities stay per line.
        _definition_style = payload.quantity_factor is None and not (
            payload.updates is not None and not ({*PEER_FIELDS, "metadata"} & set(payload.updates))
        )
        _peer_groups_done: set[uuid.UUID] = set()

        # Materialise the per-row PositionUpdate payload.
        for pid, row in positions.items():
            _peer_group = row.link_group_id if getattr(row, "link_role", None) == PEER else None
            if _definition_style and _peer_group is not None and _peer_group in _peer_groups_done:
                updated += 1
                continue
            try:
                if payload.set_rate is not None:
                    if (
                        _is_section(row)
                        or _has_contributing_resources((row.metadata_ or {}).get("resources"))
                        or (getattr(row, "link_role", None) == "instance" and row.link_group_id in master_groups)
                    ):
                        unchanged += 1
                        continue
                    if _to_decimal(row.unit_rate, default=Decimal("0")) == payload.set_rate:
                        unchanged += 1
                        continue
                    update_data = PositionUpdate(unit_rate=payload.set_rate)
                elif payload.updates is not None:
                    update_data = PositionUpdate(**payload.updates)
                elif payload.rate_factor is not None:
                    current = _to_decimal(row.unit_rate, default=Decimal("0"))
                    new_rate = current * Decimal(str(payload.rate_factor))
                    # Pass Decimal directly - PositionUpdate.unit_rate is
                    # typed Decimal, so converting through float() would
                    # re-introduce binary-floating-point rounding on large
                    # rates (BUG-B-bulk-float).
                    update_data = PositionUpdate(unit_rate=_quantize_money(new_rate))
                elif payload.find_replace is not None:
                    fr = payload.find_replace
                    current_desc: str = row.description or ""
                    if fr.case_sensitive:
                        new_desc = current_desc.replace(fr.find, fr.replace)
                    else:
                        # Use a lambda replacement so that fr.replace is treated
                        # as a literal string - re.sub normally interprets
                        # backslash sequences in the replacement (e.g. \1, \g<n>)
                        # which would corrupt arbitrary user text.
                        _repl = fr.replace
                        new_desc = re.sub(
                            re.escape(fr.find),
                            lambda _m: _repl,
                            current_desc,
                            flags=re.IGNORECASE,
                        )
                    # Skip rows where the text did not change - this is a
                    # benign no-op (no match), not a failure. Track it in its
                    # own counter so the caller can tell "no match" apart from
                    # "could not be updated" (which lands in failed_ids).
                    if new_desc == current_desc:
                        unchanged += 1
                        continue
                    update_data = PositionUpdate(description=new_desc)
                else:
                    # quantity_factor branch (validator guarantees one is set)
                    current_q = _to_decimal(row.quantity, default=Decimal("0"))
                    new_q = current_q * Decimal(str(payload.quantity_factor))
                    # quantity field is typed float; use the string-encoded
                    # Decimal so the schema coercion path (_quantize_money_str)
                    # fires cleanly rather than going float -> string -> Decimal.
                    update_data = PositionUpdate(quantity=float(_quantize_money(new_q)))
                await self.update_position(pid, update_data, actor_id=actor_id)
                updated += 1
                if _peer_group is not None:
                    _peer_groups_done.add(_peer_group)
            except HTTPException:
                failed_ids.append(pid)
            except ValueError:
                # Cap overflow / validation - skip the row but keep going.
                failed_ids.append(pid)

        log_id: uuid.UUID | None = None
        if actor_id is not None:
            try:
                kind = (
                    "updates"
                    if payload.updates is not None
                    else "rate_factor"
                    if payload.rate_factor is not None
                    else "quantity_factor"
                    if payload.quantity_factor is not None
                    else "set_rate"
                    if payload.set_rate is not None
                    else "find_replace"
                )
                entry = await self.log_activity(
                    user_id=actor_id,
                    action=f"position.bulk_{kind}",
                    target_type="boq",
                    description=(
                        f"Bulk {kind} on {updated} position(s) (unchanged {unchanged}, failed {len(failed_ids)})"
                    ),
                    project_id=boq.project_id,
                    boq_id=boq_id,
                    target_id=None,
                    changes={
                        "ids": [str(i) for i in payload.ids],
                        "failed_ids": [str(i) for i in failed_ids],
                        "kind": kind,
                        "updates": payload.updates,
                        "rate_factor": payload.rate_factor,
                        "quantity_factor": payload.quantity_factor,
                        "set_rate": str(payload.set_rate) if payload.set_rate is not None else None,
                        "find_replace": (
                            {
                                "field": payload.find_replace.field,
                                "find": payload.find_replace.find,
                                "replace": payload.find_replace.replace,
                                "case_sensitive": payload.find_replace.case_sensitive,
                            }
                            if payload.find_replace is not None
                            else None
                        ),
                    },
                )
                log_id = entry.id
            except Exception:  # noqa: BLE001 - never break the bulk return
                logger.debug("Bulk-update umbrella log failed", exc_info=True)

        return BulkUpdateResult(
            updated=updated,
            skipped=len(failed_ids),
            unchanged=unchanged,
            failed_ids=failed_ids,
            log_id=log_id,
        )

    async def restore_position_field(
        self,
        position_id: uuid.UUID,
        *,
        field: str,
        value: Any,
        log_id: uuid.UUID,
        actor_id: uuid.UUID | None = None,
    ) -> Position:
        """Restore a single field on a position from a prior log entry.

        Reads the source :class:`BOQActivityLog`, asserts the entry
        targets this position and recorded a change for ``field``, then
        delegates to :meth:`update_position` so every invariant fires.
        A fresh log entry is appended noting which source entry was
        replayed (so the restore chain is itself auditable).

        Args:
            position_id: Position to mutate.
            field: Position attribute to restore (must be a column the
                normal :class:`PositionUpdate` schema accepts).
            value: New value (typically the ``old`` side of the diff).
            log_id: The BOQActivityLog entry being replayed.
            actor_id: Caller id (required for the new audit row).

        Returns:
            Updated position.

        Raises:
            HTTPException 404: position or source log not found.
            HTTPException 422: field is not restorable / log mismatch.
        """
        position = await self.position_repo.get_by_id(position_id)
        if position is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=translate("errors.position_not_found", locale=get_locale()),
            )
        await self._ensure_not_locked(position.boq_id)

        source: BOQActivityLog | None = await self.session.get(BOQActivityLog, log_id)
        if source is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Activity log entry {log_id} not found",
            )
        if source.target_id != position_id:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=(f"Log entry {log_id} targets a different position ({source.target_id})"),
            )
        changes = source.changes if isinstance(source.changes, dict) else {}
        if field not in changes:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=(
                    f"Field '{field}' has no recorded change in log entry "
                    f"{log_id}. Available fields: {sorted(changes.keys())}"
                ),
            )

        # Build a single-key PositionUpdate. Float fields need numeric
        # coercion so a stringified '12.5' still validates cleanly.
        payload_kwargs: dict[str, Any] = {}
        if field in {"quantity", "unit_rate", "confidence", "risk_dispersion"}:
            try:
                payload_kwargs[field] = None if value is None or value == "" else float(value)
            except (TypeError, ValueError) as exc:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=f"Cannot coerce {field}={value!r} to float",
                ) from exc
        elif field in {"classification", "metadata", "cad_element_ids"}:
            payload_kwargs[field] = value
        else:
            payload_kwargs[field] = None if value is None else str(value)

        try:
            update_data = PositionUpdate(**payload_kwargs)
        except Exception as exc:  # noqa: BLE001 - schema rejections → 422
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=(f"Cannot restore field '{field}': {exc!s}"),
            ) from exc

        updated = await self.update_position(position_id, update_data, actor_id=actor_id)

        # Standalone audit row so the restore itself is greppable in the
        # activity feed (``update_position`` already wrote a generic
        # ``position.updated`` row; this adds context).
        if actor_id is not None:
            try:
                boq = await self.get_boq(position.boq_id)
                await self.log_activity(
                    user_id=actor_id,
                    action="position.field_restored",
                    target_type="position",
                    description=(f"Restored field '{field}' on position {updated.ordinal} from log {log_id}"),
                    project_id=boq.project_id,
                    boq_id=position.boq_id,
                    target_id=position_id,
                    changes={
                        "field": field,
                        "restored_value": _coerce_audit_value(value),
                        "source_log_id": str(log_id),
                    },
                )
            except Exception:  # noqa: BLE001
                logger.debug("Field-restore audit row failed", exc_info=True)

        return updated

    async def repick_resource_variant(
        self,
        position_id: uuid.UUID,
        resource_idx: int,
        variant_code: str,
        *,
        actor_id: uuid.UUID | None = None,
    ) -> Position:
        """Swap the chosen variant on an already-added resource entry.

        Looks up ``metadata.resources[resource_idx].available_variants`` (cached
        at apply-time by the frontend), finds the entry whose ``label`` matches
        ``variant_code``, then patches that resource's ``unit_rate`` + ``variant``
        marker. The variant_snapshot is re-stamped via
        ``_stamp_resource_variant_snapshots`` so the immutability contract from
        v2.6.25 is preserved. Other resources on the same position are left
        untouched (their snapshots retain their original ``captured_at``).

        Args:
            position_id: Target position identifier.
            resource_idx: 0-based index into ``metadata.resources``.
            variant_code: Label string identifying the desired variant in the
                cached ``available_variants`` array.
            actor_id: Caller user-id for audit-log attribution.

        Returns:
            The updated Position with the new resource ``variant`` /
            ``variant_snapshot`` and recomputed ``unit_rate`` + ``total``.

        Raises:
            HTTPException 404: Position not found.
            HTTPException 409: BOQ is locked.
            HTTPException 422: ``resource_idx`` out of range, the resource
                has no cached ``available_variants``, or ``variant_code``
                does not exist in that array.
        """
        position = await self.position_repo.get_by_id(position_id)
        if position is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=translate("errors.position_not_found", locale=get_locale()),
            )
        await self._ensure_not_locked(position.boq_id)

        existing_meta = position.metadata_ if isinstance(position.metadata_, dict) else {}
        resources_raw = existing_meta.get("resources")
        if not isinstance(resources_raw, list):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Position has no resources to re-pick a variant for",
            )
        if resource_idx < 0 or resource_idx >= len(resources_raw):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=(f"resource_idx {resource_idx} is out of range (position has {len(resources_raw)} resource(s))"),
            )

        # Deep-copy the resources so the in-memory ORM dict isn't mutated
        # before we explicitly persist it.
        resources: list[dict[str, Any]] = [dict(r) if isinstance(r, dict) else {} for r in resources_raw]
        target_resource = resources[resource_idx]
        if not isinstance(target_resource, dict):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Resource at index {resource_idx} is malformed",
            )

        available = target_resource.get("available_variants")
        if not isinstance(available, list) or not available:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=(
                    "Resource has no cached variants to re-pick from. "
                    "Re-add the resource from the cost database to enable variant switching."
                ),
            )

        # Find the variant in the cached array by label (the human-readable
        # marker the frontend already uses as the variant identifier - see
        # ``CostVariant.label`` in ``frontend/src/features/costs/api.ts``).
        chosen: dict[str, Any] | None = None
        for v in available:
            if isinstance(v, dict) and str(v.get("label")) == variant_code:
                chosen = v
                break
        if chosen is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=(
                    f"variant_code '{variant_code}' not found in available_variants "
                    f"({len(available)} option(s) cached on this resource)"
                ),
            )

        try:
            new_price = float(chosen.get("price", 0) or 0)
        except (TypeError, ValueError) as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Selected variant has a malformed price",
            ) from exc

        try:
            chosen_index = int(chosen.get("index", 0) or 0)
        except (TypeError, ValueError):
            chosen_index = 0

        # Apply the new variant to the target resource. Drop any
        # ``variant_default`` marker - the user made an explicit pick.
        target_resource["variant"] = {
            "label": str(chosen.get("label", variant_code)),
            "price": new_price,
            "index": chosen_index,
        }
        target_resource.pop("variant_default", None)
        target_resource["unit_rate"] = new_price

        # Replace the resource's display name with the variant's full label
        # (``common_start + variable_part``) so the BOQ row + Resource Summary
        # reflect the concrete pick, not the abstract group description. Skip
        # the rewrite for pre-v2.6.30 cached variants that don't carry
        # ``full_label`` - preserves whatever name was stamped at apply-time.
        full_label = chosen.get("full_label")
        if isinstance(full_label, str) and full_label.strip():
            target_resource["name"] = full_label.strip()[:400]
        target_resource["total"] = float(_resource_line_total(target_resource.get("quantity"), new_price))
        # Drop the old snapshot so ``_stamp_resource_variant_snapshots``
        # writes a fresh ``captured_at`` for the changed resource. Other
        # resources still carry their original snapshots and remain idempotent.
        target_resource.pop("variant_snapshot", None)

        # Build the merged metadata. We must preserve every other key on
        # the position's metadata (cost_item_id, currency, BIM links, ...)
        new_meta: dict[str, Any] = dict(existing_meta)
        new_meta["resources"] = resources

        currency_hint = new_meta.get("currency")
        position_currency = currency_hint if isinstance(currency_hint, str) else None

        # Re-stamp variant snapshots for every variant-bearing resource. The
        # idempotency guard inside the helper means resources whose pick is
        # unchanged keep their original ``captured_at``; only the row whose
        # ``variant_snapshot`` we just removed gets a fresh stamp.
        _stamp_resource_variant_snapshots(new_meta, position_currency=position_currency)

        # Recalculate the position-level unit_rate from per-unit resource
        # subtotals. Mirrors the convention in ``update_position``:
        #   unit_rate(position) = Σ(r.quantity × r.unit_rate)
        new_unit_rate = _quantize_money(
            sum(
                (_resource_line_total(r.get("quantity"), r.get("unit_rate")) for r in resources if isinstance(r, dict)),
                Decimal("0"),
            )
        )
        new_total = _compute_total(position.quantity, str(new_unit_rate))

        # Snapshot before for audit diff.
        before_meta = dict(position.metadata_) if isinstance(position.metadata_, dict) else {}
        before_unit_rate = position.unit_rate
        before_total = position.total

        try:
            await self.position_repo.update_fields(
                position_id,
                metadata_=new_meta,
                unit_rate=_quantize_money_str(str(new_unit_rate)),
                total=new_total,
                version=int(position.version or 0) + 1,
            )
            await self.session.flush()
            await self.session.refresh(position)
        except HTTPException:
            raise
        except Exception as exc:  # noqa: BLE001 - surface any DB failure as 422
            logger.exception(
                "repick_resource_variant DB write failed for %s[%s]",
                position_id,
                resource_idx,
            )
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=(
                    "Variant re-pick could not be applied. The position may have been "
                    f"modified concurrently - reload and retry. ({type(exc).__name__})"
                ),
            ) from exc

        await _safe_publish(
            "boq.position.updated",
            {
                "position_id": str(position.id),
                "boq_id": str(position.boq_id),
                "ordinal": position.ordinal,
                "changes": {
                    "metadata": {
                        "old": _coerce_audit_value(before_meta),
                        "new": _coerce_audit_value(new_meta),
                    },
                    "unit_rate": {
                        "old": _coerce_audit_value(before_unit_rate),
                        "new": _coerce_audit_value(position.unit_rate),
                    },
                    "total": {
                        "old": _coerce_audit_value(before_total),
                        "new": _coerce_audit_value(position.total),
                    },
                },
                "version": int(position.version or 0),
                "kind": "resource_variant_repick",
            },
            source_module="oe_boq",
            session=self.session,
        )

        if actor_id is not None:
            try:
                project_id: uuid.UUID | None = None
                try:
                    boq = await self.get_boq(position.boq_id)
                    project_id = boq.project_id
                except Exception:  # noqa: BLE001 - best-effort
                    project_id = None
                await self.log_activity(
                    user_id=actor_id,
                    action="position.resource_variant_repicked",
                    target_type="position",
                    description=(
                        f"Re-picked variant on resource[{resource_idx}] of "
                        f"position {position.ordinal} → '{variant_code}'"
                    ),
                    project_id=project_id,
                    boq_id=position.boq_id,
                    target_id=position.id,
                    metadata_={
                        "resource_idx": resource_idx,
                        "variant_code": variant_code,
                        "version": int(position.version or 0),
                    },
                )
            except Exception:  # noqa: BLE001 - best-effort, never break PATCH
                logger.debug("Activity-log write for resource_variant_repick failed", exc_info=True)

        return position

    async def delete_position(self, position_id: uuid.UUID, *, cascade: bool = False) -> None:
        """Delete a position.

        If the position is a section, children are orphaned via ``parent_id=NULL``
        by the database (``ondelete="SET NULL"``). Set ``cascade=True`` to also
        delete all descendant positions recursively - mirrors the UX contract
        users expect when deleting a section header.

        Raises:
            HTTPException 404: Position not found.
            HTTPException 409: BOQ is locked.
            HTTPException 409: Section has children and cascade=False.
        """
        position = await self.position_repo.get_by_id(position_id)
        if position is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=translate("errors.position_not_found", locale=get_locale()),
            )
        await self._ensure_not_locked(position.boq_id)

        boq_id = str(position.boq_id)
        deleted_position_ids: list[str] = [str(position_id)]

        # Section handling: collect and cascade-delete children so we don't
        # orphan positions with parent_id = NULL.
        if _is_section(position):
            children = await self.position_repo.list_children(position_id)
            if children and not cascade:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        f"Section has {len(children)} child position(s). "
                        "Pass ?cascade=true to delete them together, or move them first."
                    ),
                )
            # Recursively collect descendant IDs for cascade delete
            to_visit = list(children)
            while to_visit:
                child = to_visit.pop()
                deleted_position_ids.append(str(child.id))
                grandchildren = await self.position_repo.list_children(child.id)
                to_visit.extend(grandchildren)

            # Delete in reverse (leaves first) to respect FK hierarchy
            for child_id_str in reversed(deleted_position_ids[1:]):
                await self.position_repo.delete(uuid.UUID(child_id_str))

        # ── Issue #127: deleting a master must not orphan its instances ──
        # Promote the oldest remaining instance to master; if it was the
        # last group member, dissolve the group (no dangling
        # link_group_id). Captured before the delete so the group query
        # still sees the soon-to-be-deleted row's group.
        _del_link_role = getattr(position, "link_role", None)
        _del_link_group = getattr(position, "link_group_id", None)
        # Capture the master's boq_id before the delete below detaches
        # ``position`` from the session, where reading it raises
        # MissingGreenlet instead of reloading.
        _del_position_boq_id = position.boq_id
        _deleted_ids_set = set(deleted_position_ids)
        if _del_link_role == "master" and _del_link_group is not None:
            try:
                group = await self.position_repo.list_link_group(_del_link_group)
                # Survivors = group members not in the delete set (cascade
                # may have removed instances too).
                survivors = [p for p in group if str(p.id) not in _deleted_ids_set]
                _promote_id = await self._hand_over_link_group(survivors)
                if _promote_id is not None:
                    logger.info(
                        "Promoted position %s to master of group %s (old master %s deleted)",
                        _promote_id,
                        _del_link_group,
                        position_id,
                    )
            except Exception:  # noqa: BLE001 - never block the delete
                logger.exception(
                    "Master-promotion failed for group %s on delete of %s",
                    _del_link_group,
                    position_id,
                )

        await self.position_repo.delete(position_id)
        # Issue #593: an occurrence group left with one line is dissolved.
        await self.session.flush()
        await self._dissolve_lone_peer_groups_in_bill(uuid.UUID(boq_id))

        # Clean up Activity references to deleted positions so the schedule
        # module doesn't retain dead IDs in Activity.boq_position_ids JSON arrays.
        if deleted_position_ids:
            await self._scrub_activity_position_refs(_del_position_boq_id, deleted_position_ids)
            await self._release_position_budget_lines(deleted_position_ids)

        for pid_str in deleted_position_ids:
            await _safe_publish(
                "boq.position.deleted",
                {"position_id": pid_str, "boq_id": boq_id},
                source_module="oe_boq",
                session=self.session,
            )

        logger.info(
            "Position deleted: %s from BOQ %s (cascade=%d descendants)",
            position_id,
            boq_id,
            len(deleted_position_ids) - 1,
        )

    async def _scrub_activity_position_refs(
        self,
        boq_id: uuid.UUID,
        deleted_position_ids: list[str],
        *,
        project_id: uuid.UUID | None = None,
    ) -> None:
        """Remove deleted position IDs from Activity.boq_position_ids JSON arrays.

        Schedule activities can link to BOQ positions via a JSON array of IDs;
        when those positions are deleted, the activity holds dangling references.
        This helper finds activities in the same project and scrubs the stale IDs.

        ``project_id`` may be supplied directly by callers that have already
        deleted (or are about to delete) the owning BOQ - the internal
        ``BOQ.project_id`` lookup would return nothing once the row is gone,
        so the explicit value keeps the scrub working for ``delete_boq`` /
        ``restore_snapshot``. When omitted (the ``delete_position`` path,
        where the BOQ survives) it is resolved from ``boq_id`` as before.
        """
        try:
            from sqlalchemy import select, update

            from app.modules.boq.models import BOQ
            from app.modules.schedule.models import Activity, Schedule

            # Resolve the project scope. Prefer the caller-supplied value
            # (the BOQ may already be deleted); otherwise look it up.
            if project_id is None:
                boq_row = (await self.session.execute(select(BOQ.project_id).where(BOQ.id == boq_id))).first()
                if not boq_row:
                    return
                project_id = boq_row[0]

            stmt = (
                select(Activity)
                .join(Schedule, Activity.schedule_id == Schedule.id)
                .where(Schedule.project_id == project_id)
            )
            activities = (await self.session.execute(stmt)).scalars().all()
            deleted_set = set(deleted_position_ids)
            updated_count = 0
            for act in activities:
                current = list(act.boq_position_ids or [])
                cleaned = [pid for pid in current if str(pid) not in deleted_set]
                if len(cleaned) != len(current):
                    await self.session.execute(
                        update(Activity).where(Activity.id == act.id).values(boq_position_ids=cleaned)
                    )
                    updated_count += 1
            if updated_count:
                logger.info(
                    "Scrubbed %d deleted position refs from %d activities (boq=%s)",
                    len(deleted_position_ids),
                    updated_count,
                    boq_id,
                )
        except Exception as exc:  # best-effort cleanup - never fail the parent delete
            logger.warning(
                "Failed to scrub activity position refs for boq=%s: %s",
                boq_id,
                exc,
            )

    async def restructure_positions(self, boq_id: uuid.UUID, data: RestructureRequest) -> RestructureResult:
        """Rebuild the bill's sections from one level per row, in document order.

        Every row of the bill must be listed once. A row that becomes a
        section keeps its figures under ``metadata.converted_from_position``;
        a section that becomes a position gets them back, or an unpriced
        lump sum when it never had any.

        Raises:
            HTTPException 409: BOQ is locked.
            HTTPException 422: rows missing, unknown, repeated, too deep, or a
                linked line would become a section.
        """
        await self._ensure_not_locked(boq_id)
        existing = {row.id: row for row in await self.position_repo.list_all_for_boq(boq_id)}
        requested = [r.position_id for r in data.rows]
        if set(requested) != set(existing) or len(requested) != len(existing):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="List every row of the bill exactly once, in document order.",
            )
        try:
            plan = plan_restructure([(r.position_id, r.level) for r in data.rows], MAX_NESTING_DEPTH)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc

        result = RestructureResult()
        for item in plan:
            row = existing[item.position_id]
            was_section = _is_section(row)
            if item.is_section and not was_section:
                if row.link_group_id is not None:
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        detail=f"Linked line {row.ordinal} cannot become a section; unlink it first.",
                    )
                for key, value in to_section_fields(row).items():
                    setattr(row, key, value)
                result.converted_to_section += 1
            elif was_section and not item.is_section:
                for key, value in to_position_fields(row).items():
                    setattr(row, key, value)
                result.converted_to_position += 1
            row.parent_id = item.parent_id
            row.sort_order = item.sort_order
            if item.is_section:
                result.sections += 1
            else:
                result.positions += 1
        await self.session.flush()
        logger.info("Restructured BOQ %s: %s", boq_id, result.model_dump())
        return result

    async def reorder_positions(self, boq_id: uuid.UUID, position_ids: list[uuid.UUID]) -> None:
        """Reorder positions within a BOQ.

        Assigns sequential sort_order values based on the order of
        ``position_ids``.  The BOQ is verified to exist and not locked.

        Args:
            boq_id: The BOQ that owns the positions.
            position_ids: Ordered list of position UUIDs.

        Raises:
            HTTPException 404: If the BOQ does not exist.
            HTTPException 409: If the BOQ is locked.
        """
        await self._ensure_not_locked(boq_id)
        await self.position_repo.reorder(position_ids, boq_id)
        logger.info("Reordered %d positions in BOQ %s", len(position_ids), boq_id)

    # ── Markup operations ─────────────────────────────────────────────────

    async def list_markups(self, boq_id: uuid.UUID) -> list[BOQMarkup]:
        """List all markups for a BOQ."""
        return await self.markup_repo.list_for_boq(boq_id)

    async def escalation_factors(self, markups: Sequence[BOQMarkup]) -> dict[uuid.UUID, Decimal]:
        """Public reader for the resolved index factor of each escalation line.

        The markups list endpoint attaches these to its rows so the editor can
        mirror the cascade without holding an index series of its own.

        Deliberately not strict. The markups panel is the one screen where the
        estimator can repair a line pointing at a deleted series, so refusing to
        list it would leave the row both broken and unreachable. The row comes
        back without a factor and the panel already renders that as "no index"
        rather than as a zero, which is the same statement the strict paths make
        by refusing: this line has no number yet.

        Args:
            markups: The bill's markup lines.

        Returns:
            ``{markup id: factor}`` for every escalation line that resolved.
        """
        return (await self._resolve_escalation_factors(markups, strict=False)).factors

    @staticmethod
    def _validate_markup_shape(markup_type: str, metadata: dict[str, Any] | None) -> None:
        """Refuse a banded or escalation line that carries no configuration.

        Both types take their numbers from ``metadata`` rather than from the
        percentage box, so a row saved without that block computes to zero.
        A zero markup line looks exactly like a markup line the estimator meant
        to be zero, which is the worst kind of wrong: it prices, it exports, and
        nothing on the screen says the bond premium or the escalation was never
        configured. Refusing at the door is the only point where the difference
        is still visible.

        Args:
            markup_type: The effective type of the row after the update.
            metadata: The effective metadata of the row after the update.

        Raises:
            HTTPException 422: If the configuration the type needs is absent
                or unreadable.
        """
        kind = (markup_type or "percentage").lower()
        meta = metadata if isinstance(metadata, dict) else {}

        if kind == "banded" and not _read_bands(meta):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=(
                    "A banded markup needs metadata.bands, a list of "
                    '{"up_to": <ceiling or null>, "percentage": <rate>} tranches.'
                ),
            )

        for key in (ROUNDING_STEP_KEY, MINIMUM_KEY, DEDUCTION_KEY):
            # Read back as "not set" these would change the price without a word.
            if meta.get(key) not in (None, "") and positive_or_none(meta[key]) is None:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=i18n_t("boq.final_price_amount_not_positive", locale=get_locale()),
                )

        if kind == "escalation":
            config = meta.get("escalation")
            series_id = _coerce_uuid_or_none(config.get("series_id")) if isinstance(config, dict) else None
            base_period = str(config.get("base_period") or "").strip() if isinstance(config, dict) else ""
            target_period = str(config.get("target_period") or "").strip() if isinstance(config, dict) else ""
            if series_id is None or not base_period or not target_period:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=(
                        "An escalation markup needs metadata.escalation with series_id, "
                        "base_period and target_period as YYYY-MM."
                    ),
                )

    async def _resolve_escalation_factors(
        self,
        markups: Sequence[BOQMarkup],
        *,
        strict: bool = True,
    ) -> EscalationResolution:
        """Resolve the index factor for every escalation line in a stack.

        An escalation markup does not carry a percentage the estimator typed.
        It names a cost-index series and two months, and the increase is what
        the index did between them. The date-to-date arithmetic belongs to
        :mod:`app.modules.price_index.index_math` and is called, not copied,
        so a bill and a rate library escalated over the same two periods can
        never disagree about the factor.

        The configuration lives on the row's ``metadata_`` under
        ``escalation``: ``{"series_id": ..., "base_period": "YYYY-MM",
        "target_period": "YYYY-MM"}``. Series identity and the two periods, and
        nothing else. The moment that block starts saying which other lines
        this one applies to, the stack has grown a second cascade language and
        the design needs revisiting rather than extending.

        FAILURE HAS TWO CHANNELS AND NEITHER OF THEM IS A ZERO. This function
        used to log an unresolvable line and leave it out of the result, which
        made it price at nothing inside a grand total that looked complete. A
        per-line failure hidden inside a total is a number nobody can trust, so
        resolution now happens here, before the cascade, and the cascade is
        never entered with a step that could not resolve:

        * ``strict=True`` refuses. Every path where somebody commits to a
          figure, the structured view, the cost breakdown, the statistics
          rollup and the export, takes this one. The 409 names the series and
          both periods, because the estimator has to know whether the series
          was deleted or a month is missing from it.
        * ``strict=False`` reports. The multi-bill totals rollup takes this
          one, because one bill pointing at a deleted series must not fail a
          list several other bills are riding on, and so does the markups list
          endpoint, because refusing there would make the row unrepairable: the
          editor is the one screen where the estimator can fix the thing being
          complained about. Both are then obliged to keep the unresolved lines
          out of the cascade, which is what
          :func:`_without_unresolved_escalation` is for, and to say the total
          is incomplete rather than let it read as final.

        WHAT AN ESCALATION LINE CANNOT DO, and why that is the shipped design
        rather than a gap waiting for a fix. It escalates the base it names,
        whole. It cannot escalate the labour inside that base on a wage index
        and the steel on a materials index, which is how a real contract
        indexation clause is usually written. Expressing that would mean
        ``apply_to`` naming resource components as well as prior lines, and
        ``apply_to`` is one word about what the base is: growing it into a
        thing that also says which components and which index per component
        makes it the second cascade language this module exists to not have.
        The line drawn here is deliberate and it is still a large gain on what
        it replaced, a flat percentage sitting on a template under the name
        "Escalation Allowance", which states no index, no period and no basis
        at all. A whole-stack factor resolved from a named series and a real
        pair of dates is a claim somebody can check. If component-level
        indexation is wanted, it is a new markup type with its own
        configuration block, not another meaning for ``apply_to``.

        Args:
            markups: The bill's markup lines, escalation or otherwise.
            strict: Raise on the first line that cannot be resolved. Leave it
                at the default unless the caller genuinely cannot fail, and if
                it cannot, drop the unresolved lines before pricing.

        Returns:
            An :class:`EscalationResolution` carrying the factors that resolved
            and the reasons for those that did not.

        Raises:
            HTTPException 409: In strict mode, when any active escalation line
                cannot be resolved. The detail names the series and the periods.
        """
        from app.modules.price_index.index_math import PeriodNotFoundError, resolve_factor

        wanted: list[tuple[uuid.UUID, uuid.UUID | None, str, str]] = []
        for markup in markups:
            if (markup.markup_type or "").lower() != "escalation" or not markup.is_active or markup.id is None:
                continue
            config = (markup.metadata_ or {}).get("escalation") if isinstance(markup.metadata_, dict) else None
            if not isinstance(config, dict):
                config = {}
            wanted.append(
                (
                    markup.id,
                    _coerce_uuid_or_none(config.get("series_id")),
                    str(config.get("base_period") or "").strip(),
                    str(config.get("target_period") or "").strip(),
                )
            )

        if not wanted:
            return EscalationResolution(factors={}, unresolved={})

        from app.modules.price_index.service import PriceIndexService

        price_index = PriceIndexService(self.session)
        # One read per distinct series, not per line: a stack can carry several
        # escalation lines against the same index.
        points_by_series: dict[uuid.UUID, dict[str, Decimal]] = {}
        factors: dict[uuid.UUID, Decimal] = {}
        unresolved: dict[uuid.UUID, str] = {}
        for markup_id, series_id, base_period, target_period in wanted:
            if series_id is None or not base_period or not target_period:
                unresolved[markup_id] = _escalation_unresolved_detail(
                    series_id, base_period or "?", target_period or "?", "the line names no series or period pair"
                )
                continue
            if series_id not in points_by_series:
                try:
                    points_by_series[series_id] = await price_index.series_points(series_id)
                except Exception as exc:  # noqa: BLE001 - the reason travels with the line, not the stack trace
                    logger.warning("Cost-index series %s could not be read: %s", series_id, exc)
                    points_by_series[series_id] = {}
            try:
                factors[markup_id] = resolve_factor(points_by_series[series_id], base_period, target_period)
            except (PeriodNotFoundError, ValueError) as exc:
                unresolved[markup_id] = _escalation_unresolved_detail(series_id, base_period, target_period, str(exc))

        if unresolved and strict:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=next(iter(unresolved.values())),
            )
        for markup_id, detail in unresolved.items():
            logger.warning("Escalation markup %s left out of the cascade: %s", markup_id, detail)
        return EscalationResolution(factors=factors, unresolved=unresolved)

    async def _validate_markup_scope(
        self,
        boq_id: uuid.UUID,
        scope_position_id: uuid.UUID | None,
        overrides_id: uuid.UUID | None,
        self_id: uuid.UUID | None = None,
    ) -> None:
        """Reject scope and override references that cannot mean anything.

        The database keys guarantee the rows exist somewhere. What they cannot
        say is that they belong to THIS bill, and a markup scoped to a position
        on another BOQ would simply never match a leaf and would price at
        nothing while looking like a live exception on the screen. So it is
        refused at the door rather than accepted and silently ignored.

        Args:
            boq_id: The bill the markup belongs to.
            scope_position_id: Proposed scope, or None for bill-wide.
            overrides_id: Proposed override target, or None.
            self_id: The markup being updated, so a row cannot override itself.

        Raises:
            HTTPException 422: If a reference is off this bill, if an override
                names a line that is not bill-wide, if a line overrides itself,
                or if an override is declared without a scope.
        """
        if overrides_id is not None and scope_position_id is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="A markup can only override another line inside a scope; set scope_position_id as well.",
            )

        if scope_position_id is not None:
            position = await self.position_repo.get_by_id(scope_position_id)
            if position is None or position.boq_id != boq_id:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="scope_position_id must name a position on this BOQ.",
                )

        if overrides_id is not None:
            if self_id is not None and overrides_id == self_id:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="A markup cannot override itself.",
                )
            target = await self.markup_repo.get_by_id(overrides_id)
            if target is None or target.boq_id != boq_id:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="overrides_id must name a markup on this BOQ.",
                )
            if target.scope_position_id is not None:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="Only a bill-wide markup can be overridden; that line is itself scoped.",
                )
            if (target.apply_to or "").lower() == FINAL_PRICE:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=i18n_t("boq.final_price_line_rules", locale=get_locale()),
                )

    async def _validate_final_price(self, boq_id: uuid.UUID, line: Any, self_id: uuid.UUID | None = None) -> None:
        """Refuse a line on the final price that could never be priced.

        Such a line is a rate on the price of the whole bill, so it has to be a
        percentage or a rate card, bill-wide and not negative. A tax is refused
        because every document prints taxes below the price, while this charge
        is inside it. The rates of the whole group must stay below 100 %.

        Args:
            boq_id: The bill.
            line: The markup as it will be stored, read by attribute.
            self_id: Its id when it already exists.

        Raises:
            HTTPException 422: When the line or the group breaks one of these.
        """
        if (line.apply_to or "").lower() != FINAL_PRICE:
            return
        others = [m for m in await self.markup_repo.list_for_boq(boq_id) if m.id != self_id]
        if (
            (line.markup_type or "percentage").lower() not in SOLVABLE_TYPES
            or line.category in ("tax", TENDER_ADJUSTMENT_CATEGORY)
            or line.scope_position_id is not None
            or line.overrides_id is not None
            or (self_id is not None and any(m.overrides_id == self_id for m in others))
        ):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=i18n_t("boq.final_price_line_rules", locale=get_locale()),
            )
        if not line.is_active:
            return
        group = [line, *(m for m in others if is_final_price(m))]
        try:
            check_solvable([charge_of(m, _read_bands(_markup_meta(m))) for m in group])
        except FinalPriceError as exc:
            raise _final_price_refusal(exc, status.HTTP_422_UNPROCESSABLE_CONTENT) from exc

    async def add_markup(
        self, boq_id: uuid.UUID, data: MarkupCreate, *, rate_card: dict[str, Any] | None = None
    ) -> BOQMarkup:
        """Add a markup/overhead line to a BOQ.

        Args:
            boq_id: Target BOQ identifier.
            data: Markup creation payload.
            rate_card: Where the rates came from, when a rate card is applied.
                Taken from here only: a source a client could write is no source.

        Returns:
            The newly created BOQMarkup.

        Raises:
            HTTPException 404 if the target BOQ doesn't exist.
            HTTPException 409 if the BOQ is locked.
            HTTPException 422 if a scope or override reference names something
                that is not on this BOQ, or is not a bill-wide line.
        """
        await self._ensure_not_locked(boq_id)
        await self._validate_markup_scope(boq_id, data.scope_position_id, data.overrides_id)
        self._validate_markup_shape(data.markup_type, data.metadata)

        metadata = {k: v for k, v in data.metadata.items() if k != RATE_CARD_KEY}
        if rate_card:
            metadata[RATE_CARD_KEY] = rate_card
        await self._validate_final_price(
            boq_id, SimpleNamespace(**{**data.model_dump(exclude={"metadata"}), "metadata_": metadata})
        )

        max_order = await self.markup_repo.get_max_sort_order(boq_id)

        markup = BOQMarkup(
            boq_id=boq_id,
            name=data.name,
            markup_type=data.markup_type,
            category=data.category,
            percentage=str(data.percentage),
            fixed_amount=str(data.fixed_amount),
            apply_to=data.apply_to,
            sort_order=data.sort_order if data.sort_order > 0 else max_order + 1,
            is_active=data.is_active,
            scope_position_id=data.scope_position_id,
            overrides_id=data.overrides_id,
            metadata_=metadata,
        )
        markup = await self.markup_repo.create(markup)

        await _safe_publish(
            "boq.markup.created",
            {
                "markup_id": str(markup.id),
                "boq_id": str(boq_id),
                "name": data.name,
            },
            source_module="oe_boq",
            session=self.session,
        )

        logger.info("Markup added: %s to BOQ %s", data.name, boq_id)
        return markup

    async def update_markup(
        self, markup_id: uuid.UUID, data: MarkupUpdate, *, rate_card: dict[str, Any] | None = None
    ) -> BOQMarkup:
        """Update a markup line.

        Args:
            markup_id: Target markup identifier.
            data: Partial update payload.
            rate_card: Where the new rates came from, when a rate card is applied.

        Returns:
            Updated BOQMarkup.

        Raises:
            HTTPException 404 if markup not found.
            HTTPException 409 if the owning BOQ is locked.
            HTTPException 422 if a scope or override reference names something
                that is not on this BOQ, or is not a bill-wide line.
        """
        markup = await self.markup_repo.get_by_id(markup_id)
        if markup is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Markup not found",
            )
        await self._ensure_not_locked(markup.boq_id)

        fields = data.model_dump(exclude_unset=True)

        # Validate against the row as it will be, not as it was: a PATCH that
        # only sets ``overrides_id`` still has to be checked against the scope
        # already on the row.
        if "scope_position_id" in fields or "overrides_id" in fields:
            await self._validate_markup_scope(
                markup.boq_id,
                fields.get("scope_position_id", markup.scope_position_id),
                fields.get("overrides_id", markup.overrides_id),
                self_id=markup_id,
            )

        # Same rule for the shape: a PATCH that switches a line to ``banded``
        # is checked against the metadata the row will end up with, which is
        # the merge below, not the fragment that arrived.
        if "markup_type" in fields or "metadata" in fields:
            existing_meta = markup.metadata_ if isinstance(markup.metadata_, dict) else {}
            incoming_meta = fields.get("metadata")
            merged_meta = {**existing_meta, **incoming_meta} if isinstance(incoming_meta, dict) else existing_meta
            self._validate_markup_shape(
                fields.get("markup_type") or markup.markup_type,
                merged_meta,
            )

        if "percentage" in fields or "category" in fields:
            try:
                check_markup_sign(
                    fields.get("category", markup.category),
                    fields.get("percentage", _float_or_none(markup.percentage)),
                )
            except ValueError as exc:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=i18n_t("boq.markup_negative_percentage", locale=get_locale()),
                ) from exc

        # Convert float values to strings for storage
        if "percentage" in fields:
            fields["percentage"] = str(fields["percentage"])
        if "fixed_amount" in fields:
            fields["fixed_amount"] = str(fields["fixed_amount"])

        # Map 'metadata' key to the model's 'metadata_' column.
        # MERGE the incoming metadata into the row's existing JSON instead of
        # replacing the whole column - a PATCH that carries only a couple of
        # keys must not wipe every other key (silent JSON data loss). Mirrors
        # the merge pattern used in update_position above.
        if "metadata" in fields:
            incoming_meta = fields.pop("metadata")
            existing_meta = markup.metadata_ if isinstance(markup.metadata_, dict) else {}
            if isinstance(incoming_meta, dict):
                merged = {**existing_meta, **{k: v for k, v in incoming_meta.items() if k != RATE_CARD_KEY}}
                # Rates changed by hand are no longer the rates of the card.
                card_keys = ("bands", ROUNDING_STEP_KEY, MINIMUM_KEY)
                if any(merged.get(k) != existing_meta.get(k) for k in card_keys):
                    merged.pop(RATE_CARD_KEY, None)
                if rate_card:
                    merged[RATE_CARD_KEY] = rate_card
                fields["metadata_"] = merged
            else:
                fields["metadata_"] = incoming_meta

        if {"apply_to", "markup_type", "category", "percentage", "metadata_", "is_active", "scope_position_id"} & {
            *fields
        }:
            columns = (
                "apply_to",
                "markup_type",
                "category",
                "percentage",
                "is_active",
                "scope_position_id",
                "overrides_id",
                "metadata_",
            )
            after = SimpleNamespace(**{name: fields.get(name, getattr(markup, name)) for name in columns})
            await self._validate_final_price(markup.boq_id, after, self_id=markup_id)

        if fields:
            refreshed = await self.markup_repo.update_fields(markup_id, **fields)

            await _safe_publish(
                "boq.markup.updated",
                {
                    "markup_id": str(markup_id),
                    "boq_id": str(markup.boq_id),
                    "fields": list(fields.keys()),
                },
                session=self.session,
            )

            if refreshed is not None:
                return refreshed

        # Re-fetch to return fresh data
        updated = await self.markup_repo.get_by_id(markup_id)
        if updated is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Markup not found after update",
            )
        await self.markup_repo.session.refresh(updated)
        return updated

    async def delete_markup(self, markup_id: uuid.UUID) -> None:
        """Delete a markup line.

        Raises HTTPException 404 if not found, 409 if BOQ is locked.
        """
        markup = await self.markup_repo.get_by_id(markup_id)
        if markup is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Markup not found",
            )
        await self._ensure_not_locked(markup.boq_id)

        boq_id = str(markup.boq_id)
        await self.markup_repo.delete(markup_id)

        await _safe_publish(
            "boq.markup.deleted",
            {"markup_id": str(markup_id), "boq_id": boq_id},
            source_module="oe_boq",
            session=self.session,
        )

        logger.info("Markup deleted: %s from BOQ %s", markup_id, boq_id)

    async def calculate_markups(self, boq_id: uuid.UUID) -> tuple[Decimal, list[tuple[BOQMarkup, Decimal]]]:
        """Compute markup amounts for a BOQ based on its direct cost.

        Args:
            boq_id: Target BOQ identifier.

        Returns:
            Tuple of (direct_cost, list of (markup, computed_amount)).
        """
        positions = await self.position_repo.list_all_for_boq(boq_id)
        markups = await self.markup_repo.list_for_boq(boq_id)

        # Direct cost: sum of totals for non-section items only, converted to
        # the project BASE currency so foreign-currency lines are not blended
        # into the base figure (FX-aware, consistent with get_boq_structured).
        # Best-effort FX: a lookup failure degrades to raw sums rather than a 500.
        base_ccy, fx_map = await self._resolve_project_fx(boq_id)
        direct_cost = Decimal("0")
        for pos in positions:
            if not _is_section(pos):
                direct_cost += _leaf_total_base_with_resources(pos, fx_map, base_ccy or "")

        calculated = _calculate_markup_amounts_scoped(
            direct_cost,
            markups,
            positions,
            lambda pos: _leaf_total_base_with_resources(pos, fx_map, base_ccy or ""),
            (await self._resolve_escalation_factors(markups)).factors,
            money_step=money_quantum(base_ccy) if base_ccy else CENT,
        )
        return direct_cost, calculated

    async def project_for_boq(self, boq_id: uuid.UUID) -> Any | None:
        """The project a BOQ belongs to, or ``None`` if it cannot be reached.

        Loaded through the BOQ rather than taken as an argument, so a caller
        holding only a BOQ or a position does not have to carry a project id it
        never asked for. That is what let the markup seeding keep its public
        signature when it started needing the project.

        Fail-soft on purpose, and the reason differs by caller: seeding default
        markups must not abort because a project row could not be read, and a
        price analysis must still render for a position whose project is
        missing. Both want "no opinion" rather than an exception, so the
        failure is logged and swallowed here instead of at each call site,
        where the second copy of that decision would eventually disagree with
        the first.
        """
        try:
            boq = await self.boq_repo.get_by_id(boq_id)
            if boq is None or not getattr(boq, "project_id", None):
                return None
            from app.modules.projects.repository import ProjectRepository  # noqa: PLC0415

            return await ProjectRepository(self.session).get_by_id(boq.project_id)
        except Exception:  # noqa: BLE001 - a missing project is "no opinion", never an error
            logger.debug("project lookup failed for boq %s", boq_id, exc_info=True)
            return None

    async def _seeded_vat_rate(
        self,
        country_code: str | None,
        base_date: str | None,
        boq_id: uuid.UUID,
        *,
        field: str = "base_date",
    ) -> _SeededVat:
        """The VAT rate a bill of quantities in this country is charged, from the tax seed.

        That is the country's standard rate almost everywhere. In a country
        named in ``CONSTRUCTION_TIER_COUNTRIES`` it is the construction tier
        instead, read from the row ``CONSTRUCTION_TIER_TAX_CODE`` names and in
        force on the bill's base date: China's 9 rather than its headline 13,
        Ireland's 13.5 rather than its standard 23 or the UK stack's 20.

        The bill used to price a country with no project override off its
        region's stack, which is a neighbour's rate wherever a region serves
        more than one market: Austria was invoiced at Germany's 19, Switzerland
        at 19 against its own 8.1, Saudi Arabia at the Gulf 5 against its own
        15. The methodology catalogue has read the country's own rate all
        along, so the two engines disagreed about the same project.

        The in-force rule is not reimplemented here. ``resolve`` owns it,
        including the part that is easy to get wrong: Israel ships two rows
        both flagged ``is_default``, correct because only the rows in force on
        the queried date are ever compared. Reading ``is_default`` directly
        would pick between them by file order.

        Args:
            country_code: The project's ISO 3166-1 alpha-2 code, or None.
            base_date: The bill's own tax date, which is its ``tax_date`` when
                it states one and its ``base_date`` otherwise; the caller picks
                through :func:`app.modules.boq.base_date.tax_point` and passes
                what it picked here. A bill of quantities is taxed at its own
                date, so this is the date the rate is resolved on - not today.
                The parameter keeps its old name because ``base_date`` is what
                every bill without a tax date still passes. The column is
                ``String(40)`` free text and a
                price base is legitimately stated as a day, a month, a quarter
                or a year, so it is read by
                :func:`app.modules.boq.base_date.price_base_day`, which owns
                the one rule for which day inside a stated period is meant.
                Never passed to the resolver raw: ``active_rows`` compares date
                strings, so ``"2026-Q1"`` sorts above ``"2026-02-01"`` while
                ``"2026-01"`` sorts below it, so those two shapes would select
                windows in opposite directions without failing.
            boq_id: The bill being priced, so that a base date nothing can read
                names the bill it came from in the log rather than only itself.
            field: Which column the date came from, ``base_date`` or
                ``tax_date``, so that the log names the field to fix.

        Returns:
            A :class:`_SeededVat`. Its ``rate`` is the rate as a decimal-string
            percentage, or None when the country is unknown, has no row in
            force, or the table is empty - the last being every database that
            has not been seeded yet. None means the region's own line stands,
            which the caller records rather than leaving indistinguishable
            from a rate that was resolved. ``unanswered_on`` separates the one
            case of those that is a gap rather than an absence: the country
            has rates on file and none is in force on the bill's day, so the
            line standing in is today's rate or a neighbour's. That case is
            logged at warning, and the caller writes the day onto the line.

        Raises:
            Nothing. A rate that cannot be read is not a reason a bill cannot
            be seeded. The two ways that happens are told apart on the way
            out, because they are not the same event: an absent seed is the
            expected state of a fresh install, and a present-but-broken row is
            a defect in somebody's data that nothing else would report.
        """
        if not country_code:
            return _NO_SEEDED_VAT
        # The seed's standard answer is not what a bill of quantities asks where
        # construction has a tier of its own, so those countries are asked for
        # the tier row instead, further down. A tier country with no row named
        # keeps the old behaviour, the regional stack's own line, rather than
        # falling through to the standard rate it is listed here to avoid.
        tier_code: str | None = None
        if country_code.upper() in CONSTRUCTION_TIER_COUNTRIES:
            tier_code = CONSTRUCTION_TIER_TAX_CODE.get(country_code.upper())
            if tier_code is None:
                return _NO_SEEDED_VAT
        stated = (base_date or "").strip()
        day = price_base_day(stated)
        on_date = day.isoformat() if day else None
        if stated and day is None:
            # A bill that states no base date is ordinary and says nothing
            # here. A bill that states one nobody can read is a different
            # event: it is priced at today's rate while its own label says
            # otherwise, and until this line that happened without a word. The
            # bill still seeds, for the same reason a broken seed row does not
            # stop it - refusing to price a project is worse than pricing it at
            # today's rate - so the log is the only thing that reports it.
            logger.warning(
                "BOQ %s states %s %r, which is not a date the platform reads (%s); "
                "the bill is taxed at today's rate instead of its own",
                boq_id,
                "tax date" if field == "tax_date" else "base date",
                stated,
                ", ".join(ACCEPTED_SHAPES),
            )
        try:
            configs = await TaxConfigRepository(self.session).list(country_code=country_code)
        except SQLAlchemyError:
            # The table could not be read at all, which is what an install
            # missing the i18n tables looks like. Seeding a bill must not fail
            # for that, the same fail-soft ``project_for_boq`` takes. An empty
            # table does NOT arrive here: zero rows resolve to
            # ``no_configuration`` and leave by the check below, which is the
            # ordinary state of the ten priced countries the seed says nothing
            # about.
            logger.debug("Tax table unreadable for %s; the region's own VAT line stands", country_code)
            return _NO_SEEDED_VAT
        day_priced = on_date or datetime.now(tz=UTC).date().isoformat()
        if tier_code is not None:
            tier_rows = [tax_row_from_orm(c) for c in configs]
            tier_rate = _construction_tier_rate(tier_rows, country_code.upper(), tier_code, day_priced, boq_id)
            if tier_rate is not None:
                return _SeededVat(tier_rate)
            if any(row.tax_code == tier_code for row in tier_rows):
                return _SeededVat(None, _report_unanswered_day(boq_id, country_code, day_priced, len(tier_rows)))
            return _NO_SEEDED_VAT
        try:
            resolution = resolve_tax([tax_row_from_orm(c) for c in configs], country_code, on_date=on_date)
        except TaxRuleError as exc:
            # A row that is present and wrong, which is a different event from
            # a row that is absent and must not be reported as one. ``resolve``
            # raises this for a rate_pct that is not a number and for two rates
            # that each claim to replace the federal one, both reachable
            # because the column is text and rows predating these rules exist.
            # The bill still seeds, because refusing to price a project is
            # worse than pricing it off the regional stack, and the stored line
            # says ``region_template`` either way - so this line at warning is
            # the only thing that tells an operator their seed is broken rather
            # than merely empty.
            logger.warning(
                "Tax seed for %s breaks rule %s (%s); the region's own VAT line stands",
                country_code,
                exc.code,
                exc.message,
            )
            return _NO_SEEDED_VAT
        if not resolution.resolved or resolution.combined_rate_pct is None:
            if configs and resolution.status in _DATE_GAP_STATUSES:
                # Rates are on file for this country and none answers the day
                # the bill is priced on: a base date before the earliest
                # window the install holds. Not the same event as a country
                # with no rows at all, which is the ordinary state of a dozen
                # priced countries and of every unseeded install and stays
                # silent. Here the region's line stands in for a rate the
                # country did have, and that line is today's, or a
                # neighbour's on a shared stack: a Swiss bill for 2017 is
                # charged Germany's 19. Nothing can say what the right number
                # was, so the bill still seeds; the log and the line's own
                # metadata are what say a rate was missing.
                return _SeededVat(None, _report_unanswered_day(boq_id, country_code, day_priced, len(configs)))
            return _NO_SEEDED_VAT
        # Explicitly against None: "0" is Kuwait's and Qatar's real answer and
        # a truthiness test here would send both back to the Gulf region's 5.
        return _SeededVat(resolution.combined_rate_pct)

    async def _edition_region(self, project: Any, region_key: str) -> str:
        """The stack of the project's bill standard edition, when its region has one per edition.

        A region whose older edition prices differently names that edition's
        stack in :data:`EDITION_REGIONS`. The edition is the one stored on the
        project's tax profile, or, when none is stored, the edition in force on
        the day the project was created, so a project begun under the old
        edition is never seeded with the new one's heads.
        """
        by_edition = EDITION_REGIONS.get(region_key)
        if not by_edition:
            return region_key
        try:
            from app.modules.project_tax import repository as tax_repo
            from app.modules.project_tax import service as tax_service

            async with self.session.begin_nested():
                row = await tax_repo.get_for_project(self.session, project.id)
            edition = tax_service.to_response(project, row).standard_edition
        except Exception:  # noqa: BLE001 - no tax profile module or table: the region's own stack
            logger.debug("edition lookup failed for project %s", getattr(project, "id", None), exc_info=True)
            return region_key
        return by_edition.get(edition or "", region_key)

    async def apply_default_markups(self, boq_id: uuid.UUID, region: str | None = None) -> list[BOQMarkup]:
        """Replace all markups on a BOQ with the default template for a region.

        Deletes existing markups and creates the standard set.

        Issue #89 - when the owning Project has ``default_vat_rate`` set,
        the seeded VAT/tax markup row uses that percentage instead of the
        regional template's default. Other markup rows (overhead, profit,
        contingency) keep their regional defaults.

        ``region=None`` means "decide from the project", and is what the
        endpoint now sends when a caller names no region. Until v3319 there was
        nothing safe to decide from: the project's country column was NOT NULL
        with a 'DE' default, so a project where nobody had chosen a country was
        stored identically to a German one, and deriving from it would have
        quoted an unstated market with German overheads, German profit and
        German VAT. The column is nullable now, so an unknown country is
        expressible and falls to the neutral international stack, which is what
        the caller used to get in every case including the Hungarian one.

        The derivation is deliberately one-way. A country the markup table does
        not cover resolves to DEFAULT rather than to the nearest neighbour,
        because the table's header is explicit that a country's absence is the
        honest answer that we ship the neutral method for that market.

        Rows written before v3319 still carry 'DE' and will derive DACH. That
        is not a new wrong answer - it is the same stored value the working
        calendar and the payment-application gate have always read - but it is
        why an explicit ``region`` still wins over the derivation.

        The return value does not name the region it used, and deliberately so:
        the seeded lines carry the market's own wording, so a bill that came
        back with Altalanos koltseg and AFA is visibly Hungarian and one that
        came back with Baustellengemeinkosten is visibly German. A caller that
        needs the key rather than the evidence should send one.

        Args:
            boq_id: Target BOQ identifier.
            region: A key of ``DEFAULT_MARKUP_TEMPLATES``, or None to resolve
                it from the owning project's country.

        Returns:
            List of newly created BOQMarkup objects.

        Raises:
            HTTPException 404 if BOQ not found.
            HTTPException 409 if the BOQ is locked.
        """
        boq = await self._ensure_not_locked(boq_id)

        region_key = region.upper() if region else "DEFAULT"

        # One project lookup serving two questions: the per-project VAT
        # override, and - when the caller named no region - which national
        # stack this project's market uses. Loaded via the BOQ -> Project chain
        # so no project_id argument is needed, which is what let the older
        # public signature stay compatible.
        # ``default_vat_rate`` is a decimal-string percentage (e.g. ``"21"``).
        project_vat_override: str | None = None
        country_code: str | None = None
        project = await self.project_for_boq(boq_id)
        if project is not None:
            raw = getattr(project, "default_vat_rate", None)
            if raw is not None and str(raw).strip() != "":
                project_vat_override = str(raw).strip()
            country_code = getattr(project, "country_code", None)
            if region is None:
                region_key = region_key_for_country(country_code)
                region_key = await self._edition_region(project, region_key)

        # Where the VAT number comes from, in precedence order, and the answer
        # is recorded on the line rather than only used. A region serves many
        # countries - DACH prices Austria and Switzerland off Germany's stack -
        # so the region's line is the last resort, not the default.
        vat_rate = project_vat_override
        rate_source = "project"
        unanswered_on: str | None = None
        if vat_rate is None:
            # The tax date, not the price base: a bill priced at 2025 rates
            # for works in 2026 is taxed at 2026's rate. A bill that states no
            # tax date is taxed on its base date, exactly as before the field.
            tax_field, tax_day = tax_point(getattr(boq, "tax_date", None), getattr(boq, "base_date", None))
            seeded = await self._seeded_vat_rate(country_code, tax_day, boq_id, field=tax_field)
            vat_rate, unanswered_on = seeded.rate, seeded.unanswered_on
            rate_source = "country_seed"
        if vat_rate is None:
            rate_source = "region_template"

        # Remove existing markups, except the deductions line an import wrote.
        # It is not a markup anybody chose but the bill's own negative items
        # (detrazioni) moved off the positions, so a template replacing the
        # stack must not silently add those deductions back to the total.
        kept = [m for m in await self.markup_repo.list_for_boq(boq_id) if _is_import_deductions_line(m)]
        await self.markup_repo.delete_all_for_boq(boq_id, keep=[m.id for m in kept])

        # Create new markups from the template. The tax swap and the seeding
        # order both come from ``resolve_region_lines`` rather than being spelled
        # out here, because the methodology catalogue reads the same table and a
        # rule written twice is a rule that will be true in one place.
        new_markups: list[BOQMarkup] = []
        for entry in resolve_region_lines(region_key, vat_rate=vat_rate, country_code=country_code):
            # ``vat_override`` keeps its existing meaning: this line's rate was
            # replaced. ``vat_rate_source`` is added on tax lines only, and is
            # read off the line rather than off the decision above, because a
            # multi-levy region refuses the swap inside ``resolve_region_lines``
            # and its lines keep the market's own rates whatever was resolved.
            metadata: dict[str, object] = {}
            if entry["vat_override"]:
                metadata["vat_override"] = True
            if entry.get("threshold_amount") not in (None, ""):
                metadata["threshold_amount"] = str(entry["threshold_amount"])
            if entry.get("not_compounded"):
                metadata["not_compounded"] = True
            if entry["category"] == "tax":
                metadata["vat_rate_source"] = rate_source if entry["vat_override"] else "region_template"
                if unanswered_on is not None and not entry["vat_override"]:
                    # The region's line stood in for a day the country's own
                    # rates do not reach. Said on the line, not only in the
                    # log, so the bill itself records that its tax is a
                    # stand-in rather than a rate of that date.
                    metadata["vat_rate_unresolved_on"] = unanswered_on
            markup = BOQMarkup(
                boq_id=boq_id,
                name=str(entry["name"]),
                markup_type=str(entry.get("markup_type", "percentage")),
                category=str(entry["category"]),
                percentage=str(entry["percentage"]),
                fixed_amount=str(entry.get("fixed_amount", "0")),
                apply_to=str(entry.get("apply_to", "direct_cost")),
                sort_order=int(entry["sort_order"]),  # type: ignore[arg-type]
                is_active=True,
                metadata_=metadata,
            )
            new_markups.append(markup)

        created = await self.markup_repo.bulk_create(new_markups)
        if kept:
            await self.seat_import_deductions_first(boq_id)
            created = await self.markup_repo.list_for_boq(boq_id)

        await _safe_publish(
            "boq.markups.defaults_applied",
            {"boq_id": str(boq_id), "region": region_key, "count": len(created)},
            source_module="oe_boq",
            session=self.session,
        )

        logger.info(
            "Applied %d default markups (%s) to BOQ %s",
            len(created),
            region_key,
            boq_id,
        )
        return created

    async def seat_import_deductions_first(self, boq_id: uuid.UUID) -> None:
        """Put the import's deductions line first, so the markups after it see the net amount.

        An Italian bill (XPWE) can carry deductions (detrazioni, minori
        lavori), items with a negative amount. Positions cannot be negative, so
        the import keeps those items without a price and takes their sum off
        with one fixed line (see ``_persist_import_deductions`` in the router).
        Percentage markups belong on the net amount, works less deductions.
        The cascade is not changed for that: ``subtotal`` and ``cumulative``
        already mean direct cost plus every preceding line, so with the
        deductions line first they are taken on the net amount.

        ``direct_cost`` is the one base that cannot see the deductions line.
        The first bill-wide line after it, when it is a percentage on
        ``direct_cost``, is moved to ``subtotal``: with nothing but the
        deductions in front of it the two bases differ by exactly the
        deductions, so the change gives the net base and nothing else. A
        ``direct_cost`` line further down is left alone, because ``subtotal``
        there would also take in the lines above it; the markup panel tells the
        user about those instead of rewriting them.
        """
        markups = await self.markup_repo.list_for_boq(boq_id)
        deductions = next((m for m in markups if _is_import_deductions_line(m)), None)
        if deductions is None:
            return
        ordered = [deductions, *(m for m in markups if m.id != deductions.id)]
        for index, markup in enumerate(ordered):
            if markup.sort_order != index:
                await self.markup_repo.update_fields(markup.id, sort_order=index)
        following = next((m for m in ordered[1:] if m.scope_position_id is None), None)
        if (
            following is not None
            and (following.markup_type or "percentage").lower() == "percentage"
            and (following.apply_to or "direct_cost").lower() == "direct_cost"
        ):
            await self.markup_repo.update_fields(following.id, apply_to="subtotal")

    # ── Recalculate rates ─────────────────────────────────────────────────

    async def recalculate_rates(self, boq_id: uuid.UUID) -> dict[str, int]:
        """Recalculate unit_rates for all positions from their resource breakdowns.

        For each position that has ``metadata_.resources``, the unit_rate is
        recomputed as Σ(resource.quantity × resource.unit_rate) - the
        per-unit norm convention shared with :meth:`update_position`. The
        position total is then ``position.quantity × unit_rate`` (BUG-B-004:
        the two paths previously disagreed by a factor of qty² - recalc used
        ``total = resource_sum × qty`` while ``unit_rate = resource_sum``, and
        also floored qty at 1.0).  Both now derive identical values for the
        same resources + quantity.

        Args:
            boq_id: The BOQ whose positions should be recalculated.

        Returns:
            Dict with ``updated``, ``skipped``, and ``total`` counts.
        """
        # Ensure the BOQ exists and is not locked
        await self._ensure_not_locked(boq_id)

        positions = await self.position_repo.list_all_for_boq(boq_id)

        # BUG-B-003: snapshot every attribute we need BEFORE mutating
        # anything, so each iteration rebases on the values the loop started
        # from rather than reloading a row an earlier iteration rewrote, which
        # raises MissingGreenlet (only reproduced with ≥2 resource-loaded
        # positions).
        snapshots: list[tuple[uuid.UUID, list[dict[str, Any]], str | None, str]] = []
        for pos in positions:
            meta = pos.metadata_ or {}
            resources = meta.get("resources") or []
            resources = [r for r in resources if isinstance(r, dict)]
            snapshots.append((pos.id, resources, pos.quantity, resource_basis(meta)))

        # Resolve the project FX table once so foreign-currency resources are
        # converted to the project BASE currency before summing, exactly as
        # ``update_position`` does. Best-effort: a lookup failure returns
        # ("", {}) so the derivation degrades to a raw sum rather than a 500.
        fx_base_ccy, fx_map = await self._resolve_project_fx(boq_id)

        updated = 0
        skipped = 0
        for pos_id, resources, pos_qty_raw, basis in snapshots:
            if resources:
                # Per-unit norm: unit_rate = Σ(r.qty × r.rate in base), NO
                # division by position quantity (mirrors update_position);
                # rows entered for the whole position divide by it (#555).
                # Each resource is converted from its own currency to the
                # project base before summing so the stored rate never blends
                # currencies (Issue #88 / #157).
                new_unit_rate = _derived_unit_rate_str(
                    resources, {BASIS_KEY: basis}, pos_qty_raw, fx_map, fx_base_ccy or ""
                )
                if _to_decimal(new_unit_rate) > 0:
                    new_total = _compute_total(pos_qty_raw, new_unit_rate)
                    await self.position_repo.update_fields(
                        pos_id,
                        unit_rate=new_unit_rate,
                        total=new_total,
                    )
                    updated += 1
                    continue
            skipped += 1

        await self.session.flush()
        return {"updated": updated, "skipped": skipped, "total": len(positions)}

    # ── Duplicate operations ─────────────────────────────────────────────

    async def duplicate_boq(self, boq_id: uuid.UUID) -> BOQ:
        """Deep-copy a BOQ with all positions and markups.

        Creates a new BOQ named ``<original> (Copy)`` under the same project.
        All positions and markups receive fresh UUIDs; parent_id references
        within positions are re-mapped to the corresponding new IDs.

        Args:
            boq_id: Source BOQ to duplicate.

        Returns:
            The newly created BOQ copy.

        Raises:
            HTTPException 404 if source BOQ not found.
        """
        source_boq = await self.get_boq(boq_id)
        # Eagerly capture all source attributes to avoid MissingGreenlet
        source_project_id = source_boq.project_id
        source_name = source_boq.name
        source_description = source_boq.description
        source_base_date = source_boq.base_date
        source_tax_date = source_boq.tax_date
        source_metadata = dict(source_boq.metadata_) if source_boq.metadata_ else {}
        # A copy is not the source's formal revision; only "Create revision" numbers one.
        source_metadata.pop("revision", None)
        # Issue #435: a revision or scenario of a variation request's bill is
        # still that request's bill. Dropping the link here would quietly turn
        # the copy into a bill of the project at large - it would appear in the
        # project's bill register and become a candidate for the change-order
        # writeback, which is the laundering this column exists to prevent. It
        # is NULL on every project bill, so the copy of one is unaffected.
        # Plain attribute access, not getattr with a default: a silent None is
        # exactly the laundering described above, and it is what a rename or a
        # dropped column would produce. Let it raise instead.
        source_variation_request_id = source_boq.variation_request_id

        # Create the new BOQ shell
        new_boq = BOQ(
            project_id=source_project_id,
            name=f"{source_name} (Copy)",
            description=source_description,
            base_date=source_base_date,
            tax_date=source_tax_date,
            status="draft",
            variation_request_id=source_variation_request_id,
            metadata_=source_metadata,
        )
        new_boq = await self.boq_repo.create(new_boq)
        # Eagerly capture ID to avoid MissingGreenlet if session expires attributes
        new_boq_id = new_boq.id

        # Copy positions - first pass: create all with old parent_id recorded
        positions = await self.position_repo.list_all_for_boq(boq_id)
        old_to_new: dict[uuid.UUID, uuid.UUID] = {}

        # Eagerly capture all attributes from source positions BEFORE any
        # flush/bulk_create that may expire the ORM objects (MissingGreenlet fix).
        captured_positions: list[dict] = []
        new_positions: list[Position] = []
        # Issue #593: linked occurrences live in one bill, so the copy gets
        # groups of its own with the same members.
        peer_groups: dict[uuid.UUID, uuid.UUID] = {}
        # Each copy names the line it descends from (``branch_diff.LINEAGE_KEY``),
        # so a revision can be told apart from new work. Of two source lines with
        # the same origin only the first keeps it; the second is a line of its own.
        lineage_used: set[str] = set()
        for pos in positions:
            pos_id = pos.id
            pos_peer_group: uuid.UUID | None = None
            if getattr(pos, "link_role", None) == PEER and pos.link_group_id is not None:
                pos_peer_group = peer_groups.setdefault(pos.link_group_id, uuid.uuid4())
            pos_parent_id = pos.parent_id
            pos_ordinal = pos.ordinal
            pos_description = pos.description
            pos_unit = pos.unit
            pos_quantity = pos.quantity
            pos_unit_rate = pos.unit_rate
            pos_total = pos.total
            pos_classification = dict(pos.classification) if pos.classification else {}
            pos_source = pos.source
            pos_confidence = pos.confidence
            pos_cad_element_ids = list(pos.cad_element_ids) if pos.cad_element_ids else []
            # Issue #347: preserve the owning BIM model on the revision copy so
            # its BIM links resolve against the same model as the baseline.
            pos_cad_model_id = getattr(pos, "cad_model_id", None)
            pos_metadata = dict(pos.metadata_) if pos.metadata_ else {}
            pos_lineage = lineage_of(pos_metadata, pos_id)
            if pos_lineage in lineage_used:
                pos_lineage = str(pos_id)
            lineage_used.add(pos_lineage)
            pos_metadata[LINEAGE_KEY] = pos_lineage
            pos_sort_order = pos.sort_order
            # Preserve the reusable code (Issue #127) so a duplicated BOQ -
            # the canonical baseline→revision path via create-revision -
            # keeps a STABLE per-line identity. compare_boqs pairs lines by
            # ``reference_code`` first; without this every revision line
            # would look "added/removed" instead of "changed". The new BOQ
            # is its own scope, so copying the code can never collide. The
            # cross-position link group (link_group_id / link_role) is
            # DELIBERATELY NOT carried: a revision instance must not follow
            # the original BOQ's master definition.
            pos_reference_code = getattr(pos, "reference_code", None)
            # Issue #457: a revision of a bill is still priced from the same
            # norms, and the revision is where the outturn comparison is most
            # often read from.
            pos_norm_id, pos_norm_work_key = _norm_provenance_of_copy(pos, pos_metadata)

            captured_positions.append({"id": pos_id, "parent_id": pos_parent_id})

            new_pos = Position(
                boq_id=new_boq_id,
                parent_id=None,  # will be remapped after insert
                ordinal=pos_ordinal,
                description=pos_description,
                unit=pos_unit,
                quantity=pos_quantity,
                unit_rate=pos_unit_rate,
                total=pos_total,
                classification=pos_classification,
                source=pos_source,
                confidence=pos_confidence,
                cad_element_ids=pos_cad_element_ids,
                cad_model_id=pos_cad_model_id,
                norm_id=pos_norm_id,
                norm_work_key=pos_norm_work_key,
                image_document_id=getattr(pos, "image_document_id", None),
                validation_status="pending",
                reference_code=pos_reference_code,
                link_group_id=pos_peer_group,
                link_role=PEER if pos_peer_group is not None else None,
                metadata_=pos_metadata,
                sort_order=pos_sort_order,
            )
            new_positions.append(new_pos)

        created_positions = await self.position_repo.bulk_create(new_positions)

        # Build old→new ID mapping - eagerly capture new IDs before they expire
        new_ids: list[uuid.UUID] = [p.id for p in created_positions]
        for cap, new_id in zip(captured_positions, new_ids, strict=False):
            old_to_new[cap["id"]] = new_id

        # Second pass: remap parent_id references using captured data
        for cap, new_id in zip(captured_positions, new_ids, strict=False):
            if cap["parent_id"] is not None and cap["parent_id"] in old_to_new:
                await self.position_repo.update_fields(new_id, parent_id=old_to_new[cap["parent_id"]])

        # Issue #592: the live model quantity links follow their positions, so
        # a revision or branch keeps re-pulling from the model like its source.
        source_links = [self._link_snapshot(link) for link in await self.quantity_link_repo.list_for_boq(boq_id)]
        await self._copy_quantity_links(
            source_links,
            boq_id=new_boq_id,
            position_map={str(old): new for old, new in old_to_new.items()},
        )

        # Carry each position's cost vector (its cost line, or its split over
        # several) onto the copy. Cost control is a module of its own: without
        # it there is nothing to carry, and a failure here must not cost the
        # user the copy of their bill.
        try:
            from app.modules.costmodel.structure_service import copy_vectors
        except ImportError:
            copy_vectors = None
        if copy_vectors is not None:
            try:
                async with self.session.begin_nested():
                    await copy_vectors(
                        self.session,
                        project_id=source_project_id,
                        new_boq_id=new_boq_id,
                        old_to_new=old_to_new,
                    )
            except Exception:
                logger.exception("BOQ duplicate: cost vectors not copied for %s", new_boq_id)

        # Copy markups. A scoped line has to point at the COPY of the position
        # it was confined to, and an override at the COPY of the line it
        # replaces. Carrying the source bill's ids over would leave the new
        # bill quietly inheriting where the old one made an exception, which
        # reads as a working copy and prices as a different job.
        markups = await self.markup_repo.list_for_boq(boq_id)
        captured_markup_ids: list[uuid.UUID] = []
        new_markups: list[BOQMarkup] = []
        for markup in markups:
            captured_markup_ids.append(markup.id)
            new_markup = BOQMarkup(
                boq_id=new_boq_id,
                name=markup.name,
                markup_type=markup.markup_type,
                category=markup.category,
                percentage=markup.percentage,
                fixed_amount=markup.fixed_amount,
                apply_to=markup.apply_to,
                sort_order=markup.sort_order,
                is_active=markup.is_active,
                # ``old_to_new`` covers every position on the source bill, so a
                # miss here means the scope pointed off-bill already. Dropping
                # to NULL makes such a line bill-wide on the copy, which is the
                # conservative reading: the company standard, not a silent
                # dangling reference.
                scope_position_id=old_to_new.get(markup.scope_position_id) if markup.scope_position_id else None,
                overrides_id=None,  # remapped below, once the copies have ids
                metadata_=dict(markup.metadata_) if markup.metadata_ else {},
            )
            new_markups.append(new_markup)

        if new_markups:
            created_markups = await self.markup_repo.bulk_create(new_markups)
            markup_old_to_new = dict(zip(captured_markup_ids, [m.id for m in created_markups], strict=False))
            for source, copy_id in zip(markups, [m.id for m in created_markups], strict=False):
                if source.overrides_id is not None and source.overrides_id in markup_old_to_new:
                    await self.markup_repo.update_fields(
                        copy_id,
                        overrides_id=markup_old_to_new[source.overrides_id],
                    )

        await _safe_publish(
            "boq.boq.duplicated",
            {
                "source_boq_id": str(boq_id),
                "new_boq_id": str(new_boq_id),
                "project_id": str(source_project_id),
            },
            source_module="oe_boq",
            session=self.session,
        )

        logger.info("BOQ duplicated: %s -> %s", boq_id, new_boq_id)

        # Re-fetch to ensure all attributes are loaded for serialization
        return await self.get_boq(new_boq_id)

    async def create_scenario(
        self,
        boq_id: uuid.UUID,
        data: ScenarioCreate,
        *,
        actor_id: uuid.UUID | str,
    ) -> "BOQ":
        """Create a what-if scenario clone of a baseline BOQ.

        Clones the source BOQ (positions + markups) via the existing
        ``duplicate_boq`` machinery, then:

        1. Renames the clone to ``data.name``.
        2. Links it back to the baseline via ``parent_estimate_id``.
        3. Writes a ``scenario`` block into ``metadata_`` (preserving any
           existing keys the duplicate carried).
        4. If ``data.rate_factor`` is set and differs from 1.0, applies it
           to every position in the clone by delegating to the existing
           ``bulk_update_positions`` path so rounding/audit invariants fire
           identically to a manual bulk rate adjustment.
        5. Writes one activity log entry with action ``scenario.created``.

        Args:
            boq_id: Baseline BOQ to clone.
            data: Validated ScenarioCreate payload.
            actor_id: User id to attribute the log entry to.

        Returns:
            The fully loaded new scenario BOQ.

        Raises:
            HTTPException 404: Baseline BOQ not found.
        """
        # Clone the BOQ - reuse the existing deep-copy helper.
        new_boq = await self.duplicate_boq(boq_id)
        new_boq_id = new_boq.id

        # Build the scenario metadata block.
        scenario_block: dict[str, Any] = {
            "type": "what_if",
            "region": data.region,
            "rate_factor": data.rate_factor,
            "note": data.note,
            "created_from": str(boq_id),
        }

        # Preserve any metadata the duplicate already carries; just
        # set/replace the "scenario" key.
        existing_meta: dict[str, Any] = dict(new_boq.metadata_) if isinstance(new_boq.metadata_, dict) else {}
        existing_meta["scenario"] = scenario_block

        # Update: name, parent link, metadata.
        await self.boq_repo.update_fields(
            new_boq_id,
            name=data.name,
            parent_estimate_id=boq_id,
            status="draft",
            is_locked=False,
            metadata_=existing_meta,
        )

        # Apply rate factor when set and not a no-op. Chunk the ids into
        # batches that respect BulkPositionUpdate.ids' 2000-id cap - a large
        # estimate (2000+ line items) would otherwise raise a pydantic
        # ValidationError here that escapes as an opaque 500.
        if data.rate_factor is not None and data.rate_factor != 1.0:
            positions = await self.position_repo.list_all_for_boq(new_boq_id)
            if positions:
                from app.modules.boq.schemas import BulkPositionUpdate

                pos_ids = [p.id for p in positions]
                batch_size = 2000
                for start in range(0, len(pos_ids), batch_size):
                    bulk_payload = BulkPositionUpdate(
                        ids=pos_ids[start : start + batch_size],
                        rate_factor=data.rate_factor,
                    )
                    await self.bulk_update_positions(new_boq_id, bulk_payload, actor_id=actor_id)

        # Log the scenario creation - mirror the pattern used by duplicate_boq
        # callers (create_revision in the router) and bulk_update_positions.
        try:
            refreshed_for_log = await self.get_boq(new_boq_id)
            await self.log_activity(
                user_id=actor_id,
                action="scenario.created",
                target_type="boq",
                target_id=new_boq_id,
                description=f"Scenario '{data.name}' created from BOQ {boq_id}",
                project_id=refreshed_for_log.project_id,
                boq_id=new_boq_id,
                changes={
                    "created_from": str(boq_id),
                    "region": data.region,
                    "rate_factor": data.rate_factor,
                    "note": data.note,
                },
            )
        except Exception:  # noqa: BLE001 - logging must not block the return
            logger.debug("scenario.created log failed", exc_info=True)

        logger.info("Scenario '%s' created from BOQ %s -> %s", data.name, boq_id, new_boq_id)
        return await self.get_boq(new_boq_id)

    async def duplicate_position(self, position_id: uuid.UUID) -> Position:
        """Duplicate a single position within the same BOQ.

        The copy is placed immediately after the original (same parent_id,
        ordinal appended with ``.1``).

        Args:
            position_id: Source position to duplicate.

        Returns:
            The newly created position copy.

        Raises:
            HTTPException 404 if source position not found.
            HTTPException 409 if the BOQ is locked.
        """
        source = await self.position_repo.get_by_id(position_id)
        if source is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=translate("errors.position_not_found", locale=get_locale()),
            )
        # A duplicate adds a priced line (and its subtree) to the bill, so a
        # locked bill refuses it like any other position write.
        await self._ensure_boq_writable(source.boq_id)

        # Issue #127: a duplicate is a one-time clone - UNLINKED, with its
        # own fresh internal reference_code (no future propagation). It now
        # also deep-copies the source's child subtree via the shared
        # helper, and every cloned node gets a BOQ-unique ordinal so the
        # ordinal-uniqueness invariant (GAEB X83 + boq_quality) holds even
        # when the legacy ``<ordinal>.1`` collides.
        _base_ordinal = f"{source.ordinal}.1"
        if await self.position_repo.ordinal_exists(source.boq_id, _base_ordinal):
            _dup_ordinal = await self._next_free_ordinal(source.boq_id, source.ordinal)
        else:
            _dup_ordinal = _base_ordinal
        _project_id = await self.position_repo.project_id_for_boq(source.boq_id)
        _fresh_code = await self._resolve_create_reference_code(_project_id, None)
        # Issue #593: a copy of a linked occurrence is one more occurrence of
        # the same work, so it joins the group (a peer has no sub-lines).
        _peer_group = None
        if getattr(source, "link_role", None) == PEER and source.link_group_id is not None:
            if not await self.position_repo.list_children(position_id):
                _peer_group = source.link_group_id
        new_position = await self._clone_subtree(
            source,
            boq_id=source.boq_id,
            new_parent_id=source.parent_id,
            ordinal=_dup_ordinal,
            quantity=source.quantity,
            link_group_id=_peer_group,
            link_role=PEER if _peer_group is not None else None,
            reference_code=_fresh_code,
        )

        await _safe_publish(
            "boq.position.duplicated",
            {
                "source_position_id": str(position_id),
                "new_position_id": str(new_position.id),
                "boq_id": str(source.boq_id),
            },
            source_module="oe_boq",
            session=self.session,
        )

        logger.info(
            "Position duplicated: %s → %s in BOQ %s",
            position_id,
            new_position.id,
            source.boq_id,
        )
        return new_position

    # ── Issue #593: linked occurrences of a recurring line ────────────────

    async def _propagate_to_peers(
        self,
        source: Position,
        *,
        group_id: uuid.UUID,
        columns: set[str] | frozenset[str],
        meta_keys: set[str] | frozenset[str],
        target_ids: set[uuid.UUID] | None = None,
    ) -> int:
        """Send ``columns`` and ``meta_keys`` of ``source`` to the other peers of its group.

        Each target keeps its quantity and recomputes its own total; see
        :mod:`app.modules.boq.peer_lines` for what travels. A target that
        already holds the values is not written.

        Returns:
            The number of lines rewritten.
        """
        src = {f: copy.deepcopy(getattr(source, f, None)) for f in PEER_FIELDS}
        src_meta = copy.deepcopy(source.metadata_ if isinstance(source.metadata_, dict) else {})
        src_id, src_boq_id = source.id, source.boq_id
        group = await self.position_repo.list_link_group(group_id, lock_except=src_id)
        snap = [
            {
                "id": g.id,
                "role": g.link_role,
                "boq_id": g.boq_id,
                "ordinal": g.ordinal,
                "quantity": g.quantity,
                "unit_rate": g.unit_rate,
                "version": int(g.version or 0),
                "values": {f: getattr(g, f, None) for f in PEER_FIELDS},
                "meta": copy.deepcopy(g.metadata_) if isinstance(g.metadata_, dict) else {},
            }
            for g in group
        ]
        count = 0
        for s in snap:
            if s["id"] == src_id or s["role"] != PEER or s["boq_id"] != src_boq_id:
                continue
            if target_ids is not None and s["id"] not in target_ids:
                continue
            upd: dict[str, Any] = {}
            for f in columns:
                same = same_rate(s["values"][f], src[f]) if f == "unit_rate" else s["values"][f] == src[f]
                if not same:
                    upd[f] = copy.deepcopy(src[f])
            if meta_keys:
                new_meta = peer_metadata(s["meta"], src_meta, meta_keys, s["quantity"])
                if new_meta != s["meta"]:
                    upd["metadata_"] = new_meta
            if not upd:
                continue
            upd["total"] = _compute_total(s["quantity"], upd.get("unit_rate", s["unit_rate"]))
            upd["version"] = s["version"] + 1
            await self.position_repo.update_fields(s["id"], **upd)
            count += 1
            await _safe_publish(
                "boq.position.updated",
                {
                    "position_id": str(s["id"]),
                    "boq_id": str(s["boq_id"]),
                    "ordinal": s["ordinal"],
                    "changes": {"propagated_from": str(src_id)},
                    "kind": "peer_propagation",
                },
                source_module="oe_boq",
                session=self.session,
            )
        if count:
            await self.session.flush()
        return count

    async def link_peer_lines(
        self,
        boq_id: uuid.UUID,
        ids: Sequence[uuid.UUID],
        source_id: uuid.UUID,
        *,
        actor_id: uuid.UUID | None = None,
    ) -> dict[str, Any]:
        """Link lines of one bill as occurrences of the same work.

        The lines take the definition of ``source_id`` (description, unit,
        rate, classification, resources, cost item) and keep their own
        quantity, model elements, measurements and reference code. When the
        source already belongs to a peer group the lines join it, which is how
        a detached occurrence is reconnected.

        Raises:
            HTTPException 404: a line is not in this bill.
            HTTPException 409: the bill is locked, or a line belongs to a
                master/instance group or to another peer group.
            HTTPException 422: a section, a line with sub-lines, a unit other
                than the source's, or more than ``MAX_PEER_LINK_IDS`` lines.
        """
        await self._ensure_boq_writable(boq_id)
        wanted = list(dict.fromkeys([source_id, *ids]))
        if len(wanted) > MAX_PEER_LINK_IDS:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"At most {MAX_PEER_LINK_IDS} lines can be linked at once.",
            )
        rows = {r.id: r for r in await self.position_repo.list_by_ids(wanted)}
        for pid in wanted:
            row = rows.get(pid)
            if row is None or row.boq_id != boq_id:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Position {pid} not found in BOQ {boq_id}",
                )
        source = rows[source_id]
        source_group = source.link_group_id if source.link_role == PEER else None
        parents = set(
            (await self.session.execute(select(Position.parent_id).where(Position.parent_id.in_(wanted)).distinct()))
            .scalars()
            .all()
        )
        for pid in wanted:
            row = rows[pid]
            if _is_section(row) or pid in parents:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=f"Line {row.ordinal} is a section or has sub-lines; only single lines can be linked.",
                )
            if row.link_role in ("master", "instance") and row.link_group_id is not None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Line {row.ordinal} follows a shared code; unlink it before linking it here.",
                )
            if row.link_role == PEER and row.link_group_id is not None and row.link_group_id != source_group:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Line {row.ordinal} is already linked to other lines; unlink it first.",
                )
            if not same_unit(row.unit, source.unit):
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=f"Line {row.ordinal} is measured in '{row.unit}', not '{source.unit}'.",
                )
        joining = {
            pid
            for pid in wanted
            if pid != source_id and (source_group is None or rows[pid].link_group_id != source_group)
        }
        if not joining:
            return {"link_group_id": source_group, "linked": 0, "member_count": 0}
        group_id = source_group or uuid.uuid4()
        if source_group is None:
            await self.position_repo.update_fields(
                source_id, link_group_id=group_id, link_role=PEER, version=int(source.version or 0) + 1
            )
        for pid in joining:
            await self.position_repo.update_fields(
                pid, link_group_id=group_id, link_role=PEER, version=int(rows[pid].version or 0) + 1
            )
        await self.session.flush()
        source = await self.position_repo.get_by_id(source_id) or source
        await self._propagate_to_peers(
            source,
            group_id=group_id,
            columns=set(PEER_FIELDS),
            meta_keys=PEER_META_KEYS,
            target_ids=joining,
        )
        member_count = len(await self.position_repo.list_link_group(group_id))
        if actor_id is not None:
            try:
                await self.log_activity(
                    user_id=actor_id,
                    action="position.peers_linked",
                    target_type="position",
                    description=f"Linked {len(joining)} occurrence(s) to line {source.ordinal}",
                    project_id=await self.position_repo.project_id_for_boq(boq_id),
                    boq_id=boq_id,
                    target_id=source_id,
                    changes={"ids": sorted(str(i) for i in joining)},
                    metadata_={"link_group_id": str(group_id)},
                )
            except Exception:  # noqa: BLE001 - best-effort
                logger.debug("Activity-log for peer link failed", exc_info=True)
        return {"link_group_id": group_id, "linked": len(joining), "member_count": member_count}

    async def _dissolve_lone_peer_groups(self, group_ids: set[uuid.UUID]) -> None:
        """A peer group left with one line is no group: clear that line's link."""
        for gid in group_ids:
            members = [m for m in await self.position_repo.list_link_group(gid) if m.link_role == PEER]
            if len(members) == 1:
                await self.position_repo.update_fields(members[0].id, link_group_id=None, link_role=None)

    async def _dissolve_lone_peer_groups_in_bill(self, boq_id: uuid.UUID) -> None:
        """Clear the link of every peer left alone in its group in one bill (after a delete)."""
        from sqlalchemy import func

        stmt = (
            select(Position.link_group_id)
            .where(Position.boq_id == boq_id, Position.link_role == PEER, Position.link_group_id.is_not(None))
            .group_by(Position.link_group_id)
            .having(func.count(Position.id) == 1)
        )
        lone = {gid for gid in (await self.session.execute(stmt)).scalars().all() if gid is not None}
        if lone:
            await self._dissolve_lone_peer_groups(lone)

    # ── Issue #127: explicit link management ──────────────────────────────

    async def unlink_position(
        self,
        position_id: uuid.UUID,
        *,
        actor_id: uuid.UUID | None = None,
    ) -> Position:
        """Detach a position from its reuse group without changing values.

        The position keeps its current definition + ``reference_code``
        (still referenceable) but stops following the master. If the
        position WAS the master, the oldest remaining instance is promoted
        (or the group dissolved when it was the last member) so no
        instance is ever orphaned.

        Raises:
            HTTPException 404: Position not found.
            HTTPException 409: BOQ is locked.
            HTTPException 422: Position is not part of a link group.
        """
        position = await self.position_repo.get_by_id(position_id)
        if position is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=translate("errors.position_not_found", locale=get_locale()),
            )
        await self._ensure_not_locked(position.boq_id)

        group_id = getattr(position, "link_group_id", None)
        role = getattr(position, "link_role", None)
        if group_id is None or role is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Position is not part of a linked-code group.",
            )

        # Capture everything we need from ``position`` BEFORE the unlink
        # rewrites its link fields, then re-fetch a live instance afterwards
        # rather than reloading attributes in place (MissingGreenlet). The
        # values below describe the position as it was while still a group
        # member, which is what the activity-log and response report.
        _pos_version = int(getattr(position, "version", 0) or 0)
        _pos_boq_id = position.boq_id
        _pos_ordinal = position.ordinal
        _pos_ref_code = getattr(position, "reference_code", None)

        # If this is the master, promote a survivor first so instances
        # don't dangle.
        if role == "master":
            try:
                group = await self.position_repo.list_link_group(group_id)
                survivors = [p for p in group if p.id != position_id]
                await self._hand_over_link_group(survivors)
            except Exception:  # noqa: BLE001 - never block the unlink
                logger.exception(
                    "Survivor-promotion failed unlinking master %s",
                    position_id,
                )

        await self.position_repo.update_fields(
            position_id,
            link_group_id=None,
            link_role=None,
            version=_pos_version + 1,
        )
        if role == PEER:
            await self._dissolve_lone_peer_groups({group_id})
        await self.session.flush()
        # Re-fetch the position so the return value + router serialization
        # (``_position_to_response``) report the unlinked state written above.
        live_position = await self.position_repo.get_by_id(position_id)
        if live_position is not None:
            position = live_position

        await _safe_publish(
            "boq.position.updated",
            {
                "position_id": str(position_id),
                "boq_id": str(_pos_boq_id),
                "ordinal": _pos_ordinal,
                "changes": {"unlinked": True},
                "kind": "linked_position_unlinked",
            },
            source_module="oe_boq",
            session=self.session,
        )
        if actor_id is not None:
            try:
                _proj_id: uuid.UUID | None = None
                try:
                    _b = await self.get_boq(_pos_boq_id)
                    _proj_id = _b.project_id
                except Exception:  # noqa: BLE001
                    _proj_id = None
                await self.log_activity(
                    user_id=actor_id,
                    action="position.unlinked",
                    target_type="position",
                    description=(f"Unlinked position {_pos_ordinal} from code '{_pos_ref_code}'"),
                    project_id=_proj_id,
                    boq_id=_pos_boq_id,
                    target_id=position_id,
                    metadata_={"link_group_id": str(group_id)},
                )
            except Exception:  # noqa: BLE001 - best-effort
                logger.debug("Activity-log for unlink failed", exc_info=True)

        return position

    async def list_links(self, position_id: uuid.UUID) -> "PositionLinksResponse":
        """Return the reuse group for a position's ``reference_code``.

        Lists every position that shares the code across the WHOLE project
        (not just one BOQ), identifies the master, and reports counts. A
        standalone position (code used once) returns ``linked=False`` with
        itself as the only member.

        Raises:
            HTTPException 404: Position not found.
        """
        from app.modules.boq.schemas import (
            LinkedPositionInfo,
            PositionLinksResponse,
        )

        position = await self.position_repo.get_by_id(position_id)
        if position is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=translate("errors.position_not_found", locale=get_locale()),
            )

        ref_code = getattr(position, "reference_code", None)
        group_id = getattr(position, "link_group_id", None)

        members_src: list[Position]
        master_id: uuid.UUID | None = None
        if group_id is not None:
            members_src = await self.position_repo.list_link_group(group_id)
            for m in members_src:
                if getattr(m, "link_role", None) == "master":
                    master_id = m.id
                    break
        else:
            # Standalone: the code may still be reused elsewhere in the
            # project under different (e.g. copy) rows - surface every row
            # in the project carrying the same code so the UI can show
            # "this code is used N times".
            project_id = await self.position_repo.project_id_for_boq(position.boq_id)
            if ref_code and project_id is not None:
                master = await self.position_repo.find_master_by_reference_code(project_id, ref_code)
                if master is not None and master.link_group_id is not None:
                    members_src = await self.position_repo.list_link_group(master.link_group_id)
                    group_id = master.link_group_id
                    for m in members_src:
                        if getattr(m, "link_role", None) == "master":
                            master_id = m.id
                            break
                else:
                    members_src = [position]
            else:
                members_src = [position]

        def _info(p: Position) -> LinkedPositionInfo:
            return LinkedPositionInfo(
                id=p.id,
                boq_id=p.boq_id,
                ordinal=p.ordinal,
                description=p.description,
                quantity=Decimal(str(_str_to_float(p.quantity))),
                total=Decimal(str(_str_to_float(p.total))),
                link_role=getattr(p, "link_role", None),
                is_master=(p.id == master_id),
            )

        members = [_info(p) for p in members_src]
        instance_count = sum(1 for p in members_src if getattr(p, "link_role", None) == "instance")
        peer_count = sum(1 for p in members_src if getattr(p, "link_role", None) == PEER)
        return PositionLinksResponse(
            reference_code=ref_code,
            link_group_id=group_id,
            linked=len(members_src) > 1,
            master_id=master_id,
            total_count=len(members_src),
            instance_count=instance_count,
            peer_count=peer_count,
            members=members,
        )

    async def find_resource_by_code(
        self,
        project_id: uuid.UUID,
        code: str,
    ) -> ResourceCodeLookupResponse:
        """Find the first existing resource in a project that uses ``code``.

        Issue #133. Resource codes live in
        ``Position.metadata.resources[].code`` (JSON - no SQL column), so
        we scan every position of the project oldest-first and return the
        first match's reusable *definition* (name / type / unit /
        unit_rate / currency) plus where it was found. The quantity is
        deliberately excluded - it is always per-instance (same contract
        as #127 position reuse). Returns ``found=False`` when the code is
        unused anywhere in the project.
        """
        norm = (code or "").strip()
        if not norm:
            return ResourceCodeLookupResponse(found=False, code="")
        norm_cf = norm.casefold()

        positions = await self.position_repo.list_for_project(project_id)
        for pos in positions:
            meta = pos.metadata_ if isinstance(pos.metadata_, dict) else None
            if not meta:
                continue
            resources = meta.get("resources")
            if not isinstance(resources, list):
                continue
            for r in resources:
                if not isinstance(r, dict):
                    continue
                r_code = str(r.get("code") or "").strip()
                if not r_code or r_code.casefold() != norm_cf:
                    continue
                # Issue #133 - a coded resource imported from a catalogue /
                # variant / match flow often stores its human label under
                # ``description`` (or a composed variant name) with a blank
                # ``name``. Fall back through those, and finally to the code
                # itself, so the "insert existing" path always receives a
                # usable name and never silently drops the resource.
                _disp = (
                    str(r.get("name") or "").strip()
                    or str(r.get("description") or "").strip()
                    or str(r.get("resource_name") or "").strip()
                    or r_code
                )
                return ResourceCodeLookupResponse(
                    found=True,
                    code=r_code,
                    match=ResourceCodeMatch(
                        code=r_code,
                        name=_disp,
                        type=str(r.get("type") or ""),
                        unit=str(r.get("unit") or ""),
                        unit_rate=_str_to_float(r.get("unit_rate")),
                        currency=str(r.get("currency") or ""),
                        position_id=str(pos.id),
                        position_ordinal=str(pos.ordinal or ""),
                        position_description=str(pos.description or ""),
                    ),
                )
        return ResourceCodeLookupResponse(found=False, code=norm)

    @staticmethod
    def _resource_def_changed(
        before: list[dict[str, Any]] | None,
        after: list[dict[str, Any]] | None,
    ) -> dict[str, dict[str, Any]]:
        """Return ``{code: {field: new_value}}`` for resources whose
        DEFINITION fields changed between two ``metadata.resources`` lists.

        Issue #133. Only coded resources participate (a blank code is
        un-shareable). Quantity / total are intentionally excluded - they
        are per-instance and must never propagate. Matched positionally
        first (the common in-place edit), then by code so a re-order does
        not produce spurious diffs.
        """
        if not isinstance(after, list):
            return {}
        before_by_code: dict[str, dict[str, Any]] = {}
        for r in before or []:
            if isinstance(r, dict):
                c = str(r.get("code") or "").strip()
                if c:
                    before_by_code.setdefault(c, r)
        changed: dict[str, dict[str, Any]] = {}
        for idx, r in enumerate(after):
            if not isinstance(r, dict):
                continue
            code = str(r.get("code") or "").strip()
            if not code:
                continue
            prev: dict[str, Any] | None = None
            if (
                isinstance(before, list)
                and idx < len(before)
                and isinstance(before[idx], dict)
                and str(before[idx].get("code") or "").strip() == code
            ):
                prev = before[idx]
            else:
                prev = before_by_code.get(code)
            delta: dict[str, Any] = {}
            for f in _RESOURCE_DEFINITION_FIELDS:
                new_v = r.get(f)
                old_v = prev.get(f) if isinstance(prev, dict) else None
                if not _same_resource_value(f, old_v, new_v):
                    delta[f] = new_v
            if delta:
                changed[code] = delta
        return changed

    async def _propagate_resource_definitions(
        self,
        *,
        editor_position: Position,
        changed_by_code: dict[str, dict[str, Any]],
        actor_id: uuid.UUID | None,
        locked_skips: _LockedSkips | None = None,
    ) -> int:
        """Issue #133 - fan a master resource's definition edit out to the
        linked resource instances across the project.

        A carrier in a LOCKED bill is left as it is and, when ``locked_skips``
        is given, recorded there, so the edit's response can name it.

        ``editor_position`` is the just-saved position. For each changed
        resource ``code`` it only propagates when ``editor_position`` holds
        the MASTER definition (the OLDEST position carrying that code -
        same canonical rule as ``find_resource_by_code``). Other positions'
        resources with the same code receive the changed DEFINITION fields
        and have their ``total`` recomputed against THEIR OWN quantity
        (never the master's). A target resource the user explicitly
        diverged (``_code_overridden`` truthy) is left untouched and not
        re-linked silently (the architecture guide: AI-augmented, human-confirmed).

        Only the positions that may carry one of the codes are read, as plain
        rows; the rewritten ones are written by ``update_many`` (a plain UPDATE
        per row, one flush, see its docstring for why not an executemany) and
        announced by one ``boq.positions.resource_propagated`` event. It used to
        be an ORM load of the whole project plus an UPDATE and an event per
        rewritten row, and an event here is not cheap: every subscriber opens
        a session of its own.

        Returns the number of resource instances updated. Best-effort -
        never raises (a propagation hiccup must not fail the user's PATCH).
        """
        if not changed_by_code:
            return 0
        try:
            project_id = await self.position_repo.project_id_for_boq(editor_position.boq_id)
            if project_id is None:
                return 0
            # Capture editor identity NOW so the loop below can skip the
            # editor's own row without re-reading it mid-propagation, where a
            # reload raises MissingGreenlet.
            editor_id = editor_position.id
            editor_boq_id = editor_position.boq_id
            # Resolve the project FX table once so each instance's derived
            # unit_rate converts foreign-currency resources into the project
            # BASE currency before summing, exactly as update_position and
            # recalculate_rates do (Issue #88 / #157). Best-effort: a lookup
            # failure returns ("", {}) so the rollup degrades to a raw sum
            # rather than blending currencies into the stored rate.
            fx_base_ccy, fx_map = await self._resolve_project_fx_by_project(project_id)
            # Oldest-first - the FIRST carrier of a code is its master. The
            # rows are narrowed in SQL to those that may carry one of the codes;
            # ``_has_code`` below still makes the exact match, so a row the
            # narrowing keeps without cause changes nothing.
            positions = await self.position_repo.list_resource_carrier_rows(project_id, changed_by_code)

            # ── Snapshot EVERY position into plain values BEFORE any write, so
            # the rollup below reads one consistent view of the project and
            # never reloads a row an earlier iteration rewrote, which would
            # raise MissingGreenlet. (Same shape as #127 - see ``_grp_snap``.)
            def _snapshot(rows: Iterable[Any]) -> list[dict[str, Any]]:
                return [
                    {
                        "id": p.id,
                        "boq_id": p.boq_id,
                        "ordinal": p.ordinal,
                        "quantity": p.quantity,
                        "version": int(p.version or 0),
                        "meta": (dict(p.meta) if isinstance(p.meta, dict) else {}),
                    }
                    for p in rows
                ]

            snap = _snapshot(positions)

            def _has_code(meta: dict[str, Any], code: str) -> bool:
                res = meta.get("resources")
                if not isinstance(res, list):
                    return False
                return any(
                    isinstance(rr, dict) and str(rr.get("code") or "").strip().casefold() == code.casefold()
                    for rr in res
                )

            # Resolve which of the changed codes this editor actually owns
            # (it must be the OLDEST carrier - first in the snapshot order).
            owned_codes: set[str] = set()
            for code in changed_by_code:
                for s in snap:
                    if _has_code(s["meta"], code):
                        if s["id"] == editor_id:
                            owned_codes.add(code)
                        break  # first carrier decides ownership
            if not owned_codes:
                return 0
            owned_cf = {c.casefold() for c in owned_codes}
            # Read the lines about to be rewritten again under a lock: one of
            # them may be in the middle of somebody else's save.
            carriers = [
                s["id"] for s in snap if s["id"] != editor_id and any(_has_code(s["meta"], c) for c in owned_codes)
            ]
            if not carriers:
                return 0
            snap = _snapshot(
                await self.position_repo.list_resource_carrier_rows(project_id, owned_codes, lock_ids=carriers)
            )
            # The locked bills among the other carriers of an owned code. The
            # editor's own bill passed the lock guard before this was reached.
            locked_bills = await self._locked_bills_among(
                {
                    s["boq_id"]
                    for s in snap
                    if s["boq_id"] != editor_boq_id and any(_has_code(s["meta"], c) for c in owned_codes)
                }
            )

            updated = 0
            affected_boqs: set[uuid.UUID] = set()
            writes: list[dict[str, Any]] = []
            positions_by_boq: dict[str, list[str]] = {}
            for s in snap:
                if s["id"] == editor_id:
                    continue
                meta = s["meta"]
                if not isinstance(meta, dict):
                    continue
                res_raw = meta.get("resources")
                if not isinstance(res_raw, list):
                    continue
                new_res: list[Any] = [dict(r) if isinstance(r, dict) else r for r in res_raw]
                touched = False
                for r in new_res:
                    if not isinstance(r, dict):
                        continue
                    rc = str(r.get("code") or "").strip()
                    if not rc or rc.casefold() not in owned_cf:
                        continue
                    # Honour an explicit user divergence - never silently
                    # overwrite an instance the user customised.
                    if r.get("_code_overridden"):
                        continue
                    delta = None
                    for c, d in changed_by_code.items():
                        if c.casefold() == rc.casefold():
                            delta = d
                            break
                    if not delta:
                        continue
                    # A line that already holds the new values (a linked
                    # occurrence the peer pass just rewrote) is not counted again.
                    if all(_same_resource_value(f, r.get(f), v) for f, v in delta.items()):
                        continue
                    for f, v in delta.items():
                        r[f] = v
                    # Recompute THIS resource's total against ITS OWN qty.
                    r["total"] = float(_resource_line_total(r.get("quantity"), r.get("unit_rate")))
                    touched = True
                if not touched:
                    continue
                if s["boq_id"] in locked_bills:
                    # Would have changed, but the bill is approved: leave it.
                    if locked_skips is not None:
                        locked_skips.add(s["id"], s["boq_id"], locked_bills[s["boq_id"]])
                    continue
                new_meta = dict(meta)
                new_meta["resources"] = new_res
                # Recompute the position's derived unit_rate from resources.
                # Each resource is converted from its own currency to the
                # project base via the FX table before summing, mirroring
                # update_position / recalculate_rates so this propagation path
                # never blends currencies into the stored rate (Issue #88 / #157).
                res_dicts = [r for r in new_res if isinstance(r, dict)]
                derived_rate = _derived_unit_rate_str(res_dicts, new_meta, s["quantity"], fx_map, fx_base_ccy or "")
                new_total = _compute_total(s["quantity"], derived_rate)
                writes.append(
                    {
                        "id": s["id"],
                        "metadata_": new_meta,
                        "unit_rate": derived_rate,
                        "total": new_total,
                        "version": s["version"] + 1,
                    }
                )
                affected_boqs.add(s["boq_id"])
                positions_by_boq.setdefault(str(s["boq_id"]), []).append(str(s["id"]))
                updated += 1

            if updated:
                await self.position_repo.update_many(writes)
                # One event for the whole fan-out, like ``bulk_created``. The
                # per-row ``boq.position.updated`` it replaces re-embedded each
                # row for search, but the embedding reads description, ordinal,
                # unit and classification, none of which this rewrites. The
                # activity log splits it back into one entry per bill touched
                # (``positions_by_boq``), so each bill's feed still shows the
                # lines that changed under it.
                await _safe_publish(
                    "boq.positions.resource_propagated",
                    {
                        "project_id": str(project_id),
                        "boq_id": str(editor_boq_id),
                        "propagated_from": str(editor_id),
                        "count": updated,
                        "changes": {
                            "resource_code_propagation": sorted(owned_codes),
                            "position_ids": [str(w["id"]) for w in writes],
                            "boq_ids": sorted(str(b) for b in affected_boqs),
                            "positions_by_boq": positions_by_boq,
                        },
                        "kind": "linked_resource_propagation",
                    },
                    source_module="oe_boq",
                    session=self.session,
                )
                if actor_id is not None:
                    try:
                        await self.log_activity(
                            user_id=actor_id,
                            action="resource.linked_propagation",
                            target_type="position",
                            description=(
                                f"Propagated resource definition "
                                f"({', '.join(sorted(owned_codes))}) to "
                                f"{updated} linked instance(s)"
                            ),
                            project_id=project_id,
                            boq_id=editor_boq_id,
                            target_id=editor_id,
                            changes={
                                "codes": sorted(owned_codes),
                                "instance_count": updated,
                            },
                        )
                    except Exception:  # noqa: BLE001 - best-effort
                        logger.debug(
                            "Activity-log for resource propagation failed",
                            exc_info=True,
                        )
            return updated
        except Exception:  # noqa: BLE001 - never break the user's PATCH
            # Report via the captured ``editor_id`` rather than reading
            # ``editor_position`` again - the failure may have come from the
            # session itself, and this handler must not raise.
            logger.exception(
                "Resource-definition propagation failed (editor %s)",
                locals().get("editor_id", "?"),
            )
            return 0

    # ── Composite reads ───────────────────────────────────────────────────

    async def get_boq_with_positions(self, boq_id: uuid.UUID) -> BOQWithPositions:
        """Get a BOQ with all its positions and computed grand total.

        ``grand_total`` here matches the list-endpoint semantics: it includes
        active markups (BUG-008 - list returned 25830, detail returned 20500
        for the same BOQ; clients flipped between the two cosmically and lost
        trust).  ``direct_cost_total`` exposes the position-sum-only figure
        for clients that need the breakdown.

        Args:
            boq_id: Target BOQ identifier.

        Returns:
            BOQWithPositions including positions list and grand_total.

        Raises:
            HTTPException 404 if BOQ not found.
        """
        # The header columns only: the BOQ entity would load every position and
        # markup through its selectin relationships, and the positions are read
        # below in sort order anyway. Together with handing those positions to
        # compute_boq_totals, a full-BOQ read decodes the positions once instead
        # of three times, which is most of its time on the event loop.
        boq = await self.boq_repo.get_header(boq_id)
        if boq is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail=translate("errors.boq_not_found", locale=get_locale())
            )
        positions = await self.position_repo.list_all_for_boq(boq_id)

        # Build position responses + count. Section headers carry no unit and
        # are excluded from money / counts, and so are the placeholder rows
        # "Add Position" creates before the estimator has typed into them.
        # ``positions`` itself keeps both: the editor renders from this list
        # and has to show the row it just asked the server to create.
        position_responses = []
        position_count = 0
        for pos in positions:
            position_responses.append(build_position_response(pos))
            if not _is_section(pos) and not is_empty_position(pos):
                position_count += 1

        # Money via the shared currency-aware path so detail matches the list
        # endpoint (BUG-008) and foreign-currency positions are converted into
        # the project base before summing (Issue #111 sibling) instead of being
        # blended at face value as the old ``_str_to_float(pos.total)`` sum did.
        totals = await self.compute_boq_totals([boq_id], positions_by_boq={boq_id: positions})
        money = totals.get(boq_id, {"direct_cost": 0.0, "markups_total": 0.0, "grand_total": 0.0})
        direct_cost = Decimal(str(money["direct_cost"]))
        markups_total = Decimal(str(money["markups_total"]))
        grand_total_with_markups = Decimal(str(money["grand_total"]))
        base_ccy = str(money.get("base_currency") or "")

        return BOQWithPositions(
            id=boq["id"],
            project_id=boq["project_id"],
            name=boq["name"],
            description=boq["description"],
            status=boq["status"],
            metadata_=boq["metadata_"],
            created_at=boq["created_at"],
            updated_at=boq["updated_at"],
            is_locked=boq["is_locked"],
            approved_by=boq["approved_by"],
            approved_at=boq["approved_at"],
            base_date=boq["base_date"],
            tax_date=boq["tax_date"],
            estimate_type=boq["estimate_type"],
            parent_estimate_id=boq["parent_estimate_id"],
            variation_request_id=boq["variation_request_id"],
            created_by=boq["created_by"],
            branch_of_id=boq["branch_of_id"],
            positions=position_responses,
            # BUG-B-001 / BUG-B-012: cents-quantised (HALF_UP) so list and
            # detail return one canonical figure.
            direct_cost_total=_round_currency(direct_cost, base_ccy),
            markups_total=_round_currency(markups_total, base_ccy),
            grand_total=_round_currency(grand_total_with_markups, base_ccy),
            position_count=position_count,
            **total_flags(money),
        )

    async def markups_on_line(self, pos: Position) -> list[BOQMarkup]:
        """The active markup lines that price ``pos``, with section overrides resolved."""
        markups = [m for m in await self.markup_repo.list_for_boq(pos.boq_id) if m.is_active]
        scoped: dict[uuid.UUID, list[BOQMarkup]] = {}
        for markup in markups:
            if markup.scope_position_id is not None:
                scoped.setdefault(markup.scope_position_id, []).append(markup)
        bill_wide = [m for m in markups if m.scope_position_id is None]
        if not scoped:
            return bill_wide
        rows = await self.session.execute(select(Position.id, Position.parent_id).where(Position.boq_id == pos.boq_id))
        parent_of = {row.id: row.parent_id for row in rows}
        return _effective_stack(bill_wide, scoped, _scope_chain(pos.id, parent_of, set(scoped)))

    async def priced_lines(self, boq_id: uuid.UUID) -> PricedBill:
        """The priced lines of a bill in the project currency, for ABC, sensitivity and risk.

        Raises:
            HTTPException 404 if BOQ not found.
        """
        header = await self.boq_repo.get_header(boq_id)
        if header is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail=translate("errors.boq_not_found", locale=get_locale())
            )
        base, fx_map = await self._resolve_project_fx(boq_id)
        audit = _TotalAudit(base, fx_map)
        lines: list[PricedLine] = []
        for pos in await self.position_repo.list_all_for_boq(boq_id):
            if not is_priced_leaf(pos):
                continue
            audit.add(pos)
            amount = _leaf_total_base_with_resources(pos, fx_map, base)
            if not amount and any(_own_currency_amounts(pos, base).values()):
                continue
            lines.append(
                PricedLine(
                    id=pos.id,
                    ordinal=pos.ordinal or "",
                    description=pos.description or "",
                    unit=pos.unit or "",
                    quantity=pos.quantity,
                    unit_rate=pos.unit_rate,
                    total=amount,
                )
            )
        return PricedBill(
            project_id=header["project_id"],
            currency=base,
            lines=lines,
            direct_cost=_round_currency(sum((line.total for line in lines), Decimal("0")), base),
            flags=audit.flags(),
        )

    async def get_boq_structured(self, boq_id: uuid.UUID) -> BOQWithSections:
        """Get a BOQ with sections, subtotals, markups, and computed totals.

        Positions are grouped into sections based on parent_id.  Positions
        without a parent that are not sections themselves appear in the
        top-level ``positions`` list.

        Args:
            boq_id: Target BOQ identifier.

        Returns:
            BOQWithSections with full hierarchical structure.

        Raises:
            HTTPException 404 if BOQ not found.
        """
        boq = await self.get_boq(boq_id)
        all_positions = await self.position_repo.list_all_for_boq(boq_id)

        # Issue #111 - resolve the project FX table once so foreign-currency
        # position totals convert into the base currency before they roll up
        # into section subtotals / Direct Cost / Grand Total. Without this the
        # export path (CSV/Excel/PDF all read get_boq_structured) summed
        # foreign totals as base - the exact defect #131 fixed in the grid.
        _fx_base, _fx_map = await self._resolve_project_fx(boq_id)

        audit = _TotalAudit(_fx_base, _fx_map)
        for pos in all_positions:
            audit.add(pos)

        def _leaf_total_base(pos: Position) -> Decimal:
            # Issue #111 (skolodi follow-up) - resource-currency-aware. A
            # position with USD-priced resources but no metadata.currency
            # must still convert into the base before it lands in the
            # section subtotal / direct cost / grand total.
            return _leaf_total_base_with_resources(pos, _fx_map, _fx_base)

        # Separate sections from items
        section_map: dict[uuid.UUID, Position] = {}
        children_map: dict[uuid.UUID, list[Position]] = {}
        ungrouped_items: list[Position] = []

        for pos in all_positions:
            if _is_section(pos):
                section_map[pos.id] = pos
                children_map.setdefault(pos.id, [])
            elif pos.parent_id is not None and pos.parent_id in section_map:
                children_map.setdefault(pos.parent_id, []).append(pos)
            elif pos.parent_id is not None:
                # Parent exists but is not a section - still group under parent
                # if parent is in section_map after full scan, handled below
                ungrouped_items.append(pos)
            else:
                ungrouped_items.append(pos)

        # Second pass: items whose parent_id was scanned later
        remaining_ungrouped: list[Position] = []
        for pos in ungrouped_items:
            if pos.parent_id is not None and pos.parent_id in section_map:
                children_map.setdefault(pos.parent_id, []).append(pos)
            else:
                remaining_ungrouped.append(pos)

        # BUG-B-010: build a child-section adjacency map so a parent
        # section's subtotal rolls up nested sub-section costs (3-4+
        # levels). A section nested under another section lands in
        # ``section_map`` as its own entry but its parent never aggregated
        # it, so the parent reported subtotal 0 while the child held the
        # money - any UI summing top-level section subtotals understated
        # the BOQ.
        child_sections: dict[uuid.UUID, list[uuid.UUID]] = {}
        for sid, spos in section_map.items():
            parent = spos.parent_id
            if parent is not None and parent in section_map:
                child_sections.setdefault(parent, []).append(sid)

        # Own-leaf subtotal (direct, non-section children only).
        own_leaf_subtotal: dict[uuid.UUID, Decimal] = {}
        for sid in section_map:
            s = Decimal("0")
            for child in children_map.get(sid, []):
                if not _is_section(child):
                    s += _leaf_total_base(child)
            own_leaf_subtotal[sid] = s

        # Rolled subtotal = own leaves + every descendant section's leaves.
        # Iterative post-order with a visited guard so already-corrupt
        # parent cycles can't spin forever.
        _rolled_cache: dict[uuid.UUID, Decimal] = {}

        def _rolled(sid: uuid.UUID, _seen: set[uuid.UUID]) -> Decimal:
            if sid in _rolled_cache:
                return _rolled_cache[sid]
            if sid in _seen:
                return own_leaf_subtotal.get(sid, Decimal("0"))
            _seen.add(sid)
            total = own_leaf_subtotal.get(sid, Decimal("0"))
            for csid in child_sections.get(sid, []):
                total += _rolled(csid, _seen)
            _rolled_cache[sid] = total
            return total

        # Build section responses
        sections: list[SectionResponse] = []
        direct_cost = Decimal("0")

        # Child sections sit directly under their parent (depth-first), however
        # late they were created; sort_order alone put them at the end.
        _ordered: list[tuple[uuid.UUID, int]] = []
        _placed: set[uuid.UUID] = set()

        def _walk(sid: uuid.UUID, depth: int) -> None:
            if sid in _placed:
                return
            _placed.add(sid)
            _ordered.append((sid, depth))
            for csid in child_sections.get(sid, []):
                _walk(csid, depth + 1)

        for sid, spos in section_map.items():
            if spos.parent_id is None or spos.parent_id not in section_map:
                _walk(sid, 0)
        for sid in section_map:  # parent cycles: keep them, never drop a section
            _walk(sid, 0)

        for section_id, _level in _ordered:
            section_pos = section_map[section_id]
            child_responses: list[PositionResponse] = []
            for child in children_map.get(section_id, []):
                child_responses.append(build_position_response(child))

            rolled = _rolled(section_id, set())
            sections.append(
                SectionResponse(
                    id=section_pos.id,
                    ordinal=section_pos.ordinal,
                    description=section_pos.description,
                    parent_id=section_pos.parent_id if section_pos.parent_id in section_map else None,
                    level=_level,
                    positions=child_responses,
                    subtotal=_round_currency(rolled, _fx_base),
                )
            )
            # direct_cost accumulates ONLY this section's own leaves so a
            # rolled parent subtotal does not double-count its children
            # (BUG-B-010 - grand total stays leaf-exact).
            direct_cost += own_leaf_subtotal[section_id]

        # Ungrouped items
        ungrouped_responses: list[PositionResponse] = []
        for pos in remaining_ungrouped:
            if not _is_section(pos):
                ungrouped_responses.append(build_position_response(pos))
                direct_cost += _leaf_total_base(pos)

        # Calculate markups
        markups_orm = await self.markup_repo.list_for_boq(boq_id)
        # The base of each line is worth printing where it is not one of the subtotals.
        line_bases: dict[int, Decimal] = {}
        shows_base = any(is_final_price(m) for m in markups_orm)
        markup_results = _calculate_markup_amounts_scoped(
            direct_cost,
            markups_orm,
            all_positions,
            _leaf_total_base,
            (await self._resolve_escalation_factors(markups_orm)).factors,
            money_step=money_quantum(_fx_base) if _fx_base else CENT,
            bases_out=line_bases,
        )

        markups_calculated: list[MarkupCalculated] = []
        markup_total = Decimal("0")
        for markup_obj, amount in markup_results:
            markups_calculated.append(
                MarkupCalculated(
                    id=markup_obj.id,
                    boq_id=markup_obj.boq_id,
                    name=markup_obj.name,
                    markup_type=markup_obj.markup_type,
                    category=markup_obj.category,
                    percentage=_str_to_float(markup_obj.percentage),
                    fixed_amount=_str_to_float(markup_obj.fixed_amount),
                    apply_to=markup_obj.apply_to,
                    sort_order=markup_obj.sort_order,
                    is_active=markup_obj.is_active,
                    scope_position_id=markup_obj.scope_position_id,
                    overrides_id=markup_obj.overrides_id,
                    metadata_=markup_obj.metadata_,
                    created_at=markup_obj.created_at,
                    updated_at=markup_obj.updated_at,
                    amount=_round_currency(amount, _fx_base),
                    base=_round_currency(line_bases[id(markup_obj)], _fx_base)
                    if shows_base and id(markup_obj) in line_bases
                    else None,
                )
            )
            markup_total += amount

        net_total = direct_cost + markup_total

        return BOQWithSections(
            id=boq.id,
            project_id=boq.project_id,
            name=boq.name,
            description=boq.description,
            status=boq.status,
            metadata_=boq.metadata_,
            created_at=boq.created_at,
            updated_at=boq.updated_at,
            is_locked=boq.is_locked,
            approved_by=boq.approved_by,
            approved_at=boq.approved_at,
            base_date=boq.base_date,
            tax_date=boq.tax_date,
            estimate_type=boq.estimate_type,
            parent_estimate_id=boq.parent_estimate_id,
            variation_request_id=boq.variation_request_id,
            created_by=boq.created_by,
            branch_of_id=boq.branch_of_id,
            sections=sections,
            positions=ungrouped_responses,
            # BUG-B-001 / BUG-B-012: snap aggregates to cents (HALF_UP) so
            # the editor matches statistics / cost-breakdown / list.
            direct_cost=_round_currency(direct_cost, _fx_base),
            markups=markups_calculated,
            net_total=_round_currency(net_total, _fx_base),
            grand_total=_round_currency(net_total, _fx_base),
            **audit.flags(_unreadable_markups(markups_orm)),
        )

    async def get_boq_structured_for_export(
        self, boq_id: uuid.UUID, embed_markups: bool | None = False
    ) -> BOQWithSections:
        """:meth:`get_boq_structured` with the unfilled placeholder rows removed.

        Every export format reads the structured payload, and none of them may
        emit a blank line: a delivered bill that carries one is a defect the
        recipient sees. The editor endpoint deliberately keeps calling
        :meth:`get_boq_structured` instead, because a row the user just created
        has to appear on screen for them to type into.

        Money is untouched. An emptied row has a zero quantity and therefore a
        zero total, so the subtotals and grand total computed over the full set
        stay correct for the narrowed one.
        """
        structured = await self.get_boq_structured(boq_id)
        structured.positions = exportable_positions(structured.positions)
        for section in structured.sections:
            section.positions = exportable_positions(section.positions)
        if embed_markups is None:
            from app.modules.boq.embedding import embed_enabled

            embed_markups = embed_enabled(structured.metadata)
        if embed_markups:
            structured = (await self.embed_markups_in_export(structured))[0].payload
        # The one place every export format reads markup names from: a risk line says which run backs it.
        from app.modules.boq.risk_contingency import export_label

        for markup in structured.markups:
            markup.name = export_label(markup.name, markup.metadata)
        return structured

    async def embed_markups_in_export(
        self, structured: BOQWithSections, *, taxes_apart: bool = False
    ) -> tuple[Any, Any]:
        """Rewrite an export payload into sale rates (issue #535). Nothing is stored.

        ``taxes_apart`` keeps tax lines out of the rates even when the bill includes them.

        Returns ``(EmbeddingResult, EmbeddingPlan)``; the plan's ``rates`` map
        lets a caller reprice another list of the same positions.
        """
        from app.modules.boq.embedding import apply_embedding, is_embedded, is_embedded_net, plan_embedding

        boq_id = structured.id
        positions = await self.position_repo.list_all_for_boq(boq_id)
        markups = await self.markup_repo.list_for_boq(boq_id)
        fx_base, fx_map = await self._resolve_project_fx(boq_id)
        plan = plan_embedding(
            positions,
            markups,
            lambda p: _leaf_total_base_with_resources(p, fx_map, fx_base),
            (await self._resolve_escalation_factors(markups)).factors,
            embeds=is_embedded_net if taxes_apart else is_embedded,
            money_step=money_quantum(fx_base) if fx_base else CENT,
        )
        return apply_embedding(structured, plan), plan

    async def get_embedding_preview(self, boq_id: uuid.UUID) -> dict[str, Any]:
        """Per-bucket factor, sale net and rounding gap of an embedded export."""
        from app.modules.boq.embedding import embed_tolerance, preview_dict

        structured = await self.get_boq_structured_for_export(boq_id)
        result, plan = await self.embed_markups_in_export(structured)
        return preview_dict(result, plan, embed_tolerance(structured.metadata))

    async def get_export_fx(
        self,
        boq_id: uuid.UUID,
    ) -> tuple[str, dict[str, str]]:
        """Public accessor for a BOQ project's ``(base_currency, fx_map)``.

        Issue #111 - the CSV / Excel exporters embed these frozen rates as
        an audit appendix so a downloaded BOQ records exactly which FX
        rates produced its base-currency totals (a later rate edit can't
        retroactively change a delivered tender).
        """
        return await self._resolve_project_fx(boq_id)

    # ── Cost breakdown ─────────────────────────────────────────────────

    async def get_cost_breakdown(self, boq_id: uuid.UUID) -> CostBreakdownResponse:
        """Compute a cost breakdown for a BOQ by resource type.

        For each position, reads ``metadata_.resources`` (list of dicts with
        keys ``type``, ``total``, ``name``, ``unit``, ``quantity``, ``unit_rate``).
        Resource costs are scaled by the position quantity and aggregated into
        categories: labor, material, machinery, equipment, subcontractor, other.

        If no resource metadata is found on any position, the full position
        total is categorised based on description keyword heuristics.

        Overhead and profit come from the BOQ's own markup lines. A BOQ with no
        markup lines has no overhead and no profit, and its grand total equals
        its direct cost. There is deliberately no default markup here.

        Args:
            boq_id: Target BOQ identifier.

        Returns:
            CostBreakdownResponse with categories, markups, and top resources.

        Raises:
            HTTPException 404 if BOQ not found.
        """
        # Only the bill's existence is needed here. ``get_boq`` proved it by
        # loading every position and markup (both ``selectin``), and both are
        # read again below, so the editor paid for them twice on every open.
        if await self.boq_repo.get_header(boq_id) is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=translate("errors.boq_not_found", locale=get_locale()),
            )
        all_positions = await self.position_repo.list_all_for_boq(boq_id)

        # Resolve the project's base currency + FX table so positions and
        # resources priced in a foreign currency are converted before they are
        # aggregated. A BOQ can legitimately hold mixed-currency positions
        # (Issue #111 path); summing their raw totals would mix e.g. EUR and USD
        # numerically. Best-effort - ("", {}) degrades to raw sums (the prior
        # behaviour) rather than failing the breakdown.
        base_currency, fx_map = await self._resolve_project_fx(boq_id)

        # Every position contributes its canonical total, the figure the grid,
        # the structured endpoint, the markup panel and the exports sum:
        # ``quantity x unit_rate`` as stored, converted into the base currency
        # (``_leaf_total_base_with_resources``). The resource rows only decide
        # how that total is split between categories.
        #
        # This used to sum ``res.quantity x res.unit_rate`` scaled by the
        # position quantity instead. That is the same number only while the
        # resource rows add up to the position's rate to the cent, and they do
        # not always: a catalogue component carries a separately rounded cost,
        # a variant default lands at a different figure, and some writers
        # store whole-position quantities on the rows. The Grand Total card,
        # which reads this endpoint, then disagreed with the grid under the
        # same label. Accumulated in Decimal so the direct cost here is the
        # cent-exact sum the structured endpoint computes.
        category_amounts: dict[str, Decimal] = {}
        category_counts: dict[str, int] = {}
        resource_totals: dict[str, Decimal] = {}  # name -> total cost
        resource_types: dict[str, str] = {}  # name -> type
        resource_positions: dict[str, set[uuid.UUID]] = {}  # name -> position ids
        direct_cost_val = Decimal("0")
        audit = _TotalAudit(base_currency, fx_map)

        def _add(cat: str, name: str, amount: Decimal, pos_id: uuid.UUID) -> None:
            category_amounts[cat] = category_amounts.get(cat, Decimal("0")) + amount
            category_counts[cat] = category_counts.get(cat, 0) + 1
            resource_totals[name] = resource_totals.get(name, Decimal("0")) + amount
            resource_types[name] = cat
            resource_positions.setdefault(name, set()).add(pos_id)

        for pos in all_positions:
            if _is_section(pos):
                continue

            pos_total_base = _leaf_total_base_with_resources(pos, fx_map, base_currency)
            direct_cost_val += pos_total_base
            audit.add(pos)
            meta = pos.metadata_ or {}
            resources = meta.get("resources")

            # Per-unit subtotal of each resource row in the base currency, used
            # as the row's WEIGHT within the position, never as money.
            shares: list[tuple[str, str, float]] = []
            if isinstance(resources, list):
                for res in resources:
                    if not isinstance(res, dict):
                        continue
                    res_qty = res.get("quantity")
                    res_rate = res.get("unit_rate")
                    if res_qty is not None and res_rate is not None:
                        weight = _str_to_float(res_qty) * _str_to_float(res_rate)
                    else:
                        weight = _str_to_float(res.get("total"))
                    if not math.isfinite(weight):
                        weight = 0.0
                    res_currency = str(res.get("currency") or "").strip().upper()
                    factor = resource_fx_factor(res_currency, base_currency, fx_map)
                    if factor is None:
                        continue
                    weight *= float(factor)
                    shares.append(
                        (
                            self._normalize_resource_category(str(res.get("type", "other")).lower()),
                            str(res.get("name", "Unknown")),
                            weight,
                        )
                    )

            weight_sum = sum(w for _, _, w in shares)
            if shares and weight_sum != 0 and math.isfinite(weight_sum):
                # Split the canonical total by each row's share. The last row
                # takes the remainder so the parts add up to the total exactly.
                allotted = Decimal("0")
                for idx, (cat, name, weight) in enumerate(shares):
                    if idx == len(shares) - 1:
                        amount = pos_total_base - allotted
                    else:
                        amount = pos_total_base * Decimal(str(weight / weight_sum))
                        allotted += amount
                    _add(cat, name, amount, pos.id)
            else:
                # No usable resource split: classify the whole position by its
                # description keywords (fast heuristic).
                cat = self._classify_position_category(pos.description)
                short_name = pos.description[:60] if pos.description else ""
                _add(cat, short_name, pos_total_base, pos.id)

        # Build categories sorted by amount descending
        categories: list[CostBreakdownCategory] = []
        for cat, amount in sorted(category_amounts.items(), key=lambda x: x[1], reverse=True):
            pct = float(amount / direct_cost_val * 100) if direct_cost_val > 0 else 0.0
            categories.append(
                CostBreakdownCategory(
                    type=cat,
                    amount=_round_currency(amount, base_currency),
                    percentage=round(pct, 1),
                    item_count=category_counts.get(cat, 0),
                )
            )

        # Markups come from the BOQ's own markup lines and from nowhere else.
        #
        # This branch used to invent a 15% overhead and a 10% profit whenever a
        # BOQ had no markup rows, and fold them into grand_total. A BOQ nobody
        # had put a markup on therefore reported direct cost times 1.25 as its
        # grand total, on the same screen where the editor showed the real
        # direct cost under the same "Grand Total" label. Two figures 25% apart,
        # both named the same thing, and the larger one was money no one had
        # entered. Never default a markup: an absent markup is zero, not a
        # typical value, and a costing screen has no business guessing margin.
        markups_orm = await self.markup_repo.list_for_boq(boq_id)
        markup_lines: list[CostBreakdownMarkup] = []
        markup_total = Decimal("0")

        if markups_orm:
            # ``direct_cost_val`` is the same canonical per-position sum the
            # scoped partition and ``get_boq_structured`` walk, so the markup
            # amounts here are the ones the editor and the exports show.
            markup_results = _calculate_markup_amounts_scoped(
                direct_cost_val,
                markups_orm,
                all_positions,
                lambda pos: _leaf_total_base_with_resources(pos, fx_map, base_currency),
                (await self._resolve_escalation_factors(markups_orm)).factors,
                money_step=money_quantum(base_currency) if base_currency else CENT,
            )
            for markup_obj, amount in markup_results:
                if markup_obj.is_active:
                    markup_lines.append(
                        CostBreakdownMarkup(
                            name=markup_obj.name,
                            percentage=_str_to_float(markup_obj.percentage),
                            amount=_round_currency(amount, base_currency),
                        )
                    )
                    markup_total += _round_currency(amount, base_currency)

        # OC-47: keep as str-serialised Decimal so openpyxl writes a clean
        # number without binary-float tails like 30695.000000000004.
        # Sum the rounded parts so direct cost + markup lines add up to the grand total to the cent.
        grand_total = _round_currency(direct_cost_val, base_currency) + markup_total

        # Top 10 resources by cost
        top_resources: list[CostBreakdownResource] = []
        for name, total_cost in sorted(resource_totals.items(), key=lambda x: x[1], reverse=True)[:10]:
            top_resources.append(
                CostBreakdownResource(
                    name=name,
                    type=resource_types.get(name, "other"),
                    total_cost=_round_currency(total_cost, base_currency),
                    positions_count=len(resource_positions.get(name, set())),
                )
            )

        return CostBreakdownResponse(
            boq_id=str(boq_id),
            # BUG-B-012: HALF_UP cents quantisation, consistent with the
            # other read endpoints' monetary rounding.
            grand_total=_round_currency(grand_total, base_currency),
            direct_cost=_round_currency(direct_cost_val, base_currency),
            categories=categories,
            markups=markup_lines,
            top_resources=top_resources,
            **audit.flags(_unreadable_markups(markups_orm)),
        )

    # ── Statistics ─────────────────────────────────────────────────────

    async def get_statistics(self, boq_id: uuid.UUID) -> BOQStatisticsResponse:
        """Compute aggregated statistics for a BOQ.

        Returns position count, section count, direct cost, grand total,
        average unit rate, completion percentage, unit breakdown, source
        breakdown, and classification coverage.

        Args:
            boq_id: Target BOQ identifier.

        Returns:
            BOQStatisticsResponse with all computed metrics.

        Raises:
            HTTPException 404 if BOQ not found.
        """
        boq = await self.get_boq(boq_id)
        all_positions = await self.position_repo.list_all_for_boq(boq_id)

        sections = [p for p in all_positions if _is_section(p)]
        # A blank row "Add Position" left behind is not a line of the bill.
        items = [p for p in all_positions if not _is_section(p) and not is_empty_position(p)]

        # Direct cost in the project base, the same conversion as the
        # structured view, the bill list and the exports.
        fx_base, fx_map = await self._resolve_project_fx(boq_id)
        base = (fx_base or "").strip().upper()

        def _leaf_amount(pos: Position) -> Decimal:
            return _leaf_total_base_with_resources(pos, fx_map, base)

        direct_cost = Decimal("0")
        rate_groups: dict[tuple[str, str], list[Decimal]] = {}
        unit_breakdown: dict[str, int] = {}
        source_breakdown: dict[str, int] = {}
        complete_count = 0
        classified_count = 0

        audit = _TotalAudit(base, fx_map)
        for pos in items:
            audit.add(pos)
            direct_cost += _leaf_amount(pos)

            rate = _str_to_float(pos.unit_rate)
            qty = _str_to_float(pos.quantity)
            if rate > 0:
                group = ((pos.unit or "").strip(), _position_currency(pos) or base)
                rate_groups.setdefault(group, []).append(_to_decimal(pos.unit_rate))
            if rate > 0 and qty > 0:
                complete_count += 1

            # Unit breakdown
            unit_key = (pos.unit or "").strip().lower() or "other"
            unit_breakdown[unit_key] = unit_breakdown.get(unit_key, 0) + 1

            # Source breakdown
            source_key = pos.source or "manual"
            source_breakdown[source_key] = source_breakdown.get(source_key, 0) + 1

            # Classification coverage
            if pos.classification and any(pos.classification.values()):
                classified_count += 1

        item_count = len(items)
        rate_averages = [
            UnitRateAverage(
                unit=unit,
                currency=currency,
                avg_unit_rate=_round_currency(sum(rates, Decimal("0")) / len(rates), currency),
                position_count=len(rates),
            )
            for (unit, currency), rates in sorted(rate_groups.items())
        ]
        completion_pct = (complete_count / item_count * 100.0) if item_count > 0 else 0.0
        classification_pct = (classified_count / item_count * 100.0) if item_count > 0 else 0.0

        # Grand total (direct cost + markups), with the same leaf amount
        # ``direct_cost`` above sums so the partition reproduces it.
        markups_orm = await self.markup_repo.list_for_boq(boq_id)
        markup_results = _calculate_markup_amounts_scoped(
            direct_cost,
            markups_orm,
            all_positions,
            _leaf_amount,
            (await self._resolve_escalation_factors(markups_orm)).factors,
            money_step=money_quantum(base) if base else CENT,
        )
        markup_total = sum(amount for _, amount in markup_results)
        grand_total = float(str(direct_cost + markup_total))

        return BOQStatisticsResponse(
            boq_id=str(boq_id),
            boq_name=boq.name,
            status=boq.status,
            position_count=item_count,
            section_count=len(sections),
            # BUG-B-012: same HALF_UP cents quantisation as structured /
            # cost-breakdown / list so all read endpoints agree.
            direct_cost=_round_currency(direct_cost, base),
            grand_total=_round_currency(grand_total, base),
            avg_unit_rate=rate_averages[0].avg_unit_rate if len(rate_averages) == 1 else None,
            avg_unit_rate_by_unit=rate_averages,
            completion_pct=round(completion_pct, 1),
            unit_breakdown=unit_breakdown,
            source_breakdown=source_breakdown,
            classification_coverage_pct=round(classification_pct, 1),
            created_at=boq.created_at,
            updated_at=boq.updated_at,
            **audit.flags(_unreadable_markups(markups_orm)),
        )

    @staticmethod
    def _normalize_resource_category(res_type: str) -> str:
        """Normalize a resource type string into a standard category.

        Args:
            res_type: Raw resource type from position metadata.

        Returns:
            One of: labor, material, machinery, equipment, subcontractor, other.

        ``machinery`` (construction plant/mechanisms that perform the work) is
        kept distinct from ``equipment`` (installed equipment). Methodologies
        that follow the post-Soviet СМР/SMR convention price the two on
        different cascade bases - machinery rides inside the SMR works base
        while installed equipment carries only some markups - so folding
        machinery into equipment (as this normaliser used to) silently zeroed
        the machinery base and over-stated equipment for the Uzbekistan /
        railway templates. A methodology that does NOT split them simply lists
        both resource types under one base token, so the finer category is
        purely additive and never loses money for the flat templates.
        """
        res_type = res_type.lower().strip()
        if res_type in ("labor", "labour", "work", "lohn", "arbeit"):
            return "labor"
        if res_type in (
            "material",
            "materials",
            "mat",
            "baustoff",
            "baustoffe",
        ):
            return "material"
        if res_type in (
            "machinery",
            "machine",
            "maschine",
            "mechanism",
            "mechanisms",
        ):
            return "machinery"
        if res_type in (
            "equipment",
            "plant",
            "geraet",
        ):
            return "equipment"
        if res_type in (
            "subcontractor",
            "sub",
            "nachunternehmer",
            "fremdleistung",
        ):
            return "subcontractor"
        return "other"

    @staticmethod
    def _classify_position_category(description: str) -> str:
        """Classify a position into a cost category based on description keywords.

        Used as a fallback when no resource metadata is available.

        ``machinery`` (construction plant/mechanisms that perform the work -
        cranes, excavators, pumps) is bucketed distinctly from ``equipment``
        (installed/hired equipment - scaffolding, containers, rentals) so this
        heuristic path stays consistent with ``_normalize_resource_category``
        and the cost-breakdown categories. The machinery keywords are checked
        before the broader equipment keywords so a "Kran"/"Bagger" position is
        not swallowed by ``equipment``.

        Args:
            description: BOQ position description text.

        Returns:
            One of: labor, material, machinery, equipment, other.
        """
        desc_lower = (description or "").lower()

        material_keywords = (
            "beton",
            "concrete",
            "stahl",
            "steel",
            "holz",
            "timber",
            "wood",
            "ziegel",
            "brick",
            "glas",
            "glass",
            "daemmung",
            "insulation",
            "fliesen",
            "tile",
            "putz",
            "plaster",
            "farbe",
            "paint",
            "rohr",
            "pipe",
            "kabel",
            "cable",
            "mortar",
            "kies",
            "gravel",
            "sand",
            "zement",
            "cement",
            "bitumen",
            "asphalt",
            "kupfer",
            "copper",
            "aluminium",
            "aluminum",
            "lieferung",
            "delivery",
            "material",
        )
        labor_keywords = (
            "montage",
            "installation",
            "verlegung",
            "laying",
            "einbau",
            "abbruch",
            "demolition",
            "aushub",
            "excavation",
            "erdarbeit",
            "earthwork",
            "schalung",
            "formwork",
            "bewehrung",
            "reinforcement",
            "anstrich",
            "painting",
            "labor",
            "labour",
            "arbeit",
            "work",
            "verlegen",
            "install",
            "mauern",
            "betonieren",
        )
        # Construction plant / mechanisms that perform the work. Kept distinct
        # from installed/hired ``equipment`` and checked first so these are not
        # swallowed by the broader equipment list below.
        machinery_keywords = (
            "kran",
            "crane",
            "bagger",
            "excavator",
            "machine",
            "maschine",
            "mechanism",
            "pump",
            "pumpe",
            "lader",
            "loader",
            "walze",
            "roller",
            "planierraupe",
            "bulldozer",
            "dozer",
        )
        equipment_keywords = (
            "geruest",
            "scaffold",
            "equipment",
            "geraet",
            "container",
            "transport",
            "miete",
            "rental",
            "hire",
        )

        for kw in material_keywords:
            if kw in desc_lower:
                return "material"
        for kw in labor_keywords:
            if kw in desc_lower:
                return "labor"
        for kw in machinery_keywords:
            if kw in desc_lower:
                return "machinery"
        for kw in equipment_keywords:
            if kw in desc_lower:
                return "equipment"
        return "other"

    @staticmethod
    async def _lookup_cost_item_components(cost_repo: CostItemRepository, description: str) -> list[dict[str, Any]]:
        """Look up cost item components matching a position description.

        Searches the cost database for an item whose description matches the
        position description.  If found and the cost item has a non-empty
        ``components`` list, returns it so callers can use the component-level
        resource data for breakdown and resource summary.

        Args:
            cost_repo: CostItemRepository instance (uses the same session).
            description: Position description to search for.

        Returns:
            A list of component dicts (may be empty).
        """
        if not description:
            return []

        try:
            items, _, _ = await cost_repo.search(q=description, limit=1)
            if not items:
                return []
            item = items[0]
            components = item.components or []
            if isinstance(components, str):
                import json as _json

                components = _json.loads(components)
            if isinstance(components, list) and len(components) > 0:
                return components
        except Exception:
            logger.debug("Cost item lookup failed for: %s", description[:60])
        return []

    # ── Template operations ────────────────────────────────────────────────

    def list_templates(self) -> list[TemplateInfo]:
        """Return summary information for all available built-in templates."""
        result: list[TemplateInfo] = []
        for template_id, tpl in TEMPLATES.items():
            section_count = len(tpl["sections"])
            position_count = sum(len(sec["positions"]) for sec in tpl["sections"])
            avg_cost_per_m2 = sum(
                float(p.get("rate", 0) or 0) * float(p.get("qty_factor", 0) or 0)
                for sec in tpl["sections"]
                for p in sec["positions"]
            )
            result.append(
                TemplateInfo(
                    id=template_id,
                    name=tpl["name"],
                    description=tpl["description"],
                    icon=tpl["icon"],
                    section_count=section_count,
                    position_count=position_count,
                    avg_cost_per_m2=round(avg_cost_per_m2, 2),
                    currency=str(tpl.get("currency") or "EUR"),
                )
            )
        return result

    async def create_boq_from_template(self, data: BOQFromTemplateRequest, owner_id: str | None = None) -> BOQ:
        """Create a complete BOQ from a built-in template.

        Creates the BOQ, section headers, and all positions with quantities
        derived from ``area_m2 * qty_factor``.

        Args:
            data: Template request with project_id, template_id, area_m2, and
                  optional boq_name.

        Returns:
            The newly created BOQ.

        Raises:
            HTTPException 400 if template_id is unknown.
        """
        template = TEMPLATES.get(data.template_id)
        if template is None and owner_id is not None:
            from app.modules.boq.template_service import TemplateService

            row = await TemplateService(self.session).get_row(data.template_id, owner_id)
            if row is not None:
                return await self._create_boq_from_user_template(data, row)
        if template is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Unknown template: {data.template_id}. Available: {', '.join(TEMPLATES.keys())}",
            )

        if data.area_m2 is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="area_m2 is required for a built-in template",
            )
        boq_name = data.boq_name or template["name"]

        # Create the BOQ shell
        boq = BOQ(
            project_id=data.project_id,
            name=boq_name,
            description=template["description"],
            status="draft",
            metadata_={"template_id": data.template_id, "area_m2": data.area_m2},
        )
        boq = await self.boq_repo.create(boq)

        sort_order = 0

        for section_def in template["sections"]:
            # Create section header
            section = Position(
                boq_id=boq.id,
                parent_id=None,
                ordinal=section_def["ordinal"],
                description=section_def["description"],
                unit="section",
                quantity="0",
                unit_rate="0",
                total="0",
                classification={},
                source="template",
                confidence=None,
                cad_element_ids=[],
                metadata_={},
                sort_order=sort_order,
            )
            section = await self.position_repo.create(section)
            sort_order += 1

            # Create positions under this section
            for pos_def in section_def["positions"]:
                quantity = Decimal(str(data.area_m2)) * Decimal(str(pos_def["qty_factor"]))
                unit_rate = Decimal(str(pos_def["rate"]))
                total = quantity * unit_rate

                position = Position(
                    boq_id=boq.id,
                    parent_id=section.id,
                    ordinal=pos_def["ordinal"],
                    description=pos_def["description"],
                    unit=pos_def["unit"],
                    quantity=str(quantity),
                    unit_rate=str(unit_rate),
                    total=str(total),
                    classification={},
                    source="template",
                    confidence=None,
                    cad_element_ids=[],
                    metadata_={"qty_factor": pos_def["qty_factor"]},
                    sort_order=sort_order,
                )
                await self.position_repo.create(position)
                sort_order += 1

        await _safe_publish(
            "boq.boq.created_from_template",
            {
                "boq_id": str(boq.id),
                "project_id": str(data.project_id),
                "template_id": data.template_id,
                "area_m2": data.area_m2,
            },
            source_module="oe_boq",
            session=self.session,
        )

        logger.info(
            "BOQ created from template '%s': %s (project=%s, area=%.1f m2)",
            data.template_id,
            boq.name,
            data.project_id,
            data.area_m2,
        )
        return boq

    async def _create_boq_from_user_template(self, data: BOQFromTemplateRequest, row: Any) -> BOQ:
        """Expand a user template: fixed quantities, or ``area_m2 * qty_factor`` where a factor is set."""
        from app.modules.boq.user_templates import expand_quantity, to_decimal

        area = Decimal(str(data.area_m2)) if data.area_m2 is not None else None
        boq = await self.boq_repo.create(
            BOQ(
                project_id=data.project_id,
                name=data.boq_name or row.name,
                description=row.description,
                status="draft",
                metadata_={"template_id": str(row.id), "area_m2": data.area_m2},
            )
        )
        sort_order = 0
        for section_def in row.sections or []:
            section = await self.position_repo.create(
                Position(
                    boq_id=boq.id,
                    parent_id=None,
                    ordinal=section_def.get("ordinal", ""),
                    description=section_def.get("description", ""),
                    unit="section",
                    quantity="0",
                    unit_rate="0",
                    total="0",
                    classification=dict(section_def.get("classification") or {}),
                    source="template",
                    cad_element_ids=[],
                    metadata_={},
                    sort_order=sort_order,
                )
            )
            sort_order += 1
            for pos_def in section_def.get("positions") or []:
                quantity = expand_quantity(pos_def, area)
                unit_rate = to_decimal(pos_def.get("rate")) or Decimal(0)
                await self.position_repo.create(
                    Position(
                        boq_id=boq.id,
                        parent_id=section.id,
                        ordinal=pos_def.get("ordinal", ""),
                        description=pos_def.get("description", ""),
                        unit=pos_def.get("unit", ""),
                        quantity=str(quantity),
                        unit_rate=str(unit_rate),
                        total=str(quantity * unit_rate),
                        classification=dict(pos_def.get("classification") or {}),
                        source="template",
                        cad_element_ids=[],
                        metadata_={},
                        sort_order=sort_order,
                    )
                )
                sort_order += 1
        from app.modules.boq.rate_card_service import checked_pricing  # noqa: PLC0415 - imports this module

        currency, _fx = await self._resolve_project_fx(boq.id)
        for idx, markup_def in enumerate(row.markups or []):
            await self.markup_repo.create(
                BOQMarkup(
                    boq_id=boq.id,
                    name=markup_def["name"],
                    markup_type=markup_def.get("markup_type", "percentage"),
                    category=markup_def.get("category", "overhead"),
                    percentage=str(markup_def.get("percentage", "0")),
                    fixed_amount=str(markup_def.get("fixed_amount", "0")),
                    apply_to=markup_def.get("apply_to", "direct_cost"),
                    sort_order=idx,
                    is_active=True,
                    metadata_=await checked_pricing(self.session, markup_def.get("metadata"), currency),
                )
            )
        await _safe_publish(
            "boq.boq.created_from_template",
            {
                "boq_id": str(boq.id),
                "project_id": str(data.project_id),
                "template_id": str(row.id),
                "area_m2": data.area_m2,
            },
            source_module="oe_boq",
            session=self.session,
        )
        return boq

    # ── Activity log operations ────────────────────────────────────────────

    async def log_activity(
        self,
        *,
        user_id: uuid.UUID,
        action: str,
        target_type: str,
        description: str,
        project_id: uuid.UUID | None = None,
        boq_id: uuid.UUID | None = None,
        target_id: uuid.UUID | None = None,
        changes: dict | None = None,
        metadata_: dict | None = None,
    ) -> BOQActivityLog:
        """Create an activity log entry.

        Args:
            user_id: Who performed the action.
            action: Dot-notation action, e.g. "position.created".
            target_type: Entity kind, e.g. "position", "boq", "markup".
            description: Human-readable summary.
            project_id: Optional project scope.
            boq_id: Optional BOQ scope.
            target_id: Optional UUID of the affected entity.
            changes: Optional field-level diff dict.
            metadata_: Optional additional context.

        Returns:
            The created BOQActivityLog entry.
        """
        entry = BOQActivityLog(
            project_id=project_id,
            boq_id=boq_id,
            user_id=user_id,
            action=action,
            target_type=target_type,
            target_id=target_id,
            description=description,
            changes=changes or {},
            metadata_=metadata_ or {},
        )
        return await self.activity_repo.create(entry)

    async def get_activity_for_boq(
        self,
        boq_id: uuid.UUID,
        *,
        offset: int = 0,
        limit: int = 50,
    ) -> ActivityLogList:
        """Retrieve paginated activity log for a BOQ.

        Args:
            boq_id: Target BOQ.
            offset: Pagination offset.
            limit: Max entries to return.

        Returns:
            ActivityLogList with items, total, offset, limit.
        """
        # Verify BOQ exists
        await self.get_boq(boq_id)

        entries, total = await self.activity_repo.list_for_boq(boq_id, offset=offset, limit=limit)
        from app.modules.boq.revisions import display_names

        names = await display_names(self.session, (e.user_id for e in entries))
        items = [
            ActivityLogResponse(
                id=e.id,
                project_id=e.project_id,
                boq_id=e.boq_id,
                user_id=e.user_id,
                user_name=names.get(e.user_id) if e.user_id else None,
                action=e.action,
                target_type=e.target_type,
                target_id=e.target_id,
                description=activity_description(e.action, e.description),
                changes=e.changes,
                metadata_=e.metadata_,
                created_at=e.created_at,
            )
            for e in entries
        ]
        return ActivityLogList(items=items, total=total, offset=offset, limit=limit)

    async def get_activity_for_project(
        self,
        project_id: uuid.UUID,
        *,
        offset: int = 0,
        limit: int = 50,
    ) -> ActivityLogList:
        """Retrieve paginated activity log for a project.

        Args:
            project_id: Target project.
            offset: Pagination offset.
            limit: Max entries to return.

        Returns:
            ActivityLogList with items, total, offset, limit.
        """
        entries, total = await self.activity_repo.list_for_project(project_id, offset=offset, limit=limit)
        items = [
            ActivityLogResponse(
                id=e.id,
                project_id=e.project_id,
                boq_id=e.boq_id,
                user_id=e.user_id,
                action=e.action,
                target_type=e.target_type,
                target_id=e.target_id,
                description=activity_description(e.action, e.description),
                changes=e.changes,
                metadata_=e.metadata_,
                created_at=e.created_at,
            )
            for e in entries
        ]
        return ActivityLogList(items=items, total=total, offset=offset, limit=limit)

    # ── Estimate Classification ─────────────────────────────────────────

    async def get_estimate_classification(self, boq_id: uuid.UUID) -> EstimateClassificationResponse:
        """Determine the estimate class for a BOQ.

        The classification system is resolved from the project's country_code:
        Canadian projects use the CCA letter classes (D/C/B/A), everything
        else defaults to AACE 18R-97 (integer classes 5-1).

        Auto-detects class based on:
        - Number of line-item positions (excluding section headers)
        - Percentage of positions with unit rates filled
        - Percentage of positions with resources (description + quantity + rate)
        - Percentage of positions with classification codes

        Returns:
            EstimateClassificationResponse with class, accuracy range, and metrics.

        Raises:
            HTTPException 404 if BOQ not found.
        """
        # The bill's existence and its project's country, in one statement.
        # This used to take nine: ``get_boq`` loaded the bill with every
        # position and markup (both ``selectin``) only to prove it exists and
        # dropped it, so ``project_for_boq`` loaded all of that again, then the
        # project with its milestones and WBS, all to read one column. A bill
        # whose project row is gone still classifies, with no country, as
        # ``project_for_boq`` answered for it.
        from app.modules.projects.models import Project  # noqa: PLC0415

        row = (
            await self.session.execute(
                select(BOQ.id, Project.country_code)
                .select_from(BOQ)
                .outerjoin(Project, Project.id == BOQ.project_id)
                .where(BOQ.id == boq_id)
            )
        ).first()
        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=translate("errors.boq_not_found", locale=get_locale()),
            )

        # Resolve classification system from the project's country.
        country_code = row[1]
        system = _resolve_classification_system(country_code)

        all_positions = await self.position_repo.list_all_for_boq(boq_id)

        # Filter out section headers - only count real line items
        items = [p for p in all_positions if not _is_section(p)]
        total_positions = len(items)

        if total_positions == 0:
            return _build_classification(0, 0, 0, 0, system=system)

        # Count positions with non-zero unit rates
        positions_with_rates = sum(1 for p in items if _str_to_float(p.unit_rate) > 0)

        # "Resources" = has description AND quantity > 0 AND unit_rate > 0
        positions_with_resources = sum(
            1
            for p in items
            if (p.description or "").strip() and _str_to_float(p.quantity) > 0 and _str_to_float(p.unit_rate) > 0
        )

        # Positions with at least one classification code
        positions_with_classification = sum(1 for p in items if p.classification and any(p.classification.values()))

        return _build_classification(
            total_positions,
            positions_with_rates,
            positions_with_resources,
            positions_with_classification,
            system=system,
        )

    # ── Snapshot operations ────────────────────────────────────────────────

    async def list_snapshots(self, boq_id: uuid.UUID) -> list[BOQSnapshot]:
        """List all snapshots for a BOQ, newest first.

        ``snapshot_data`` holds the full serialized positions+markups blob
        (potentially several MB for a large BOQ) and is NOT needed to render
        the version-history list - the router only reads id/name/created_at/
        created_by. ``defer`` keeps the heavy JSON column out of the SELECT
        so opening the drawer no longer pulls every snapshot's full payload.
        """
        from sqlalchemy import select
        from sqlalchemy.orm import defer

        stmt = (
            select(BOQSnapshot)
            .where(BOQSnapshot.boq_id == boq_id)
            .order_by(BOQSnapshot.created_at.desc())
            .options(defer(BOQSnapshot.snapshot_data))
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def snapshot_total_facts(self, boq_id: uuid.UUID) -> dict[uuid.UUID, dict[str, Any] | None]:
        """What each snapshot recorded about its total, read without the payload around it."""
        rows = await self.session.execute(
            select(BOQSnapshot.id, BOQSnapshot.snapshot_data[SNAPSHOT_TOTALS_KEY]).where(BOQSnapshot.boq_id == boq_id)
        )
        return {row[0]: row[1] for row in rows}

    async def create_snapshot(
        self,
        boq_id: uuid.UUID,
        *,
        name: str = "",
        description: str = "",
        user_id: uuid.UUID | None = None,
    ) -> BOQSnapshot:
        """Create a point-in-time snapshot of the current BOQ state."""
        boq = await self.get_boq(boq_id)

        money = (await self.compute_boq_totals([boq_id], positions_by_boq={boq_id: list(boq.positions)}))[boq_id]
        currency = str(money.get("base_currency") or "")

        # Serialize positions
        positions_data = []
        for p in boq.positions:
            fields = {}
            for attr, key, is_uuid in _snapshot_position_columns():
                value = getattr(p, attr)
                fields[key] = str(value) if is_uuid and value is not None else value
            positions_data.append(
                {
                    **fields,
                    "id": str(p.id),
                    "parent_id": str(p.parent_id) if p.parent_id else None,
                    # Issue #593: linked occurrences come back linked. Only peer
                    # groups: they live in this bill, a shared code does not.
                    "peer_group": (
                        str(p.link_group_id)
                        if getattr(p, "link_role", None) == PEER and p.link_group_id is not None
                        else None
                    ),
                }
            )

        # Serialize markups
        markups_data = []
        for m in boq.markups:
            markups_data.append(
                {
                    "id": str(m.id),
                    "scope_position_id": str(m.scope_position_id) if m.scope_position_id else None,
                    "overrides_id": str(m.overrides_id) if m.overrides_id else None,
                    "metadata": dict(m.metadata_ or {}),
                    "name": m.name,
                    "markup_type": m.markup_type,
                    "category": m.category,
                    "percentage": m.percentage,
                    "fixed_amount": m.fixed_amount,
                    "apply_to": m.apply_to,
                    "sort_order": m.sort_order,
                    "is_active": m.is_active,
                }
            )

        pos_count = len(positions_data)
        snapshot_data = {
            "boq_name": boq.name,
            "boq_status": boq.status,
            "positions": positions_data,
            "markups": markups_data,
            "position_count": pos_count,
            SNAPSHOT_TOTALS_KEY: {
                "basis": "grand_total",
                "currency": currency,
                "is_total_complete": money["is_total_complete"],
                "fx_missing": [{**m, "amount": str(m["amount"])} for m in money["fx_missing"]],
            },
            "quantity_links": [
                self._serialisable_link(self._link_snapshot(link))
                for link in await self.quantity_link_repo.list_for_boq(boq_id)
            ],
        }

        auto_name = name or f"Snapshot ({pos_count} positions)"
        snap = BOQSnapshot(
            boq_id=boq_id,
            name=auto_name,
            description=description,
            snapshot_data=snapshot_data,
            total_value=str(_round_currency(money["grand_total"], currency)),
            position_count=pos_count,
            created_by=user_id,
        )
        self.session.add(snap)
        await self.session.flush()
        await self.session.refresh(snap)
        return snap

    async def get_snapshot(self, boq_id: uuid.UUID, snapshot_id: uuid.UUID) -> BOQSnapshot:
        """Load a single snapshot with full data payload.

        Raises:
            HTTPException: 404 if snapshot not found or does not belong to the BOQ.
        """
        from sqlalchemy import select

        stmt = select(BOQSnapshot).where(
            BOQSnapshot.id == snapshot_id,
            BOQSnapshot.boq_id == boq_id,
        )
        result = await self.session.execute(stmt)
        snap = result.scalar_one_or_none()
        if not snap:
            raise HTTPException(status_code=404, detail="Snapshot not found")
        return snap

    async def delete_snapshot(self, boq_id: uuid.UUID, snapshot_id: uuid.UUID) -> None:
        """Delete a snapshot.

        Raises:
            HTTPException: 404 if snapshot not found or does not belong to the BOQ.
        """
        from sqlalchemy import delete as sa_delete
        from sqlalchemy import select

        stmt = select(BOQSnapshot).where(
            BOQSnapshot.id == snapshot_id,
            BOQSnapshot.boq_id == boq_id,
        )
        result = await self.session.execute(stmt)
        snap = result.scalar_one_or_none()
        if not snap:
            raise HTTPException(status_code=404, detail="Snapshot not found")
        # The fork point of an open branch is the common ancestor every
        # cherry-pick and merge is decided against.
        from app.core.i18n import t as i18n_t
        from app.modules.boq.models import BOQBranch

        in_use = await self.session.execute(
            select(BOQBranch.id).where(BOQBranch.base_snapshot_id == snapshot_id, BOQBranch.status == "open")
        )
        if in_use.first() is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "error": "branch_base_snapshot",
                    "message": i18n_t("boq.branch.errors.base_snapshot_in_use", locale=get_locale()),
                },
            )
        await self.session.execute(sa_delete(BOQSnapshot).where(BOQSnapshot.id == snapshot_id))
        await self.session.flush()

    async def compare_snapshots(
        self,
        boq_id: uuid.UUID,
        snapshot_id_a: uuid.UUID,
        snapshot_id_b: uuid.UUID,
    ) -> dict[str, Any]:
        """Compare two snapshots of the same BOQ.

        Returns a diff of positions: added (in B but not A), removed
        (in A but not B), and changed (same ordinal, different values).
        Positions are matched by ordinal.

        Args:
            boq_id: The BOQ both snapshots belong to.
            snapshot_id_a: The baseline snapshot.
            snapshot_id_b: The snapshot to compare against.

        Returns:
            Dict with keys ``snapshot_a``, ``snapshot_b``, ``added``,
            ``removed``, ``changed``, and ``summary``.
        """
        snap_a = await self.get_snapshot(boq_id, snapshot_id_a)
        snap_b = await self.get_snapshot(boq_id, snapshot_id_b)

        positions_a = {p["ordinal"]: p for p in snap_a.snapshot_data.get("positions", [])}
        positions_b = {p["ordinal"]: p for p in snap_b.snapshot_data.get("positions", [])}

        ordinals_a = set(positions_a.keys())
        ordinals_b = set(positions_b.keys())

        added = []
        for ordinal in sorted(ordinals_b - ordinals_a):
            p = positions_b[ordinal]
            added.append(
                {
                    "ordinal": ordinal,
                    "description": p.get("description", ""),
                    "change_type": "added",
                    "fields": {"quantity": p.get("quantity"), "unit_rate": p.get("unit_rate"), "total": p.get("total")},
                }
            )

        removed = []
        for ordinal in sorted(ordinals_a - ordinals_b):
            p = positions_a[ordinal]
            removed.append(
                {
                    "ordinal": ordinal,
                    "description": p.get("description", ""),
                    "change_type": "removed",
                    "fields": {"quantity": p.get("quantity"), "unit_rate": p.get("unit_rate"), "total": p.get("total")},
                }
            )

        changed = []
        compare_fields = ("description", "unit", "quantity", "unit_rate", "total")
        for ordinal in sorted(ordinals_a & ordinals_b):
            pa = positions_a[ordinal]
            pb = positions_b[ordinal]
            field_diffs: dict[str, Any] = {}
            for field in compare_fields:
                va = pa.get(field)
                vb = pb.get(field)
                if va != vb:
                    field_diffs[field] = {"old": va, "new": vb}
            if field_diffs:
                changed.append(
                    {
                        "ordinal": ordinal,
                        "description": pb.get("description", ""),
                        "change_type": "changed",
                        "fields": field_diffs,
                    }
                )

        # Summary
        total_a = sum(_to_decimal(p.get("total")) for p in positions_a.values() if _snapshot_row_in_total(p))
        total_b = sum(_to_decimal(p.get("total")) for p in positions_b.values() if _snapshot_row_in_total(p))
        change_amount = total_b - total_a
        change_percent = float(change_amount / total_a * 100) if total_a else 0.0

        return {
            "snapshot_a": snap_a,
            "snapshot_b": snap_b,
            "added": added,
            "removed": removed,
            "changed": changed,
            "summary": {
                "total_a": str(total_a),
                "total_b": str(total_b),
                "total_change_amount": str(change_amount),
                "total_change_percent": round(change_percent, 2),
                "positions_added": len(added),
                "positions_removed": len(removed),
                "positions_changed": len(changed),
            },
        }

    async def restore_snapshot(self, boq_id: uuid.UUID, snapshot_id: uuid.UUID) -> BOQWithPositions:
        """Restore a BOQ to a previous snapshot state.

        A line the snapshot brings back is rewritten in place, so whatever hangs
        off it (cost allocations, progress, change flags) survives; lines the
        snapshot lacks are deleted and the rest recreated. Markups, quantity
        links and the section hierarchy are rebuilt from the snapshot.

        Raises:
            HTTPException 404: BOQ or snapshot not found.
            HTTPException 409: BOQ is locked and cannot be modified.
        """
        from sqlalchemy import delete as sa_delete
        from sqlalchemy import update as sa_update

        # Restore rewrites every position and markup, so a locked bill refuses
        # it. The one-column guard on purpose: ``_ensure_not_locked`` loads the
        # BOQ with both selectin collections, which would sit in the identity
        # map across the bulk statements below.
        await self._ensure_boq_writable(boq_id)

        # Load snapshot
        stmt = select(BOQSnapshot).where(
            BOQSnapshot.id == snapshot_id,
            BOQSnapshot.boq_id == boq_id,
        )
        result = await self.session.execute(stmt)
        snap = result.scalar_one_or_none()
        if not snap:
            raise HTTPException(status_code=404, detail="Snapshot not found")

        data = snap.snapshot_data
        snapshot_positions = [p for p in data.get("positions", []) if isinstance(p, dict)]
        columns = _snapshot_position_columns()

        current = {
            str(row.id): row
            for row in await self.session.execute(
                select(Position.id, Position.parent_id, Position.link_role).where(Position.boq_id == boq_id)
            )
        }
        snapshot_ids = {str(p["id"]) for p in snapshot_positions if p.get("id")}

        # Issue #592: the quantity links are rebuilt from the snapshot. A
        # snapshot that recorded its links brings those back; an older one
        # gets back the current links of the positions it still names.
        current_links = [self._link_snapshot(link) for link in await self.quantity_link_repo.list_for_boq(boq_id)]
        await self.session.execute(sa_delete(QuantityLink).where(QuantityLink.boq_id == boq_id))
        await self.session.execute(sa_delete(BOQMarkup).where(BOQMarkup.boq_id == boq_id))

        # A current line the snapshot does not bring back goes, and any Schedule
        # Activity.boq_position_ids entry naming it is scrubbed - the same
        # orphan guard ``delete_position`` / ``delete_boq`` apply.
        gone_ids = [pid for pid in current if pid not in snapshot_ids]
        if gone_ids:
            await self.session.execute(
                sa_delete(Position)
                .where(Position.id.in_([uuid.UUID(pid) for pid in gone_ids]))
                .execution_options(synchronize_session="fetch")
            )
            await self._scrub_activity_position_refs(boq_id, gone_ids)
        await self.session.flush()

        # A recreated line keeps its snapshot id when no other bill took it, so
        # budget and cost lines that point at it by plain UUID still find it.
        free_ids = snapshot_ids - current.keys()
        if free_ids:
            taken = await self.session.execute(
                select(Position.id).where(Position.id.in_([uuid.UUID(i) for i in free_ids]))
            )
            free_ids -= {str(pid) for pid in taken.scalars().all()}

        old_to_new: dict[str, uuid.UUID] = {}
        parent_now: dict[uuid.UUID, uuid.UUID | None] = {}
        restored_peer_groups: dict[str, uuid.UUID] = {}
        for pdata in snapshot_positions:
            old_id = str(pdata["id"]) if pdata.get("id") else None
            kept = current.get(old_id) if old_id else None
            values: dict[str, Any] = {}
            for attr, key, is_uuid in columns:
                if key in pdata:
                    values[attr] = _as_uuid(pdata[key]) if is_uuid else pdata[key]
                elif kept is None and key in _SNAPSHOT_POSITION_FALLBACKS:
                    values[attr] = copy.deepcopy(_SNAPSHOT_POSITION_FALLBACKS[key])
            if "norm_id" not in pdata:
                # Issue #457: snapshots from before the column still carry the
                # provenance in their metadata.
                values["norm_id"], values["norm_work_key"] = _norm_provenance_from_metadata(pdata.get("metadata"))
            # Issue #593: linked occurrences come back linked. A kept line
            # outside a peer group keeps whatever shared-code link it has.
            if pdata.get("peer_group"):
                values["link_group_id"] = restored_peer_groups.setdefault(str(pdata["peer_group"]), uuid.uuid4())
                values["link_role"] = PEER
            elif kept is None or kept.link_role == PEER:
                values["link_group_id"] = None
                values["link_role"] = None

            if kept is not None:
                pos_id = kept.id
                await self.session.execute(
                    sa_update(Position)
                    .where(Position.id == pos_id)
                    .values(**values, version=Position.version + 1)
                    .execution_options(synchronize_session="fetch")
                )
                parent_now[pos_id] = kept.parent_id
            else:
                pos_id = uuid.UUID(old_id) if old_id in free_ids else uuid.uuid4()
                self.session.add(Position(id=pos_id, boq_id=boq_id, **values))
                parent_now[pos_id] = None
            if old_id:
                old_to_new[old_id] = pos_id
        await self.session.flush()

        # Re-thread the section hierarchy from the captured parent_id links.
        # get_boq_structured groups children under their section strictly by
        # parent_id (not by ordinal). Snapshots written before "id" was
        # serialized lack the map and restore flat.
        for pdata in snapshot_positions:
            pos_id = old_to_new.get(str(pdata.get("id")))
            if pos_id is None:
                continue
            parent_id = old_to_new.get(str(pdata.get("parent_id")))
            if parent_now[pos_id] != parent_id:
                await self.session.execute(
                    sa_update(Position)
                    .where(Position.id == pos_id)
                    .values(parent_id=parent_id)
                    .execution_options(synchronize_session="fetch")
                )
        await self.session.flush()

        links_to_restore = data.get("quantity_links")
        if not isinstance(links_to_restore, list):
            links_to_restore = current_links
        await self._copy_quantity_links(
            [link for link in links_to_restore if isinstance(link, dict)],
            boq_id=boq_id,
            position_map=old_to_new,
        )

        # Recreate markups. A line scoped to a position that did not come back
        # goes with it; overrides are re-pointed once every line has its id.
        markup_map: dict[str, BOQMarkup] = {}
        overrides: list[tuple[BOQMarkup, str]] = []
        for mdata in data.get("markups", []):
            scope = mdata.get("scope_position_id")
            scope_id = old_to_new.get(str(scope)) if scope else None
            if scope and scope_id is None:
                continue
            markup = BOQMarkup(
                boq_id=boq_id,
                name=mdata["name"],
                markup_type=mdata.get("markup_type", "percentage"),
                category=mdata.get("category", "overhead"),
                percentage=mdata.get("percentage", "0"),
                fixed_amount=mdata.get("fixed_amount", "0"),
                apply_to=mdata.get("apply_to", "direct_cost"),
                sort_order=mdata.get("sort_order", 0),
                is_active=mdata.get("is_active", True),
                scope_position_id=scope_id,
                metadata_=dict(mdata.get("metadata") or {}),
            )
            self.session.add(markup)
            if mdata.get("id"):
                markup_map[str(mdata["id"])] = markup
            if mdata.get("overrides_id"):
                overrides.append((markup, str(mdata["overrides_id"])))

        await self.session.flush()
        for markup, target in overrides:
            if target in markup_map:
                markup.overrides_id = markup_map[target].id
        await self.session.flush()
        # The bulk UPDATEs sync columns only; a kept line already in the
        # session would otherwise keep its old parent and children.
        restored = set(old_to_new.values())
        for obj in list(self.session.identity_map.values()):
            if isinstance(obj, Position) and sa_inspect(obj).identity[0] in restored:
                self.session.expire(obj, ["parent", "children"])
        return await self.get_boq_with_positions(boq_id)

    # ── Feature 1: live model→BOQ quantity links ──────────────────────────

    @staticmethod
    def _aggregate_quantities(
        values: list[Decimal],
        aggregation: str,
    ) -> Decimal:
        """Combine per-element quantities into one figure.

        Operates on the collected per-element ``Decimal`` values. ``count``
        is handled by the caller (it counts resolved elements, not parsed
        magnitudes) and never reaches this helper. An empty list always
        yields ``Decimal("0")`` so a link to vanished elements degrades to
        zero rather than raising.
        """
        if not values:
            return Decimal("0")
        if aggregation == "max":
            return max(values)
        if aggregation == "min":
            return min(values)
        if aggregation == "first":
            return values[0]
        # default + explicit "sum"
        return sum(values, Decimal("0"))

    async def _resolve_latest_model_id(self, model_id: uuid.UUID) -> tuple[uuid.UUID, str]:
        """Walk the BIM model revision chain forward to its newest tip.

        When a model is re-imported the BIM Hub inserts a *new*
        :class:`BIMModel` row whose ``parent_model_id`` points at the
        prior version. To re-pull quantities we must compare against the
        latest version, so we follow ``parent_model_id`` links forward
        (child = row whose ``parent_model_id`` is the current node) until
        no successor exists. A visited guard prevents an infinite loop on
        a corrupt self-referential chain.

        Returns:
            ``(latest_model_id, latest_version)``. When the model has no
            successors this is the input model itself.
        """
        from app.modules.bim_hub.models import BIMModel

        current_id = model_id
        version = ""
        seen: set[uuid.UUID] = set()
        while current_id not in seen:
            seen.add(current_id)
            row = (await self.session.execute(select(BIMModel.version).where(BIMModel.id == current_id))).first()
            if row is not None and row[0]:
                version = str(row[0])
            successor = (
                await self.session.execute(
                    select(BIMModel.id)
                    .where(BIMModel.parent_model_id == current_id)
                    .order_by(BIMModel.created_at.desc())
                    .limit(1)
                )
            ).first()
            if successor is None:
                break
            current_id = successor[0]
        return current_id, version

    async def _fill_formula_variables(self, wants: list[tuple[Any, list[str]]]) -> list[dict[str, str]]:
        """Sidecar values for the formula variables each element row lacks.

        The import keeps at most 30 properties per element row; the Parquet
        sidecar keeps every column. The sidecar is a second source, never a
        reason for a refresh to fail, so any error reads as "nothing found".
        """
        if not wants:
            return []
        try:
            from app.modules.bim_hub.rule_properties import fill_formula_variables

            return await fill_formula_variables(self.session, wants)
        except Exception:  # noqa: BLE001 - see docstring
            logger.warning("quantity link: sidecar lookup for formula variables failed", exc_info=True)
            return [{} for _ in wants]

    async def _compute_link_detail(
        self,
        *,
        model_id: uuid.UUID,
        stable_ids: list[str],
        quantity_field: str,
        aggregation: str,
        projection_mode: str = "field",
        formula: str | None = None,
        variable_overrides: Mapping[str, Any] | None = None,
    ) -> _LinkComputation:
        """Evaluate a link's extraction rule against current model elements.

        Reads the canonical ``quantities`` map off every bound element in the
        target model and projects ``quantity_field`` out of each ('field'
        mode), or evaluates ``formula`` per element ('formula' mode, Issue
        #347). A formula variable is read from the element row first, then
        from the model's Parquet sidecar (the row keeps at most 30 properties),
        and an imposed value in ``variable_overrides`` wins over both. Elements
        that no longer exist or lack what the rule reads are reported as
        ``missing``, with the variable names they lacked, never as zero.

        Takes plain primitives (NOT the ORM ``QuantityLink``) so callers can
        snapshot a link's scalar fields up front and keep evaluating against
        that snapshot while the surrounding loop rewrites links, instead of
        reading an attribute back and raising MissingGreenlet under the async
        session - the same pattern ``duplicate_boq`` uses.
        """
        from app.modules.bim_hub.repository import BIMElementRepository
        from app.modules.boq.quantity_formula import (
            FormulaError,
            UnknownVariableError,
            build_element_vars,
            evaluate_formula,
            list_formula_vars,
        )

        use_formula = projection_mode == "formula" and bool((formula or "").strip())
        overrides = _decimal_overrides(variable_overrides)
        needed: list[str] = []
        if use_formula:
            try:
                needed = list_formula_vars(formula or "")
            except FormulaError:
                needed = []

        ids = list(stable_ids or [])
        elem_repo = BIMElementRepository(self.session)
        elements = await elem_repo.list_by_stable_ids(model_id, ids)
        by_sid = {e.stable_id: e for e in elements}

        # Variables the row lacks, looked up in the sidecar in one read.
        extras: dict[str, dict[str, str]] = {}
        if use_formula and aggregation != "count" and needed:
            wants: list[tuple[str, Any, list[str]]] = []
            for sid in ids:
                elem = by_sid.get(sid)
                if elem is None:
                    continue
                row_vars = build_element_vars(
                    elem.quantities if isinstance(elem.quantities, dict) else {},
                    elem.properties if isinstance(elem.properties, dict) else {},
                )
                lacking = [v for v in needed if v not in row_vars and v not in overrides]
                if lacking:
                    wants.append((sid, elem, lacking))
            if wants:
                found = await self._fill_formula_variables([(e, lacking) for _sid, e, lacking in wants])
                extras = {sid: values for (sid, _e, _l), values in zip(wants, found, strict=False) if values}

        values: list[Decimal] = []
        contributing: list[str] = []
        missing: list[str] = []
        missing_vars: list[str] = []
        for sid in ids:
            elem = by_sid.get(sid)
            if elem is None:
                missing.append(sid)
                continue
            if aggregation == "count":
                # ``count`` is the number of RESOLVED elements, independent of
                # the projection (a bound field value or a formula).
                contributing.append(sid)
                continue
            quantities = elem.quantities if isinstance(elem.quantities, dict) else {}
            if use_formula:
                properties = elem.properties if isinstance(elem.properties, dict) else {}
                # Row first, then the sidecar, then the imposed values.
                element_vars = build_element_vars(quantities, {**extras.get(sid, {}), **properties})
                element_vars.update(overrides)
                try:
                    values.append(evaluate_formula(formula or "", element_vars))
                except UnknownVariableError:
                    missing.append(sid)
                    for var in needed:
                        if var not in element_vars and var not in missing_vars:
                            missing_vars.append(var)
                    continue
                except FormulaError:
                    # A math error (e.g. division by zero) on this element.
                    missing.append(sid)
                    continue
                contributing.append(sid)
                continue
            if quantity_field not in quantities:
                missing.append(sid)
                if quantity_field and quantity_field not in missing_vars:
                    missing_vars.append(quantity_field)
                continue
            values.append(_to_decimal(quantities.get(quantity_field)))
            contributing.append(sid)

        if aggregation == "count":
            aggregated = Decimal(len(contributing))
        else:
            aggregated = self._aggregate_quantities(values, aggregation)
        return _LinkComputation(aggregated, contributing, missing, missing_vars, values)

    async def _compute_link_quantity(
        self,
        *,
        model_id: uuid.UUID,
        stable_ids: list[str],
        quantity_field: str,
        aggregation: str,
        projection_mode: str = "field",
        formula: str | None = None,
        variable_overrides: Mapping[str, Any] | None = None,
    ) -> tuple[Decimal, list[str], list[str]]:
        """``(aggregated_quantity, contributing_stable_ids, missing_ids)`` of a rule.

        See :meth:`_compute_link_detail`, which also names the variables the
        left-out elements lacked.
        """
        detail = await self._compute_link_detail(
            model_id=model_id,
            stable_ids=stable_ids,
            quantity_field=quantity_field,
            aggregation=aggregation,
            projection_mode=projection_mode,
            formula=formula,
            variable_overrides=variable_overrides,
        )
        return detail.quantity, detail.contributing, detail.missing

    async def _position_model_elements(
        self, position_id: uuid.UUID, cad_element_ids: Iterable[Any] | None
    ) -> dict[uuid.UUID, list[str]]:
        """The model elements a position is linked to, as ``{model_id: [stable_id]}``.

        Reads the element links of the BIM side and the ids on the position
        itself (a copied bill carries ``cad_element_ids`` but not the links),
        in that order, without duplicates.
        """
        from app.modules.bim_hub.models import BIMElement, BOQElementLink

        rows = list(
            (
                await self.session.execute(
                    select(BIMElement.model_id, BIMElement.stable_id)
                    .join(BOQElementLink, BOQElementLink.bim_element_id == BIMElement.id)
                    .where(BOQElementLink.boq_position_id == position_id)
                    .order_by(BOQElementLink.created_at)
                )
            ).all()
        )
        element_ids: list[uuid.UUID] = []
        for raw in cad_element_ids or []:
            try:
                element_ids.append(uuid.UUID(str(raw)))
            except (ValueError, TypeError):
                continue
        if element_ids:
            rows.extend(
                (
                    await self.session.execute(
                        select(BIMElement.model_id, BIMElement.stable_id).where(BIMElement.id.in_(element_ids))
                    )
                ).all()
            )
        out: dict[uuid.UUID, list[str]] = {}
        for model_id, stable_id in rows:
            bucket = out.setdefault(model_id, [])
            if stable_id and stable_id not in bucket:
                bucket.append(stable_id)
        return {m: sids for m, sids in out.items() if sids}

    async def _inherit_source(self, position_id: uuid.UUID) -> tuple[uuid.UUID | None, dict[uuid.UUID, list[str]]]:
        """The nearest ancestor linked to model elements, and its elements.

        Walks ``parent_id`` upwards; an ancestor with no elements (a plain
        sub-section) is transparent. Returns ``(None, {})`` when no ancestor
        is linked.
        """
        position = await self.position_repo.get_by_id(position_id)
        parent_id = position.parent_id if position is not None else None
        seen: set[uuid.UUID] = {position_id}
        while parent_id is not None and parent_id not in seen and len(seen) < 64:
            seen.add(parent_id)
            ancestor = await self.position_repo.get_by_id(parent_id)
            if ancestor is None:
                break
            ancestor_id = ancestor.id
            next_parent = ancestor.parent_id
            elements = await self._position_model_elements(ancestor_id, list(ancestor.cad_element_ids or []))
            if elements:
                return ancestor_id, elements
            parent_id = next_parent
        return None, {}

    @staticmethod
    def _link_snapshot(link: QuantityLink) -> dict[str, Any]:
        """Plain copy of a link's fields, safe to read after the row is rewritten."""
        return {
            "id": link.id,
            "position_id": link.position_id,
            "boq_id": link.boq_id,
            "model_id": link.model_id,
            "element_stable_ids": list(link.element_stable_ids or []),
            "quantity_field": link.quantity_field,
            "target_field": link.target_field,
            "aggregation": link.aggregation,
            "projection_mode": getattr(link, "projection_mode", None) or "field",
            "formula": getattr(link, "formula", None),
            "element_source": getattr(link, "element_source", None) or "own",
            "variable_overrides": dict(getattr(link, "variable_overrides", None) or {}),
            "status": link.status,
            "source_model_version": link.source_model_version,
            "last_applied_quantity": link.last_applied_quantity,
            "last_pulled_at": link.last_pulled_at,
            "last_applied_at": link.last_applied_at,
            "created_by": link.created_by,
            "applied_by": link.applied_by,
            "metadata": dict(link.metadata_ or {}),
        }

    async def _evaluate_link(self, snap: Mapping[str, Any]) -> dict[str, Any]:
        """Compute one link against the latest model versions, with its health.

        An 'own' link reads its own elements; an 'inherit' link (Issue #592)
        reads those of the nearest BIM-linked ancestor, now, so an element
        linked to the section later reaches the line on the next refresh.
        """
        inherit = snap.get("element_source") == "inherit"
        ancestor_id: uuid.UUID | None = None
        if inherit:
            ancestor_id, by_model = await self._inherit_source(snap["position_id"])
        else:
            by_model = {snap["model_id"]: list(snap["element_stable_ids"])}

        quantity = Decimal("0")
        contributing: list[str] = []
        missing: list[str] = []
        missing_vars: list[str] = []
        values: list[Decimal] = []
        stable_ids: list[str] = []
        latest_model_id: uuid.UUID = snap["model_id"]
        latest_version = ""
        for index, (model_id, sids) in enumerate(by_model.items()):
            resolved_id, version = await self._resolve_latest_model_id(model_id)
            if index == 0:
                latest_model_id, latest_version = resolved_id, version
            detail = await self._compute_link_detail(
                model_id=resolved_id,
                stable_ids=sids,
                quantity_field=snap["quantity_field"],
                aggregation=snap["aggregation"],
                projection_mode=snap.get("projection_mode") or "field",
                formula=snap.get("formula"),
                variable_overrides=snap.get("variable_overrides"),
            )
            stable_ids.extend(sids)
            contributing.extend(detail.contributing)
            missing.extend(detail.missing)
            values.extend(detail.values)
            missing_vars.extend(v for v in detail.missing_variables if v not in missing_vars)
            if len(by_model) == 1:
                quantity = detail.quantity
        if len(by_model) > 1:
            if snap["aggregation"] == "count":
                quantity = Decimal(len(contributing))
            else:
                quantity = self._aggregate_quantities(values, snap["aggregation"])

        health = {
            "kept": len(contributing),
            "left_out": len(missing),
            "missing_variables": missing_vars,
            "ancestor_position_id": str(ancestor_id) if ancestor_id else None,
            "ancestor_has_elements": (not inherit) or bool(by_model),
            "checked_at": datetime.now(UTC).isoformat(),
        }
        return {
            "quantity": quantity,
            "contributing": contributing,
            "missing": missing,
            "missing_variables": missing_vars,
            "stable_ids": stable_ids,
            "latest_model_id": latest_model_id,
            "latest_version": latest_version,
            "ancestor_id": ancestor_id,
            "health": health,
        }

    async def _store_link_health(self, snap: Mapping[str, Any], health: dict[str, Any], **fields: Any) -> None:
        """Persist the health of a compute in ``metadata["health"]`` (plus any fields)."""
        meta = dict(snap.get("metadata") or {})
        meta["health"] = health
        await self.quantity_link_repo.update_fields(snap["id"], metadata_=meta, **fields)

    async def create_quantity_link(
        self,
        position_id: uuid.UUID,
        data: QuantityLinkCreate,
        *,
        created_by: uuid.UUID | None = None,
    ) -> QuantityLinkResponse:
        """Bind a position numeric field to a set of BIM model elements.

        Creating the link does NOT change the position quantity - it only
        records the extraction rule + provenance. Validates that the
        position and model exist and live in the same project so a link
        can never cross a tenancy boundary.

        An ``inherit`` link (Issue #592) names no elements: it reads those of
        the nearest ancestor section linked to the model. A line that still
        has elements or links of its own would then have two sources for one
        quantity, so it is refused unless ``replace_own`` is set, in which case
        the own element links, ``cad_element_ids`` and quantity links are
        removed in the same transaction.

        Raises:
            HTTPException 404: position or model not found.
            HTTPException 400: model belongs to a different project, or an
                inherit link on a section or below no BIM-linked section.
            HTTPException 409: inherit link on a line with own elements or
                links and ``replace_own`` not set.
        """
        position = await self.position_repo.get_by_id(position_id)
        if position is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=translate("errors.position_not_found", locale=get_locale()),
            )
        position_boq_id = position.boq_id
        position_is_section = _is_section(position)
        position_cad_ids = list(position.cad_element_ids or [])
        boq = await self.get_boq(position_boq_id)
        boq_project_id = boq.project_id

        from app.modules.bim_hub.models import BIMModel

        model_id = data.model_id
        if data.element_source == "inherit":
            if position_is_section:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="A section has no quantity of its own; link the lines under it",
                )
            _ancestor_id, by_model = await self._inherit_source(position_id)
            if not by_model:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="No section above this position is linked to model elements",
                )
            model_id = next(iter(by_model))
            own_links = await self.quantity_link_repo.list_for_position(position_id)
            own_link_ids = [link.id for link in own_links]
            own_elements = await self._position_model_elements(position_id, position_cad_ids)
            if own_link_ids or own_elements or position_cad_ids:
                if not data.replace_own:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail="This position has model elements or quantity links of its own",
                    )
                await self._drop_own_model_links(position_id, own_link_ids)

        model = (await self.session.execute(select(BIMModel).where(BIMModel.id == model_id))).scalar_one_or_none()
        if model is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="BIM model not found")
        if model.project_id != boq_project_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Model belongs to a different project than the BOQ",
            )

        link = QuantityLink(
            position_id=position_id,
            boq_id=position_boq_id,
            model_id=model_id,
            element_stable_ids=list(data.element_stable_ids),
            # Issue #347: formula-mode links leave quantity_field empty (the
            # schema validator normalises None -> "") since the column is NOT NULL.
            quantity_field=data.quantity_field or "",
            target_field=data.target_field,
            aggregation=data.aggregation,
            projection_mode=data.projection_mode,
            formula=data.formula,
            element_source=data.element_source,
            variable_overrides=dict(data.variable_overrides),
            status="active",
            source_model_version=str(model.version) if model.version else None,
            created_by=created_by,
            metadata_={},
        )
        link = await self.quantity_link_repo.create(link)
        snap = self._link_snapshot(link)
        await self._refresh_link_health(snap)
        await _safe_publish(
            "boq.quantity_link.created",
            {
                "link_id": str(snap["id"]),
                "position_id": str(position_id),
                "boq_id": str(position_boq_id),
                "model_id": str(model_id),
                "element_source": data.element_source,
            },
            session=self.session,
        )
        refreshed = await self.quantity_link_repo.get_by_id(snap["id"])
        return QuantityLinkResponse.model_validate(refreshed)

    async def _refresh_link_health(self, snap: Mapping[str, Any]) -> None:
        """Compute a link now and store its health; a failure never blocks the caller."""
        try:
            async with self.session.begin_nested():
                result = await self._evaluate_link(snap)
                await self._store_link_health(snap, result["health"])
        except Exception:  # noqa: BLE001 - health is advisory, the link itself stands
            logger.warning("quantity link %s: health check failed", snap.get("id"), exc_info=True)

    async def _drop_own_model_links(self, position_id: uuid.UUID, link_ids: list[uuid.UUID]) -> None:
        """Remove a line's own element links, model ids and quantity links (replace_own)."""
        from sqlalchemy import delete as sa_delete

        from app.modules.bim_hub.models import BOQElementLink

        await self.session.execute(sa_delete(BOQElementLink).where(BOQElementLink.boq_position_id == position_id))
        for link_id in link_ids:
            await self.quantity_link_repo.delete(link_id)
        await self.position_repo.update_fields(position_id, cad_element_ids=[], cad_model_id=None)

    async def update_quantity_link(self, link_id: uuid.UUID, data: QuantityLinkUpdate) -> QuantityLinkResponse:
        """Replace the imposed variables of a link (and optionally its formula).

        Changing the rule never changes the position quantity: the next
        refresh shows the new figure for review, and apply writes it.

        Raises:
            HTTPException 404: link not found.
        """
        link = await self.quantity_link_repo.get_by_id(link_id)
        if link is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Quantity link not found")
        fields: dict[str, Any] = {"variable_overrides": dict(data.variable_overrides)}
        if data.formula is not None:
            fields["formula"] = data.formula
            fields["projection_mode"] = "formula"
            fields["quantity_field"] = ""
        if data.aggregation is not None:
            fields["aggregation"] = data.aggregation
        snap = self._link_snapshot(link)
        await self.quantity_link_repo.update_fields(link_id, **fields)
        snap.update(fields)
        await self._refresh_link_health(snap)
        refreshed = await self.quantity_link_repo.get_by_id(link_id)
        return QuantityLinkResponse.model_validate(refreshed)

    async def list_quantity_links(self, position_id: uuid.UUID) -> list[QuantityLinkResponse]:
        """List every quantity link bound to a single position."""
        links = await self.quantity_link_repo.list_for_position(position_id)
        return [QuantityLinkResponse.model_validate(link) for link in links]

    async def list_boq_quantity_links(self, boq_id: uuid.UUID) -> list[QuantityLinkResponse]:
        """Every quantity link of a bill with its last health, for the grid warnings."""
        await self.get_boq(boq_id)  # 404 guard
        links = await self.quantity_link_repo.list_for_boq(boq_id)
        return [QuantityLinkResponse.model_validate(link) for link in links]

    async def quantity_link_rule_block(self, boq_id: uuid.UUID) -> list[dict[str, Any]]:
        """Inherit links in the shape the ``boq.quantity_link.*`` rules read.

        The ancestor is resolved now (cheap, database only); the missing
        variables are those the last compute recorded.
        """
        out: list[dict[str, Any]] = []
        for link in await self.quantity_link_repo.list_for_boq(boq_id):
            snap = self._link_snapshot(link)
            if snap["element_source"] != "inherit":
                continue
            ancestor_id, by_model = await self._inherit_source(snap["position_id"])
            health = snap["metadata"].get("health") if isinstance(snap["metadata"].get("health"), dict) else {}
            out.append(
                {
                    "link_id": str(snap["id"]),
                    "position_id": str(snap["position_id"]),
                    "ancestor_position_id": str(ancestor_id) if ancestor_id else None,
                    "ancestor_has_elements": bool(by_model),
                    "missing_variables": list(health.get("missing_variables") or []),
                    "left_out": int(health.get("left_out") or 0),
                    "kept": int(health.get("kept") or 0),
                }
            )
        return out

    async def _copy_quantity_links(
        self,
        links: list[dict[str, Any]],
        *,
        boq_id: uuid.UUID,
        position_map: Mapping[str, uuid.UUID],
    ) -> int:
        """Recreate link snapshots on remapped positions; links of unmapped positions are dropped."""
        created = 0
        for snap in links:
            new_position_id = position_map.get(str(snap.get("position_id")))
            if new_position_id is None:
                continue
            try:
                model_id = uuid.UUID(str(snap.get("model_id")))
            except (ValueError, TypeError):
                continue
            self.session.add(
                QuantityLink(
                    position_id=new_position_id,
                    boq_id=boq_id,
                    model_id=model_id,
                    element_stable_ids=list(snap.get("element_stable_ids") or []),
                    quantity_field=snap.get("quantity_field") or "",
                    target_field=snap.get("target_field") or "quantity",
                    aggregation=snap.get("aggregation") or "sum",
                    projection_mode=snap.get("projection_mode") or "field",
                    formula=snap.get("formula"),
                    element_source=snap.get("element_source") or "own",
                    variable_overrides=dict(snap.get("variable_overrides") or {}),
                    status=snap.get("status") or "active",
                    source_model_version=snap.get("source_model_version"),
                    last_applied_quantity=snap.get("last_applied_quantity"),
                    last_pulled_at=snap.get("last_pulled_at"),
                    last_applied_at=snap.get("last_applied_at"),
                    created_by=_as_uuid(snap.get("created_by")),
                    applied_by=_as_uuid(snap.get("applied_by")),
                    metadata_=dict(snap.get("metadata") or {}),
                )
            )
            created += 1
        if created:
            await self.session.flush()
        return created

    @staticmethod
    def _serialisable_link(snap: Mapping[str, Any]) -> dict[str, Any]:
        """A link snapshot as JSON for ``BOQSnapshot.snapshot_data``."""
        out: dict[str, Any] = {}
        for key, value in snap.items():
            if key in {"id", "boq_id"}:
                continue
            out[key] = str(value) if isinstance(value, uuid.UUID) else value
        return out

    async def delete_quantity_link(self, link_id: uuid.UUID) -> None:
        """Delete a quantity link. Idempotent - 404s an unknown id.

        Deleting a link never touches the position quantity: the value
        the link last applied stays put, it just stops being tracked.
        """
        link = await self.quantity_link_repo.get_by_id(link_id)
        if link is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Quantity link not found")
        await self.quantity_link_repo.delete(link_id)

    async def refresh_quantity_links(self, boq_id: uuid.UUID) -> QuantityLinkRefreshResponse:
        """Re-pull every link in a BOQ against the latest model version.

        For each link: resolve the model's newest revision, recompute the
        bound quantity via the extraction rule, and compare against the
        position's current stored value. Links whose computed value
        differs are flipped to ``stale`` (persisted) and surfaced in the
        review payload. NOTHING is written to the position here - applying
        the pull is an explicit, human-confirmed second step (the architecture guide
        §7). The health of each compute is stored on the link.

        Returns:
            A review payload: per link the old/new/delta + the elements
            that contributed and any that went missing.
        """
        await self.get_boq(boq_id)  # 404 guard
        links = await self.quantity_link_repo.list_for_boq(boq_id)

        # Snapshot every link's scalar fields BEFORE the loop so each iteration
        # reviews the link as it was when the run started and never reloads one
        # a previous ``update_fields`` touched, which raises MissingGreenlet.
        snapshots = [self._link_snapshot(link) for link in links]

        rows: list[QuantityLinkRefreshRow] = []
        stale_count = 0
        now_iso = datetime.now(UTC).isoformat()

        for snap in snapshots:
            position = await self.position_repo.get_by_id(snap["position_id"])
            if position is None:
                # Position deleted out from under the link - drop the link
                # so a refresh self-heals (CASCADE normally handles this;
                # belt-and-braces for any orphan).
                await self.quantity_link_repo.delete(snap["id"])
                continue
            pos_ordinal = position.ordinal
            pos_description = position.description
            pos_unit = position.unit
            pos_quantity = position.quantity

            result = await self._evaluate_link(snap)
            contributing = result["contributing"]
            missing = result["missing"]
            old_qty = _to_decimal(pos_quantity)
            new_qty_q = _to_decimal(_quantize_money_str(result["quantity"]))
            delta = new_qty_q - old_qty
            changed = delta != 0

            if not result["health"]["ancestor_has_elements"]:
                new_status = "broken"
                message = "No section above this position is linked to model elements"
                changed = False
            elif not contributing and missing:
                new_status = "broken"
                message = "No bound elements resolve in the latest model version"
            elif changed:
                new_status = "stale"
                message = "Source element quantities changed"
            else:
                new_status = "active"
                message = ""

            # Persist status, health and provenance of this probe (never the value).
            await self._store_link_health(
                snap,
                result["health"],
                status=new_status,
                last_pulled_at=now_iso,
                source_model_version=(result["latest_version"] or snap["source_model_version"]),
            )
            if new_status == "stale":
                stale_count += 1

            rows.append(
                QuantityLinkRefreshRow(
                    link_id=snap["id"],
                    position_id=snap["position_id"],
                    ordinal=pos_ordinal,
                    description=pos_description,
                    quantity_field=snap["quantity_field"],
                    target_field=snap["target_field"],
                    aggregation=snap["aggregation"],
                    unit=pos_unit,
                    old_quantity=_quantize_money_str(old_qty),
                    new_quantity=_quantize_money_str(new_qty_q),
                    delta=_quantize_money_str(delta),
                    changed=changed,
                    status=new_status,
                    contributing_elements=contributing,
                    missing_element_ids=missing,
                    message=message,
                    element_source=snap["element_source"],
                    inherited_from_position_id=result["ancestor_id"],
                    missing_variables=result["missing_variables"],
                )
            )

        return QuantityLinkRefreshResponse(
            boq_id=boq_id,
            checked=len(rows),
            stale=stale_count,
            rows=rows,
        )

    async def apply_quantity_links(
        self,
        boq_id: uuid.UUID,
        link_ids: list[uuid.UUID],
        *,
        applied_by: uuid.UUID | None = None,
        metadata_by_position: dict[uuid.UUID, dict[str, Any]] | None = None,
    ) -> QuantityLinkApplyResponse:
        """Apply re-pulled quantities to the chosen positions (human gate).

        Only the links explicitly listed in ``link_ids`` are applied -
        this is the confirm step of the propose→review→apply contract.
        For each, the latest-model quantity is recomputed, written to the
        position's ``target_field`` (with ``total`` recomputed exactly via
        ``quantity * unit_rate``), and a provenance record is appended to
        ``position.metadata.model_quantity_pull`` so the figure's origin
        is auditable and never silently overwritten. ``metadata_by_position``
        lets a caller fold its own metadata keys into that same single write.

        Raises:
            HTTPException 404: BOQ not found.
            HTTPException 409: the BOQ is locked.
        """
        await self._ensure_not_locked(boq_id)
        # Snapshot link scalar fields up front so each iteration works from the
        # pre-run values rather than reloading a link the per-iteration
        # ``update_fields`` rewrote, which raises MissingGreenlet.
        snap_by_id: dict[uuid.UUID, dict] = {
            link.id: self._link_snapshot(link) for link in await self.quantity_link_repo.list_for_boq(boq_id)
        }

        # v4.2.2 Round 2 Wave C: snapshot every bound position's scalar
        # state in ONE bulk query up front so the per-link loop doesn't
        # fan out into N ``get_by_id`` round-trips. A position mutated by an
        # earlier iteration is re-read deliberately rather than read
        # half-updated.
        position_ids_to_load: list[uuid.UUID] = []
        seen_position_ids: set[uuid.UUID] = set()
        for link_id in link_ids:
            snap = snap_by_id.get(link_id)
            if snap is None:
                continue
            pid = snap["position_id"]
            if pid in seen_position_ids:
                continue
            seen_position_ids.add(pid)
            position_ids_to_load.append(pid)
        pos_snap_by_id: dict[uuid.UUID, dict] = {
            p.id: {
                "id": p.id,
                "ordinal": p.ordinal,
                "quantity": p.quantity,
                "unit_rate": p.unit_rate,
                "metadata_": dict(p.metadata_ or {}),
            }
            for p in await self.position_repo.list_by_ids(position_ids_to_load)
        }
        mutated_position_ids: set[uuid.UUID] = set()

        results: list[QuantityLinkApplyResultRow] = []
        applied = 0
        skipped = 0
        now_iso = datetime.now(UTC).isoformat()

        for link_id in link_ids:
            snap = snap_by_id.get(link_id)
            if snap is None:
                skipped += 1
                results.append(
                    QuantityLinkApplyResultRow(
                        link_id=link_id,
                        position_id=link_id,  # placeholder; unknown link
                        ordinal="",
                        applied=False,
                        old_quantity="0",
                        new_quantity="0",
                        message="Link not found in this BOQ",
                    )
                )
                continue

            position_id = snap["position_id"]
            position: Any
            if position_id in mutated_position_ids or position_id not in pos_snap_by_id:
                position = await self.position_repo.get_by_id(position_id)
            else:
                position = SimpleNamespace(**pos_snap_by_id[position_id])
            if position is None:
                skipped += 1
                results.append(
                    QuantityLinkApplyResultRow(
                        link_id=link_id,
                        position_id=snap["position_id"],
                        ordinal="",
                        applied=False,
                        old_quantity="0",
                        new_quantity="0",
                        message="Bound position no longer exists",
                    )
                )
                continue

            result = await self._evaluate_link(snap)
            new_qty = result["quantity"]
            contributing = result["contributing"]
            missing = result["missing"]
            pos_ordinal = position.ordinal
            if not result["health"]["ancestor_has_elements"] or (not contributing and missing):
                skipped += 1
                await self._store_link_health(snap, result["health"])
                results.append(
                    QuantityLinkApplyResultRow(
                        link_id=link_id,
                        position_id=snap["position_id"],
                        ordinal=pos_ordinal,
                        applied=False,
                        old_quantity=_quantize_money_str(position.quantity),
                        new_quantity=_quantize_money_str(new_qty),
                        message="No bound elements resolve - not applied",
                    )
                )
                continue

            old_qty_str = _quantize_money_str(position.quantity)
            new_qty_str = _quantize_money_str(new_qty)
            new_total = _compute_total(new_qty_str, position.unit_rate)

            # Append (never replace) a provenance record so the history of
            # model-driven pulls on this position is fully auditable.
            meta = dict(position.metadata_ or {})
            meta.update((metadata_by_position or {}).get(position_id) or {})
            history = list(meta.get("model_quantity_pull_history") or [])
            provenance = {
                "link_id": str(snap["id"]),
                "model_id": str(snap["model_id"]),
                "resolved_model_id": str(result["latest_model_id"]),
                "model_version": result["latest_version"],
                "quantity_field": snap["quantity_field"],
                "aggregation": snap["aggregation"],
                "projection_mode": snap.get("projection_mode") or "field",
                "formula": snap.get("formula"),
                "element_source": snap["element_source"],
                "inherited_from_position_id": str(result["ancestor_id"]) if result["ancestor_id"] else None,
                "variable_overrides": dict(snap.get("variable_overrides") or {}),
                "element_stable_ids": list(result["stable_ids"]),
                "contributing_elements": contributing,
                "missing_element_ids": missing,
                "missing_variables": result["missing_variables"],
                "old_quantity": old_qty_str,
                "new_quantity": new_qty_str,
                "applied_at": now_iso,
                "applied_by": str(applied_by) if applied_by else None,
            }
            history.append(provenance)
            meta["model_quantity_pull"] = provenance
            meta["model_quantity_pull_history"] = history

            await self.position_repo.update_fields(
                snap["position_id"],
                quantity=new_qty_str,
                total=new_total,
                metadata_=meta,
            )
            mutated_position_ids.add(snap["position_id"])
            await self._store_link_health(
                snap,
                result["health"],
                status="active",
                last_applied_quantity=new_qty_str,
                last_applied_at=now_iso,
                applied_by=applied_by,
                source_model_version=(result["latest_version"] or snap["source_model_version"]),
            )
            applied += 1
            results.append(
                QuantityLinkApplyResultRow(
                    link_id=link_id,
                    position_id=snap["position_id"],
                    ordinal=pos_ordinal,
                    applied=True,
                    old_quantity=old_qty_str,
                    new_quantity=new_qty_str,
                    message="Applied",
                )
            )

        await _safe_publish(
            "boq.quantity_link.applied",
            {"boq_id": str(boq_id), "applied": applied, "skipped": skipped},
            session=self.session,
        )
        return QuantityLinkApplyResponse(
            boq_id=boq_id,
            applied=applied,
            skipped=skipped,
            results=results,
        )

    # ── Feature 2: estimate baseline / line-level comparison ──────────────

    async def compare_boqs(
        self,
        base_boq_id: uuid.UUID,
        other_boq_id: uuid.UUID,
    ) -> BOQCompareResponse:
        """Classify every line difference between two BOQs (pure read).

        Positions are paired by ``reference_code`` first (the stable reuse
        identity, Issue #127) then by ``ordinal``. Each pair is classified
        as ``qty_changed`` / ``rate_changed`` / ``changed`` / ``unchanged``;
        positions only in ``base`` are ``removed``, only in ``other`` are
        ``added``. Lines that repeat a key are paired by ordinal, then in
        order, so every line counts exactly once.

        Money is rebased into the project's base currency via the existing
        FX table (the same ``_resolve_project_fx`` /
        ``_position_total_in_base`` path the structured view + exports use)
        so a multi-currency estimate compares consistently. Section
        headers (no unit) are skipped - they carry no money.

        Raises:
            HTTPException 404: either BOQ not found.
        """
        base_boq = await self.get_boq(base_boq_id)
        other_boq = await self.get_boq(other_boq_id)

        base_positions = await self.position_repo.list_all_for_boq(base_boq_id)
        other_positions = await self.position_repo.list_all_for_boq(other_boq_id)

        # FX context for each side resolved independently - the two BOQs
        # may even sit in different projects (a baseline imported as a
        # standalone). Rebase each side with its own project's table.
        base_fx_ccy, base_fx_map = await self._resolve_project_fx(base_boq_id)
        other_fx_ccy, other_fx_map = await self._resolve_project_fx(other_boq_id)
        # The comparison currency is the BASE boq's project currency (the
        # baseline is the reference frame).
        compare_ccy = base_fx_ccy or other_fx_ccy
        # The baseline's table also converts the other bill, or the two cannot be subtracted.
        same_ccy = not base_fx_ccy or not other_fx_ccy or base_fx_ccy == other_fx_ccy
        cross_rate = Decimal("1") if same_ccy else resource_fx_factor(other_fx_ccy, base_fx_ccy, base_fx_map)
        comparable = cross_rate is not None

        def _delta(new: Decimal, old: Decimal) -> str | None:
            return _quantize_money_str(new - old) if comparable else None

        def _line_ccy(pos: Position, project_ccy: str) -> str:
            return _position_currency(pos) or project_ccy

        base_audit = _TotalAudit(base_fx_ccy, base_fx_map)
        other_audit = _TotalAudit(other_fx_ccy, other_fx_map)

        def _match_key(pos: Position) -> str:
            rc = (getattr(pos, "reference_code", None) or "").strip()
            if rc:
                return f"rc:{rc}"
            return f"ord:{pos.ordinal.strip()}"

        def _index(positions: list[Position]) -> dict[str, list[Position]]:
            out: dict[str, list[Position]] = {}
            for p in positions:
                if not _is_section(p):
                    out.setdefault(_match_key(p), []).append(p)
            return out

        base_idx = _index(base_positions)
        other_idx = _index(other_positions)

        rows: list[ComparePositionRow] = []
        summary = CompareSummary(base_currency=compare_ccy)

        old_dc_base = Decimal("0")
        new_dc_base = Decimal("0")

        pairs: list[tuple[str, Position | None, Position | None]] = []
        for key in dict.fromkeys([*base_idx, *other_idx]):
            olds, news = base_idx.get(key, []), other_idx.get(key, [])
            summary.duplicate_keys += max(len(olds) - 1, 0) + max(len(news) - 1, 0)
            for n, (b, o) in enumerate(_pair_repeated(olds, news), start=1):
                pairs.append((key if n == 1 else f"{key}#{n}", b, o))

        for key, b, o in pairs:
            if b is not None:
                # Issue #111 (skolodi) - resource-currency-aware so a
                # base-budget diff converts USD-resource positions too.
                b_total_base = _leaf_total_base_with_resources(b, base_fx_map, base_fx_ccy)
                old_dc_base += b_total_base
                base_audit.add(b)
            else:
                b_total_base = Decimal("0")
            if o is not None:
                o_total_base = _leaf_total_base_with_resources(o, other_fx_map, other_fx_ccy)
                if cross_rate is not None:
                    o_total_base *= cross_rate
                new_dc_base += o_total_base
                other_audit.add(o)
            else:
                o_total_base = Decimal("0")

            if b is not None and o is None:
                summary.removed += 1
                rows.append(
                    ComparePositionRow(
                        change_type="removed",
                        match_key=key,
                        reference_code=getattr(b, "reference_code", None),
                        ordinal=b.ordinal,
                        description=b.description,
                        unit=b.unit,
                        old_quantity=_quantize_money_str(b.quantity),
                        old_unit_rate=_quantize_money_str(b.unit_rate),
                        old_total=_quantize_money_str(b.total),
                        old_total_base=_quantize_money_str(b_total_base),
                        currency=_position_currency(b),
                        total_delta_base=_delta(Decimal("0"), b_total_base),
                    )
                )
                continue

            if b is None and o is not None:
                summary.added += 1
                rows.append(
                    ComparePositionRow(
                        change_type="added",
                        match_key=key,
                        reference_code=getattr(o, "reference_code", None),
                        ordinal=o.ordinal,
                        description=o.description,
                        unit=o.unit,
                        new_quantity=_quantize_money_str(o.quantity),
                        new_unit_rate=_quantize_money_str(o.unit_rate),
                        new_total=_quantize_money_str(o.total),
                        new_total_base=_quantize_money_str(o_total_base),
                        currency=_position_currency(o),
                        total_delta_base=_delta(o_total_base, Decimal("0")),
                    )
                )
                continue

            # Both present - classify what moved using exact Decimal.
            # (the add/remove branches above already ``continue``d, so
            # reaching here means both sides resolved a position).
            qty_changed = _to_decimal(b.quantity) != _to_decimal(o.quantity)
            # 100 EUR turned into 100 USD is a new rate, whatever the digits say.
            old_ccy, new_ccy = _line_ccy(b, base_fx_ccy), _line_ccy(o, other_fx_ccy)
            rate_changed = _to_decimal(b.unit_rate) != _to_decimal(o.unit_rate) or bool(
                old_ccy and new_ccy and old_ccy != new_ccy
            )
            if qty_changed and rate_changed:
                change_type = "changed"
                summary.changed += 1
            elif qty_changed:
                change_type = "qty_changed"
                summary.qty_changed += 1
            elif rate_changed:
                change_type = "rate_changed"
                summary.rate_changed += 1
            else:
                change_type = "unchanged"
                summary.unchanged += 1

            rows.append(
                ComparePositionRow(
                    change_type=change_type,
                    match_key=key,
                    reference_code=getattr(o, "reference_code", None) or getattr(b, "reference_code", None),
                    ordinal=o.ordinal,
                    description=o.description,
                    unit=o.unit,
                    old_quantity=_quantize_money_str(b.quantity),
                    new_quantity=_quantize_money_str(o.quantity),
                    old_unit_rate=_quantize_money_str(b.unit_rate),
                    new_unit_rate=_quantize_money_str(o.unit_rate),
                    old_total=_quantize_money_str(b.total),
                    new_total=_quantize_money_str(o.total),
                    old_total_base=_quantize_money_str(b_total_base),
                    new_total_base=_quantize_money_str(o_total_base),
                    currency=_position_currency(o),
                    total_delta_base=_delta(o_total_base, b_total_base),
                )
            )

        summary.old_direct_cost_base = _quantize_money_str(old_dc_base)
        summary.new_direct_cost_base = _quantize_money_str(new_dc_base)
        summary.direct_cost_delta_base = _delta(new_dc_base, old_dc_base)
        summary.comparable = comparable
        summary.other_currency = compare_ccy if comparable else other_fx_ccy
        summary.old_fx_missing = [FxMissingAmount(**m) for m in base_audit.flags()["fx_missing"]]
        summary.new_fx_missing = [FxMissingAmount(**m) for m in other_audit.flags()["fx_missing"]]

        return BOQCompareResponse(
            base_boq_id=base_boq_id,
            other_boq_id=other_boq_id,
            base_boq_name=base_boq.name,
            other_boq_name=other_boq.name,
            summary=summary,
            rows=rows,
        )

    # ── AI-powered classification ─────────────────────────────────────────

    async def classify_position(
        self,
        description: str,
        unit: str,
        project_standard: str,
    ) -> list[dict[str, Any]]:
        """Suggest classification codes for a position using vector similarity.

        Encodes the description as a vector, searches the cost database for
        similar items, extracts their classification codes, and ranks by
        frequency weighted by similarity score.

        Args:
            description: Position description text.
            unit: Unit of measurement (used to build a richer query).
            project_standard: Target standard - "din276", "nrm", or "masterformat".

        Returns:
            List of suggestion dicts with keys: standard, code, label, confidence.
            Returns empty list if vector DB is unavailable.
        """
        try:
            from app.core.vector import encode_texts_async, vector_search
        except Exception:
            logger.debug("Vector module not available for classify_position")
            return []

        # Build a richer query text for embedding
        query_text = description
        if unit:
            query_text = f"{description} [{unit}]"

        try:
            vectors = await encode_texts_async([query_text])
        except Exception:
            logger.debug("Embedding failed for classify_position")
            return []

        query_vec = vectors[0]

        try:
            import asyncio

            matches = await asyncio.to_thread(vector_search, query_vec, None, 10)
            matches = await cost_scope.visible_hits(self.session, matches)
        except Exception:
            logger.debug("Vector search failed for classify_position")
            return []

        if not matches:
            return []

        # Aggregate classification codes by frequency x similarity
        code_scores: dict[str, float] = {}
        code_labels: dict[str, str] = {}

        for match in matches:
            score = max(float(match.get("score", 0.0)), 0.0)  # clamp negative distances
            code = str(match.get("code", "")).strip()
            desc = str(match.get("description", "")).strip()

            if not code or score <= 0:
                continue

            if code not in code_scores:
                code_scores[code] = 0.0
                code_labels[code] = desc
            code_scores[code] += score

        if not code_scores:
            return []

        # Rank by aggregated score, take top 5
        ranked = sorted(code_scores.items(), key=lambda x: x[1], reverse=True)[:5]

        # Normalize confidence to 0..1 range
        max_score = ranked[0][1] if ranked else 1.0
        max_score = max(max_score, 0.001)

        suggestions: list[dict[str, Any]] = []
        for code, score in ranked:
            confidence = round(max(0.0, min(score / max_score, 1.0)), 3)
            suggestions.append(
                {
                    "standard": project_standard,
                    "code": code,
                    "label": code_labels.get(code, ""),
                    "confidence": confidence,
                }
            )

        return suggestions

    # ── AI-powered rate suggestion ────────────────────────────────────────

    async def suggest_rate(
        self,
        description: str,
        unit: str,
        classification: dict[str, Any],
        region: str | None,
    ) -> dict[str, Any]:
        """Suggest a market rate for a position using vector similarity search.

        Encodes the description, searches the cost database for similar items,
        filters by unit if provided, and computes a weighted average rate.

        Args:
            description: Position description text.
            unit: Unit of measurement for filtering.
            classification: Classification dict (unused currently, reserved).
            region: Optional region filter for vector search.

        Returns:
            Dict with keys: suggested_rate, confidence, source, matches.
            Returns zero rate with empty matches if vector DB is unavailable.
        """
        empty_result: dict[str, Any] = {
            "suggested_rate": 0.0,
            "confidence": 0.0,
            "source": "vector_search",
            "matches": [],
        }

        try:
            from app.core.vector import encode_texts_async, vector_search
        except Exception:
            logger.debug("Vector module not available for suggest_rate")
            return empty_result

        query_text = description
        if unit:
            query_text = f"{description} [{unit}]"

        try:
            vectors = await encode_texts_async([query_text])
        except Exception:
            logger.debug("Embedding failed for suggest_rate")
            return empty_result

        query_vec = vectors[0]

        try:
            import asyncio

            matches = await asyncio.to_thread(vector_search, query_vec, region, 10)
            matches = await cost_scope.visible_hits(self.session, matches)
        except Exception:
            logger.debug("Vector search failed for suggest_rate")
            return empty_result

        if not matches:
            return empty_result

        # Filter by matching unit if provided
        if unit:
            unit_lower = unit.lower().strip()
            unit_filtered = [m for m in matches if str(m.get("unit", "")).lower().strip() == unit_lower]
            # If filtering removes everything, keep all matches
            if unit_filtered:
                matches = unit_filtered

        # Calculate weighted average rate (weighted by similarity score)
        total_weight = 0.0
        weighted_sum = 0.0
        rate_matches: list[dict[str, Any]] = []

        for m in matches:
            rate = float(m.get("rate", 0.0))
            score = float(m.get("score", 0.0))

            if rate <= 0:
                continue

            weighted_sum += rate * score
            total_weight += score

            rate_matches.append(
                {
                    "code": str(m.get("code", "")),
                    "description": str(m.get("description", "")),
                    "rate": round(rate, 2),
                    "region": str(m.get("region", "")),
                    "score": round(score, 4),
                }
            )

        if total_weight == 0:
            return empty_result

        suggested_rate = round(weighted_sum / total_weight, 2)

        # Confidence based on average similarity score and match count
        avg_score = total_weight / len(rate_matches) if rate_matches else 0.0
        match_factor = min(len(rate_matches) / 5.0, 1.0)
        confidence = round(avg_score * match_factor, 3)

        return {
            "suggested_rate": suggested_rate,
            "confidence": min(confidence, 1.0),
            "source": "vector_search",
            "matches": rate_matches,
        }

    # ── Anomaly detection ─────────────────────────────────────────────────

    async def check_anomalies(self, boq_id: uuid.UUID) -> dict[str, Any]:
        """Check all positions in a BOQ for pricing anomalies.

        For each position with a description and unit_rate > 0, uses vector
        search to find 5-10 similar items. Computes p25, median, p75 of
        matched rates. Flags positions whose rate deviates significantly from
        the market range.

        Thresholds:
        - rate > 3x median  -> severity "error"
        - rate > 2x median  -> severity "warning"
        - rate < 0.3x median -> severity "warning" (suspiciously low)

        Args:
            boq_id: Target BOQ identifier.

        Returns:
            Dict with keys: anomalies (list), positions_checked (int).

        Raises:
            HTTPException 404 if BOQ not found.
        """
        boq_data = await self.get_boq_with_positions(boq_id)

        try:
            from app.core.vector import encode_texts_async, vector_search
        except Exception:
            logger.debug("Vector module not available for check_anomalies")
            return {"anomalies": [], "positions_checked": 0}

        import asyncio

        MAX_POSITIONS = 80  # Limit to prevent timeout

        # Collect eligible positions
        eligible: list[Any] = []
        for pos in boq_data.positions:
            if not pos.description or pos.unit_rate <= 0:
                continue
            if pos.unit and pos.unit.strip().lower() == "section":
                continue
            eligible.append(pos)
            if len(eligible) >= MAX_POSITIONS:
                break

        if not eligible:
            return {"anomalies": [], "positions_checked": 0}

        # Batch encode all descriptions in a single call
        query_texts = []
        for pos in eligible:
            qt = pos.description
            if pos.unit:
                qt = f"{pos.description} [{pos.unit}]"
            query_texts.append(qt)

        try:
            all_vectors = await encode_texts_async(query_texts)
        except Exception:
            logger.debug("Batch embedding failed for check_anomalies")
            return {"anomalies": [], "positions_checked": 0}

        # Search for each position in parallel
        async def _search_one(idx: int) -> list[dict]:
            try:
                return await asyncio.to_thread(vector_search, all_vectors[idx], None, 10)
            except Exception:
                return []

        all_matches = await asyncio.gather(*[_search_one(i) for i in range(len(eligible))])
        # One visibility lookup for the whole batch, after the parallel
        # searches: the session cannot be shared between them.
        try:
            allowed = await cost_scope.visible_hits(self.session, [hit for hits in all_matches for hit in hits])
        except Exception:
            logger.debug("Visibility check failed for check_anomalies", exc_info=True)
            return {"anomalies": [], "positions_checked": 0}
        allowed_ids = {str(hit.get("id")) for hit in allowed}
        all_matches = [[hit for hit in hits if str(hit.get("id")) in allowed_ids] for hits in all_matches]

        def _percentile_val(data: list[float], pct: float) -> float:
            # Callers guarantee at least two rates, so this is never None here.
            return float(percentile(data, pct) or 0.0)

        anomalies: list[dict[str, Any]] = []

        for pos, matches in zip(eligible, all_matches, strict=False):
            if not matches:
                continue

            # Filter by matching unit if possible
            if pos.unit:
                unit_lower = pos.unit.lower().strip()
                unit_filtered = [m for m in matches if str(m.get("unit", "")).lower().strip() == unit_lower]
                if unit_filtered:
                    matches = unit_filtered

            # Extract rates from matches
            rates = [float(m.get("rate", 0.0)) for m in matches if float(m.get("rate", 0.0)) > 0]

            if len(rates) < 2:
                continue

            sorted_rates = sorted(rates)

            p25 = round(_percentile_val(sorted_rates, 25), 2)
            median = round(_percentile_val(sorted_rates, 50), 2)
            p75 = round(_percentile_val(sorted_rates, 75), 2)

            if median <= 0:
                continue

            # BUG-B-011: ``pos.unit_rate`` is now an exact Decimal. This
            # anomaly heuristic mixes it with float market percentiles, so
            # cast to float locally - heuristic comparison does not need
            # sub-cent exactness (the exact value is preserved in storage
            # and in the JSON response).
            current_rate = float(pos.unit_rate)
            market_range = {"p25": p25, "median": median, "p75": p75}

            severity: str | None = None
            message = ""

            if current_rate > 3.0 * median:
                severity = "error"
                message = (
                    f"Unit rate {current_rate:.2f} is more than 3x the "
                    f"market median {median:.2f}. Likely a pricing error."
                )
            elif current_rate > 2.0 * median:
                severity = "warning"
                message = (
                    f"Unit rate {current_rate:.2f} is more than 2x the market median {median:.2f}. Review recommended."
                )
            elif current_rate < 0.3 * median:
                severity = "warning"
                message = (
                    f"Unit rate {current_rate:.2f} is less than 30% of the "
                    f"market median {median:.2f}. Suspiciously low."
                )

            if severity:
                anomalies.append(
                    {
                        "position_id": str(pos.id),
                        "field": "unit_rate",
                        "current_value": round(current_rate, 2),
                        "market_range": market_range,
                        "severity": severity,
                        "message": message,
                        "suggestion": median,
                    }
                )

        return {
            "anomalies": anomalies,
            "positions_checked": len(eligible),
        }

    # ── AI Cost Finder (vector search) ──────────────────────────────────

    async def search_cost_items(
        self,
        query: str,
        unit: str | None = None,
        region: str | None = None,
        limit: int = 15,
        min_score: float = 0.3,
    ) -> dict[str, Any]:
        """Search cost items using vector similarity.

        Encodes query text, searches the vector DB, filters by min_score and
        optionally by unit, then enriches results with full DB records
        (components, classification) from the SQL cost_items table.

        Args:
            query: Natural-language description to search for.
            unit: Optional unit filter (exact match, case-insensitive).
            region: Optional region filter passed to vector search.
            limit: Max results to return (1-30).
            min_score: Minimum similarity score threshold (0.0-1.0).

        Returns:
            Dict with keys: results, total_found, query_embedding_ms, search_ms.
        """
        import asyncio
        import time

        empty: dict[str, Any] = {
            "results": [],
            "total_found": 0,
            "query_embedding_ms": 0,
            "search_ms": 0,
        }

        try:
            from app.core.vector import encode_texts_async, vector_search
        except Exception:
            logger.debug("Vector module not available for search_cost_items")
            return empty

        # Build richer query text
        query_text = query
        if unit:
            query_text = f"{query} [{unit}]"

        # Encode
        t0 = time.monotonic()
        try:
            vectors = await encode_texts_async([query_text])
        except Exception:
            logger.debug("Embedding failed for search_cost_items")
            return empty
        embed_ms = round((time.monotonic() - t0) * 1000, 1)

        # Search (request more than limit to allow filtering)
        t1 = time.monotonic()
        try:
            raw_matches = await asyncio.to_thread(vector_search, vectors[0], region, min(limit * 2, 30))
            raw_matches = await cost_scope.visible_hits(self.session, raw_matches)
        except Exception:
            logger.debug("Vector search failed for search_cost_items")
            return empty
        search_ms = round((time.monotonic() - t1) * 1000, 1)

        # Filter by min_score and unit
        filtered = []
        for m in raw_matches:
            score = float(m.get("score", 0))
            if score < min_score:
                continue
            if unit:
                m_unit = str(m.get("unit", "")).lower().strip()
                if m_unit and m_unit != unit.lower().strip():
                    continue
            filtered.append(m)

        filtered = filtered[:limit]

        if not filtered:
            return {**empty, "query_embedding_ms": embed_ms, "search_ms": search_ms}

        # Enrich from SQL DB (components, classification)
        from app.modules.costs.repository import CostItemRepository

        cost_repo = CostItemRepository(self.session)
        codes = [str(m.get("code", "")) for m in filtered]
        db_items = await cost_repo.get_by_codes(codes)
        db_map = {item.code: item for item in db_items}

        results = []
        for m in filtered:
            code = str(m.get("code", ""))
            db_item = db_map.get(code)
            results.append(
                {
                    "id": str(m.get("id", "")),
                    "code": code,
                    "description": str(m.get("description", "")),
                    "unit": str(m.get("unit", "")),
                    "rate": round(float(m.get("rate", 0)), 2),
                    "region": str(m.get("region", "")),
                    "score": round(float(m.get("score", 0)), 4),
                    "classification": (db_item.classification or {}) if db_item else {},
                    "components": (db_item.components or []) if db_item else [],
                    "currency": (db_item.currency if db_item else "") or "",
                }
            )

        return {
            "results": results,
            "total_found": len(results),
            "query_embedding_ms": embed_ms,
            "search_ms": search_ms,
        }

    # ── LLM-powered AI features ──────────────────────────────────────────────

    async def _get_ai_client(self, user_id: str) -> tuple[str, str, str | None]:
        """Resolve AI provider, API key, and the user's model-id override.

        Returns:
            Tuple of (provider, api_key, model_override_or_none). The model
            override (Settings > AI) is honored so a provider like OpenRouter
            uses the model the user picked rather than a hardcoded default -
            issue #138.

        Raises:
            HTTPException 400: If no API key is configured.
        """
        import uuid as _uuid

        from app.modules.ai.ai_client import resolve_provider_key_model
        from app.modules.ai.repository import AISettingsRepository

        settings_repo = AISettingsRepository(self.session)
        uid = _uuid.UUID(user_id)
        settings = await settings_repo.get_by_user_id(uid)

        try:
            return resolve_provider_key_model(settings)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            ) from exc

    async def _call_llm(self, user_id: str, system: str, prompt: str) -> tuple[str, str, int]:
        """Call LLM and return (raw_text, provider, tokens_used)."""
        from app.modules.ai.ai_client import call_ai

        provider, api_key, model_override = await self._get_ai_client(user_id)
        raw_text, tokens = await call_ai(
            provider=provider,
            api_key=api_key,
            system=system,
            prompt=prompt,
            max_tokens=2048,
            model=model_override,
        )
        return raw_text, provider, tokens

    async def enhance_description(
        self,
        user_id: str,
        description: str,
        unit: str = "m2",
        classification: dict[str, str] | None = None,
        locale: str = "en",
    ) -> dict[str, Any]:
        """Enhance a BOQ position description using LLM.

        Args:
            user_id: Current user's ID (for API key resolution).
            description: Short position description to enhance.
            unit: Unit of measurement.
            classification: Optional classification codes.
            locale: User's language for AI response text.

        Returns:
            Dict with enhanced_description, specifications, standards, confidence.
        """
        from app.modules.ai.ai_client import extract_json
        from app.modules.boq.ai_prompts import (
            ENHANCE_DESCRIPTION_PROMPT,
            ENHANCE_DESCRIPTION_SYSTEM,
            with_locale,
        )

        cls_str = ", ".join(f"{k}: {v}" for k, v in (classification or {}).items()) or "none"
        prompt = ENHANCE_DESCRIPTION_PROMPT.format(
            description=description,
            unit=unit,
            classification=cls_str,
        )

        raw_text, provider, tokens = await self._call_llm(
            user_id,
            with_locale(ENHANCE_DESCRIPTION_SYSTEM, locale),
            prompt,
        )
        parsed = extract_json(raw_text)

        if not isinstance(parsed, dict):
            return {
                "enhanced_description": description,
                "specifications": [],
                "standards": [],
                "confidence": 0.0,
                "model_used": provider,
                "tokens_used": tokens,
            }

        return {
            "enhanced_description": str(parsed.get("enhanced_description", description)),
            "specifications": parsed.get("specifications", []),
            "standards": parsed.get("standards", []),
            "confidence": max(0.0, min(float(parsed.get("confidence", 0.5)), 1.0)),
            "model_used": provider,
            "tokens_used": tokens,
        }

    async def suggest_prerequisites(
        self,
        user_id: str,
        description: str,
        unit: str = "m2",
        classification: dict[str, str] | None = None,
        existing_descriptions: list[str] | None = None,
        locale: str = "en",
    ) -> dict[str, Any]:
        """Suggest prerequisite/related positions for a BOQ item.

        Args:
            user_id: Current user's ID.
            description: Target position description.
            unit: Unit of measurement.
            classification: Optional classification codes.
            existing_descriptions: Descriptions already in the BOQ (to avoid duplicates).
            locale: User's language for AI response text.

        Returns:
            Dict with suggestions list, model_used, tokens_used.
        """
        from app.modules.ai.ai_client import extract_json
        from app.modules.boq.ai_prompts import (
            SUGGEST_PREREQUISITES_PROMPT,
            SUGGEST_PREREQUISITES_SYSTEM,
            with_locale,
        )

        cls_str = ", ".join(f"{k}: {v}" for k, v in (classification or {}).items()) or "none"
        existing = "\n".join(f"  - {d}" for d in (existing_descriptions or [])[:30]) or "  (none)"

        prompt = SUGGEST_PREREQUISITES_PROMPT.format(
            description=description,
            unit=unit,
            classification=cls_str,
            existing_positions=existing,
        )

        raw_text, provider, tokens = await self._call_llm(
            user_id,
            with_locale(SUGGEST_PREREQUISITES_SYSTEM, locale),
            prompt,
        )
        parsed = extract_json(raw_text)

        if not isinstance(parsed, list):
            return {"suggestions": [], "model_used": provider, "tokens_used": tokens}

        suggestions = []
        for item in parsed[:8]:
            if not isinstance(item, dict):
                continue
            suggestions.append(
                {
                    "description": str(item.get("description", "")),
                    "unit": str(item.get("unit", "lsum")),
                    "typical_rate_eur": round(float(item.get("typical_rate_eur", 0)), 2),
                    "relationship": str(item.get("relationship", "companion")),
                    "reason": str(item.get("reason", "")),
                }
            )

        return {"suggestions": suggestions, "model_used": provider, "tokens_used": tokens}

    async def check_scope_completeness(
        self,
        user_id: str,
        boq_id: Any,
        project_type: str = "general",
        region: str = "",
        currency: str = "",
        locale: str = "en",
    ) -> dict[str, Any]:
        """Check BOQ scope completeness using LLM analysis.

        Sends a summary of all BOQ positions to the LLM and asks it to
        identify missing trades, work packages, and critical items.

        Args:
            user_id: Current user's ID.
            boq_id: Target BOQ identifier.
            project_type: Type of construction project.
            region: Project region.
            currency: Currency code.

        Returns:
            Dict with completeness_score, missing_items, warnings, summary.
        """
        from app.modules.ai.ai_client import extract_json
        from app.modules.boq.ai_prompts import CHECK_SCOPE_PROMPT, CHECK_SCOPE_SYSTEM, with_locale

        # Fetch BOQ positions
        boq = await self.boq_repo.get_by_id(boq_id)
        if not boq:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail=translate("errors.boq_not_found", locale=get_locale())
            )

        # Unbounded read: the analysis reports total_positions and summarises the
        # whole BOQ, so the paginated list_for_boq (1000-row cap, returns a tuple)
        # would both under-state a large tender and hand back the wrong shape.
        positions = await self.position_repo.list_all_for_boq(boq_id)
        if not positions:
            return {
                "completeness_score": 0.0,
                "missing_items": [],
                "warnings": ["BOQ is empty - no positions to analyze."],
                "summary": "Empty BOQ.",
                "model_used": "",
                "tokens_used": 0,
            }

        # Build summary (truncate to avoid token overflow)
        grand_total = 0.0
        summary_lines = []
        for p in positions[:80]:
            desc = (p.description or "")[:80]
            qty = float(p.quantity or 0)
            rate = float(p.unit_rate or 0)
            total = qty * rate
            grand_total += total
            unit = p.unit or ""
            line = f"  - {p.ordinal or ''} | {desc} | {unit} | qty={qty:.1f} | rate={rate:.2f}"
            summary_lines.append(line)

        prompt = CHECK_SCOPE_PROMPT.format(
            project_type=project_type,
            region=region,
            total_positions=len(positions),
            currency=currency,
            grand_total=f"{grand_total:,.2f}",
            positions_summary="\n".join(summary_lines),
        )

        raw_text, provider, tokens = await self._call_llm(
            user_id,
            with_locale(CHECK_SCOPE_SYSTEM, locale),
            prompt,
        )
        parsed = extract_json(raw_text)

        if not isinstance(parsed, dict):
            return {
                "completeness_score": 0.0,
                "missing_items": [],
                "warnings": ["AI analysis failed to produce structured results."],
                "summary": "",
                "model_used": provider,
                "tokens_used": tokens,
            }

        missing = []
        for item in parsed.get("missing_items", [])[:10]:
            if not isinstance(item, dict):
                continue
            missing.append(
                {
                    "description": str(item.get("description", "")),
                    "category": str(item.get("category", "")),
                    "priority": str(item.get("priority", "medium")),
                    "reason": str(item.get("reason", "")),
                    "estimated_rate": round(float(item.get("estimated_rate", 0)), 2),
                    "unit": str(item.get("unit", "lsum")),
                }
            )

        return {
            "completeness_score": max(0.0, min(float(parsed.get("completeness_score", 0)), 1.0)),
            "missing_items": missing,
            "warnings": [str(w) for w in parsed.get("warnings", [])],
            "summary": str(parsed.get("summary", "")),
            "model_used": provider,
            "tokens_used": tokens,
        }

    async def escalate_rate(
        self,
        user_id: str,
        description: str,
        unit: str,
        rate: float,
        currency: str = "",
        base_year: int = 2023,
        target_year: int = 2026,
        region: str = "",
        locale: str = "en",
    ) -> dict[str, Any]:
        """Escalate a unit rate to current prices using LLM analysis.

        Args:
            user_id: Current user's ID.
            description: Position description.
            unit: Unit of measurement.
            rate: Current unit rate.
            currency: Currency code.
            base_year: Year the rate was established.
            target_year: Target year for escalation.
            region: Project region.

        Returns:
            Dict with escalated_rate, escalation_percent, factors, reasoning.
        """
        from app.modules.ai.ai_client import extract_json
        from app.modules.boq.ai_prompts import (
            ESCALATE_RATE_PROMPT,
            ESCALATE_RATE_SYSTEM,
            with_locale,
        )

        prompt = ESCALATE_RATE_PROMPT.format(
            description=description,
            unit=unit,
            rate=rate,
            currency=currency,
            base_year=base_year,
            target_year=target_year,
            region=region,
        )

        raw_text, provider, tokens = await self._call_llm(
            user_id,
            with_locale(ESCALATE_RATE_SYSTEM, locale),
            prompt,
        )
        parsed = extract_json(raw_text)

        if not isinstance(parsed, dict):
            return {
                "original_rate": rate,
                "escalated_rate": rate,
                "escalation_percent": 0.0,
                "factors": {},
                "confidence": "low",
                "reasoning": "AI analysis failed.",
                "model_used": provider,
                "tokens_used": tokens,
            }

        factors = parsed.get("factors", {})
        if not isinstance(factors, dict):
            factors = {}

        return {
            "original_rate": rate,
            "escalated_rate": round(float(parsed.get("escalated_rate", rate)), 2),
            "escalation_percent": round(float(parsed.get("escalation_percent", 0)), 1),
            "factors": {
                "material_inflation": round(float(factors.get("material_inflation", 0)), 1),
                "labor_cost_change": round(float(factors.get("labor_cost_change", 0)), 1),
                "regional_adjustment": round(float(factors.get("regional_adjustment", 0)), 1),
            },
            "confidence": str(parsed.get("confidence", "medium")),
            "reasoning": str(parsed.get("reasoning", "")),
            "model_used": provider,
            "tokens_used": tokens,
        }

    # ── Project Intelligence (RFC 25) ──────────────────────────────────────

    # Project Intelligence widgets fire on every project page load and
    # iterate every position in Python. A 10K-position project is the
    # high end of realistic load; cap at 2× that so a runaway project
    # can't OOM the worker. Anything bigger is genuinely abusive and
    # the widgets degrade to "first 20K" which is still a useful Pareto.
    _PI_POSITION_CAP = 20_000

    async def _list_positions_for_project(self, project_id: uuid.UUID) -> list[Position]:
        """Return every non-section Position of the bills that make up the project's estimate.

        Capped at ``_PI_POSITION_CAP`` to bound memory use on the always-on
        Project Intelligence widgets.
        """
        from sqlalchemy import select as _select
        from sqlalchemy.orm import noload as _noload

        from app.modules.boq.project_bills import governing_boq_ids

        # These always-on widgets only read scalar columns of each position
        # (total/quantity/classification/...); suppress the children/parent
        # selectin eager loads so this project-wide fetch is a single query
        # instead of three (main + parent_id IN (...) + id IN (...)).
        stmt = (
            _select(Position)
            .where(Position.boq_id.in_(await governing_boq_ids(self.session, [project_id])))
            .where(not_(section_row_clause()))
            .order_by(Position.sort_order, Position.ordinal)
            .limit(self._PI_POSITION_CAP)
            .options(_noload(Position.children), _noload(Position.parent))
        )
        rows = await self.session.execute(stmt)
        return list(rows.scalars().all())

    async def get_line_items(
        self,
        project_id: uuid.UUID,
        *,
        group: Literal["cost"] = "cost",
        top_n: int = 20,
    ) -> list[dict[str, Any]]:
        """Top-N line items by cost for the Pareto widget (RFC 25). ``group`` is always 'cost'."""
        top_n = max(1, min(top_n, 200))
        positions = await self._list_positions_for_project(project_id)
        if not positions:
            return []

        base, fx_map = await self._resolve_project_fx_by_project(project_id)
        audit = _TotalAudit(base, fx_map)
        priced: list[tuple[Decimal, Position]] = []
        for pos in positions:
            if is_priced_leaf(pos):
                audit.add(pos)
                priced.append((_leaf_total_base_with_resources(pos, fx_map, base), pos))
        flags = audit.flags()
        aggregate = sum((amount for amount, _ in priced), Decimal("0"))
        priced.sort(key=lambda row: (-row[0], row[1].ordinal or ""))

        results: list[dict[str, Any]] = []
        for total, pos in priced[:top_n]:
            share = float(total / aggregate) if aggregate > 0 else 0.0
            results.append(
                {
                    "position_id": str(pos.id),
                    "description": pos.description or "",
                    "unit": pos.unit,
                    "quantity": _str_to_float(pos.quantity),
                    "unit_rate": _to_decimal(pos.unit_rate),
                    "unit_rate_currency": _position_currency(pos) or base,
                    "total_cost": _round_currency(total, base),
                    "currency": base,
                    "share_of_total": round(share, 6),
                    "is_share_complete": flags["is_total_complete"],
                    "fx_missing": flags["fx_missing"],
                }
            )
        return results

    async def get_cost_rollup(
        self,
        project_id: uuid.UUID,
        *,
        group_by: str = "din276",
    ) -> list[dict[str, Any]]:
        """Aggregate position totals by classification code (RFC 25)."""
        effective_key = "din276" if group_by == "cost_code" else group_by
        positions = await self._list_positions_for_project(project_id)
        if not positions:
            return []

        # Convert each position total to the project BASE currency before
        # bucketing so foreign-currency lines are not blended into the base
        # rollup (consistent with get_boq_structured). Best-effort FX: a
        # lookup failure degrades to raw sums rather than a 500.
        base_ccy, fx_map = await self._resolve_project_fx_by_project(project_id)

        buckets: dict[str, dict[str, Any]] = {}
        audits: dict[str, _TotalAudit] = {}
        for pos in positions:
            classification = pos.classification or {}
            code = str(classification.get(effective_key) or "").strip()
            key = code or "(unclassified)"
            entry = buckets.setdefault(
                key,
                {"code": key, "label": key, "total": Decimal("0"), "position_count": 0},
            )
            entry["total"] += _leaf_total_base_with_resources(pos, fx_map, base_ccy or "")
            entry["position_count"] += 1
            audits.setdefault(key, _TotalAudit(base_ccy, fx_map)).add(pos)

        rows = list(buckets.values())
        rows.sort(key=lambda r: (-r["total"], r["code"]))
        for row in rows:
            row["total"] = float(_round_currency(row["total"], base_ccy))
            row["currency"] = base_ccy
            row.update(audits[row["code"]].flags())
        return rows

    async def get_anomalies(self, project_id: uuid.UUID) -> list[dict[str, Any]]:
        """Statistical anomaly detection for v1.9.1 (RFC 25)."""
        positions = await self._list_positions_for_project(project_id)
        if not positions:
            return []

        anomalies: list[dict[str, Any]] = []

        # format: missing / zero required fields
        for pos in positions:
            unit = pos.unit or ""
            qty = _str_to_float(pos.quantity)
            rate = _str_to_float(pos.unit_rate)
            missing: list[str] = []
            if not unit.strip():
                missing.append("unit")
            if qty <= 0:
                missing.append("quantity")
            if rate <= 0:
                missing.append("unit_rate")
            if missing:
                anomalies.append(
                    {
                        "position_id": str(pos.id),
                        "ordinal": pos.ordinal or "",
                        "description": pos.description or "",
                        "type": "format",
                        "severity": "error" if "unit_rate" in missing else "warning",
                        "detail": f"Missing or zero: {', '.join(missing)}",
                        "value": None,
                        "reference": None,
                    }
                )

        # outlier: z-score > 3 within classification group
        groups: dict[str, list[tuple[Position, float]]] = {}
        for pos in positions:
            rate = _str_to_float(pos.unit_rate)
            if rate <= 0:
                continue
            classification = pos.classification or {}
            group_key = (
                str(classification.get("din276") or "")
                or str(classification.get("masterformat") or "")
                or str(classification.get("nrm") or "")
                or "(unclassified)"
            )
            groups.setdefault(group_key, []).append((pos, rate))

        for _group_key, items in groups.items():
            if len(items) < 4:
                continue
            rates = [r for _, r in items]
            mean = sum(rates) / len(rates)
            variance = sum((r - mean) ** 2 for r in rates) / len(rates)
            stddev = variance**0.5
            if stddev <= 0:
                continue
            for pos, rate in items:
                z = (rate - mean) / stddev
                if abs(z) > 3.0:
                    anomalies.append(
                        {
                            "position_id": str(pos.id),
                            "ordinal": pos.ordinal or "",
                            "description": pos.description or "",
                            "type": "outlier",
                            "severity": "warning",
                            "detail": (f"Unit rate {rate:.2f} is {z:+.2f}\u03c3 from the group mean {mean:.2f}"),
                            "value": round(rate, 2),
                            "reference": round(mean, 2),
                        }
                    )

        # jump: > 2x median of immediate neighbours (within same BOQ)
        by_boq: dict[uuid.UUID, list[Position]] = {}
        for pos in positions:
            by_boq.setdefault(pos.boq_id, []).append(pos)

        for boq_positions in by_boq.values():
            ordered = sorted(boq_positions, key=lambda p: (p.sort_order, p.ordinal or ""))
            for idx, pos in enumerate(ordered):
                rate = _str_to_float(pos.unit_rate)
                if rate <= 0:
                    continue
                neighbours: list[float] = []
                for offset in (-2, -1, 1, 2):
                    n_idx = idx + offset
                    if 0 <= n_idx < len(ordered):
                        n_rate = _str_to_float(ordered[n_idx].unit_rate)
                        if n_rate > 0:
                            neighbours.append(n_rate)
                if len(neighbours) < 2:
                    continue
                neighbours.sort()
                mid = len(neighbours) // 2
                median = neighbours[mid] if len(neighbours) % 2 == 1 else (neighbours[mid - 1] + neighbours[mid]) / 2
                if median > 0 and rate > 2 * median:
                    anomalies.append(
                        {
                            "position_id": str(pos.id),
                            "ordinal": pos.ordinal or "",
                            "description": pos.description or "",
                            "type": "jump",
                            "severity": "warning",
                            "detail": (f"Unit rate {rate:.2f} exceeds 2x the neighbour median {median:.2f}"),
                            "value": round(rate, 2),
                            "reference": round(median, 2),
                        }
                    )

        return anomalies
