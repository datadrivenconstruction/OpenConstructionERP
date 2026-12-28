# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Solicitation, surety program and pursuit bond schemas."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, ClassVar, Generic, Literal, TypeVar

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

from app.modules.solicitations.logic import normalize_lot, time_zone

T = TypeVar("T")


class Page(BaseModel, Generic[T]):
    """The list envelope every register in this module answers with."""

    items: list[T]
    total: int
    offset: int
    limit: int


def paginate(rows: list[Any], offset: int, limit: int) -> dict[str, Any]:
    return {"items": rows[offset : offset + limit], "total": len(rows), "offset": offset, "limit": limit}


Currency = Annotated[str, StringConstraints(min_length=3, max_length=3, to_upper=True, pattern=r"^[A-Za-z]{3}$")]
Money = Annotated[Decimal, Field(ge=0, max_digits=18, decimal_places=4)]
LotCode = Annotated[str, BeforeValidator(lambda v: normalize_lot(v) if isinstance(v, str) else v), Field(max_length=60)]
Pct = Annotated[Decimal, Field(ge=0, le=100, max_digits=7, decimal_places=4)]

SolicitationStatus = Literal["screening", "estimating", "submitted", "awarded", "lost", "no_bid", "cancelled"]
BondOutcome = Literal["pending", "awarded_us", "lost", "no_award", "cancelled"]
ReleaseStatus = Literal["held", "release_requested", "released_confirmed"]


class PatchModel(BaseModel):
    """A partial update: an explicit null for a column that cannot be null means "not sent"."""

    REQUIRED: ClassVar[frozenset[str]] = frozenset()

    @model_validator(mode="before")
    @classmethod
    def _drop_impossible_nulls(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        return {k: v for k, v in data.items() if v is not None or k not in cls.REQUIRED}


class SolicitationCreate(BaseModel):
    title: str = Field(min_length=1, max_length=255)
    reference: str = Field(default="", max_length=120)
    owner_name: str = Field(default="", max_length=255)
    country: str = Field(default="", max_length=2)
    currency: str = Field(default="", max_length=3)
    status: SolicitationStatus = "screening"
    bid_due_date: date | None = None
    bid_validity_until: date | None = None
    bond_required_pct: Pct | None = None
    #: Report a bond this many days before it expires; empty means no reminder.
    bond_notice_days: int | None = Field(default=None, ge=1, le=365)
    opportunity_id: uuid.UUID | None = None
    tender_id: uuid.UUID | None = None
    sources: list[dict[str, Any]] = Field(default_factory=list)
    notes: str = ""


class SolicitationUpdate(PatchModel):
    REQUIRED: ClassVar = frozenset(
        {
            "title",
            "reference",
            "owner_name",
            "country",
            "currency",
            "status",
            "sources",
            "notes",
        }
    )

    title: str | None = Field(default=None, min_length=1, max_length=255)
    reference: str | None = Field(default=None, max_length=120)
    owner_name: str | None = Field(default=None, max_length=255)
    country: str | None = Field(default=None, max_length=2)
    currency: str | None = Field(default=None, max_length=3)
    status: SolicitationStatus | None = None
    bid_due_date: date | None = None
    bid_validity_until: date | None = None
    bond_required_pct: Pct | None = None
    #: Report a bond this many days before it expires; empty means no reminder.
    bond_notice_days: int | None = Field(default=None, ge=1, le=365)
    opportunity_id: uuid.UUID | None = None
    tender_id: uuid.UUID | None = None
    assigned_to: str | None = Field(default=None, max_length=36)
    sources: list[dict[str, Any]] | None = None
    notes: str | None = None


class SolicitationOut(SolicitationCreate):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    project_id: uuid.UUID | None = None
    assigned_to: str | None = None
    estimating_approved_at: date | None = None
    estimating_approved_by: str | None = None
    bid_decision: str = "pending"
    bid_decision_reason: str = ""
    bid_decided_at: date | None = None
    our_result: str = "pending"
    our_result_reason: str = ""
    created_at: datetime


class LimitWarningOut(BaseModel):
    code: str
    limit: Decimal
    amount: Decimal
    over_by: Decimal
    currency: str


class ProgramCreate(BaseModel):
    surety_name: str = Field(min_length=1, max_length=255)
    program_name: str = Field(default="", max_length=120)
    currency: Currency
    aggregate_limit: Money | None = None
    single_job_limit: Money | None = None
    capacity_confirmed_on: date | None = None
    facility_id: uuid.UUID | None = None
    notes: str = ""


class ProgramUpdate(PatchModel):
    REQUIRED: ClassVar = frozenset({"surety_name", "program_name", "notes"})

    surety_name: str | None = Field(default=None, min_length=1, max_length=255)
    program_name: str | None = Field(default=None, max_length=120)
    aggregate_limit: Money | None = None
    single_job_limit: Money | None = None
    capacity_confirmed_on: date | None = None
    facility_id: uuid.UUID | None = None
    notes: str | None = None
    #: A person's confirmation that a limit is to be lowered below what the program already carries.
    confirm_over_limit: bool = False


class ProgramOut(ProgramCreate):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    #: Set on the answer to a limit change that was confirmed.
    limit_warnings: list[LimitWarningOut] = Field(default_factory=list)


class BondCreate(BaseModel):
    solicitation_id: uuid.UUID
    program_id: uuid.UUID | None = None
    reference: str = Field(min_length=1, max_length=60)
    issuer: str = Field(default="", max_length=255)
    obligee: str = Field(default="", max_length=255)
    currency: Currency
    bid_amount: Money | None = None
    face_amount: Money | None = None
    premium: Money | None = None
    premium_covers_payment_performance: bool = False
    reserved_amount: Money | None = None
    bid_validity_until: date | None = None
    expiry_date: date | None = None
    notes: str = ""
    #: A person's confirmation that the bond is to be saved although it exceeds a surety limit.
    confirm_over_limit: bool = False


class BondUpdate(PatchModel):
    REQUIRED: ClassVar = frozenset({"issuer", "obligee", "premium_covers_payment_performance", "outcome", "notes"})

    program_id: uuid.UUID | None = None
    issuer: str | None = Field(default=None, max_length=255)
    obligee: str | None = Field(default=None, max_length=255)
    bid_amount: Money | None = None
    face_amount: Money | None = None
    premium: Money | None = None
    premium_covers_payment_performance: bool | None = None
    reserved_amount: Money | None = None
    bid_validity_until: date | None = None
    #: Accepted only when it repeats the recorded date: an expiry moves through the extension, which keeps history.
    expiry_date: date | None = None
    outcome: BondOutcome | None = None
    last_owner_followup: date | None = None
    next_followup_date: date | None = None
    notes: str | None = None
    confirm_over_limit: bool = False


class BondOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    solicitation_id: uuid.UUID
    program_id: uuid.UUID | None
    reference: str
    issuer: str
    obligee: str
    currency: str
    bid_amount: Decimal | None
    face_amount: Decimal | None
    premium: Decimal | None
    premium_covers_payment_performance: bool
    reserved_amount: Decimal | None
    bid_validity_until: date | None
    expiry_date: date | None
    extensions: list[dict[str, Any]]
    outcome: str
    release_status: str
    release_confirmed_on: date | None
    last_owner_followup: date | None
    next_followup_date: date | None
    awarded_guarantee_ids: list[str]
    notes: str
    review_flags: list[str] = Field(default_factory=list)
    #: Set on the answer to a save that was confirmed over a limit.
    limit_warnings: list[LimitWarningOut] = Field(default_factory=list)


class ExtendBond(BaseModel):
    expiry_date: date
    bid_validity_until: date | None = None
    note: str = Field(default="", max_length=500)


class ConfirmRelease(BaseModel):
    on: date | None = None


class LinkAward(BaseModel):
    guarantee_ids: list[uuid.UUID] = Field(min_length=1, max_length=20)


OfferStatus = Literal["submitted", "withdrawn", "disqualified", "rejected"]
Responsiveness = Literal["responsive", "non_responsive", "unknown"]
AmountStatus = Literal["published", "not_published", "unknown"]
Verification = Literal["unverified", "verified", "disputed"]
PriceKind = Literal["submitted", "awarded"]
OurResult = Literal["pending", "won", "lost", "not_submitted"]
DocumentKind = Literal[
    "opening_minutes",
    "bid_tab",
    "evaluation_report",
    "award_notice",
    "offer",
    "itemized_schedule",
    "cost_form",
    "other",
]


class OurResultSet(BaseModel):
    our_result: OurResult
    our_result_reason: str = Field(default="", max_length=2000)


class OutcomeLinkSet(BaseModel):
    #: An existing entry of the bid outcome ledger; empty records this result as a new entry.
    outcome_id: uuid.UUID | None = None


class DocumentCreate(BaseModel):
    offer_id: uuid.UUID | None = None
    kind: DocumentKind
    title: str = Field(default="", max_length=255)
    file_ref: str = Field(default="", max_length=500)
    published_on: date | None = None
    notes: str = ""


class DocumentOut(DocumentCreate):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    solicitation_id: uuid.UUID
    file_name: str
    mime_type: str
    file_size: int | None
    created_at: datetime


class OfferCreate(BaseModel):
    proponent_name: str = Field(min_length=1, max_length=255)
    is_ours: bool = False
    parent_offer_id: uuid.UUID | None = None
    revision_label: str = Field(default="", max_length=60)
    currency: str = Field(default="", max_length=3)
    amount: Money | None = None
    amount_status: AmountStatus | None = None
    published_rank: int | None = Field(default=None, ge=1)
    status: OfferStatus = "submitted"
    responsiveness: Responsiveness = "unknown"
    status_reason: str = ""
    source_record_id: uuid.UUID | None = None
    source_page: int | None = Field(default=None, ge=1)
    verification: Verification = "unverified"
    notes: str = ""


class OfferUpdate(PatchModel):
    REQUIRED: ClassVar = frozenset(
        {
            "proponent_name",
            "revision_label",
            "currency",
            "amount_status",
            "status",
            "responsiveness",
            "status_reason",
            "verification",
            "notes",
        }
    )

    proponent_name: str | None = Field(default=None, min_length=1, max_length=255)
    revision_label: str | None = Field(default=None, max_length=60)
    currency: str | None = Field(default=None, max_length=3)
    amount: Money | None = None
    amount_status: AmountStatus | None = None
    published_rank: int | None = Field(default=None, ge=1)
    status: OfferStatus | None = None
    responsiveness: Responsiveness | None = None
    status_reason: str | None = None
    source_record_id: uuid.UUID | None = None
    source_page: int | None = Field(default=None, ge=1)
    verification: Verification | None = None
    notes: str | None = None


class OfferOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    solicitation_id: uuid.UUID
    parent_offer_id: uuid.UUID | None
    proponent_name: str
    is_ours: bool
    revision_label: str
    currency: str
    amount: Decimal | None
    amount_status: str
    published_rank: int | None
    status: str
    responsiveness: str
    status_reason: str
    source_record_id: uuid.UUID | None
    source_page: int | None
    verification: str
    notes: str


class OfferLineCreate(BaseModel):
    lot_code: str = Field(default="", max_length=60)
    item_code: str = Field(default="", max_length=60)
    description: str = ""
    unit: str = Field(default="", max_length=20)
    quantity: Money | None = None
    unit_price: Money | None = None
    amount: Money | None = None
    currency: str = Field(default="", max_length=3)
    price_kind: PriceKind = "submitted"
    source_record_id: uuid.UUID | None = None
    source_page: int | None = Field(default=None, ge=1)
    verification: Verification = "unverified"


class OfferLineUpdate(PatchModel):
    """A sent null empties a figure: it is unknown or not published, which is not zero."""

    REQUIRED: ClassVar = frozenset(
        {"lot_code", "item_code", "description", "unit", "currency", "price_kind", "verification"}
    )

    lot_code: str | None = Field(default=None, max_length=60)
    item_code: str | None = Field(default=None, max_length=60)
    description: str | None = None
    unit: str | None = Field(default=None, max_length=20)
    quantity: Money | None = None
    unit_price: Money | None = None
    amount: Money | None = None
    currency: str | None = Field(default=None, max_length=3)
    price_kind: PriceKind | None = None
    source_record_id: uuid.UUID | None = None
    source_page: int | None = Field(default=None, ge=1)
    verification: Verification | None = None


class OfferLineOut(OfferLineCreate):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    offer_id: uuid.UUID
    line_no: int


class SheetNote(BaseModel):
    """Something the price sheet holds that was not taken over as it stands."""

    code: Literal["not_a_number", "negative", "too_long", "summary_row", "column_missing"]
    row: int | None = None
    sheet: str = ""
    #: The column or the text the note is about.
    column: str = ""
    text: str = ""


class PriceSheetOut(BaseModel):
    lines: list[OfferLineCreate]
    notes: list[SheetNote]
    #: Lines the offer already has; the imported ones are added to them.
    existing: int
    #: Filled once the lines are stored.
    document: DocumentOut | None = None


class AwardSet(BaseModel):
    lot_code: LotCode = ""
    offer_id: uuid.UUID | None = None
    awardee_name: str = Field(default="", max_length=255)
    amount: Money | None = None
    currency: str = Field(default="", max_length=3)
    awarded_on: date | None = None
    notes: str = ""


class AwardOut(AwardSet):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    solicitation_id: uuid.UUID
    lot_code: str


EstimateMethod = Literal["top_down", "bottom_up", "hybrid"]
LineKind = Literal[
    "allowance",
    "assembly",
    "labor",
    "equipment",
    "material",
    "subcontractor",
    "markup",
    "contingency",
    "bond_premium",
    "other",
]


class BidDecisionSet(BaseModel):
    decision: Literal["pending", "bid", "no_bid"]
    reason: str = Field(default="", max_length=2000)


def _zone(value: str) -> str:
    try:
        time_zone(value)
    except (KeyError, ValueError, OSError) as exc:
        raise ValueError("Unknown time zone") from exc
    return value


TimeZone = Annotated[str, Field(min_length=1, max_length=64), AfterValidator(_zone)]
RequirementKind = Literal["form", "certificate", "signature", "bid_security", "site_visit", "addendum_receipt", "other"]
RequirementStatus = Literal["open", "ready", "checked", "not_applicable"]
RequirementTitle = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]


class RequirementCreate(BaseModel):
    title: RequirementTitle
    kind: RequirementKind = "other"
    mandatory: bool = True
    due_at: AwareDatetime | None = None
    due_timezone: TimeZone = "UTC"
    responsible: str = Field(default="", max_length=255)
    file_ref: str = Field(default="", max_length=500)


class RequirementUpdate(PatchModel):
    REQUIRED: ClassVar = frozenset(
        {"title", "kind", "mandatory", "due_timezone", "responsible", "status", "reason", "file_ref"}
    )

    title: RequirementTitle | None = None
    kind: RequirementKind | None = None
    mandatory: bool | None = None
    due_at: AwareDatetime | None = None
    due_timezone: TimeZone | None = None
    responsible: str | None = Field(default=None, max_length=255)
    status: RequirementStatus | None = None
    reason: str | None = Field(default=None, max_length=2000)
    file_ref: str | None = Field(default=None, max_length=500)


class RequirementOut(RequirementCreate):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    solicitation_id: uuid.UUID
    status: str
    reason: str
    prepared_by_name: str = ""
    checked_by_name: str = ""
    overdue: bool = False
    self_checked: bool = False


class ChecklistSummary(BaseModel):
    mandatory_total: int
    mandatory_checked: int
    mandatory_left: int
    mandatory_overdue: int


class ChecklistPage(Page[RequirementOut]):
    summary: ChecklistSummary


class EventOut(BaseModel):
    """One line of the history; ``recorded_at`` is empty for a decision older than the history."""

    kind: str
    subject: str
    from_value: str
    to_value: str
    reason: str
    user_name: str
    recorded_at: datetime | None
    decided_on: date | None
    before_history: bool


class EstimateCreate(BaseModel):
    method: EstimateMethod = "hybrid"
    currency: Currency | None = None
    assumptions: str = ""
    notes: str = ""
    copy_previous: bool = True


class EstimateUpdate(PatchModel):
    REQUIRED: ClassVar = frozenset({"method", "assumptions", "notes"})

    method: EstimateMethod | None = None
    assumptions: str | None = None
    notes: str | None = None


class EstimateLineCreate(BaseModel):
    kind: LineKind = "other"
    description: str = Field(default="", max_length=2000)
    unit: str = Field(default="", max_length=20)
    quantity: Money | None = None
    unit_cost: Money | None = None
    amount: Money | None = None
    assumptions: str = ""
    attachments: list[dict[str, Any]] = Field(default_factory=list)
    wbs_code: str = Field(default="", max_length=60)
    schedule_ref: str = Field(default="", max_length=120)
    baseline_ref: str = Field(default="", max_length=120)


class EstimateLineUpdate(PatchModel):
    REQUIRED: ClassVar = frozenset(
        {
            "kind",
            "description",
            "unit",
            "assumptions",
            "attachments",
            "wbs_code",
            "schedule_ref",
            "baseline_ref",
        }
    )

    kind: LineKind | None = None
    description: str | None = Field(default=None, max_length=2000)
    unit: str | None = Field(default=None, max_length=20)
    quantity: Money | None = None
    unit_cost: Money | None = None
    amount: Money | None = None
    assumptions: str | None = None
    attachments: list[dict[str, Any]] | None = None
    wbs_code: str | None = Field(default=None, max_length=60)
    schedule_ref: str | None = Field(default=None, max_length=120)
    baseline_ref: str | None = Field(default=None, max_length=120)


class BondPremiumLine(BaseModel):
    """The bid bond whose quoted premium becomes a line of the estimate."""

    bond_id: uuid.UUID


class EstimateLineOut(EstimateLineCreate):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    estimate_id: uuid.UUID
    line_no: int
    source_bond_id: uuid.UUID | None = None
    computed_amount: Decimal | None = None


class EstimateOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    solicitation_id: uuid.UUID
    revision_no: int
    method: str
    status: str
    currency: str
    assumptions: str
    notes: str
    approved_at: date | None
    promoted_boq_id: uuid.UUID | None
    totals: dict[str, Any] = Field(default_factory=dict)


class PromoteRequest(BaseModel):
    project_id: uuid.UUID
    #: A person's confirmation that lines without a price are carried at zero.
    confirm_unpriced: bool = False
