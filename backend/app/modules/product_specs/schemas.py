# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Product-spec request and response schemas. Money travels as JSON strings."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer, model_validator

from app.core.decimal_types import Decimal4_3, Decimal5_2, Decimal18_4, Decimal18_6


class Page[T](BaseModel):
    """Platform list envelope."""

    items: list[T]
    total: int
    offset: int = 0
    limit: int = 0


DecimalStr = Annotated[Decimal, PlainSerializer(lambda v: str(v) if v is not None else None, return_type=str)]
SpecType = Literal["performance", "proprietary", "proprietary_or_equal", "descriptive"]
Constraint = Literal["min", "max", "equals", "in", "between", "exists"]
DerivedBasis = Literal["per_unit", "per_m2", "per_m", "per_piece", "per_perimeter"]


class RequiredParam(BaseModel):
    """One parameter a product must meet, e.g. ``thickness min 12.5 mm``."""

    name: str = Field(min_length=1, max_length=120)
    constraint: Constraint = "equals"
    value: Any = None
    unit: str = Field(default="", max_length=20)
    mandatory: bool = True
    evidence_type: str = Field(default="", max_length=40)


class DerivedRule(BaseModel):
    """An item the model does not draw, quantified from the parent: e.g. 2.6 screws per m2.

    ``component_id`` reuses an assemblies component as the recipe; its description,
    unit and factor fill any field left empty here.
    """

    derived_code: str = Field(min_length=1, max_length=64)
    description: str = Field(default="", max_length=255)
    unit: str = Field(default="", max_length=20)
    basis: DerivedBasis = "per_unit"
    factor: Decimal18_4 | None = Field(default=None, ge=0)
    waste_pct: Decimal5_2 = Field(default=Decimal("0"), ge=0, le=100)
    source: str = Field(default="", max_length=255)
    component_id: UUID | None = None


class ProductSpecCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    project_id: UUID
    code: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=255)
    classification_ref: str | None = Field(default=None, max_length=64)
    spec_type: SpecType = "performance"
    unit: str = Field(default="pcs", min_length=1, max_length=20)
    required_params: list[RequiredParam] = Field(default_factory=list)
    benchmark_unit_rate: Decimal18_4 | None = Field(default=None, ge=0)
    currency: str = Field(default="", max_length=10)
    rate_source: str | None = Field(default=None, max_length=255)
    submittal_id: UUID | None = None
    notes: str | None = Field(default=None, max_length=4000)
    position_ids: list[UUID] = Field(default_factory=list)
    derived_rules: list[DerivedRule] = Field(default_factory=list)


class ProductSpecUpdate(BaseModel):
    """Partial update. Status, approval and supplier change only through their own actions."""

    model_config = ConfigDict(str_strip_whitespace=True)

    name: str | None = Field(default=None, min_length=1, max_length=255)
    classification_ref: str | None = Field(default=None, max_length=64)
    spec_type: SpecType | None = None
    unit: str | None = Field(default=None, min_length=1, max_length=20)
    required_params: list[RequiredParam] | None = None
    benchmark_unit_rate: Decimal18_4 | None = Field(default=None, ge=0)
    currency: str | None = Field(default=None, max_length=10)
    rate_source: str | None = Field(default=None, max_length=255)
    submittal_id: UUID | None = None
    notes: str | None = Field(default=None, max_length=4000)
    derived_rules: list[DerivedRule] | None = None

    @model_validator(mode="before")
    @classmethod
    def _no_null_on_required(cls, data: Any) -> Any:
        """``null`` on a column that cannot be empty is a client error, not a crash."""
        if isinstance(data, dict):
            nulls = sorted(k for k in _NOT_NULL_FIELDS if k in data and data[k] is None)
            if nulls:
                raise ValueError(f"Fields cannot be null: {', '.join(nulls)}")
        return data


_NOT_NULL_FIELDS = frozenset({"name", "spec_type", "unit", "required_params", "currency", "derived_rules"})


class CandidateCreate(BaseModel):
    catalog_item_id: UUID
    unit_rate: Decimal18_4 | None = Field(default=None, ge=0)
    currency: str | None = Field(default=None, max_length=10)
    confidence: Decimal4_3 | None = Field(default=None, ge=0, le=1)


class CandidateReject(BaseModel):
    reason: str = Field(min_length=1, max_length=2000)


class ApproveRequest(BaseModel):
    candidate_id: UUID
    override_reason: str | None = Field(default=None, max_length=2000)
    change_reason: str | None = Field(default=None, max_length=2000)
    # Spec-currency units per one candidate-currency unit; required when the currencies differ.
    fx_rate: Decimal18_6 | None = Field(default=None, gt=0)
    fx_source: str | None = Field(default=None, max_length=255)


class SendForApprovalRequest(BaseModel):
    candidate_id: UUID


class ClientApprovalRequest(BaseModel):
    reference: str = Field(min_length=1, max_length=255)


class EvidenceCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    evidence_type: str = Field(min_length=1, max_length=40)
    ref: str = Field(default="", max_length=255)
    issuer: str | None = Field(default=None, max_length=255)
    valid_until: date | None = None
    attachment_id: UUID | None = None


class EvidenceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    candidate_id: UUID
    evidence_type: str
    ref: str
    issuer: str | None = None
    valid_until: date | None = None
    attachment_id: UUID | None = None
    created_at: datetime


class ProductSpecSettings(BaseModel):
    """Per-project settings, kept in the project's metadata under ``product_specs``."""

    price_unconfirmed_at_benchmark: bool = True
    cutoff_stage: Literal["concept", "design", "tender", "construction", "handover"] = "tender"
    client_approval_threshold_pct: Decimal5_2 = Field(default=Decimal("3"), ge=0, le=100)
    public_procurement: bool = False


class DerivedLine(BaseModel):
    derived_code: str
    description: str = ""
    unit: str = ""
    basis: str = "per_unit"
    factor: str | None = None
    waste_pct: str = "0"
    source: str = ""
    component_id: UUID | None = None
    quantity: str | None = None
    applied: bool = False


class DerivedLinesResponse(BaseModel):
    spec_id: UUID
    parent_quantity: str
    lines: list[DerivedLine]


class PositionLinkRequest(BaseModel):
    position_ids: list[UUID] = Field(min_length=1, max_length=500)


class CandidateResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    spec_id: UUID
    catalog_item_id: UUID | None = None
    item_sku: str
    item_name: str
    unit_rate: DecimalStr | None = None
    currency: str
    compliance: dict[str, Any] = Field(default_factory=dict)
    confidence: DecimalStr | None = None
    added_by: str | None = None
    decision: str
    decision_reason: str | None = None
    decided_by: str | None = None
    decided_at: datetime | None = None
    evidence: list[EvidenceResponse] = Field(default_factory=list)
    missing_evidence: list[str] = Field(default_factory=list)
    created_at: datetime


class ProductSpecResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    project_id: UUID
    code: str
    name: str
    classification_ref: str | None = None
    spec_type: str = "performance"
    unit: str
    required_params: list[dict[str, Any]] = Field(default_factory=list)
    benchmark_unit_rate: DecimalStr | None = None
    currency: str
    rate_source: str | None = None
    status: str
    approved_item_id: UUID | None = None
    approved_candidate_id: UUID | None = None
    approved_unit_rate: DecimalStr | None = None
    approved_by: str | None = None
    approved_at: datetime | None = None
    override_reason: str | None = None
    submittal_id: UUID | None = None
    notes: str | None = None
    position_ids: list[UUID] = Field(default_factory=list)
    candidates: list[CandidateResponse] = Field(default_factory=list)
    allowance_id: UUID | None = None
    derived_rules: list[dict[str, Any]] = Field(default_factory=list)
    client_approval: str | None = None
    client_approval_ref: str | None = None
    created_at: datetime
    updated_at: datetime


class SpecEventResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    action: str
    from_item_id: UUID | None = None
    to_item_id: UUID | None = None
    unit_rate: DecimalStr | None = None
    reason: str | None = None
    actor_id: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class ExposureBucket(BaseModel):
    currency: str
    unconfirmed_count: int
    unconfirmed_at_benchmark: DecimalStr
    unpriced_count: int
    approved_count: int
    approved_cost: DecimalStr
    approved_at_benchmark: DecimalStr
    variance: DecimalStr
    swap_variance: DecimalStr = Decimal("0")
    allowance_held: DecimalStr = Decimal("0")
    allowance_drawn: DecimalStr = Decimal("0")


class ExposureResponse(BaseModel):
    project_id: UUID
    status_counts: dict[str, int]
    by_currency: list[ExposureBucket]


class DerivedComponent(BaseModel):
    component_id: UUID | None = None
    description: str
    resource_type: str | None = None
    unit: str
    quantity: str
    quantity_formula: str | None = None
    factor: str = "1"


class DerivedPosition(BaseModel):
    position_id: UUID
    ordinal: str
    description: str
    unit: str
    quantity: str
    assembly_id: UUID | None = None
    components: list[DerivedComponent] = Field(default_factory=list)
    spec_codes: list[str] = Field(default_factory=list)


class DerivedItemsResponse(BaseModel):
    element_id: UUID
    positions: list[DerivedPosition]


class ParentElementsResponse(BaseModel):
    element_ids: list[UUID]
    stable_ids: list[str]
