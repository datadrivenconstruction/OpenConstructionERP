# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Requests and responses of the request workspace. Quantities and money are strings on the wire."""

from __future__ import annotations

from decimal import Decimal
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer, field_validator, model_validator

from app.core.decimal_types import FiniteDecimal
from app.modules.rfq_bidding.schemas import (
    _reject_unsafe_string,
    _serialise_decimal,
    _validate_currency_code,
    _validate_decimal,
)

#: Bounds of one save; a bill of 5,000 lines with several resources each fits.
MAX_DRAFTS = 40
MAX_LINES_PER_RFQ = 2_000
MAX_LINES_PER_PACKAGE = 50_000
MAX_PORTIONS = 100_000

WireDecimal = Annotated[Decimal, PlainSerializer(_serialise_decimal, return_type=str, when_used="json")]


class RequestRefResponse(BaseModel):
    """An RFQ or tender package that already asks for something of the bill."""

    model_config = ConfigDict(from_attributes=True)

    kind: Literal["rfq", "tender_package"]
    id: str
    title: str
    status: str


class WorkspaceComponent(BaseModel):
    """One resource of a bill line."""

    key: str
    name: str
    code: str | None = None
    category: str
    unit: str
    #: Per unit of the line, and for the whole line.
    norm: WireDecimal
    quantity: WireDecimal
    #: Cost per unit of the line; only its share of the line is used.
    cost: WireDecimal
    #: Asked for by itself. Absent when no request names this resource alone.
    requested: WireDecimal | None = None
    #: Indexes into ``requests`` of the workspace.
    requested_by: list[int] | None = None


class WorkspaceNode(BaseModel):
    """A heading or a line of the bill."""

    id: str
    parent_id: str | None = None
    ordinal: str
    description: str
    is_line: bool
    unit: str | None = None
    quantity: WireDecimal | None = None
    total: WireDecimal | None = None
    #: False for a deduction, which nobody can be asked to price.
    requestable: bool | None = None
    #: Quantity of the whole line asked for.
    requested: WireDecimal | None = None
    requested_by: list[int] | None = None
    components: list[WorkspaceComponent] | None = None


class CoverageResponse(BaseModel):
    """How much of the bill is out for prices."""

    model_config = ConfigDict(from_attributes=True)

    lines_total: int
    lines_full: int
    lines_partial: int
    lines_open: int
    lines_not_counted: int
    value_total: WireDecimal
    value_requested: WireDecimal
    value_not_counted: WireDecimal
    percent: WireDecimal
    basis: Literal["value", "lines"]


class ExcessResponse(BaseModel):
    """A quantity asked for more often than the bill holds it."""

    model_config = ConfigDict(from_attributes=True)

    position_id: str
    ordinal: str
    name: str
    resource_key: str | None = None
    unit: str
    bill_quantity: WireDecimal
    requested_quantity: WireDecimal
    requests: list[RequestRefResponse]


class WorkspaceResponse(BaseModel):
    """The bill as a tree with what is already requested of it."""

    boq_id: UUID
    boq_name: str
    project_id: UUID
    currency: str
    requests: list[RequestRefResponse]
    nodes: list[WorkspaceNode]
    coverage: CoverageResponse
    validation: dict[str, Any]


class DraftPortion(BaseModel):
    """What a request line takes from one bill line."""

    model_config = ConfigDict(extra="forbid")

    position_id: UUID
    quantity: FiniteDecimal = Field(default=Decimal("0"), ge=0)


class DraftLine(BaseModel):
    """One line of a draft: a whole bill line, or one resource out of one or more bill lines."""

    model_config = ConfigDict(extra="forbid")

    resource_key: str | None = Field(default=None, min_length=1, max_length=64)
    #: The quantity to ask for; absent means the sum of the portions.
    quantity: Decimal | None = None
    #: Empty for a resource means all the bill holds of it.
    portions: list[DraftPortion] = Field(default_factory=list, max_length=MAX_LINES_PER_PACKAGE)

    @field_validator("quantity", mode="before")
    @classmethod
    def _check_quantity(cls, v: Any) -> Decimal | None:
        return None if v is None else _validate_decimal(v, "quantity", maximum=Decimal("1e13"))

    @model_validator(mode="after")
    def _check_portions(self) -> DraftLine:
        if self.resource_key is None and len(self.portions) != 1:
            raise ValueError("A whole bill line is requested on a line of its own")
        if len({p.position_id for p in self.portions}) != len(self.portions):
            raise ValueError("A bill line can appear only once in a request line")
        return self


class DraftRequest(BaseModel):
    """One RFQ or tender package to create."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    client_id: str = Field(..., min_length=1, max_length=64)
    kind: Literal["rfq", "tender_package"]
    #: An existing request the lines are added to; absent creates a new one.
    target_id: UUID | None = None
    title: str = Field(..., min_length=1, max_length=255)
    deadline: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    currency_code: str | None = Field(default=None, max_length=10)
    #: Contacts of an RFQ. A tender package gets its bidders on its own page.
    contact_ids: list[str] = Field(default_factory=list, max_length=500)
    lines: list[DraftLine] = Field(..., min_length=1, max_length=MAX_LINES_PER_PACKAGE)

    @field_validator("title")
    @classmethod
    def _sanitize_title(cls, v: str) -> str:
        return _reject_unsafe_string(v, "title") or v

    @field_validator("currency_code")
    @classmethod
    def _normalise_currency(cls, v: str | None) -> str | None:
        return _validate_currency_code(v)

    @model_validator(mode="after")
    def _check_lines(self) -> DraftRequest:
        if self.kind == "rfq" and len(self.lines) > MAX_LINES_PER_RFQ:
            raise ValueError(f"An RFQ holds at most {MAX_LINES_PER_RFQ} lines; use a tender package or split it")
        if self.kind == "tender_package" and self.contact_ids:
            raise ValueError("contact_ids belong to an RFQ; a tender package gets its bidders on its own page")
        if self.target_id is not None and (self.contact_ids or self.deadline or self.currency_code):
            raise ValueError("Deadline, currency and contacts of an existing request are changed on its own page")
        identities = [line.resource_key or str(line.portions[0].position_id) for line in self.lines]
        if len(set(identities)) != len(identities):
            raise ValueError("A request names each bill line and each resource only once")
        return self


class WorkspaceSave(BaseModel):
    """Every draft of the workspace, created together or not at all."""

    model_config = ConfigDict(extra="forbid")

    drafts: list[DraftRequest] = Field(..., min_length=1, max_length=MAX_DRAFTS)
    #: The buyer has seen the quantities requested twice and wants them so.
    accept_excess: bool = False

    @model_validator(mode="after")
    def _check_drafts(self) -> WorkspaceSave:
        if len({d.client_id for d in self.drafts}) != len(self.drafts):
            raise ValueError("client_id must be unique")
        targets = [d.target_id for d in self.drafts if d.target_id is not None]
        if len(set(targets)) != len(targets):
            raise ValueError("Each existing request can be named only once")
        if sum(len(line.portions) for d in self.drafts for line in d.lines) > MAX_PORTIONS:
            raise ValueError(f"One save takes at most {MAX_PORTIONS} bill quantities")
        return self


class CreatedRequest(BaseModel):
    """A draft that became an RFQ or a tender package, or was added to one."""

    client_id: str
    kind: Literal["rfq", "tender_package"]
    id: UUID
    title: str
    #: True when the lines went to a request that existed before.
    added: bool = False
    #: The draft addendum that carries the lines of an issued package.
    addendum_no: int | None = None


class WorkspaceSaveResponse(BaseModel):
    """What one save created, and the coverage of the bill after it."""

    created: list[CreatedRequest]
    coverage: CoverageResponse


class RequestTarget(BaseModel):
    """An existing request that can still take more lines of the bill."""

    kind: Literal["rfq", "tender_package"]
    id: UUID
    title: str
    status: str
    #: True for an issued package: the lines wait in a draft addendum.
    via_addendum: bool


class RequestTargetListResponse(BaseModel):
    """Paginated list of the requests that can still take lines of a bill."""

    items: list[RequestTarget]
    total: int
    offset: int
    limit: int


class BudgetContract(BaseModel):
    """The share of the budget one request takes."""

    request: RequestRefResponse
    #: By the resources it covers; absent when the bill does not name them.
    nature: Literal["purchase", "service", "mixed"] | None = None
    lines: int
    amount: WireDecimal
    #: The part another request takes as well.
    shared: WireDecimal


class BudgetLineShare(BaseModel):
    """A part of a bill line that is open, or taken more than once."""

    position_id: str
    ordinal: str
    name: str
    amount: WireDecimal
    requests: list[RequestRefResponse]


class UnconvertedAmount(BaseModel):
    """Money the bill leaves out of its totals because the project has no rate for its currency."""

    currency: str
    amount: WireDecimal
    lines: int


class BudgetSplitResponse(BaseModel):
    """contracts - overlap + unassigned + not_requestable = direct_cost; plus markups = grand_total."""

    boq_id: UUID
    project_id: UUID
    currency: str
    contracts: list[BudgetContract]
    assigned: WireDecimal
    overlap: WireDecimal
    unassigned: WireDecimal
    not_requestable: WireDecimal
    direct_cost: WireDecimal
    markups_total: WireDecimal
    grand_total: WireDecimal
    #: True when the bill itself says its total is not final.
    incomplete: bool
    unconverted: list[UnconvertedAmount]
    #: The largest first, at most 100; the counts are complete.
    overlaps: list[BudgetLineShare]
    overlap_count: int
    open_lines: list[BudgetLineShare]
    open_count: int
    validation: dict[str, Any]
