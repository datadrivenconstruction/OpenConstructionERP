# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Solicitation, surety program and pursuit bond schemas."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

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
Pct = Annotated[Decimal, Field(ge=0, le=100, max_digits=7, decimal_places=4)]

SolicitationStatus = Literal["screening", "estimating", "submitted", "awarded", "lost", "no_bid", "cancelled"]
BondOutcome = Literal["pending", "awarded_us", "lost", "no_award", "cancelled"]
ReleaseStatus = Literal["held", "release_requested", "released_confirmed"]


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
    opportunity_id: uuid.UUID | None = None
    tender_id: uuid.UUID | None = None
    sources: list[dict[str, Any]] = Field(default_factory=list)
    notes: str = ""


class SolicitationUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=255)
    reference: str | None = Field(default=None, max_length=120)
    owner_name: str | None = Field(default=None, max_length=255)
    country: str | None = Field(default=None, max_length=2)
    currency: str | None = Field(default=None, max_length=3)
    status: SolicitationStatus | None = None
    bid_due_date: date | None = None
    bid_validity_until: date | None = None
    bond_required_pct: Pct | None = None
    opportunity_id: uuid.UUID | None = None
    tender_id: uuid.UUID | None = None
    sources: list[dict[str, Any]] | None = None
    notes: str | None = None


class SolicitationOut(SolicitationCreate):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    project_id: uuid.UUID | None = None
    created_at: datetime


class ProgramCreate(BaseModel):
    surety_name: str = Field(min_length=1, max_length=255)
    program_name: str = Field(default="", max_length=120)
    currency: Currency
    aggregate_limit: Money | None = None
    single_job_limit: Money | None = None
    capacity_confirmed_on: date | None = None
    facility_id: uuid.UUID | None = None
    notes: str = ""


class ProgramUpdate(BaseModel):
    surety_name: str | None = Field(default=None, min_length=1, max_length=255)
    program_name: str | None = Field(default=None, max_length=120)
    aggregate_limit: Money | None = None
    single_job_limit: Money | None = None
    capacity_confirmed_on: date | None = None
    facility_id: uuid.UUID | None = None
    notes: str | None = None


class ProgramOut(ProgramCreate):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID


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


class BondUpdate(BaseModel):
    program_id: uuid.UUID | None = None
    issuer: str | None = Field(default=None, max_length=255)
    obligee: str | None = Field(default=None, max_length=255)
    bid_amount: Money | None = None
    face_amount: Money | None = None
    premium: Money | None = None
    premium_covers_payment_performance: bool | None = None
    reserved_amount: Money | None = None
    bid_validity_until: date | None = None
    expiry_date: date | None = None
    outcome: BondOutcome | None = None
    last_owner_followup: date | None = None
    next_followup_date: date | None = None
    notes: str | None = None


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


class ExtendBond(BaseModel):
    expiry_date: date
    bid_validity_until: date | None = None
    note: str = Field(default="", max_length=500)


class ConfirmRelease(BaseModel):
    on: date | None = None


class LinkAward(BaseModel):
    guarantee_ids: list[uuid.UUID] = Field(min_length=1, max_length=20)
