# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠5D Cost Model service - business logic for EVM, budgets, and cash flow.

Stateless service layer.  Handles:
- EVM snapshot creation and S-curve data
- Dashboard KPIs aggregation
- Budget generation from BOQ positions
- Cash flow generation from budget schedule
- Event publishing for inter-module communication
"""

import logging
import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_EVEN, ROUND_HALF_UP, Decimal, InvalidOperation
from types import SimpleNamespace
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import record_provenance as provenance
from app.core.cost_types import BUDGET_CATEGORIES, CostTypeShare, normalize_cost_type, split_by_cost_type
from app.core.cost_types import OTHER as OTHER_COST_TYPE
from app.core.currency_registry import money_quantum
from app.core.events import event_bus
from app.core.i18n import get_locale
from app.core.json_merge import merge_metadata
from app.core.validation.messages import translate
from app.modules.boq.budget_basis import is_priced_leaf, is_section_row
from app.modules.costmodel.contract_exposure import compute_contract_exposure
from app.modules.costmodel.cost_type_rules import SPLIT_BASIS_NO_RESOURCES, SPLIT_BASIS_UNPRICED
from app.modules.costmodel.models import (
    BudgetLine,
    CashFlow,
    ControlAccount,
    CostLine,
    CostSnapshot,
    LabourWorkerDay,
)
from app.modules.costmodel.repository import (
    BudgetLineRepository,
    CashFlowRepository,
    ControlAccountRepository,
    CostLineRepository,
    CostSpineRepository,
    PositionAllocationRepository,
    SnapshotRepository,
    _amount_in_base,
)
from app.modules.costmodel.schemas import (
    BudgetCategoryRow,
    BudgetLineCreate,
    BudgetLineUpdate,
    BudgetSummary,
    BudgetSyncStatus,
    CashFlowCreate,
    CashFlowData,
    CashFlowPeriod,
    ContractExposureGroup,
    ContractExposureResponse,
    ControlAccountCreate,
    ControlAccountResponse,
    ControlAccountUpdate,
    CostLineCreate,
    CostLineLinks,
    CostLineResponse,
    CostLineRollupResponse,
    CostLineUpdate,
    DashboardResponse,
    EVMResponse,
    SCurveData,
    SCurvePeriod,
    SnapshotCreate,
    SnapshotUpdate,
    SpineGenerationResult,
    SpineRollupResponse,
    WhatIfAdjustments,
    WhatIfResult,
)

_logger_ev = logging.getLogger(__name__ + ".events")


async def _safe_publish(name: str, data: dict, source_module: str = "") -> None:
    try:
        event_bus.publish_detached(name, data, source_module=source_module)
    except Exception:
        _logger_ev.debug("Event publish skipped: %s", name)


logger = logging.getLogger(__name__)

# Allowed cost categories for an actual-cost posting (Gap B). Mirrors the
# BudgetLine.category doc plus the what-if/dashboard category vocabulary. An
# empty / None category is always allowed (the "uncategorised" sentinel).
_ACTUAL_COST_CATEGORIES = BUDGET_CATEGORIES

# metadata.kind marker for budget lines auto-maintained by actual-cost postings.
_ACTUAL_POSTING_MARKER = "actual_posting_auto"


#: Budget line metadata key recording how a bill position's total was split over cost types.
COST_TYPE_SPLIT_KEY = "cost_type_split"
SPLIT_BASIS_RESOURCES = "resources"


def _budget_lines_by_cost_type(
    project_id: uuid.UUID,
    boq_id: uuid.UUID,
    pos: Any,
    total: Decimal,
    currency: str,
    shares: list[CostTypeShare],
    *,
    origin: Any,
    unpriced: list[str] | None = None,
    weight_total: Decimal | None = None,
) -> list[BudgetLine]:
    """One budget line per cost type of a bill position, each traceable to the resources it was cut by.

    A position without usable resources becomes a single ``other`` line for its
    whole total, marked so the ``cost_types`` rules can ask for a breakdown. Resource
    rows that had no exchange rate to the project currency are named in
    ``unpriced`` and recorded on every line, so the split is never silently short.
    """
    if weight_total is None:
        weight_total = sum((s.weight for s in shares), Decimal("0"))
    if shares:
        parts = [
            (
                s.cost_type,
                s.amount,
                {
                    "basis": SPLIT_BASIS_RESOURCES,
                    "weight": str(s.weight),
                    "weight_total": str(weight_total),
                    "resource_count": s.resource_count,
                },
            )
            for s in shares
        ]
    else:
        basis = SPLIT_BASIS_UNPRICED if unpriced else SPLIT_BASIS_NO_RESOURCES
        parts = [(OTHER_COST_TYPE, total, {"basis": basis})]
    out: list[BudgetLine] = []
    for cost_type, amount, split in parts:
        out.append(
            BudgetLine(
                project_id=project_id,
                boq_position_id=pos.id,
                category=cost_type,
                description=f"{pos.ordinal} - {pos.description[:200]}",
                planned_amount=str(amount),
                committed_amount="0",
                actual_amount="0",
                forecast_amount=str(amount),
                currency=currency,
                metadata_={
                    provenance.KEY: provenance.make(
                        "boq_position",
                        "oe_boq",
                        boq_position_id=str(pos.id),
                        quantity=str(pos.quantity),
                        rate={"unit_rate": str(pos.unit_rate), "ordinal": pos.ordinal, "boq_id": str(boq_id)},
                        origin=origin,
                    ),
                    COST_TYPE_SPLIT_KEY: {
                        **split,
                        "position_total": str(total),
                        **({"unpriced_resources": unpriced} if unpriced else {}),
                    },
                },
            )
        )
    return out


def _resource_label(row: Any) -> str:
    """A resource row's name for a finding: its code and description, else its type."""
    if not isinstance(row, dict):
        return ""
    parts = [str(row.get(k) or "").strip() for k in ("code", "name", "description")]
    return " ".join(p for p in parts if p) or str(row.get("type") or "")


def _canonical_category(raw: str) -> str:
    """A budget category as stored: resource spellings fold into the cost type, anything else is kept as typed."""
    return normalize_cost_type(raw) or raw


def _evm_dec(value: object) -> Decimal:
    """A stored money sum as a finite Decimal; 0 when empty or unreadable."""
    try:
        out = Decimal(str(value if value not in (None, "") else 0))
    except (InvalidOperation, ValueError):
        return Decimal("0")
    return out if out.is_finite() else Decimal("0")


def _str_to_float(value: str | None) -> float:
    """Convert a string-stored numeric value to float, defaulting to 0.0."""
    if value is None:
        return 0.0
    try:
        return float(value)
    except (ValueError, TypeError):
        return 0.0


def _str_to_decimal(value: str | None) -> Decimal:
    """Convert a Decimal-as-string aggregate to Decimal, defaulting to 0.

    Keeps money exact (v3 §10): the repository emits FX-converted sums as
    ``str(Decimal)``, so we parse them straight back to Decimal instead of
    going through float and losing precision.
    """
    if value is None:
        return Decimal("0")
    try:
        return Decimal(str(value))
    except (ValueError, TypeError, ArithmeticError):
        return Decimal("0")


def _index(numerator: Decimal, denominator: Decimal) -> float:
    """Performance index (EV / PV or EV / AC) to 4 places, half-even; 0.0 on a zero denominator."""
    if denominator == 0:
        return 0.0
    return float((numerator / denominator).quantize(Decimal("0.0001"), rounding=ROUND_HALF_EVEN))


def _safe_divide(numerator: float, denominator: float) -> float:
    """Safely divide two floats, returning 0.0 on zero denominator."""
    if denominator == 0.0:
        return 0.0
    return numerator / denominator


def _parse_iso_date(value: str | None) -> date | None:
    """Parse the leading ``YYYY-MM-DD`` of an ISO date/datetime string.

    Returns ``None`` when ``value`` is empty or unparseable, so callers can
    fall back gracefully instead of raising on dirty data.
    """
    if not value:
        return None
    try:
        return date.fromisoformat(value[:10])
    except (ValueError, TypeError):
        return None


def _phase_fraction(start: date, end: date, as_of: date) -> Decimal:
    """Fraction of a planned window [start, end] elapsed by ``as_of``.

    Linear distribution over the inclusive-exclusive day span. Clamped to
    ``[0, 1]``. A zero/negative span (start >= end, e.g. a milestone) counts
    as fully earned once ``as_of`` reaches ``start``.

    Args:
        start: Window planned start date.
        end: Window planned finish date.
        as_of: The valuation date (the EVM "data date" / today).

    Returns:
        A Decimal in ``[0, 1]``.
    """
    total_days = (end - start).days
    if total_days <= 0:
        return Decimal("1") if as_of >= start else Decimal("0")
    elapsed_days = (as_of - start).days
    if elapsed_days <= 0:
        return Decimal("0")
    if elapsed_days >= total_days:
        return Decimal("1")
    return Decimal(elapsed_days) / Decimal(total_days)


# Fallback chain a budget line walks to find the planned window over which its
# amount is time-phased. See :meth:`CostModelService._time_phased_pv`.
PVSource = str  # "activity" | "line_period" | "project_period" | "approximation"


def _variance_pct(planned: float, forecast: float) -> float:
    """Calculate variance percentage: (planned - forecast) / planned * 100."""
    if planned == 0.0:
        return 0.0
    return round((planned - forecast) / planned * 100.0, 2)


# ── Cost-overrun alerts (Gap D) ────────────────────────────────────────────────

# Cooldown between two overrun alerts for the same budget line (design §"Idempotent").
_OVERRUN_COOLDOWN = timedelta(hours=24)


def is_budget_line_overrun(planned: object, actual: object, threshold_pct: object) -> bool:
    """Return whether ``actual`` has breached the overrun threshold of ``planned``.

    Pure decision function (no I/O) so the overrun rule is unit-testable in
    isolation and reused identically by the subscriber. Money/percentage inputs
    are the Decimal-as-string column values; they are parsed defensively.

    The breach condition is ``actual >= planned * (1 + threshold_pct / 100)``.
    Returns ``False`` when:
        * the threshold is ``<= 0`` (alerting disabled - '0' is the sentinel);
        * ``planned`` is ``<= 0`` (no baseline to measure an overrun against);
        * any input fails to parse as a finite number.

    All arithmetic is Decimal so a million-currency baseline does not drift.
    """

    def _dec(value: object) -> Decimal | None:
        if value is None:
            return None
        try:
            d = Decimal(str(value))
        except (InvalidOperation, ValueError, TypeError):
            return None
        return d if d.is_finite() else None

    threshold = _dec(threshold_pct)
    if threshold is None or threshold <= 0:
        return False
    planned_d = _dec(planned)
    if planned_d is None or planned_d <= 0:
        return False
    actual_d = _dec(actual)
    if actual_d is None:
        return False

    limit = planned_d * (Decimal("1") + threshold / Decimal("100"))
    return actual_d >= limit


def split_cents(amount: Decimal, parts: int) -> list[Decimal]:
    """Split an amount into ``parts`` cent amounts that add back to it exactly (largest remainder).

    ``100 / 3`` is ``33.34, 33.33, 33.33``: the leftover cents go to the earliest parts.
    """
    total_cents = int((amount * 100).quantize(Decimal("1")))
    base, extra = divmod(abs(total_cents), parts)
    sign = -1 if total_cents < 0 else 1
    return [Decimal(sign * (base + (1 if i < extra else 0))) / 100 for i in range(parts)]


@dataclass(slots=True)
class BudgetSyncPlan:
    """The priced leaves of a bill, sorted by what a budget sync does with each."""

    wired: list[Any]
    new: list[Any]
    #: Copies whose original in another revision already has a budget line.
    carried: list[Any] = field(default_factory=list)
    carried_changed: int = 0
    #: Lines that may be renumbered copies of budgeted work; they block the sync.
    unmatched: list[Any] = field(default_factory=list)
    budgeted_revision: str = ""


class CostModelService:
    """Business logic for 5D Cost Model operations."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.snapshot_repo = SnapshotRepository(session)
        self.budget_repo = BudgetLineRepository(session)
        self.cashflow_repo = CashFlowRepository(session)

    async def _get_project_currency(self, project_id: uuid.UUID) -> str:
        """Return the project's configured currency.

        Currency is strictly data-driven - it comes from the project record
        and nowhere else. When the project has no currency set (or the lookup
        fails) we return an empty string rather than fabricating a default;
        the UI is responsible for rendering a currency-less number instead of
        silently mislabelling, e.g., USD costs as EUR.
        """
        try:
            from app.modules.projects.repository import ProjectRepository

            repo = ProjectRepository(self.session)
            project = await repo.get_by_id(project_id)
            return project.currency if project and project.currency else ""
        except Exception:
            return ""

    # ── Snapshot operations ────────────────────────────────────────────────

    async def create_snapshot(self, data: SnapshotCreate) -> CostSnapshot:
        """Create a monthly EVM snapshot.

        Computes SPI and CPI from the provided planned/earned/actual values
        if they are not explicitly set.

        R5 audit (May 2026): ``(project_id, period)`` must be unique.
        Pre-audit two snapshots for the same period silently coexisted -
        ``get_latest_for_project`` then picked one arbitrarily and EVM
        rollups flapped between them. The DB-level unique index added in
        migration v3108 is the belt to this in-process suspenders.

        Args:
            data: Snapshot creation payload.

        Returns:
            The newly created snapshot.

        Raises:
            HTTPException: 409 if a snapshot already exists for
                ``(project_id, period)``.
        """
        # ── Duplicate-period guard (R5 audit) ────────────────────────────
        existing = await self.snapshot_repo.get_for_project_period(data.project_id, data.period)
        if existing is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Snapshot for period {data.period} already exists for "
                    "this project. Update the existing snapshot instead "
                    "(PATCH /5d/snapshots/{snapshot_id})."
                ),
            )

        spi = data.spi
        cpi = data.cpi

        # Auto-compute indices if not provided (left at default 0). The ratio
        # is exact Decimal; float only at the boundary, the schema types it so.
        if spi == 0.0 and data.planned_cost > 0:
            spi = _index(data.earned_value, data.planned_cost)
        if cpi == 0.0 and data.actual_cost > 0:
            cpi = _index(data.earned_value, data.actual_cost)

        snapshot = CostSnapshot(
            project_id=data.project_id,
            period=data.period,
            planned_cost=str(data.planned_cost),
            earned_value=str(data.earned_value),
            actual_cost=str(data.actual_cost),
            forecast_eac=str(data.forecast_eac),
            spi=str(spi),
            cpi=str(cpi),
            notes=data.notes,
            metadata_=data.metadata,
        )
        snapshot = await self.snapshot_repo.create(snapshot)

        await _safe_publish(
            "costmodel.snapshot.created",
            {
                "snapshot_id": str(snapshot.id),
                "project_id": str(data.project_id),
                "period": data.period,
            },
            source_module="oe_costmodel",
        )

        logger.info(
            "EVM snapshot created: project=%s period=%s",
            data.project_id,
            data.period,
        )
        return snapshot

    async def get_snapshot(self, snapshot_id: uuid.UUID) -> CostSnapshot:
        """Get snapshot by ID. Raises 404 if not found."""
        snapshot = await self.snapshot_repo.get_by_id(snapshot_id)
        if snapshot is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Snapshot not found",
            )
        return snapshot

    async def list_snapshots(
        self,
        project_id: uuid.UUID,
        *,
        period_from: str | None = None,
        period_to: str | None = None,
        offset: int = 0,
        limit: int = 100,
    ) -> tuple[list[CostSnapshot], int]:
        """List EVM snapshots for a project with optional period range."""
        return await self.snapshot_repo.list_for_project(
            project_id,
            period_from=period_from,
            period_to=period_to,
            offset=offset,
            limit=limit,
        )

    async def update_snapshot(self, snapshot_id: uuid.UUID, data: SnapshotUpdate) -> CostSnapshot:
        """Update an EVM snapshot.

        Args:
            snapshot_id: Target snapshot identifier.
            data: Partial update payload.

        Returns:
            Updated snapshot.
        """
        snapshot = await self.get_snapshot(snapshot_id)

        fields = data.model_dump(exclude_unset=True)

        # Convert float values to strings for storage
        for key in (
            "planned_cost",
            "earned_value",
            "actual_cost",
            "forecast_eac",
            "spi",
            "cpi",
        ):
            if key in fields:
                fields[key] = str(fields[key])

        if "metadata" in fields:
            _incoming = fields.pop("metadata")
            fields["metadata_"] = (
                merge_metadata(getattr(snapshot, "metadata_", None), _incoming)
                if isinstance(_incoming, dict)
                else _incoming
            )

        if fields:
            await self.snapshot_repo.update_fields(snapshot_id, **fields)

        updated = await self.snapshot_repo.get_by_id(snapshot_id)
        if updated is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Snapshot not found after update",
            )
        return updated

    async def delete_snapshot(self, snapshot_id: uuid.UUID) -> None:
        """Delete an EVM cost snapshot. Raises 404 if not found.

        Emits a ``costmodel.snapshot.deleted`` event so downstream
        aggregates (portfolio dashboards, S-curve caches) can invalidate.
        """
        snapshot = await self.snapshot_repo.get_by_id(snapshot_id)
        if snapshot is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Snapshot not found",
            )

        project_id = str(snapshot.project_id)
        period = snapshot.period
        await self.snapshot_repo.delete(snapshot_id)

        await _safe_publish(
            "costmodel.snapshot.deleted",
            {
                "snapshot_id": str(snapshot_id),
                "project_id": project_id,
                "period": period,
            },
            source_module="oe_costmodel",
        )

        logger.info("EVM snapshot deleted: %s", snapshot_id)

    # ── Dashboard ──────────────────────────────────────────────────────────

    async def get_dashboard(self, project_id: uuid.UUID) -> DashboardResponse:
        """Aggregate all budget lines into summary KPIs.

        Computes total budget, committed, actual, forecast, variance,
        and pulls SPI/CPI from the latest EVM snapshot.

        Args:
            project_id: Target project.

        Returns:
            DashboardResponse with aggregated KPIs.
        """
        aggregates = await self.budget_repo.aggregate_by_project(project_id)

        # Money stays Decimal end-to-end (v3 §10). The repository returns the
        # FX-converted sums as Decimal-as-string; parse straight back to
        # Decimal rather than round-tripping through float, which would
        # reintroduce binary-float imprecision into the dashboard totals.
        total_budget = _str_to_decimal(aggregates["total_planned"])
        total_committed = _str_to_decimal(aggregates["total_committed"])
        total_actual = _str_to_decimal(aggregates["total_actual"])
        total_forecast = _str_to_decimal(aggregates["total_forecast"])
        variance = total_budget - total_forecast

        # Detect whether the budget lines span more than one currency. When
        # they do, the repo's per-line FX conversion may have blended an
        # unconverted foreign amount (missing fx_rate) into the totals, so
        # surface a flag the UI can warn on instead of trusting the sum.
        mixed_currency = len(await self.budget_repo.distinct_currencies(project_id)) > 1

        # Get SPI and CPI from latest snapshot
        spi = 0.0
        cpi = 0.0
        latest = await self.snapshot_repo.get_latest_for_project(project_id)
        if latest is not None:
            spi = _str_to_float(latest.spi)
            cpi = _str_to_float(latest.cpi)

        budget_status = "on_budget" if variance >= 0 else "over_budget"

        # Ratios stay float; compute variance % from the float view.
        budget_f = float(total_budget)
        variance_pct = _variance_pct(budget_f, float(total_forecast)) if budget_f > 0 else 0.0

        return DashboardResponse(
            total_budget=total_budget.quantize(Decimal("0.01")),
            total_committed=total_committed.quantize(Decimal("0.01")),
            total_actual=total_actual.quantize(Decimal("0.01")),
            total_forecast=round(float(total_forecast), 2),
            variance=round(float(variance), 2),
            variance_pct=round(variance_pct, 2),
            spi=round(spi, 4),
            cpi=round(cpi, 4),
            status=budget_status,
            currency=await self._get_project_currency(project_id),
            mixed_currency=mixed_currency,
        )

    # ── S-Curve ────────────────────────────────────────────────────────────

    async def get_s_curve(self, project_id: uuid.UUID) -> SCurveData:
        """Build S-curve time series from EVM snapshots.

        Each snapshot stores the standard EVM measures BCWS/BCWP/ACWP
        (planned_cost / earned_value / actual_cost). By definition these are
        *cumulative-to-date* values, and every other consumer in this module
        (dashboard, EVM, what-if) treats them as absolute totals. The S-curve
        therefore plots the snapshot values directly - re-summing them across
        periods (the previous behaviour) double-counted and produced curves
        that climbed far past BAC.

        Snapshots are returned ``period`` ascending by the repository, so the
        series is already chronologically ordered.

        Args:
            project_id: Target project.

        Returns:
            SCurveData with list of period data points.
        """
        snapshots, _ = await self.snapshot_repo.list_for_project(project_id, limit=1000)

        periods: list[SCurvePeriod] = []
        for snap in snapshots:
            periods.append(
                SCurvePeriod(
                    period=snap.period,
                    planned=round(_str_to_float(snap.planned_cost), 2),
                    earned=round(_str_to_float(snap.earned_value), 2),
                    actual=round(_str_to_float(snap.actual_cost), 2),
                )
            )

        # Fallback: if no snapshots, build S-curve from cash flow data
        if not periods:
            cash_flows, _ = await self.cashflow_repo.list_for_project(project_id)
            seen: set[str] = set()
            for cf in cash_flows:
                if cf.period in seen:
                    continue
                seen.add(cf.period)
                periods.append(
                    SCurvePeriod(
                        period=cf.period,
                        planned=round(_str_to_float(cf.cumulative_planned), 2),
                        earned=0.0,
                        actual=round(_str_to_float(cf.cumulative_actual), 2),
                    )
                )

        return SCurveData(periods=periods)

    # ── Cash Flow ──────────────────────────────────────────────────────────

    async def get_cash_flow(self, project_id: uuid.UUID) -> CashFlowData:
        """Build monthly cash flow data from cash flow entries.

        Args:
            project_id: Target project.

        Returns:
            CashFlowData with list of period data points.
        """
        entries, _ = await self.cashflow_repo.list_for_project(project_id, limit=1000)

        periods: list[CashFlowPeriod] = []
        for entry in entries:
            inflow = _str_to_float(entry.actual_inflow) or _str_to_float(entry.planned_inflow)
            outflow = _str_to_float(entry.actual_outflow) or _str_to_float(entry.planned_outflow)

            periods.append(
                CashFlowPeriod(
                    period=entry.period,
                    inflow=round(inflow, 2),
                    outflow=round(outflow, 2),
                    cumulative_planned=round(_str_to_float(entry.cumulative_planned), 2),
                    cumulative_actual=round(_str_to_float(entry.cumulative_actual), 2),
                )
            )

        return CashFlowData(periods=periods)

    async def create_cash_flow_entry(self, data: CashFlowCreate) -> CashFlow:
        """Create a manual cash flow entry.

        Args:
            data: Cash flow creation payload.

        Returns:
            The newly created cash flow entry.
        """
        entry = CashFlow(
            project_id=data.project_id,
            period=data.period,
            category=data.category,
            planned_inflow=str(data.planned_inflow),
            planned_outflow=str(data.planned_outflow),
            actual_inflow=str(data.actual_inflow),
            actual_outflow=str(data.actual_outflow),
            cumulative_planned=str(data.cumulative_planned),
            cumulative_actual=str(data.cumulative_actual),
            metadata_=data.metadata,
        )
        entry = await self.cashflow_repo.create(entry)

        await _safe_publish(
            "costmodel.cashflow.created",
            {
                "entry_id": str(entry.id),
                "project_id": str(data.project_id),
                "period": data.period,
            },
            source_module="oe_costmodel",
        )

        logger.info(
            "Cash flow entry created: project=%s period=%s",
            data.project_id,
            data.period,
        )
        return entry

    # ── Budget operations ──────────────────────────────────────────────────

    async def get_budget_summary(self, project_id: uuid.UUID) -> BudgetSummary:
        """Group budget lines by category and compute per-category totals.

        Args:
            project_id: Target project.

        Returns:
            BudgetSummary with per-category breakdown.
        """
        rows = await self.budget_repo.aggregate_by_category(project_id, include_unbudgeted_commitments=True)

        categories: list[BudgetCategoryRow] = []
        for row in rows:
            planned = _str_to_float(row["planned"])
            committed = _str_to_float(row["committed"])
            actual = _str_to_float(row["actual"])
            forecast = _str_to_float(row["forecast"])

            categories.append(
                BudgetCategoryRow(
                    category=row["category"],
                    planned=round(planned, 2),
                    committed=round(committed, 2),
                    actual=round(actual, 2),
                    forecast=round(forecast, 2),
                    variance=round(planned - forecast, 2),
                    variance_pct=_variance_pct(planned, forecast),
                )
            )

        return BudgetSummary(categories=categories)

    async def get_contract_exposure(self, project_id: uuid.UUID) -> ContractExposureResponse:
        """Build the project's contract-exposure view: committed vs budget by group.

        Groups the project's budget lines by cost category (the same FX-aware
        aggregator the dashboard and budget summary use), then for each group
        computes the budgeted and committed amounts, the budget still free to
        commit, the commitment ratio (guarded) and an overcommit flag, and rolls
        the whole thing up to the project. All money is Decimal-exact; the
        commitment ratio is undefined (null) when a budget is zero or absent.

        ``committed`` is the value already committed to contracts: issued
        purchase orders and non-draft contracts linked to the group's cost
        lines, or the manual ``committed_amount`` on lines without such links.

        Args:
            project_id: Target project.

        Returns:
            A ContractExposureResponse with per-group rows and the project rollup.
        """
        rows = await self.budget_repo.aggregate_by_category(project_id, include_unbudgeted_commitments=True)
        exposure = compute_contract_exposure((row["category"], row["planned"], row["committed"]) for row in rows)

        # Mirror the sibling money surfaces (dashboard / EVM): carry the project
        # base currency and flag when budget lines span more than one currency,
        # since a missing fx rate may then have blended the converted totals.
        currency = await self._get_project_currency(project_id)
        mixed_currency = len(await self.budget_repo.distinct_currencies(project_id)) > 1

        return ContractExposureResponse(
            currency=currency,
            mixed_currency=mixed_currency,
            total_budgeted=exposure.total_budgeted,
            total_committed=exposure.total_committed,
            total_remaining_to_commit=exposure.total_remaining_to_commit,
            total_commitment_ratio=(
                float(exposure.total_commitment_ratio) if exposure.total_commitment_ratio is not None else None
            ),
            overcommitted=exposure.overcommitted,
            overcommitted_group_count=exposure.overcommitted_group_count,
            groups=[
                ContractExposureGroup(
                    group=r.group,
                    budgeted=r.budgeted,
                    committed=r.committed,
                    remaining_to_commit=r.remaining_to_commit,
                    commitment_ratio=(float(r.commitment_ratio) if r.commitment_ratio is not None else None),
                    overcommitted=r.overcommitted,
                )
                for r in exposure.groups
            ],
        )

    async def list_budget_lines(
        self,
        project_id: uuid.UUID,
        *,
        category: str | None = None,
        offset: int = 0,
        limit: int = 200,
    ) -> tuple[list[BudgetLine], int]:
        """List detailed budget lines for a project."""
        return await self.budget_repo.list_for_project(project_id, category=category, offset=offset, limit=limit)

    async def create_budget_line(self, data: BudgetLineCreate) -> BudgetLine:
        """Create a single budget line.

        Args:
            data: Budget line creation payload.

        Returns:
            The newly created budget line.
        """
        line = BudgetLine(
            project_id=data.project_id,
            boq_position_id=data.boq_position_id,
            activity_id=data.activity_id,
            category=_canonical_category(data.category),
            description=data.description,
            planned_amount=str(data.planned_amount),
            committed_amount=str(data.committed_amount),
            actual_amount=str(data.actual_amount),
            forecast_amount=str(data.forecast_amount),
            period_start=data.period_start,
            period_end=data.period_end,
            currency=data.currency,
            metadata_=data.metadata,
        )
        line = await self.budget_repo.create(line)

        await _safe_publish(
            "costmodel.budget_line.created",
            {
                "line_id": str(line.id),
                "project_id": str(data.project_id),
                "category": data.category,
            },
            source_module="oe_costmodel",
        )

        logger.info(
            "Budget line created: project=%s category=%s",
            data.project_id,
            data.category,
        )
        return line

    async def update_budget_line(self, line_id: uuid.UUID, data: BudgetLineUpdate) -> BudgetLine:
        """Update committed, actual, forecast or other fields on a budget line.

        Args:
            line_id: Target budget line identifier.
            data: Partial update payload.

        Returns:
            Updated budget line.
        """
        line = await self.budget_repo.get_by_id(line_id)
        if line is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Budget line not found",
            )

        # Capture project_id before the update so the event below reports the
        # project the line belonged to when the change was made, and never
        # reloads it afterwards (MissingGreenlet on the async session).
        project_id_str = str(line.project_id)

        fields = data.model_dump(exclude_unset=True)

        # A line whose cost line carries issued purchase orders or signed
        # contracts takes its committed from them, so a typed value would be
        # stored and then silently ignored by every total. Refuse it instead;
        # echoing back the value the API reported for the line is allowed so a
        # client that round-trips the whole row keeps working.
        if fields.get("committed_amount") is not None:
            effective, _unbudgeted, from_documents = await self.budget_repo.effective_committed(line.project_id)
            if line_id in from_documents:
                cent = Decimal("0.01")
                if Decimal(str(fields["committed_amount"])).quantize(cent) != effective[line_id].quantize(cent):
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail=(
                            "Committed on this budget line comes from the purchase orders and contracts "
                            "linked to its cost line and cannot be edited by hand. Change those documents instead."
                        ),
                    )
                fields.pop("committed_amount")

        if fields.get("category") is not None:
            fields["category"] = _canonical_category(fields["category"])

        # Convert float values to strings for storage
        for key in ("planned_amount", "committed_amount", "actual_amount", "forecast_amount"):
            if key in fields:
                fields[key] = str(fields[key])

        # Convert GUID fields to string for storage
        for key in ("boq_position_id", "activity_id"):
            if key in fields and fields[key] is not None:
                fields[key] = fields[key]  # GUID type handles conversion

        if "metadata" in fields:
            _incoming = fields.pop("metadata")
            fields["metadata_"] = (
                merge_metadata(getattr(line, "metadata_", None), _incoming)
                if isinstance(_incoming, dict)
                else _incoming
            )

        if fields:
            await self.budget_repo.update_fields(line_id, **fields)

            await _safe_publish(
                "costmodel.budget_line.updated",
                {
                    "line_id": str(line_id),
                    "project_id": project_id_str,
                    "fields": list(fields.keys()),
                },
                source_module="oe_costmodel",
            )

        updated = await self.budget_repo.get_by_id(line_id)
        if updated is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Budget line not found after update",
            )
        return updated

    async def delete_budget_line(self, line_id: uuid.UUID) -> None:
        """Delete a budget line. Raises 404 if not found."""
        line = await self.budget_repo.get_by_id(line_id)
        if line is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Budget line not found",
            )

        project_id = str(line.project_id)
        await self.budget_repo.delete(line_id)

        await _safe_publish(
            "costmodel.budget_line.deleted",
            {"line_id": str(line_id), "project_id": project_id},
            source_module="oe_costmodel",
        )

        logger.info("Budget line deleted: %s", line_id)

    async def set_overrun_alert_threshold(self, line_id: uuid.UUID, threshold_pct: float) -> BudgetLine:
        """Arm (or disable) the cost-overrun alert threshold on a budget line (Gap D).

        ``threshold_pct`` is a percentage in ``[0, 100]``; ``0`` disables
        alerting. The value is stored as a string (column vocabulary parity with
        the money columns). Re-publishes ``costmodel.budget_line.updated`` so an
        already-overrun line fires its alert the moment a threshold is armed,
        instead of only on the next actual-cost change.

        Args:
            line_id: Target budget line.
            threshold_pct: Percentage above planned that arms an alert.

        Returns:
            The updated budget line.

        Raises:
            HTTPException: 404 when the line is missing; 400 when the percentage
                is out of range or not a finite number.
        """
        line = await self.budget_repo.get_by_id(line_id)
        if line is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Budget line not found")

        try:
            pct = Decimal(str(threshold_pct))
        except (InvalidOperation, ValueError, TypeError) as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid threshold: {threshold_pct!r}",
            ) from exc
        if not pct.is_finite() or pct < 0 or pct > 100:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="threshold must be a percentage between 0 and 100.",
            )

        project_id_str = str(line.project_id)
        # Normalise to a plain decimal string ("10", "12.5"); strips any
        # exponent form so the column / partial-index comparison stays simple.
        stored = format(pct.normalize(), "f")

        await self.budget_repo.update_fields(line_id, overrun_alert_threshold_pct=stored)

        await _safe_publish(
            "costmodel.budget_line.updated",
            {
                "line_id": str(line_id),
                "project_id": project_id_str,
                "fields": ["overrun_alert_threshold_pct"],
            },
            source_module="oe_costmodel",
        )

        updated = await self.budget_repo.get_by_id(line_id)
        if updated is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Budget line not found after update",
            )
        return updated

    # ── EVM Calculations ──────────────────────────────────────────────────

    @staticmethod
    def _time_phased_pv(
        budget_lines: list[BudgetLine],
        *,
        activity_window: dict[str, tuple[date, date]],
        project_period: tuple[date, date] | None,
        as_of: date,
        time_elapsed_pct: float,
    ) -> Decimal:
        """Compute time-phased Planned Value as of ``as_of``.

        ``PV(t) = Σ line_amount × phase_fraction_elapsed_by_t`` where the phase
        fraction is the linear share of each line's planned window that has
        elapsed by ``as_of`` (clamped to ``[0, 1]``). All arithmetic is Decimal
        so a multi-million-currency baseline never drifts; the caller converts
        to float only at the response boundary.

        Per-line window fallback chain (first available wins):
            1. The line's linked schedule ``Activity`` planned window
               (``activity_window[str(line.activity_id)]``).
            2. The line's own ``period_start`` .. ``period_end``.
            3. ``project_period`` - the primary schedule's start..end.
            4. Last resort: the legacy approximation
               ``amount × time_elapsed_pct / 100``. Used only when no usable
               window of any kind exists for that line (e.g. a budget line with
               no activity link, no period, and no project schedule dates).

        Args:
            budget_lines: All budget lines for the project.
            activity_window: Map of activity id (str) to planned (start, end).
            project_period: The project/budget planned (start, end), if known.
            as_of: The valuation/data date.
            time_elapsed_pct: Project-level percent elapsed (0..100), used only
                for the last-resort approximation.

        Returns:
            The summed time-phased Planned Value as a Decimal.
        """
        approx_fraction = Decimal(str(time_elapsed_pct)) / Decimal("100")
        total = Decimal("0")
        for line in budget_lines:
            amount = _str_to_decimal(line.planned_amount)
            if amount == 0:
                continue

            window: tuple[date, date] | None = None
            # Level 1: linked activity planned window.
            if line.activity_id is not None:
                window = activity_window.get(str(line.activity_id))
            # Level 2: the line's own period.
            if window is None:
                line_start = _parse_iso_date(line.period_start)
                line_end = _parse_iso_date(line.period_end)
                if line_start is not None and line_end is not None:
                    window = (line_start, line_end)
            # Level 3: the project/budget period.
            if window is None and project_period is not None:
                window = project_period

            if window is not None:
                fraction = _phase_fraction(window[0], window[1], as_of)
            else:
                # Level 4: legacy approximation (no window available at all).
                fraction = approx_fraction

            total += amount * fraction
        return total

    async def calculate_evm(self, project_id: uuid.UUID, as_of: date | None = None) -> EVMResponse:
        """Calculate real Earned Value Management metrics from schedule progress and budget.

        Reads schedule activities for progress percentage and budget lines for planned
        and actual values.  Computes all standard EVM indices.

        Algorithm:
            1. BAC = sum of planned_amount across all budget lines
            2. AC  = sum of actual_amount across all budget lines
            3. PV  = real time-phased Planned Value (see :meth:`_time_phased_pv`):
               each budget line's planned_amount is distributed linearly over a
               planned window and only the fraction elapsed by the data date
               counts toward PV.
            4. schedule_progress% = weighted average of activity progress_pct
               (weighted by planned_amount of linked budget lines)
            5. EV  = BAC * schedule_progress%
            6. Derived indices: SV, CV, SPI, CPI, EAC, ETC, VAC, TCPI

        Planned-Value fallback chain (per budget line, see
        :meth:`_time_phased_pv`):
            1. The line's linked schedule Activity planned window
               (``Activity.start_date`` .. ``Activity.end_date``).
            2. The line's own ``period_start`` .. ``period_end``.
            3. The project/budget period - the primary schedule's
               ``start_date`` .. ``end_date``.
            4. Last resort: the legacy approximation ``amount * time_elapsed%``
               (only when no window of any kind is available).

        SPI guard:
            When PV collapses toward zero (project barely started) we still
            clamp ``pv`` to a minimum of ``1% × BAC`` and ``spi`` to
            ``[0.0, 5.0]`` and set ``spi_capped=True`` so the UI can flag the
            figure as unreliable.

        Args:
            project_id: Target project.
            as_of: The report/data date. Defaults to the primary schedule's
                ``data_date`` and only then to the system date, so a report
                for a past status date does not drift with the wall clock.

        Returns:
            EVMResponse with all computed EVM metrics.
        """
        from app.modules.schedule.repository import ActivityRepository, ScheduleRepository

        # ── Step 1: Aggregate budget totals ────────────────────────────────
        aggregates = await self.budget_repo.aggregate_by_project(project_id)
        bac_d = _evm_dec(aggregates["total_planned"])
        ac_d = _evm_dec(aggregates["total_actual"])
        bac = float(bac_d)
        ac = float(ac_d)
        currency = await self._get_project_currency(project_id)
        quantum = money_quantum(currency) if currency else Decimal("0.01")

        def _m(value: Decimal) -> Decimal:
            return value.quantize(quantum, rounding=ROUND_HALF_UP)

        # Budget lines are project-scoped; fetch once up front so both the
        # progress weighting and the time-phased PV computation can reuse them.
        budget_lines, _ = await self.budget_repo.list_for_project(project_id, limit=10000)

        if bac_d == 0:
            # No budget lines: nothing records an actual where EVM reads it, so AC is unavailable, not 0.
            return EVMResponse(
                ac=_m(ac_d) if budget_lines else None,
                status="unknown",
                currency=currency,
            )

        # ── Step 2: Read schedule activities for progress ──────────────────
        schedule_repo = ScheduleRepository(self.session)
        schedules, _ = await schedule_repo.list_for_project(project_id, limit=50)

        today = (
            as_of or (_parse_iso_date(getattr(schedules[0], "data_date", None)) if schedules else None) or date.today()
        )
        time_elapsed_pct = 0.0
        schedule_progress_pct = 0.0
        # Tracks whether we actually have a usable schedule signal. When False,
        # we surface this to the caller via evm_status="schedule_unknown"
        # instead of silently falling back to a 50 % placeholder - the legacy
        # fallback skewed portfolio-level reports by pretending half-elapsed
        # progress on projects that had no schedule at all.
        schedule_known = False
        # Planned window of the project as a whole - PV fallback level 3.
        project_period: tuple[date, date] | None = None
        # Per-activity planned window keyed by activity id - PV fallback level 1.
        activity_window: dict[str, tuple[date, date]] = {}

        if schedules:
            # Use the first (primary) schedule for time elapsed calculation
            primary_schedule = schedules[0]

            # Compute time_elapsed_pct from schedule dates
            proj_start = _parse_iso_date(primary_schedule.start_date)
            proj_end = _parse_iso_date(primary_schedule.end_date)
            if proj_start is not None and proj_end is not None:
                total_days = (proj_end - proj_start).days
                if total_days > 0:
                    project_period = (proj_start, proj_end)
                    elapsed_days = (today - proj_start).days
                    time_elapsed_pct = max(0.0, min(100.0, (elapsed_days / total_days) * 100.0))
                    schedule_known = True
                else:
                    logger.warning(
                        "Non-positive schedule span on schedule_id=%s (start=%r, end=%r)",
                        getattr(primary_schedule, "id", "<unknown>"),
                        primary_schedule.start_date,
                        primary_schedule.end_date,
                    )
            elif primary_schedule.start_date or primary_schedule.end_date:
                # Log explicitly instead of swallowing silently. Bad schedule
                # dates are a data-quality issue worth surfacing to ops -
                # previously this bug masqueraded as "on track" projects.
                logger.warning(
                    "Unparseable schedule dates on schedule_id=%s (start=%r, end=%r)",
                    getattr(primary_schedule, "id", "<unknown>"),
                    primary_schedule.start_date,
                    primary_schedule.end_date,
                )

            # Compute weighted schedule progress from all activities
            activity_repo = ActivityRepository(self.session)
            total_weighted_progress = 0.0
            total_weight = 0.0

            # Build lookup: budget lines keyed by activity_id (hoisted out of the
            # per-schedule loop - these lines are project-scoped, not schedule-scoped,
            # so fetching once avoids an N+1 query).
            activity_budget: dict[str, float] = {}
            for bl in budget_lines:
                if bl.activity_id is not None:
                    aid = str(bl.activity_id)
                    activity_budget[aid] = activity_budget.get(aid, 0.0) + _str_to_float(bl.planned_amount)

            for schedule in schedules:
                activities, _ = await activity_repo.list_for_schedule(schedule.id, limit=10000)

                for act in activities:
                    act_id = str(act.id)
                    progress = _str_to_float(act.progress_pct)

                    # Capture the activity's planned window for the time-phased
                    # PV computation (fallback level 1).
                    act_start = _parse_iso_date(act.start_date)
                    act_end = _parse_iso_date(act.end_date)
                    if act_start is not None and act_end is not None:
                        activity_window[act_id] = (act_start, act_end)

                    # Weight by the planned budget linked to this activity,
                    # fallback to equal weight if no budget link exists
                    weight = activity_budget.get(act_id, 0.0)
                    if weight == 0.0:
                        # Use equal weight for unlinked activities
                        weight = 1.0

                    total_weighted_progress += weight * progress
                    total_weight += weight

            if total_weight > 0.0:
                schedule_progress_pct = total_weighted_progress / total_weight
        else:
            # No schedule at all - try the latest snapshot as a weak signal,
            # but do NOT fake a 50 % time_elapsed. The old 50 % placeholder
            # silently labelled unscheduled projects as "half-elapsed",
            # which skewed portfolio roll-ups and made at-risk projects look
            # on-track. Instead we leave time_elapsed_pct at 0 and mark
            # evm_status="schedule_unknown" further down so the UI/API caller
            # can tell there is genuinely no schedule data.
            latest = await self.snapshot_repo.get_latest_for_project(project_id)
            if latest is not None:
                pv_snap = _str_to_float(latest.planned_cost)
                ev_snap = _str_to_float(latest.earned_value)
                if pv_snap > 0.0:
                    schedule_progress_pct = (ev_snap / bac) * 100.0

        # ── Step 3: Compute EVM values ─────────────────────────────────────
        # Real time-phased Planned Value: distribute each budget line over its
        # planned window (activity → line period → project period → legacy
        # approximation) and sum only the fraction elapsed by the data date.
        # Decimal math throughout; we clamp to a minimum of 1% × BAC so SPI
        # never explodes toward infinity when the project has barely started.
        raw_pv_d = self._time_phased_pv(
            budget_lines,
            activity_window=activity_window,
            project_period=project_period,
            as_of=today,
            time_elapsed_pct=time_elapsed_pct,
        )
        raw_pv = float(raw_pv_d)
        pv_floor = bac * 0.01  # 1% of BAC - prevents divide-by-near-zero
        pv = max(raw_pv, pv_floor)
        ev = bac * (schedule_progress_pct / 100.0)
        # The amounts again in Decimal: the float figures above only drive the indices.
        pv_d = max(raw_pv_d, bac_d / 100)
        ev_d = bac_d * Decimal(str(schedule_progress_pct)) / 100
        eac_d = bac_d * ac_d / ev_d if ev_d > 0 and ac_d > 0 else bac_d

        sv = ev - pv
        cv = ev - ac
        raw_spi = _safe_divide(ev, pv)
        # Clamp SPI into the [0, 5] band. Anything above 5 is almost certainly
        # the PV proxy being unreliable (project hasn't actually started yet).
        spi_capped = raw_spi > 5.0 or raw_spi < 0.0 or raw_pv < pv_floor
        spi = min(max(raw_spi, 0.0), 5.0)
        cpi = _safe_divide(ev, ac)
        eac = _safe_divide(bac, cpi) if cpi != 0.0 else bac
        etc = max(0.0, eac - ac)
        vac = bac - eac
        # TCPI is mathematically undefined when (BAC - AC) <= 0: the
        # project is at-or-over budget so "work remaining vs cash
        # remaining" has no finite answer. Pre-audit this returned 0.0
        # via _safe_divide, which dashboards mis-rendered as "perfect
        # efficiency required". Surface None so the UI can label N/A.
        tcpi: float | None
        remaining_budget = bac - ac
        if remaining_budget <= 0.0:
            tcpi = None
        else:
            tcpi = (bac - ev) / remaining_budget

        # ── Step 4: Determine project health status ────────────────────────
        # When we have no schedule signal at all, any SPI-based classification
        # is meaningless (see `schedule_known` comment above). Surface a
        # distinct sentinel so dashboards can render "no schedule data" rather
        # than a misleading "on track"/"at risk" badge.
        if not schedule_known:
            evm_status = "schedule_unknown"
        elif spi >= 0.95 and cpi >= 0.95:
            evm_status = "on_track"
        elif spi >= 0.85 and cpi >= 0.85:
            evm_status = "at_risk"
        elif spi > 0.0 or cpi > 0.0:
            evm_status = "critical"
        else:
            evm_status = "unknown"

        logger.info(
            "EVM calculated: project=%s BAC=%.2f PV=%.2f EV=%.2f AC=%.2f SPI=%.4f CPI=%.4f",
            project_id,
            bac,
            pv,
            ev,
            ac,
            spi,
            cpi,
        )

        # Surface the currency context so the UI can warn when BAC/AC may have
        # blended unconverted foreign budget lines (mirrors get_dashboard; EVM
        # was the lone money surface in this module missing the flag).
        mixed_currency = len(await self.budget_repo.distinct_currencies(project_id)) > 1

        return EVMResponse(
            bac=_m(bac_d),
            pv=_m(pv_d),
            ev=_m(ev_d),
            ac=_m(ac_d),
            sv=_m(ev_d - pv_d),
            cv=_m(ev_d - ac_d),
            spi=round(spi, 4),
            cpi=round(cpi, 4),
            eac=_m(eac_d),
            etc=_m(max(Decimal("0"), eac_d - ac_d)),
            vac=_m(bac_d - eac_d),
            tcpi=round(tcpi, 4) if tcpi is not None else None,
            time_elapsed_pct=round(time_elapsed_pct, 2),
            schedule_progress_pct=round(schedule_progress_pct, 2),
            status=evm_status,
            spi_capped=spi_capped,
            currency=currency,
            mixed_currency=mixed_currency,
        )

    # ── What-If Scenarios ─────────────────────────────────────────────────

    async def create_what_if_scenario(
        self,
        project_id: uuid.UUID,
        adjustments: WhatIfAdjustments,
    ) -> WhatIfResult:
        """Create a what-if scenario by cloning the current budget as a snapshot.

        Applies percentage-based adjustments to material and labor cost categories,
        and optionally adjusts duration impact on forecast.

        Algorithm:
            1. Calculate current EVM as baseline
            2. Compute adjusted BAC by applying category-level adjustments
            3. Compute adjusted EAC using the current CPI against adjusted BAC
            4. Create a snapshot recording the scenario
            5. Return comparison of original vs adjusted values

        Args:
            project_id: Target project.
            adjustments: Scenario name and percentage adjustments.

        Returns:
            WhatIfResult with original and adjusted values plus snapshot reference.
        """
        # ── Step 1: Get current EVM baseline ───────────────────────────────
        evm = await self.calculate_evm(project_id)

        # ── Step 2: Get budget breakdown by category ───────────────────────
        budget_rows = await self.budget_repo.aggregate_by_category(project_id)

        original_bac = float(evm.bac)
        adjusted_bac = 0.0

        for row in budget_rows:
            category = row["category"]
            planned = _str_to_float(row["planned"])

            # Apply category-specific adjustment
            if category == "material":
                factor = 1.0 + (adjustments.material_cost_pct / 100.0)
            elif category == "labor":
                factor = 1.0 + (adjustments.labor_cost_pct / 100.0)
            else:
                factor = 1.0

            adjusted_bac += planned * factor

        # ── Step 3: Apply duration adjustment to indirect/time-dependent costs
        # Duration change affects overhead proportionally
        if adjustments.duration_pct != 0.0:
            duration_factor = 1.0 + (adjustments.duration_pct / 100.0)
            for row in budget_rows:
                if row["category"] in ("overhead", "contingency"):
                    planned = _str_to_float(row["planned"])
                    # Add the delta from duration change (already counted at 1x above)
                    adjusted_bac += planned * (duration_factor - 1.0)

        # ── Step 4: Compute adjusted EAC using current CPI ────────────────
        cpi = evm.cpi if evm.cpi > 0.0 else 1.0
        adjusted_eac = _safe_divide(adjusted_bac, cpi)
        original_eac = float(evm.eac) if evm.eac > 0 else original_bac
        delta = adjusted_eac - original_eac
        delta_pct = _variance_pct(original_eac, adjusted_eac) * -1.0 if original_eac > 0.0 else 0.0

        # ── Step 5: Create a snapshot recording the scenario ───────────────
        # Scenarios use a 'wif:<short-id>:YYYY-MM' period so the unique
        # (project_id, period) index added in v3108 cannot reject a
        # legitimate what-if just because the real monthly snapshot also
        # exists for this calendar month.
        from datetime import date

        today = date.today()
        period = f"wif:{uuid.uuid4().hex[:8]}:{today.year:04d}-{today.month:02d}"

        snapshot = CostSnapshot(
            project_id=project_id,
            period=period,
            planned_cost=str(round(adjusted_bac, 2)),
            earned_value=str(evm.ev),
            actual_cost=str(evm.ac if evm.ac is not None else 0),
            forecast_eac=str(round(adjusted_eac, 2)),
            spi=str(round(evm.spi, 4)),
            cpi=str(round(evm.cpi, 4)),
            notes=f"What-if scenario: {adjustments.name}",
            metadata_={
                "scenario": True,
                "scenario_name": adjustments.name,
                "adjustments": {
                    "material_cost_pct": adjustments.material_cost_pct,
                    "labor_cost_pct": adjustments.labor_cost_pct,
                    "duration_pct": adjustments.duration_pct,
                },
                "original_bac": round(original_bac, 2),
                "adjusted_bac": round(adjusted_bac, 2),
            },
        )
        snapshot = await self.snapshot_repo.create(snapshot)

        await _safe_publish(
            "costmodel.whatif.created",
            {
                "snapshot_id": str(snapshot.id),
                "project_id": str(project_id),
                "scenario_name": adjustments.name,
            },
            source_module="oe_costmodel",
        )

        logger.info(
            "What-if scenario created: project=%s name='%s' BAC=%.2f→%.2f EAC=%.2f→%.2f",
            project_id,
            adjustments.name,
            original_bac,
            adjusted_bac,
            original_eac,
            adjusted_eac,
        )

        return WhatIfResult(
            scenario_name=adjustments.name,
            original_bac=round(original_bac, 2),
            adjusted_bac=round(adjusted_bac, 2),
            original_eac=round(original_eac, 2),
            adjusted_eac=round(adjusted_eac, 2),
            delta=round(delta, 2),
            delta_pct=round(delta_pct, 2),
            adjustments_applied={
                "material_cost_pct": adjustments.material_cost_pct,
                "labor_cost_pct": adjustments.labor_cost_pct,
                "duration_pct": adjustments.duration_pct,
            },
            snapshot_id=snapshot.id,
        )

    # ── Generation helpers ─────────────────────────────────────────────────

    async def pick_default_boq(self, project_id: uuid.UUID) -> uuid.UUID | None:
        """Find the largest BOQ for a project (used when caller omits boq_id).

        Returns the BOQ id with the most positions, or None if the project
        has no BOQs.
        """
        from app.modules.boq.repository import BOQRepository

        boq_repo = BOQRepository(self.session)
        boqs, _ = await boq_repo.list_for_project(project_id, limit=100)
        if not boqs:
            return None
        # Pick the most recently updated BOQ - that's the one the user is
        # actively working on. position_count is computed lazily so don't
        # rely on it here.
        sorted_boqs = sorted(boqs, key=lambda b: b.updated_at, reverse=True)
        return sorted_boqs[0].id

    async def _project_currency(self, project_id: uuid.UUID) -> str:
        """Return the project base currency, or '' when unavailable.

        Lazy-imports the projects module so costmodel does not hard-depend
        on it at import time (mirrors the BOQ repository imports above).
        """
        try:
            from app.modules.projects.repository import ProjectRepository

            project = await ProjectRepository(self.session).get_by_id(project_id)
        except Exception:
            logger.debug("Could not resolve project currency for %s", project_id)
            return ""
        return (project.currency or "") if project else ""

    async def apply_progress_earned_value(
        self,
        project_id: uuid.UUID,
        boq_position_id: uuid.UUID,
        percent_complete: Decimal,
    ) -> BudgetLine | None:
        """Persist EVM earned value on the budget line wired to a BOQ position.

        Called synchronously (same session / transaction) by the progress
        module after a progress entry is recorded. Semantics:

        * Progress percent is EARNED VALUE (BCWP), not actual cost - actuals
          keep flowing from invoices and are untouched here.
        * ``earned = position.total * percent_complete / 100`` - an absolute
          figure derived from the latest reading, so re-recording progress
          overwrites the previous earned value instead of accumulating.
        * If the position has no budget line yet (budget not generated), the
          update is skipped silently with a debug log.

        Args:
            project_id: Project the progress entry belongs to.
            boq_position_id: BOQ position the progress entry was recorded for.
            percent_complete: Latest cumulative percent complete in [0, 100].

        Returns:
            The updated budget line, or ``None`` when no budget line exists
            for the position (or the position itself is gone).
        """
        line = await self.budget_repo.get_by_position(project_id, boq_position_id)
        if line is None:
            logger.debug(
                "No budget line for position %s (project %s) - earned value skipped",
                boq_position_id,
                project_id,
            )
            return None

        from app.modules.boq.repository import PositionRepository

        position = await PositionRepository(self.session).get_by_id(boq_position_id)
        if position is None:
            logger.debug(
                "BOQ position %s not found - earned value skipped",
                boq_position_id,
            )
            return None

        total = _str_to_decimal(position.total)
        pct = max(Decimal("0"), min(Decimal("100"), percent_complete))
        earned = (total * pct / Decimal("100")).quantize(Decimal("0.01"))

        line_id = line.id
        siblings = [
            sib
            for sib in await self.budget_repo.list_by_position(project_id, boq_position_id)
            if isinstance(sib.metadata_, dict) and COST_TYPE_SPLIT_KEY in sib.metadata_
        ]
        if len(siblings) > 1:
            # A position split over cost types earns on each of its lines in
            # proportion to the line's planned share, the last taking the rest.
            planned = [max(_str_to_decimal(sib.planned_amount), Decimal("0")) for sib in siblings]
            planned_sum = sum(planned, Decimal("0"))
            allotted = Decimal("0")
            for idx, sib in enumerate(siblings):
                if idx == len(siblings) - 1:
                    part = earned - allotted
                elif planned_sum > 0:
                    part = (earned * planned[idx] / planned_sum).quantize(Decimal("0.01"))
                    allotted += part
                else:
                    part = Decimal("0")
                await self.budget_repo.update_fields(sib.id, earned_amount=part)
            return await self.budget_repo.get_by_id(line_id)
        await self.budget_repo.update_fields(line_id, earned_amount=earned)
        logger.info(
            "Earned value updated: position=%s line=%s pct=%s earned=%s",
            boq_position_id,
            line_id,
            pct,
            earned,
        )
        return await self.budget_repo.get_by_id(line_id)

    async def budget_sync_status(self, project_id: uuid.UUID, boq_id: uuid.UUID) -> BudgetSyncStatus:
        """Count the bill's positions with and without a budget line, without writing anything."""
        from app.modules.boq.repository import PositionRepository

        positions, _ = await PositionRepository(self.session).list_for_boq(boq_id, limit=10000)
        plan = await self._plan_budget_sync(project_id, boq_id, positions)
        return BudgetSyncStatus(
            boq_id=boq_id,
            positions=len(plan.wired) + len(plan.new) + len(plan.carried) + len(plan.unmatched),
            wired=len(plan.wired),
            unwired=len(plan.new),
            carried=len(plan.carried),
            carried_changed=plan.carried_changed,
            unmatched=len(plan.unmatched),
            budgeted_revision=plan.budgeted_revision,
        )

    async def _plan_budget_sync(self, project_id: uuid.UUID, boq_id: uuid.UUID, positions: list[Any]) -> BudgetSyncPlan:
        """Sort the bill's priced leaves by what a budget sync does with each. Writes nothing.

        A formal revision copies every position under a new id, so an id without
        a budget line does not yet mean new work: a copy whose original (in any
        revision of the same lineage) already has one is carried, not added.
        """
        existing = await self.budget_repo.existing_position_ids(project_id)
        leaves = [pos for pos in positions if is_priced_leaf(pos)]
        plan = BudgetSyncPlan(
            wired=[pos for pos in leaves if pos.id in existing],
            new=[pos for pos in leaves if pos.id not in existing],
        )
        # Another revision can only be budgeted when some line belongs to a position outside this bill.
        if not plan.new or existing <= {pos.id for pos in positions}:
            return plan

        from app.modules.boq.revisions import RevisionService

        lineage = await RevisionService(self.session).lineage_lines(boq_id)
        if lineage is None:
            return plan
        budgeted: dict[str, Any] = {}
        for bill in lineage.bills:
            held = [line for line in bill.lines if line.id in existing]
            if bill.id != boq_id and held and not plan.budgeted_revision:
                plan.budgeted_revision = bill.name
            for line in held:
                budgeted.setdefault(lineage.keys[line.id], line)
        if not plan.budgeted_revision:
            return plan

        candidates, plan.new = plan.new, []
        for pos in candidates:
            key = lineage.keys.get(pos.id, str(pos.id))
            original = budgeted.get(key)
            if original is not None:
                plan.carried.append(pos)
                if _str_to_decimal(original.total) != _str_to_decimal(pos.total):
                    plan.carried_changed += 1
            elif key in lineage.doubtful:
                plan.unmatched.append(pos)
            else:
                plan.new.append(pos)
        return plan

    async def generate_budget_from_boq(self, project_id: uuid.UUID, boq_id: uuid.UUID) -> list[BudgetLine]:
        """Auto-generate budget lines from BOQ positions.

        Each BOQ position becomes one budget line per cost type found in its
        resources (labour, material, equipment, subcontract, other), the
        position total cut by the resources' shares so the lines add up to it.
        A position without resources becomes one ``other`` line for its total.
        Existing budget lines for the project are NOT deleted - new lines are appended.

        Section headers never become a line: their total is the subtotal of
        lines that do. A formal revision of a bill that already has budget lines
        adds only its new positions (:meth:`_plan_budget_sync`); when its copies
        cannot be told from new work, nothing is written.

        Idempotency (R5 audit, May 2026):
            Positions already wired to a budget line for this project are
            skipped. Re-running the endpoint after editing the BOQ creates
            lines only for the *new* positions. Pre-audit each call appended
            a fresh duplicate row per position, silently doubling BAC and
            poisoning every downstream EVM rollup.

        Args:
            project_id: Target project.
            boq_id: Source BOQ to generate budget from.

        Returns:
            List of newly created budget lines (empty if every position is
            already represented).

        Raises:
            HTTPException 404: the bill has no positions.
            HTTPException 409: a revision whose copies cannot be matched reliably.
        """
        from app.modules.boq.repository import PositionRepository

        position_repo = PositionRepository(self.session)
        positions, _ = await position_repo.list_for_boq(boq_id, limit=10000)

        if not positions:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="No positions found in the specified BOQ",
            )

        # Positions that already have a budget line for this project are never
        # given a second one, which makes the sync safe to re-run after an edit.
        plan = await self._plan_budget_sync(project_id, boq_id, positions)
        if plan.unmatched:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=translate(
                    "errors.budget_sync_revision_unmatched",
                    locale=get_locale(),
                    count=len(plan.unmatched),
                    revision=plan.budgeted_revision,
                ),
            )
        wired_ids = {pos.id for pos in plan.wired}
        to_sync = wired_ids | {pos.id for pos in plan.new}

        # Budget lines inherit the project base currency so EVM / cash-flow
        # rollups do not have to special-case the empty-string sentinel.
        # Exception (audit M4): planned/forecast amounts are the raw position
        # totals in the position's NATIVE currency, so a position imported
        # with a foreign currency marker keeps that currency stamp instead of
        # being mislabeled as base. The cash-flow generator converts per-line
        # currencies to base via the project FX map downstream.
        currency = await self._project_currency(project_id)
        project_ccy_norm = (currency or "").strip().upper()

        # Resource rows priced in another currency weigh in the project base
        # when the position's total is split over cost types.
        from app.modules.boq.service import resource_fx_factor

        fx_base, fx_map = await self.budget_repo._project_fx_context(project_id)

        def _fx(code: str) -> Decimal | None:
            return resource_fx_factor(code, fx_base, fx_map)

        lines: list[BudgetLine] = []
        for pos in positions:
            if pos.id not in to_sync:
                continue
            total = _str_to_decimal(pos.total)
            pos_meta = getattr(pos, "metadata_", None)
            pos_ccy = str(pos_meta.get("currency") or "").strip().upper() if isinstance(pos_meta, dict) else ""
            line_currency = pos_ccy if pos_ccy and pos_ccy != project_ccy_norm else currency
            resources = pos_meta.get("resources") if isinstance(pos_meta, dict) else None
            skipped: list[Any] = []
            shares = split_by_cost_type(
                total, resources if isinstance(resources, list) else None, fx_factor=_fx, unpriced=skipped
            )
            unpriced = [_resource_label(row) for row in skipped]
            if pos.id in wired_ids:
                lines.extend(
                    await self._resplit_legacy_line(
                        project_id, boq_id, pos, total, line_currency, shares, unpriced=unpriced
                    )
                )
                continue
            lines.extend(
                _budget_lines_by_cost_type(
                    project_id,
                    boq_id,
                    pos,
                    total,
                    line_currency,
                    shares,
                    origin=provenance.read(pos_meta),
                    unpriced=unpriced,
                )
            )

        if not lines:
            logger.info(
                "generate_budget_from_boq: every BOQ position already wired (project=%s boq=%s); no-op.",
                project_id,
                boq_id,
            )
            return []

        created = await self.budget_repo.bulk_create(lines)

        await _safe_publish(
            "costmodel.budget.generated",
            {
                "project_id": str(project_id),
                "boq_id": str(boq_id),
                "lines_created": len(created),
            },
            source_module="oe_costmodel",
        )

        logger.info(
            "Generated %d budget lines from BOQ %s for project %s",
            len(created),
            boq_id,
            project_id,
        )
        return created

    async def _resplit_legacy_line(
        self,
        project_id: uuid.UUID,
        boq_id: uuid.UUID,
        pos: Any,
        total: Decimal,
        currency: str,
        shares: list[CostTypeShare],
        *,
        unpriced: list[str],
    ) -> list[BudgetLine]:
        """Split a position's single pre-split budget line by cost type, keeping what was booked on it.

        Only an untouched legacy line qualifies: the position's one line, with no recorded
        split and a planned amount equal to the position total. The line stays as the anchor
        (the share of its own category, else the first), so committed and actual amounts keep
        their place, and the other shares are new lines. A split line is never touched again,
        which makes the regeneration idempotent.
        """
        if len(shares) < 2:
            return []
        existing_lines = await self.budget_repo.list_by_position(project_id, pos.id)
        if len(existing_lines) != 1:
            return []
        line = existing_lines[0]
        meta = line.metadata_ if isinstance(line.metadata_, dict) else {}
        if COST_TYPE_SPLIT_KEY in meta or _str_to_decimal(line.planned_amount) != total:
            return []
        weight_total = sum((sh.weight for sh in shares), Decimal("0"))
        anchor = next((sh for sh in shares if sh.cost_type == (line.category or "")), shares[0])
        new_lines = _budget_lines_by_cost_type(
            project_id,
            boq_id,
            pos,
            total,
            currency,
            [sh for sh in shares if sh is not anchor],
            origin=provenance.read(getattr(pos, "metadata_", None)),
            unpriced=unpriced,
            weight_total=weight_total,
        )
        anchor_meta = {
            **meta,
            COST_TYPE_SPLIT_KEY: {
                "basis": SPLIT_BASIS_RESOURCES,
                "weight": str(anchor.weight),
                "weight_total": str(weight_total),
                "resource_count": anchor.resource_count,
                "position_total": str(total),
                **({"unpriced_resources": unpriced} if unpriced else {}),
            },
        }
        await self.budget_repo.update_fields(
            line.id,
            category=anchor.cost_type,
            planned_amount=str(anchor.amount),
            forecast_amount=str(
                anchor.amount if _str_to_decimal(line.forecast_amount) == total else line.forecast_amount
            ),
            metadata_=anchor_meta,
        )
        return new_lines

    async def generate_cash_flow_from_schedule(self, project_id: uuid.UUID) -> list[CashFlow]:
        """Generate cash flow entries by spreading budget line amounts across their schedule.

        For budget lines that have period_start and period_end, the planned_amount
        is evenly distributed across the months in that range.  Lines without a
        schedule are placed into a single 'unscheduled' entry.

        Currency handling (R5 audit, May 2026): every line is converted to
        the project base currency via ``fx_rates`` before being added to
        the period bucket. Pre-audit cash flow totals silently mixed USD,
        EUR, JPY values into one ``Decimal`` and the S-curve plotted the
        result as if they were all base - a 100 % bug for any multi-
        currency project.

        Args:
            project_id: Target project.

        Returns:
            List of newly created cash flow entries.
        """
        budget_lines, _ = await self.budget_repo.list_for_project(project_id, limit=10000)

        if not budget_lines:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="No budget lines found for the project",
            )

        # FX context for currency conversion below.
        base_currency, fx_map = await self.budget_repo._project_fx_context(project_id)

        # Aggregate outflows per period (Decimal end-to-end, base currency)
        from app.modules.costmodel.repository import _amount_in_base

        period_outflows: dict[str, Decimal] = {}

        # A line with no period of its own is spread over its linked activity,
        # else over the primary schedule; only a line with neither is unscheduled.
        # Without this every such line piled into one bucket and the S-curve was a dot.
        activity_months: dict[str, tuple[str, str]] = {}
        position_months: dict[str, tuple[str, str]] = {}
        period_sources: dict[str, list[dict[str, str]]] = {}
        project_months: tuple[str, str] | None = None
        if any(not (bl.period_start and bl.period_end) for bl in budget_lines):
            from app.modules.schedule.repository import ActivityRepository, ScheduleRepository

            schedules, _ = await ScheduleRepository(self.session).list_for_project(project_id, limit=50)
            for idx, schedule in enumerate(schedules):
                if idx == 0 and schedule.start_date and schedule.end_date:
                    project_months = (str(schedule.start_date)[:10], str(schedule.end_date)[:10])
                activities, _ = await ActivityRepository(self.session).list_for_schedule(schedule.id, limit=10000)
                for act in activities:
                    if act.start_date and act.end_date:
                        months_of = (str(act.start_date)[:10], str(act.end_date)[:10])
                        activity_months[str(act.id)] = months_of
                        # a line without its own activity follows the activity that builds its position
                        for pid in act.boq_position_ids or []:
                            position_months.setdefault(str(pid), months_of)

        for bl in budget_lines:
            line_ccy = (bl.currency or "").strip().upper()
            amount = _amount_in_base(bl.planned_amount, line_ccy, base_currency, fx_map)
            if amount == 0:
                continue

            start = bl.period_start
            end = bl.period_end
            if not (start and end):
                own = activity_months.get(str(bl.activity_id)) if bl.activity_id is not None else None
                if own is None and bl.boq_position_id is not None:
                    own = position_months.get(str(bl.boq_position_id))
                start, end = own or project_months or (start, end)

            def _add(period: str, part: Decimal, bl=bl) -> None:
                period_outflows[period] = period_outflows.get(period, Decimal("0")) + part
                period_sources.setdefault(period, []).append(
                    {
                        "budget_line_id": str(bl.id),
                        "boq_position_id": str(bl.boq_position_id) if bl.boq_position_id else "",
                        "amount": str(part),
                    }
                )

            if start and end and len(start) >= 7 and len(end) >= 7:
                # Spread evenly across months
                months = _month_range(start[:7], end[:7])
                if months:
                    for m, part in zip(months, split_cents(amount, len(months)), strict=True):
                        _add(m, part)
                else:
                    # Fallback: single period
                    _add(start[:7], split_cents(amount, 1)[0])
            else:
                # No schedule - use a generic unscheduled bucket.
                # Keep the sentinel <= 10 chars to fit the period column (varchar(10)).
                _add("unsched", split_cents(amount, 1)[0])

        # Build cash flow entries with running cumulative
        entries: list[CashFlow] = []
        cumulative = Decimal("0")

        for period in sorted(period_outflows.keys()):
            outflow = period_outflows[period]
            cumulative += outflow

            entry = CashFlow(
                project_id=project_id,
                period=period,
                category="total",
                planned_inflow="0",
                planned_outflow=str(outflow),
                actual_inflow="0",
                actual_outflow="0",
                cumulative_planned=str(cumulative),
                cumulative_actual="0",
                metadata_={"sources": period_sources.get(period, [])},
            )
            entries.append(entry)

        created = await self.cashflow_repo.bulk_create(entries)

        await _safe_publish(
            "costmodel.cashflow.generated",
            {
                "project_id": str(project_id),
                "entries_created": len(created),
            },
            source_module="oe_costmodel",
        )

        logger.info(
            "Generated %d cash flow entries for project %s",
            len(created),
            project_id,
        )
        return created

    # ── Project Intelligence (RFC 25) ──────────────────────────────────────

    async def get_variance(self, project_id: uuid.UUID):
        """Compute the budget-variance KPI for the Estimation Dashboard.

        Budget is ``sum(unit_rate * quantity)`` across the priced leaves of the
        bills that make up the project's estimate - there is no dedicated ``baseline_total``
        column in the Position model today, so the current rate is used as
        the baseline. ``current`` is the live ``sum(total)``; any manual
        overrides (totals that diverge from quantity * rate) therefore
        surface as variance.

        Empty projects return zeros and a neutral ``red_line`` of 5.0%.
        """
        from sqlalchemy import select
        from sqlalchemy.orm import selectinload

        from app.modules.boq.models import BOQ
        from app.modules.boq.project_bills import governing_boq_ids
        from app.modules.costmodel.schemas import VarianceResponse

        stmt = (
            select(BOQ)
            .options(selectinload(BOQ.positions))
            .where(BOQ.id.in_(await governing_boq_ids(self.session, [project_id])))
            .order_by(BOQ.updated_at.desc())
        )
        result = await self.session.execute(stmt)
        boqs = list(result.scalars().all())

        currency = await self._get_project_currency(project_id)

        if not boqs:
            return VarianceResponse(currency=currency)

        # Independent bills add up; of a revision chain only the governing one counts.
        from app.modules.boq.service import (
            BOQService,
            _leaf_total_base_with_resources,
            _line_rate_in_base,
            _round_currency,
        )

        base, fx_map = await BOQService(self.session)._resolve_project_fx_by_project(project_id)  # noqa: SLF001
        budget = Decimal("0")
        current = Decimal("0")
        for boq in boqs:
            for pos in boq.positions:
                if not is_priced_leaf(pos):
                    continue
                budget += _round_currency(_str_to_decimal(pos.quantity) * _line_rate_in_base(pos, fx_map, base), base)
                current += _leaf_total_base_with_resources(pos, fx_map, base)

        variance_abs = current - budget
        variance_pct = round(float(variance_abs / budget * 100), 2) if budget > 0 else 0.0

        return VarianceResponse(
            budget=budget,
            current=float(current),
            variance_abs=variance_abs,
            variance_pct=variance_pct,
            red_line=5.0,
            currency=currency,
        )


def _month_range(start: str, end: str) -> list[str]:
    """Generate list of YYYY-MM strings from start to end (inclusive).

    Args:
        start: Start period in YYYY-MM format.
        end: End period in YYYY-MM format.

    Returns:
        List of YYYY-MM strings.
    """
    try:
        sy, sm = int(start[:4]), int(start[5:7])
        ey, em = int(end[:4]), int(end[5:7])
    except (ValueError, IndexError):
        return []

    months: list[str] = []
    y, m = sy, sm
    while (y, m) <= (ey, em):
        months.append(f"{y:04d}-{m:02d}")
        m += 1
        if m > 12:
            m = 1
            y += 1
        # Safety: cap at 120 months (10 years) to prevent runaway
        if len(months) > 120:
            break

    return months


# ── Cost Spine service (v6.4) ─────────────────────────────────────────────────


def _control_account_to_response(account: ControlAccount) -> ControlAccountResponse:
    """Convert a ControlAccount ORM row to its response schema."""
    return ControlAccountResponse.model_validate(account)


def _cost_line_to_response(line: CostLine) -> CostLineResponse:
    """Convert a CostLine ORM row to its response schema, money as Decimal."""
    return CostLineResponse(
        id=line.id,
        project_id=line.project_id,
        control_account_id=line.control_account_id,
        code=line.code,
        description=line.description,
        unit=line.unit,
        source=line.source,
        boq_position_id=line.boq_position_id,
        boq_id=line.boq_id,
        estimate_quantity=Decimal(str(line.estimate_quantity or "0")),
        estimate_unit_rate=Decimal(str(line.estimate_unit_rate or "0")),
        estimate_amount=Decimal(str(line.estimate_amount or "0")),
        currency=line.currency,
        status=line.status,
        metadata_=line.metadata_,
        created_at=line.created_at,
        updated_at=line.updated_at,
    )


class CostSpineService:
    """Business logic for the Cost Spine: control accounts, cost lines, rollups.

    Owns its own repositories and reuses the existing project-currency and
    event-publish helpers so FX and event semantics stay identical to the rest
    of the cost-model module.
    """

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.account_repo = ControlAccountRepository(session)
        self.line_repo = CostLineRepository(session)
        self.spine_repo = CostSpineRepository(session)
        self.budget_repo = BudgetLineRepository(session)
        self.alloc_repo = PositionAllocationRepository(session)
        # Reuse CostModelService helpers (project currency, default BOQ pick).
        self._cost_service = CostModelService(session)

    async def _get_project_currency(self, project_id: uuid.UUID) -> str:
        return await self._cost_service._get_project_currency(project_id)

    # ── Control accounts ────────────────────────────────────────────────────

    async def list_accounts(self, project_id: uuid.UUID) -> list[ControlAccountResponse]:
        """Return the project's control accounts as a tree-ordered list."""
        accounts = await self.account_repo.list_for_project(project_id)
        return [_control_account_to_response(a) for a in accounts]

    async def create_account(self, data: ControlAccountCreate) -> ControlAccountResponse:
        """Create a control account, rejecting a duplicate project+code (409)."""
        if data.project_id is None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="project_id is required")
        existing = await self.account_repo.get_by_project_code(data.project_id, data.code)
        if existing is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Control account code '{data.code}' already exists in this project.",
            )
        level = 1
        if data.parent_id is not None:
            parent = await self.account_repo.get_by_id(data.parent_id)
            if parent is None or parent.project_id != data.project_id:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="parent_id does not reference a control account in this project.",
                )
            level = int(getattr(parent, "level", 1) or 1) + 1
        title = (data.title or "").strip()
        account = ControlAccount(
            project_id=data.project_id,
            parent_id=data.parent_id,
            code=data.code,
            # ``name`` is what older readers show: the title, else the code.
            name=(data.name or title or data.code)[:255],
            title=title,
            level=level,
            own_amount=data.own_amount,
            is_leaf_postable=data.is_leaf_postable,
            classification_standard=data.classification_standard,
            status=data.status,
            sort_order=data.sort_order,
            metadata_=data.metadata,
        )
        account = await self.account_repo.create(account)
        await _safe_publish(
            "costmodel.spine.account_created",
            {"account_id": str(account.id), "project_id": str(data.project_id), "code": data.code},
            source_module="oe_costmodel",
        )
        return _control_account_to_response(account)

    async def update_account(self, account_id: uuid.UUID, data: ControlAccountUpdate) -> ControlAccountResponse:
        """Update a control account. Raises 404 if missing, 409 on code clash."""
        account = await self.account_repo.get_by_id(account_id)
        if account is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Control account not found")

        project_id = account.project_id
        fields = data.model_dump(exclude_unset=True)

        if "code" in fields and fields["code"] != account.code:
            clash = await self.account_repo.get_by_project_code(project_id, fields["code"])
            if clash is not None and clash.id != account_id:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Control account code '{fields['code']}' already exists in this project.",
                )
        reparent = "parent_id" in fields and fields["parent_id"] != account.parent_id
        if fields.get("parent_id") is not None:
            if fields["parent_id"] == account_id:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="A control account cannot be its own parent.",
                )
            parent = await self.account_repo.get_by_id(fields["parent_id"])
            if parent is None or parent.project_id != project_id:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="parent_id does not reference a control account in this project.",
                )
            # Walk up from the new parent: meeting this account means a loop.
            seen: set[uuid.UUID] = set()
            cursor = parent
            while cursor is not None and cursor.id not in seen:
                if cursor.id == account_id:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail={"problem": "parent_cycle", "message": "The new parent sits under this account."},
                    )
                seen.add(cursor.id)
                cursor = await self.account_repo.get_by_id(cursor.parent_id) if cursor.parent_id else None
        if "title" in fields and fields["title"] is not None:
            fields["title"] = fields["title"].strip()
        for key in ("own_amount", "is_leaf_postable"):
            if key in fields and fields[key] is None:
                fields.pop(key)
        if "metadata" in fields:
            _incoming = fields.pop("metadata")
            fields["metadata_"] = (
                merge_metadata(getattr(account, "metadata_", None), _incoming)
                if isinstance(_incoming, dict)
                else _incoming
            )

        if fields:
            await self.account_repo.update_fields(account_id, **fields)
        if reparent:
            await self._relevel_subtree(project_id, account_id)
        updated = await self.account_repo.get_by_id(account_id)
        if updated is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Control account not found after update",
            )
        return _control_account_to_response(updated)

    async def _relevel_subtree(self, project_id: uuid.UUID, account_id: uuid.UUID) -> None:
        """Set ``level`` on an account that moved and on everything under it."""
        rows = [
            SimpleNamespace(id=a.id, parent_id=a.parent_id, level=int(getattr(a, "level", 1) or 1))
            for a in await self.account_repo.list_for_project(project_id)
        ]
        by_id = {r.id: r for r in rows}
        children: dict[uuid.UUID, list[SimpleNamespace]] = {}
        for r in rows:
            if r.parent_id is not None:
                children.setdefault(r.parent_id, []).append(r)
        start = by_id.get(account_id)
        if start is None:
            return
        parent = by_id.get(start.parent_id) if start.parent_id else None
        queue = [(start, (parent.level + 1) if parent is not None else 1)]
        visited: set[uuid.UUID] = set()
        while queue:
            node, level = queue.pop()
            if node.id in visited:
                continue
            visited.add(node.id)
            if node.level != level:
                await self.account_repo.update_fields(node.id, level=level)
            queue.extend((child, level + 1) for child in children.get(node.id, []))

    async def delete_account(self, account_id: uuid.UUID) -> None:
        """Delete a control account. Raises 404 if missing, 409 if lines reference it."""
        account = await self.account_repo.get_by_id(account_id)
        if account is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Control account not found")
        referencing = await self.account_repo.count_lines_referencing(account_id)
        if referencing > 0:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Control account is referenced by {referencing} cost line(s). "
                    "Reassign or delete those lines first."
                ),
            )
        project_id = str(account.project_id)
        await self.account_repo.delete(account_id)
        await _safe_publish(
            "costmodel.spine.account_deleted",
            {"account_id": str(account_id), "project_id": project_id},
            source_module="oe_costmodel",
        )

    # ── Cost lines ──────────────────────────────────────────────────────────

    async def list_lines(
        self,
        project_id: uuid.UUID,
        *,
        control_account_id: uuid.UUID | None = None,
        status: str | None = None,
        search: str | None = None,
        linked_to_position: bool | None = None,
        boq_position_id: uuid.UUID | None = None,
        offset: int = 0,
        limit: int = 200,
    ) -> list[CostLineResponse]:
        """List cost lines for a project with optional account/status/search filters."""
        lines, _ = await self.line_repo.list_for_project(
            project_id,
            control_account_id=control_account_id,
            status=status,
            search=search,
            linked_to_position=linked_to_position,
            boq_position_id=boq_position_id,
            offset=offset,
            limit=limit,
        )
        return [_cost_line_to_response(line) for line in lines]

    async def create_line(self, data: CostLineCreate) -> CostLineResponse:
        """Create a cost line, auto-generating a code when omitted (409 on clash)."""
        if data.project_id is None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="project_id is required")

        code = (data.code or "").strip() or f"CL-{uuid.uuid4().hex[:8].upper()}"
        existing = await self.line_repo.get_by_project_code(data.project_id, code)
        if existing is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Cost line code '{code}' already exists in this project.",
            )
        if data.control_account_id is not None:
            account = await self.account_repo.get_by_id(data.control_account_id)
            if account is None or account.project_id != data.project_id:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="control_account_id does not reference a control account in this project.",
                )
        currency = data.currency or await self._get_project_currency(data.project_id)
        line = CostLine(
            project_id=data.project_id,
            control_account_id=data.control_account_id,
            code=code,
            description=data.description,
            unit=data.unit,
            source=data.source,
            boq_position_id=data.boq_position_id,
            boq_id=data.boq_id,
            estimate_quantity=str(data.estimate_quantity),
            estimate_unit_rate=str(data.estimate_unit_rate),
            estimate_amount=str(data.estimate_amount),
            currency=currency,
            status=data.status,
            metadata_=data.metadata,
        )
        line = await self.line_repo.create(line)
        await _safe_publish(
            "costmodel.spine.cost_line_created",
            {"cost_line_id": str(line.id), "project_id": str(data.project_id), "code": code},
            source_module="oe_costmodel",
        )
        return _cost_line_to_response(line)

    async def update_line(self, line_id: uuid.UUID, data: CostLineUpdate) -> CostLineResponse:
        """Update a cost line. Raises 404 if missing, 409 on code clash."""
        line = await self.line_repo.get_by_id(line_id)
        if line is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Cost line not found")

        project_id = line.project_id
        fields = data.model_dump(exclude_unset=True)

        if "code" in fields and fields["code"] != line.code:
            clash = await self.line_repo.get_by_project_code(project_id, fields["code"])
            if clash is not None and clash.id != line_id:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Cost line code '{fields['code']}' already exists in this project.",
                )
        if fields.get("control_account_id") is not None:
            account = await self.account_repo.get_by_id(fields["control_account_id"])
            if account is None or account.project_id != project_id:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="control_account_id does not reference a control account in this project.",
                )
        for key in ("estimate_quantity", "estimate_unit_rate", "estimate_amount"):
            if key in fields and fields[key] is not None:
                fields[key] = str(fields[key])
        if "metadata" in fields:
            _incoming = fields.pop("metadata")
            fields["metadata_"] = (
                merge_metadata(getattr(line, "metadata_", None), _incoming)
                if isinstance(_incoming, dict)
                else _incoming
            )

        if fields:
            await self.line_repo.update_fields(line_id, **fields)
        updated = await self.line_repo.get_by_id(line_id)
        if updated is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Cost line not found after update")
        return _cost_line_to_response(updated)

    async def delete_line(self, line_id: uuid.UUID) -> None:
        """Delete a cost line. Raises 404 if missing, 409 if anything links to it."""
        line = await self.line_repo.get_by_id(line_id)
        if line is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Cost line not found")

        project_id = str(line.project_id)
        counts = await self._linked_counts(line_id, line.project_id)
        total_links = sum(counts.values())
        if total_links > 0:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "message": "Cost line is still linked to downstream records. Unlink them first.",
                    "linked": counts,
                },
            )
        await self.line_repo.delete(line_id)
        await _safe_publish(
            "costmodel.spine.cost_line_deleted",
            {"cost_line_id": str(line_id), "project_id": project_id},
            source_module="oe_costmodel",
        )

    async def _linked_counts(self, line_id: uuid.UUID, project_id: uuid.UUID) -> dict[str, int]:
        """Count downstream rows linked to a cost line (for delete-guard 409)."""
        from sqlalchemy import func, select

        from app.modules.boq.models import Position
        from app.modules.contracts.models import ContractLine
        from app.modules.procurement.models import MaterialRequisitionItem, PurchaseOrderItem

        async def _count(stmt: object) -> int:
            return (await self.session.execute(stmt)).scalar_one()

        budget = await _count(select(func.count()).where(BudgetLine.cost_line_id == line_id))
        positions = await _count(select(func.count()).where(Position.cost_line_id == line_id))
        po_items = await _count(select(func.count()).where(PurchaseOrderItem.cost_line_id == line_id))
        req_items = await _count(select(func.count()).where(MaterialRequisitionItem.cost_line_id == line_id))
        contract_lines = await _count(select(func.count()).where(ContractLine.cost_line_id == line_id))
        shares = await self.alloc_repo.count_for_line(line_id)
        return {
            "position_allocations": shares,
            "budget_lines": budget,
            "boq_positions": positions,
            "po_items": po_items,
            "req_items": req_items,
            "contract_lines": contract_lines,
        }

    # ── Generation from BOQ ─────────────────────────────────────────────────

    async def generate_from_boq(
        self,
        project_id: uuid.UUID,
        boq_id: uuid.UUID | None = None,
        standard: str | None = None,
    ) -> SpineGenerationResult:
        """Build the cost structure and the cost lines from a BOQ (idempotent on the BOQ position).

        Resolves the BOQ (largest/most-recent when ``boq_id`` is omitted) and
        builds the account tree from ONE code list: ``standard`` when given,
        else the project's classification standard. A position's account comes
        from its code in that standard and in no other; every ancestor the code
        needs is created with it (from the code list when it carries the code,
        else under the most specific code above it). A costed position without a
        code of the standard still gets its cost line, on no account, and is
        counted in ``positions_in_suspense`` so it shows instead of vanishing.

        Exactly one cost line per BOQ position, deduped by the STABLE
        ``boq_position_id`` (a position without a ``reference_code`` gets a
        random ``CL-XXXXXXXX`` code on first create, so keying on the code would
        duplicate the batch on every run). The position gets its
        ``cost_line_id`` written back. A position copied from another bill
        still points at the original's line; it inherits that line's account
        (the vector wins over the classification), moves to its own line, and
        its split shares move to the lines of this bill, so neither bill counts
        the other's money. Finally the estimate of every line of this bill is
        recomputed from the positions and shares it carries.

        Raises 409 ``structure_standard_mismatch`` when the project's accounts
        are built from another code list: one structure is never a mix.
        """
        from app.modules.boq.repository import BOQRepository, PositionRepository
        from app.modules.costmodel.structure import (
            AllocationView,
            PositionView,
            estimate_fields,
            line_contributions,
        )
        from app.modules.costmodel.structure_service import (
            DERIVED_LINE_SOURCES,
            SOURCE_ALLOCATION,
            AccountTreeBuilder,
            position_code,
        )

        resolved_boq_id = boq_id
        if resolved_boq_id is None:
            resolved_boq_id = await self._cost_service.pick_default_boq(project_id)
            if resolved_boq_id is None:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="No BOQ found for this project - create one first.",
                )

        # Confirm the BOQ belongs to this project (IDOR + correctness).
        boq = await BOQRepository(self.session).get_by_id(resolved_boq_id)
        if boq is None or boq.project_id != project_id:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="BOQ not found for this project",
            )

        position_repo = PositionRepository(self.session)
        positions, _ = await position_repo.list_for_boq(resolved_boq_id, limit=100000)
        if not positions:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="No positions found in the specified BOQ",
            )

        project_currency = await self._get_project_currency(project_id)
        chosen = (standard or "").strip().lower() or await self._resolve_classification_standard(project_id)
        if chosen == "none":
            chosen = ""

        existing_accounts = await self.account_repo.list_for_project(project_id)
        used = sorted({(a.classification_standard or "").strip() for a in existing_accounts} - {""})
        if chosen and used and chosen not in used:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "problem": "structure_standard_mismatch",
                    "message": "The cost structure of this project is built from another code list.",
                    "params": {"standard": used[0], "requested": chosen},
                },
            )
        code_list = await self._code_list_for(chosen, project_id) if chosen else None
        builder = AccountTreeBuilder(self.account_repo, project_id, chosen, code_list, existing_accounts)

        # Existing BOQ-sourced cost lines are deduped by their STABLE
        # ``boq_position_id`` - the true invariant is exactly one cost line per
        # BOQ position in a project. We snapshot only the identity + linkage
        # columns into plain namespaces up front, so the loop matches against
        # the state the run started from rather than reloading rows it has
        # already written, which raises MissingGreenlet.
        lines_by_position: dict[str, SimpleNamespace] = {}
        for key, line in (await self.line_repo.existing_by_boq_position(project_id)).items():
            lines_by_position[key] = SimpleNamespace(
                id=line.id,
                code=line.code,
                boq_position_id=line.boq_position_id,
                boq_id=line.boq_id,
                control_account_id=line.control_account_id,
            )
        # Every line of the project, by id, as it was when the run started:
        # whose bill it is, which account it is on, and its current estimate.
        all_lines = {
            line.id: SimpleNamespace(
                id=line.id,
                code=line.code,
                boq_id=line.boq_id,
                control_account_id=line.control_account_id,
                source=line.source or "",
                unit=line.unit,
                estimate_quantity=str(line.estimate_quantity or "0"),
                estimate_unit_rate=str(line.estimate_unit_rate or "0"),
                estimate_amount=str(line.estimate_amount or "0"),
            )
            for line in (await self.line_repo.list_for_project(project_id, limit=100000))[0]
        }
        existing_codes: set[str] = {line.code for line in all_lines.values()}

        def _foreign(line_id: uuid.UUID | None) -> SimpleNamespace | None:
            """The line, when it belongs to another bill of this project."""
            line = all_lines.get(line_id) if line_id is not None else None
            if line is None or line.boq_id is None or line.boq_id == resolved_boq_id:
                return None
            return line

        cost_lines_created = 0
        positions_linked = 0
        positions_in_suspense = 0
        suspense_amount = Decimal("0")

        # Snapshot every position attribute the loop needs BEFORE we mutate
        # anything, so each iteration reads the position as it was when the
        # generation started and never reloads one mid-loop (MissingGreenlet).
        # The amount is the one the bill total counts, in the project currency.
        from app.modules.boq.service import BOQService, _leaf_total_base_with_resources, _line_rate_in_base

        base_currency, fx_map = await BOQService(self.session)._resolve_project_fx_by_project(project_id)  # noqa: SLF001
        pos_views = [
            SimpleNamespace(
                id=pos.id,
                boq_id=getattr(pos, "boq_id", None) or resolved_boq_id,
                unit=pos.unit,
                classification=pos.classification,
                reference_code=getattr(pos, "reference_code", None),
                description=pos.description,
                quantity=pos.quantity,
                unit_rate=str(_line_rate_in_base(pos, fx_map, base_currency)),
                total=str(_leaf_total_base_with_resources(pos, fx_map, base_currency)),
                cost_line_id=getattr(pos, "cost_line_id", None),
            )
            for pos in positions
        ]

        async def _new_line(**fields: Any) -> SimpleNamespace:
            line = await self.line_repo.create(
                CostLine(project_id=project_id, currency=project_currency, status="active", **fields)
            )
            view = SimpleNamespace(
                id=line.id,
                code=fields["code"],
                boq_id=fields.get("boq_id"),
                control_account_id=fields.get("control_account_id"),
                source=fields.get("source") or "",
                unit=fields.get("unit"),
                estimate_quantity=str(fields.get("estimate_quantity") or "0"),
                estimate_unit_rate=str(fields.get("estimate_unit_rate") or "0"),
                estimate_amount=str(fields.get("estimate_amount") or "0"),
            )
            all_lines[line.id] = view
            existing_codes.add(view.code)
            return view

        def _free_code(preferred: str) -> str:
            code, n = preferred, 1
            while code in existing_codes:
                n += 1
                code = f"{preferred}-{n}"
            return code

        account_lines: dict[uuid.UUID, uuid.UUID] = {
            line.control_account_id: line.id
            for line in all_lines.values()
            if line.boq_id == resolved_boq_id and line.source == SOURCE_ALLOCATION and line.control_account_id
        }

        async def _account_line(account_id: uuid.UUID) -> uuid.UUID:
            """This bill's line for shares put on an account."""
            found = account_lines.get(account_id)
            if found is not None:
                return found
            account = await self.account_repo.get_by_id(account_id)
            code = _free_code(getattr(account, "code", None) or "ALLOC")
            view = await _new_line(
                control_account_id=account_id,
                code=code[:80],
                description=(getattr(account, "title", "") or getattr(account, "name", "") or code)[:2000],
                unit=None,
                source=SOURCE_ALLOCATION,
                boq_id=resolved_boq_id,
                estimate_quantity="0",
                estimate_unit_rate="0",
                estimate_amount="0",
            )
            account_lines[account_id] = view.id
            return view.id

        own_line_of: dict[uuid.UUID, uuid.UUID] = {}
        for pos in pos_views:
            # A section header carries no cost of its own, only its children's subtotal.
            if is_section_row(pos):
                continue

            # ── Account: an inherited vector first, else the code of the chosen standard ──
            inherited = _foreign(pos.cost_line_id)
            account_id: uuid.UUID | None = None
            if inherited is not None and inherited.control_account_id is not None:
                account_id = inherited.control_account_id
            else:
                code = position_code(pos.classification, chosen)
                if code is not None:
                    account_id = await builder.ensure(code)
            if account_id is None:
                positions_in_suspense += 1
                try:
                    suspense_amount += Decimal(str(pos.total or "0"))
                except (InvalidOperation, ValueError):
                    pass

            # ── Resolve the cost line by STABLE boq_position_id ──────────
            existing_line = lines_by_position.get(str(pos.id))
            if existing_line is None:
                # New line: code is the reference_code when present, else an
                # auto ``CL-XXXX`` that does not clash with an existing code.
                ref = (pos.reference_code or "").strip()
                code = ref or f"CL-{uuid.uuid4().hex[:8].upper()}"
                while not ref and code in existing_codes:
                    code = f"CL-{uuid.uuid4().hex[:8].upper()}"
                view = await _new_line(
                    control_account_id=account_id,
                    code=code,
                    description=(pos.description or "")[:2000],
                    unit=pos.unit,
                    source="boq",
                    boq_position_id=pos.id,
                    boq_id=resolved_boq_id,
                    estimate_quantity=str(pos.quantity or "0"),
                    estimate_unit_rate=str(pos.unit_rate or "0"),
                    estimate_amount=str(pos.total or "0"),
                )
                lines_by_position[str(pos.id)] = SimpleNamespace(
                    id=view.id,
                    code=code,
                    boq_position_id=pos.id,
                    boq_id=resolved_boq_id,
                    control_account_id=account_id,
                )
                cost_lines_created += 1
                line_id = view.id
            else:
                # Reuse the existing line: keep its id + code and fill any
                # missing linkage. The estimate is recomputed below.
                fill: dict[str, object] = {}
                if existing_line.boq_id is None:
                    fill["boq_id"] = resolved_boq_id
                    existing_line.boq_id = resolved_boq_id
                if existing_line.control_account_id is None and account_id is not None:
                    fill["control_account_id"] = account_id
                    existing_line.control_account_id = account_id
                if fill:
                    await self.line_repo.update_fields(existing_line.id, **fill)
                    snap = all_lines.get(existing_line.id)
                    if snap is not None:
                        snap.boq_id = existing_line.boq_id
                        snap.control_account_id = existing_line.control_account_id
                line_id = existing_line.id
            own_line_of[pos.id] = line_id

            # ── Write cost_line_id back: fill an empty one, or bring a copied one home ──
            if pos.cost_line_id is None or inherited is not None:
                await position_repo.update_fields(pos.id, cost_line_id=line_id)
                pos.cost_line_id = line_id
                positions_linked += 1

        # ── Split shares that still point at another bill's lines come home too ──
        alloc_repo = getattr(self, "alloc_repo", None)
        shares = await alloc_repo.list_for_positions([p.id for p in pos_views]) if alloc_repo is not None else []
        kept: dict[tuple[uuid.UUID, uuid.UUID], Any] = {}
        alloc_views: list[AllocationView] = []
        for row in sorted(shares, key=lambda r: str(r.id)):
            target = row.cost_line_id
            foreign = _foreign(target)
            if foreign is not None:
                own = own_line_of.get(row.position_id)
                own_view = all_lines.get(own) if own is not None else None
                if own_view is not None and own_view.control_account_id == foreign.control_account_id:
                    target = own
                elif foreign.control_account_id is not None:
                    target = await _account_line(foreign.control_account_id)
                else:
                    target = own or target
            twin = kept.get((row.position_id, target))
            if twin is not None:
                # Two shares landed on one line: they are one share now.
                twin.share = Decimal(str(twin.share)) + Decimal(str(row.share))
                await alloc_repo.retarget(twin.id, target, twin.share)
                await alloc_repo.delete(row.id)
                continue
            if target != row.cost_line_id:
                await alloc_repo.retarget(row.id, target)
                row.cost_line_id = target
            kept[(row.position_id, target)] = row
        for row in kept.values():
            alloc_views.append(AllocationView(str(row.position_id), str(row.cost_line_id), row.mode, row.share))

        # ── Every line of this bill carries exactly what is on it now ──
        own_bill_lines = [ln for ln in all_lines.values() if ln.boq_id == resolved_boq_id]
        contributions = line_contributions(
            [
                PositionView(
                    id=str(p.id),
                    boq_id=str(p.boq_id),
                    total=p.total,
                    quantity=p.quantity,
                    unit=p.unit or "",
                    cost_line_id=str(p.cost_line_id) if p.cost_line_id else None,
                    unit_rate=p.unit_rate,
                )
                for p in pos_views
            ],
            alloc_views,
            line_boq={str(ln.id): str(resolved_boq_id) for ln in own_bill_lines},
        )
        for ln in own_bill_lines:
            contribution = contributions.get(str(ln.id))
            if contribution is None and ln.source not in DERIVED_LINE_SOURCES:
                continue
            fields = estimate_fields(contribution, ln.unit)
            if any(getattr(ln, k) != v for k, v in fields.items()):
                await self.line_repo.update_fields(ln.id, **fields)

        # ── Auto-link budget lines by boq_position_id (fill-nulls-only) ──
        budget_lines_linked = await self._autolink_budget_lines(project_id, lines_by_position)

        accounts_created = builder.created
        await _safe_publish(
            "costmodel.spine.generated",
            {
                "project_id": str(project_id),
                "boq_id": str(resolved_boq_id),
                "standard": chosen,
                "accounts_created": accounts_created,
                "cost_lines_created": cost_lines_created,
                "positions_linked": positions_linked,
                "budget_lines_linked": budget_lines_linked,
                "positions_in_suspense": positions_in_suspense,
            },
            source_module="oe_costmodel",
        )
        logger.info(
            "Cost spine generated: project=%s boq=%s standard=%s accounts=+%d lines=+%d positions_linked=%d "
            "budget_linked=%d suspense=%d",
            project_id,
            resolved_boq_id,
            chosen or "-",
            accounts_created,
            cost_lines_created,
            positions_linked,
            budget_lines_linked,
            positions_in_suspense,
        )
        return SpineGenerationResult(
            project_id=project_id,
            boq_id=resolved_boq_id,
            standard=chosen,
            accounts_created=accounts_created,
            cost_lines_created=cost_lines_created,
            positions_linked=positions_linked,
            budget_lines_linked=budget_lines_linked,
            positions_in_suspense=positions_in_suspense,
            suspense_amount=suspense_amount,
        )

    async def _code_list_for(self, standard: str, project_id: uuid.UUID) -> Any:
        """The code list a structure is built from: shipped, pack, or imported for the project."""
        from app.core.code_lists import get_code_list

        shared = get_code_list(standard)
        if shared is not None:
            return shared
        from app.modules.costmodel.structure_service import CostStructureService

        return await CostStructureService(self.session).code_list(standard, project_id)

    async def _resolve_classification_standard(self, project_id: uuid.UUID) -> str:
        """The project's classification standard (its own column), defaulting to ``din276``.

        This used to read a ``classification_standard`` key from the project's
        config, which the project form never writes, so every project built its
        structure from DIN 276 whatever it had chosen. ``none`` means the
        project uses no standard; the caller then puts every position in suspense.
        """
        try:
            from app.modules.projects.repository import ProjectRepository

            project = await ProjectRepository(self.session).get_by_id(project_id)
        except Exception:
            return "din276"
        if project is None:
            return "din276"
        std = str(getattr(project, "classification_standard", "") or "").strip().lower()
        if std:
            return std
        cfg = getattr(project, "config", None) or getattr(project, "settings", None)
        if isinstance(cfg, dict):
            legacy = str(cfg.get("classification_standard") or "").strip().lower()
            if legacy:
                return legacy
        return "din276"

    async def _autolink_budget_lines(
        self,
        project_id: uuid.UUID,
        lines_by_position: dict[str, SimpleNamespace],
    ) -> int:
        """Link existing budget lines to cost lines by shared ``boq_position_id``.

        Fill-nulls-only: a budget line already carrying a ``cost_line_id`` is
        left untouched. Sets both ``cost_line_id`` and ``control_account_id`` so
        account rollups can group budget without re-joining.

        ``lines_by_position`` is keyed by ``str(boq_position_id)`` and its
        values are plain namespaces (id + linkage cols) captured by the
        generation loop, so this pass never re-reads those rows. Budget-line
        fields are likewise snapshotted before the first ``update_fields`` so a
        multi-row link keeps working from one consistent view.
        """
        # Cost lines are already keyed by their originating position; keep only
        # those that actually carry a position id.
        by_position: dict[str, SimpleNamespace] = {
            key: line for key, line in lines_by_position.items() if line.boq_position_id is not None
        }

        if not by_position:
            return 0

        budget_lines, _ = await self.budget_repo.list_for_project(project_id, limit=100000)
        # Snapshot the columns we branch on up front (see docstring).
        bl_views = [
            SimpleNamespace(
                id=bl.id,
                cost_line_id=bl.cost_line_id,
                boq_position_id=bl.boq_position_id,
            )
            for bl in budget_lines
        ]
        linked = 0
        for bl in bl_views:
            if bl.cost_line_id is not None or bl.boq_position_id is None:
                continue
            target = by_position.get(str(bl.boq_position_id))
            if target is None:
                continue
            await self.budget_repo.update_fields(
                bl.id,
                cost_line_id=target.id,
                control_account_id=target.control_account_id,
            )
            linked += 1
        return linked

    # ── Rollup ──────────────────────────────────────────────────────────────

    async def _build_links(self, project_id: uuid.UUID) -> dict[str, CostLineLinks]:
        """Collect every downstream reference per cost line in one sweep each.

        Returns a dict keyed by cost-line id string. Five scans (budget, BOQ
        positions, PO items, contract lines, RFQs) - no per-line queries.
        """
        from sqlalchemy import select

        from app.modules.boq.models import Position
        from app.modules.contracts.models import Contract, ContractLine
        from app.modules.procurement.models import PurchaseOrder, PurchaseOrderItem
        from app.modules.rfq_bidding.models import RFQ

        links: dict[str, CostLineLinks] = {}

        def _bucket(key: str) -> CostLineLinks:
            return links.setdefault(key, CostLineLinks())

        # Budget lines.
        stmt = select(BudgetLine.cost_line_id, BudgetLine.id).where(
            BudgetLine.project_id == project_id,
            BudgetLine.cost_line_id.is_not(None),
        )
        for cost_line_id, bl_id in (await self.session.execute(stmt)).all():
            _bucket(str(cost_line_id)).budget_line_ids.append(str(bl_id))

        # BOQ positions.
        stmt = select(Position.cost_line_id, Position.id).where(Position.cost_line_id.is_not(None))
        for cost_line_id, pos_id in (await self.session.execute(stmt)).all():
            _bucket(str(cost_line_id)).boq_position_ids.append(str(pos_id))

        # PO items (scoped to project via the parent PO).
        stmt = (
            select(PurchaseOrderItem.cost_line_id, PurchaseOrderItem.id)
            .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderItem.po_id)
            .where(
                PurchaseOrder.project_id == project_id,
                PurchaseOrderItem.cost_line_id.is_not(None),
            )
        )
        for cost_line_id, item_id in (await self.session.execute(stmt)).all():
            _bucket(str(cost_line_id)).po_item_ids.append(str(item_id))

        # Contract lines (scoped to project via the parent contract).
        stmt = (
            select(ContractLine.cost_line_id, ContractLine.id)
            .join(Contract, Contract.id == ContractLine.contract_id)
            .where(
                Contract.project_id == project_id,
                ContractLine.cost_line_id.is_not(None),
            )
        )
        for cost_line_id, cl_id in (await self.session.execute(stmt)).all():
            _bucket(str(cost_line_id)).contract_line_ids.append(str(cl_id))

        # RFQs carry a JSON array of cost-line ids.
        stmt = select(RFQ.id, RFQ.cost_line_ids).where(RFQ.project_id == project_id)
        for rfq_id, cost_line_ids in (await self.session.execute(stmt)).all():
            if isinstance(cost_line_ids, list):
                for raw in cost_line_ids:
                    if raw:
                        _bucket(str(raw)).rfq_ids.append(str(rfq_id))

        return links

    def _assemble_line_rollup(
        self,
        line: CostLine,
        *,
        budget: dict[str, dict[str, Decimal]],
        po: dict[str, Decimal],
        contracted: dict[str, Decimal],
        claimed: dict[str, Decimal],
        links: dict[str, CostLineLinks],
    ) -> CostLineRollupResponse:
        """Assemble one cost line's rollup from the pre-computed aggregate maps."""
        key = str(line.id)
        b = budget.get(key, {})
        budget_planned = b.get("planned", Decimal("0"))
        estimate_amount = Decimal(str(line.estimate_amount or "0"))
        return CostLineRollupResponse(
            cost_line_id=line.id,
            code=line.code,
            control_account_id=line.control_account_id,
            description=line.description,
            currency=line.currency,
            estimate_amount=estimate_amount,
            budget_planned=budget_planned,
            budget_committed=b.get("committed", Decimal("0")),
            budget_actual=b.get("actual", Decimal("0")),
            po_committed=po.get(key, Decimal("0")),
            contracted_value=contracted.get(key, Decimal("0")),
            claimed_to_date=claimed.get(key, Decimal("0")),
            variance_estimate_vs_budget=estimate_amount - budget_planned,
            links=links.get(key, CostLineLinks()),
        )

    async def _distinct_link_currencies(self, project_id: uuid.UUID) -> set[str]:
        """Distinct non-blank currencies across the linked cost-domain rows.

        Mirrors the existing ``_distinct_budget_currencies`` flag pattern but
        spans every spine source (budget lines, PO currency, contract currency,
        cost-line currency) so ``mixed_currency`` is True whenever a sum may
        have crossed a missing fx rate.
        """
        from sqlalchemy import select

        from app.modules.contracts.models import Contract, ContractLine
        from app.modules.procurement.models import PurchaseOrder, PurchaseOrderItem

        codes: set[str] = set()

        stmt = select(CostLine.currency).where(CostLine.project_id == project_id).distinct()
        for (raw,) in (await self.session.execute(stmt)).all():
            if (raw or "").strip():
                codes.add(raw.strip().upper())

        stmt = (
            select(BudgetLine.currency)
            .where(BudgetLine.project_id == project_id, BudgetLine.cost_line_id.is_not(None))
            .distinct()
        )
        for (raw,) in (await self.session.execute(stmt)).all():
            if (raw or "").strip():
                codes.add(raw.strip().upper())

        stmt = (
            select(PurchaseOrder.currency_code)
            .join(PurchaseOrderItem, PurchaseOrderItem.po_id == PurchaseOrder.id)
            .where(PurchaseOrder.project_id == project_id, PurchaseOrderItem.cost_line_id.is_not(None))
            .distinct()
        )
        for (raw,) in (await self.session.execute(stmt)).all():
            if (raw or "").strip():
                codes.add(raw.strip().upper())

        stmt = (
            select(Contract.currency)
            .join(ContractLine, ContractLine.contract_id == Contract.id)
            .where(Contract.project_id == project_id, ContractLine.cost_line_id.is_not(None))
            .distinct()
        )
        for (raw,) in (await self.session.execute(stmt)).all():
            if (raw or "").strip():
                codes.add(raw.strip().upper())

        return codes

    async def rollup_for_project(self, project_id: uuid.UUID) -> SpineRollupResponse:
        """Assemble the project-wide Cost Spine rollup from grouped aggregates."""
        accounts = await self.account_repo.list_for_project(project_id)
        lines, _ = await self.line_repo.list_for_project(project_id, limit=100000)

        budget = await self.spine_repo.budget_aggregate_by_cost_line(project_id)
        po = await self.spine_repo.po_committed_by_cost_line(project_id)
        contracted = await self.spine_repo.contract_value_by_cost_line(project_id)
        claimed = await self.spine_repo.claimed_to_date_by_cost_line(project_id)
        links = await self._build_links(project_id)

        line_rollups = [
            self._assemble_line_rollup(
                line,
                budget=budget,
                po=po,
                contracted=contracted,
                claimed=claimed,
                links=links,
            )
            for line in lines
        ]

        totals = {
            "estimate_amount": Decimal("0"),
            "budget_planned": Decimal("0"),
            "budget_committed": Decimal("0"),
            "budget_actual": Decimal("0"),
            "po_committed": Decimal("0"),
            "contracted_value": Decimal("0"),
            "claimed_to_date": Decimal("0"),
        }
        for r in line_rollups:
            totals["estimate_amount"] += r.estimate_amount
            totals["budget_planned"] += r.budget_planned
            totals["budget_committed"] += r.budget_committed
            totals["budget_actual"] += r.budget_actual
            totals["po_committed"] += r.po_committed
            totals["contracted_value"] += r.contracted_value
            totals["claimed_to_date"] += r.claimed_to_date
        totals_str = {k: str(v) for k, v in totals.items()}
        totals_str["variance_estimate_vs_budget"] = str(totals["estimate_amount"] - totals["budget_planned"])

        currency = await self._get_project_currency(project_id)
        mixed = len(await self._distinct_link_currencies(project_id)) > 1

        return SpineRollupResponse(
            currency=currency,
            mixed_currency=mixed,
            accounts=[_control_account_to_response(a) for a in accounts],
            lines=line_rollups,
            totals=totals_str,
        )

    async def rollup_for_line(self, line_id: uuid.UUID) -> CostLineRollupResponse:
        """Assemble the rollup for a single cost line. Raises 404 if missing."""
        line = await self.line_repo.get_by_id(line_id)
        if line is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Cost line not found")

        project_id = line.project_id
        budget = await self.spine_repo.budget_aggregate_by_cost_line(project_id)
        po = await self.spine_repo.po_committed_by_cost_line(project_id)
        contracted = await self.spine_repo.contract_value_by_cost_line(project_id)
        claimed = await self.spine_repo.claimed_to_date_by_cost_line(project_id)
        links = await self._build_links(project_id)

        return self._assemble_line_rollup(
            line,
            budget=budget,
            po=po,
            contracted=contracted,
            claimed=claimed,
            links=links,
        )

    # ── Link / unlink a downstream target ─────────────────────────────────────

    async def link_target(
        self,
        line_id: uuid.UUID,
        target_type: str,
        target_id: uuid.UUID,
    ) -> CostLineRollupResponse:
        """Link a downstream entity to a cost line, then return its rollup.

        ``target_type`` is one of ``boq_position`` / ``budget_line`` /
        ``po_item`` / ``contract_line`` / ``rfq``. The target must belong to the
        same project as the cost line (404 on a cross-project / missing target).
        """
        line = await self.line_repo.get_by_id(line_id)
        if line is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Cost line not found")
        await self._apply_link(line, target_type, target_id, link=True)
        return await self.rollup_for_line(line_id)

    async def unlink_target(
        self,
        line_id: uuid.UUID,
        target_type: str,
        target_id: uuid.UUID,
    ) -> CostLineRollupResponse:
        """Detach a downstream entity from a cost line, then return its rollup."""
        line = await self.line_repo.get_by_id(line_id)
        if line is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Cost line not found")
        await self._apply_link(line, target_type, target_id, link=False)
        return await self.rollup_for_line(line_id)

    async def _apply_link(
        self,
        line: CostLine,
        target_type: str,
        target_id: uuid.UUID,
        *,
        link: bool,
    ) -> None:
        """Set or clear ``cost_line_id`` on the target row after a project check."""
        from sqlalchemy import update

        from app.modules.boq.models import BOQ, Position
        from app.modules.contracts.models import Contract, ContractLine
        from app.modules.procurement.models import PurchaseOrder, PurchaseOrderItem
        from app.modules.rfq_bidding.models import RFQ

        project_id = line.project_id
        new_value = line.id if link else None
        normalized = (target_type or "").strip().lower()

        if normalized == "boq_position":
            pos = await self.session.get(Position, target_id)
            if pos is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Target not found")
            boq = await self.session.get(BOQ, pos.boq_id)
            if boq is None or boq.project_id != project_id:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Target not found")
            await self.session.execute(update(Position).where(Position.id == target_id).values(cost_line_id=new_value))

        elif normalized == "budget_line":
            bl = await self.session.get(BudgetLine, target_id)
            if bl is None or bl.project_id != project_id:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Target not found")
            await self.budget_repo.update_fields(
                target_id,
                cost_line_id=new_value,
                control_account_id=(line.control_account_id if link else None),
            )

        elif normalized == "po_item":
            item = await self.session.get(PurchaseOrderItem, target_id)
            if item is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Target not found")
            po = await self.session.get(PurchaseOrder, item.po_id)
            if po is None or po.project_id != project_id:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Target not found")
            await self.session.execute(
                update(PurchaseOrderItem).where(PurchaseOrderItem.id == target_id).values(cost_line_id=new_value)
            )

        elif normalized == "contract_line":
            cl = await self.session.get(ContractLine, target_id)
            if cl is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Target not found")
            contract = await self.session.get(Contract, cl.contract_id)
            if contract is None or contract.project_id != project_id:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Target not found")
            await self.session.execute(
                update(ContractLine).where(ContractLine.id == target_id).values(cost_line_id=new_value)
            )

        elif normalized == "rfq":
            rfq = await self.session.get(RFQ, target_id)
            if rfq is None or rfq.project_id != project_id:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Target not found")
            current = list(rfq.cost_line_ids or [])
            line_id_str = str(line.id)
            if link:
                if line_id_str not in {str(c) for c in current}:
                    current.append(line_id_str)
            else:
                current = [c for c in current if str(c) != line_id_str]
            await self.session.execute(update(RFQ).where(RFQ.id == target_id).values(cost_line_ids=current))
            await self.session.flush()
            self.session.expire_all()

        else:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=(
                    "Invalid target_type. Expected one of: boq_position, budget_line, po_item, contract_line, rfq."
                ),
            )

        await self.session.flush()
        self.session.expire_all()

    # ── Actual-cost posting (Gap B - shared spine method) ─────────────────────

    async def post_actual_to_budget_line(
        self,
        project_id: uuid.UUID,
        cost_line_id: uuid.UUID | None,
        cost_category: str | None,
        amount_base: str,
        currency: str,
        source_kind: str,
        source_ref: str,
        *,
        idempotency_key: str,
    ) -> BudgetLine:
        """Idempotently upsert ``BudgetLine.actual_amount`` from an actual cost.

        This is the single shared sink for posting realised cost into the cost
        spine. Finance calls it when an invoice is paid; Gaps A/C/E (labour,
        equipment, certified-claim receivable) will call it later for their own
        ``source_kind``. Keeping the posting logic here means every actual lands
        with identical idempotency, FX-audit and event semantics.

        Semantics:
            * Resolves (or creates) the budget row matching
              ``(project_id, cost_line_id, cost_category)``. ``cost_category``
              ``None`` is stored as ``""`` (the NOT-NULL column sentinel for
              "uncategorised") so a headerless posting lands on one stable row.
            * Increments ``actual_amount`` by ``amount_base`` (Decimal end to
              end; ``amount_base`` is already in the project base currency -
              the caller is responsible for FX conversion and must NEVER zero a
              foreign value when a rate is missing).
            * Idempotent on ``(source_kind, source_ref)``: the posting is
              recorded in ``metadata.postings``; re-posting the same source is a
              no-op that returns the row unchanged. ``idempotency_key`` is
              stored alongside for the caller's own audit/replay correlation.
            * Emits ``costmodel.budget_line.actual_posted`` on a real change.

        Args:
            project_id: Owning project (must exist and carry a base currency).
            cost_line_id: Optional cost-spine link; when set must belong to the
                project.
            cost_category: One of the allowed categories, or ``None`` /
                ``""`` for uncategorised.
            amount_base: Decimal-as-string amount in the project base currency.
            currency: Original source-line currency, recorded for audit only.
            source_kind: Posting source family (e.g. ``"invoice_paid"``).
            source_ref: Stable unique reference within the source family
                (e.g. ``"{invoice_id}:{item_id}"``).
            idempotency_key: Caller-supplied replay token (recorded in the
                posting trail).

        Returns:
            The created or updated ``BudgetLine`` row (or the unchanged row when
            the posting was already applied).

        Raises:
            HTTPException: 404 when the project / cost line is missing or
                cross-project; 400 when the project has no base currency, the
                category is unknown, or the amount is not a finite number.
        """
        # ── 1. Validate project + base currency ──────────────────────────
        base_currency = await self._get_project_currency(project_id)
        if not base_currency:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    "Project has no base currency configured - cannot post an "
                    "actual cost without a currency to denominate it in."
                ),
            )

        # ── 2. Validate cost line belongs to the project (when supplied) ──
        control_account_id: uuid.UUID | None = None
        if cost_line_id is not None:
            cost_line = await self.line_repo.get_by_id(cost_line_id)
            if cost_line is None or cost_line.project_id != project_id:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="cost_line_id does not reference a cost line in this project.",
                )
            control_account_id = cost_line.control_account_id

        # ── 3. Validate category ──────────────────────────────────────────
        normalized_category = normalize_cost_type(cost_category) or (cost_category or "").strip().lower()
        if normalized_category and normalized_category not in _ACTUAL_COST_CATEGORIES:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"Unknown cost_category '{cost_category}'. Allowed: {', '.join(sorted(_ACTUAL_COST_CATEGORIES))}."
                ),
            )

        # ── 4. Validate amount ────────────────────────────────────────────
        try:
            amount = Decimal(str(amount_base))
        except (InvalidOperation, ValueError, TypeError) as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid amount_base: {amount_base!r}",
            ) from exc
        if not amount.is_finite():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Non-finite amount_base: {amount_base!r}",
            )

        # ── 5. Resolve or create the target budget line ───────────────────
        line = await self.budget_repo.find_for_actual_posting(
            project_id,
            cost_line_id=cost_line_id,
            category=normalized_category,
        )

        # Quantize to 2dp once so the posting trail amount matches exactly what
        # is added to actual_amount (no "900.0" vs "900.00" audit mismatch).
        amount = amount.quantize(Decimal("0.01"))
        posting_entry = {
            "source_kind": source_kind,
            "source_ref": source_ref,
            "idempotency_key": idempotency_key,
            "amount": str(amount),
            "currency": currency or "",
            "posted_at": datetime.now(UTC).isoformat(),
        }

        if line is None:
            # New row: actual_amount = amount, seed the posting trail.
            line = BudgetLine(
                project_id=project_id,
                cost_line_id=cost_line_id,
                control_account_id=control_account_id,
                category=normalized_category,
                description="Actual cost (auto)",
                planned_amount="0",
                committed_amount="0",
                actual_amount=str(amount),
                forecast_amount="0",
                currency=base_currency,
                metadata_={"kind": _ACTUAL_POSTING_MARKER, "postings": [posting_entry]},
            )
            line = await self.budget_repo.create(line)
            # Capture identity/linkage NOW - a later session.expire_all (none
            # here, but kept for symmetry) must never force a sync lazy-load.
            await self._publish_actual_posted(
                budget_line_id=line.id,
                project_id=project_id,
                cost_line_id=cost_line_id,
                category=normalized_category,
                source_kind=source_kind,
                source_ref=source_ref,
                amount=amount,
            )
            logger.info(
                "Actual posted (new line): project=%s line=%s kind=%s ref=%s +%s",
                project_id,
                line.id,
                source_kind,
                source_ref,
                amount,
            )
            return line

        # ── 6. Existing row: lock, then idempotency check on (source_kind, source_ref)
        line_id = line.id

        # Serialise concurrent posters with a row lock (lost-update fix).
        # ``actual_amount`` is a Decimal-as-string column, so the increment is a
        # read-modify-write that cannot be expressed as an atomic SQL UPDATE.
        # Re-fetch the row ``FOR UPDATE`` inside the active transaction
        # immediately before the read: a second poster landing on the SAME
        # budget row (same project_id + cost_line_id + category) from a
        # different source then blocks here until the first transaction commits,
        # and only afterwards reads the now-incremented ``actual_amount`` -- so
        # two concurrent postings sum correctly instead of both reading the same
        # ``prior`` and one increment being silently lost. The idempotency guard
        # below still de-dupes the SAME (source_kind, source_ref); the lock
        # serialises DIFFERENT postings racing on the same row. ``FOR UPDATE`` is
        # honoured on PostgreSQL (the only supported backend); mirrors the
        # ``with_for_update`` pattern in approval_routes/service.py and
        # procurement/repository.py. Re-reading the locked row also refreshes
        # ``actual_amount`` / ``metadata_`` to the latest committed state.
        from sqlalchemy import select

        locked = (
            await self.session.execute(select(BudgetLine).where(BudgetLine.id == line_id).with_for_update())
        ).scalar_one_or_none()
        if locked is not None:
            line = locked

        # Snapshot every attribute we need BEFORE the update, so the posting is
        # derived from the row as it was read under the row lock above and not
        # reloaded afterwards (MissingGreenlet on the async session).
        existing_cost_line_id = line.cost_line_id
        line_category = line.category or ""
        md = dict(line.metadata_) if isinstance(line.metadata_, dict) else {}
        postings = md.get("postings")
        if not isinstance(postings, list):
            postings = []
        already = any(
            isinstance(p, dict) and p.get("source_kind") == source_kind and p.get("source_ref") == source_ref
            for p in postings
        )
        if already:
            # Replay - return the row unchanged (no event, no double count).
            logger.info(
                "Actual posting skipped (already applied): project=%s line=%s kind=%s ref=%s",
                project_id,
                line_id,
                source_kind,
                source_ref,
            )
            refreshed = await self.budget_repo.get_by_id(line_id)
            return refreshed if refreshed is not None else line

        prior = _str_to_decimal(line.actual_amount)
        new_actual = (prior + amount).quantize(Decimal("0.01"))
        postings = [*postings, posting_entry]
        md["postings"] = postings
        if md.get("kind") is None:
            md["kind"] = _ACTUAL_POSTING_MARKER

        # Fill a missing cost-line / account link if this posting carries one
        # (a budget line created before the spine may now learn its link).
        fill: dict[str, object] = {"actual_amount": str(new_actual), "metadata_": md}
        resolved_cost_line_id = existing_cost_line_id
        if existing_cost_line_id is None and cost_line_id is not None:
            fill["cost_line_id"] = cost_line_id
            resolved_cost_line_id = cost_line_id
            if control_account_id is not None:
                fill["control_account_id"] = control_account_id

        await self.budget_repo.update_fields(line_id, **fill)
        await self._publish_actual_posted(
            budget_line_id=line_id,
            project_id=project_id,
            cost_line_id=resolved_cost_line_id,
            category=line_category,
            source_kind=source_kind,
            source_ref=source_ref,
            amount=amount,
        )
        logger.info(
            "Actual posted (increment): project=%s line=%s kind=%s ref=%s +%s -> %s",
            project_id,
            line_id,
            source_kind,
            source_ref,
            amount,
            new_actual,
        )

        updated = await self.budget_repo.get_by_id(line_id)
        if updated is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Budget line not found after posting",
            )
        return updated

    @staticmethod
    async def _publish_actual_posted(
        *,
        budget_line_id: uuid.UUID,
        project_id: uuid.UUID,
        cost_line_id: uuid.UUID | None,
        category: str,
        source_kind: str,
        source_ref: str,
        amount: Decimal,
    ) -> None:
        """Emit ``costmodel.budget_line.actual_posted`` for downstream consumers.

        Takes only primitives (never an ORM row) so the payload is read before
        the surrounding ``update_fields`` rather than off the row afterwards -
        an attribute that has to be reloaded raises MissingGreenlet under the
        async session. Gap D (cost-overrun alerts) and reporting subscribe here.
        """
        from app.modules.costmodel.events import EVENT_BUDGET_LINE_ACTUAL_POSTED

        await _safe_publish(
            EVENT_BUDGET_LINE_ACTUAL_POSTED,
            {
                "project_id": str(project_id),
                "budget_line_id": str(budget_line_id),
                "cost_line_id": str(cost_line_id) if cost_line_id else None,
                "category": category or "",
                "source_kind": source_kind,
                "source_ref": source_ref,
                "amount": str(amount),
            },
            source_module="oe_costmodel",
        )


# ── Labour actuals (field labour -> budget) ────────────────────────────────────


# Marker used to find/track the single auto-maintained labour budget line per
# project, and to record which (report_id, status) pairs have already been
# folded into ``actual_amount`` so a submit -> approve pair never double-counts.
_LABOUR_LINE_MARKER = "labour_actuals_auto"


class LabourActualsService:
    """Roll field-reported labour hours into the project budget actuals.

    Subscribes (via :data:`event_bus`) to ``fieldreports.labour.logged`` and,
    for each event, converts every workforce row's ``hours x cost_rate`` into
    the project base currency and accumulates the total onto a single
    auto-maintained ``category="labor"`` budget line. The line is found /
    created idempotently per project (tagged via ``metadata.kind``), and each
    event is applied at most once (the ``(report_id, status)`` key is recorded
    in the line metadata).

    That key stops a replay and nothing else. Two honest records of the same
    day - the foreman's phone and the office timesheet - carry different report
    ids by construction, so both used to land and the project read as having
    paid twice for one shift. A second, coarser claim closes that: the first
    source to cost a given ``(project, day, worker)`` takes it, and a later one
    skips those rows and says so. See :class:`LabourWorkerDay`.

    Rows with no ``resource_id`` cannot be claimed and are costed as they
    arrive - there is nothing to match them on. That is the case the field
    roster picker exists to make rare.

    FX is never blended: a row's own currency (explicit, or the resource's
    currency) is converted to the project base via the project ``fx_rates``
    using the shared :func:`_amount_in_base` helper.
    """

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.budget_repo = BudgetLineRepository(session)

    @staticmethod
    def _to_decimal(value: object) -> Decimal:
        if value is None:
            return Decimal("0")
        try:
            d = Decimal(str(value))
        except (ValueError, ArithmeticError, TypeError):
            return Decimal("0")
        return d if d.is_finite() and d >= 0 else Decimal("0")

    async def _resource_rate(self, resource_id: str) -> tuple[Decimal, str]:
        """Return ``(default_cost_rate, currency)`` for a resource, or (0, "")."""
        try:
            rid = uuid.UUID(str(resource_id))
        except (ValueError, AttributeError, TypeError):
            return Decimal("0"), ""
        try:
            from app.modules.resources.repository import ResourceRepository

            resource = await ResourceRepository(self.session).get_by_id(rid)
        except Exception:
            return Decimal("0"), ""
        if resource is None:
            return Decimal("0"), ""
        rate = resource.default_cost_rate if resource.default_cost_rate is not None else Decimal("0")
        return self._to_decimal(rate), (resource.currency or "").strip().upper()

    async def compute_labour_cost(
        self,
        project_id: uuid.UUID,
        rows: list[dict],
    ) -> Decimal:
        """Compute the total labour cost of ``rows`` in the project base currency.

        Pure aggregation (no writes) so it is unit-testable in isolation:
        for each row, ``hours x rate`` is evaluated in the row's own currency,
        then converted to base via ``_amount_in_base``. A row with neither an
        explicit ``cost_rate`` nor a resolvable resource rate contributes 0.
        """
        return sum((amount for _row, amount in await self._row_costs(project_id, rows)), Decimal("0"))

    async def _row_costs(self, project_id: uuid.UUID, rows: list[dict]) -> list[tuple[dict, Decimal]]:
        """Each costable row with its own base-currency cost.

        The per-row form of :meth:`compute_labour_cost`. Payroll superseding a
        field estimate has to take back one worker's day, not a whole report, so
        what each row put on the line is kept beside the report's total.
        """
        base, fx = await self.budget_repo._project_fx_context(project_id)
        costs: list[tuple[dict, Decimal]] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            hours = self._to_decimal(row.get("hours"))
            if hours <= 0:
                continue

            rate = self._to_decimal(row.get("cost_rate"))
            row_ccy = (str(row.get("currency") or "")).strip().upper()
            if rate <= 0 and row.get("resource_id"):
                rate, res_ccy = await self._resource_rate(str(row["resource_id"]))
                if not row_ccy:
                    row_ccy = res_ccy
            if rate <= 0:
                continue

            amount_native = hours * rate
            costs.append((row, _amount_in_base(str(amount_native), row_ccy, base, fx)))
        return costs

    async def _find_labour_line(self, project_id: uuid.UUID) -> BudgetLine | None:
        """The auto-maintained labour budget line, or ``None`` if there is none.

        Separate from :meth:`_get_or_create_labour_line` because a reversal must
        never mint the line it is crediting. Posting is what creates it; if the
        line is absent then no labour was ever costed here and there is nothing
        to take back.
        """
        lines, _ = await self.budget_repo.list_for_project(project_id, category="labor", limit=1000)
        for line in lines:
            md = line.metadata_ if isinstance(line.metadata_, dict) else {}
            if md.get("kind") == _LABOUR_LINE_MARKER:
                return line
        return None

    async def _lock_labour_line(self, line: BudgetLine) -> BudgetLine:
        """Take the line's row lock for the rest of the transaction and re-read it.

        Posting and reversal both read ``metadata_`` (the replay keys, the
        reversed-before-posted memory), change it and write the whole value
        back. Two handlers on one project run as concurrent tasks, so without
        the lock the second one writes over the first one's keys. The lock
        makes the second wait for the first to commit and read what it left.
        SQLite has no row locks and ignores it; PostgreSQL honours it.
        """
        from sqlalchemy import select

        stmt = (
            select(BudgetLine)
            .where(BudgetLine.id == line.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return (await self.session.execute(stmt)).scalar_one()

    async def _get_or_create_labour_line(self, project_id: uuid.UUID) -> BudgetLine:
        """Find (or create) the single auto-maintained labour budget line.

        Two first postings on one project would each find no line and create one; on PostgreSQL a
        transaction-scoped advisory lock per project makes the second wait and then find the first's line.
        """
        bind = self.session.get_bind()
        if bind.dialect.name == "postgresql":
            from sqlalchemy import text

            await self.session.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                {"key": f"oe_costmodel_labour_line:{project_id}"},
            )
        existing = await self._find_labour_line(project_id)
        if existing is not None:
            return existing

        currency = await CostModelService(self.session)._get_project_currency(project_id)
        line = BudgetLine(
            project_id=project_id,
            category="labor",
            description="Field labour (auto)",
            planned_amount="0",
            committed_amount="0",
            actual_amount="0",
            forecast_amount="0",
            currency=currency,
            metadata_={"kind": _LABOUR_LINE_MARKER, "applied_events": []},
        )
        return await self.budget_repo.create(line)

    async def _claim_worker_days(
        self,
        project_id: uuid.UUID,
        rows: list[dict],
        *,
        work_date: str,
        source_module: str,
        source_ref: str,
    ) -> tuple[list[dict], list[str]]:
        """Take the ``(project, day, worker)`` claim for every row that can hold one.

        Returns ``(countable_rows, skipped_workers)``. A row is countable when
        nobody else has already costed that worker on that day; the workers
        dropped are named so the caller can say whose hours were left out and
        an approver can go and look at the other document.

        Rows with no worker are always countable - there is no key to compare
        them on, so refusing them would drop real hours to avoid a duplicate we
        cannot prove exists.

        With no ``work_date`` there is no claim to take and every row passes,
        which is exactly how this behaved before the claim existed. An older
        publisher that does not send a date is therefore not silently changed.
        """
        from sqlalchemy import select
        from sqlalchemy.exc import IntegrityError

        if not work_date:
            logger.debug(
                "Labour event from %s carries no work date, worker-day claims skipped",
                source_module or "an unnamed module",
            )
            return list(rows), []

        countable: list[dict] = []
        skipped: list[str] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            resource_id = str(row.get("resource_id") or "").strip()
            if not resource_id:
                countable.append(row)
                continue

            existing = (
                await self.session.execute(
                    select(LabourWorkerDay).where(
                        LabourWorkerDay.project_id == project_id,
                        LabourWorkerDay.work_date == work_date,
                        LabourWorkerDay.resource_id == resource_id,
                    )
                )
            ).scalar_one_or_none()
            if existing is not None:
                # Held by this same document: a redelivery, not a second source.
                if existing.source_ref == source_ref:
                    countable.append(row)
                else:
                    # Name both figures. The claim keeps the first source's
                    # hours, so a phone punch of 4h beating a 10h timesheet
                    # costs the day at 4h - a discrepancy somebody has to see,
                    # not just a worker who was skipped.
                    skipped.append(
                        f"{resource_id} ({self._to_decimal(row.get('hours'))}h here, "
                        f"{self._to_decimal(existing.hours)}h costed by {existing.source_module or 'another source'})"
                    )
                continue

            claim = LabourWorkerDay(
                project_id=project_id,
                work_date=work_date,
                resource_id=resource_id,
                source_module=source_module,
                source_ref=source_ref,
                hours=self._to_decimal(row.get("hours")),
            )
            try:
                async with self.session.begin_nested():
                    self.session.add(claim)
                    await self.session.flush()
            except IntegrityError:
                # Another source claimed the same worker-day between the read
                # and the write. Losing the race means the hours are already
                # counted, so this row drops out rather than doubling.
                skipped.append(resource_id)
                continue
            countable.append(row)
        return countable, skipped

    async def _release_worker_days(
        self,
        project_id: uuid.UUID,
        rows: list[dict],
        *,
        work_date: str,
        source_ref: str,
    ) -> tuple[list[dict], list[str]]:
        """Give back the ``(project, day, worker)`` claims ``source_ref`` holds.

        Returns ``(refundable_rows, foreign_workers)``. A row is refundable when
        the document being reversed is the one that actually costed it: either
        it holds the claim, or the row names no worker and so was costed
        unconditionally and must be taken back unconditionally.

        A day whose claim belongs to somebody else was never costed by this
        document. Subtracting it would take money off the budget that the other
        source correctly posted, so those rows are named and left alone - the
        other document keeps both its claim and its money.

        Without a ``work_date`` there are no claims to consult, so nothing is
        held back; the reversal simply undoes what the original added.
        """
        from sqlalchemy import select

        if not work_date:
            return list(rows), []

        refundable: list[dict] = []
        foreign: list[str] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            resource_id = str(row.get("resource_id") or "").strip()
            if not resource_id:
                refundable.append(row)
                continue

            claim = (
                await self.session.execute(
                    select(LabourWorkerDay).where(
                        LabourWorkerDay.project_id == project_id,
                        LabourWorkerDay.work_date == work_date,
                        LabourWorkerDay.resource_id == resource_id,
                    )
                )
            ).scalar_one_or_none()
            if claim is None:
                # Nothing holds the day. The original was costed with the guard
                # standing down (no date, or before this table existed), so the
                # reversal has to undo it all the same.
                refundable.append(row)
                continue
            if claim.source_ref != source_ref:
                foreign.append(resource_id)
                continue
            await self.session.delete(claim)
            refundable.append(row)
        await self.session.flush()
        return refundable, foreign

    async def reverse_labour_event(
        self,
        *,
        project_id: uuid.UUID,
        report_id: str,
        reverses_id: str,
        rows: list[dict],
        work_date: str = "",
        source_module: str = "",
    ) -> Decimal:
        """Take a reversed document's labour actuals back off the budget line.

        The mirror of :meth:`apply_labour_event`. Approving a timesheet posts
        money and claims each worker-day; reversing it has to undo both. Undoing
        only the money would leave the day claimed forever, so neither the
        corrected sheet nor the phone could ever cost it again - the reversal
        would strand the worker's day rather than free it.

        Idempotent on the *reversing* document's own id, so a redelivered
        reversal subtracts once. Returns the amount taken off (0 when skipped).

        Args:
            project_id: The project whose labour line is being credited.
            report_id: The reversing document's id - its replay key.
            reverses_id: The original document, matched against each claim so a
                day costed by another source is not given away here.
            rows: The reversing document's rows, hours positive.
            work_date: ISO ``YYYY-MM-DD`` of the work. Empty means the claims
                were never taken, so there is nothing to hand back.
            source_module: Who reversed, for the log.
        """
        line = await self._find_labour_line(project_id)
        if line is None:
            return Decimal("0")  # nothing was ever posted here
        line = await self._lock_labour_line(line)

        md = dict(line.metadata_) if isinstance(line.metadata_, dict) else {}
        applied = md.get("applied_events")
        if not isinstance(applied, list):
            applied = []
        event_key = f"{report_id}:reversed"
        if event_key in applied:
            return Decimal("0")

        if not any(str(key).startswith(f"{reverses_id}:") for key in applied):
            # The original's event has not reached the line. Handlers run as
            # separate tasks, so a reversal published right after its approval
            # can win the race. Crediting now would take money off other
            # documents (floored at zero), and the original would then post in
            # full; instead remember the pair, so the original is dropped when
            # it arrives and the two net to nothing.
            tombstones = md.get("reversed_before_posted")
            tombstones = tombstones if isinstance(tombstones, list) else []
            md["reversed_before_posted"] = [*tombstones, reverses_id]
            md["applied_events"] = [*applied, event_key]
            await self.budget_repo.update_fields(line.id, metadata_=md)
            logger.info(
                "Labour reversal: project=%s reversal=%s of=%s arrived before the original posted, "
                "the original will be dropped",
                project_id,
                report_id,
                reverses_id,
            )
            return Decimal("0")

        refundable, foreign = await self._release_worker_days(
            project_id,
            rows,
            work_date=work_date,
            source_ref=reverses_id,
        )
        if foreign:
            logger.warning(
                "Labour reversal: project=%s reversal=%s of=%s left %d worker-day(s) on %s alone, "
                "another source had costed them (%s)",
                project_id,
                report_id,
                reverses_id,
                len(foreign),
                work_date,
                ", ".join(sorted(set(foreign))),
            )
        # Credit what was posted, not what these hours would cost today. The
        # amount each event put on the line is recorded beside its replay key
        # precisely so a rate edited in between cannot leave a residue.
        posted = md.get("applied_amounts")
        posted = posted if isinstance(posted, dict) else {}
        recorded = [posted[key] for key in posted if str(key).startswith(f"{reverses_id}:")]
        if recorded:
            amount = sum((self._to_decimal(value) for value in recorded), Decimal("0"))
        else:
            # Posted before the amount was recorded, so today's rates are the
            # only figure available. Say so: the credit may not match the debit.
            amount = await self.compute_labour_cost(project_id, refundable)
            logger.info(
                "Labour reversal: project=%s of=%s has no recorded posting, crediting %s recomputed at current rates",
                project_id,
                reverses_id,
                amount,
            )
        if amount <= 0:
            return Decimal("0")

        prior = self._to_decimal(line.actual_amount)
        new_actual = (prior - amount).quantize(Decimal("0.01"))
        if new_actual < 0:
            # The original's hours are not on this line - its event was lost, or
            # somebody edited the actual by hand. Crediting past zero would
            # invent a negative cost, so the column floors and the gap is said
            # out loud rather than absorbed.
            logger.warning(
                "Labour reversal: project=%s reversal=%s wanted to credit %s but only %s was posted, floored at zero",
                project_id,
                report_id,
                amount,
                prior,
            )
            amount = prior
            new_actual = Decimal("0.00")

        applied = [*applied, event_key]
        md["applied_events"] = applied
        await self.budget_repo.update_fields(
            line.id,
            actual_amount=str(new_actual),
            metadata_=md,
        )
        logger.info(
            "Labour actuals: project=%s reversal=%s of=%s source=%s -%s -> %s",
            project_id,
            report_id,
            reverses_id,
            source_module or "unnamed",
            amount,
            new_actual,
        )
        return amount

    async def apply_labour_event(
        self,
        *,
        project_id: uuid.UUID,
        report_id: str,
        status_value: str,
        rows: list[dict],
        work_date: str = "",
        source_module: str = "",
    ) -> Decimal:
        """Fold one labour event into the labour budget line's ``actual_amount``.

        Idempotent on ``(report_id, status_value)``: re-firing the same event
        (or a submit followed by an approve carrying identical hours) adds the
        amount at most once. Returns the amount applied (0 when skipped).

        A second guard runs per worker per day. The same shift arrives here from
        the foreman's phone and from the office timesheet under two different
        report ids, so the event key cannot see it; ``work_date`` plus each
        row's ``resource_id`` can. Whichever source arrives first costs the day
        and the other is skipped, named in the log.

        Args:
            project_id: The project whose labour line is being updated.
            report_id: The source document id, used as the replay key.
            status_value: The source document status at publish time.
            rows: Workforce rows (``hours``, ``resource_id``, ``cost_rate``...).
            work_date: ISO ``YYYY-MM-DD`` the work was performed. Empty disables
                the worker-day guard, which is what an older publisher gets.
            source_module: Who published, recorded on the claim for trace.
        """
        amount = await self.compute_labour_cost(project_id, rows)
        if amount <= 0:
            return Decimal("0")

        line = await self._lock_labour_line(await self._get_or_create_labour_line(project_id))
        md = dict(line.metadata_) if isinstance(line.metadata_, dict) else {}
        applied = md.get("applied_events")
        if not isinstance(applied, list):
            applied = []
        event_key = f"{report_id}:{status_value}"
        if event_key in applied:
            return Decimal("0")  # already counted
        if report_id in (md.get("reversed_before_posted") or []):
            # Its reversal got here first and is already on the line: posting it now
            # would leave a cost that nothing reverses.
            md["applied_events"] = [*applied, event_key]
            await self.budget_repo.update_fields(line.id, metadata_=md)
            logger.info(
                "Labour actuals: project=%s report=%s was reversed before it posted, dropped", project_id, report_id
            )
            return Decimal("0")

        countable, skipped = await self._claim_worker_days(
            project_id,
            rows,
            work_date=work_date,
            source_module=source_module,
            source_ref=report_id,
        )
        if skipped:
            logger.warning(
                "Labour actuals: project=%s report=%s skipped %d worker-day(s) on %s already "
                "costed from another source (%s)",
                project_id,
                report_id,
                len(skipped),
                work_date,
                ", ".join(sorted(set(skipped))),
            )
        row_costs = await self._row_costs(project_id, countable)
        amount = sum((cost for _row, cost in row_costs), Decimal("0"))

        prior = self._to_decimal(line.actual_amount)
        new_actual = (prior + amount).quantize(Decimal("0.01"))
        applied = [*applied, event_key]
        md["applied_events"] = applied
        # What this event actually put on the line, so a later reversal credits
        # the figure that was posted rather than re-deriving it from today's
        # rates. A rate edited between approval and reversal would otherwise
        # leave a residue on the budget that nothing accounts for.
        posted = md.get("applied_amounts")
        if not isinstance(posted, dict):
            posted = {}
        md["applied_amounts"] = {**posted, event_key: str(amount)}
        # The same figure split by worker, so an approved payroll batch can take
        # back exactly the days it pays for (see supersede_with_payroll).
        workers: dict[str, str] = {}
        unnamed = Decimal("0")
        for row, cost in row_costs:
            resource_id = str(row.get("resource_id") or "").strip()
            if resource_id:
                workers[resource_id] = str(self._to_decimal(workers.get(resource_id)) + cost)
            else:
                unnamed += cost
        breakdown = md.get("applied_rows")
        if not isinstance(breakdown, dict):
            breakdown = {}
        md["applied_rows"] = {
            **breakdown,
            event_key: {"date": work_date, "workers": workers, "unnamed": str(unnamed)},
        }

        await self.budget_repo.update_fields(
            line.id,
            actual_amount=str(new_actual),
            metadata_=md,
        )
        logger.info(
            "Labour actuals: project=%s report=%s status=%s +%s -> %s",
            project_id,
            report_id,
            status_value,
            amount,
            new_actual,
        )
        return amount

    async def supersede_with_payroll(
        self,
        *,
        project_id: uuid.UUID,
        batch_id: str,
        entries: list[dict],
    ) -> Decimal:
        """Take the field estimate off the budget for the days a payroll batch pays.

        Field labour is costed as it is logged, at the resource's rate. A payroll
        batch is built from those same field records and, once approved, posts
        what the people are actually paid. Without this both stay on the budget
        and the project reads as having paid each covered day twice. Payroll is
        the better figure for a day it covers, so the estimate for that day comes
        off and payroll's posting is the only one left.

        A named entry ``(resource_id, work_date)`` takes the worker-day claim over
        from whichever field document held it, so a field record arriving later
        for that day is skipped exactly like a second field source, and a later
        reversal of the field document does not refund money payroll now owns.
        An unnamed entry (headcount only) has no worker to match, so it covers
        the unnamed field cost recorded for its date.

        Idempotent on the batch id. Returns the amount taken off the field line.

        Args:
            project_id: The project the batch belongs to.
            batch_id: The approved batch, recorded on each claim it takes over.
            entries: The batch entries as ``{"resource_id", "work_date", "hours"}``.
        """
        from sqlalchemy import select

        line = await self._find_labour_line(project_id)
        md = dict(line.metadata_) if line is not None and isinstance(line.metadata_, dict) else {}
        applied = md.get("applied_events")
        if not isinstance(applied, list):
            applied = []
        event_key = f"payroll:{batch_id}"
        if event_key in applied:
            return Decimal("0")

        posted = md.get("applied_amounts")
        posted = dict(posted) if isinstance(posted, dict) else {}
        breakdown = md.get("applied_rows")
        breakdown = (
            {k: dict(v) for k, v in breakdown.items() if isinstance(v, dict)} if isinstance(breakdown, dict) else {}
        )

        def _take(key: str, amount: Decimal) -> None:
            remaining = self._to_decimal(posted.get(key)) - amount
            posted[key] = str(max(remaining, Decimal("0")))

        credit = Decimal("0")
        unnamed_dates: set[str] = set()
        for entry in entries:
            work_date = str(entry.get("work_date") or "").strip()
            resource_id = str(entry.get("resource_id") or "").strip()
            if not work_date:
                continue
            if not resource_id:
                unnamed_dates.add(work_date)
                continue

            claim = (
                await self.session.execute(
                    select(LabourWorkerDay).where(
                        LabourWorkerDay.project_id == project_id,
                        LabourWorkerDay.work_date == work_date,
                        LabourWorkerDay.resource_id == resource_id,
                    )
                )
            ).scalar_one_or_none()
            if claim is None:
                self.session.add(
                    LabourWorkerDay(
                        project_id=project_id,
                        work_date=work_date,
                        resource_id=resource_id,
                        source_module="payroll",
                        source_ref=batch_id,
                        hours=self._to_decimal(entry.get("hours")),
                    )
                )
                continue
            if claim.source_module == "payroll":
                continue

            # The field document that costed this day, and what it put on the
            # line for this worker. Older postings carry no split, so their
            # share is recomputed from the claimed hours at today's rate.
            found = False
            for key, row in breakdown.items():
                if not key.startswith(f"{claim.source_ref}:") or row.get("date") != work_date:
                    continue
                workers = row.get("workers") if isinstance(row.get("workers"), dict) else {}
                share = self._to_decimal(workers.get(resource_id))
                if share > 0:
                    credit += share
                    _take(key, share)
                    row["workers"] = {**workers, resource_id: "0"}
                    found = True
            if not found:
                share = await self.compute_labour_cost(project_id, [{"resource_id": resource_id, "hours": claim.hours}])
                credit += share
                for key in [k for k in posted if k.startswith(f"{claim.source_ref}:")]:
                    _take(key, share)
            claim.source_module = "payroll"
            claim.source_ref = batch_id
            claim.hours = self._to_decimal(entry.get("hours")) or claim.hours

        for key, row in breakdown.items():
            if row.get("date") not in unnamed_dates:
                continue
            share = self._to_decimal(row.get("unnamed"))
            if share > 0:
                credit += share
                _take(key, share)
                row["unnamed"] = "0"

        await self.session.flush()
        if line is None:
            return Decimal("0")

        prior = self._to_decimal(line.actual_amount)
        credit = min(credit, prior)
        md["applied_events"] = [*applied, event_key]
        md["applied_amounts"] = posted
        md["applied_rows"] = breakdown
        await self.budget_repo.update_fields(
            line.id,
            actual_amount=str((prior - credit).quantize(Decimal("0.01"))),
            metadata_=md,
        )
        logger.info(
            "Labour actuals: project=%s payroll batch=%s superseded field estimate -%s",
            project_id,
            batch_id,
            credit,
        )
        return credit


async def _on_labour_logged(event: object) -> None:
    """Detached subscriber: roll a labour event into budget actuals.

    Opens its own session (the publisher is still inside its request
    transaction) and swallows errors so a cost-rollup failure never breaks
    the field-report / diary submission that triggered it.
    """
    data = getattr(event, "data", None) or {}
    rows = data.get("rows")
    project_id_raw = data.get("project_id")
    report_id = str(data.get("report_id") or "")
    status_value = str(data.get("status") or "")
    # The day the work was done, which is what makes one source's hours
    # comparable with another's. Absent on an older publisher, and then the
    # worker-day guard stands down rather than guessing a date.
    work_date = str(data.get("report_date") or "")
    source_module = str(data.get("source_module") or getattr(event, "source_module", "") or "")
    if not project_id_raw or not isinstance(rows, list) or not rows:
        return
    try:
        project_id = uuid.UUID(str(project_id_raw))
    except (ValueError, AttributeError, TypeError):
        return

    from app.database import async_session_factory

    try:
        async with async_session_factory() as session:
            service = LabourActualsService(session)
            await service.apply_labour_event(
                project_id=project_id,
                report_id=report_id,
                status_value=status_value,
                rows=rows,
                work_date=work_date,
                source_module=source_module,
            )
            await session.commit()
    except Exception:
        logger.exception(
            "Labour actuals rollup failed for report=%s - source submission unaffected",
            report_id,
        )


async def _on_labour_reversed(event: object) -> None:
    """Detached subscriber: take a reversed document's labour back off budget.

    Same shape as :func:`_on_labour_logged` - its own session, errors swallowed
    so a credit failure never breaks the reversal a manager has just made.
    """
    data = getattr(event, "data", None) or {}
    rows = data.get("rows")
    project_id_raw = data.get("project_id")
    report_id = str(data.get("report_id") or "")
    reverses_id = str(data.get("reverses_id") or "")
    work_date = str(data.get("report_date") or "")
    source_module = str(data.get("source_module") or "")
    if not project_id_raw or not reverses_id or not isinstance(rows, list) or not rows:
        return
    try:
        project_id = uuid.UUID(str(project_id_raw))
    except (ValueError, AttributeError, TypeError):
        return

    from app.database import async_session_factory

    try:
        async with async_session_factory() as session:
            service = LabourActualsService(session)
            await service.reverse_labour_event(
                project_id=project_id,
                report_id=report_id,
                reverses_id=reverses_id,
                rows=rows,
                work_date=work_date,
                source_module=source_module,
            )
            await session.commit()
    except Exception:
        logger.exception(
            "Labour actuals credit failed for reversal=%s - the reversal itself is unaffected",
            report_id,
        )


# Register the subscribers at import time. The module loader imports
# ``costmodel.events`` (absent) AND ``costmodel.service`` indirectly via the
# router, so binding here keeps the wiring inside an allowed file. Guard
# against double-registration on repeated imports (test reload, etc.).
if _on_labour_logged not in event_bus._handlers.get("fieldreports.labour.logged", []):
    event_bus.subscribe_once("fieldreports.labour.logged", _on_labour_logged)
if _on_labour_reversed not in event_bus._handlers.get("fieldreports.labour.reversed", []):
    event_bus.subscribe_once("fieldreports.labour.reversed", _on_labour_reversed)


# ── Cost-overrun alerts (Gap D - actual breaches planned + threshold) ─────────


class CostOverrunAlertService:
    """Decide whether a budget line's actual cost has breached its alert
    threshold, and (when it has) notify the project owner at most once per
    cooldown window.

    This is the home for Gap D's alerting logic. It lives in the cost-model
    module (which owns ``BudgetLine`` and the events) and reaches across to the
    notifications module's :class:`NotificationService` to deliver the in-app
    notification - mirroring how :class:`LabourActualsService` reaches into
    resources. The subscriber below opens its own session and calls
    :meth:`check_and_alert`, swallowing any failure so a notification problem
    never breaks the foreground cost update.
    """

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.budget_repo = BudgetLineRepository(session)

    async def _resolve_owner_id(self, project_id: uuid.UUID) -> uuid.UUID | None:
        """Return the project owner's user id, or ``None`` when unavailable."""
        try:
            from app.modules.projects.repository import ProjectRepository

            project = await ProjectRepository(self.session).get_by_id(project_id)
        except Exception:
            return None
        if project is None:
            return None
        return getattr(project, "owner_id", None)

    @staticmethod
    def _cooldown_active(alerted_at: datetime | None, *, now: datetime) -> bool:
        """True when an alert was sent within the cooldown window."""
        if alerted_at is None:
            return False
        # Older rows may carry a naive datetime; treat it as UTC so the
        # comparison never raises on an aware/naive mismatch.
        if alerted_at.tzinfo is None:
            alerted_at = alerted_at.replace(tzinfo=UTC)
        return (now - alerted_at) < _OVERRUN_COOLDOWN

    async def check_and_alert(self, line_id: uuid.UUID, *, now: datetime | None = None) -> bool:
        """Evaluate one budget line and notify the project owner on a breach.

        Returns ``True`` when a notification was sent (and the cooldown stamp
        written), ``False`` otherwise (no threshold, not breached, cooldown
        active, no owner, or line missing). The caller is responsible for
        committing the session.
        """
        now = now or datetime.now(UTC)
        line = await self.budget_repo.get_by_id(line_id)
        if line is None:
            return False

        threshold = getattr(line, "overrun_alert_threshold_pct", "0") or "0"
        if not is_budget_line_overrun(line.planned_amount, line.actual_amount, threshold):
            return False

        if self._cooldown_active(getattr(line, "overrun_alerted_at", None), now=now):
            return False

        # Snapshot everything BEFORE update_fields() expires the ORM row (a
        # later attribute read would re-issue a sync SELECT -> MissingGreenlet).
        project_id = line.project_id
        category = line.category or ""
        currency = line.currency or ""
        planned = str(line.planned_amount)
        actual = str(line.actual_amount)
        # Threshold rendered for the message (strip a trailing ".0").
        try:
            threshold_pct = format(Decimal(str(threshold)).normalize(), "f")
        except (InvalidOperation, ValueError, TypeError):
            threshold_pct = str(threshold)

        owner_id = await self._resolve_owner_id(project_id)
        if owner_id is None:
            # No recipient - do NOT stamp the cooldown so a later owner
            # assignment still gets the first alert.
            return False

        # Deliver the in-app notification (cross-module call, same pattern as
        # the wave-5 subscribers).
        from app.modules.notifications.service import NotificationService

        notif = NotificationService(self.session)
        await notif.create(
            user_id=owner_id,
            notification_type="cost_overrun_alert",
            title_key="notifications.costmodel.overrun_alert.title",
            body_key="notifications.costmodel.overrun_alert.body",
            body_context={
                "category": category or "uncategorised",
                "threshold_pct": threshold_pct,
                "planned": planned,
                "actual": actual,
                "currency": currency,
            },
            entity_type="budget_line",
            entity_id=str(line_id),
            action_url="/5d",
        )

        # Stamp the cooldown anchor so a second event inside 24h is a no-op.
        await self.budget_repo.update_fields(line_id, overrun_alerted_at=now)
        logger.info(
            "Cost-overrun alert sent: project=%s line=%s category=%s actual=%s planned=%s @+%s%%",
            project_id,
            line_id,
            category,
            actual,
            planned,
            threshold_pct,
        )
        return True


def _extract_line_id(event: object) -> uuid.UUID | None:
    """Pull a ``budget_line_id`` / ``line_id`` out of an event payload."""
    data = getattr(event, "data", None) or {}
    raw = data.get("budget_line_id") or data.get("line_id")
    if not raw:
        return None
    try:
        return uuid.UUID(str(raw))
    except (ValueError, AttributeError, TypeError):
        return None


async def _on_budget_line_changed(event: object) -> None:
    """Detached subscriber: alert the project owner when a budget line overruns.

    Bound to both ``costmodel.budget_line.updated`` (manual edits + threshold
    arming) and ``costmodel.budget_line.actual_posted`` (Gap B / labour
    postings, which increment ``actual_amount`` without emitting ``updated``).
    Opens its own session because the publisher is still inside its own request
    transaction, and swallows every exception so an alerting failure never
    breaks the upstream cost update.
    """
    line_id = _extract_line_id(event)
    if line_id is None:
        return

    from app.database import async_session_factory

    try:
        async with async_session_factory() as session:
            service = CostOverrunAlertService(session)
            await service.check_and_alert(line_id)
            await session.commit()
    except Exception:
        logger.debug("Cost-overrun alert check failed for line=%s", line_id, exc_info=True)


# Bind the overrun subscriber at import time (same rationale as the labour
# subscriber above). Guard against double-registration on repeated imports.
for _overrun_event in ("costmodel.budget_line.updated", "costmodel.budget_line.actual_posted"):
    if _on_budget_line_changed not in event_bus._handlers.get(_overrun_event, []):
        event_bus.subscribe_once(_overrun_event, _on_budget_line_changed)
