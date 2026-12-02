# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Opening request API schemas."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_serializer

from app.core.decimal_types import Decimal10_1, Decimal12_3

OpeningStatus = Literal[
    "draft",
    "submitted",
    "under_review",
    "approved",
    "approved_with_changes",
    "rejected",
    "built",
    "verified",
    "withdrawn",
    "resolved",
]
OpeningShape = Literal["rect", "round"]
PenetratingSystem = Literal["duct", "pipe", "cable_tray", "conduit", "busbar", "sprinkler", "drainage", "gas", "other"]
SourceKind = Literal["manual", "clash", "bcf", "markup"]

_DIM = Field(default=None, ge=0, le=100000)


class _OpeningFields(BaseModel):
    """Fields a person may set on create and update."""

    title: str | None = Field(default=None, max_length=500)
    description: str | None = Field(default=None, max_length=20000)
    requesting_discipline: str | None = Field(default=None, max_length=64)
    host_discipline: str | None = Field(default=None, max_length=64)
    host_model_id: str | None = Field(default=None, max_length=36)
    host_element_id: str | None = Field(default=None, max_length=36)
    host_stable_id: str | None = Field(default=None, max_length=255)
    host_element_name: str | None = Field(default=None, max_length=500)
    host_element_type: str | None = Field(default=None, max_length=100)
    host_thickness_mm: Decimal10_1 | None = _DIM
    host_fire_rating: str | None = Field(default=None, max_length=60)
    penetrating_model_id: str | None = Field(default=None, max_length=36)
    penetrating_stable_id: str | None = Field(default=None, max_length=255)
    penetrating_element_name: str | None = Field(default=None, max_length=500)
    penetrating_system: PenetratingSystem | None = None
    shape: OpeningShape | None = None
    width_mm: Decimal10_1 | None = _DIM
    height_mm: Decimal10_1 | None = _DIM
    diameter_mm: Decimal10_1 | None = _DIM
    clearance_mm: Decimal10_1 | None = _DIM
    fire_rating_required: str | None = Field(default=None, max_length=60)
    seal_system: str | None = Field(default=None, max_length=200)
    sleeve_required: bool | None = None
    firestop_required: bool | None = None
    level: str | None = Field(default=None, max_length=255)
    elevation_m: Decimal12_3 | None = Field(default=None, ge=-10000, le=10000)
    x: float | None = None
    y: float | None = None
    z: float | None = None
    document_id: str | None = Field(default=None, max_length=36)
    page: int | None = Field(default=None, ge=1, le=100000)
    sheet_x: float | None = Field(default=None, ge=0, le=1)
    sheet_y: float | None = Field(default=None, ge=0, le=1)
    reviewer_id: str | None = Field(default=None, max_length=36)
    due_date: date | None = None


class OpeningCreate(_OpeningFields):
    """Create a request by hand."""

    project_id: uuid.UUID
    title: str = Field(..., min_length=1, max_length=500)
    metadata: dict[str, Any] = Field(default_factory=dict)


class OpeningUpdate(_OpeningFields):
    """Edit a draft or a rejected request; ``note`` is written into the revision history."""

    note: str | None = Field(default=None, max_length=2000)


class OpeningFromClash(BaseModel):
    """Create from one clash result; ``host_side`` overrides which element is the host."""

    result_id: uuid.UUID
    host_side: Literal["a", "b"] | None = None
    title: str | None = Field(default=None, max_length=500)
    penetrating_system: PenetratingSystem | None = None
    due_date: date | None = None
    reviewer_id: str | None = Field(default=None, max_length=36)


class OpeningFromBcf(BaseModel):
    """Create from a stored BCF topic."""

    topic_id: uuid.UUID
    penetrating_system: PenetratingSystem | None = None
    due_date: date | None = None


class OpeningFromMarkup(BaseModel):
    """Create from a sheet markup; the markup's page position becomes the sheet pin."""

    markup_id: uuid.UUID
    penetrating_system: PenetratingSystem | None = None
    due_date: date | None = None


class OpeningTransition(BaseModel):
    """Move a request along its workflow."""

    to_status: OpeningStatus
    note: str | None = Field(default=None, max_length=5000)


class OpeningHandoff(BaseModel):
    """Hand a built opening to site verification as an inspection or a punch item."""

    target: Literal["inspection", "punch"] = "inspection"


class OpeningSettingsUpdate(BaseModel):
    """Per-project numbering and the editable preset."""

    number_prefix: str | None = Field(
        default=None, min_length=1, max_length=16, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*$"
    )
    preset: str | None = Field(default=None, max_length=16)
    fire_rating_classes: list[dict[str, str]] | None = None
    seal_systems: list[dict[str, str]] | None = None
    review_days: int | None = Field(default=None, ge=1, le=365)
    reset_overrides: bool = False


class OpeningResponse(BaseModel):
    """One request as the API returns it."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    project_id: uuid.UUID
    number: str
    title: str
    description: str
    status: str
    requesting_discipline: str
    host_discipline: str
    host_model_id: str | None = None
    host_element_id: str | None = None
    host_stable_id: str | None = None
    host_element_name: str | None = None
    host_element_type: str | None = None
    host_thickness_mm: Decimal | None = None
    host_fire_rating: str | None = None
    penetrating_model_id: str | None = None
    penetrating_stable_id: str | None = None
    penetrating_element_name: str | None = None
    penetrating_system: str
    shape: str
    width_mm: Decimal | None = None
    height_mm: Decimal | None = None
    diameter_mm: Decimal | None = None
    clearance_mm: Decimal | None = None
    fire_rating_required: str | None = None
    seal_system: str | None = None
    sleeve_required: bool
    firestop_required: bool
    level: str | None = None
    elevation_m: Decimal | None = None
    x: float | None = None
    y: float | None = None
    z: float | None = None
    document_id: str | None = None
    page: int | None = None
    sheet_x: float | None = None
    sheet_y: float | None = None
    source_kind: str
    source_id: str | None = None
    clash_result_id: str | None = None
    clash_issue_id: str | None = None
    clash_resolved_run_id: str | None = None
    clash_resolved_at: datetime | None = None
    reviewer_id: str | None = None
    due_date: date | None = None
    submitted_at: datetime | None = None
    decided_at: datetime | None = None
    decided_by: str | None = None
    decision_note: str | None = None
    built_at: datetime | None = None
    verified_at: datetime | None = None
    verified_by: str | None = None
    inspection_id: str | None = None
    punch_item_id: str | None = None
    revision: int
    history: list[dict[str, Any]] = Field(default_factory=list)
    created_by: str | None = None
    created_at: datetime
    updated_at: datetime
    allowed_transitions: list[str] = Field(default_factory=list)
    validation_warnings: list[dict[str, Any]] = Field(default_factory=list)

    @field_serializer(
        "host_thickness_mm", "width_mm", "height_mm", "diameter_mm", "clearance_mm", "elevation_m", when_used="json"
    )
    def _dec(self, value: Decimal | None) -> str | None:
        return None if value is None else format(value.normalize(), "f")


class OpeningListResponse(BaseModel):
    items: list[OpeningResponse]
    total: int
    offset: int
    limit: int


class OpeningSettingsResponse(BaseModel):
    project_id: uuid.UUID
    number_prefix: str
    preset: str | None
    review_days: int
    effective: dict[str, Any]
    presets: list[dict[str, str]]


class OpeningStats(BaseModel):
    """Register KPIs for one project."""

    total: int
    open: int
    awaiting_decision: int
    overdue: int
    approved: int
    rejected: int
    built: int
    verified: int
    avg_approval_days: float | None
    by_status: dict[str, int]
    by_level: dict[str, int]
