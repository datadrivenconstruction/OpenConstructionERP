# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Issues register request/response schemas."""

from __future__ import annotations

from datetime import date, datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.modules.issues.sources import BUCKETS, PRIORITIES, SOURCE_KEYS

SORT_KEYS: tuple[str, ...] = ("priority", "due", "created")
SHARE_PERMISSIONS: tuple[str, ...] = ("view", "comment", "respond")
SHARE_SCOPES: tuple[str, ...] = ("document", "folder", "issue_set")


def _keep_known(values: list[str] | None, allowed: tuple[str, ...]) -> list[str] | None:
    if not values:
        return None
    kept = [v for v in values if v in allowed]
    return kept or None


class IssueFilters(BaseModel):
    """Every register filter. Saved views and guest links store this shape."""

    model_config = ConfigDict(extra="ignore")

    sources: list[str] | None = None
    statuses: list[str] | None = None
    priorities: list[str] | None = None
    assignee: str | None = Field(default=None, max_length=255)
    raised_by: str | None = Field(default=None, max_length=255)
    company: str | None = Field(default=None, max_length=255)
    assigned_to_me: bool = False
    issued_by_me: bool = False
    my_team: bool = False
    overdue: bool = False
    due_this_week: bool = False
    due_from: date | None = None
    due_to: date | None = None
    document_id: str | None = Field(default=None, max_length=64)
    file_version_id: str | None = Field(default=None, max_length=64)
    location: str | None = Field(default=None, max_length=200)
    q: str | None = Field(default=None, max_length=200)
    stale_only: bool = False
    #: Explicit issue ids ("punch:<uuid>"), used by guest links that share a hand-picked set.
    ids: list[str] | None = Field(default=None, max_length=500)

    @field_validator("sources")
    @classmethod
    def _sources(cls, v: list[str] | None) -> list[str] | None:
        return _keep_known(v, SOURCE_KEYS)

    @field_validator("statuses")
    @classmethod
    def _statuses(cls, v: list[str] | None) -> list[str] | None:
        return _keep_known(v, BUCKETS)

    @field_validator("priorities")
    @classmethod
    def _priorities(cls, v: list[str] | None) -> list[str] | None:
        return _keep_known(v, PRIORITIES)

    @property
    def uses_me(self) -> bool:
        return self.assigned_to_me or self.issued_by_me or self.my_team


class StalenessOut(BaseModel):
    raised_label: str | None = None
    current_label: str | None = None
    current_document_id: str | None = None
    is_stale: bool = False


class IssueOut(BaseModel):
    """One row of the unified register."""

    id: str
    raw_id: str
    source: str
    title: str
    reference: str | None = None
    status: str
    raw_status: str
    priority: str
    assignee: str | None = None
    assignee_name: str | None = None
    company: str | None = None
    raised_by: str | None = None
    raised_by_name: str | None = None
    due_date: date | None = None
    created_at: datetime | None = None
    closed_at: datetime | None = None
    is_overdue: bool = False
    document_id: str | None = None
    file_version_id: str | None = None
    location: str | None = None
    deep_link: str
    staleness: StalenessOut | None = None
    guest_responses: int = 0


class SourceStateOut(BaseModel):
    source: str
    status: str = Field(description="'ok' | 'error' | 'disabled' (module missing or no read permission)")
    count: int = 0
    truncated: bool = False


class IssueCounts(BaseModel):
    """Counts over the whole filtered set (not just the page)."""

    total: int = 0
    by_source: dict[str, int] = Field(default_factory=dict)
    by_status: dict[str, int] = Field(default_factory=dict)
    by_priority: dict[str, int] = Field(default_factory=dict)
    overdue: int = 0
    due_this_week: int = 0
    assigned_to_me: int = 0
    issued_by_me: int = 0
    unassigned: int = 0
    stale: int | None = Field(default=None, description="Counted on the current page only.")


class IssueListResponse(BaseModel):
    items: list[IssueOut]
    total: int
    offset: int
    limit: int
    counts: IssueCounts
    sources: list[SourceStateOut]
    week_start: date
    week_end: date
    as_of: date


class SourceKpi(BaseModel):
    open: int = 0
    overdue: int = 0
    closed: int = 0
    avg_days_to_close: float | None = None


class IssueKpisResponse(BaseModel):
    open: int
    overdue: int
    closed: int
    avg_days_to_close: float | None
    by_source: dict[str, SourceKpi]
    by_company: dict[str, SourceKpi]
    as_of: date


class SavedViewCreate(BaseModel):
    project_id: UUID
    name: str = Field(min_length=1, max_length=120)
    filters: IssueFilters = Field(default_factory=IssueFilters)
    sort: str = Field(default="priority", pattern="^(priority|due|created)$")
    is_shared: bool = False


class SavedViewUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    filters: IssueFilters | None = None
    sort: str | None = Field(default=None, pattern="^(priority|due|created)$")
    is_shared: bool | None = None


class SavedViewOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    project_id: UUID
    owner_id: UUID
    name: str
    filters: dict
    sort: str
    is_shared: bool
    is_mine: bool = False
    created_at: datetime
    updated_at: datetime


class ExportRequest(BaseModel):
    project_id: UUID
    format: str = Field(default="xlsx", pattern="^(xlsx|pdf)$")
    filters: IssueFilters = Field(default_factory=IssueFilters)
    view_id: UUID | None = None
    sort: str = Field(default="priority", pattern="^(priority|due|created)$")


class ExportResponse(BaseModel):
    document_id: UUID
    name: str
    rows: int
    download_url: str


class IssueShareCreate(BaseModel):
    """A guest link over an issue set (a saved view or an explicit filter)."""

    project_id: UUID
    view_id: UUID | None = None
    filters: IssueFilters | None = None
    permission: str = Field(default="view", pattern="^(view|comment|respond)$")
    expires_in_days: int | None = Field(default=None, ge=1, le=365)
    password: str | None = Field(default=None, min_length=4, max_length=128)
    label: str | None = Field(default=None, max_length=255)


class ShareLinkOut(BaseModel):
    id: UUID
    scope: str
    permission: str
    label: str | None = None
    document_id: UUID | None = None
    folder_id: UUID | None = None
    saved_view_id: UUID | None = None
    has_password: bool
    expires_at: datetime | None = None
    revoked: bool
    created_at: datetime
    last_accessed_at: datetime | None = None
    access_count: int = 0
    public_url: str


class ShareLinkEventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    action: str
    target_kind: str | None = None
    target_id: str | None = None
    guest_name: str | None = None
    guest_email: str | None = None
    created_at: datetime


class GuestAccessRequest(BaseModel):
    password: str | None = Field(default=None, max_length=128)


class GuestLinkInfo(BaseModel):
    scope: str
    permission: str
    label: str | None = None
    requires_password: bool
    expired: bool
    project_name: str | None = None


class GuestIssueOut(BaseModel):
    """What a guest sees of one issue: no internal ids of people, no deep links."""

    id: str
    source: str
    title: str
    reference: str | None = None
    status: str
    priority: str
    due_date: date | None = None
    is_overdue: bool = False
    location: str | None = None
    staleness: StalenessOut | None = None
    responses: list[GuestResponseOut] = Field(default_factory=list)


class GuestResponseCreate(BaseModel):
    password: str | None = Field(default=None, max_length=128)
    guest_name: str = Field(min_length=1, max_length=255)
    guest_email: str = Field(min_length=3, max_length=255, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    guest_company: str | None = Field(default=None, max_length=255)
    body: str = Field(min_length=1, max_length=10000)


class GuestResponseOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    kind: str
    guest_name: str
    guest_company: str | None = None
    body: str
    created_at: datetime


class GuestIssueListResponse(BaseModel):
    permission: str
    label: str | None = None
    items: list[GuestIssueOut]
    total: int


class GuestResponseInternalOut(GuestResponseOut):
    """The team's view of a guest response: carries the stated email and the issue."""

    guest_email: str
    source: str
    source_id: str
    share_link_id: UUID
    acknowledged: bool


GuestIssueOut.model_rebuild()


class ShareLinkListResponse(BaseModel):
    items: list[ShareLinkOut]
    total: int
    offset: int = 0
    limit: int = 500


class ShareLinkEventListResponse(BaseModel):
    items: list[ShareLinkEventOut]
    total: int
    offset: int = 0
    limit: int = 500


class GuestResponseListResponse(BaseModel):
    items: list[GuestResponseInternalOut]
    total: int
    offset: int = 0
    limit: int = 500
