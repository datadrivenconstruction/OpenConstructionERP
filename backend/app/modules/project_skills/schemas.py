# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Project skills request and response schemas."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.modules.project_skills.models import SKILL_KINDS


class SkillExample(BaseModel):
    """A worked example of the rule: a value and whether it follows the rule."""

    value: str = Field(max_length=500)
    valid: bool = True
    note: str = Field(default="", max_length=500)


class SkillBase(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    kind: str = "custom"
    rule: dict[str, Any] = Field(default_factory=dict)
    instructions: str = Field(default="", max_length=20_000)
    examples: list[SkillExample] = Field(default_factory=list, max_length=50)
    tags: list[str] = Field(default_factory=list, max_length=30)
    priority: int = Field(default=50, ge=0, le=100)
    is_active: bool = True

    @field_validator("kind")
    @classmethod
    def _kind(cls, v: str) -> str:
        if v not in SKILL_KINDS:
            msg = f"kind must be one of {', '.join(SKILL_KINDS)}"
            raise ValueError(msg)
        return v


class SkillCreate(SkillBase):
    project_id: uuid.UUID
    key: str = Field(min_length=1, max_length=80, pattern=r"^[a-z0-9][a-z0-9_.-]*$")


class SkillUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    rule: dict[str, Any] | None = None
    instructions: str | None = Field(default=None, max_length=20_000)
    examples: list[SkillExample] | None = Field(default=None, max_length=50)
    tags: list[str] | None = Field(default=None, max_length=30)
    priority: int | None = Field(default=None, ge=0, le=100)
    is_active: bool | None = None
    change_note: str = Field(default="", max_length=500)


class SkillOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    project_id: uuid.UUID
    key: str
    kind: str
    title: str
    rule: dict[str, Any]
    instructions: str
    examples: list[dict[str, Any]]
    tags: list[str]
    priority: int
    is_active: bool
    version: int
    source: str
    updated_by: uuid.UUID | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


class SkillVersionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    skill_id: uuid.UUID
    version: int
    snapshot: dict[str, Any]
    changed_by: uuid.UUID | None = None
    change_note: str
    created_at: datetime | None = None


class SkillListResponse(BaseModel):
    items: list[SkillOut]
    total: int
    providers: list[str] = Field(default_factory=list)


class SeedRequest(BaseModel):
    project_id: uuid.UUID
    preset: str | None = Field(default=None, max_length=40)
    overwrite: bool = False


class SeedResponse(BaseModel):
    preset: str
    created: list[str]
    updated: list[str]
    skipped: list[str]


class TrySkillRequest(BaseModel):
    """Test a rule against a sample; ``skill`` lets the editor test unsaved changes."""

    sample: str = Field(max_length=4000)
    state: str | None = Field(default=None, max_length=20)
    skill: dict[str, Any] | None = None


class SkillVersionListResponse(BaseModel):
    items: list[SkillVersionOut]
    total: int
    offset: int = 0
    limit: int = 500
