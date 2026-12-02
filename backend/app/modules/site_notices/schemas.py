# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Site notice request and response schemas."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.site_notice_presets import NOTICE_KINDS

NOTICE_STATUSES: tuple[str, ...] = ("draft", "issued", "responded", "escalated", "closed", "withdrawn")
#: Statuses in which the contractor still owes something or the verifier still has to close.
LIVE_STATUSES: frozenset[str] = frozenset({"issued", "responded", "escalated"})
REMARK_STATUSES: tuple[str, ...] = ("open", "responded", "verified")
REMARK_SOURCES: tuple[str, ...] = ("ncr", "inspection", "punch_item", "supervision_entry", "manual")

_KIND_PATTERN = r"^(" + "|".join(NOTICE_KINDS) + r")$"
_SOURCE_PATTERN = r"^(" + "|".join(REMARK_SOURCES) + r")$"


class RemarkIn(BaseModel):
    """A remark typed by hand or picked from a source register."""

    model_config = ConfigDict(str_strip_whitespace=True)

    source_type: str = Field(default="manual", pattern=_SOURCE_PATTERN)
    source_id: str | None = Field(default=None, max_length=64)
    description: str | None = Field(default=None, max_length=10000)
    location: str | None = Field(default=None, max_length=500)
    norm_ref: str | None = Field(default=None, max_length=500)
    norm_clause_id: str | None = Field(default=None, max_length=64)
    required_action: str | None = Field(default=None, max_length=5000)
    due_date: date | None = None


class RemarkUpdate(BaseModel):
    """Change a remark of a draft notice."""

    model_config = ConfigDict(str_strip_whitespace=True)

    description: str | None = Field(default=None, min_length=1, max_length=10000)
    location: str | None = Field(default=None, max_length=500)
    norm_ref: str | None = Field(default=None, max_length=500)
    norm_clause_id: str | None = Field(default=None, max_length=64)
    required_action: str | None = Field(default=None, max_length=5000)
    due_date: date | None = None


class NoticeCreate(BaseModel):
    """Draft a notice from remarks."""

    model_config = ConfigDict(str_strip_whitespace=True)

    project_id: UUID
    kind: str = Field(..., pattern=_KIND_PATTERN)
    preset: str | None = Field(default=None, max_length=16, description="Country preset; project country when empty.")
    language: str | None = Field(default=None, max_length=10)
    subject: str = Field(..., min_length=1, max_length=500)
    recipient_name: str = Field(default="", max_length=255)
    recipient_email: str | None = Field(default=None, max_length=320)
    recipient_contact_id: UUID | None = None
    recipient_user_ids: list[UUID] = Field(default_factory=list, max_length=50)
    sender_name: str | None = Field(default=None, max_length=255)
    require_photo_evidence: bool | None = None
    remarks: list[RemarkIn] = Field(default_factory=list, max_length=200)

    @field_validator("preset")
    @classmethod
    def _upper(cls, v: str | None) -> str | None:
        return v.strip().upper() if v else v


class NoticeUpdate(BaseModel):
    """Change a draft notice's header."""

    model_config = ConfigDict(str_strip_whitespace=True)

    kind: str | None = Field(default=None, pattern=_KIND_PATTERN)
    preset: str | None = Field(default=None, max_length=16)
    language: str | None = Field(default=None, max_length=10)
    subject: str | None = Field(default=None, min_length=1, max_length=500)
    recipient_name: str | None = Field(default=None, max_length=255)
    recipient_email: str | None = Field(default=None, max_length=320)
    recipient_contact_id: UUID | None = None
    recipient_user_ids: list[UUID] | None = Field(default=None, max_length=50)
    sender_name: str | None = Field(default=None, max_length=255)
    require_photo_evidence: bool | None = None


class RemarkResponseIn(BaseModel):
    remark_id: UUID
    response_text: str = Field(..., min_length=1, max_length=10000)


class NoticeRespond(BaseModel):
    """The contractor's reply: an overall note and/or a reply per remark."""

    model_config = ConfigDict(str_strip_whitespace=True)

    response_text: str | None = Field(default=None, max_length=10000)
    remarks: list[RemarkResponseIn] = Field(default_factory=list, max_length=200)


class RemarkVerify(BaseModel):
    """Accept a remark as rectified, or send it back with a comment."""

    model_config = ConfigDict(str_strip_whitespace=True)

    accepted: bool = True
    comment: str | None = Field(default=None, max_length=5000)


class NoticeEscalate(BaseModel):
    reason: str | None = Field(default=None, max_length=2000)


class RemarkOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    notice_id: UUID
    ordinal: int
    source_type: str
    source_id: str | None = None
    source_label: str = ""
    description: str
    location: str = ""
    norm_ref: str = ""
    norm_clause_id: str | None = None
    norm_source: str = "free"
    required_action: str = ""
    due_date: date | None = None
    status: str
    response_text: str | None = None
    responded_at: datetime | None = None
    responded_by: str | None = None
    evidence: list[dict[str, Any]] = Field(default_factory=list)
    verified_at: datetime | None = None
    verified_by: str | None = None
    verifier_comment: str | None = None
    rejection_count: int = 0
    is_overdue: bool = False


class NoticeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    project_id: UUID
    notice_number: str | None = None
    kind: str
    preset: str
    language: str
    status: str
    subject: str
    recipient_name: str = ""
    recipient_email: str | None = None
    recipient_contact_id: UUID | None = None
    recipient_user_ids: list[str] = Field(default_factory=list)
    sender_name: str = ""
    require_photo_evidence: bool = True
    response_due_date: date | None = None
    issued_at: datetime | None = None
    issued_by: str | None = None
    document_id: UUID | None = None
    docx_document_id: UUID | None = None
    cde_container_id: UUID | None = None
    cde_revision_id: UUID | None = None
    transmittal_id: UUID | None = None
    file_sha256: str | None = None
    response_text: str | None = None
    responded_at: datetime | None = None
    escalated_at: datetime | None = None
    escalation_level: int = 0
    closed_at: datetime | None = None
    verified_by: str | None = None
    created_by: str | None = None
    created_at: datetime
    updated_at: datetime
    is_overdue: bool = False
    open_remarks: int = 0
    validation_warnings: list[dict[str, Any]] = Field(default_factory=list)
    remarks: list[RemarkOut] = Field(default_factory=list)


class NoticeListOut(BaseModel):
    items: list[NoticeOut]
    total: int


class CandidateOut(BaseModel):
    source_type: str
    source_id: str
    source_label: str = ""
    description: str = ""
    location: str = ""
    norm_ref: str = ""
    required_action: str = ""
    due_date: date | None = None
    in_notices: list[str] = Field(default_factory=list)


class StatsOut(BaseModel):
    open: int
    overdue: int
    closed: int
    avg_days_to_close: float | None = None
    by_contractor: list[dict[str, Any]] = Field(default_factory=list)


# ── Draft from photos ───────────────────────────────────────────────────


class PhotoDraftRequest(BaseModel):
    """Photos (or site-walk points with a panorama) to draft a notice from."""

    project_id: UUID
    photo_ids: list[UUID] = Field(default_factory=list, max_length=24)
    walk_point_ids: list[UUID] = Field(default_factory=list, max_length=24)
    kind: str = Field(default="site_instruction", pattern=_KIND_PATTERN)
    preset: str | None = Field(default=None, max_length=16)
    use_ai: bool = True


class PhotoDraftSuggestionOut(BaseModel):
    id: str
    field: str
    value: dict[str, Any]
    confidence: float
    source: str | None = None
    status: str


class PhotoDraftProposalOut(BaseModel):
    batch: str
    project_id: str
    preset: str
    kind: str
    source: str
    provider: str | None = None
    photo_ids: list[str]
    walk_point_ids: list[str]
    items: list[PhotoDraftSuggestionOut]


class PhotoDraftDecision(BaseModel):
    """``accept`` as proposed, ``edit`` with a changed value, or ``reject``. An item left out is rejected."""

    suggestion_id: UUID
    action: str = Field(..., pattern=r"^(accept|edit|reject)$")
    value: dict[str, Any] | None = None


class PhotoDraftConfirm(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    project_id: UUID
    batch: str = Field(..., min_length=8, max_length=64)
    decisions: list[PhotoDraftDecision] = Field(..., min_length=1, max_length=200)
    kind: str | None = Field(default=None, pattern=_KIND_PATTERN)
    preset: str | None = Field(default=None, max_length=16)
    subject: str | None = Field(default=None, max_length=500)
    recipient_name: str | None = Field(default=None, max_length=255)


class CandidateListResponse(BaseModel):
    items: list[CandidateOut]
    total: int
    offset: int = 0
    limit: int = 500
