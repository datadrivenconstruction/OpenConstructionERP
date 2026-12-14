# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Request and response models of the agent rules API."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.modules.agent_rules.models import AgentRule, AgentRuleRun, AgentRuleVersion


class RuleCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: uuid.UUID
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=2000)
    template_key: str | None = Field(default=None, max_length=48)
    definition: dict[str, Any] | None = None


class RuleUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    definition: dict[str, Any] | None = None
    note: str = Field(default="", max_length=255)


class EnableBody(BaseModel):
    enabled: bool


class RunBody(BaseModel):
    dry_run: bool = False
    window_days: int | None = Field(default=None, ge=1, le=365)


class RuleOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    name: str
    description: str
    template_key: str | None
    enabled: bool
    version: int
    definition: dict[str, Any]
    trigger_type: str
    trigger_event: str | None
    next_run_at: datetime | None
    last_run_at: datetime | None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def of(cls, r: AgentRule) -> RuleOut:
        return cls.model_validate(r, from_attributes=True)


class VersionOut(BaseModel):
    version: int
    name: str
    definition: dict[str, Any]
    note: str
    saved_by: uuid.UUID
    created_at: datetime

    @classmethod
    def of(cls, v: AgentRuleVersion) -> VersionOut:
        return cls.model_validate(v, from_attributes=True)


class RunOut(BaseModel):
    id: uuid.UUID
    rule_id: uuid.UUID
    version: int
    mode: str
    trigger: str
    status: str
    window_days: int | None
    scanned: int
    matched: int
    proposed: int
    skipped: int
    results: list[dict[str, Any]]
    error: dict[str, Any] | None
    created_at: datetime
    finished_at: datetime | None
    actions: list[dict[str, Any]] = Field(default_factory=list)

    @classmethod
    def of(cls, r: AgentRuleRun, *, brief: bool = False, actions: list[Any] | None = None) -> RunOut:
        out = cls.model_validate(r, from_attributes=True)
        if brief:
            out.results = []
        if actions:
            out.actions = [
                {
                    "id": str(a.id),
                    "status": a.status,
                    "title": a.title,
                    "summary": a.summary,
                    "action_type": a.action_type,
                    "target_entity_id": a.target_entity_id,
                }
                for a in actions
            ]
        return out


class AgentRulesListResponse(BaseModel):
    items: list[RuleOut]
    total: int
    offset: int = 0
    limit: int = 50


class AgentRuleRunsListResponse(BaseModel):
    items: list[RunOut]
    total: int
    offset: int = 0
    limit: int = 50


class AgentRuleVersionsListResponse(BaseModel):
    items: list[VersionOut]
    total: int
    offset: int = 0
    limit: int = 50
