# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Document tables request and response schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class TableColumn(BaseModel):
    key: str
    header: str
    kind: str = "text"
    decimal_mark: str | None = None


class TableRow(BaseModel):
    id: str = ""
    cells: list[str] = Field(default_factory=list)


class ExtractedTable(BaseModel):
    index: int
    page: int | None = None
    sheet: str | None = None
    title: str = ""
    columns: list[TableColumn] = Field(default_factory=list)
    rows: list[TableRow] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class ExtractRequest(BaseModel):
    """Body for ``POST /documents/{id}/extract/``."""

    model_config = ConfigDict(extra="forbid")

    decimal_mark: str | None = Field(default=None, pattern=r"^[.,]$")


class BimScheduleRequest(BaseModel):
    """Body for ``POST /bim-schedules/``: element quantities of one model, one table per category."""

    model_config = ConfigDict(extra="forbid")

    project_id: UUID
    model_id: UUID
    categories: list[str] | None = Field(default=None, max_length=200)


class TableSetResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    project_id: UUID
    source_kind: str
    source_id: str
    source_name: str
    source_format: str
    source_version: int | None = None
    status: str
    decimal_hint: str | None = None
    tables: list[ExtractedTable] = Field(default_factory=list)
    selected: list[int] = Field(default_factory=list)
    current_tables: list[ExtractedTable] = Field(default_factory=list)
    info: dict[str, Any] = Field(default_factory=dict)
    schedule_document_id: UUID | None = None
    schedule_version: int = 0
    created_at: datetime
    updated_at: datetime


class TableSetSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    source_kind: str
    source_id: str
    source_name: str
    source_format: str
    source_version: int | None = None
    status: str
    table_count: int = 0
    schedule_document_id: UUID | None = None
    schedule_version: int = 0
    created_at: datetime


class ExportRequest(BaseModel):
    """Body for ``POST /sets/{id}/export/``: which tables go into the schedule workbook."""

    model_config = ConfigDict(extra="forbid")

    table_indices: list[int] = Field(..., min_length=1, max_length=200)


class ExportResponse(BaseModel):
    set: TableSetResponse
    schedule_document_id: UUID
    schedule_version: int
    file_name: str


class TableDiff(BaseModel):
    index: int
    title: str = ""
    columns_added: list[str] = Field(default_factory=list)
    columns_removed: list[str] = Field(default_factory=list)
    rows_added: list[dict[str, Any]] = Field(default_factory=list)
    rows_removed: list[dict[str, Any]] = Field(default_factory=list)
    rows_changed: list[dict[str, Any]] = Field(default_factory=list)
    unchanged: int = 0
    matched_by: str = "row_id"
    warnings: list[str] = Field(default_factory=list)


class DiffResponse(BaseModel):
    set_id: UUID
    base_version: int
    tables: list[TableDiff]
    totals: dict[str, int]
    empty: bool
    validation: dict[str, Any] = Field(default_factory=dict)


class VersionResponse(BaseModel):
    set: TableSetResponse
    schedule_document_id: UUID
    schedule_version: int
    totals: dict[str, int]


class MappingTemplateCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    project_id: UUID
    name: str = Field(..., min_length=1, max_length=255)
    target: str = Field(..., pattern=r"^(boq|requirements|procurement)$")
    column_map: dict[str, str] = Field(default_factory=dict)


class MappingTemplateResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    project_id: UUID
    name: str
    target: str
    column_map: dict[str, str]
    created_at: datetime


class PushRequest(BaseModel):
    """Body for ``POST /sets/{id}/push/``: rows of one table into a BOQ or a requirement set."""

    model_config = ConfigDict(extra="forbid")

    table_index: int
    target: str = Field(..., pattern=r"^(boq|requirements|procurement)$")
    # Procurement makes a new draft requisition and needs no target.
    target_id: UUID | None = None
    column_map: dict[str, str] = Field(default_factory=dict)
    template_id: UUID | None = None
    save_template_as: str | None = Field(default=None, max_length=255)
    row_ids: list[str] | None = None


class PushResponse(BaseModel):
    target: str
    target_id: UUID | None
    created: int
    skipped: list[dict[str, Any]] = Field(default_factory=list)
    template_id: UUID | None = None


class MappingTemplateListResponse(BaseModel):
    items: list[MappingTemplateResponse]
    total: int
    offset: int = 0
    limit: int = 500


class TableSetListResponse(BaseModel):
    items: list[TableSetSummary]
    total: int
    offset: int = 0
    limit: int = 500
