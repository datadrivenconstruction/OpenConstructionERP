# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠Change Order Pydantic schemas - request/response models.

Defines create, update, and response schemas for change orders and their items.
Monetary values (cost_impact, cost_delta, quantities, rates) are exposed as
canonical decimal *strings* on the wire (matching the ``finance`` module
contract) and stored as ``String(50)`` in the SQLite-compatible models.
Floats are deliberately avoided to prevent silent binary-rounding loss on
money values.
"""

from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.modules.changeorders.intl import REASON_CATEGORY_PATTERN, VARIATION_TYPE_PATTERN

# Bound ints at PostgreSQL INT4 max - anything above is clearly bad input and
# would overflow the underlying column.
_INT32_MAX = 2_147_483_647

# Upper bound for money fields. Far above any realistic construction amount in
# any currency, yet well within Decimal's default 28-digit precision so the
# downstream quantize() in the service never raises InvalidOperation on an
# otherwise-"valid" huge input (e.g. '1e1000'), which would surface as a 500.
_MONEY_MAX = Decimal("1e15")


def _validate_decimal(v: str, field_name: str = "value") -> str:
    """Validate that a string is a valid decimal number (allows negative - CO
    cost impacts can be credits)."""
    try:
        d = Decimal(v)
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError(f"Invalid decimal value for {field_name}: {v!r}") from exc
    if not d.is_finite():
        raise ValueError(f"{field_name} must be a finite number (no NaN/Infinity), got {v!r}")
    if abs(d) >= _MONEY_MAX:
        raise ValueError(f"{field_name} is outside the supported range, got {v!r}")
    return v


def _validate_non_negative_decimal(v: str, field_name: str = "value") -> str:
    """Validate that a string is a valid non-negative decimal number."""
    try:
        d = Decimal(v)
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError(f"Invalid decimal value for {field_name}: {v!r}") from exc
    if not d.is_finite():
        raise ValueError(f"{field_name} must be a finite number (no NaN/Infinity), got {v!r}")
    if abs(d) >= _MONEY_MAX:
        raise ValueError(f"{field_name} is outside the supported range, got {v!r}")
    if d < 0:
        raise ValueError(f"{field_name} must be non-negative, got {v!r}")
    return v


def _decimal_to_str(v: object) -> object:
    """Response-side coercion: turn ORM ``Decimal`` / numeric values into
    canonical strings. Non-Decimal, non-numeric inputs pass through untouched."""
    if isinstance(v, Decimal):
        return format(v, "f")
    if isinstance(v, (int, float)):
        return format(Decimal(str(v)), "f")
    return v


# ── Change Order schemas ─────────────────────────────────────────────────────


class StandalonePreflightRow(BaseModel):
    """One active variation order shown before a standalone change order is saved."""

    id: UUID
    code: str
    title: str = ""
    status: str
    linked_change_order_id: UUID | None = None
    linked_change_order_status: str | None = None
    can_link: bool = True


class StandalonePreflightResponse(BaseModel):
    """Every active variation order on the project; the list is never paged."""

    items: list[StandalonePreflightRow]
    total: int
    offset: int = 0
    limit: int = 50


class ChangeOrderCreate(BaseModel):
    """Create a new change order."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="ignore")

    project_id: UUID
    title: str = Field(..., min_length=1, max_length=255)
    description: str = Field(default="", max_length=5000)
    reason_category: str = Field(
        default="client_request",
        pattern=REASON_CATEGORY_PATTERN,
    )
    # Which instrument this is, as against ``reason_category``, which is why it
    # exists. Optional and null by default: a change order is often raised
    # before anyone has decided whether it will be settled as an instructed
    # change, a signed site record or a claim, and forcing that choice at
    # creation would make the field a guess rather than a record.
    variation_type: str | None = Field(
        default=None,
        pattern=VARIATION_TYPE_PATTERN,
    )
    schedule_impact_days: int = Field(default=0, ge=0, le=_INT32_MAX)
    # Empty when the caller does not specify one - the service resolves it
    # from the project's currency. NEVER default to a literal "EUR" here
    # (task #217): that silently mis-stamps non-Eurozone projects.
    currency: str = Field(default="", max_length=10)
    # BUG-385: cost_impact was silently dropped at create time because
    # it wasn't on the schema. Accept it here for the common manual-entry
    # case; when line items are added ``add_item`` will still recompute.
    cost_impact: str | None = Field(
        default=None,
        max_length=50,
        description="Optional initial cost impact (signed decimal string, e.g. '1250.50'). Recomputed from items when items are added.",
    )
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("cost_impact")
    @classmethod
    def _check_cost_impact(cls, v: str | None) -> str | None:
        # Reject NaN/Infinity/garbage so one bad CO cannot poison the
        # project-wide cost rollup (which sums every CO's cost_impact).
        if v is None:
            return v
        return _validate_decimal(v, "cost_impact")


class CommitmentAllocation(BaseModel):
    """The part of a change order that raises one purchase order or subcontract agreement."""

    kind: Literal["purchase_order", "subcontract"]
    id: UUID
    amount: str = Field(..., pattern=r"^-?\d+(\.\d+)?$", max_length=50)


class ChangeOrderUpdate(BaseModel):
    """Partial update for a change order.

    Status transitions must go through the dedicated action endpoints
    (``/submit``, ``/approve``, ``/reject``). Sending ``status`` here
    returns 422 instead of silently ignoring it - the silent-ignore
    behaviour was :bug:`385` and made the whole CO workflow look
    non-functional.
    """

    model_config = ConfigDict(str_strip_whitespace=True, extra="ignore")

    title: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=5000)
    reason_category: str | None = Field(
        default=None,
        pattern=REASON_CATEGORY_PATTERN,
    )
    variation_type: str | None = Field(
        default=None,
        pattern=VARIATION_TYPE_PATTERN,
    )
    schedule_impact_days: int | None = Field(default=None, ge=0, le=_INT32_MAX)
    currency: str | None = Field(default=None, max_length=10)
    cost_impact: str | None = Field(default=None, max_length=50)
    metadata: dict[str, Any] | None = None
    # T3: commitment / RFI links are mutable while the CO is in draft.
    linked_po_ids: list[UUID] | None = Field(default=None, max_length=50)
    linked_rfi_ids: list[UUID] | None = Field(default=None, max_length=50)
    # The share of the amount that raises each commitment; must add up to the amount.
    commitment_allocations: list[CommitmentAllocation] | None = Field(default=None, max_length=50)
    ball_in_court: str | None = Field(default=None, max_length=36)
    response_due_date: str | None = Field(default=None, max_length=40)
    status: str | None = Field(
        default=None,
        description="Reserved - use /submit, /approve, /reject to change status.",
    )

    @field_validator("status")
    @classmethod
    def _reject_status_in_patch(cls, v: str | None) -> str | None:
        if v is not None:
            raise ValueError(
                "Status cannot be changed via PATCH. Use POST /changeorders/{id}/submit, /approve, or /reject."
            )
        return v

    @field_validator("cost_impact")
    @classmethod
    def _check_cost_impact(cls, v: str | None) -> str | None:
        if v is None:
            return v
        return _validate_decimal(v, "cost_impact")


class ExternalApprovalRequest(BaseModel):
    """An approval given outside the platform, as the evidence states it.

    The date and the party are optional here on purpose: the rule set reports a
    missing one in the caller's language.
    """

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    approved_on: date | None = None
    effective_on: date | None = None
    reference: str = Field(default="", max_length=255)
    party: str = Field(default="", max_length=255)
    evidence_document_ids: list[UUID] = Field(default_factory=list, max_length=50)
    no_evidence_reason: str = Field(default="", max_length=2000)
    #: The caller has seen that the original date is in a certified or closed period.
    confirm_closed_period: bool = False
    boq_id: UUID | None = None


class ExternalApproval(BaseModel):
    """The outside approval of a recorded change order, with who recorded it and when."""

    approved_on: date
    effective_on: date | None = None
    reference: str = ""
    party: str = ""
    documents: list[dict[str, str]] = Field(default_factory=list)
    no_evidence_reason: str = ""
    recorded_by: str | None = None
    recorded_by_name: str | None = None
    recorded_at: datetime | None = None
    confirmed_closed_periods: list[dict[str, str]] = Field(default_factory=list)


class ChangeOrderItemResponse(BaseModel):
    """Change order item returned from the API."""

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: UUID
    change_order_id: UUID
    description: str
    change_type: str
    original_quantity: str = "0"
    new_quantity: str = "0"
    original_rate: str = "0"
    new_rate: str = "0"
    cost_delta: str = "0"
    unit: str
    sort_order: int
    # The account the item's money is costed on, and where it came from:
    # contract_line, position, contract or manual (see costmodel.inheritance).
    cost_line_id: UUID | None = None
    cost_line_source: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict, validation_alias="metadata_")
    # Non-blocking findings of the changeorders rule set from the write that produced this record.
    validation_warnings: list[dict[str, Any]] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime

    _coerce_decimal = field_validator(
        "original_quantity",
        "new_quantity",
        "original_rate",
        "new_rate",
        "cost_delta",
        mode="before",
    )(lambda cls, v: _decimal_to_str(v))


class ChangeOrderResponse(BaseModel):
    """Change order returned from the API."""

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: UUID
    project_id: UUID
    code: str
    title: str
    description: str
    reason_category: str
    #: Null while nobody has decided which instrument settles this order.
    variation_type: str | None = None
    status: str
    submitted_by: str | None = None
    #: Who ``submitted_by`` names, when it carries a contact or user id rather
    #: than a name someone typed. Null when the raw value is already a name,
    #: when it points at nobody, and when contacts is not installed. A null
    #: here never means the order was not submitted - the raw column says that.
    submitted_by_name: str | None = None
    approved_by: str | None = None
    #: Who ``approved_by`` names - same rule as ``submitted_by_name``.
    approved_by_name: str | None = None
    # BUG-351: rejection writes its own dedicated columns (never reuses
    # ``approved_*``). Exposing them on the wire lets the UI render an honest
    # "Rejected by X on DATE" card. A CO rejected straight from 'submitted'
    # sets only ``rejected_*`` - without these fields the rejection was
    # invisible to users.
    rejected_by: str | None = None
    #: Who ``rejected_by`` names - same rule as ``submitted_by_name``.
    rejected_by_name: str | None = None
    submitted_at: str | None = None
    approved_at: str | None = None
    rejected_at: str | None = None
    #: Set when the order was approved outside the platform and only recorded here.
    external_approval: ExternalApproval | None = None
    cost_impact: str = "0"
    schedule_impact_days: int = 0
    currency: str
    metadata: dict[str, Any] = Field(default_factory=dict, validation_alias="metadata_")
    # Non-blocking findings of the changeorders rule set from the write that produced this record.
    validation_warnings: list[dict[str, Any]] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime
    item_count: int = 0

    _coerce_decimal = field_validator("cost_impact", mode="before")(lambda cls, v: _decimal_to_str(v))
    # T3: construction management platform style commitment / RFI links + approval-chain cursor.
    # Normalised to ``[]`` on read so legacy COs that pre-date v3082
    # (where the columns are physically NULL) still serialize cleanly.
    linked_po_ids: list[str] = Field(default_factory=list)
    linked_rfi_ids: list[str] = Field(default_factory=list)
    commitment_allocations: list[dict[str, str]] = Field(default_factory=list)

    _null_list_is_empty = field_validator("linked_po_ids", "linked_rfi_ids", "commitment_allocations", mode="before")(
        lambda cls, v: [] if v is None else v
    )
    current_approval_step: int | None = None
    ball_in_court: str | None = None
    response_due_date: str | None = None


class ChangeOrderWithItems(ChangeOrderResponse):
    """Change order response including all line items."""

    items: list[ChangeOrderItemResponse] = []


# ── Item schemas ─────────────────────────────────────────────────────────────


class ChangeOrderItemCreate(BaseModel):
    """Create a new change order item."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="ignore")

    description: str = Field(..., min_length=1, max_length=5000)
    change_type: str = Field(
        default="modified",
        pattern=r"^(added|removed|modified)$",
    )
    original_quantity: str = Field(default="0", max_length=50)
    new_quantity: str = Field(default="0", max_length=50)
    original_rate: str = Field(default="0", max_length=50)
    new_rate: str = Field(default="0", max_length=50)
    unit: str = Field(default="", max_length=20)
    sort_order: int = Field(default=0, ge=0, le=_INT32_MAX)
    metadata: dict[str, Any] = Field(default_factory=dict)
    # Leave empty to inherit the account; a line outside what the item
    # inherits needs a reason.
    cost_line_id: UUID | None = None
    cost_line_reason: str | None = Field(default=None, max_length=2000)

    _coerce_in = field_validator(
        "original_quantity",
        "new_quantity",
        "original_rate",
        "new_rate",
        mode="before",
    )(lambda cls, v: _decimal_to_str(v))

    @field_validator("original_quantity", "new_quantity", "original_rate", "new_rate")
    @classmethod
    def _check_non_negative_decimal(cls, v: str) -> str:
        return _validate_non_negative_decimal(v)


class ChangeOrderItemUpdate(BaseModel):
    """Partial update for a change order item."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="ignore")

    description: str | None = Field(default=None, min_length=1, max_length=5000)
    change_type: str | None = Field(
        default=None,
        pattern=r"^(added|removed|modified)$",
    )
    original_quantity: str | None = Field(default=None, max_length=50)
    new_quantity: str | None = Field(default=None, max_length=50)
    original_rate: str | None = Field(default=None, max_length=50)
    new_rate: str | None = Field(default=None, max_length=50)
    unit: str | None = Field(default=None, max_length=20)
    sort_order: int | None = Field(default=None, ge=0, le=_INT32_MAX)
    metadata: dict[str, Any] | None = None
    # Sent (even as null) to choose the account again: null inherits.
    cost_line_id: UUID | None = None
    cost_line_reason: str | None = Field(default=None, max_length=2000)

    _coerce_in = field_validator(
        "original_quantity",
        "new_quantity",
        "original_rate",
        "new_rate",
        mode="before",
    )(lambda cls, v: _decimal_to_str(v))

    @field_validator("original_quantity", "new_quantity", "original_rate", "new_rate")
    @classmethod
    def _check_non_negative_decimal(cls, v: str | None) -> str | None:
        if v is None:
            return v
        return _validate_non_negative_decimal(v)


# ── Approval-chain schemas (T3 - construction management platform style multi-step approval) ──


class ApprovalStartRequest(BaseModel):
    """Start a multi-step approval chain on a change order.

    ``approver_user_ids`` is the ordered list of approvers (step 1 acts
    first, then step 2, etc.). Duplicates are allowed in case the same
    user must sign off twice at different stages; the service enforces
    a minimum of one approver.
    """

    model_config = ConfigDict(str_strip_whitespace=True, extra="ignore")

    approver_user_ids: list[UUID] = Field(..., min_length=1, max_length=20)


class ApprovalAdvanceRequest(BaseModel):
    """Record the current approver's decision on a chain step."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="ignore")

    decision: str = Field(..., pattern=r"^(approved|rejected)$")
    comments: str | None = Field(default=None, max_length=2000)
    #: Bill of quantities the approved scope is written into. Only read on the
    #: final step, where the chain hands over to the same writeback the
    #: single-step approval performs. Without it a project holding several
    #: unlocked bills would refuse the last approver a question they had no
    #: field to answer.
    boq_id: UUID | None = Field(default=None)


class ApprovalRow(BaseModel):
    """One row in a change order's approval chain."""

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: UUID
    change_order_id: UUID
    step_order: int
    approver_user_id: UUID | None = None
    decision: str
    decided_at: datetime | None = None
    comments: str | None = None
    created_at: datetime


# ── Summary schema ───────────────────────────────────────────────────────────


class ChangeOrderSummary(BaseModel):
    """Aggregated change order stats for a project."""

    total: int = 0
    total_orders: int = 0
    by_status: dict[str, int] = Field(default_factory=dict)
    by_type: dict[str, int] = Field(default_factory=dict)
    draft_count: int = 0
    submitted_count: int = 0
    approved_count: int = 0
    rejected_count: int = 0
    total_approved_amount: str = "0"
    total_cost_impact: str = "0"
    total_time_impact_days: int = 0
    total_schedule_impact_days: int = 0
    # The project's BASE currency - the only currency ``total_cost_impact`` /
    # ``total_approved_amount`` are expressed in. Empty only when the project
    # carries no currency - never a literal "EUR" (task #217).
    currency: str = ""
    # Approved change orders priced in a FOREIGN currency that has no FX rate
    # in ``Project.fx_rates`` are excluded from the base-currency total (money
    # rule: never blend currencies without conversion) and surfaced here,
    # grouped by their own ISO code as decimal strings, e.g. {"USD": "5000.00"}.
    unconverted_by_currency: dict[str, str] = Field(default_factory=dict)

    _coerce_decimal = field_validator("total_approved_amount", "total_cost_impact", mode="before")(
        lambda cls, v: _decimal_to_str(v)
    )


# ── What-If impact simulator (TOP-30 #11) ────────────────────────────────────


class SimulateImpactRequest(BaseModel):
    """Run a what-if impact projection for a change order.

    Both fields are optional overrides: when omitted the simulator uses the
    change order's own stored ``cost_impact`` / ``schedule_impact_days`` so a
    plain ``POST`` with an empty body forecasts the order exactly as it stands.
    Supplying a value lets the user explore "what if this CO were worth X / ran
    Y days longer" before committing to it. Nothing is persisted by a simulate
    call - it is a read-only projection.
    """

    model_config = ConfigDict(str_strip_whitespace=True, extra="ignore")

    cost_impact: str | None = Field(
        default=None,
        max_length=50,
        description="Optional signed decimal override for the CO cost impact, in the CO's own currency.",
    )
    schedule_impact_days: int | None = Field(
        default=None,
        ge=0,
        le=_INT32_MAX,
        description="Optional override for the number of calendar days this CO adds to the programme.",
    )

    @field_validator("cost_impact")
    @classmethod
    def _check_decimal(cls, v: str | None) -> str | None:
        if v is None:
            return v
        return _validate_decimal(v, "cost_impact")


class ImpactCost(BaseModel):
    """Cost side of an impact projection, all in the project base currency."""

    budget_before: str = "0"
    budget_after: str = "0"
    delta: str = "0"
    pct_of_budget: float = 0.0


class ImpactSchedule(BaseModel):
    """Schedule side of an impact projection."""

    current_end_date: str | None = None
    projected_end_date: str | None = None
    days_added: int = 0
    finish_moves: bool = False


class ImpactEVM(BaseModel):
    """Earned-value projection before and after the change order is applied."""

    bac_before: str = "0"
    bac_after: str = "0"
    eac_before: str = "0"
    eac_after: str = "0"
    vac_before: str = "0"
    vac_after: str = "0"
    spi: str = "0"
    cpi: str = "0"


class ImpactBOQ(BaseModel):
    """Preview of what approving the CO would write into the project BOQ."""

    item_count: int = 0
    sections_added: int = 0
    positions_added: int = 0
    #: Positions an approved CO already holds in ``target_boq_name``.
    positions_applied: int = 0
    target_boq_name: str | None = None
    #: More than one unlocked bill exists, so the preview cannot name one.
    #: Distinct from ``target_boq_name is None``, which means there is no
    #: unlocked bill at all. A client that treats both as "the project BOQ"
    #: reproduces the guess this field exists to expose.
    target_boq_ambiguous: bool = False


class SimulateImpactResponse(BaseModel):
    """Full what-if impact projection for a change order.

    ``fx_converted`` is about the change order's own cost. ``baseline_fx_missing``
    is about the project budget it is being compared against: any currency listed
    there is counted in its own units inside every figure below, so the comparison
    is between one converted number and one blended one.

    ``already_applied`` is true once the CO is approved: the current budget then
    contains it, ``approved_cost_base`` / ``approved_days`` are its recorded
    impact, and every before/after pair shows only what would come on top.
    """

    order_id: UUID
    code: str
    base_currency: str = ""
    as_of: str
    co_cost_native: str = "0"
    co_currency: str = ""
    co_cost_base: str = "0"
    fx_converted: bool = True
    already_applied: bool = False
    approved_cost_base: str | None = None
    approved_days: int | None = None
    baseline_fx_missing: list[str] = Field(default_factory=list)
    cost: ImpactCost
    schedule: ImpactSchedule
    evm: ImpactEVM
    boq: ImpactBOQ
    notes: list[str] = Field(default_factory=list)


# ── AI / heuristic draft from free text, RFI or daily log (TOP-30 #11) ───────


class AIDraftRequest(BaseModel):
    """Draft a change order from a piece of source text.

    The text can come from an RFI thread, a daily-diary entry, or be pasted
    free-hand. When an AI provider key is configured the text is sent to the
    model for structured extraction; otherwise a deterministic heuristic reads
    the obvious cost/schedule signals so the feature still produces a usable
    draft offline. Nothing is saved - the response is a review-ready proposal
    the user confirms (or edits) before a change order is actually created.
    """

    model_config = ConfigDict(str_strip_whitespace=True, extra="ignore")

    project_id: UUID
    source_kind: str = Field(
        default="free_text",
        pattern=r"^(free_text|rfi|daily_log)$",
    )
    source_id: UUID | None = None
    source_text: str = Field(..., min_length=1, max_length=20000)
    currency: str = Field(default="", max_length=10)


class AIDraftLine(BaseModel):
    """One suggested change-order line item in a draft proposal."""

    description: str = ""
    unit: str = ""
    quantity: str = "0"
    rate: str = "0"
    cost_delta: str = "0"
    confidence: int = Field(default=0, ge=0, le=100)


class AIDraftResponse(BaseModel):
    """A review-ready change-order draft (never auto-saved)."""

    title: str = ""
    description: str = ""
    reason_category: str = "client_request"
    cost_impact: str = "0"
    schedule_impact_days: int = 0
    currency: str = ""
    lines: list[AIDraftLine] = Field(default_factory=list)
    confidence: int = Field(default=0, ge=0, le=100)
    ai_used: bool = False
    provider: str = ""
    source_kind: str = "free_text"
    source_id: UUID | None = None
    note: str = ""
