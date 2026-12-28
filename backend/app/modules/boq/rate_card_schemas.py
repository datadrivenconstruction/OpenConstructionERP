# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Request and response bodies of the rate card routes."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.decimal_types import FiniteDecimal

CardCategory = Literal["bond", "insurance", "overhead", "other"]


class RateBand(BaseModel):
    """One tier: the part of the base up to ``up_to`` is charged at ``percentage``."""

    up_to: FiniteDecimal | None = Field(default=None, gt=0)
    percentage: FiniteDecimal = Field(..., ge=0, lt=100)


class RateCardBody(BaseModel):
    """Everything a person enters on a card. Used to create and to replace a draft."""

    model_config = ConfigDict(str_strip_whitespace=True)

    name: str = Field(..., min_length=1, max_length=255)
    issuer: str = Field(default="", max_length=255)
    source: str = Field(default="", max_length=500)
    category: CardCategory = "bond"
    currency: str = Field(..., pattern=r"^[A-Za-z]{3}$")
    valid_from: date
    valid_to: date | None = None
    bands: list[RateBand] = Field(..., min_length=1, max_length=50)
    rounding_step: FiniteDecimal | None = Field(default=None, gt=0)
    minimum_amount: FiniteDecimal | None = Field(default=None, gt=0)
    notes: str = Field(default="", max_length=5000)

    @field_validator("currency", mode="after")
    @classmethod
    def _upper(cls, value: str) -> str:
        return value.upper()

    @model_validator(mode="after")
    def _tiers_and_dates(self) -> RateCardBody:
        limits = [band.up_to for band in self.bands]
        closed = [limit for limit in limits if limit is not None]
        if any(limit is None for limit in limits[:-1]) or any(
            later <= earlier for earlier, later in zip(closed, closed[1:], strict=False)
        ):
            raise ValueError("tier limits must rise, and only the last tier may be open")
        if self.valid_to is not None and self.valid_to < self.valid_from:
            raise ValueError("valid_to must not be before valid_from")
        return self


class RateCardVersionCreate(BaseModel):
    """Start a new version of a card from an existing one."""

    valid_from: date
    valid_to: date | None = None

    @model_validator(mode="after")
    def _dates(self) -> RateCardVersionCreate:
        if self.valid_to is not None and self.valid_to < self.valid_from:
            raise ValueError("valid_to must not be before valid_from")
        return self


class RateCardResponse(BaseModel):
    """One version of a rate card."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    family_id: UUID
    version: int
    name: str
    issuer: str
    source: str
    category: str
    currency: str
    valid_from: date
    valid_to: date | None
    bands: list[dict[str, str | None]]
    rounding_step: str
    minimum_amount: str
    notes: str
    status: str
    reviewed_at: datetime | None
    #: Whether this is the version to use on the requested day.
    in_force: bool = False


class RateCardList(BaseModel):
    """Cards of the company, and what the caller may do with them."""

    items: list[RateCardResponse]
    can_edit: bool
    can_review: bool


class RateCardApply(BaseModel):
    """Put a card on a bill, as a new line or on an existing one."""

    card_id: UUID
    #: Replace the rates of this markup line; left out, a line is added.
    markup_id: UUID | None = None
    apply_to: Literal["direct_cost", "cumulative", "final_price"] = "final_price"
    #: The day the rates are read for; today when left out.
    on_date: date | None = None


def plain(value: Decimal | None) -> str:
    """A decimal as plain text without an exponent; blank when there is none."""
    if value is None:
        return ""
    text = format(value, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text
