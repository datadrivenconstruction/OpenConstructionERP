# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠Contracts Pydantic schemas - request / response models."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, ValidationError

from app.core.decimal_types import Decimal5_2, Decimal7_4, Decimal8_4, Decimal9_4, Decimal18_4, FiniteDecimal
from app.modules.contracts.country_defaults import (
    PAYMENT_TERM_FIELDS,
    PAYMENT_TERMS_KEY,
    VALUATION_INTERVALS,
    validate_release_split,
)
from app.modules.contracts.models import CLAUSE_RISK_LEVELS
from app.modules.contracts.retention import (
    CANONICAL_RELEASE_EVENTS,
    OTHER_RELEASE_EVENTS,
    RELEASE_EVENT_ALIASES,
    TIER_MODES,
    canonical_release_event,
    policy_from_rule,
)

# ── Contract ─────────────────────────────────────────────────────────────

#: Largest magnitude the NUMERIC(18,4) money columns hold; larger input would be a database overflow, not a 422.
_MONEY_LIMIT = Decimal(10**14)

CONTRACT_TYPES = "lump_sum|gmp|cost_plus|tm|unit_price|design_build|combination|remeasurement|framework|call_off"
COUNTERPARTY_TYPES = "client|subcontractor"
CONTRACT_STATUSES = "draft|active|suspended|completed|terminated"
#: Every name a contract's release event has been written under. Accepted on
#: input so an old client keeps working, and stored and returned under its
#: canonical name (see ``contracts.retention``), so one event has one name.
RETENTION_RELEASE_EVENTS = "|".join(sorted({*CANONICAL_RELEASE_EVENTS, *RELEASE_EVENT_ALIASES}))
#: What a retention release can be booked against.
RETENTION_RELEASE_ROW_EVENTS = "|".join(
    sorted({*CANONICAL_RELEASE_EVENTS, *OTHER_RELEASE_EVENTS, *RELEASE_EVENT_ALIASES})
)

#: A release event under its canonical name, whatever name it arrived under.
ReleaseEvent = Annotated[str, AfterValidator(canonical_release_event)]


def _readable_release_split(value: list[dict[str, Any]] | None) -> list[dict[str, Any]] | None:
    """Refuse a release split that would strand retention, where it is written."""
    if value is None:
        return None
    steps = [
        {**step, "event": canonical_release_event(str(step.get("event") or ""))} if isinstance(step, dict) else step
        for step in value
    ]
    return validate_release_split(steps)


#: How retention is paid back, step by step. ``release_percent_of_held`` is the
#: percent of what is held at that event, so "half at completion, the rest at
#: the end of the defects period" is 50 then 100.
ReleaseSplit = Annotated[list[dict[str, Any]] | None, AfterValidator(_readable_release_split)]


class ContractPaymentTermFields(BaseModel):
    """The payment terms a contract states beside its retention rate.

    All optional. On create, a field left out is filled from the usual figure
    of the project's country where there is one and left empty where there is
    not; a field sent always wins. They are stored under
    ``terms["payment_terms"]``.
    """

    retention_cap_percent: FiniteDecimal | None = Field(default=None, ge=0, le=100)
    retention_release_split: ReleaseSplit = None
    payment_period_days: int | None = Field(default=None, ge=0, le=365)
    valuation_interval: str | None = Field(default=None, pattern=rf"^({'|'.join(VALUATION_INTERVALS)})$")
    certificate_name: str | None = Field(default=None, max_length=200)


def _readable_terms(value: dict[str, Any] | None) -> dict[str, Any] | None:
    """Hold a ``payment_terms`` block written straight into ``terms`` to the typed fields' rules.

    The service reads that block as figures the author sent, so they win over
    the country's defaults and drive the release rule. They have to pass the
    same checks as the typed fields, or a split that strands retention is
    stored and followed, and a step of the wrong shape crashes the create with
    a 500. Refused here they come back as a 422 naming the field. Keys the
    block carries beside the payment terms are kept as they are.
    """
    if value is None or PAYMENT_TERMS_KEY not in value or value[PAYMENT_TERMS_KEY] is None:
        return value
    block = value[PAYMENT_TERMS_KEY]
    if not isinstance(block, dict):
        raise ValueError(f"terms.{PAYMENT_TERMS_KEY} must be an object of payment terms")
    sent = {field: block[field] for field in PAYMENT_TERM_FIELDS if field in block}
    try:
        typed = ContractPaymentTermFields.model_validate(sent)
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(str(part) for part in error['loc'])}: {error['msg']}" for error in exc.errors()
        )
        raise ValueError(f"terms.{PAYMENT_TERMS_KEY} is not valid: {problems}") from None
    cleaned = dict(block)
    for field in sent:
        figure = getattr(typed, field)
        cleaned[field] = format(figure.normalize(), "f") if isinstance(figure, Decimal) else figure
    return {**value, PAYMENT_TERMS_KEY: cleaned}


#: Contract terms, with any payment-terms block inside them checked like the typed fields.
ContractTerms = Annotated[dict[str, Any], AfterValidator(_readable_terms)]


class ContractCreate(ContractPaymentTermFields):
    """Create a new contract.

    ``retention_percent`` and ``retention_release_event`` are optional: left
    out, they start from the usual figure of the project's country (see
    ``contracts.country_defaults``), and the contract records which figures
    were filled that way under ``metadata["country_defaults"]``.
    """

    model_config = ConfigDict(str_strip_whitespace=True)

    code: str = Field(..., min_length=1, max_length=80)
    title: str = Field(default="", max_length=500)
    contract_type: str = Field(..., pattern=rf"^({CONTRACT_TYPES})$")
    counterparty_type: str = Field(default="client", pattern=rf"^({COUNTERPARTY_TYPES})$")
    counterparty_id: UUID | None = None
    project_id: UUID
    parent_contract_id: UUID | None = None
    start_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    end_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    total_value: Decimal18_4 = Field(default=Decimal("0"), gt=-_MONEY_LIMIT, lt=_MONEY_LIMIT)
    currency: str = Field(default="", max_length=3)
    retention_percent: Decimal5_2 | None = Field(default=None, ge=0, le=100)
    retention_release_event: ReleaseEvent | None = Field(
        default=None,
        pattern=rf"^({RETENTION_RELEASE_EVENTS})$",
    )
    pay_when_paid: bool = False
    status: str = Field(default="draft", pattern=rf"^({CONTRACT_STATUSES})$")
    signed_at: str | None = None
    terms: ContractTerms = Field(default_factory=dict)
    metadata: dict[str, Any] = Field(default_factory=dict)
    # The clause template this contract is drawn from, if any. Only the code is
    # accepted; the version is resolved server-side at create time and stored
    # alongside it, so the contract keeps naming the version its author saw
    # rather than whichever one is current when someone next opens it. An
    # authored template must already be published; a built-in resolves to
    # version 0.
    template_code: str | None = Field(default=None, max_length=80)


class ContractUpdate(ContractPaymentTermFields):
    """Partial update for a contract. Payment terms lock with the other financial terms."""

    model_config = ConfigDict(str_strip_whitespace=True)

    # Renamable while the contract is a draft; see ContractsService.update_contract.
    code: str | None = Field(default=None, min_length=1, max_length=80)
    title: str | None = Field(default=None, max_length=500)
    contract_type: str | None = Field(default=None, pattern=rf"^({CONTRACT_TYPES})$")
    counterparty_type: str | None = Field(default=None, pattern=rf"^({COUNTERPARTY_TYPES})$")
    counterparty_id: UUID | None = None
    parent_contract_id: UUID | None = None
    start_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    end_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    total_value: Decimal18_4 | None = Field(default=None, gt=-_MONEY_LIMIT, lt=_MONEY_LIMIT)
    currency: str | None = Field(default=None, max_length=3)
    retention_percent: Decimal5_2 | None = Field(default=None, ge=0, le=100)
    retention_release_event: ReleaseEvent | None = Field(
        default=None,
        pattern=rf"^({RETENTION_RELEASE_EVENTS})$",
    )
    pay_when_paid: bool | None = None
    status: str | None = Field(default=None, pattern=rf"^({CONTRACT_STATUSES})$")
    signed_at: str | None = None
    terms: ContractTerms | None = None
    metadata: dict[str, Any] | None = None


class ContractResponse(BaseModel):
    """A contract as returned from the API."""

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: UUID
    code: str
    title: str
    contract_type: str
    counterparty_type: str
    counterparty_id: UUID | None = None
    project_id: UUID
    parent_contract_id: UUID | None = None
    start_date: str | None = None
    end_date: str | None = None
    total_value: Decimal
    original_contract_value: Decimal | None = None
    currency: str
    retention_percent: Decimal
    # Rows stored before the vocabulary was unified still hold an alias.
    retention_release_event: ReleaseEvent
    pay_when_paid: bool = False
    status: str
    signed_at: str | None = None
    terms: dict[str, Any] = Field(default_factory=dict)
    # Both null or both set. A code with no version would mean the contract was
    # drawn from whatever is current, which is what pinning the version exists
    # to prevent. Version 0 means a built-in standard form, which has no
    # versions of its own.
    template_code: str | None = None
    template_version: int | None = None
    # The contract's own account: the whole value of a lump-sum contract, and
    # the default of its lines (see costmodel.inheritance_service).
    cost_line_id: UUID | None = None
    # The sales taxes agreed with the client; None when the contract states none.
    tax_components: list[dict[str, Any]] | None = None
    created_by: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict, validation_alias="metadata_")
    created_at: datetime
    updated_at: datetime


class VatRegimeOption(BaseModel):
    """One VAT regime a contract on this project may state, with its rate on the day asked about.

    ``nominal_rate_pct`` is the rate of the tax seed row the regime names, in
    force that day; ``effective_rate_pct`` is that rate times
    ``base_fraction``, the rate on the full price. Both are None when no row
    is on file for the day: the regime is then offered without a number rather
    than with a guessed one.
    """

    code: str
    labels: dict[str, str]
    activity: str
    tax_code: str
    base_fraction: FiniteDecimal
    input_credit: bool
    nominal_rate_pct: FiniteDecimal | None = None
    effective_rate_pct: FiniteDecimal | None = None
    is_default: bool
    effective_from: date
    effective_to: date | None = None
    review_status: str
    legal_reference: str
    source_url: str
    conditions: dict[str, str] = Field(default_factory=dict)
    # The conditions as data, for a form that asks for the evidence they need.
    contract_signed_before: date | None = None
    required_evidence: list[str] = Field(default_factory=list)
    subcontract_evidence: list[str] = Field(default_factory=list)
    evidence_dated_before: date | None = None
    scope_increase_ends_regime: bool = False


class VatRegimesResponse(BaseModel):
    """The regimes a contract on this project may state on one day; empty when the country has none."""

    project_id: UUID
    country_code: str | None = None
    on: date
    regimes: list[VatRegimeOption] = Field(default_factory=list)


class ContractCountryDefaultsResponse(BaseModel):
    """The payment terms a new contract on this project starts from.

    ``has_defaults`` is False for a project with no country, or a country the
    table has no row for; ``values`` is then empty and the form leaves every
    field for a person to fill. It never answers with another country's row.
    """

    project_id: UUID
    country_code: str | None = None
    # The ISO 3166-2 row read over the country's, e.g. "CA-MB", and how long
    # its holdback is kept after the release event. None when not recorded.
    subdivision_code: str | None = None
    release_period: dict[str, Any] | None = None
    # True when the country's figures differ by province or state and the
    # project records none, so the national figures are shown in their place.
    subdivision_missing: bool = False
    # The state's ceiling on retention per payment, when one binds every kind
    # of works on today's date; the retention rate above it was lowered to it.
    statutory_ceiling: dict[str, Any] | None = None
    # "public" or "private" when the figures follow that law (the project's
    # client, or private for a subcontract); None when the country row stands.
    works: str | None = None
    has_defaults: bool
    standard_form: str | None = None
    values: dict[str, Any] = Field(default_factory=dict)
    sources: dict[str, dict[str, Any]] = Field(default_factory=dict)
    # "table", or "regional_pack" when the release split is the pack's.
    release_split_source: str | None = None
    # The flat rate a subcontract agreement on this project starts from, and
    # the field of ``values`` it is: the country's rate, or its cap where the
    # rate runs above it (an agreement holds every payment at one rate and has
    # no ceiling). None when the country has no usual rate.
    subcontract_retention_percent: str | None = None
    subcontract_retention_from: str | None = None


class ContractListResponse(BaseModel):
    """One page of contracts plus the size of the whole matching set.

    ``total`` counts the rows the filters matched, not the length of ``items``.
    The register is the commercial spine of a project, so a page presented as
    the register hides exactly the contracts nobody has looked at yet, and it
    hides them from the totals a reader adds up by eye.

    ``total`` is a count of the query, not of the project. ``status``,
    ``counterparty_type`` and ``contract_type`` are applied before the count is
    taken, so a zero here means this question found nothing rather than the
    project holding nothing.
    """

    items: list[ContractResponse] = Field(default_factory=list)
    total: int = 0
    offset: int = 0
    limit: int = 50


# ── ContractLine (SoV) ───────────────────────────────────────────────────


LINE_TYPES = "work|material|labor|fee|contingency|allowance"


class ContractLineCreate(BaseModel):
    """Create a new SoV line."""

    model_config = ConfigDict(str_strip_whitespace=True)

    contract_id: UUID
    parent_line_id: UUID | None = None
    code: str = Field(default="", max_length=80)
    description: str = Field(default="", max_length=2000)
    scope_section: str | None = Field(default=None, max_length=255)
    line_type: str = Field(default="work", pattern=rf"^({LINE_TYPES})$")
    unit: str | None = Field(default=None, max_length=20)
    quantity: Decimal18_4 = Field(default=Decimal("0"), gt=-_MONEY_LIMIT, lt=_MONEY_LIMIT)
    unit_rate: Decimal18_4 = Field(default=Decimal("0"), gt=-_MONEY_LIMIT, lt=_MONEY_LIMIT)
    order_index: int = Field(default=0, ge=0)
    metadata: dict[str, Any] = Field(default_factory=dict)


class ContractLineUpdate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    parent_line_id: UUID | None = None
    code: str | None = Field(default=None, max_length=80)
    description: str | None = Field(default=None, max_length=2000)
    scope_section: str | None = Field(default=None, max_length=255)
    line_type: str | None = Field(default=None, pattern=rf"^({LINE_TYPES})$")
    unit: str | None = Field(default=None, max_length=20)
    quantity: Decimal18_4 | None = Field(default=None, gt=-_MONEY_LIMIT, lt=_MONEY_LIMIT)
    unit_rate: Decimal18_4 | None = Field(default=None, gt=-_MONEY_LIMIT, lt=_MONEY_LIMIT)
    order_index: int | None = Field(default=None, ge=0)
    metadata: dict[str, Any] | None = None


class ContractLineResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: UUID
    contract_id: UUID
    parent_line_id: UUID | None = None
    code: str
    description: str
    scope_section: str | None = None
    line_type: str
    unit: str | None = None
    quantity: Decimal
    unit_rate: Decimal
    total_value: Decimal
    order_index: int
    # The cost line the line is costed on: inherited from its bid line or bill
    # position, else the contract's account; ``metadata.cost_line_source`` says
    # which, and ``metadata.cost_line_override`` holds a person's override.
    cost_line_id: UUID | None = None
    metadata: dict[str, Any] = Field(default_factory=dict, validation_alias="metadata_")
    # True when a progress claim has billed on this line. The server then
    # refuses to change or delete it whatever the contract's status, and the
    # screen reads this to stop offering either. Filled in by the listing;
    # every other response describes a line just created or just changed,
    # which a billed line cannot be, so False is the truth there.
    billed: bool = False
    created_at: datetime
    updated_at: datetime


class ContractLineBulkCreate(BaseModel):
    """Bulk-insert SoV lines for a contract."""

    lines: list[ContractLineCreate] = Field(default_factory=list)


class ContractSplitRequest(BaseModel):
    """Carve a subcontract out of a client contract.

    The new contract is a draft with the subcontractor as counterparty, linked
    to the client contract through ``parent_contract_id``. It copies the chosen
    schedule-of-values lines; the client contract is not changed.
    """

    model_config = ConfigDict(str_strip_whitespace=True)

    new_code: str = Field(..., min_length=1, max_length=80)
    new_title: str | None = Field(default=None, max_length=500)
    counterparty_id: UUID | None = None
    line_ids: list[UUID] = Field(..., min_length=1, max_length=2000)


class ContractCloneRequest(BaseModel):
    """Clone an existing contract into the same or a different project.

    The clone is always created in ``draft`` status: a copy of a live
    contract must be re-signed before becoming commercially binding,
    otherwise the cloned signed_at would falsely represent a wet
    signature on the new instrument.

    Body fields:
        target_project_id: destination project - defaults to the source
            contract's project. When supplied, the caller must have
            project-level access on the DESTINATION (else 404), in
            addition to read access on the SOURCE (also 404).
        new_code: contract code for the clone - required and must be
            unique (``oe_contracts_contract.code`` is a UNIQUE column).
        new_title: human title; defaults to ``"<source.title> (clone)"``.
        include_lines: copy all Schedule-of-Values lines (default True).
        copy_subconfigs: copy retention schedule / fee structure /
            gainshare config / LD clauses (default True). Progress
            claims, final accounts, lien waivers and retention-release
            audit entries are NEVER cloned - those belong to the
            original contract's payment history.
    """

    model_config = ConfigDict(str_strip_whitespace=True)

    target_project_id: UUID | None = None
    new_code: str = Field(..., min_length=1, max_length=80)
    new_title: str | None = Field(default=None, max_length=500)
    include_lines: bool = True
    copy_subconfigs: bool = True


# ── ContractTypeConfiguration ────────────────────────────────────────────


class ContractTypeConfigurationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    contract_type: str
    display_name: str
    allowed_fields: list[str] = Field(default_factory=list)
    default_fee_structure: dict[str, Any] = Field(default_factory=dict)
    schema_version: str


# ── RetentionSchedule ────────────────────────────────────────────────────


def _readable_accrual_rule(value: dict[str, Any]) -> dict[str, Any]:
    """Refuse a policy that cannot be applied, where it is written.

    The retention engine reads this rule on every claim and answers 422 when
    it cannot, rather than falling back to a flat rate in silence. Checking it
    here means the tiers are refused by the call that stores them, not by
    every payment application afterwards.
    """
    try:
        policy_from_rule(value, fallback_rate=0)
    except ValueError as exc:
        raise ValueError(f"accrual_rule cannot be applied: {exc}") from exc
    return value


AccrualRule = Annotated[dict[str, Any], AfterValidator(_readable_accrual_rule)]


class RetentionScheduleCreate(BaseModel):
    contract_id: UUID
    accrual_rule: AccrualRule = Field(default_factory=dict)
    release_rule: dict[str, Any] = Field(default_factory=dict)
    notes: str | None = None


class RetentionScheduleUpdate(BaseModel):
    accrual_rule: AccrualRule | None = None
    release_rule: dict[str, Any] | None = None
    notes: str | None = None


class RetentionScheduleResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    contract_id: UUID
    accrual_rule: dict[str, Any] = Field(default_factory=dict)
    release_rule: dict[str, Any] = Field(default_factory=dict)
    notes: str | None = None
    created_at: datetime
    updated_at: datetime


class RetentionPolicyTier(BaseModel):
    """One step of the accrual ladder: the rate from a point of completion on."""

    from_percent_complete: FiniteDecimal = Field(..., ge=0, le=100)
    rate: FiniteDecimal = Field(..., ge=0, le=100)


class RetentionPolicyUpdate(BaseModel):
    """What a person may change about how a contract holds retention.

    Every field is optional and only the ones sent are written, because the
    three groups they fall into are locked at different times: the ladder
    itself stops being editable once a claim has left draft, while the words
    around it never do. See
    :meth:`ContractsService.set_retention_policy`.
    """

    tiers: list[RetentionPolicyTier] | None = None
    tier_mode: str | None = Field(default=None, pattern=rf"^({'|'.join(TIER_MODES)})$")
    stored_materials_rate: FiniteDecimal | None = Field(default=None, ge=0, le=100)
    cap_percent_of_contract_sum: FiniteDecimal | None = Field(default=None, ge=0, le=100)
    statute_reference: str | None = Field(default=None, max_length=200)
    effective_date: date | None = None
    notes: str | None = Field(default=None, max_length=2000)


class RetentionPolicyLock(BaseModel):
    """The claim that stopped the accrual ladder being editable."""

    claim_id: UUID
    claim_number: str
    claim_status: str


class RetentionPolicyResponse(BaseModel):
    """The accrual policy in force, and what about it can still be changed."""

    contract_id: UUID
    #: The schedule carrying the policy, or None when the contract's own flat
    #: rate is standing in for one.
    retention_schedule_id: UUID | None = None
    source: str
    tiers: list[RetentionPolicyTier] = Field(default_factory=list)
    tier_mode: str
    stored_materials_rate: Decimal | None = None
    cap_percent_of_contract_sum: Decimal | None = None
    statute_reference: str | None = None
    effective_date: str | None = None
    #: True once a claim has left draft, when the ladder is history.
    accrual_locked: bool = False
    locked_by_claim: RetentionPolicyLock | None = None
    #: The field names a PUT would refuse right now, so the editor can say so
    #: before the person types rather than after they save.
    locked_fields: list[str] = Field(default_factory=list)


# ── Retention releases ───────────────────────────────────────────────────


class RetentionReleasePreviewRequest(BaseModel):
    """What a release for ``event`` would pay, before anyone commits to it.

    ``amount`` sizes the release by hand, for an event the rule gives no
    percentage for (``rate_step_down``) or an agreed figure. ``open_items_value``
    replaces the value of the open punch items the service reads itself.
    """

    event: ReleaseEvent = Field(..., pattern=rf"^({RETENTION_RELEASE_ROW_EVENTS})$")
    amount: Decimal18_4 | None = Field(default=None, ge=0, lt=_MONEY_LIMIT)
    open_items_value: FiniteDecimal | None = Field(default=None, ge=0, lt=_MONEY_LIMIT)


class RetentionReleaseCreate(RetentionReleasePreviewRequest):
    """Propose a release. It pays nothing until it is approved and billed on a claim.

    ``period_started_on`` is the day the jurisdiction's lien period runs from
    for this event, such as the publication of the certificate of substantial
    performance in Ontario. Where the contract's jurisdiction sets such a
    period, a completion release is not approved before it has run.
    """

    released_on: date | None = None
    period_started_on: date | None = None
    document_ids: list[UUID] = Field(default_factory=list)
    notes: str | None = Field(default=None, max_length=2000)


class RetentionReleaseApprove(BaseModel):
    """Approve a proposed release; ``document_ids`` are added to the evidence it carries.

    ``period_started_on`` records or corrects the day the lien period runs from
    (see :class:`RetentionReleaseCreate`).
    """

    document_ids: list[UUID] = Field(default_factory=list)
    period_started_on: date | None = None


class RetentionReleaseBill(BaseModel):
    """Bill an approved release on an editable claim of the same contract."""

    progress_claim_id: UUID


class RetentionReleasePreviewResponse(BaseModel):
    """The figures a person confirms before a release is proposed."""

    contract_id: UUID
    event: str
    currency: str
    # Retention held and not already committed to another release.
    held: Decimal
    percent_of_held: Decimal | None = None
    open_items_value: Decimal
    open_items_count: int
    # Open punch items with no cost on them, which the withholding cannot see.
    open_items_without_cost: int
    # punch_list, request (the caller stated the value) or unavailable.
    open_items_source: str
    withheld_for_open_items: Decimal
    amount: Decimal
    remaining: Decimal
    # retention_schedule, regional_pack or default.
    rule_source: str
    statute_reference: str | None = None
    required_documents: list[str] = Field(default_factory=list)
    # Days the jurisdiction's lien period runs after the event before a
    # completion release may be paid, and the statute; None where it sets none.
    release_period_days: int | None = None
    release_period_reference: str | None = None
    bonded: bool
    # A release for this completion event exists already, so a new one is refused.
    already_released: bool


class RetentionReleaseResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: UUID
    contract_id: UUID
    event: ReleaseEvent
    status: str
    amount: Decimal
    withheld_for_open_items: Decimal
    released_on: date | None = None
    progress_claim_id: UUID | None = None
    document_ids: list[str] = Field(default_factory=list)
    created_by: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict, validation_alias="metadata_")
    created_at: datetime
    updated_at: datetime


class RetentionSummaryResponse(BaseModel):
    """Retention on a contract: accrued, paid back, committed and still free to release."""

    contract_id: UUID
    currency: str
    accrued: Decimal
    released: Decimal
    held: Decimal
    pending_release: Decimal
    available_for_release: Decimal
    #: ``net`` or ``gross``: what the retention rate and ceiling are taken on.
    retention_basis: str = "net"
    #: The VAT added to the net on a gross basis; None on the net.
    retention_basis_vat_percent: Decimal | None = None
    #: ``country_net``, ``vat_stated``, ``vat_not_stated`` or ``claims_issued_on_net``.
    retention_basis_reason: str = "country_net"
    releases: list[RetentionReleaseResponse] = Field(default_factory=list)


# ── FeeStructure ─────────────────────────────────────────────────────────


FEE_TYPES = "percent_of_cost|fixed|sliding_scale"


class FeeStructureCreate(BaseModel):
    contract_id: UUID
    fee_type: str = Field(default="percent_of_cost", pattern=rf"^({FEE_TYPES})$")
    fee_percent: Decimal8_4 = Field(default=Decimal("0"), ge=0, le=100)
    fee_fixed_amount: Decimal18_4 | None = Field(default=None, gt=-_MONEY_LIMIT, lt=_MONEY_LIMIT)
    sliding_scale: list[dict[str, Any]] = Field(default_factory=list)
    max_fee: Decimal18_4 | None = Field(default=None, gt=-_MONEY_LIMIT, lt=_MONEY_LIMIT)


class FeeStructureUpdate(BaseModel):
    fee_type: str | None = Field(default=None, pattern=rf"^({FEE_TYPES})$")
    fee_percent: Decimal8_4 | None = Field(default=None, ge=0, le=100)
    fee_fixed_amount: Decimal18_4 | None = Field(default=None, gt=-_MONEY_LIMIT, lt=_MONEY_LIMIT)
    sliding_scale: list[dict[str, Any]] | None = None
    max_fee: Decimal18_4 | None = Field(default=None, gt=-_MONEY_LIMIT, lt=_MONEY_LIMIT)


class FeeStructureResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    contract_id: UUID
    fee_type: str
    fee_percent: Decimal
    fee_fixed_amount: Decimal | None = None
    sliding_scale: list[dict[str, Any]] = Field(default_factory=list)
    max_fee: Decimal | None = None
    created_at: datetime
    updated_at: datetime


# ── GainshareConfiguration ───────────────────────────────────────────────


OVERRUN_RESPONSIBILITIES = "contractor|shared|owner"


class GainshareConfigurationCreate(BaseModel):
    contract_id: UUID
    target_cost: Decimal18_4 = Field(default=Decimal("0"), gt=-_MONEY_LIMIT, lt=_MONEY_LIMIT)
    gmp_cap: Decimal18_4 = Field(default=Decimal("0"), gt=-_MONEY_LIMIT, lt=_MONEY_LIMIT)
    savings_split_owner_pct: Decimal5_2 = Field(default=Decimal("50"), ge=0, le=100)
    savings_split_contractor_pct: Decimal5_2 = Field(default=Decimal("50"), ge=0, le=100)
    overrun_responsibility: str = Field(
        default="contractor",
        pattern=rf"^({OVERRUN_RESPONSIBILITIES})$",
    )


class GainshareConfigurationUpdate(BaseModel):
    target_cost: Decimal18_4 | None = Field(default=None, gt=-_MONEY_LIMIT, lt=_MONEY_LIMIT)
    gmp_cap: Decimal18_4 | None = Field(default=None, gt=-_MONEY_LIMIT, lt=_MONEY_LIMIT)
    savings_split_owner_pct: Decimal5_2 | None = Field(default=None, ge=0, le=100)
    savings_split_contractor_pct: Decimal5_2 | None = Field(default=None, ge=0, le=100)
    overrun_responsibility: str | None = Field(
        default=None,
        pattern=rf"^({OVERRUN_RESPONSIBILITIES})$",
    )


class GainshareConfigurationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    contract_id: UUID
    target_cost: Decimal
    gmp_cap: Decimal
    savings_split_owner_pct: Decimal
    savings_split_contractor_pct: Decimal
    overrun_responsibility: str
    created_at: datetime
    updated_at: datetime


# ── LDClause ─────────────────────────────────────────────────────────────


LD_ENFORCEMENT_STATUSES = "active|waived"


class LDClauseCreate(BaseModel):
    contract_id: UUID
    per_day_amount: Decimal18_4 = Field(default=Decimal("0"), gt=-_MONEY_LIMIT, lt=_MONEY_LIMIT)
    currency: str = Field(default="", max_length=3)
    max_amount: Decimal18_4 | None = Field(default=None, gt=-_MONEY_LIMIT, lt=_MONEY_LIMIT)
    milestone_id: UUID | None = None
    enforcement_status: str = Field(
        default="active",
        pattern=rf"^({LD_ENFORCEMENT_STATUSES})$",
    )


class LDClauseUpdate(BaseModel):
    per_day_amount: Decimal18_4 | None = Field(default=None, gt=-_MONEY_LIMIT, lt=_MONEY_LIMIT)
    currency: str | None = Field(default=None, max_length=3)
    max_amount: Decimal18_4 | None = Field(default=None, gt=-_MONEY_LIMIT, lt=_MONEY_LIMIT)
    milestone_id: UUID | None = None
    enforcement_status: str | None = Field(
        default=None,
        pattern=rf"^({LD_ENFORCEMENT_STATUSES})$",
    )


class LDClauseResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    contract_id: UUID
    per_day_amount: Decimal
    currency: str
    max_amount: Decimal | None = None
    milestone_id: UUID | None = None
    enforcement_status: str
    created_at: datetime
    updated_at: datetime


# ── ProgressClaim ────────────────────────────────────────────────────────


CLAIM_STATUSES = "draft|submitted|approved|certified|paid|rejected"


class ProgressClaimCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    contract_id: UUID
    claim_number: str | None = Field(default=None, max_length=40)
    period_start: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    period_end: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    claim_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    currency: str = Field(default="", max_length=3)
    milestone_id: UUID | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class ProgressClaimUpdate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    claim_number: str | None = Field(default=None, max_length=40)
    period_start: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    period_end: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    claim_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    status: str | None = Field(default=None, pattern=rf"^({CLAIM_STATUSES})$")
    currency: str | None = Field(default=None, max_length=3)
    milestone_id: UUID | None = None
    metadata: dict[str, Any] | None = None


class ProgressClaimResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: UUID
    contract_id: UUID
    claim_number: str
    period_start: str | None = None
    period_end: str | None = None
    claim_date: str | None = None
    gross_amount: Decimal
    retention_amount: Decimal
    prior_claims_total: Decimal
    net_due: Decimal
    status: str
    submitted_at: str | None = None
    approved_at: str | None = None
    paid_at: str | None = None
    currency: str
    milestone_id: UUID | None = None
    # The period strings above parsed to dates, which is what orders the
    # contract's claims. Null when the string is empty or unreadable.
    period_from: date | None = None
    period_to: date | None = None
    application_date: date | None = None
    # Payment application lines 4 and 5 as this claim certified them. Null
    # on a claim the retention engine has not worked out.
    completed_stored_to_date: Decimal | None = None
    retention_held_to_date: Decimal | None = None
    # What was applied for, when certification reduced the claim; null otherwise.
    submitted_gross_amount: Decimal | None = None
    submitted_retention_amount: Decimal | None = None
    submitted_net_due: Decimal | None = None
    metadata: dict[str, Any] = Field(default_factory=dict, validation_alias="metadata_")
    created_at: datetime
    updated_at: datetime


class ProgressClaimListResponse(BaseModel):
    """One page of progress claims plus the size of the whole matching set.

    Payment history is read to answer how much has been claimed to date, and
    that question is answered wrongly by a page that does not say it is one.
    ``total`` counts the rows the filters matched, so with ``status`` set it
    describes that query rather than the contract.
    """

    items: list[ProgressClaimResponse] = Field(default_factory=list)
    total: int = 0
    offset: int = 0
    limit: int = 50


class ProgressClaimLineCreate(BaseModel):
    progress_claim_id: UUID
    contract_line_id: UUID
    period_completed_qty: Decimal18_4 = Field(default=Decimal("0"), gt=-_MONEY_LIMIT, lt=_MONEY_LIMIT)
    period_completed_value: Decimal18_4 = Field(default=Decimal("0"), gt=-_MONEY_LIMIT, lt=_MONEY_LIMIT)
    period_completed_pct: Decimal7_4 = Field(default=Decimal("0"), ge=0, le=100)
    cumulative_completed_value: Decimal18_4 = Field(default=Decimal("0"), gt=-_MONEY_LIMIT, lt=_MONEY_LIMIT)
    # Materials on site and not yet built in, as a balance at the period end.
    materials_stored_value: Decimal18_4 = Field(default=Decimal("0"), ge=0, lt=_MONEY_LIMIT)
    assessed_qty: Decimal18_4 = Field(default=Decimal("0"), gt=-_MONEY_LIMIT, lt=_MONEY_LIMIT)
    certified_qty: Decimal18_4 = Field(default=Decimal("0"), gt=-_MONEY_LIMIT, lt=_MONEY_LIMIT)


class ProgressClaimLineUpdate(BaseModel):
    period_completed_qty: Decimal18_4 | None = Field(default=None, gt=-_MONEY_LIMIT, lt=_MONEY_LIMIT)
    period_completed_value: Decimal18_4 | None = Field(default=None, gt=-_MONEY_LIMIT, lt=_MONEY_LIMIT)
    period_completed_pct: Decimal7_4 | None = Field(default=None, ge=0, le=100)
    cumulative_completed_value: Decimal18_4 | None = Field(default=None, gt=-_MONEY_LIMIT, lt=_MONEY_LIMIT)
    materials_stored_value: Decimal18_4 | None = Field(default=None, ge=0, lt=_MONEY_LIMIT)
    assessed_qty: Decimal18_4 | None = Field(default=None, gt=-_MONEY_LIMIT, lt=_MONEY_LIMIT)
    certified_qty: Decimal18_4 | None = Field(default=None, gt=-_MONEY_LIMIT, lt=_MONEY_LIMIT)


class ProgressClaimLineQuantities(BaseModel):
    """The payer's side of a valuation line: the assessed and certified quantity.

    The submitted quantity is ``period_completed_qty`` and is edited with the
    line while the claim is a draft. These two are recorded after it is sent.
    """

    assessed_qty: Decimal18_4 | None = Field(default=None, ge=0, lt=_MONEY_LIMIT)
    certified_qty: Decimal18_4 | None = Field(default=None, ge=0, lt=_MONEY_LIMIT)


class ProgressClaimCertify(BaseModel):
    """What the certificate rests on.

    ``lines`` needs a certified quantity recorded on every measured line;
    ``submitted_quantities`` records the submitted quantity on each line nobody
    valued; ``amount`` certifies the amount without quantities. Where the
    lines make the gross, a certified quantity below the submitted one certifies
    less, and that needs ``reduction_reason``.
    """

    valuation_basis: Literal["lines", "submitted_quantities", "amount"] = "lines"
    reduction_reason: str | None = Field(default=None, max_length=2000)


class ProgressClaimLineResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    progress_claim_id: UUID
    contract_line_id: UUID
    period_completed_qty: Decimal
    period_completed_value: Decimal
    period_completed_pct: Decimal
    cumulative_completed_value: Decimal
    # G703 column D as stored when the line was written. None on a line
    # written before the column existed; the G703 builder then derives it.
    prior_completed_value: Decimal | None = None
    materials_stored_value: Decimal = Decimal("0")
    # G703 column I on this line, on work and on stored materials, and the
    # rate that gives it. Null until the retention engine has run.
    retention_to_date: Decimal | None = None
    retention_stored_to_date: Decimal | None = None
    retention_rate: Decimal | None = None
    assessed_qty: Decimal
    certified_qty: Decimal
    # False while the quantity is only the column default: nobody valued the line.
    assessed_recorded: bool = False
    certified_recorded: bool = False
    # The submitted figures of a line certified lower; null when it was not reduced.
    submitted_qty: Decimal | None = None
    submitted_value: Decimal | None = None
    submitted_pct: Decimal | None = None
    created_at: datetime
    updated_at: datetime
    # ``valuation.*`` findings for this line (assessed above submitted, and so on).
    findings: list[dict[str, Any]] = Field(default_factory=list)


class AutoGenerateClaimRequest(BaseModel):
    """Payload to auto-generate a ProgressClaim from completion data."""

    completion: dict[str, FiniteDecimal] = Field(
        default_factory=dict,
        description="contract_line_id (str) → completion percent (0-100)",
    )
    measurements: dict[str, FiniteDecimal] = Field(
        default_factory=dict,
        description="contract_line_id (str) → period-completed quantity (unit-price)",
    )
    actual_costs_total: FiniteDecimal | None = Field(
        default=None,
        description="Total actual costs incurred this period (cost-plus / T&M)",
    )
    time_entries_total: FiniteDecimal | None = Field(
        default=None,
        description="T&M: total labor / equipment hours value this period",
    )
    material_entries_total: FiniteDecimal | None = Field(
        default=None,
        description="T&M: total materials value this period",
    )


# ── Progress-claim bridge (Gap I) ────────────────────────────────────────


class ProgressClaimPopulatePreviewItem(BaseModel):
    """One previewed claim line derived from a progress observation.

    The preview is read-only: it shows what the claim line WOULD become if the
    user commits, so the UI can let the user deselect / tweak before saving.
    All monetary values are Decimal-as-string in the claim's currency.
    """

    contract_line_id: UUID
    contract_line_code: str = ""
    contract_line_description: str = ""
    # Empty on a line that covers several positions or part of one; ``sources`` lists them.
    boq_position_id: UUID | None = None
    sources: list[dict[str, Any]] = Field(default_factory=list)
    # Sent back on commit, which refuses when the mapping or a reading moved.
    sources_hash: str = ""
    unit: str | None = None
    contract_quantity: FiniteDecimal = Field(default=Decimal("0"))
    contract_line_value: FiniteDecimal = Field(default=Decimal("0"))
    # Latest observed percent-complete for the linked BOQ position (0-100).
    observed_pct: FiniteDecimal = Field(default=Decimal("0"))
    period_label: str | None = None
    recorded_at: datetime | None = None
    # Derived figures at the observed percent. The observed percent is to
    # date, so the period value is what it adds over the earlier claims.
    period_completed_qty: Decimal18_4 = Field(default=Decimal("0"))
    period_completed_value: Decimal18_4 = Field(default=Decimal("0"))
    prior_completed_value: Decimal18_4 = Field(default=Decimal("0"))
    cumulative_completed_value: Decimal18_4 = Field(default=Decimal("0"))
    # The observed percent is below what the earlier claims already billed on
    # this line. The period value is held at zero; a person decides whether
    # the earlier claims overstated the work.
    percent_regressed: bool = False
    # Set on a line a change order added beside the line it adjusts: it has
    # no bill position of its own and is billed at the percent observed on
    # that line's position, which ``boq_position_id`` then is.
    adjusts_contract_line_id: UUID | None = None
    adjusts_line_code: str = ""


class ProgressClaimPopulatePreviewResponse(BaseModel):
    """Preview payload for ``GET /populate-from-progress``.

    ``items`` are the populatable lines (SoV lines that link to a BOQ position
    which has at least one progress observation). ``skipped_unlinked`` counts
    SoV lines with no BOQ-position link, ``skipped_no_progress`` counts linked
    lines that have no observation yet - both surfaced so the UI can hint why a
    line is absent. ``currency`` is the claim currency the values are expressed
    in (never a blend).
    """

    claim_id: UUID
    contract_id: UUID
    currency: str = ""
    items: list[ProgressClaimPopulatePreviewItem] = Field(default_factory=list)
    skipped_unlinked: int = 0
    skipped_no_progress: int = 0
    skipped_foreign_currency: int = 0
    # Lines with progress that cannot be billed until a person maps them again,
    # each with a ``reason`` and the numbers of the positions concerned.
    blocked_lines: list[dict[str, Any]] = Field(default_factory=list)
    # Progress exists only as whole-project readings, which never bill a line.
    has_project_level_progress: bool = False
    gross: Decimal = Field(default=Decimal("0"))
    retention: Decimal = Field(default=Decimal("0"))
    prior_claims_total: Decimal = Field(default=Decimal("0"))
    net_due: Decimal = Field(default=Decimal("0"))


class ProgressClaimCommitLine(BaseModel):
    """One line the client commits back after editing the preview.

    The client echoes the contract_line_id and the (possibly user-adjusted)
    value/percent it wants persisted. Quantities/values are recomputed and
    re-rolled-up server-side, so a tampered total cannot inflate the claim
    beyond the contract line value.
    """

    model_config = ConfigDict(str_strip_whitespace=True)

    contract_line_id: UUID
    period_completed_pct: Decimal7_4 = Field(default=Decimal("0"), ge=0, le=100)
    # Optional explicit value override; when omitted the value is derived from
    # the percent × contract line value. When supplied it is clamped to the
    # contract line value so the claim line can never exceed the SoV line.
    period_completed_value: Decimal18_4 | None = None
    # The previewed line's ``sources_hash``; left out, the commit does not check it.
    sources_hash: str | None = Field(default=None, max_length=64)


class ProgressClaimCommitRequest(BaseModel):
    """Body for ``PUT /commit-populated-lines``."""

    lines: list[ProgressClaimCommitLine] = Field(default_factory=list)


# ── FinalAccount ─────────────────────────────────────────────────────────


FINAL_ACCOUNT_STATUSES = "draft|agreed|disputed|closed"


class FinalAccountCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    contract_id: UUID
    # None means "not stated", which is not zero: the service keeps an agreed
    # final account's figure or reads it from the claims. A default of 0 here
    # made the Close button record that no retention was ever held.
    final_contract_value: Decimal18_4 | None = None
    total_paid: Decimal18_4 | None = None
    retention_held: Decimal18_4 | None = None
    retention_released: Decimal18_4 | None = None
    final_balance: Decimal18_4 | None = None
    sign_off_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    sign_off_by: str | None = None
    status: str = Field(default="draft", pattern=rf"^({FINAL_ACCOUNT_STATUSES})$")
    notes: str | None = None


class FinalAccountUpdate(BaseModel):
    final_contract_value: Decimal18_4 | None = None
    total_paid: Decimal18_4 | None = None
    retention_held: Decimal18_4 | None = None
    retention_released: Decimal18_4 | None = None
    final_balance: Decimal18_4 | None = None
    sign_off_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    sign_off_by: str | None = None
    status: str | None = Field(default=None, pattern=rf"^({FINAL_ACCOUNT_STATUSES})$")
    notes: str | None = None


class FinalAccountResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    contract_id: UUID
    final_contract_value: Decimal
    total_paid: Decimal
    retention_held: Decimal
    retention_released: Decimal
    final_balance: Decimal
    sign_off_date: str | None = None
    sign_off_by: str | None = None
    status: str
    notes: str | None = None
    created_at: datetime
    updated_at: datetime


# ── Calculated summaries ─────────────────────────────────────────────────


class ContractTotalsResponse(BaseModel):
    """Calculated totals & SoV rollup for a Contract."""

    contract_id: UUID
    total_value: Decimal
    line_total: Decimal
    paid_to_date: Decimal
    retention_held: Decimal
    outstanding: Decimal
    line_count: int


class ProgressClaimSummary(BaseModel):
    """Computed totals for a ProgressClaim."""

    gross: Decimal
    retention: Decimal
    prior_claims_paid: Decimal
    net: Decimal


class GainshareCalculation(BaseModel):
    """Result of a GMP gainshare / overrun computation."""

    actual_cost: FiniteDecimal
    target_cost: Decimal18_4
    gmp_cap: Decimal18_4
    savings: FiniteDecimal
    owner_share: FiniteDecimal
    contractor_share: FiniteDecimal
    overrun: FiniteDecimal
    overrun_responsibility: str


class FinalAccountSummary(BaseModel):
    """Computed balances on a closed contract."""

    contract_id: UUID
    final_contract_value: Decimal
    total_paid: Decimal
    retention_held: Decimal
    retention_released: Decimal
    final_balance: Decimal
    status: str


class ContractDashboardResponse(BaseModel):
    """Dashboard summary for a single contract."""

    contract_id: UUID
    total_value: Decimal
    original_contract_value: Decimal | None = None
    agreed_variations: Decimal = Decimal("0")
    current_contract_value: Decimal = Decimal("0")
    pending_variations: Decimal = Decimal("0")
    forecast_contract_value: Decimal = Decimal("0")
    paid_to_date: Decimal
    retention_held: Decimal
    outstanding: Decimal
    claims_count: int
    change_orders_count: int
    gainshare_estimate: Decimal | None = None
    status: str


# ── AIA G702/G703 (US/CA/AU only) ──────────────────────────────────────────


class AIAG703Line(BaseModel):
    """One G703 continuation-sheet row."""

    line_number: int
    item_number: str
    description: str
    # None on the row for money no schedule line carries: it has no scheduled
    # value, so nothing to measure a percent or a balance against. Printed as
    # empty cells, never as zero. Required all the same, so a row that forgets
    # them fails here rather than printing a blank nobody meant.
    scheduled_value: FiniteDecimal | None
    previous_value: FiniteDecimal
    this_period_value: FiniteDecimal
    materials_stored: FiniteDecimal
    total_completed_stored: FiniteDecimal
    percent_complete: FiniteDecimal | None
    balance_to_finish: FiniteDecimal | None
    retainage: FiniteDecimal
    # Column I split into work and stored materials; they add up to it.
    retainage_completed_work: FiniteDecimal = Decimal("0")
    retainage_stored_materials: FiniteDecimal = Decimal("0")


class AIAG702Summary(BaseModel):
    """G702 certificate-face summary."""

    original_contract_sum: Decimal
    change_orders_net: Decimal
    contract_sum_to_date: Decimal
    total_completed_stored: Decimal
    retainage: Decimal
    # Line 5a (of completed work) and 5b (of stored material); 5 = 5a + 5b.
    retainage_completed_work: Decimal = Decimal("0")
    retainage_stored_materials: Decimal = Decimal("0")
    total_earned_less_retainage: Decimal
    previous_certificates_total: Decimal
    # Where line 7 came from: "snapshot" when it is the previous claim's
    # certified line 6, "reconstructed" while it is rebuilt from the prior
    # claims' stored gross and retention.
    previous_certificates_basis: str | None = None
    current_payment_due: Decimal
    balance_to_finish: Decimal
    # What the schedule of values adds up to, and how far that is from line 3.
    # Printed whenever it is not zero; rounding never produces a difference.
    schedule_of_values_total: Decimal = Decimal("0")
    schedule_difference: Decimal = Decimal("0")


class PayApplicationChangeRow(BaseModel):
    """Approved changes of one bucket, additions and deductions apart."""

    additions: Decimal18_4 = Decimal("0")
    deductions: Decimal18_4 = Decimal("0")


class PayApplicationChangeSummary(BaseModel):
    """The approved changes behind line 2, by when they were approved."""

    previous: PayApplicationChangeRow
    this_period: PayApplicationChangeRow
    # Approved after the period end; line 2 carries them all the same.
    later: PayApplicationChangeRow
    # In line 2 but without a change record or an approval date behind it.
    undated: PayApplicationChangeRow
    additions_total: Decimal
    deductions_total: Decimal
    net: Decimal


class PayApplicationDocument(BaseModel):
    """Who and what the application is for. An empty string is a blank to fill in."""

    country_code: str = ""
    project_name: str = ""
    project_code: str = ""
    project_address: str = ""
    contract_code: str = ""
    contract_title: str = ""
    contract_date: str = ""
    owner: str = ""
    contractor: str = ""
    architect: str = ""


class AIACertification(BaseModel):
    """Certification recorded on the claim.

    ``certified_*`` is what certifying the claim records. The architect and
    owner pairs are only present on a claim whose metadata names them.
    """

    certified_at: str | None = None
    certified_by: str | None = None
    architect_certified_at: str | None = None
    architect_certified_by: str | None = None
    owner_certified_at: str | None = None
    owner_certified_by: str | None = None
    certified_amount: FiniteDecimal | None = None
    # Set only when the claim was certified for less than was applied for.
    submitted_amount: FiniteDecimal | None = None
    reduction_reason: str | None = None


class PaymentApplicationResponse(BaseModel):
    """Country-independent claim figures; regional document rendering is separate."""

    claim_id: UUID
    contract_id: UUID
    project_id: UUID
    application_number: str
    period_start: str | None = None
    period_end: str | None = None
    claim_date: str | None = None
    currency: str
    claim_status: str
    retainage_percent: Decimal
    summary: AIAG702Summary
    lines: list[AIAG703Line]
    certification: AIACertification
    document: PayApplicationDocument = Field(default_factory=PayApplicationDocument)
    change_order_summary: PayApplicationChangeSummary | None = None


class AIAApplicationResponse(PaymentApplicationResponse):
    """Full AIA G702 + G703 payment-application view for one progress claim."""


# == ContractParty (structured parties / roles) ============================


PARTY_ROLES = "employer|contractor|subcontractor|consultant|architect|engineer|guarantor|other"
PARTY_TYPES = "contact|subcontractor|user|external"


class ContractPartyCreate(BaseModel):
    """Create a structured party / role on a contract."""

    model_config = ConfigDict(str_strip_whitespace=True)

    contract_id: UUID
    party_role: str = Field(default="other", pattern=rf"^({PARTY_ROLES})$")
    party_type: str = Field(default="external", pattern=rf"^({PARTY_TYPES})$")
    party_id: UUID | None = None
    display_name: str = Field(default="", max_length=500)
    is_primary: bool = False
    contact_details: dict[str, Any] = Field(default_factory=dict)
    metadata: dict[str, Any] = Field(default_factory=dict)


class ContractPartyUpdate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    party_role: str | None = Field(default=None, pattern=rf"^({PARTY_ROLES})$")
    party_type: str | None = Field(default=None, pattern=rf"^({PARTY_TYPES})$")
    party_id: UUID | None = None
    display_name: str | None = Field(default=None, max_length=500)
    is_primary: bool | None = None
    contact_details: dict[str, Any] | None = None
    metadata: dict[str, Any] | None = None


class ContractPartyResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: UUID
    contract_id: UUID
    party_role: str
    party_type: str
    party_id: UUID | None = None
    display_name: str
    # Live name resolved by the service from the linked contact / subcontractor
    # / user. None when the link is missing or unresolved; the UI then falls
    # back to ``display_name``.
    resolved_name: str | None = None
    is_primary: bool
    contact_details: dict[str, Any] = Field(default_factory=dict)
    metadata: dict[str, Any] = Field(default_factory=dict, validation_alias="metadata_")
    created_at: datetime
    updated_at: datetime


# == ContractSecurity (bonds / guarantees / insurance) =====================


SECURITY_TYPES = (
    "performance_bond|payment_bond|payment_performance_bond|advance_payment_bond|retention_bond|"
    "parent_company_guarantee|bank_guarantee|insurance_pl|insurance_car|"
    "insurance_pi|other"
)
SECURITY_STATUSES = "required|received|active|expired|released|claimed"


class ContractSecurityCreate(BaseModel):
    """Create a bond / guarantee / insurance record on a contract."""

    model_config = ConfigDict(str_strip_whitespace=True)

    contract_id: UUID
    security_type: str = Field(default="other", pattern=rf"^({SECURITY_TYPES})$")
    reference: str | None = Field(default=None, max_length=120)
    provider_name: str = Field(default="", max_length=255)
    amount: Decimal18_4 = Field(default=Decimal("0"), ge=0, lt=_MONEY_LIMIT)
    currency: str = Field(default="", max_length=3)
    percent_of_contract: Decimal7_4 | None = Field(default=None, ge=0, le=100)
    valid_from: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    valid_to: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    status: str = Field(default="required", pattern=rf"^({SECURITY_STATUSES})$")
    document_id: UUID | None = None
    # A bond for both payment and performance only: the cover per kind, empty for the face amount.
    performance_cover: Decimal18_4 | None = Field(default=None, gt=0, lt=_MONEY_LIMIT)
    payment_cover: Decimal18_4 | None = Field(default=None, gt=0, lt=_MONEY_LIMIT)
    notes: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class ContractSecurityUpdate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    security_type: str | None = Field(default=None, pattern=rf"^({SECURITY_TYPES})$")
    reference: str | None = Field(default=None, max_length=120)
    provider_name: str | None = Field(default=None, max_length=255)
    amount: Decimal18_4 | None = Field(default=None, ge=0, lt=_MONEY_LIMIT)
    currency: str | None = Field(default=None, max_length=3)
    percent_of_contract: Decimal7_4 | None = Field(default=None, ge=0, le=100)
    valid_from: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    valid_to: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    status: str | None = Field(default=None, pattern=rf"^({SECURITY_STATUSES})$")
    document_id: UUID | None = None
    performance_cover: Decimal18_4 | None = Field(default=None, gt=0, lt=_MONEY_LIMIT)
    payment_cover: Decimal18_4 | None = Field(default=None, gt=0, lt=_MONEY_LIMIT)
    notes: str | None = None
    metadata: dict[str, Any] | None = None


class ContractSecurityResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: UUID
    contract_id: UUID
    security_type: str
    reference: str | None = None
    provider_name: str
    amount: Decimal
    currency: str
    percent_of_contract: Decimal | None = None
    valid_from: str | None = None
    valid_to: str | None = None
    status: str
    document_id: UUID | None = None
    notes: str | None = None
    guarantee_id: UUID | None = None
    performance_cover: Decimal | None = None
    payment_cover: Decimal | None = None
    metadata: dict[str, Any] = Field(default_factory=dict, validation_alias="metadata_")
    created_at: datetime
    updated_at: datetime


# == EOTClaim (extension-of-time claims) ===================================


EOT_STATUSES = "draft|submitted|under_review|granted|partially_granted|rejected|withdrawn"
# Statuses that represent a final decision on an EOT claim.
EOT_DECISIONS = "granted|partially_granted|rejected"


class EOTClaimCreate(BaseModel):
    """Create an extension-of-time claim (always starts in ``draft``)."""

    model_config = ConfigDict(str_strip_whitespace=True)

    contract_id: UUID
    eot_number: str | None = Field(default=None, max_length=40)
    cause_category: str = Field(default="other", max_length=80)
    description: str = Field(default="", max_length=4000)
    days_claimed: int = Field(default=0, ge=0)
    claim_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    linked_delay_event_id: UUID | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class EOTClaimUpdate(BaseModel):
    """Partial update for an EOT claim.

    Status changes are driven only by the dedicated submit / decide / withdraw
    endpoints (FSM + event emission), so ``status``, ``days_granted`` and the
    decision fields are intentionally not editable here.
    """

    model_config = ConfigDict(str_strip_whitespace=True)

    eot_number: str | None = Field(default=None, max_length=40)
    cause_category: str | None = Field(default=None, max_length=80)
    description: str | None = Field(default=None, max_length=4000)
    days_claimed: int | None = Field(default=None, ge=0)
    claim_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    linked_delay_event_id: UUID | None = None
    metadata: dict[str, Any] | None = None


class EOTDecisionRequest(BaseModel):
    """Body for ``POST /eot-claims/{id}/decide``.

    ``decision`` is the target status (granted / partially_granted / rejected).
    ``days_granted`` is clamped server-side to ``[0, days_claimed]`` so a
    decision can never grant more time than was claimed. A rejected claim
    grants zero days regardless of the supplied value.
    """

    model_config = ConfigDict(str_strip_whitespace=True)

    decision: str = Field(..., pattern=rf"^({EOT_DECISIONS})$")
    days_granted: int = Field(default=0, ge=0)
    decision_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    revised_completion_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")


class EOTClaimResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: UUID
    contract_id: UUID
    eot_number: str
    cause_category: str
    description: str
    days_claimed: int
    days_granted: int
    claim_date: str | None = None
    decision_date: str | None = None
    status: str
    revised_completion_date: str | None = None
    linked_delay_event_id: UUID | None = None
    metadata: dict[str, Any] = Field(default_factory=dict, validation_alias="metadata_")
    created_at: datetime
    updated_at: datetime


# == ContractDocument (documents register) =================================


#: What a registered contract document is. The close-out roles are the
#: evidence a retention release asks for (see the progress billing block of
#: the regional packs); they are neutral names, not any form's number.
DOC_ROLES = (
    "executed_agreement|drawing|specification|bond|insurance|correspondence|variation|"
    "certificate_substantial_completion|acceptance_protocol|affidavit_payment_of_debts|"
    "affidavit_release_of_liens|consent_of_surety|final_lien_waiver|final_invoice|other"
)


class ContractDocumentCreate(BaseModel):
    """Register a document against a contract."""

    model_config = ConfigDict(str_strip_whitespace=True)

    contract_id: UUID
    document_id: UUID | None = None
    doc_role: str = Field(default="other", pattern=rf"^({DOC_ROLES})$")
    title: str = Field(default="", max_length=500)
    version: str = Field(default="", max_length=40)
    metadata: dict[str, Any] = Field(default_factory=dict)


class ContractDocumentUpdate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    document_id: UUID | None = None
    doc_role: str | None = Field(default=None, pattern=rf"^({DOC_ROLES})$")
    title: str | None = Field(default=None, max_length=500)
    version: str | None = Field(default=None, max_length=40)
    metadata: dict[str, Any] | None = None


class ContractDocumentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: UUID
    contract_id: UUID
    document_id: UUID | None = None
    doc_role: str
    title: str
    version: str
    metadata: dict[str, Any] = Field(default_factory=dict, validation_alias="metadata_")
    created_at: datetime
    updated_at: datetime


# == ContractMilestone (milestones / payment schedule) =====================


MILESTONE_TRIGGERS = "date|completion|approval"
MILESTONE_STATUSES = "pending|reached|invoiced|paid"
#: What a payment-plan instalment is for. The statutory deposit ceilings read
#: ``deposit``; nothing infers it from the order or the dates.
MILESTONE_KINDS = "deposit|progress|final"


class ContractMilestoneCreate(BaseModel):
    """Create a contract milestone / payment-schedule entry."""

    model_config = ConfigDict(str_strip_whitespace=True)

    contract_id: UUID
    code: str = Field(default="", max_length=80)
    name: str = Field(default="", max_length=500)
    planned_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    value: Decimal18_4 | None = None
    percent_of_contract: Decimal7_4 | None = Field(default=None, ge=0, le=100)
    trigger: str = Field(default="date", pattern=rf"^({MILESTONE_TRIGGERS})$")
    status: str = Field(default="pending", pattern=rf"^({MILESTONE_STATUSES})$")
    kind: str = Field(default="progress", pattern=rf"^({MILESTONE_KINDS})$")
    lag_days: int = Field(default=0, ge=0, le=365)
    payment_terms_days: int | None = Field(default=None, ge=0, le=365)
    client_visible: bool = False
    metadata: dict[str, Any] = Field(default_factory=dict)


class ContractMilestoneUpdate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    code: str | None = Field(default=None, max_length=80)
    name: str | None = Field(default=None, max_length=500)
    planned_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    value: Decimal18_4 | None = None
    percent_of_contract: Decimal7_4 | None = Field(default=None, ge=0, le=100)
    trigger: str | None = Field(default=None, pattern=rf"^({MILESTONE_TRIGGERS})$")
    status: str | None = Field(default=None, pattern=rf"^({MILESTONE_STATUSES})$")
    kind: str | None = Field(default=None, pattern=rf"^({MILESTONE_KINDS})$")
    lag_days: int | None = Field(default=None, ge=0, le=365)
    payment_terms_days: int | None = Field(default=None, ge=0, le=365)
    client_visible: bool | None = None
    metadata: dict[str, Any] | None = None


class ContractMilestoneResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: UUID
    contract_id: UUID
    code: str
    name: str
    planned_date: str | None = None
    value: Decimal | None = None
    percent_of_contract: Decimal | None = None
    trigger: str
    status: str
    kind: str = "progress"
    activity_id: UUID | None = None
    schedule_id: UUID | None = None
    lag_days: int = 0
    payment_terms_days: int | None = None
    forecast_reached_date: str | None = None
    forecast_due_date: str | None = None
    reached_at: str | None = None
    client_visible: bool = False
    metadata: dict[str, Any] = Field(default_factory=dict, validation_alias="metadata_")
    created_at: datetime
    updated_at: datetime


# Payment plan: instalments that follow the schedule =======================


class ContractMilestoneActivityLink(BaseModel):
    """Which schedule activity an instalment follows; ``null`` stops following one."""

    activity_id: UUID | None


class ContractMilestoneLinkResponse(ContractMilestoneResponse):
    """The instalment after linking, with anything the person should know about the link.

    ``warnings`` holds codes, not sentences: ``date_trigger_ignores_schedule``
    (the instalment's trigger is a fixed date, so the link does not move it).
    Linking an activity that is not a milestone is refused outright (422
    ``activity_not_milestone``), so it never appears here.
    """

    warnings: list[str] = Field(default_factory=list)


class PaymentPlanLine(ContractMilestoneResponse):
    """One instalment as the plan reads today.

    ``forecast_reached_date`` and ``forecast_due_date`` are worked out from the
    linked activity's current finish when the plan is read, not copied from
    the stored columns, which schedule events refresh.
    """

    forecast_at: str | None = None
    #: When the instalment would fall due on the contract's own date, lag and
    #: terms applied; the baseline ``forecast_due_date`` moved from.
    planned_due_date: str | None = None
    amount: Decimal
    activity_name: str | None = None
    activity_missing: bool = False
    client_status: str
    days_moved: int | None = None
    claim_id: UUID | None = None
    claim_status: str | None = None


class PaymentPlanFinding(BaseModel):
    """A failed ``payment_plan`` rule, worded in the caller's language."""

    rule_id: str
    severity: str
    message: str
    element_ref: str | None = None
    suggestion: str | None = None
    details: dict[str, str] = Field(default_factory=dict)


class PaymentPlanResponse(BaseModel):
    """A contract's payment plan: its instalments, their totals and the rule findings."""

    contract_id: UUID
    currency: str
    contract_total: Decimal
    scheduled_total: Decimal
    percent_scheduled: Decimal | None = None
    default_payment_terms_days: int | None = None
    lines: list[PaymentPlanLine] = Field(default_factory=list)
    findings: list[PaymentPlanFinding] = Field(default_factory=list)


# Final-account readiness checklist (close-out conditions) ==================


class FinalAccountCheckItemResponse(BaseModel):
    """One close-out condition in the final-account readiness checklist."""

    key: str
    status: str
    reason: str
    based_on: dict[str, str] = Field(default_factory=dict)


class FinalAccountChecklistResponse(BaseModel):
    """Final-account (close-out) readiness checklist for a contract.

    Each item is a close-out condition evaluated from data the contract already
    stores. ``ready`` is true only when every applicable check passed and at
    least one applies; ``completion_percent`` counts passed over applicable
    checks (not-applicable checks excluded), guarded against a zero divisor.
    """

    contract_id: UUID
    ready: bool
    completion_percent: Decimal
    passed_count: int
    applicable_count: int
    total_count: int
    items: list[FinalAccountCheckItemResponse] = Field(default_factory=list)


# Authored clause templates ================================================
#
# The built-in standard forms are module constants that nobody can edit, so
# nothing here describes them: they enter the API through the same read
# endpoints, normalised by ``ContractTemplateRepository.list_all``. These
# schemas cover the authoring side only.

# Built from the column domain rather than restated, so a risk grade cannot be
# accepted by the schema and refused by the service, or the reverse. Sorted for
# a stable pattern; alternation order does not matter.
CLAUSE_RISK_PATTERN = "|".join(sorted(CLAUSE_RISK_LEVELS))

# There is deliberately no status pattern here. A status is never accepted from
# a request: it is set by creating, publishing or archiving, each of which is
# its own endpoint. ``TEMPLATE_STATUSES`` in ``models`` is what those write and
# what the tests assert the API never steps outside of.


class TemplateClauseInput(BaseModel):
    """One clause as the author typed it.

    ``number`` is a string because clause numbering is not arithmetic: "14.3",
    "X7" and "2.32" all have to survive a round trip unchanged.
    """

    model_config = ConfigDict(str_strip_whitespace=True)

    number: str = Field(..., min_length=1, max_length=40)
    title: str = Field(default="", max_length=500)
    body: str = Field(default="")
    sort_order: int | None = Field(default=None, ge=0)
    risk_level: str = Field(default="none", pattern=rf"^({CLAUSE_RISK_PATTERN})$")
    risk_note: str = Field(default="")
    is_optional: bool = False


class TemplateClauseResponse(BaseModel):
    """One clause of an authored template version."""

    id: UUID | None = None
    number: str
    title: str
    body: str
    sort_order: int
    risk_level: str
    risk_note: str
    is_optional: bool


class ContractTemplateCreate(BaseModel):
    """Author a new template. It starts at version 1, in draft.

    ``code`` may not name a built-in standard form. Shadowing one would make
    the catalogue ambiguous, and the service refuses it rather than deciding
    which of the two a later lookup meant.
    """

    model_config = ConfigDict(str_strip_whitespace=True)

    code: str = Field(..., min_length=1, max_length=80)
    name: str = Field(..., min_length=1, max_length=500)
    # Free text, not a whitelist: a national standard form we have never heard
    # of must not need a migration to be grouped.
    family: str = Field(default="", max_length=40)
    description: str = Field(default="")
    retention_release_event: ReleaseEvent = Field(
        default="substantial_completion",
        pattern=rf"^({RETENTION_RELEASE_EVENTS})$",
    )
    clauses: list[TemplateClauseInput] = Field(default_factory=list)


class ContractTemplateUpdate(BaseModel):
    """Edit the header of a draft version.

    Neither ``code`` nor ``version`` is here. Together they are the identity of
    the row and the thing a contract stores, so renaming either would break
    the reference the contract holds.
    """

    model_config = ConfigDict(str_strip_whitespace=True)

    name: str | None = Field(default=None, min_length=1, max_length=500)
    family: str | None = Field(default=None, max_length=40)
    description: str | None = None
    retention_release_event: ReleaseEvent | None = Field(
        default=None,
        pattern=rf"^({RETENTION_RELEASE_EVENTS})$",
    )


class ContractTemplateForkRequest(BaseModel):
    """Copy a built-in standard form into an authored draft under a new code."""

    model_config = ConfigDict(str_strip_whitespace=True)

    new_code: str = Field(..., min_length=1, max_length=80)
    new_name: str | None = Field(default=None, max_length=500)


class TemplateClauseSetRequest(BaseModel):
    """Replace the whole clause set of a draft version.

    Whole-set rather than per-clause because clause order and numbering are one
    document: renumbering 14.3 to 14.4 while 14.4 exists is a legal edit of the
    document and an illegal sequence of row updates.
    """

    clauses: list[TemplateClauseInput] = Field(default_factory=list)


class ContractTemplateResponse(BaseModel):
    """One template version, with its clauses when they were loaded.

    Both halves of the namespace answer in this shape. ``id`` and ``lineage_id``
    are optional because a built-in standard form is a module constant and has
    neither: it is identified by its code alone and reports version 0. Every
    other field is filled for both halves, so a reader never has to branch.
    """

    id: UUID | None = None
    code: str
    version: int
    lineage_id: UUID | None = None
    name: str
    family: str = ""
    description: str = ""
    retention_release_event: ReleaseEvent
    status: str
    published_at: datetime | None = None
    published_by: str | None = None
    derived_from_builtin: str | None = None
    source: str = "authored"
    editable: bool = False
    metadata: dict[str, Any] = Field(default_factory=dict)
    clauses: list[TemplateClauseResponse] | None = None
    clause_count: int | None = None


class TemplateCatalogueEntry(BaseModel):
    """One row of the catalogue a user picks from.

    Both halves of the namespace arrive in this shape. ``source`` says which
    half, and ``editable`` says whether the pencil should be drawn: a built-in
    is a constant and a published version is frozen, so both are false.
    ``version`` is 0 for a built-in rather than null, so the field never
    changes type and a caller can sort on it without branching.
    """

    code: str
    name: str
    family: str
    description: str = ""
    retention_release_event: ReleaseEvent
    clause_count: int
    source: str
    editable: bool
    version: int
    status: str
    derived_from_builtin: str | None = None
    template_id: UUID | None = None


# ── E-signature bridge ───────────────────────────────────────────────────


class ContractSignatoryEntry(BaseModel):
    """One expected signatory when the caller overrides the derived map."""

    model_config = ConfigDict(str_strip_whitespace=True)

    name: str = Field(..., min_length=1, max_length=255)
    role: str = Field(..., min_length=1, max_length=64)
    required: bool = True


class ContractSigningSessionOpen(BaseModel):
    """Body for ``POST /contracts/{id}/signing-session``.

    Everything is optional. Left alone, the signatories are derived from the
    contract's own party register, which is the answer that stays right when the
    parties change.

    ``provider_capability`` is deliberately not pattern-validated here. The
    vocabulary of signature capabilities belongs to the signing module, and
    restating it in this file would give the platform two lists that drift. The
    signing schema rejects an unknown value and the service turns that into a
    422 naming the field.
    """

    model_config = ConfigDict(str_strip_whitespace=True)

    provider_capability: str = Field(default="simple_electronic", max_length=64)
    expires_at: datetime | None = None
    signatories: list[ContractSignatoryEntry] | None = Field(
        default=None,
        description="Override the signatory map derived from the contract parties.",
    )


class ContractSigningSessionResponse(BaseModel):
    """One signing session opened against a contract.

    ``content_hash_current`` and ``stale_signatories`` are the reason this is not
    just the raw session row. A contract can be edited while it is out for
    signature, and when it is, everyone who already signed signed different
    paper. Those two fields say so in the shape the screen needs: a flag for the
    banner, and the names for the list of who has to sign again.
    """

    id: UUID
    document_ref: str
    document_content_hash: str
    provider_capability: str
    # What the signing registry resolved to, not what was asked for. None when
    # no status derivation has stamped it; never backfilled from the
    # requirement, which is the whole point of carrying both.
    delivered_capability: str | None = None
    status: str
    signatory_map: list[dict[str, Any]] = Field(default_factory=list)
    expires_at: datetime | None = None
    created_at: datetime | None = None
    content_hash_current: bool
    stale_signatories: list[str] = Field(default_factory=list)
    signed_roles: list[str] = Field(default_factory=list)


class SovReconcileConfirm(BaseModel):
    """Body for ``POST /contracts/{id}/sov/reconcile-change-orders``.

    The source keys the person ticked in the preview. The server posts only
    when every one of them is still on offer; the ones left unticked stay on
    offer.
    """

    source_keys: list[str] = Field(..., min_length=1, max_length=500)


class SovReconcileExclusion(BaseModel):
    """Body for ``POST /contracts/{id}/sov/reconcile-change-orders/exclusions``.

    ``excluded=True`` sets the change aside as already on the schedule of
    values (a line added by hand), ``False`` takes that decision back.
    """

    source_key: str = Field(..., min_length=1, max_length=120)
    excluded: bool = True
    reason: str = Field(default="", max_length=500)


# == Payment certificate (hakediş) ==========================================


class HakedisLineInput(BaseModel):
    """What a person enters for one manual line of a payment certificate.

    ``state`` is ``value`` with an ``amount`` or a ``pct`` of the line's base,
    ``not_applicable`` with the reason as ``note``, or ``unset`` to remove the
    entry so the line is held again.
    """

    model_config = ConfigDict(str_strip_whitespace=True)

    state: str = Field(..., pattern=r"^(value|not_applicable|unset)$")
    amount: Decimal | None = Field(default=None, max_digits=18, decimal_places=4)
    pct: Decimal9_4 | None = Field(default=None, ge=0, le=100)
    note: str = Field(default="", max_length=2000)


class HakedisOptionsInput(BaseModel):
    """Whether this certificate is the final one. Stated by a person, never inferred."""

    is_final: bool


class HakedisTaxChoice(BaseModel):
    """A person's decision on one tax: a category, not applicable with a reason, or undecided."""

    model_config = ConfigDict(str_strip_whitespace=True)

    state: str = Field(..., pattern=r"^(selected|not_applicable|unset)$")
    code: str = Field(default="", max_length=64)
    reason: str = Field(default="", max_length=500)


class HakedisTaxesInput(BaseModel):
    """The tax choices of one certificate and the two facts about the buyer.

    No amount is sent: the base of every tax is the certificate's own. A field
    left out keeps its stored value, so an empty body recalculates the taxes
    on the certificate's current amounts.
    """

    model_config = ConfigDict(str_strip_whitespace=True)

    vat_withholding: HakedisTaxChoice | None = None
    income_withholding: HakedisTaxChoice | None = None
    stamp_duty: HakedisTaxChoice | None = None
    buyer_is_designated: bool | None = None
    work_value_incl_vat: Decimal | None = Field(default=None, ge=0, max_digits=18, decimal_places=4)
    work_value_note: str | None = Field(default=None, max_length=500)

    def choices(self) -> dict[str, Any]:
        """The choices that were sent, as the tax calculation reads them; ``None`` for one left out."""
        from app.core.payment_taxes import Choice  # noqa: PLC0415

        sent: dict[str, Any] = {}
        for kind in ("vat_withholding", "income_withholding", "stamp_duty"):
            item = getattr(self, kind)
            sent[kind] = Choice(item.state, item.code, item.reason) if item is not None else None  # type: ignore[arg-type]
        return sent

    def buyer_facts(self) -> dict[str, Any]:
        """The facts about the buyer that were sent, an explicit null included."""
        names = ("buyer_is_designated", "work_value_incl_vat", "work_value_note")
        return {name: getattr(self, name) for name in names if name in self.model_fields_set}


class HakedisResponse(BaseModel):
    """A payment certificate as the screen reads it. Every amount is a string.

    The nested objects are documented with the endpoint; they are passed
    through as built so the screen and the printed document read one model.
    """

    source_kind: str
    source_id: UUID
    project_id: UUID
    reference: str
    status: str
    locale: str
    locales: list[str]
    layout_available: bool
    editable: bool
    frozen: bool
    frozen_at: str | None = None
    is_draft: bool
    currency: str
    country_code: str
    flavour: str
    header: dict[str, Any]
    works: dict[str, Any]
    summary: list[dict[str, Any]]
    notes: list[dict[str, Any]]
    taxes: dict[str, Any]
    options: dict[str, Any]
    signature_roles: list[dict[str, Any]]
    carried_total: str | None = None
    findings: list[dict[str, Any]]
    can_certify: bool


# ── Price adjustment by weighted cost indices ────────────────────────────


class PriceAdjustmentCoefficientIn(BaseModel):
    """One variable item: its coefficient and either its two index values or the series to read them from."""

    model_config = ConfigDict(str_strip_whitespace=True)

    item: str = Field(..., min_length=1, max_length=120)
    coefficient: FiniteDecimal
    base_index: FiniteDecimal | None = None
    current_index: FiniteDecimal | None = None
    # A cost-index series of the price_index module; its points for
    # ``base_period`` and ``current_period`` are read when the values are not sent.
    index_series_id: UUID | None = None


class PriceAdjustmentComputeRequest(BaseModel):
    """One settlement of a weighted index price adjustment."""

    model_config = ConfigDict(str_strip_whitespace=True)

    regime: str = Field(..., min_length=1, max_length=60)
    value_subject: FiniteDecimal
    coefficients: list[PriceAdjustmentCoefficientIn] = Field(..., min_length=1, max_length=50)
    base_period: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}$")
    current_period: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}$")
    #: The portion not subject to adjustment the contract data states, for a
    #: regime that has one (South Africa's Haylett formula); its default otherwise.
    non_adjustable_portion: FiniteDecimal | None = None


class PriceAdjustmentComputeResponse(BaseModel):
    """The adjustment: positive is owed to the contractor, negative is deducted."""

    regime: str
    value_subject: str
    fixed_portion: str
    items: list[dict[str, str]]
    total: str


# ── Contractual completion date ────────────────────────────────────────────


class CompletionUpdate(BaseModel):
    """The date the works are due as first agreed. Without a date the record is cleared."""

    model_config = ConfigDict(str_strip_whitespace=True)

    completion_date: date | None = None
    #: Clause, letter or award document the date is taken from.
    source: str | None = Field(default=None, max_length=500)
    day_basis: Literal["calendar", "working"] = "calendar"
    calendar_id: UUID | None = None


class CompletionCountRequest(BaseModel):
    """Count an extension that names no contract on this one, or stop counting it."""

    kind: Literal["change_order", "variation_order", "contract_eot", "variation_eot"]
    id: UUID
    counted: bool = True


class CompletionCalendar(BaseModel):
    """A work calendar of the project the extensions can be counted in."""

    id: UUID
    name: str


class CompletionExtension(BaseModel):
    """One extension of time with the record it comes from."""

    kind: str
    id: UUID
    code: str
    title: str
    #: None: granted without a recorded figure.
    days: int | None
    decided_at: str | None = None
    #: Other records of the same extension; not counted again.
    also: list[str] = Field(default_factory=list)
    #: Counted extensions from another register with the same number of days.
    may_repeat: list[str] = Field(default_factory=list)
    #: True when a person counted it on this contract, so that can be taken back.
    assigned: bool = False


class CompletionForecast(BaseModel):
    """When a working schedule finishes, and how many calendar days after the revised date."""

    schedule_id: UUID
    name: str
    finish: str
    difference_days: int | None = None


class ContractCompletion(BaseModel):
    """The contractual completion date as agreed, as extended, and beside the forecast.

    ``granted_days`` and ``revised_date`` are null while an extension has no
    recorded figure or the chosen work calendar no longer exists.
    ``stated_date`` is the date the latest decision names itself; where it
    differs from ``revised_date`` both are shown.
    """

    contract_id: UUID
    completion_date: str | None = None
    source: str | None = None
    day_basis: str = "calendar"
    calendar_id: UUID | None = None
    calendar_missing: bool = False
    calendars: list[CompletionCalendar] = Field(default_factory=list)
    extensions: list[CompletionExtension] = Field(default_factory=list)
    unassigned: list[CompletionExtension] = Field(default_factory=list)
    granted_days: int | None = None
    revised_date: str | None = None
    stated_date: str | None = None
    stated_source: str | None = None
    forecasts: list[CompletionForecast] = Field(default_factory=list)


class ContractCompletionLine(BaseModel):
    """A contract with a completion date, for the schedule page."""

    contract_id: UUID
    code: str
    title: str
    completion_date: str
    granted_days: int | None = None
    revised_date: str | None = None
    forecasts: list[CompletionForecast] = Field(default_factory=list)


class ContractCompletionListResponse(BaseModel):
    """One page of contracts with a completion date; ``total`` counts all that state one."""

    items: list[ContractCompletionLine] = Field(default_factory=list)
    total: int = 0
    offset: int = 0
    limit: int = 50
