# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Dataflow response schemas."""

import uuid
from datetime import datetime

from pydantic import BaseModel, Field


class ObjectCount(BaseModel):
    """Row count of one object type inside a project."""

    object: str
    count: int = Field(ge=0)


class ModuleCounts(BaseModel):
    """Counters contributed by one module."""

    module: str
    installed: bool
    objects: list[ObjectCount] = Field(default_factory=list)
    reason: str | None = None


class ProjectCounts(BaseModel):
    """Counts per module for one project."""

    project_id: uuid.UUID
    generated_at: datetime
    modules: list[ModuleCounts]


class Live(BaseModel):
    """Live numbers of one path or entity for the active project."""

    count: int | None = None
    value: str | None = Field(default=None, description="Sum or latest value, decimal string")
    latest_at: str | None = None
    state: str = Field(default="ok", description="ok|stale|broken|no_access|not_installed|unknown|hidden")
    stale_count: int | None = None
    active: bool = Field(default=False, description="Records changed in the last 7 days")
    reason: str | None = None
    need: str | None = Field(
        default=None,
        description="met|missing|not_yet_due|not_applicable|unknown (could not be checked); null without a rule",
    )
    missing_count: int | None = Field(default=None, description="Records that need this path now and lack it")


class EntityOut(BaseModel):
    id: str
    model: str
    label: str
    route: str
    measure: str
    live: Live


class PathOut(BaseModel):
    id: str
    direction: str
    module: str
    entity: str
    via: str
    label: str
    measure: str
    measure_field: str | None = None
    route: str
    importance: str
    breaks: str
    edge: str = Field(default="", description="i18n key of the short label drawn on the link")
    live: Live


class ParamOut(BaseModel):
    field: str
    label: str
    drives: list[str]
    drives_paths: list[str] = Field(default_factory=list)


class StaleOut(BaseModel):
    source: str
    copy_field: str
    label: str
    path_id: str | None = None
    count: int | None = None


class EdgeOut(BaseModel):
    source: str
    target: str
    kind: str
    details: list[str] = Field(default_factory=list)
    importance: str = "supporting"
    label: str = ""
    count: int | None = None
    active: bool = False
    state: str = "ok"


class ModulePaths(BaseModel):
    """Everything the drawer draws for one module."""

    module: str
    declared: bool
    installed: bool
    why: str = ""
    roles: list[str] = Field(default_factory=list)
    phase: str = "platform"
    project_id: uuid.UUID | None = None
    currency: str = ""
    entities: list[EntityOut] = Field(default_factory=list)
    paths: list[PathOut] = Field(default_factory=list)
    parameters: list[ParamOut] = Field(default_factory=list)
    stale: list[StaleOut] = Field(default_factory=list)
    technical: list[EdgeOut] = Field(default_factory=list)
    neighbours: list[str] = Field(default_factory=list)
    generated_at: datetime


class MapModule(BaseModel):
    name: str
    display_name: str
    category: str
    phase: str = "platform"
    declared: bool
    installed: bool
    why: str = ""
    roles: list[str] = Field(default_factory=list)
    count: int | None = Field(
        default=None, description="Records of the declared entities in the project; null when one could not be read"
    )
    counts: dict[str, int] = Field(default_factory=dict)
    state: str = Field(default="ok", description="ok|unknown (a number of this module could not be read)")


class HealthItem(BaseModel):
    module: str
    path_id: str
    source: str
    label: str
    importance: str
    breaks: str
    missing: str = Field(default="", description="i18n key of the plain sentence for this gap")
    missing_count: int | None = Field(default=None, description="Records that need this path now and lack it")
    upstream: str = Field(default="", description="Module the data comes from")
    downstream: str = Field(default="", description="Module that has to act; the Fix link opens it")


class UncheckedItem(BaseModel):
    """A critical path nobody could read this time: no gap, and no all-clear either."""

    path_id: str
    upstream: str
    downstream: str


class PlatformMap(BaseModel):
    """All visible modules and their data flows, with live counts on declared edges."""

    project_id: uuid.UUID | None = None
    currency: str = ""
    modules: list[MapModule]
    edges: list[EdgeOut]
    health: list[HealthItem] = Field(default_factory=list)
    unchecked: list[UncheckedItem] = Field(default_factory=list, description="Critical paths that could not be read")
    phases: list[str] = Field(default_factory=list, description="Phase ids in project order, the map's columns")
    generated_at: datetime


class PartyOut(BaseModel):
    id: str
    kind: str
    name: str
    initials: str
    zone: str
    roles: list[str]
    modules: list[str]
    placeholder: bool = False
    primary_role: str = ""
    touches: dict[str, int] = Field(default_factory=dict, description="Records per module that name this party")
    org: str | None = Field(default=None, description="Party id of the organisation a person works for")


class ProjectParties(BaseModel):
    project_id: uuid.UUID
    parties: list[PartyOut]


class DutyOut(BaseModel):
    role: str
    label: str


class ExternalOut(BaseModel):
    kind: str
    label: str
    role: str = ""


class RuleOut(BaseModel):
    rule_id: str
    name: str
    severity: str = ""


class TraceStepOut(BaseModel):
    module: str
    label: str
    via: str = ""


class TraceOut(BaseModel):
    id: str
    label: str
    summary: str
    steps: list[TraceStepOut]
    at: list[int] = Field(default_factory=list, description="Step indexes that sit in the focused module")


class ModuleFocus(BaseModel):
    """The right panel of the data paths window for one module."""

    module: str
    declared: bool
    why: str = ""
    roles: list[str] = Field(default_factory=list)
    duties: list[DutyOut] = Field(default_factory=list)
    external: list[ExternalOut] = Field(default_factory=list)
    rules: list[RuleOut] = Field(default_factory=list)
    traces: list[TraceOut] = Field(default_factory=list)


class ChipOut(BaseModel):
    id: str
    label: str
    count: int = Field(ge=0)
    tone: str = "neutral"


class ModuleChips(BaseModel):
    module: str
    chips: list[ChipOut] = Field(default_factory=list)
    generated_at: datetime


class ChangeOut(BaseModel):
    module: str
    entity: str
    entity_id: str | None = None
    action: str
    at: str | None = None
    user: str = ""


class ModuleChanges(BaseModel):
    module: str
    days: int
    changes: list[ChangeOut] = Field(default_factory=list)


class TraceList(BaseModel):
    traces: list[TraceOut]


class CoverageOut(BaseModel):
    declared: int = Field(ge=0)
    derived: int = Field(ge=0)
    none: int = Field(ge=0)
    modules: dict[str, str]
