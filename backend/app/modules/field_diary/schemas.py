# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠Pydantic v2 schemas for the Field Diary module."""

from __future__ import annotations

import re
import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.decimal_types import Decimal6_2, Decimal12_3, FiniteDecimal

# ── Constants ─────────────────────────────────────────────────────────────

DIARY_STATUSES = ("draft", "submitted", "approved")
ACTIVITY_TYPES = ("work", "delay", "inspection", "visit", "incident")
MAX_ATTACHMENT_BYTES = 100 * 1024 * 1024  # short site video; anything else stops at 25 MB

_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def is_iso_date(value: str) -> bool:
    """A real calendar day in ``YYYY-MM-DD`` (the shape alone admits 2026-13-45)."""
    if not _ISO_DATE.match(value):
        return False
    try:
        datetime.strptime(value, "%Y-%m-%d")
    except ValueError:
        return False
    return True


_E164_PHONE = re.compile(r"^\+?[1-9]\d{6,14}$")

# ``metadata_`` is the ORM column name (the trailing underscore avoids
# colliding with SQLAlchemy's class-level ``Base.metadata`` registry).
# The wire field name stays plain ``metadata``; ``populate_by_name=True``
# lets us accept either ``metadata`` (from JSON) or ``metadata_`` (from
# the ORM via ``from_attributes``).
_RESPONSE_CONFIG = ConfigDict(from_attributes=True, populate_by_name=True)


# ── Diary entry ───────────────────────────────────────────────────────────


class DiaryEntryCreate(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    project_id: uuid.UUID
    entry_date: str = Field(..., description="ISO YYYY-MM-DD")
    weather: str | None = Field(default=None, max_length=64)
    temperature_c: Decimal6_2 | None = None
    headcount: int = Field(default=0, ge=0, le=10_000)
    notes_md: str | None = Field(default=None, max_length=20_000)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("entry_date")
    @classmethod
    def _validate_date(cls, v: str) -> str:
        if not is_iso_date(v):
            raise ValueError("entry_date must be ISO YYYY-MM-DD")
        return v


class DiaryEntryUpdate(BaseModel):
    weather: str | None = Field(default=None, max_length=64)
    temperature_c: Decimal6_2 | None = None
    headcount: int | None = Field(default=None, ge=0, le=10_000)
    notes_md: str | None = Field(default=None, max_length=20_000)
    metadata: dict[str, Any] | None = None


class DiaryEntryResponse(BaseModel):
    model_config = _RESPONSE_CONFIG

    id: uuid.UUID
    project_id: uuid.UUID
    author_id: uuid.UUID
    entry_date: str
    weather: str | None = None
    temperature_c: Decimal | None = None
    headcount: int = 0
    notes_md: str | None = None
    status: str
    submitted_at: datetime | None = None
    approved_at: datetime | None = None
    approved_by: uuid.UUID | None = None
    created_at: datetime
    updated_at: datetime
    # Read from the ORM column ``metadata_`` via alias; serialise out as
    # ``metadata`` for API consumers (matches the create / update wire
    # name).
    metadata: dict[str, Any] = Field(
        default_factory=dict,
        alias="metadata_",
    )
    validation_warnings: list[dict[str, Any]] = Field(default_factory=list)


# ── Diary activity ────────────────────────────────────────────────────────


class DiaryActivityCreate(BaseModel):
    activity_type: Literal["work", "delay", "inspection", "visit", "incident"]
    description: str | None = Field(default=None, max_length=10_000)
    hours: Decimal6_2 | None = Field(default=None, ge=0, le=24)
    location: str | None = Field(default=None, max_length=255)
    started_at: datetime | None = None
    ended_at: datetime | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    # Device-generated idempotency key, set by the offline field shell on a
    # queued write. When present the server records the applied op in the sync
    # ledger and returns the original result on a replay, so an at-least-once
    # queue drain never duplicates a logged activity. Absent for direct
    # (online) callers, which are not deduplicated.
    client_op_id: str | None = Field(default=None, max_length=128)


class DiaryActivityResponse(BaseModel):
    model_config = _RESPONSE_CONFIG

    id: uuid.UUID
    entry_id: uuid.UUID
    activity_type: str
    description: str | None = None
    hours: Decimal | None = None
    location: str | None = None
    started_at: datetime | None = None
    ended_at: datetime | None = None
    metadata: dict[str, Any] = Field(
        default_factory=dict,
        alias="metadata_",
    )
    created_at: datetime
    updated_at: datetime
    validation_warnings: list[dict[str, Any]] = Field(default_factory=list)


# ── Diary attachment ──────────────────────────────────────────────────────


class DiaryAttachmentResponse(BaseModel):
    model_config = _RESPONSE_CONFIG

    id: uuid.UUID
    entry_id: uuid.UUID
    filename: str
    mime_type: str
    size_bytes: int
    uploaded_by: uuid.UUID | None = None
    created_at: datetime


# ── Field module grant ────────────────────────────────────────────────────


class FieldModuleGrantCreate(BaseModel):
    user_id: uuid.UUID
    project_id: uuid.UUID
    module_key: str = Field(default="field_diary", max_length=64)
    expires_at: datetime | None = None


class FieldModuleGrantResponse(BaseModel):
    model_config = _RESPONSE_CONFIG

    id: uuid.UUID
    user_id: uuid.UUID
    project_id: uuid.UUID
    module_key: str
    granted_by: uuid.UUID | None = None
    granted_at: datetime
    expires_at: datetime | None = None
    revoked_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class FieldGrantListItem(FieldModuleGrantResponse):
    """A grant as the project's managers see it, with the worker's phone."""

    phone: str | None = None


class FieldGrantListResponse(BaseModel):
    items: list[FieldGrantListItem]
    total: int
    offset: int
    limit: int


# ── Magic-link auth ───────────────────────────────────────────────────────


class FieldMagicLinkRequest(BaseModel):
    phone: str = Field(..., description="E.164 phone number")
    project_id: uuid.UUID
    module_key: str = Field(default="field_diary", max_length=64)

    @field_validator("phone")
    @classmethod
    def _validate_phone(cls, v: str) -> str:
        cleaned = v.strip().replace(" ", "").replace("-", "")
        if not _E164_PHONE.match(cleaned):
            raise ValueError("phone must be E.164 format (e.g. +491701234567)")
        return cleaned


class FieldInviteRequest(FieldMagicLinkRequest):
    """An invitation opens the field diary and nothing else; other module grants are an admin's."""

    module_key: Literal["field_diary"] = "field_diary"


class FieldInviteResponse(BaseModel):
    """What the inviter passes on to the worker: the one-time link. The worker picks the PIN."""

    user_id: uuid.UUID
    grant_id: uuid.UUID
    phone: str
    link_url: str
    expires_at: datetime


class FieldMagicLinkRequestResponse(BaseModel):
    """Always 202 - does not reveal whether the phone is provisioned.

    In dev / test the plaintext link + PIN are returned so the caller can
    drive the consume flow without an SMS provider; in production these
    fields are ``None`` and the SMS provider has fanned them out.
    """

    accepted: bool = True
    # Populated only with EXPOSE_DEV_AUTH_SECRETS=true outside production
    # (dev / test); see ``field_diary.service.dev_auth_secrets_exposed``.
    dev_token: str | None = None
    dev_pin: str | None = None
    expires_at: datetime | None = None


class FieldMagicLinkConsume(BaseModel):
    token: str = Field(..., min_length=8, max_length=128)
    pin: str = Field(..., pattern=r"^\d{6}$")


class FieldSessionResponse(BaseModel):
    session_token: str
    expires_at: datetime
    project_id: uuid.UUID
    user_id: uuid.UUID
    module_key: str


# ── Field capture (cross-module offline write surface) ─────────────────────


class FieldCapture(BaseModel):
    """The capture envelope embedded in every cross-module field write.

    ``client_op_id`` is the durable idempotency key the offline queue assigns
    before the op enters IndexedDB; the server records the applied op against it
    so an at-least-once queue drain never double-applies. ``captured_at`` is the
    device's local capture time (ISO string), kept distinct from server time so
    a clock-skewed device does not land an entry on the wrong day.
    """

    client_op_id: str = Field(..., min_length=8, max_length=128)
    captured_at: str | None = Field(default=None, max_length=40)
    lat: float | None = Field(default=None, ge=-90, le=90)
    lon: float | None = Field(default=None, ge=-180, le=180)
    accuracy_m: float | None = Field(default=None, ge=0)
    device_hint: str | None = Field(default=None, max_length=120)


class FieldPunchCreate(FieldCapture):
    title: str = Field(..., min_length=1, max_length=255)
    description: str = Field(default="", max_length=10_000)
    priority: Literal["low", "medium", "high", "critical"] = "medium"
    trade: str | None = Field(default=None, max_length=100)


class FieldInspectionCreate(FieldCapture):
    inspection_type: str = Field(..., min_length=1, max_length=50)
    title: str = Field(..., min_length=1, max_length=500)
    location: str | None = Field(default=None, max_length=500)
    checklist_data: list[dict[str, Any]] = Field(default_factory=list)


class FieldScheduleProgressCreate(FieldCapture):
    """A field-captured progress update against one schedule activity (T3.4).

    Routes into the progress-rigor engine (T3.2) so a phone-captured percent /
    remaining / installed-units update is resolved exactly like a desktop one.
    ``installed_units`` is a QUANTITY (units installed), not money. ``activity_id``
    is validated against the field session's pinned project server-side; a
    cross-project id resolves to 404.
    """

    activity_id: uuid.UUID
    percent_complete: float | None = Field(default=None, ge=0, le=100)
    remaining_duration: int | None = Field(default=None, ge=0)
    installed_units: FiniteDecimal | None = Field(default=None, ge=0)
    actual_start: str | None = Field(default=None, max_length=40)
    actual_finish: str | None = Field(default=None, max_length=40)


class FieldNcrCreate(FieldCapture):
    """A non-conformance report raised from the field; the same enums as the NCR module."""

    title: str = Field(..., min_length=1, max_length=500)
    description: str = Field(..., min_length=1, max_length=10_000)
    ncr_type: str = Field(default="workmanship", pattern=r"^(material|workmanship|design|documentation|safety)$")
    severity: str = Field(default="minor", pattern=r"^(critical|major|minor|observation)$")
    location_description: str | None = Field(default=None, max_length=500)


class FieldSafetyObservationCreate(FieldCapture):
    """A safety observation raised from the field; risk is severity x likelihood as on the desktop."""

    observation_type: str = Field(..., pattern=r"^(positive|unsafe_act|unsafe_condition|near_miss)$")
    description: str = Field(..., min_length=1, max_length=10_000)
    location: str | None = Field(default=None, max_length=500)
    severity: int = Field(default=1, ge=1, le=5)
    likelihood: int = Field(default=1, ge=1, le=5)
    immediate_action: str | None = Field(default=None, max_length=5000)


class FieldHaulTicketCreate(FieldCapture):
    """A haul ticket or delivery receipt filled in at the gate. Weights are tonnes, not money."""

    haul_type: Literal["earthworks", "aggregates", "concrete", "asphalt", "waste", "other"] = "other"
    direction: Literal["inbound", "outbound", "internal"] = "inbound"
    ticket_number: str = Field(default="", max_length=60)
    material_name: str = Field(default="", max_length=255)
    unit: Literal["t", "m3", "load"] = "t"
    net_t: Decimal12_3 | None = Field(default=None, ge=0)
    volume_m3: Decimal12_3 | None = Field(default=None, ge=0)
    loads: int | None = Field(default=None, ge=0, le=1000)
    origin: str = Field(default="", max_length=255)
    destination: str = Field(default="", max_length=255)
    plate: str = Field(default="", max_length=30)
    driver_name: str = Field(default="", max_length=255)
    receiver_name: str = Field(default="", max_length=255)
    notes: str = Field(default="", max_length=4000)


class FieldCaptureResponse(BaseModel):
    """Per-op outcome returned to the client (and stored in the ledger).

    ``result_id`` is stable across replays: a duplicated op returns the same
    downstream row id so the client can reconcile its optimistic placeholder.
    """

    client_op_id: str
    status: Literal["applied", "conflict", "rejected"]
    target_module: str
    target_kind: str
    result_id: uuid.UUID | None = None
    http_status: int
    # Machine-readable cause when status is "rejected"; the queue panel shows it.
    reason_code: str | None = None
    # Set on an applied op whose capture time was missing or unreadable (judged as captured now).
    warning_code: str | None = None


class FieldSyncOpItem(FieldCapture):
    """One op in a batch drain. Mirrors the IndexedDB ``QueuedOp`` plus the
    routed ``target_kind`` so the server can dispatch it.
    """

    target_kind: Literal["punch_item", "inspection", "schedule_progress", "ncr", "safety_observation", "haul_ticket"]
    # The op-specific payload (a FieldPunchCreate / FieldInspectionCreate /
    # FieldScheduleProgressCreate body minus the capture envelope, which is
    # carried on this item directly).
    payload: dict[str, Any] = Field(default_factory=dict)


class FieldSyncBatch(BaseModel):
    """A bulk drain, capped at 50 ops to bound a huge backlog per request."""

    ops: list[FieldSyncOpItem] = Field(..., max_length=50)


class FieldSyncOpResponse(BaseModel):
    model_config = _RESPONSE_CONFIG

    id: uuid.UUID
    client_op_id: str
    project_id: uuid.UUID
    op_kind: str
    result_type: str
    result_id: uuid.UUID | None = None
    created_at: datetime


class FieldTodayResponse(BaseModel):
    """Single round-trip seed for the Today screen, cached client-side."""

    project_id: uuid.UUID
    diary: DiaryEntryResponse | None = None
    open_punch_count: int = 0
    top_punch: list[dict[str, Any]] = Field(default_factory=list)
    open_inspection_count: int = 0
    server_time: str


class FieldOfflinePackResponse(BaseModel):
    """Everything a site manager needs on screen with no signal, in one round trip.

    Open punch items and today's checklists are the lists a person opens first
    on arrival; ``server_time`` lets the phone judge the age of what it stored
    against the server clock rather than its own.
    """

    project_id: uuid.UUID
    server_time: str
    punch_items: list[dict[str, Any]] = Field(default_factory=list)
    inspections: list[dict[str, Any]] = Field(default_factory=list)
    roster: list[dict[str, Any]] = Field(default_factory=list)
    punch_truncated: bool = False
    inspections_truncated: bool = False


class FieldCrewMemberResponse(BaseModel):
    """One person the phone can name instead of typing.

    A punch captured against a typed name cannot be reconciled with the
    desktop timesheet, because the reconciliation matches on ``resource_id``
    and a name is not one. The same person then counts twice for the same day,
    once from each side, and nothing on either screen says so. Picking from
    this list carries the id, and the existing reconciliation does the rest.

    Deliberately thin. It is served to a PIN-authenticated phone, so it says
    who somebody is and nothing about what they cost.
    """

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    code: str = ""
    resource_type: str = "person"


__all__ = [
    "ACTIVITY_TYPES",
    "DIARY_STATUSES",
    "MAX_ATTACHMENT_BYTES",
    "DiaryActivityCreate",
    "DiaryActivityResponse",
    "DiaryAttachmentResponse",
    "DiaryEntryCreate",
    "DiaryEntryResponse",
    "DiaryEntryUpdate",
    "FieldMagicLinkConsume",
    "FieldMagicLinkRequest",
    "FieldMagicLinkRequestResponse",
    "FieldModuleGrantCreate",
    "FieldModuleGrantResponse",
    "FieldSessionResponse",
    "FieldCapture",
    "FieldPunchCreate",
    "FieldInspectionCreate",
    "FieldScheduleProgressCreate",
    "FieldCaptureResponse",
    "FieldSyncOpItem",
    "FieldSyncBatch",
    "FieldSyncOpResponse",
    "FieldTodayResponse",
    "FieldCrewMemberResponse",
]
