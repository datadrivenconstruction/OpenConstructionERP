# OpenConstructionERP - DataDrivenConstruction (DDC)
# DDC-CWICR-OE-2026
"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠Progress tracking Pydantic schemas - request/response models."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.decimal_types import Decimal18_4

# ── Progress Entry ────────────────────────────────────────────────────────────


class ProgressEntryCreate(BaseModel):
    """Record a new percent-complete observation for a BOQ position."""

    model_config = ConfigDict(str_strip_whitespace=True)

    project_id: UUID
    boq_position_id: UUID | None = None
    period_label: str = Field(..., min_length=1, max_length=20)
    percent_complete: float = Field(..., ge=0.0, le=100.0)
    notes: str | None = Field(default=None, max_length=2000)
    # WGS84 geo pin from the field worker's device
    geo_lat: float | None = Field(default=None, ge=-90.0, le=90.0)
    geo_lon: float | None = Field(default=None, ge=-180.0, le=180.0)
    photos: list[str] = Field(default_factory=list, max_length=20)
    metadata: dict[str, Any] = Field(default_factory=dict)
    # A location makes this a zone reading (recorded through the zone path, then rolled up).
    location_id: UUID | None = None
    activity_id: UUID | None = None
    work_package: str | None = Field(default=None, max_length=64)
    quantity_done: Decimal18_4 | None = Field(default=None, ge=0)

    @field_validator("photos")
    @classmethod
    def _validate_photos(cls, v: list[str]) -> list[str]:
        """Reject photo paths that look like path-traversal attempts or are oversized.

        Progress photos stored here should be server-issued opaque paths (e.g.
        ``uploads/progress/photos/<uuid>.jpg``).  We sanitise caller-supplied
        values so that no path-traversal string can be persisted.
        """
        cleaned: list[str] = []
        for raw in v:
            if not isinstance(raw, str):
                raise ValueError("Each photo entry must be a string")
            if len(raw) > 512:
                raise ValueError(f"Photo path too long (max 512 chars): {raw[:80]!r}")
            # Reject obvious path-traversal patterns
            normalised = raw.replace("\\", "/")
            if ".." in normalised.split("/"):
                raise ValueError(f"Photo path contains path traversal component: {raw!r}")
            cleaned.append(raw)
        return cleaned

    @field_validator("percent_complete")
    @classmethod
    def _round_pct(cls, v: float) -> float:
        """Round to 3 decimal places to avoid submitting >100 due to FP drift."""
        rounded = round(v, 3)
        if rounded < 0 or rounded > 100:
            raise ValueError("percent_complete must be in [0, 100]")
        return rounded


class ProgressEntryResponse(BaseModel):
    """Single progress entry returned from the API."""

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: UUID
    project_id: UUID
    boq_position_id: UUID | None = None
    period_label: str
    percent_complete: float
    notes: str | None = None
    recorded_by: str | None = None
    recorded_at: datetime
    geo_lat: float | None = None
    geo_lon: float | None = None
    photos: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict, validation_alias="metadata_")
    created_at: datetime
    updated_at: datetime
    validation_warnings: list[dict[str, Any]] = Field(
        default_factory=list,
        description="Non-blocking findings of the write that produced this response.",
    )
    location_id: UUID | None = None
    activity_id: UUID | None = None
    work_package: str | None = None
    quantity_done: Decimal | None = None


# ── Progress Plan ─────────────────────────────────────────────────────────────


class ProgressPlanCreate(BaseModel):
    """Create or upsert a planned S-curve data point."""

    model_config = ConfigDict(str_strip_whitespace=True)

    project_id: UUID
    period_label: str = Field(..., min_length=1, max_length=20)
    planned_pct: float = Field(..., ge=0.0, le=100.0)
    notes: str | None = Field(default=None, max_length=2000)

    @field_validator("planned_pct")
    @classmethod
    def _round_pct(cls, v: float) -> float:
        rounded = round(v, 3)
        if rounded < 0 or rounded > 100:
            raise ValueError("planned_pct must be in [0, 100]")
        return rounded


class ProgressPlanResponse(BaseModel):
    """Single planned data point returned from the API."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    project_id: UUID
    period_label: str
    planned_pct: float
    notes: str | None = None
    created_at: datetime
    updated_at: datetime
    validation_warnings: list[dict[str, Any]] = Field(
        default_factory=list,
        description="Non-blocking findings of the write that produced this response.",
    )


# ── Position progress summary ─────────────────────────────────────────────────


class PositionProgressSummary(BaseModel):
    """Current progress state for a single BOQ position."""

    boq_position_id: UUID
    current_pct: float = 0.0
    """Latest recorded percent_complete for this position."""
    entries_count: int = 0
    last_recorded_at: datetime | None = None
    last_period_label: str | None = None
    """Rollup from children: if this position has children in the BOQ hierarchy,
    current_pct is the quantity-weighted average of their latest
    percent_completes (unweighted mean when children carry no quantity)."""
    is_rollup: bool = False


# ── Cumulative / per-period summary ──────────────────────────────────────────


class PeriodProgress(BaseModel):
    """Progress for a single period."""

    period_label: str
    delta_pct: float = 0.0
    """Change in completion % during this period. NEGATIVE when a correction
    lowered the reading - entries are append-only and the latest one wins, so
    a downward move is a real result, not an anomaly to floor at zero."""
    cumulative_pct: float = 0.0
    """Running total of percent_complete at end of this period."""
    entry_count: int = 0


class CumulativeProgressResponse(BaseModel):
    """Per-period breakdown and cumulative rollup for a project or position."""

    project_id: UUID
    boq_position_id: UUID | None = None
    periods: list[PeriodProgress] = Field(default_factory=list)
    current_cumulative_pct: float = 0.0


# ── S-curve ───────────────────────────────────────────────────────────────────


class SCurvePoint(BaseModel):
    """One point on the S-curve (actual vs planned)."""

    period_label: str
    actual_cumulative_pct: float = 0.0
    planned_cumulative_pct: float | None = None
    """None when no plan entry exists for this period."""


class SCurveResponse(BaseModel):
    """S-curve data: actual vs planned progress over time."""

    project_id: UUID
    points: list[SCurvePoint] = Field(default_factory=list)


# --- Recordable positions ------------------------------------------------------


class RecordablePositionItem(BaseModel):
    """One BOQ position progress can be recorded against."""

    boq_position_id: UUID
    ordinal: str | None = None
    description: str | None = None
    unit: str | None = None


# --- Quantity variance (design vs earned quantity) ---------------------------


class PositionQuantityVarianceItem(BaseModel):
    """Design-vs-earned quantity variance for one BOQ position.

    Quantities are Decimal serialised as strings (never float) to match the
    BOQ position storage convention. ``variance_percent`` is None when the
    design quantity is zero (guarded division).
    """

    boq_position_id: UUID
    ordinal: str | None = None
    description: str | None = None
    unit: str | None = None
    design_quantity: str = "0"
    earned_quantity: str = "0"
    percent_complete: str = "0"
    variance: str = "0"
    variance_percent: str | None = None
    status: str = "on_target"
    is_over_run: bool = False
    is_under_run: bool = False


class QuantityVarianceRollupResponse(BaseModel):
    """Project-level rollup of quantity variance across positions."""

    position_count: int = 0
    over_run_count: int = 0
    under_run_count: int = 0
    on_target_count: int = 0
    design_quantity_total: str = "0"
    earned_quantity_total: str = "0"
    variance_total: str = "0"
    variance_percent: str | None = None


class QuantityVarianceResponse(BaseModel):
    """Full quantity-variance report for a project: per-position rows + rollup."""

    project_id: UUID
    positions: list[PositionQuantityVarianceItem] = Field(default_factory=list)
    rollup: QuantityVarianceRollupResponse = Field(default_factory=QuantityVarianceRollupResponse)


# ── Zone progress ─────────────────────────────────────────────────────────────


class ZoneProgressMark(ProgressEntryCreate):
    """Mark progress on zones drawn over a plan, or on elements selected in the model."""

    location_ids: list[UUID] = Field(default_factory=list, max_length=500)
    element_ids: list[str] = Field(default_factory=list, max_length=20000)
    # Gallery photos (oe_documents_photo ids) used as evidence; they take the zone as location.
    photo_ids: list[UUID] = Field(default_factory=list, max_length=50)


class ZoneProgressMarkResponse(BaseModel):
    """What a zone mark recorded."""

    entries: list[ProgressEntryResponse] = Field(default_factory=list)
    rolled_up_positions: int = 0
    unmapped_elements: int = 0
    validation_warnings: list[dict[str, Any]] = Field(default_factory=list)


class ZoneSummaryRow(BaseModel):
    """Actual vs planned of one location (rolled up from its children when it has no readings)."""

    location_id: UUID
    parent_id: UUID | None = None
    code: str
    name: str
    kind: str
    actual_pct: float | None = None
    planned_pct: float | None = None
    behind_plan: bool = False
    quantity_done: Decimal18_4 | None = None
    readings: int = 0
    readings_without_evidence: int = 0
    last_recorded_at: str | None = None
    open_issues: int = 0
    inspected: bool = False
    status: str = "not_started"
    has_data: bool = False
    is_leaf: bool = True
    depth: int = 0


class ZoneSummaryResponse(BaseModel):
    """Progress of every location of the project."""

    period: str | None = None
    as_of: str | None = None
    zones: list[ZoneSummaryRow] = Field(default_factory=list)


class ElementStatus(BaseModel):
    """Status of one model element."""

    status: str
    percent: float | None = None
    location_id: str | None = None


class ZoneTimelineResponse(BaseModel):
    """Dated status series per element group, for a client-side timeline scrubber."""

    groups: list[dict[str, Any]] = Field(default_factory=list)
    elements: dict[str, int] = Field(default_factory=dict)


class WritebackResponse(BaseModel):
    """How many elements got a status and how many stale ones were cleared."""

    written: int = 0
    cleared: int = 0


class ZonePlanCreate(BaseModel):
    """Planned cumulative percent of one zone at the end of a period."""

    model_config = ConfigDict(str_strip_whitespace=True)

    project_id: UUID
    location_id: UUID
    period_label: str = Field(..., min_length=1, max_length=20)
    planned_pct: float = Field(..., ge=0.0, le=100.0)


class ZonePlanResponse(BaseModel):
    """One zone plan point."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    project_id: UUID
    location_id: UUID | None = None
    period_label: str
    planned_pct: float


class RecordablePositionListResponse(BaseModel):
    items: list[RecordablePositionItem]
    total: int
    offset: int = 0
    limit: int = 5000


class ZonePlanListResponse(BaseModel):
    items: list[ZonePlanResponse]
    total: int
    offset: int = 0
    limit: int = 500


class ProgressEntryListResponse(BaseModel):
    items: list[ProgressEntryResponse]
    total: int
    offset: int = 0
    limit: int = 500
