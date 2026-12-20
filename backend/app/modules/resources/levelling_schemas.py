# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Pydantic schemas of the finite-capacity levelling API."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator


class LevellingRequest(BaseModel):
    """What to level: bookings that start in ``[start, end)``, optionally one project."""

    start: date
    end: date
    project_id: uuid.UUID | None = None
    max_delay_days: int = Field(default=90, ge=1, le=365)
    # Projects in the order they get a contested resource; first keeps its dates.
    project_priority: list[uuid.UUID] = Field(default_factory=list, max_length=200)

    @model_validator(mode="after")
    def _window(self) -> LevellingRequest:
        if len(set(self.project_priority)) != len(self.project_priority):
            raise ValueError("project_priority lists a project twice")
        if self.end <= self.start:
            raise ValueError("end must be after start")
        if (self.end - self.start).days > 731:
            raise ValueError("window is limited to two years")
        return self


class LevellingScenarioCreate(LevellingRequest):
    name: str = Field(min_length=1, max_length=255)


class LevellingMove(BaseModel):
    task_id: str
    kind: str
    label: str
    project_id: str | None = None
    project_name: str | None = None
    assignment_ids: list[str] = Field(default_factory=list)
    old_start: str
    old_end: str
    new_start: str
    new_end: str
    delay_days: int
    reason: str | None = None


class LevellingUnresolved(BaseModel):
    task_id: str
    label: str
    project_id: str | None = None
    project_name: str | None = None
    reason: str
    resource_id: str | None = None
    resource_name: str | None = None
    day: str | None = None


class LevellingLoadBucket(BaseModel):
    start: str
    before: float
    after: float
    capacity: float | None = None


class LevellingResourceLoad(BaseModel):
    resource_id: str
    name: str
    code: str
    capacity_known: bool
    overload_days_before: int
    overload_days_after: int
    peak_before: float
    peak_after: float
    buckets: list[LevellingLoadBucket]


class LevellingProject(BaseModel):
    id: str
    name: str
    rank: int | None = None


class LevellingFinding(BaseModel):
    rule_id: str
    severity: str
    message: str
    element_ref: str | None = None


class LevellingPreview(BaseModel):
    base_hash: str
    params: dict[str, Any]
    summary: dict[str, int]
    moves: list[LevellingMove]
    unresolved: list[LevellingUnresolved]
    resources: list[LevellingResourceLoad]
    affected_project_ids: list[str]
    projects: list[LevellingProject] = Field(default_factory=list)
    findings: list[LevellingFinding] = Field(default_factory=list)
    can_apply: bool = False


class LevellingScenarioSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    status: str
    params: dict[str, Any]
    base_hash: str
    created_by: str | None = None
    created_at: datetime
    applied_by: str | None = None
    applied_at: datetime | None = None
    undone_by: str | None = None
    undone_at: datetime | None = None


class LevellingScenarioListResponse(BaseModel):
    items: list[LevellingScenarioSummary]
    total: int
    offset: int = 0
    limit: int = 100


class LevellingScenarioDetail(LevellingScenarioSummary):
    stale: bool = False
    can_apply: bool = False
    preview: LevellingPreview
    changed_rows: int = 0
