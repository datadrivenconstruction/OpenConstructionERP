# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Schemas of the federation coordination workspace (versions, updates, clash)."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class FederationMemberPatch(BaseModel):
    """Partial update of one member row (look, order, pin). Editor only."""

    model_config = ConfigDict(str_strip_whitespace=True)

    discipline: str | None = Field(default=None, max_length=50)
    color_hint: str | None = Field(default=None, pattern=r"^#[0-9a-fA-F]{6}$")
    visible: bool | None = None
    opacity: float | None = Field(default=None, ge=0.05, le=1.0)
    z_order: int | None = None
    pin_mode: Literal["pinned", "latest"] | None = None
    cde_container_id: UUID | None = None


class FederationVersionCreate(BaseModel):
    """Save the live composition as a numbered version."""

    model_config = ConfigDict(str_strip_whitespace=True)

    label: str | None = Field(default=None, max_length=255)
    note: str | None = Field(default=None, max_length=4000)


class FederationVersionSummary(BaseModel):
    """One saved version without its composition body."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    federation_id: UUID
    version_number: int
    label: str | None = None
    note: str | None = None
    created_by: str | None = None
    created_at: datetime
    member_count: int = 0


class FederationVersionDetail(FederationVersionSummary):
    """A saved version including the frozen composition."""

    composition: dict[str, Any] = Field(default_factory=dict)


class FederationContextModel(BaseModel):
    """One loaded model as recorded on an issue or a clash run."""

    model_id: UUID
    model_name: str = ""
    model_version: str | None = None
    discipline: str = "other"
    cde_revision_id: UUID | None = None
    cde_revision_code: str | None = None


class FederationContext(BaseModel):
    """What was on screen when an issue was raised.

    Stored verbatim in the BCF topic / viewpoint metadata so the issue keeps
    pointing at the exact model versions even after the federation switched.
    """

    federation_id: UUID
    federation_name: str = ""
    federation_version: int = 0
    captured_at: datetime
    models: list[FederationContextModel] = Field(default_factory=list)


class FederationMemberUpdate(BaseModel):
    """A newer version of one member model, ready to switch to."""

    member_id: UUID
    current_model_id: UUID
    current_model_name: str = ""
    current_version: str | None = None
    # Newest ready model in the version chain; None when a CDE revision was
    # published but no model converted from it exists yet.
    target_model_id: UUID | None = None
    target_version: str | None = None
    cde_container_id: UUID | None = None
    cde_revision_id: UUID | None = None
    cde_revision_code: str | None = None
    source: Literal["model_chain", "cde_revision"] = "model_chain"
    pin_mode: str = "pinned"
    # True when the member follows the latest and the switch is applied for it.
    auto: bool = False


class FederationUpdatesResponse(BaseModel):
    federation_id: UUID
    updates: list[FederationMemberUpdate] = Field(default_factory=list)


class FederationSwitchRequest(BaseModel):
    """Move a member to a newer model; omit the target to take the newest."""

    target_model_id: UUID | None = None


AlignmentFlag = Literal["no_bbox", "far_from_origin", "size_outlier", "detached"]


class FederationAlignmentMember(BaseModel):
    bim_model_id: UUID
    model_name: str = ""
    discipline: str = "other"
    centre: dict[str, float] | None = None
    size: dict[str, float] | None = None
    offset_from_set_m: float | None = None
    flags: list[AlignmentFlag] = Field(default_factory=list)


class FederationAlignmentResponse(BaseModel):
    """Result of the shared-origin check across the member bounding boxes."""

    federation_id: UUID
    state: Literal["aligned", "warning", "unknown"] = "unknown"
    origin_offset: dict[str, Any] = Field(default_factory=dict)
    members: list[FederationAlignmentMember] = Field(default_factory=list)


class FederationClashRunCreate(BaseModel):
    """Launch a clash run over the federation's visible, ready members."""

    model_config = ConfigDict(str_strip_whitespace=True)

    name: str | None = Field(default=None, max_length=255)
    clash_type: Literal["hard", "clearance", "both"] = "both"
    tolerance_m: float = Field(default=0.01, ge=0.0, le=10.0)
    clearance_m: float = Field(default=0.0, ge=0.0, le=50.0)
    ignore_same_model: bool = True


class FederationVersionListResponse(BaseModel):
    items: list[FederationVersionSummary]
    total: int
    offset: int = 0
    limit: int = 500
