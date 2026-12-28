# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Local charges request and response schemas. Money and rates travel as decimal strings."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

from app.modules.local_charges.charge_math import normalise

Method = Literal["flat", "whole_base", "marginal", "fixed"]
BaseCode = Literal["construction_cost", "contract_value", "gross_receipts", "taxable_sales"]
Money = Annotated[Decimal, Field(ge=0, max_digits=18, decimal_places=4)]
Rate = Annotated[Decimal, Field(ge=0, le=100, max_digits=12, decimal_places=6)]
Country = Annotated[str, StringConstraints(strip_whitespace=True, to_upper=True, pattern=r"^[A-Za-z]{2}$")]
Currency = Annotated[str, StringConstraints(strip_whitespace=True, to_upper=True, pattern=r"^[A-Za-z]{3}$")]
Exemption = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


def _text(limit: int) -> Any:
    return Annotated[str, StringConstraints(strip_whitespace=True, max_length=limit)]


class Page[T](BaseModel):
    """Platform list envelope."""

    items: list[T]
    total: int
    offset: int = 0
    limit: int = 0


class BracketIn(BaseModel):
    """A rate up to and including ``up_to``; empty ``up_to`` is the open top bracket."""

    up_to: Money | None = None
    rate_pct: Rate | None = None


class PlaceIn(BaseModel):
    country: Country
    region: _text(120) = ""
    municipality: _text(160) = ""


class RuleContent(BaseModel):
    """What a version says. It may be incomplete: gaps are reported and block the review, not the saving."""

    base: BaseCode
    currency: Currency
    method: Method | None = None
    rate_pct: Rate | None = None
    fixed_amount: Money | None = None
    brackets: list[BracketIn] = Field(default_factory=list, max_length=50)
    exempt_amount: Money | None = None
    minimum: Money | None = None
    maximum: Money | None = None
    exemptions: list[Exemption] = Field(default_factory=list, max_length=50)
    valid_from: date
    valid_until: date | None = None
    source_title: _text(500) = ""
    source_article: _text(200) = ""
    source_url: _text(1000) = ""
    notes: _text(5000) = ""

    @field_validator("source_url")
    @classmethod
    def _web_link(cls, value: str) -> str:
        if value and not value.lower().startswith(("https://", "http://")):
            raise ValueError("The link must start with https:// or http://")
        return value

    @model_validator(mode="after")
    def _consistent(self) -> RuleContent:
        if self.valid_until is not None and self.valid_until < self.valid_from:
            raise ValueError("valid_until is before valid_from")
        if self.minimum is not None and self.maximum is not None and self.minimum > self.maximum:
            raise ValueError("The minimum is above the maximum")
        # Figures of another method would sit in the row unread and mislead whoever opens it.
        if self.method is not None:
            if self.method != "flat" and self.rate_pct is not None:
                raise ValueError("rate_pct belongs to the flat method")
            if self.method != "fixed" and self.fixed_amount is not None:
                raise ValueError("fixed_amount belongs to the fixed method")
            if self.method in ("flat", "fixed") and self.brackets:
                raise ValueError("Brackets belong to the whole_base and marginal methods")
            if self.method == "fixed" and any(v is not None for v in (self.exempt_amount, self.minimum, self.maximum)):
                raise ValueError("A fixed charge has no exempt amount, minimum or maximum")
        return self


class RuleCreate(PlaceIn, RuleContent):
    """The first version of a charge. ``charge_code`` follows from the name unless a pack gave one."""

    charge_name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    charge_code: _text(80) = ""

    @model_validator(mode="after")
    def _code(self) -> RuleCreate:
        self.charge_code = normalise(self.charge_code or self.charge_name, "_")[:80]
        if not self.charge_code:
            raise ValueError("The charge name needs at least one letter or digit")
        return self


class RuleResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    chain_id: UUID
    version: int
    supersedes_id: UUID | None
    country: str
    region: str
    municipality: str
    charge_code: str
    charge_name: str
    base: str
    currency: str
    method: str | None
    rate_pct: Decimal | None
    fixed_amount: Decimal | None
    brackets: list[BracketIn]
    exempt_amount: Decimal | None
    minimum: Decimal | None
    maximum: Decimal | None
    exemptions: list[str]
    valid_from: date
    valid_until: date | None
    source_title: str
    source_article: str
    source_url: str
    notes: str
    created_at: datetime
    entered_by: str | None
    reviewed_by: str | None
    reviewed_at: datetime | None
    withdrawn_at: datetime | None
    withdrawn_reason: str | None
    entered_by_name: str | None = None
    reviewed_by_name: str | None = None
    # in_force, upcoming, unreviewed, expired, replaced or withdrawn, on the day the list was asked for.
    state: str = "unreviewed"
    issues: list[str] = Field(default_factory=list)


class ChargeResponse(BaseModel):
    """One charge in one place: the version to look at first, then every version, newest first."""

    chain_id: UUID
    current: RuleResponse
    versions: list[RuleResponse]


class WithdrawRequest(BaseModel):
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=2000)]


class ChargeName(BaseModel):
    code: str
    name: str
    base: str | None = None


class ChargeNames(BaseModel):
    """What to offer for a country: names, and the bases that any version of its rules uses."""

    names: list[ChargeName]
    bases: list[str]


class CalculateRequest(PlaceIn):
    on: date
    currency: Currency
    bases: dict[BaseCode, Money] = Field(default_factory=dict)
    exemptions: list[Exemption] = Field(default_factory=list, max_length=50)


class CalculationCreate(CalculateRequest):
    project_id: UUID


class CalculationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    project_id: UUID
    country: str
    region: str
    municipality: str
    on_date: date
    currency: str
    bases: dict[str, str]
    exemptions: list[str]
    charges: list[dict[str, Any]]
    total: Decimal
    provisional_total: Decimal
    complete: bool
    created_at: datetime
    created_by: str | None
    # The rules for that place and day have changed since; the saved figures stay as they are.
    outdated: bool = False
