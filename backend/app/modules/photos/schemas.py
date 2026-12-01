# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Photos API schemas."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.modules.documents.schemas import PHOTO_CATEGORIES

_CATEGORY_PATTERN = f"^({'|'.join(PHOTO_CATEGORIES)})$"

TargetKind = Literal[
    "boq_position",
    "schedule_activity",
    "location",
    "punch_item",
    "inspection",
    "diary",
    "field_report",
    "safety_obs",
    "progress_entry",
    "ncr",
    "rfi",
]
AIKind = Literal["caption", "tags", "progress", "hazard"]


class PhotoLinkOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    photo_id: uuid.UUID
    target_kind: str
    target_id: str
    created_by: str | None = None
    created_at: datetime | None = None


class PhotoOut(BaseModel):
    """One photo of the archive. ``file_url``/``thumb_url`` go through this module's auth-checked routes."""

    id: uuid.UUID
    project_id: uuid.UUID
    filename: str
    caption: str | None = None
    category: str
    tags: list[str] = Field(default_factory=list)
    taken_at: datetime | None = None
    created_at: datetime | None = None
    created_by: str = ""
    gps_lat: float | None = None
    gps_lon: float | None = None
    gps_accuracy_m: float | None = None
    width: int | None = None
    height: int | None = None
    sha256: str | None = None
    source_module: str = "documents"
    source_id: str | None = None
    category_suggestion: dict[str, Any] | None = None
    thumb_status: str = "pending"
    location_id: uuid.UUID | None = None
    zone: str | None = None
    is_archived: bool = False
    evidence_grade: str = "none"
    taken_at_source: str | None = None
    is_panorama: bool = False
    projection: str | None = None
    panorama_source: str | None = None
    file_url: str
    thumb_url: str
    preview_url: str | None = None
    links: list[PhotoLinkOut] = Field(default_factory=list)
    album_ids: list[uuid.UUID] = Field(default_factory=list)


class PhotoPage(BaseModel):
    items: list[PhotoOut]
    next_cursor: str | None = None
    total: int


class UploadResult(BaseModel):
    items: list[PhotoOut]
    errors: list[dict[str, str]] = Field(default_factory=list)


class TimelineDay(BaseModel):
    date: str
    count: int
    undated: int
    photos: list[PhotoOut]


class TimelineListResponse(BaseModel):
    items: list[TimelineDay]
    total: int
    offset: int = 0
    limit: int = 500


class PhotoListResponse(BaseModel):
    items: list[PhotoOut]
    total: int
    offset: int = 0
    limit: int = 200


class PhotoPatch(BaseModel):
    caption: str | None = Field(default=None, max_length=2000)
    # The same closed set the documents module and the gallery filter use.
    category: str | None = Field(default=None, pattern=_CATEGORY_PATTERN)
    tags: list[str] | None = None
    taken_at: datetime | None = None
    gps_lat: float | None = Field(default=None, ge=-90, le=90)
    gps_lon: float | None = Field(default=None, ge=-180, le=180)
    zone: str | None = Field(default=None, max_length=128)
    location_id: uuid.UUID | None = None
    # Manual override of the upload-time 360 detection.
    is_panorama: bool | None = None
    projection: str | None = Field(default=None, pattern=r"^(equirectangular|cylindrical|cubemap)$")


class AlbumIn(BaseModel):
    project_id: uuid.UUID
    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=4000)
    sort_order: int = 0


class AlbumPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=4000)
    cover_photo_id: uuid.UUID | None = None
    sort_order: int | None = None


class AlbumOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    project_id: uuid.UUID
    name: str
    description: str | None = None
    cover_photo_id: uuid.UUID | None = None
    sort_order: int = 0
    photo_count: int = 0
    created_at: datetime | None = None


class AlbumListResponse(BaseModel):
    items: list[AlbumOut]
    total: int
    offset: int = 0
    limit: int = 200


class PhotoAlbumsIn(BaseModel):
    """The albums one photo belongs to, replacing its current set; empty takes it out of all."""

    album_ids: list[uuid.UUID] = Field(default_factory=list, max_length=50)


class AlbumItemsIn(BaseModel):
    photo_ids: list[uuid.UUID] = Field(min_length=1, max_length=500)


class LinkIn(BaseModel):
    target_kind: TargetKind
    target_id: str = Field(min_length=1, max_length=64)


class PinIn(BaseModel):
    document_id: str = Field(min_length=1, max_length=255)
    page: int = Field(default=1, ge=1)
    x: float = Field(ge=0, le=1)
    y: float = Field(ge=0, le=1)
    note: str | None = Field(default=None, max_length=2000)


class PinOut(BaseModel):
    id: uuid.UUID
    document_id: str
    page: int
    x: float
    y: float
    note: str | None = None
    photo_ref: str | None = None


class PinListResponse(BaseModel):
    items: list[PinOut]
    total: int
    offset: int = 0
    limit: int = 200


class CompareIn(BaseModel):
    project_id: uuid.UUID
    before_photo_id: uuid.UUID
    after_photo_id: uuid.UUID
    title: str = Field(default="", max_length=200)


class CompareOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    title: str
    before: PhotoOut
    after: PhotoOut
    created_at: datetime | None = None


class CompareListResponse(BaseModel):
    items: list[CompareOut]
    total: int
    offset: int = 0
    limit: int = 100


class SuggestionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    photo_id: uuid.UUID
    kind: str
    payload: dict[str, Any]
    confidence: float
    provider: str | None = None
    model: str | None = None
    status: str
    reviewed_by: str | None = None
    reviewed_at: datetime | None = None
    created_at: datetime | None = None


class SuggestionListResponse(BaseModel):
    items: list[SuggestionOut]
    total: int
    offset: int = 0
    limit: int = 100


class AcceptIn(BaseModel):
    """Optional edited payload; when given the suggestion is stored as ``edited``."""

    payload: dict[str, Any] | None = None


class JobOut(BaseModel):
    job_id: uuid.UUID
    status: str
    kind: str


class ExportIn(BaseModel):
    project_id: uuid.UUID
    photo_ids: list[uuid.UUID] | None = Field(default=None, max_length=5000)
    album_id: uuid.UUID | None = None


class ExportStatus(BaseModel):
    job_id: uuid.UUID
    status: str
    progress_percent: int = 0
    photo_count: int | None = None
    size_bytes: int | None = None
    ready: bool = False


# ── Site walks ──────────────────────────────────────────────────────────

WalkStatus = Literal["planned", "in_progress", "completed"]
FeedKind = Literal["diary", "progress_entry", "inspection", "field_report", "schedule_activity"]
_STATION = r"^[A-Za-z0-9._-]{1,32}$"


class WalkIn(BaseModel):
    """A new walk. ``route_key`` joins an existing route; left out, the walk starts a new one."""

    project_id: uuid.UUID
    title: str = Field(min_length=1, max_length=200)
    walk_date: date
    route_key: str | None = Field(default=None, pattern=r"^[0-9a-f]{8,32}$")
    document_id: str | None = Field(default=None, max_length=36)
    page: int = Field(default=1, ge=1)
    plan_level: str | None = Field(default=None, max_length=128)
    bim_storey: str | None = Field(default=None, max_length=128)
    zone: str | None = Field(default=None, max_length=128)
    wbs_ref: str | None = Field(default=None, max_length=64)
    notes: str | None = Field(default=None, max_length=4000)


class WalkPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    walk_date: date | None = None
    status: WalkStatus | None = None
    document_id: str | None = Field(default=None, max_length=36)
    page: int | None = Field(default=None, ge=1)
    plan_level: str | None = Field(default=None, max_length=128)
    bim_storey: str | None = Field(default=None, max_length=128)
    zone: str | None = Field(default=None, max_length=128)
    wbs_ref: str | None = Field(default=None, max_length=64)
    notes: str | None = Field(default=None, max_length=4000)


class RepeatIn(BaseModel):
    walk_date: date
    title: str | None = Field(default=None, min_length=1, max_length=200)


class PointIn(BaseModel):
    """A capture point. Coordinates are not range-checked here: the ``site_walks`` rules flag them."""

    x: float = Field(allow_inf_nan=False)
    y: float = Field(allow_inf_nan=False)
    station: str | None = Field(default=None, pattern=_STATION)
    heading_deg: float | None = Field(default=None, allow_inf_nan=False)
    captured_at: datetime | None = None
    photo_id: uuid.UUID | None = None
    note: str | None = Field(default=None, max_length=2000)
    zone: str | None = Field(default=None, max_length=128)
    wbs_ref: str | None = Field(default=None, max_length=64)
    bim_storey: str | None = Field(default=None, max_length=128)


class PointPatch(BaseModel):
    x: float | None = Field(default=None, allow_inf_nan=False)
    y: float | None = Field(default=None, allow_inf_nan=False)
    station: str | None = Field(default=None, pattern=_STATION)
    heading_deg: float | None = Field(default=None, allow_inf_nan=False)
    captured_at: datetime | None = None
    photo_id: uuid.UUID | None = None
    note: str | None = Field(default=None, max_length=2000)
    zone: str | None = Field(default=None, max_length=128)
    wbs_ref: str | None = Field(default=None, max_length=64)
    bim_storey: str | None = Field(default=None, max_length=128)


class ReorderIn(BaseModel):
    point_ids: list[uuid.UUID] = Field(min_length=1, max_length=500)


class FeedIn(BaseModel):
    """Link every captured photo of a walk to a diary, progress entry or other record."""

    target_kind: FeedKind
    target_id: str = Field(min_length=1, max_length=64)


class ViewIn(BaseModel):
    """The view inside the panorama an issue or pin was raised from."""

    yaw_deg: float = Field(default=0.0, ge=-360, le=360, allow_inf_nan=False)
    pitch_deg: float = Field(default=0.0, ge=-90, le=90, allow_inf_nan=False)
    fov_deg: float | None = Field(default=None, gt=0, le=180)


class WalkIssueIn(BaseModel):
    title: str = Field(min_length=1, max_length=255)
    description: str = Field(default="", max_length=5000)
    view: ViewIn = Field(default_factory=ViewIn)
    priority: Literal["low", "medium", "high", "critical"] = "medium"
    # NCR only
    ncr_type: Literal["material", "workmanship", "design", "documentation", "safety"] = "workmanship"
    severity: Literal["critical", "major", "minor", "observation"] = "minor"


class WalkPinIn(BaseModel):
    note: str | None = Field(default=None, max_length=2000)
    view: ViewIn = Field(default_factory=ViewIn)


class HotspotOut(BaseModel):
    role: str
    point_id: str
    station: str
    bearing_deg: float
    yaw_deg: float


class WalkPointOut(BaseModel):
    id: uuid.UUID
    walk_id: uuid.UUID
    seq: int
    station: str
    x: float
    y: float
    heading_deg: float | None = None
    captured_at: datetime | None = None
    photo_id: uuid.UUID | None = None
    photo: PhotoOut | None = None
    note: str | None = None
    zone: str | None = None
    wbs_ref: str | None = None
    bim_storey: str | None = None
    plan_pin_id: str | None = None
    issues: list[dict[str, Any]] = Field(default_factory=list)
    hotspots: list[HotspotOut] = Field(default_factory=list)


class WalkOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    title: str
    route_key: str
    walk_date: date
    status: str
    document_id: str | None = None
    page: int = 1
    plan_level: str | None = None
    bim_storey: str | None = None
    zone: str | None = None
    wbs_ref: str | None = None
    notes: str | None = None
    walked_by: str | None = None
    completed_at: datetime | None = None
    created_by: str | None = None
    created_at: datetime | None = None
    point_count: int = 0
    captured_count: int = 0
    issue_count: int = 0
    repeat_count: int = 1
    points: list[WalkPointOut] = Field(default_factory=list)


class WalkListResponse(BaseModel):
    items: list[WalkOut]
    total: int
    offset: int
    limit: int


class PointHistoryItem(BaseModel):
    walk_id: uuid.UUID
    walk_title: str
    walk_date: date
    point: WalkPointOut


class PointHistoryResponse(BaseModel):
    station: str
    route_key: str
    items: list[PointHistoryItem]


class WalkIssueOut(BaseModel):
    kind: str
    id: str
    point: WalkPointOut


class WalkKpiOut(BaseModel):
    walks_per_week: float
    walks_in_period: int
    weeks: int
    by_week: dict[str, int]
    issues_raised: int
    points_captured: int
