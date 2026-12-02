# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Project locations request/response schemas."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.decimal_types import Decimal12_2

KIND_PATTERN = r"^(site|building|level|zone|room|grid_area)$"


def _check_polygon(value: list[list[float]] | None) -> list[list[float]] | None:
    if value is None:
        return None
    if len(value) > 500:
        raise ValueError("polygon has more than 500 points")
    out: list[list[float]] = []
    for point in value:
        if len(point) != 2:
            raise ValueError("each polygon point is [x, y]")
        out.append([float(point[0]), float(point[1])])
    return out


class LocationCreate(BaseModel):
    """Create one location node."""

    model_config = ConfigDict(str_strip_whitespace=True)

    project_id: UUID
    parent_id: UUID | None = None
    kind: str = Field(default="zone", pattern=KIND_PATTERN)
    code: str = Field(..., min_length=1, max_length=64)
    name: str = Field(..., min_length=1, max_length=255)
    description: str = Field(default="", max_length=5000)
    sort_order: int = 0
    sheet_document_id: str | None = Field(default=None, max_length=36)
    sheet_page: int | None = Field(default=None, ge=1)
    polygon: list[list[float]] | None = None
    bim_storey: str | None = Field(default=None, max_length=255)
    bim_group_id: UUID | None = None
    bim_element_ids: list[str] = Field(default_factory=list, max_length=20000)
    area_sqm: Decimal12_2 | None = Field(default=None, ge=0)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("polygon")
    @classmethod
    def _polygon(cls, v: list[list[float]] | None) -> list[list[float]] | None:
        return _check_polygon(v)


class LocationUpdate(BaseModel):
    """Partial update of a location node."""

    model_config = ConfigDict(str_strip_whitespace=True)

    parent_id: UUID | None = None
    kind: str | None = Field(default=None, pattern=KIND_PATTERN)
    code: str | None = Field(default=None, min_length=1, max_length=64)
    name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=5000)
    sort_order: int | None = None
    sheet_document_id: str | None = Field(default=None, max_length=36)
    sheet_page: int | None = Field(default=None, ge=1)
    polygon: list[list[float]] | None = None
    bim_storey: str | None = Field(default=None, max_length=255)
    bim_group_id: UUID | None = None
    bim_element_ids: list[str] | None = Field(default=None, max_length=20000)
    area_sqm: Decimal12_2 | None = Field(default=None, ge=0)
    metadata: dict[str, Any] | None = None

    @field_validator("polygon")
    @classmethod
    def _polygon(cls, v: list[list[float]] | None) -> list[list[float]] | None:
        return _check_polygon(v)


class LocationResponse(BaseModel):
    """One location node as returned by the API."""

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: UUID
    project_id: UUID
    parent_id: UUID | None = None
    kind: str
    code: str
    name: str
    description: str = ""
    sort_order: int = 0
    sheet_document_id: str | None = None
    sheet_page: int | None = None
    polygon: list[list[float]] | None = None
    bim_storey: str | None = None
    bim_group_id: UUID | None = None
    bim_element_ids: list[str] = Field(default_factory=list)
    takt_location_id: UUID | None = None
    area_sqm: Decimal | None = None
    metadata: dict[str, Any] = Field(default_factory=dict, validation_alias="metadata_")
    path: str = ""
    created_at: datetime
    updated_at: datetime


class ImportStoreysRequest(BaseModel):
    """Create one level per distinct storey of a model."""

    project_id: UUID
    model_id: UUID
    parent_id: UUID | None = None


class ImportTaktRequest(BaseModel):
    """Create one zone per location of a takt schedule, linked back to it."""

    project_id: UUID
    takt_schedule_id: UUID
    parent_id: UUID | None = None


class ImportResult(BaseModel):
    """What an import created and what it found already there."""

    created: list[LocationResponse] = Field(default_factory=list)
    existing: int = 0


class LocationSettingsResponse(BaseModel):
    """Per-project location policy."""

    model_config = ConfigDict(from_attributes=True)

    project_id: UUID
    preset: str = "iso19650"
    require_progress_evidence: bool = False
    auto_writeback: bool = False


class LocationSettingsUpdate(BaseModel):
    """Change the per-project location policy."""

    preset: str | None = Field(default=None, max_length=32)
    require_progress_evidence: bool | None = None
    auto_writeback: bool | None = None


class PresetResponse(BaseModel):
    """A location coding preset."""

    code: str
    label: str
    basis: str = ""
    status: str = ""
    require_progress_evidence: bool = False


class ResolveRequest(BaseModel):
    """Find a location by id, code, name or storey."""

    project_id: UUID
    location_id: UUID | None = None
    code: str | None = None
    text: str | None = None
    storey: str | None = None


class LocationReference(BaseModel):
    """Records of one kind that point at a location."""

    target_kind: str
    count: int


class LocationAtPoint(BaseModel):
    """The deepest location under a point on a sheet, plus every location that contains it."""

    location: LocationResponse | None = None
    matches: list[LocationResponse] = Field(default_factory=list)
