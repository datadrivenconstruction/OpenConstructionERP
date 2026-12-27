# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Request bodies of the requirement specification API."""

from __future__ import annotations

import uuid
from typing import Any

from pydantic import BaseModel, Field


class ProfileCreate(BaseModel):
    code: str = Field(min_length=1, max_length=40)
    name: str = Field(default="", max_length=255)
    source_kind: str = "document"
    element_scheme: str = "any"
    mapping: dict[str, Any] = Field(default_factory=dict)


class ProfileActive(BaseModel):
    is_active: bool


class SourceIngest(BaseModel):
    profile_code: str = Field(min_length=1, max_length=40)
    source_ref: str = Field(min_length=1, max_length=500)
    source_hash: str = Field(min_length=1, max_length=64)
    rows: list[dict[str, Any]] = Field(default_factory=list, max_length=5000)
    requirement_set_id: uuid.UUID | None = None
    # Replaces the profile's column map for this read: {requirement field: source column}.
    columns: dict[str, str] | None = None
    dry_run: bool = False


class BoqSource(BaseModel):
    boq_id: uuid.UUID


class ImpactQuery(BaseModel):
    requirement_ids: list[uuid.UUID] = Field(min_length=1, max_length=200)


class SourceCheck(BaseModel):
    profile_code: str = Field(min_length=1, max_length=40)
    source_ref: str = Field(min_length=1, max_length=500)
    source_hash: str = Field(min_length=1, max_length=64)


class ArticleCreate(BaseModel):
    code: str = Field(min_length=1, max_length=60)
    title: str = Field(default="", max_length=255)
    description: str = ""
    article_kind: str = "component"
    attributes: dict[str, Any] = Field(default_factory=dict)


class ArticlePatch(BaseModel):
    title: str | None = Field(default=None, max_length=255)
    description: str | None = None
    article_kind: str | None = None
    attributes: dict[str, Any] | None = None


class TargetCreate(BaseModel):
    requirement_id: uuid.UUID
    selector_kind: str = "any"
    selector_ref: str = Field(default="", max_length=255)
    link_source: str = "manual"
    confidence: float | None = Field(default=None, ge=0, le=1)


class BoqItemLink(BaseModel):
    """Link one requirement of an article to one BOQ item of the same project."""

    requirement_id: uuid.UUID
    position_id: uuid.UUID


class ReleaseCreate(BaseModel):
    note: str = ""


class ElementQuery(BaseModel):
    """An element as its project knows it: a design-tools element key, or the class and GUID of an IFC element."""

    element_key: str | None = Field(default=None, max_length=255)
    ifc_class: str | None = Field(default=None, max_length=100)
    ifc_guid: str | None = Field(default=None, max_length=64)


class VerificationCreate(BaseModel):
    requirement_id: uuid.UUID
    method: str
    outcome: str
    actual_value: str = ""
    evidence_ref: str = ""
    note: str = ""


class ResolutionAction(BaseModel):
    """How a person settles a requirement: confirm targets, set it aside as not applicable, or reopen it."""

    action: str
    target_ids: list[uuid.UUID] = Field(default_factory=list, max_length=200)
    note: str = Field(default="", max_length=500)


class ReleaseCheck(BaseModel):
    actuals: dict[str, Any] = Field(default_factory=dict)
