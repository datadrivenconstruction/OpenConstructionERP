# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠BOQ Pydantic schemas - request/response models.

Defines create, update, and response schemas for BOQs, positions, markups,
structured (sectioned) BOQ responses, templates, and activity log entries.

Numeric values (quantity, unit_rate, total) are stored as strings in
SQLite-compatible models and are exposed on ``PositionResponse`` as plain
decimal strings, not floats - see the BUG-B-011 note on that schema for why.
Schemas that carry a measurement with no money beside it may still type it as
a float; each schema states which it uses.
"""

from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Literal
from uuid import UUID

from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    computed_field,
    field_serializer,
    field_validator,
    model_validator,
)

from app.core.decimal_types import FiniteDecimal
from app.modules.boq.base_date import ACCEPTED_SHAPES, price_base_day

#: What a price stands on, as a closed vocabulary - issue #453.
#:
#: Ordered from the strongest evidence to the weakest, and that order is the
#: point of the list rather than a tidiness: the question these values exist to
#: answer is what share of the money on an offer is backed by something outside
#: the organisation, and a reader who has to remember which half of an
#: unordered list is external cannot answer it at a glance.
#:
#: * ``invoice``       a paid invoice for the same scope
#: * ``quotation``     a supplier or subcontractor quotation for this job
#: * ``price_list``    a published list or catalogue price
#: * ``contract_rate`` a rate fixed by the contract or imposed by the client
#: * ``norm``          a published norm or cost index
#: * ``historic``      the organisation's own cost history
#: * ``judgement``     professional judgement, with nothing external behind it
#:
#: The first five are external and the last two are internal. That split is
#: NOT encoded here, on purpose: it is what a KPI filter says, and a
#: deployment whose auditor treats its own history as evidence is entitled to
#: draw the line elsewhere without editing the platform.
PRICE_BASIS_VALUES: tuple[str, ...] = (
    "invoice",
    "quotation",
    "price_list",
    "contract_rate",
    "norm",
    "historic",
    "judgement",
)

PRICE_BASIS_PATTERN: str = f"^({'|'.join(PRICE_BASIS_VALUES)})$"

PRICE_BASIS_DESCRIPTION: str = (
    "What the price on this line stands on. This is NOT ``source``, which "
    "records how the row was entered: a hand-typed row can have an invoice "
    "behind it and a catalogue row can rest on a guess. One of: "
    + ", ".join(PRICE_BASIS_VALUES)
    + ". Unset means nobody has said, which is not the same as ``judgement``."
)


# Probe-A scenario 11: hard cap on ``quantity * unit_rate``. A 1e10 × 1e10
# input would compute to 1e20, which is far beyond any plausible
# construction line item and likely indicates fat-fingered input or
# unit confusion (e.g. m³ vs mm³). Capping at 1e15 still allows
# trillion-EUR megaprojects (gas pipelines, civil works) while
# catching obvious overflow before it hits the DB. ``Decimal`` is used
# throughout so the comparison is exact, not float-approximate.
POSITION_TOTAL_CAP: Decimal = Decimal("1e15")


def _check_position_total_cap(
    quantity: float | None,
    unit_rate: float | Decimal | None,
) -> None:
    """Reject ``quantity * unit_rate`` totals beyond ``POSITION_TOTAL_CAP``.

    Raises ``ValueError`` (which Pydantic surfaces as a 422) when the
    product exceeds the cap. Either side being ``None`` means "no
    change" on update - skip the check; the existing stored value
    governs the effective total.
    """
    if quantity is None or unit_rate is None:
        return
    try:
        product = Decimal(str(quantity)) * Decimal(str(unit_rate))
    except (InvalidOperation, ValueError):
        # Bad numeric input is caught by the per-field validators; this
        # cross-field check just bails out so we don't double-report.
        return
    if product > POSITION_TOTAL_CAP:
        raise ValueError(
            "Position total exceeds reasonable limit. Check quantity and unit rate.",
        )


# ── v3 §10 money serialisation helper ─────────────────────────────────────
# Money fields are stored / accepted as ``Decimal`` but emitted as plain
# decimal *strings* in JSON. Float forces every consumer to parse a
# locale-coloured number and silently drops precision past ~15 sig figs.
# This is the canonical helper mirrored by sibling modules
# (match_elements, bim_hub) - keep them in sync.
def _serialise_money(v: Decimal | None) -> str | None:
    if v is None:
        return None
    if not isinstance(v, Decimal):
        try:
            v = Decimal(str(v))
        except (InvalidOperation, ValueError):
            return "0"
    if not v.is_finite():
        return "0"
    return format(v, "f")


def _sanitise_free_text(value: str | None) -> str | None:
    """Strip XSS-dangerous HTML from free-text BOQ fields (BUG-326/389).

    BOQ names and descriptions are rendered in multiple places in the
    frontend (BOQ editor, reports, exports), some of which historically
    used ``dangerouslySetInnerHTML``. Scrubbing at the schema layer means
    the database never stores a ``<script>`` payload, regardless of
    which handler accepted the write.
    """
    if value is None:
        return value
    from app.core.sanitize import strip_dangerous_html

    return strip_dangerous_html(value)


#: What a caller is told when it puts a tax rate on a bill of quantities.
#:
#: A bill's consumption tax is a markup row of category ``tax``. It has never
#: been a column: ``BOQ`` does not declare ``tax_rate``, the service never
#: reads or writes it, and ``BOQTotals`` says outright that the matching
#: output fields hold their defaults for wire compatibility only. The input
#: side went on advertising the field with a worked example anyway, and the
#: two paths lost the value differently. ``create_boq`` builds its ``BOQ``
#: from a named field list, so a rate sent to ``POST /boqs/`` was dropped and
#: the caller got 201. ``update_boq`` dumps the payload straight into
#: ``BOQRepository.update_fields``, so a rate sent to ``PATCH /boqs/{id}``
#: reached ``update(BOQ).values(tax_rate=...)`` and raised
#: ``CompileError: Unconsumed column names: tax_rate``, which the global
#: handler at ``app.main`` turns into an opaque 500.
#:
#: Refusing it is the answer this file already gives a ``per_unit`` markup
#: (see ``MarkupCreate.markup_type``): a value the engine has no way to use is
#: rejected at the schema rather than accepted and dropped.
TAX_RATE_NOT_STORED_MESSAGE = (
    "A bill of quantities does not store a tax rate. Consumption tax is a markup row of "
    "category 'tax' - add one with POST /boqs/{boq_id}/markups/ (markup_type 'percentage', "
    "percentage '19', apply_to 'cumulative' to charge it on the marked-up total). Omit "
    "tax_rate, or send null."
)


def _refuse_stored_tax_rate(value: Any) -> Any:
    """Refuse a tax rate on a bill, naming the markup row that carries one.

    Runs before coercion so that every non-null input gets this answer rather
    than a bound or type message about a number that would be thrown away
    whatever its value.

    Args:
        value: Whatever the caller sent for ``tax_rate``.

    Returns:
        ``value`` unchanged, which is only reached when it is ``None``.

    Raises:
        ValueError: When the caller sent anything other than ``None``.
            Pydantic turns it into the 422 entry for this field, and the
            handler in ``app.main`` passes the message through untranslated,
            the same as every other constraint message on these schemas.
    """
    if value is not None:
        raise ValueError(TAX_RATE_NOT_STORED_MESSAGE)
    return value


#: The ``tax_date`` field's description, shared by create and update.
TAX_DATE_DESCRIPTION = (
    "The date the bill's VAT is resolved on, when it differs from the price base: a bill priced "
    "at 2025 rates for works carried out in 2026 is taxed at the 2026 rate. Same shapes as "
    "base_date (2026-03-15, 2026-03, 2026-Q1, 2026; a period is read as its first day). Null or "
    "blank means the bill is taxed on its base_date."
)


def _readable_tax_date(value: str | None) -> str | None:
    """Accept a tax date only in a shape the tax lookup can read.

    ``base_date`` stores whatever it is sent and reports an unreadable value,
    because rows written before its parser existed hold such values. A tax
    date has no such rows, and storing one the lookup cannot read would tax
    the bill at today's rate while its own field said otherwise, so it is
    refused here instead.

    Args:
        value: The stripped ``tax_date`` the caller sent, or ``None``.

    Returns:
        The value, or ``None`` for a blank, which means "follow the base date".

    Raises:
        ValueError: When the value is not a day, month, quarter or year.
    """
    if value is None or not value.strip():
        return None
    if price_base_day(value) is None:
        raise ValueError(
            f"tax_date {value!r} is not a date the tax lookup can read; "
            f"state a day, a month, a quarter or a year ({', '.join(ACCEPTED_SHAPES)})"
        )
    return value.strip()


# ── BOQ schemas ───────────────────────────────────────────────────────────────


class BOQCreate(BaseModel):
    """Create a new Bill of Quantities."""

    model_config = ConfigDict(str_strip_whitespace=True)

    project_id: UUID = Field(..., description="UUID of the parent project")
    name: str = Field(
        ...,
        min_length=1,
        max_length=255,
        description="BOQ name (must be at least 1 character)",
        examples=["Detailed Estimate Phase 1"],
    )
    description: str = Field(
        default="",
        max_length=5000,
        description="Optional description of the BOQ scope",
        examples=["Full BOQ for structural and architectural works"],
    )
    estimate_type: str | None = Field(
        default=None,
        max_length=50,
        description="Estimate type (e.g. detailed, budget, order_of_magnitude)",
        examples=["detailed"],
    )
    base_date: str | None = Field(
        default=None,
        max_length=20,
        description=(
            "Base date / price level reference: the date the unit rates are current at, and the "
            "date the bill's tax is resolved on unless tax_date says otherwise. A day "
            "(2026-03-15), a month (2026-03), a quarter (2026-Q1) or a year (2026); a period is "
            "read as its first day. Free text by design, so anything else is stored and reported "
            "rather than refused - see app.modules.boq.base_date."
        ),
        examples=["2026-Q2"],
    )
    tax_date: str | None = Field(
        default=None,
        max_length=20,
        description=TAX_DATE_DESCRIPTION,
        examples=["2026-01-01"],
    )
    #: Accepted as ``null`` and refused otherwise - see
    #: :data:`TAX_RATE_NOT_STORED_MESSAGE` for where a bill's tax lives and
    #: what each path used to do with a rate sent here.
    #:
    #: The field keeps its place in the published request schema instead of
    #: being deleted, because ``BOQListItem`` and ``BOQWithSections`` still
    #: emit ``tax_rate`` (always null), so a client that reads a bill and
    #: sends the object back carries a null here and must not be refused for
    #: it. The bounds are gone with the example: a rate is refused whatever
    #: its value, and a ``ge``/``le`` pair in the published schema would go on
    #: saying that some values are acceptable.
    tax_rate: FiniteDecimal | None = Field(
        default=None,
        description=(
            "Not stored on the bill. A bill's consumption tax is a markup row of category "
            "'tax'; see POST /boqs/{boq_id}/markups/. Accepted only as null, so a client "
            "can echo back a bill it read; any other value is refused rather than dropped."
        ),
    )

    @field_validator("name", "description", mode="after")
    @classmethod
    def _sanitise(cls, v: str) -> str:
        return _sanitise_free_text(v) or ""

    @field_validator("tax_rate", mode="before")
    @classmethod
    def _no_stored_tax_rate(cls, v: Any) -> Any:
        return _refuse_stored_tax_rate(v)

    @field_validator("tax_date", mode="after")
    @classmethod
    def _tax_date_readable(cls, v: str | None) -> str | None:
        return _readable_tax_date(v)


class BOQUpdate(BaseModel):
    """Partial update for a BOQ."""

    model_config = ConfigDict(str_strip_whitespace=True)

    name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=5000)
    #: The whole state set a bill of quantities has. ``draft`` is where every
    #: bill starts, ``final`` is what approving one produces, and ``archived``
    #: retires it. There is no separate "approved" state: approval and
    #: finalisation are one act here - ``POST /boqs/{id}/lock`` records the
    #: approver in ``approved_by`` / ``approved_at`` and sets the status to
    #: ``final`` - and ``POST /boqs/{id}/unlock`` returns it to ``draft``.
    status: str | None = Field(
        default=None,
        pattern=r"^(draft|final|archived)$",
        description="Lifecycle state: draft (editable), final (approved), archived (retired).",
        examples=["final"],
    )
    metadata: dict[str, Any] | None = None
    #: Stored in ``metadata["tax_included_in_prices"]``; ``null`` leaves it alone.
    tax_included_in_prices: bool | None = Field(
        default=None,
        description="The unit prices already contain the consumption tax; the printed bill says so instead of a 0% tax line.",
    )
    estimate_type: str | None = Field(default=None, max_length=50)
    base_date: str | None = Field(default=None, max_length=20)
    #: An explicit ``null`` (or blank) clears it, which makes the bill follow
    #: its base date again; leaving the key out leaves it alone.
    tax_date: str | None = Field(default=None, max_length=20, description=TAX_DATE_DESCRIPTION)
    #: Same contract as ``BOQCreate.tax_rate``, plus ``exclude``, which is
    #: load-bearing here and only here. ``BOQService.update_boq`` dumps this
    #: model with ``exclude_unset=True`` and hands the result to
    #: ``update(BOQ).values(**fields)``. An explicit ``null`` is set, so
    #: without ``exclude`` it would survive the dump and reach a table with no
    #: such column, and the round-tripping client this field is kept for would
    #: get the 500 instead of the silent drop. ``exclude`` leaves the
    #: published request schema alone; it only keeps a key the table cannot
    #: take out of the dump. Nothing else can ride it out: the validator above
    #: means ``None`` is the only value that gets this far.
    tax_rate: FiniteDecimal | None = Field(
        default=None,
        exclude=True,
        description=(
            "Not stored on the bill. A bill's consumption tax is a markup row of category "
            "'tax'; see POST /boqs/{boq_id}/markups/. Accepted only as null, so a client "
            "can echo back a bill it read; any other value is refused rather than dropped."
        ),
    )

    @field_validator("name", "description", mode="after")
    @classmethod
    def _sanitise(cls, v: str | None) -> str | None:
        return _sanitise_free_text(v)

    @field_validator("tax_rate", mode="before")
    @classmethod
    def _no_stored_tax_rate(cls, v: Any) -> Any:
        return _refuse_stored_tax_rate(v)

    @field_validator("tax_date", mode="after")
    @classmethod
    def _tax_date_readable(cls, v: str | None) -> str | None:
        return _readable_tax_date(v)


class BOQResponse(BaseModel):
    """BOQ returned from the API."""

    model_config = ConfigDict(
        from_attributes=True,
        populate_by_name=True,
        json_schema_extra={"x-build": "oe-443"},
    )

    id: UUID
    project_id: UUID
    name: str
    description: str
    status: str
    metadata: dict[str, Any] = Field(default_factory=dict, validation_alias="metadata_")
    created_at: datetime
    updated_at: datetime

    @computed_field  # type: ignore[prop-decorator]
    @property
    def tax_included_in_prices(self) -> bool:
        """True when the bill's unit prices already contain the consumption tax."""
        return self.metadata.get("tax_included_in_prices") is True

    # Phase 12.2 lock & revision fields
    base_date: str | None = None
    #: Null when the bill is taxed on its base date.
    tax_date: str | None = None
    estimate_type: str | None = None
    is_locked: bool = False
    parent_estimate_id: UUID | None = None
    approved_by: str | None = None
    approved_at: str | None = None
    #: Issue #435 - set when this bill prices one variation request's scope
    #: instead of the project at large. NULL on every bill that existed
    #: before the column, and on every bill created through ``POST /boqs/``.
    variation_request_id: UUID | None = None
    #: The user who started the bill; null for bills older than the column.
    created_by: UUID | None = None
    #: The main estimate this bill is a branch (variant) of; null for every other bill.
    branch_of_id: UUID | None = None

    # BUG-MATH04: defence-in-depth strip of any residual HTML on output.
    # Input validators only block the *dangerous* subset; legacy rows
    # written before that fix may still contain ``<b>`` etc. Stripping at
    # serialisation guarantees the JSON consumer sees plain text even if
    # storage was ever compromised by a path that bypassed the input
    # validators (bulk import, raw SQL migration, etc.).
    @field_validator("name", "description", mode="after")
    @classmethod
    def _strip_html_on_response(cls, v: str) -> str:
        from app.core.sanitize import sanitise_text

        return sanitise_text(v) or ""


class FxMissingAmount(BaseModel):
    """Money a base-currency total leaves out because its currency has no usable rate."""

    currency: str
    #: In ``currency``, not in the project currency.
    amount: FiniteDecimal = Decimal("0")
    position_count: int = 0

    @field_serializer("amount", when_used="json")
    def _ser_amount(self, v: Decimal) -> str | None:
        return _serialise_money(v)


class UnresolvedMarkup(BaseModel):
    """An active markup line that a total leaves out, and why."""

    id: UUID | None = None
    name: str = ""
    reason: Literal["escalation_index", "final_price", "unreadable_value"]
    detail: str = ""


class TotalFlags(BaseModel):
    """What a total beside these fields leaves out or adds up unconverted."""

    #: False as soon as one of the lists below is not empty.
    is_total_complete: bool = True
    fx_missing: list[FxMissingAmount] = Field(default_factory=list)
    #: Currencies added at face value because the project declares no currency.
    blended_currencies: list[str] = Field(default_factory=list)
    unresolved_markups: list[UnresolvedMarkup] = Field(default_factory=list)
    #: Ordinals of lines whose stored quantity, rate or total is not a number.
    unreadable_lines: list[str] = Field(default_factory=list)


class BOQListItem(BOQResponse, TotalFlags):
    """BOQ summary returned from list endpoints, includes computed grand_total.

    ``grand_total`` is the **final** number a user sees on dashboards: direct
    cost plus all active markups (and taxes when present).  ``direct_cost_total``
    breaks out the same number minus markups, so the two figures are always
    consistent across list / detail / structured endpoints (BUG-008).

    v3 §10 - money emitted as Decimal-as-string. Floats here silently
    truncated very-large totals on listing endpoints and forced every
    consumer to parse a locale-coloured number.
    """

    direct_cost_total: Decimal = Decimal("0")
    markups_total: Decimal = Decimal("0")
    tax_rate: Decimal | None = None
    tax_amount: Decimal = Decimal("0")
    grand_total: Decimal = Decimal("0")
    position_count: int = 0

    @field_serializer(
        "direct_cost_total",
        "markups_total",
        "tax_rate",
        "tax_amount",
        "grand_total",
        when_used="json",
    )
    def _ser_money(self, v: Decimal | None) -> str | None:
        return _serialise_money(v)


#: The most projects one ``POST /boqs/by-projects/`` may ask about. It is the
#: ceiling ``GET /projects/`` puts on its own page, so a client that read its
#: projects in one page can ask for all of their bills in one call.
MAX_PROJECTS_PER_BOQ_LIST = 500


class BOQListByProjectsRequest(BaseModel):
    """The projects whose bill registers ``POST /boqs/by-projects/`` returns."""

    project_ids: list[UUID] = Field(
        ...,
        max_length=MAX_PROJECTS_PER_BOQ_LIST,
        description=(
            "Projects to list the bills of. A repeated id is answered once. An archived project, or "
            "one the caller may not read, is left out of the answer. Every id must name a project, "
            "or the whole request is refused and the refusal names each id that named none."
        ),
    )


# ── Position schemas ───────────────────────────────────────────────────────


class PositionCreate(BaseModel):
    """Create a new BOQ position."""

    model_config = ConfigDict(str_strip_whitespace=True)

    boq_id: UUID = Field(..., description="UUID of the parent BOQ")
    parent_id: UUID | None = Field(default=None, description="Parent position UUID for hierarchical grouping")
    # Issue #601: Documents hub image of the same project. On update an omitted
    # field leaves the association alone and an explicit null removes it.
    image_document_id: UUID | None = None
    ordinal: str = Field(
        ...,
        min_length=1,
        max_length=50,
        description="Position number / ordinal code (e.g. 01.02.003)",
        examples=["01.02.003"],
    )
    description: str = Field(
        default="",
        max_length=5000,
        description="Position description / specification text",
        examples=["Reinforced concrete wall C30/37, 24cm, formwork both sides"],
    )
    unit: str = Field(
        ...,
        min_length=1,
        max_length=20,
        description="Unit of measurement (m, m2, m3, kg, t, pcs, lsum, hr, etc.)",
        examples=["m3"],
    )
    # BUG-MATH02: quantity is REQUIRED on create.  Previously it defaulted to
    # 0.0, so an Excel import with a blank quantity cell silently zero-filled
    # the line and rolled up as €0 instead of being flagged as missing data.
    quantity: float = Field(..., ge=0.0, description="Measured quantity", examples=[125.5])
    # Quantity factor: when ``net_quantity`` is given the stored quantity is
    # net x effective factor (position > section > bill > 1).
    net_quantity: FiniteDecimal | None = Field(default=None, ge=0, description="Measured net quantity")
    quantity_factor: FiniteDecimal | None = Field(
        default=None, gt=0, le=10, description="Waste / bulking factor; None inherits section or bill default"
    )
    quantity_factor_note: str | None = Field(default=None, max_length=500)
    # v3 §10 - money is Decimal-in / Decimal-as-string out. Pydantic v2
    # coerces int/float/str inputs to Decimal so legacy clients still work.
    unit_rate: FiniteDecimal = Field(
        default=Decimal("0"),
        ge=0,
        description="Price per unit",
        examples=["285.00"],
    )
    net_cost_rate: FiniteDecimal | None = Field(default=None, ge=0, description="Net cost rate (contractor's cost)")
    target_rate: FiniteDecimal | None = Field(default=None, ge=0, description="Target rate (budget benchmark)")
    sale_rate: FiniteDecimal | None = Field(default=None, ge=0, description="Sale rate (client price)")
    classification: dict[str, Any] = Field(
        default_factory=dict,
        description="Classification codes (e.g. din276, nrm, masterformat)",
        examples=[{"din276": "330"}],
    )
    source: str = Field(
        default="manual",
        pattern=r"^(manual|cad_import|ai_takeoff|gaeb_import|excel_import|bc3_import|xpwe_import|takeoff|smart_import|smart_import_ai|cad_import_ai|cost_database|assembly|cwicr|enriched|ai_match|formwork)$",
        description=(
            "Data source. One of: manual, cad_import, ai_takeoff, gaeb_import, "
            "excel_import, bc3_import, xpwe_import, takeoff, smart_import, smart_import_ai, "
            "cad_import_ai, cost_database, assembly, cwicr, enriched, ai_match, "
            "formwork."
        ),
        examples=["manual"],
    )
    confidence: float | None = Field(
        default=None,
        ge=0.0,
        le=1.0,
        description="AI confidence score (0.0-1.0). Only for AI-sourced positions",
    )
    risk_dispersion: float | None = Field(
        default=None,
        ge=0.0,
        description=(
            "Estimating standard deviation for this line, as a fraction of its "
            "own amount. Answers how wrong the line could be, which is a "
            "different question from confidence and the one an offer is tested "
            "against. No upper bound: a line can be more uncertain than it is "
            "big. Unset means unjudged, which is not the same as zero."
        ),
        examples=[0.15],
    )
    price_basis: str | None = Field(
        default=None,
        pattern=PRICE_BASIS_PATTERN,
        description=PRICE_BASIS_DESCRIPTION,
        examples=["quotation"],
    )
    cad_element_ids: list[str] = Field(default_factory=list, description="Linked CAD element IDs from canonical format")
    metadata: dict[str, Any] = Field(default_factory=dict, description="Arbitrary metadata")
    wbs_id: str | None = Field(default=None, description="Linked WBS node ID")
    cost_code_id: str | None = Field(default=None, description="Linked cost code ID")
    # Issue #79: link a BOQ position to a CostItem in the cost database
    # (CWICR / regional index / etc.).  Persisted in ``metadata.cost_item_id`` so
    # no schema migration is required; the service validates that the
    # supplied UUID resolves to an active CostItem before persisting.
    cost_item_id: UUID | None = Field(
        default=None,
        description=(
            "UUID of a CostItem in the cost database to link this position to "
            "(typically used together with source='cwicr'). The service "
            "validates that the referenced CostItem exists and is active."
        ),
    )
    # ── Issue #127: BOQ code reuse / linked positions ────────────────────
    reference_code: str | None = Field(
        default=None,
        max_length=64,
        description=(
            "Reusable user-facing code (Sección/Partida/Recurso, e.g. "
            "'0040'). DISTINCT from ``ordinal``: typing an existing code "
            "creates a LINKED INSTANCE that carries the master code's "
            "definition + sub-structure (it does NOT 409). The instance "
            "still gets its own unique auto-assigned ordinal and its own "
            "per-instance quantity. When omitted the service stamps a "
            "stable internal code so the position stays referenceable."
        ),
        examples=["0040"],
    )
    link_mode: Literal["link", "copy", "standalone"] | None = Field(
        default=None,
        description=(
            "Behaviour when ``reference_code`` collides with an existing "
            "code in the project. 'link' (DEFAULT on collision) = create a "
            "linked instance; master-definition edits propagate to it. "
            "'copy' = one-time clone, unlinked (no future propagation). "
            "'standalone' = ignore the collision, plain create. No "
            "collision: always a plain create."
        ),
    )
    # ── Issue #139: insert directly below the selected row ───────────────
    after_position_id: UUID | None = Field(
        default=None,
        description=(
            "Optional UUID of an existing position the new row should be "
            "placed *immediately after* (same BOQ). When set, the new "
            "position's sort_order slots right after that sibling and every "
            "later position shifts down by one - so 'Add position' inserts "
            "below the selected row instead of at the end of the section. "
            "Ignored for the reuse/linked-instance path."
        ),
    )

    # Sanitise + canonicalise; **don't** gate on a fixed catalogue.  Locale
    # spellings (Romanian "Bucat", Bulgarian "бр", Russian "шт", German
    # "Stück", CWICR multi-prefix forms like "100 EA") all round-trip
    # through ``normalise_unit`` lowercased and stripped.  Common synonyms
    # ("tonne" → "t", "metre" → "m") still bucket into canonical forms so
    # aggregations stay coherent.  Only genuinely unsafe shapes (empty,
    # > 30 chars, control chars, HTML / SQL / quote characters) are
    # rejected.
    @field_validator("unit", mode="after")
    @classmethod
    def _check_unit(cls, v: str) -> str:
        from app.modules.boq.units import normalise_unit

        normalised = normalise_unit(v)
        if normalised is None:
            raise ValueError(
                f"unit '{v}' has an unsafe shape - must be 1-30 characters, "
                f"start with a letter or digit, and contain only letters, "
                f"digits, spaces, or any of '. _ - / ² ³ %'"
            )
        return normalised

    # Probe-A scenario 11 - overflow guard. Cross-field check so a
    # 1e10 × 1e10 = 1e20 input fails before it hits the DB rather than
    # silently corrupting BOQ rollups.
    @model_validator(mode="after")
    def _check_total_cap(self) -> "PositionCreate":
        _check_position_total_cap(self.quantity, self.unit_rate)
        return self

    @field_serializer("unit_rate", when_used="json")
    def _ser_unit_rate(self, v: Decimal) -> str | None:
        return _serialise_money(v)


class SectionCreate(BaseModel):
    """Create a BOQ section (header row without pricing).

    Sections are grouping rows.  They have an ordinal and description but
    no unit, quantity, or unit_rate.

    Issue #136: a section MAY now nest under another section via
    ``parent_id`` (sections-within-sections), bounded by the configurable
    ``MAX_NESTING_DEPTH`` cap. Omitting ``parent_id`` keeps the legacy
    top-level behaviour, so existing callers are unaffected.
    """

    model_config = ConfigDict(str_strip_whitespace=True)

    ordinal: str = Field(..., min_length=1, max_length=50)
    description: str = Field(default="", max_length=5000)
    parent_id: UUID | None = Field(
        default=None,
        description=("Parent section UUID for nested sections (Issue #136). None = top-level section."),
    )
    metadata: dict[str, Any] = Field(default_factory=dict)


class PositionUpdate(BaseModel):
    """Partial update for a BOQ position."""

    model_config = ConfigDict(str_strip_whitespace=True)

    parent_id: UUID | None = None
    ordinal: str | None = Field(default=None, min_length=1, max_length=50)
    # Issue #601: Documents hub image of the same project. On update an omitted
    # field leaves the association alone and an explicit null removes it.
    image_document_id: UUID | None = None
    description: str | None = Field(default=None, max_length=5000)
    unit: str | None = Field(default=None, min_length=1, max_length=20)
    quantity: float | None = Field(default=None, ge=0.0)
    net_quantity: FiniteDecimal | None = Field(default=None, ge=0)
    quantity_factor: FiniteDecimal | None = Field(default=None, gt=0, le=10)
    quantity_factor_note: str | None = Field(default=None, max_length=500)
    # v3 §10 - money is Decimal-in / Decimal-as-string out.
    unit_rate: FiniteDecimal | None = Field(default=None, ge=0)
    net_cost_rate: FiniteDecimal | None = Field(default=None, ge=0)
    target_rate: FiniteDecimal | None = Field(default=None, ge=0)
    sale_rate: FiniteDecimal | None = Field(default=None, ge=0)
    classification: dict[str, Any] | None = None
    source: str | None = Field(
        default=None,
        pattern=r"^(manual|cad_import|ai_takeoff|gaeb_import|excel_import|takeoff|smart_import|smart_import_ai|cad_import_ai|cost_database|assembly|cwicr|enriched|ai_match|formwork|ai_estimate|ai_estimate_cwicr|ai_precise_estimate|ai_plan_read|ai_copilot_auto|ai_copilot_accepted)$",
    )
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    risk_dispersion: float | None = Field(default=None, ge=0.0)
    price_basis: str | None = Field(default=None, pattern=PRICE_BASIS_PATTERN)
    cad_element_ids: list[str] | None = None
    validation_status: str | None = Field(
        default=None,
        pattern=r"^(pending|passed|warnings|errors)$",
    )
    metadata: dict[str, Any] | None = None
    long_text: str | None = Field(
        default=None,
        max_length=20000,
        description="Langtext of a position or section; an empty string removes it.",
    )
    sort_order: int | None = None
    wbs_id: str | None = None
    cost_code_id: str | None = None
    # Issue #79: optional re-linkage to a different CostItem.  Mirrors
    # PositionCreate.cost_item_id; when supplied, the service validates
    # the new target and stores the UUID under ``metadata.cost_item_id``.
    cost_item_id: UUID | None = Field(
        default=None,
        description=(
            "UUID of a CostItem to (re)link this position to. The service "
            "validates that the referenced CostItem exists and is active."
        ),
    )
    # BUG-CONCURRENCY01: optimistic concurrency token. Clients echo the
    # ``version`` they last read; the service rejects with 409 when the
    # row's current version no longer matches.
    version: int | None = Field(
        default=None,
        ge=0,
        description=(
            "Optimistic concurrency token. If supplied and the row's current "
            "version does not match, the update is rejected with 409 Conflict."
        ),
    )
    # ── Issue #127: code reuse / linked positions ────────────────────────
    reference_code: str | None = Field(
        default=None,
        max_length=64,
        description=(
            "Change this position's reusable code. Note: editing a MASTER's "
            "definition fields propagates to every linked instance in the "
            "project; editing an INSTANCE's definition directly UNLINKS it "
            "from the group and attaches a warning (quantity edits never "
            "propagate or unlink)."
        ),
    )
    link_mode: Literal["link", "copy", "standalone"] | None = Field(
        default=None,
        description=(
            "Reserved for symmetry with PositionCreate; ignored on update (linking decisions are made at create time)."
        ),
    )

    # Mirrors PositionCreate: sanitise + canonicalise on partial updates.
    @field_validator("unit", mode="after")
    @classmethod
    def _check_unit(cls, v: str | None) -> str | None:
        if v is None:
            return v
        from app.modules.boq.units import normalise_unit

        normalised = normalise_unit(v)
        if normalised is None:
            raise ValueError(
                f"unit '{v}' has an unsafe shape - must be 1-30 characters, "
                f"start with a letter or digit, and contain only letters, "
                f"digits, spaces, or any of '. _ - / ² ³ %'"
            )
        return normalised

    # Probe-A scenario 11 - overflow guard for partial updates. Only
    # fires when BOTH ``quantity`` and ``unit_rate`` are supplied in
    # the same PATCH; if only one side is updated we cannot recompute
    # without DB access. The service layer recomputes ``total`` and
    # an additional cap check there guards the partial-update path.
    @model_validator(mode="after")
    def _check_total_cap(self) -> "PositionUpdate":
        _check_position_total_cap(self.quantity, self.unit_rate)
        return self

    @field_serializer("unit_rate", when_used="json")
    def _ser_unit_rate(self, v: Decimal | None) -> str | None:
        return _serialise_money(v)


# ── What-if scenario creation ─────────────────────────────────────────────────


class ScenarioCreate(BaseModel):
    """Request body for creating a what-if scenario from a baseline BOQ.

    A scenario is a deep clone of the source BOQ with an optional rate
    adjustment applied atomically. The clone is linked back to the baseline
    via ``parent_estimate_id`` and carries a ``scenario`` block in its
    metadata so callers can distinguish scenarios from plain revisions.

    Attributes:
        name: Display name for the new scenario BOQ.
        rate_factor: When set, every unit_rate in the clone is multiplied by
            this scalar (e.g. 1.05 = +5 %). Must be > 0. Omit to keep rates
            identical to the baseline.
        region: Optional free-text region tag (e.g. "Munich", "Southeast").
        note: Optional note describing the scenario purpose (max 2000 chars).
    """

    model_config = ConfigDict(str_strip_whitespace=True)

    name: str = Field(
        ...,
        min_length=1,
        max_length=255,
        description="Display name for the new scenario BOQ.",
        examples=["Scenario A - 5% cost increase"],
    )
    rate_factor: float | None = Field(
        default=None,
        description="Multiplicative factor applied to every unit_rate (must be > 0). Omit to keep rates unchanged.",
        examples=[1.05],
    )
    region: str | None = Field(
        default=None,
        max_length=100,
        description="Optional region tag for the scenario (e.g. 'Munich').",
        examples=["Munich"],
    )
    note: str | None = Field(
        default=None,
        max_length=2000,
        description="Optional note describing the scenario purpose.",
        examples=["Material price escalation per Q3 market data."],
    )

    @field_validator("rate_factor", mode="after")
    @classmethod
    def _rate_factor_in_range(cls, v: float | None) -> float | None:
        """Reject rate_factor outside (0, 1_000_000].

        The upper bound mirrors ``BulkPositionUpdate.rate_factor`` - the path
        the scenario clone reuses to apply the adjustment. Without it an
        out-of-range value would only fail deep inside the bulk validator and
        escape as an opaque 500 instead of a clean 422.
        """
        if v is None:
            return v
        if v <= 0:
            raise ValueError("rate_factor must be greater than 0.")
        if v > 1_000_000:
            raise ValueError("rate_factor must be 1000000 or less.")
        return v


# ── v3.12.0 Stream A - bulk-update + per-field restore ───────────────────────


class FindReplaceSpec(BaseModel):
    """Specification for a find-and-replace operation on position descriptions.

    Attributes:
        field: Field to operate on. Currently only 'description' is supported.
        find: Substring to search for. Must be non-empty.
        replace: Replacement string. Defaults to empty string (deletion).
        case_sensitive: When False (default), matching is case-insensitive.
    """

    model_config = ConfigDict(str_strip_whitespace=True)

    field: Literal["description"] = Field(
        default="description",
        description="Position field to search. Currently only 'description' is supported.",
    )
    find: str = Field(
        ...,
        min_length=1,
        description="Substring to find. Must be non-empty.",
        examples=["Reinforced concrete"],
    )
    replace: str = Field(
        default="",
        description="Replacement string. Defaults to empty string (removal of matched text).",
        examples=["RC"],
    )
    case_sensitive: bool = Field(
        default=False,
        description="When False, matching ignores case. When True, exact case is required.",
    )


class BOQQuantityFactorUpdate(BaseModel):
    """Default quantity factor of a bill; null clears it."""

    quantity_factor: FiniteDecimal | None = Field(default=None, gt=0, le=10)


class BOQQuantityFactorResult(BaseModel):
    """Outcome of setting a bill's default quantity factor."""

    quantity_factor: str | None
    repriced: int


class BulkPositionUpdate(BaseModel):
    """Atomic bulk update for a set of positions within a BOQ.

    Accepts one of four mutation styles, applied to every ``ids`` entry:

    * ``updates`` - direct field assignment (e.g. ``{"unit": "m3"}`` or
      ``{"classification": {"din276": "330"}}``). The same payload is
      written to every selected position.
    * ``rate_factor`` - multiply each row's existing ``unit_rate`` by a
      scalar (e.g. 1.05 = +5 %). Reads the row's current value, writes
      back the product. ``quantity`` and ``total`` are recomputed by
      the service.
    * ``quantity_factor`` - same as ``rate_factor`` but for ``quantity``.
    * ``find_replace`` - find-and-replace text within the ``description``
      field. Rows with no match are skipped (not failed).
    * ``set_rate`` - write one unit rate to every row (a recurring line
      priced once, the unit-price schedule view of the bill).

    Exactly one of ``updates`` / ``rate_factor`` / ``quantity_factor`` /
    ``find_replace`` must be supplied. Mixing styles is rejected with 422
    so the audit trail stays unambiguous (one log entry per row per kind).
    """

    model_config = ConfigDict(str_strip_whitespace=True)

    ids: list[UUID] = Field(
        ...,
        min_length=1,
        max_length=2000,
        description="Position UUIDs to update. All must live in the same BOQ.",
    )
    updates: dict[str, Any] | None = Field(
        default=None,
        description=(
            "Optional direct-set payload. Allowed keys: 'unit', "
            "'classification', 'validation_status', 'source', 'quantity_factor', "
            "'quantity_factor_note'. Other keys "
            "are rejected with 422."
        ),
    )
    rate_factor: float | None = Field(
        default=None,
        gt=0.0,
        le=1_000_000.0,
        description="Multiplicative factor for unit_rate (must be > 0).",
    )
    quantity_factor: float | None = Field(
        default=None,
        gt=0.0,
        le=1_000_000.0,
        description="Multiplicative factor for quantity (must be > 0).",
    )
    find_replace: FindReplaceSpec | None = Field(
        default=None,
        description="Find-and-replace specification for description text.",
    )
    set_rate: FiniteDecimal | None = Field(
        default=None,
        ge=0,
        le=Decimal("1e12"),
        description=(
            "One unit rate written to every selected row (a recurring line priced once). "
            "Sections, rows priced from their resources and link-group instances whose "
            "master is in the same request are left alone."
        ),
    )

    @model_validator(mode="after")
    def _exactly_one_mutation(self) -> "BulkPositionUpdate":
        styles = [
            self.updates is not None,
            self.rate_factor is not None,
            self.quantity_factor is not None,
            self.find_replace is not None,
            self.set_rate is not None,
        ]
        if sum(1 for s in styles if s) != 1:
            raise ValueError(
                "Exactly one of 'updates', 'rate_factor', 'quantity_factor', 'find_replace', "
                "'set_rate' must be supplied.",
            )
        if isinstance(self.updates, dict):
            # Tight allowlist - bulk operations must not silently rewrite
            # quantity / unit_rate / metadata blobs (those have dedicated
            # factor paths and per-row endpoints).
            # quantity_factor here SETS the line factor (net x factor); the top-level
            # ``quantity_factor`` style multiplies the stored quantity once.
            allowed = {
                "unit",
                "classification",
                "validation_status",
                "source",
                "quantity_factor",
                "quantity_factor_note",
            }
            bad = set(self.updates) - allowed
            if bad:
                raise ValueError(
                    f"updates keys not allowed in bulk mode: {sorted(bad)}. Allowed: {sorted(allowed)}.",
                )
            if not self.updates:
                raise ValueError("updates dict cannot be empty.")
        return self


class BulkUpdateResult(BaseModel):
    """Outcome of a bulk update - counts plus failed-id detail.

    ``skipped`` counts rows that could not be updated (errors); the same rows
    are listed in ``failed_ids``. ``unchanged`` counts rows left untouched on
    purpose - currently the find-and-replace rows whose text held no match.
    Keeping the two apart lets the client tell a benign no-op ("3 rows had no
    match") from a real failure ("3 rows could not be updated"). For every
    distinct selected row exactly one of updated / unchanged / skipped applies,
    so the three add up to the number of distinct rows.
    """

    model_config = ConfigDict(from_attributes=True)

    updated: int = 0
    skipped: int = 0
    unchanged: int = 0
    failed_ids: list[UUID] = Field(default_factory=list)
    log_id: UUID | None = Field(
        default=None,
        description="Activity-log entry id for the umbrella bulk action.",
    )


class RestructureRow(BaseModel):
    """One row of the bill with the level it should take."""

    position_id: UUID
    level: int = Field(..., ge=0, le=32, description="0 = position, n = section of level n.")


class RestructureRequest(BaseModel):
    """Every row of the bill, in document order, with its level."""

    rows: list[RestructureRow] = Field(..., min_length=1, max_length=50_000)


class RestructureResult(BaseModel):
    """What restructuring changed."""

    sections: int = 0
    positions: int = 0
    converted_to_section: int = 0
    converted_to_position: int = 0


class SheetCellEdit(BaseModel):
    """One row's changed cells from the spreadsheet editing mode.

    ``version`` is the row version the client last read; the whole batch is
    refused with 409 when any row moved on since.
    """

    model_config = ConfigDict(str_strip_whitespace=True)

    id: UUID
    version: int = Field(..., ge=0)
    fields: dict[str, Any] = Field(..., min_length=1)

    @model_validator(mode="after")
    def _allowed_fields(self) -> "SheetCellEdit":
        bad = set(self.fields) - SHEET_EDITABLE_FIELDS
        if bad:
            raise ValueError(f"fields not editable in sheet mode: {sorted(bad)}")
        return self


SHEET_EDITABLE_FIELDS: frozenset[str] = frozenset(
    {"ordinal", "description", "unit", "quantity", "unit_rate", "classification", "metadata"},
)


class SheetEditRequest(BaseModel):
    """A bulk cell edit: every row is written in one transaction or none is."""

    edits: list[SheetCellEdit] = Field(..., min_length=1, max_length=10_000)

    @model_validator(mode="after")
    def _unique_rows(self) -> "SheetEditRequest":
        ids = [e.id for e in self.edits]
        if len(ids) != len(set(ids)):
            raise ValueError("each position may appear only once per sheet edit")
        return self


class SheetEditedRow(BaseModel):
    """The new state of one edited row, so the client can refresh its versions."""

    id: UUID
    version: int
    quantity: FiniteDecimal
    unit_rate: FiniteDecimal
    total: FiniteDecimal

    @field_serializer("quantity", "unit_rate", "total", when_used="json")
    def _money_str(self, v: Decimal) -> str:
        return str(v)


class SheetEditResult(BaseModel):
    """Outcome of a sheet edit: new rows, exact bill totals and the validation verdict."""

    rows: list[SheetEditedRow]
    direct_cost_total: Decimal
    markups_total: Decimal
    grand_total: Decimal
    validation_status: str | None = None
    validation_errors: int = 0
    validation_warnings: int = 0
    issues: list[dict[str, Any]] = Field(
        default_factory=list,
        description="Failed rule results that name a position: position_id, rule_id, severity, message.",
    )
    log_id: UUID | None = None

    @field_serializer("direct_cost_total", "markups_total", "grand_total", when_used="json")
    def _total_str(self, v: Decimal) -> str:
        return str(v)


class RestoreFieldRequest(BaseModel):
    """Restore a single field on one position from a prior activity-log row.

    The server verifies that ``log_id`` references an existing
    BOQActivityLog whose ``target_id`` equals the URL's ``position_id``
    and whose ``changes`` JSON carries a record for ``field``. The
    supplied ``value`` is then written via the normal update path so
    every downstream invariant (total recompute, validation reset,
    optimistic-concurrency bump) still fires.
    """

    model_config = ConfigDict(str_strip_whitespace=True)

    field: str = Field(
        ...,
        min_length=1,
        max_length=64,
        description="Position attribute to restore (e.g. 'unit_rate').",
    )
    value: Any = Field(
        default=None,
        description="Value to assign - typically the 'old' side of the log diff.",
    )
    log_id: UUID = Field(
        ...,
        description="Source BOQActivityLog id this restore is replaying.",
    )


class RestoreFieldResponse(BaseModel):
    """Echo of a successful per-field restore."""

    position_id: UUID
    field: str
    restored_value: Any
    source_log_id: UUID
    new_log_id: UUID | None = None


class PositionResponse(BaseModel):
    """Position returned from the API."""

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: UUID
    boq_id: UUID
    parent_id: UUID | None
    ordinal: str
    description: str
    unit: str
    # BUG-B-011: stored as 4 dp Decimal strings in the model. Typing these
    # as ``float`` truncated values past ~15 significant figures (a
    # 999,999,999.99 × 999,999.99 line lost its tail in JSON). Keep them as
    # ``Decimal`` and serialise as a plain decimal *string* so large totals
    # round-trip exactly and stay locale-neutral (per the architecture guide). Accepts
    # str / float / Decimal on input via Pydantic's Decimal coercion.
    quantity: Decimal
    net_quantity: Decimal | None = None
    quantity_factor: Decimal | None = None
    quantity_factor_note: str | None = None
    unit_rate: Decimal
    total: Decimal
    net_cost_rate: Decimal | None = None
    target_rate: Decimal | None = None
    sale_rate: Decimal | None = None
    classification: dict[str, Any]
    source: str
    confidence: float | None
    risk_dispersion: float | None = None
    price_basis: str | None = None
    cad_element_ids: list[str]
    # Issue #347: the BIM model that owns the elements in ``cad_element_ids``.
    # Threaded to the BOQ grid so the "pick quantity from BIM" picker and mini
    # 3D preview resolve each row against its own model instead of the
    # project's first-ready one. None for legacy/manual rows (client falls back
    # to the project-level model).
    cad_model_id: str | None = None
    validation_status: str
    metadata: dict[str, Any] = Field(default_factory=dict, validation_alias="metadata_")
    sort_order: int
    created_at: datetime
    updated_at: datetime
    wbs_id: str | None = None
    cost_code_id: str | None = None
    # Issue #79: linkage to a CostItem in the cost database, surfaced from
    # ``metadata.cost_item_id`` so clients receive the same shape they sent.
    cost_item_id: UUID | None = None
    # BUG-CONCURRENCY01: monotonic per-row counter, surfaced so clients
    # can echo it back on the next PATCH for conflict detection.
    version: int = 0
    # ── Issue #127: code reuse / linked positions (read-only) ────────────
    reference_code: str | None = None
    link_role: str | None = None
    link_group_id: UUID | None = None
    # Only populated for masters: how many OTHER positions reuse this code
    # (linked instances) project-wide; for a peer (#593), how many other
    # occurrences it is linked to. None for instances / standalone.
    linked_instance_count: int | None = None
    #: The line's money the bill total leaves out because its currency has no usable rate.
    fx_missing: list[FxMissingAmount] = Field(default_factory=list)

    # ── Issue #457: the production norm this line was priced from ────────
    # Read-only, and deliberately not on PositionCreate / PositionUpdate. The
    # value is written at the storage boundary from the metadata the apply-an-
    # assembly path already sets, so it records what actually priced the line.
    # A client that could set it could claim a norm predicted a price it never
    # saw, which is worse than no provenance at all. NULL on the great majority
    # of a real bill, which is typed or imported and priced from no norm.
    norm_id: UUID | None = None
    norm_work_key: str | None = None
    image_document_id: UUID | None = None

    # BUG-MATH04: response-side HTML strip. Position descriptions are the
    # most-rendered free-text field in the product (BOQ grid, exports,
    # AI-chat reuse). Even though input validators block dangerous tags,
    # the response strip is a belt-and-braces defence for any frontend
    # that mistakenly uses ``dangerouslySetInnerHTML`` on this field.
    @field_validator("description", mode="after")
    @classmethod
    def _strip_html_on_response(cls, v: str) -> str:
        from app.core.sanitize import sanitise_text

        return sanitise_text(v) or ""

    # BUG-B-011: emit money/quantity as a *plain* decimal string. ``str``
    # on a Decimal can yield scientific notation (e.g. 1E+3); the explicit
    # non-exponential format keeps the value exact, human- and
    # machine-readable, and locale-neutral (per the architecture guide). Non-finite
    # values (defensive - the write path quantises and rejects NaN/Inf)
    # collapse to "0".
    @field_serializer("quantity", "unit_rate", "total", when_used="json")
    @classmethod
    def _serialise_decimal(cls, v: Decimal) -> str:
        if not isinstance(v, Decimal):
            try:
                v = Decimal(str(v))
            except (InvalidOperation, ValueError):
                return "0"
        if not v.is_finite():
            return "0"
        return format(v, "f")

    @field_serializer("net_quantity", "quantity_factor", when_used="json")
    @classmethod
    def _serialise_optional_decimal(cls, v: Decimal | None) -> str | None:
        if v is None:
            return None
        return format(Decimal(str(v)), "f")


# ── Markup schemas ────────────────────────────────────────────────────────────


#: The one markup category that may be negative: the bidder's percentage above
#: (positive) or below (negative) a schedule of rates, on the bill or a section.
TENDER_ADJUSTMENT_CATEGORY = "tender_adjustment"


def check_markup_sign(category: str | None, percentage: float | None) -> None:
    """Refuse a negative percentage on any category but ``tender_adjustment``.

    Raises:
        ValueError: When the percentage is negative on another category.
    """
    if percentage is not None and percentage < 0 and category != TENDER_ADJUSTMENT_CATEGORY:
        msg = "A negative percentage is allowed only on a tender_adjustment line (below the schedule of rates)."
        raise ValueError(msg)


class _MarkupBase(BaseModel):
    """Shared serializer for ``fixed_amount`` (v3 §10 - Decimal-as-string)."""

    @field_serializer("fixed_amount", when_used="json", check_fields=False)
    def _ser_fixed_amount(self, v: Decimal | None) -> str | None:
        return _serialise_money(v)


class MarkupCreate(_MarkupBase):
    """Create a markup/overhead line on a BOQ.

    ``apply_to`` controls the markup base:

    * ``direct_cost`` - applies to the BOQ direct-cost subtotal only
      (excludes every other markup line).
    * ``subtotal`` - applies to the direct-cost subtotal **plus the sum
      of all preceding markup lines** (e.g. VAT/output tax on the
      contractor price including overhead & profit). Behaves identically
      to ``cumulative``; the alias is retained for GAEB/legacy clients
      that label the tax base "subtotal".
    * ``cumulative`` - applies to the running total *including all
      prior markups*. When multiple markups have ``apply_to='cumulative'``
      they are evaluated in ``sort_order`` ASC, and each cumulative
      markup's base is the direct-cost subtotal **plus** every PRIOR
      markup (cumulative, subtotal or direct_cost) in the same BOQ. This
      compounds profit-on-overhead-on-cost, the GAEB / DIN 276 default.
      Reorder markups by changing ``sort_order``; ties are stable by ``id``.
    * ``final_price`` - a percentage or banded line charged on the final price,
      itself included, such as a bond premium or a turnover levy. All such
      lines are solved together, wherever they stand in the order. The final
      price is the bill without the taxes added on top of the running total.
      ``metadata`` may carry ``rounding_step``, ``minimum_amount`` and
      ``base_deduction`` (an amount taken off the price before the rate).

    ``scope_position_id`` and ``overrides_id`` express inheritance with
    override. Leaving both unset creates a bill-wide line, the company
    standard, which is what every markup was before these existed. Naming a
    position confines the line to that position and everything under it, and
    naming ``overrides_id`` as well makes it stand in for that bill-wide line
    inside its own subtree. An override keeps the place of the line it
    replaces in the compounding order, so an exception changes the rate and
    never the order.
    """

    model_config = ConfigDict(str_strip_whitespace=True)

    name: str = Field(..., min_length=1, max_length=255)
    # The set here MUST equal the set the totals engine computes. A
    # "per_unit" markup has no well-defined basis across a mixed-unit BOQ
    # (you cannot sum m + m2 + m3) and previously computed to a silent zero,
    # so it is rejected at the schema rather than accepted and dropped, and a
    # type accepted here that the engine does not know would fail the same way
    # round the other side. ``test_boq_markup_types.py`` asserts the two sets
    # are the same set rather than trusting this comment.
    #
    # ``banded`` charges each tranche of its base at its own rate, the way a
    # surety quotes a bond. ``escalation`` indexes its base from one month to
    # another through the stored cost-index series instead of a percentage the
    # estimator types. Both read their configuration from ``metadata``.
    markup_type: str = Field(default="percentage", pattern=r"^(percentage|fixed|banded|escalation)$")
    category: str = Field(
        default="overhead",
        pattern=r"^(overhead|profit|tax|contingency|insurance|bond|tender_adjustment|other)$",
    )
    # Negative only for ``tender_adjustment``: a bid quoted as a percentage
    # below a schedule of rates. Every other category stays 0..100.
    percentage: float = Field(default=0.0, ge=-100.0, le=100.0)
    fixed_amount: FiniteDecimal = Field(default=Decimal("0"), ge=0)
    apply_to: str = Field(default="direct_cost", pattern=r"^(direct_cost|subtotal|cumulative|final_price)$")
    sort_order: int = Field(default=0, ge=0)
    is_active: bool = True
    scope_position_id: UUID | None = None
    overrides_id: UUID | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _negative_only_for_tender_adjustment(self) -> "MarkupCreate":
        check_markup_sign(self.category, self.percentage)
        return self


class MarkupUpdate(_MarkupBase):
    """Partial update for a BOQ markup."""

    model_config = ConfigDict(str_strip_whitespace=True)

    name: str | None = Field(default=None, min_length=1, max_length=255)
    markup_type: str | None = Field(default=None, pattern=r"^(percentage|fixed|banded|escalation)$")
    category: str | None = Field(
        default=None,
        pattern=r"^(overhead|profit|tax|contingency|insurance|bond|tender_adjustment|other)$",
    )
    percentage: float | None = Field(default=None, ge=-100.0, le=100.0)
    fixed_amount: FiniteDecimal | None = Field(default=None, ge=0)
    apply_to: str | None = Field(default=None, pattern=r"^(direct_cost|subtotal|cumulative|final_price)$")
    sort_order: int | None = Field(default=None, ge=0)
    is_active: bool | None = None
    # Sent explicitly as null these clear the scope, which is how a section
    # exception is promoted back to a bill-wide line. Omitted, they are left
    # alone like every other field on this partial update.
    scope_position_id: UUID | None = None
    overrides_id: UUID | None = None
    metadata: dict[str, Any] | None = None


class MarkupResponse(_MarkupBase):
    """Markup line returned from the API."""

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: UUID
    boq_id: UUID
    name: str
    markup_type: str
    category: str
    percentage: float
    fixed_amount: Decimal = Decimal("0")
    apply_to: str
    sort_order: int
    is_active: bool
    # Null on both means bill-wide. The client needs them to tell an inherited
    # line from an exception, which is the whole point of showing an override
    # differently instead of as one more row of the same kind.
    scope_position_id: UUID | None = None
    overrides_id: UUID | None = None
    # Set only on an ``escalation`` line, and only by the list endpoint, which
    # resolves it against the stored index series. The markup panel mirrors the
    # cascade client-side so a toggle reacts before the round-trip lands, and it
    # cannot resolve a factor of its own: the browser holds no index series.
    # Handing it the resolved ratio lets it multiply, which keeps the date
    # arithmetic in exactly one place instead of growing a second copy in
    # TypeScript. Null on every other type, and on an escalation line whose
    # series or periods could not be resolved.
    escalation_factor: Decimal | None = None

    @field_serializer("escalation_factor", when_used="json")
    def _ser_escalation_factor(self, v: Decimal | None) -> str | None:
        return None if v is None else str(v)

    metadata: dict[str, Any] = Field(default_factory=dict, validation_alias="metadata_")
    created_at: datetime
    updated_at: datetime


class MarkupCalculated(MarkupResponse):
    """Markup response enriched with the computed amount.

    v3 §10 - ``amount`` is money; emitted as a Decimal-as-string so
    rollups stay locale-neutral and exact.
    """

    amount: Decimal = Decimal("0")
    #: What the line was charged on. Set only on a bill with charges on the
    #: final price, whose bases cannot be read off the running total.
    base: Decimal | None = None

    @field_serializer("amount", "base", when_used="json")
    def _ser_amount(self, v: Decimal | None) -> str | None:
        return _serialise_money(v)


class MarkupListResponse(BaseModel):
    """Envelope returned by ``GET /boqs/{boq_id}/markups/``.

    The list endpoint has always wrapped its rows in a ``{"markups": [...]}``
    object (clients read ``response.markups``). Typing that envelope makes the
    shape explicit in the OpenAPI document - it was an untyped object before -
    without changing the wire format: each row is the same ``MarkupResponse``
    the handler already builds, so ``fixed_amount`` still serialises as a
    Decimal-as-string (v3 §10).
    """

    markups: list[MarkupResponse] = Field(default_factory=list)
    items: list[MarkupResponse] = Field(
        default_factory=list,
        description="The same rows as ``markups``, under the ``items`` key most list routes use.",
    )
    total: int = Field(default=0, description="Number of rows in ``items``.")

    @model_validator(mode="after")
    def _mirror_markups_as_items(self) -> "MarkupListResponse":
        """Carry the rows under ``items`` too, so a generic list reader finds them.

        ``markups`` stays for the clients that read it; ``items`` and ``total``
        follow the envelope most list routes answer with.
        """
        if not self.items and self.markups:
            self.items = list(self.markups)
        elif self.items and not self.markups:
            self.markups = list(self.items)
        self.total = len(self.items)
        return self


# ── Composite schemas ─────────────────────────────────────────────────────────


class BOQWithPositions(BOQResponse, TotalFlags):
    """BOQ with all its positions and computed grand total.

    ``grand_total`` includes active markups (matches list / structured
    semantics - BUG-008).  ``direct_cost_total`` and ``markups_total``
    are exposed alongside for clients that need the breakdown without
    re-summing markups themselves.

    v3 §10 - money emitted as Decimal-as-string.
    """

    positions: list[PositionResponse] = Field(default_factory=list)
    direct_cost_total: Decimal = Decimal("0")
    markups_total: Decimal = Decimal("0")
    grand_total: Decimal = Decimal("0")
    position_count: int = 0

    @field_serializer("direct_cost_total", "markups_total", "grand_total", when_used="json")
    def _ser_money(self, v: Decimal) -> str | None:
        return _serialise_money(v)


class SectionResponse(BaseModel):
    """A BOQ section (header) with its child positions and subtotal.

    v3 §10 - ``subtotal`` is money; Decimal-as-string in JSON.
    """

    id: UUID
    ordinal: str
    description: str
    parent_id: UUID | None = None
    level: int = 0
    positions: list[PositionResponse] = Field(default_factory=list)
    subtotal: Decimal = Decimal("0")

    # BUG-MATH04: matches PositionResponse / BOQResponse policy.
    @field_validator("description", mode="after")
    @classmethod
    def _strip_html_on_response(cls, v: str) -> str:
        from app.core.sanitize import sanitise_text

        return sanitise_text(v) or ""

    @field_serializer("subtotal", when_used="json")
    def _ser_subtotal(self, v: Decimal) -> str | None:
        return _serialise_money(v)


class BOQWithSections(BOQResponse, TotalFlags):
    """BOQ with hierarchical sections, positions, subtotals, and markups.

    ``sections`` - grouped positions under section headers.
    ``positions`` - ungrouped positions that have no parent (and are not sections).
    ``direct_cost`` - sum of all position totals (items only, not sections).
    ``markups`` - ordered list of markup lines with computed amounts.
    ``net_total`` - direct_cost + sum of ALL active markup amounts, tax included,
    because a consumption tax is stored as a markup row of category ``tax``.
    ``grand_total`` - the same figure again; the service assigns net_total to it.
    ``tax_rate`` / ``tax_amount`` - never populated by the service, so they hold
    their defaults of ``None`` and ``0``. Kept for wire compatibility only, and
    the reason ``BOQCreate`` / ``BOQUpdate`` still accept a null ``tax_rate``:
    a client that reads this object and sends it back carries one. Anything
    else is refused there, which is the other half of this paragraph and was
    missing from it for as long as the input side advertised a worked example
    for a value nothing stored.

    This block used to read "net_total + tax_amount", describing a bill whose
    net excluded tax. Nothing has ever computed that. The PDF writer implemented
    the sentence instead of the value, added a rate on top of a total that
    already carried it, and printed a gross the application never quotes. Read
    the tax off the ``category == "tax"`` markup rows, which is where it lives.

    v3 §10 - money emitted as Decimal-as-string.
    """

    sections: list[SectionResponse] = Field(default_factory=list)
    positions: list[PositionResponse] = Field(default_factory=list)
    direct_cost: Decimal = Decimal("0")
    markups: list[MarkupCalculated] = Field(default_factory=list)
    net_total: Decimal = Decimal("0")
    tax_rate: Decimal | None = None
    tax_amount: Decimal = Decimal("0")
    grand_total: Decimal = Decimal("0")

    @field_serializer("direct_cost", "net_total", "tax_rate", "tax_amount", "grand_total", when_used="json")
    def _ser_money(self, v: Decimal | None) -> str | None:
        return _serialise_money(v)


# ── Template schemas ─────────────────────────────────────────────────────────


class TemplatePositionInfo(BaseModel):
    """Summary of a single template position (used in template listing)."""

    ordinal: str
    description: str
    unit: str
    qty_factor: float
    rate: float


class TemplateSectionInfo(BaseModel):
    """Summary of a single template section (used in template listing)."""

    ordinal: str
    description: str
    position_count: int


class TemplateInfo(BaseModel):
    """Summary of a BOQ template returned by GET /boqs/templates."""

    id: str
    name: str
    description: str
    icon: str
    section_count: int
    position_count: int
    avg_cost_per_m2: float = Field(
        default=0.0, description="Benchmark cost per m2 of gross floor area: sum of rate x qty_factor"
    )
    currency: str = Field(default="EUR", description="ISO 4217 currency of the template rates")
    builtin: bool = Field(default=True, description="False for a template the user owns and can edit")
    classification_standard: str = ""
    origin: str = "builtin"


class BOQFromTemplateRequest(BaseModel):
    """Request body for creating a BOQ from a template."""

    model_config = ConfigDict(str_strip_whitespace=True)

    project_id: UUID
    template_id: str = Field(..., min_length=1, max_length=50)  # built-in slug or own-template UUID
    area_m2: float | None = Field(
        default=None,
        gt=0.0,
        description="Gross floor area in m2. Required for built-in templates; optional for your own.",
    )
    boq_name: str | None = Field(
        default=None,
        min_length=1,
        max_length=255,
        description="Custom BOQ name. Defaults to template name if omitted.",
    )


# ── Issue #127: linked-position schemas ──────────────────────────────────────


class LinkedPositionInfo(BaseModel):
    """One member of a reference-code link group."""

    id: UUID
    boq_id: UUID
    ordinal: str
    description: str
    quantity: FiniteDecimal
    total: FiniteDecimal
    link_role: str | None = None
    is_master: bool = False

    @field_serializer("quantity", "total", when_used="json")
    @classmethod
    def _serialise_decimal(cls, v: Decimal) -> str:
        if not isinstance(v, Decimal):
            try:
                v = Decimal(str(v))
            except (InvalidOperation, ValueError):
                return "0"
        if not v.is_finite():
            return "0"
        return format(v, "f")


class PositionLinksResponse(BaseModel):
    """Result of ``GET /positions/{id}/links/`` - the code's reuse group.

    Lists every position that shares the queried position's
    ``reference_code`` across the whole project, identifies the master,
    and reports counts. ``linked`` is False for a standalone position
    (its code is used exactly once).
    """

    reference_code: str | None = None
    link_group_id: UUID | None = None
    linked: bool = False
    master_id: UUID | None = None
    total_count: int = 0
    instance_count: int = 0
    # Issue #593: lines linked as occurrences of the same work (no master).
    peer_count: int = 0
    members: list[LinkedPositionInfo] = Field(default_factory=list)


class PeerLinkRequest(BaseModel):
    """Body of ``POST /boqs/{boq_id}/positions/link-peers/`` (issue #593).

    ``ids`` take the definition of ``source_id`` and keep their own quantity.
    When the source is already linked, the lines join its group.
    """

    ids: list[UUID] = Field(..., min_length=1, max_length=500)
    source_id: UUID


class PeerLinkResponse(BaseModel):
    """Outcome of linking occurrences: the group, how many joined, its size."""

    link_group_id: UUID | None = None
    linked: int = 0
    member_count: int = 0


# ── Activity log schemas ─────────────────────────────────────────────────────


# ── AI Chat schemas ──────────────────────────────────────────────────────────


class AIChatContext(BaseModel):
    """Context about the current BOQ for AI chat prompts.

    Currency / standard default to empty so the AI prompt renders bare
    blanks (interpreted by the LLM as "no constraint specified") rather
    than steering the model toward EUR + DIN-276. A hardcoded default
    of EUR/din276 silently mis-orientated suggestions on every USD/UK/
    LATAM project that didn't pass an explicit context.
    """

    project_name: str = ""
    currency: str = ""
    standard: str = ""
    existing_positions_count: int = 0


class AIChatRequest(BaseModel):
    """Request body for AI chat within the BOQ editor."""

    model_config = ConfigDict(str_strip_whitespace=True)

    message: str = Field(..., min_length=1, max_length=2000)
    context: AIChatContext = Field(default_factory=AIChatContext)
    locale: str = Field(default="en", max_length=10)


class AIChatItem(BaseModel):
    """A single BOQ position suggested by AI chat.

    v3 §10 - ``unit_rate`` and ``total`` are money and emitted as
    Decimal-as-string. ``quantity`` is a measurement and stays float.
    """

    ordinal: str
    description: str
    unit: str
    quantity: float
    unit_rate: FiniteDecimal = Decimal("0")
    total: FiniteDecimal = Decimal("0")

    @field_serializer("unit_rate", "total", when_used="json")
    def _ser_money(self, v: Decimal) -> str | None:
        return _serialise_money(v)


class AIChatResponse(BaseModel):
    """Response from AI chat.

    ``reply`` is the assistant's natural-language answer - always populated
    when the model produced any output, so a knowledge question gets a real
    answer instead of an empty chat (issue #138). ``items`` are suggested
    BOQ positions, present only when the user asked to generate scope.
    ``message`` is an optional operational summary of generated items.
    """

    items: list[AIChatItem] = Field(default_factory=list)
    reply: str = ""
    message: str = ""


# ── Activity log schemas ─────────────────────────────────────────────────────


class ActivityLogResponse(BaseModel):
    """Activity log entry returned from the API."""

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: UUID
    project_id: UUID | None
    boq_id: UUID | None
    user_id: UUID | None = None
    #: Display name of ``user_id`` from the user directory; None when the entry
    #: has no actor or the user no longer exists (never guessed).
    user_name: str | None = None
    action: str
    target_type: str
    target_id: UUID | None
    description: str
    changes: dict[str, Any] = Field(default_factory=dict)
    metadata: dict[str, Any] = Field(default_factory=dict, validation_alias="metadata_")
    created_at: datetime


class BOQRevisionEntry(TotalFlags):
    """One formal revision (R0, R1, ...) in a bill's revision lineage."""

    boq_id: UUID
    number: int
    label: str
    #: True for a revision made before numbering existed: its number is its
    #: place in time, shown but never written back to the bill.
    number_is_derived: bool = False
    name: str
    status: str
    is_locked: bool = False
    parent_id: UUID | None = None
    created_at: datetime
    created_by: UUID | None = None
    created_by_name: str | None = None
    grand_total: FiniteDecimal
    #: Grand total minus the grand total of the revision this one was raised from.
    delta_vs_parent: FiniteDecimal | None = None
    is_current: bool = False


class BOQRevisionLineage(BaseModel):
    """The whole formal revision lineage of a bill, oldest first."""

    boq_id: UUID
    root_id: UUID
    current_in_lineage: bool = True
    previous_id: UUID | None = None
    next_id: UUID | None = None
    revisions: list[BOQRevisionEntry] = Field(default_factory=list)


class ActivityLogList(BaseModel):
    """Paginated list of activity log entries."""

    items: list[ActivityLogResponse] = Field(default_factory=list)
    total: int = 0
    offset: int = 0
    limit: int = 50


# ── Snapshot schemas ─────────────────────────────────────────────────────────


class SnapshotCreate(BaseModel):
    """Create a point-in-time snapshot of a BOQ.

    Some clients (older UI, third-party scripts) post the snapshot title
    as ``label`` instead of ``name``. The validation alias accepts both
    spellings; the server canonicalises to ``name`` before persisting,
    so downstream code only ever sees one field.
    """

    model_config = ConfigDict(populate_by_name=True)

    name: str = Field(
        default="",
        max_length=255,
        validation_alias=AliasChoices("name", "label"),
    )
    description: str = Field(default="", max_length=2000)


class SnapshotResponse(BaseModel):
    """A BOQ snapshot returned from the API."""

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: UUID
    boq_id: UUID
    name: str
    description: str = ""
    position_count: int | None = None
    grand_total: Decimal | None = None
    #: ``grand_total`` is the bill total with markups and conversion; ``positions_only`` is what
    #: older snapshots recorded, the plain sum of line totals. The two cannot be subtracted.
    grand_total_basis: Literal["grand_total", "positions_only"] = "positions_only"
    currency: str | None = None
    #: Null on an older snapshot, which did not record what its sum left out.
    is_total_complete: bool | None = None
    fx_missing: list[FxMissingAmount] = Field(default_factory=list)
    created_at: datetime
    created_by: UUID | None = None

    @field_serializer("grand_total", when_used="json")
    def _ser_grand_total(self, v: Decimal | None) -> str | None:
        return _serialise_money(v)


class SnapshotDetail(SnapshotResponse):
    """Full snapshot including data payload."""

    snapshot_data: dict[str, Any] = Field(default_factory=dict)


class SnapshotCompareRequest(BaseModel):
    """Request body for comparing two BOQ snapshots."""

    snapshot_id_a: UUID
    snapshot_id_b: UUID


class SnapshotPositionDiff(BaseModel):
    """A single position that changed between two snapshots."""

    ordinal: str
    description: str = ""
    change_type: str  # "added", "removed", "changed"
    fields: dict[str, Any] = Field(default_factory=dict)


class SnapshotCompareResponse(BaseModel):
    """Result of comparing two BOQ snapshots."""

    snapshot_a: SnapshotResponse
    snapshot_b: SnapshotResponse
    added: list[SnapshotPositionDiff] = Field(default_factory=list)
    removed: list[SnapshotPositionDiff] = Field(default_factory=list)
    changed: list[SnapshotPositionDiff] = Field(default_factory=list)
    summary: dict[str, Any] = Field(default_factory=dict)


# ── Sustainability / CO2 schemas ─────────────────────────────────────────────


class CostBreakdownCategory(BaseModel):
    """A single cost category in the breakdown (e.g. material, labor).

    v3 §10 - ``amount`` is money; ``percentage`` stays float (ratio).
    """

    type: str
    amount: FiniteDecimal = Decimal("0")
    percentage: float
    item_count: int

    @field_serializer("amount", when_used="json")
    def _ser_amount(self, v: Decimal) -> str | None:
        return _serialise_money(v)


class CostBreakdownMarkup(BaseModel):
    """A markup line in the cost breakdown.

    v3 §10 - ``amount`` is money; ``percentage`` stays float (ratio).
    """

    name: str
    percentage: float
    amount: FiniteDecimal = Decimal("0")

    @field_serializer("amount", when_used="json")
    def _ser_amount(self, v: Decimal) -> str | None:
        return _serialise_money(v)


class CostBreakdownResource(BaseModel):
    """A top resource by cost in the breakdown.

    v3 §10 - ``total_cost`` is money.
    """

    name: str
    type: str
    total_cost: FiniteDecimal = Decimal("0")
    positions_count: int

    @field_serializer("total_cost", when_used="json")
    def _ser_total_cost(self, v: Decimal) -> str | None:
        return _serialise_money(v)


class CostBreakdownResponse(TotalFlags):
    """Full cost breakdown response for a BOQ.

    v3 §10 - money emitted as Decimal-as-string.
    """

    boq_id: str
    grand_total: Decimal = Decimal("0")
    direct_cost: Decimal = Decimal("0")
    categories: list[CostBreakdownCategory] = Field(default_factory=list)
    markups: list[CostBreakdownMarkup] = Field(default_factory=list)
    top_resources: list[CostBreakdownResource] = Field(default_factory=list)

    @field_serializer("grand_total", "direct_cost", when_used="json")
    def _ser_money(self, v: Decimal) -> str | None:
        return _serialise_money(v)


# ── Resource Summary schemas ─────────────────────────────────────────────────


class ResourcePositionRef(BaseModel):
    """Pointer back to one BOQ position+resource slot that contributed to an
    aggregated ``ResourceSummaryItem``. The frontend uses this list to fan
    re-pick calls out to every occurrence of an abstract resource without
    needing a dedicated bulk endpoint."""

    position_id: str
    resource_idx: int


class ResourceSummaryItem(BaseModel):
    """A single aggregated resource across all positions in a BOQ.

    Variant fields (``available_variants`` etc.) are populated only when at
    least one underlying ``position.metadata.resources[idx]`` carries the
    cached CWICR variant catalog. They mirror the per-row variant pill on
    the BOQ grid so the same picker can swap variants from this aggregated
    view; ``current_variant_label`` is set when every contributing position
    agrees on the same pick (otherwise ``"__mixed__"`` so the UI can flag
    the conflict)."""

    name: str
    type: str
    unit: str
    total_quantity: float  # measurement, not money
    # v3 §10 - avg_unit_rate / total_cost are money: Decimal-as-string.
    avg_unit_rate: FiniteDecimal = Decimal("0")
    total_cost: FiniteDecimal = Decimal("0")
    positions_used: int

    # Variant surface - null when the resource has no abstract-resource
    # catalog cached on any contributing position.
    available_variants: list[dict[str, Any]] | None = None
    variant_stats: dict[str, Any] | None = None
    current_variant_label: str | None = None
    variant_default: str | None = None
    currency: str | None = None
    # CWICR resource_code - first non-empty value seen across contributing
    # rows. Used by the frontend to dedupe variant pickers when two summary
    # rows share an abstract-resource catalog (CWICR ships some rates with
    # multiple human-readable component names that resolve to the same
    # ``resource_code`` and therefore the same variant catalog).
    resource_code: str | None = None
    position_refs: list[ResourcePositionRef] = Field(default_factory=list)

    # Issue #106 - Pareto / ABC analysis. ``abc_percentage`` is the share
    # this resource takes of the total summed cost across the response
    # (``sum(item.total_cost for item in resources)``), expressed as 0–100.
    # ``abc_class`` is the conventional A/B/C bucket using the standard
    # 80/15/5 cumulative thresholds - A = top items that together make up
    # ~80 % of cost, B = next ~15 %, C = bottom ~5 %. Both fields are
    # populated server-side after rows are sorted by descending cost so
    # the frontend just renders without re-summing.
    abc_percentage: float = 0.0
    abc_class: str | None = None  # "A" | "B" | "C"

    @field_serializer("avg_unit_rate", "total_cost", when_used="json")
    def _ser_money(self, v: Decimal) -> str | None:
        return _serialise_money(v)


class ResourceTypeSummary(BaseModel):
    """Summary statistics for a single resource type.

    v3 §10 - ``total_cost`` is money; Decimal-as-string in JSON.
    """

    count: int
    total_cost: Decimal = Decimal("0")

    @field_serializer("total_cost", when_used="json")
    def _ser_total_cost(self, v: Decimal) -> str | None:
        return _serialise_money(v)


class ResourceSummaryResponse(TotalFlags):
    """Full resource summary for a BOQ - aggregated across all positions.

    v3 §10 - ``grand_total`` is money; Decimal-as-string in JSON.
    """

    total_resources: int
    by_type: dict[str, ResourceTypeSummary] = Field(default_factory=dict)
    resources: list[ResourceSummaryItem] = Field(default_factory=list)
    # Issue #106 - sum of every ``resource.total_cost`` in this response.
    # The frontend uses it to render the ABC dashboard's "Total" column
    # without recomputing, and to validate that the per-row percentages
    # sum to 100 (rounding tolerance ≤ 0.01).
    grand_total: Decimal = Decimal("0")
    # Native-currency amounts excluded from grand_total due to unusable FX.
    unconverted: dict[str, Decimal] = Field(default_factory=dict)
    currency: str = ""
    #: Direct cost of the bill; ``grand_total`` differs where a line total is not its resource sum.
    direct_cost: Decimal = Decimal("0")

    @field_serializer("grand_total", "direct_cost", when_used="json")
    def _ser_grand_total(self, v: Decimal) -> str | None:
        return _serialise_money(v)

    @field_serializer("unconverted", when_used="json")
    def _ser_unconverted(self, v: dict[str, Decimal]) -> dict[str, str | None]:
        return {code: _serialise_money(amount) for code, amount in v.items()}


class ResourceCodeMatch(BaseModel):
    """A single existing resource that already uses a given code.

    Issue #133. The reusable *definition* (name / type / unit / unit_rate /
    currency) plus where it was first found, so the BOQ editor can offer
    "insert the existing resource" vs "create a new one with another code".
    Quantity is intentionally NOT part of the definition - it is always
    per-instance (mirrors the #127 position-reuse contract).

    v3 §10 - ``unit_rate`` is money; Decimal-as-string in JSON.
    """

    code: str
    name: str = ""
    type: str = ""
    unit: str = ""
    unit_rate: FiniteDecimal = Decimal("0")
    currency: str = ""
    # Provenance - surfaced verbatim to the user in the collision prompt.
    position_id: str = ""
    position_ordinal: str = ""
    position_description: str = ""

    @field_serializer("unit_rate", when_used="json")
    def _ser_unit_rate(self, v: Decimal) -> str | None:
        return _serialise_money(v)


class ResourceCodeLookupResponse(BaseModel):
    """Result of a project-wide resource-code lookup (Issue #133)."""

    found: bool = False
    code: str = ""
    match: ResourceCodeMatch | None = None


class CO2MaterialBreakdown(BaseModel):
    """CO2 breakdown for a single material category."""

    material: str
    category: str = ""
    quantity: float
    unit: str
    co2_kg: float
    percentage: float
    positions_count: int = 0


class PositionCO2Detail(BaseModel):
    """CO2 data for a single BOQ position."""

    position_id: str
    ordinal: str
    description: str
    quantity: float
    unit: str
    epd_id: str | None = None
    epd_name: str | None = None
    gwp_per_unit: float = 0.0
    gwp_total: float = 0.0
    category: str = ""
    source: str = "none"  # "enriched" | "auto-detected" | "none"


class SustainabilityResponse(BaseModel):
    """Sustainability / CO2 analysis result for a BOQ."""

    total_co2_kg: float
    total_co2_tons: float
    breakdown: list[CO2MaterialBreakdown] = Field(default_factory=list)
    benchmark_per_m2: float | None = None
    rating: str = ""
    rating_label: str = ""
    project_area_m2: float | None = None
    positions_analyzed: int = 0
    positions_matched: int = 0
    lifecycle_stages: str = "A1-A3"
    data_quality: str = "estimated"  # "enriched" | "estimated" | "mixed"
    positions_detail: list[PositionCO2Detail] = Field(default_factory=list)
    eu_cpr_compliance: str = ""  # "excellent" | "good" | "acceptable" | "non-compliant" | ""
    eu_cpr_gwp_per_m2_year: float | None = None


class CO2EnrichResponse(BaseModel):
    """Response from the CO2 enrichment endpoint."""

    enriched: int = 0
    skipped: int = 0
    total: int = 0


class CO2AssignRequest(BaseModel):
    """Request to manually assign an EPD material to a position."""

    epd_id: str = Field(..., min_length=1, max_length=130)


# ── AACE Estimate Classification schemas ────────────────────────────────────


class EstimateClassificationMetrics(BaseModel):
    """Raw metrics used to determine the AACE estimate class."""

    total_positions: int = 0
    positions_with_rates: int = 0
    positions_with_resources: int = 0
    positions_with_classification: int = 0
    rate_completeness_pct: float = 0.0
    resource_completeness_pct: float = 0.0
    classification_completeness_pct: float = 0.0


class EstimateClassificationResponse(BaseModel):
    """Estimate classification result for a BOQ.

    Supports multiple classification systems resolved from the project's
    jurisdiction. AACE 18R-97 (integer classes 1-5) is the default, but
    jurisdictions may use their own taxonomy, e.g. Canadian CCA classes
    (letter classes D/C/B/A).
    """

    estimate_class: int | str = Field(
        ..., description="Class identifier: int for AACE (1-5), str for others (e.g. 'D')"
    )
    classification_system: str = Field(
        default="aace", description="Which system produced this class (aace, ca_cca, ...)"
    )
    class_label: str = Field(default="", description="Human-readable label (e.g. 'Screening')")
    accuracy_low: str = Field(default="", description="Lower accuracy bound (e.g. '-50%')")
    accuracy_high: str = Field(default="", description="Upper accuracy bound (e.g. '+100%')")
    definition_level_low: int = Field(default=0, ge=0, le=100, description="Lower definition level %")
    definition_level_high: int = Field(default=0, ge=0, le=100, description="Upper definition level %")
    methodology: str = Field(default="", description="Typical estimation methodology for this class")
    metrics: EstimateClassificationMetrics = Field(default_factory=EstimateClassificationMetrics)


# ── Sensitivity Analysis schemas ────────────────────────────────────────────


class SensitivityItem(BaseModel):
    """A single item in the sensitivity / tornado chart analysis.

    ``impact_low``/``impact_high`` are the deterministic +/-``variation_pct``
    band (kept for the detail table and backward compatibility). The optional
    fields are the probabilistic upgrade: ``variance_contribution_pct`` is the
    line's share of total cost variance from the Monte Carlo run, and
    ``swing_low``/``swing_high`` are its real P10/P90 deviation from its mean -
    the tornado bars now reflect the distribution, not a flat poke.
    """

    ordinal: str
    description: str
    total: float
    share_pct: float
    impact_low: float
    impact_high: float
    variance_contribution_pct: float | None = None
    rank_correlation: float | None = None
    swing_low: float | None = None
    swing_high: float | None = None


class SensitivityResponse(TotalFlags):
    """Sensitivity analysis (tornado chart) result for a BOQ.

    Shows which positions have the biggest impact on the total cost. When
    ``method == "monte_carlo"`` the ranking is driven by each line's share of
    total variance (with correlation), not just its magnitude.

    v3 §10 - ``base_total`` is money; Decimal-as-string in JSON.
    """

    currency: str = ""
    base_total: Decimal = Decimal("0")
    variation_pct: float = 10.0
    method: str = "monte_carlo"
    iterations: int = 0
    correlation: float = 0.0
    items: list[SensitivityItem] = Field(default_factory=list)

    @field_serializer("base_total", when_used="json")
    def _ser_base_total(self, v: Decimal) -> str | None:
        return _serialise_money(v)


# ── Monte Carlo Cost Risk Analysis schemas ────────────────────────────────


class CostRiskHistogramBin(BaseModel):
    """A single bin in the Monte Carlo histogram."""

    bin_start: float
    bin_end: float
    count: int


class CostRiskDriver(BaseModel):
    """A position contributing to total cost variance in Monte Carlo simulation.

    ``contribution_pct`` is the line's share of total variance (drivers sum to
    ~100%). ``rank_correlation`` is its Spearman correlation to the total, and
    ``swing_low``/``swing_high`` are its P10/P90 deviation from its own mean.
    """

    ordinal: str
    description: str
    contribution_pct: float
    rank_correlation: float = 0.0
    swing_low: float = 0.0
    swing_high: float = 0.0


class CostRiskPercentiles(BaseModel):
    """Percentile values from the Monte Carlo simulation."""

    p5: float = 0.0
    p10: float
    p25: float
    p50: float
    p75: float
    p80: float
    p90: float
    p95: float = 0.0


class CostRiskCdfPoint(BaseModel):
    """A point on the cumulative cost S-curve (probability the total is <= cost)."""

    cost: float
    cumulative_prob: float


class CostRiskResponse(TotalFlags):
    """Monte Carlo cost risk simulation result for a BOQ.

    Runs N correlated iterations of PERT-distributed cost sampling per position
    (a one-factor Gaussian copula links the lines so systemic risk does not
    cancel out), then returns the full distribution: P5..P95 percentiles, mean,
    standard deviation, coefficient of variation, a histogram, a cumulative
    S-curve, contingency at a target confidence, and the variance drivers.

    v3 §10 - ``base_total``, ``recommended_budget``, ``mean`` and ``std_dev``
    are money; Decimal-as-string in JSON.
    """

    iterations: int
    currency: str = ""
    base_total: Decimal = Decimal("0")
    mean: Decimal = Decimal("0")
    std_dev: Decimal = Decimal("0")
    cv_pct: float = 0.0
    percentiles: CostRiskPercentiles
    contingency_p80: float
    contingency_pct: float
    recommended_budget: Decimal = Decimal("0")
    target_confidence: int = 80
    prob_within_base: float = 0.0
    correlation: float = 0.0
    seed: int = 0
    convergence_status: str = "converged"
    convergence_margin_pct: float = 0.0
    histogram: list[CostRiskHistogramBin] = Field(default_factory=list)
    cdf: list[CostRiskCdfPoint] = Field(default_factory=list)
    risk_drivers: list[CostRiskDriver] = Field(default_factory=list)

    @field_serializer("base_total", "recommended_budget", "mean", "std_dev", when_used="json")
    def _ser_money(self, v: Decimal) -> str | None:
        return _serialise_money(v)


# ── AI Classification schemas ─────────────────────────────────────────────


class ClassifyRequest(BaseModel):
    """Request body for AI-powered classification code suggestion."""

    model_config = ConfigDict(str_strip_whitespace=True)

    description: str = Field(..., min_length=1, max_length=1000)
    unit: str = ""
    # Epic - Brazil (BRL invoice support feedback 2026-05-27): added ``nbr``
    # and ``sinapi`` so estimators on a Brazilian project can ask the
    # classifier for ABNT NBR 12721 cost groups or SINAPI composition codes
    # instead of being silently DIN-276'd by the default.
    project_standard: str = Field(
        default="din276",
        pattern=r"^(din276|nrm|masterformat|nbr|sinapi)$",
    )


class ClassificationSuggestion(BaseModel):
    """A single classification code suggestion with confidence score."""

    standard: str
    code: str
    label: str
    confidence: float = Field(ge=0.0, le=1.0)


class ClassifyResponse(BaseModel):
    """Response containing ranked classification code suggestions."""

    suggestions: list[ClassificationSuggestion] = Field(default_factory=list)


# ── CAD Element Classification schemas ─────────────────────────────────────


class CADElementInput(BaseModel):
    """A single CAD/BIM element for classification mapping."""

    id: str | None = None
    category: str = Field(..., min_length=1, max_length=255)
    classification: dict[str, str] = Field(default_factory=dict)


class ClassifyElementsRequest(BaseModel):
    """Request body for deterministic CAD element classification mapping.

    Takes a list of CAD elements (with Revit/IFC categories) and maps them
    to the requested construction classification standard using lookup tables.
    """

    model_config = ConfigDict(str_strip_whitespace=True)

    elements: list[CADElementInput] = Field(..., min_length=1, max_length=50000)
    # Epic - Brazil (2026-05-27): widened to accept ``nbr`` (ABNT NBR 12721)
    # and ``sinapi`` so a CAD/BIM upload on a BR project can map to the
    # Brazilian classification systems instead of defaulting to DIN 276.
    standard: str = Field(
        default="din276",
        pattern=r"^(din276|nrm|masterformat|nbr|sinapi)$",
    )


class ClassifiedElement(BaseModel):
    """A CAD element with classification codes added."""

    id: str | None = None
    category: str
    classification: dict[str, str] = Field(default_factory=dict)
    mapped: bool = False


class ClassifyElementsResponse(BaseModel):
    """Response for CAD element classification mapping."""

    elements: list[ClassifiedElement] = Field(default_factory=list)
    standard: str
    total: int = 0
    mapped_count: int = 0
    unmapped_count: int = 0


# ── AI Rate Suggestion schemas ─────────────────────────────────────────────


class SuggestRateRequest(BaseModel):
    """Request body for AI-powered market rate suggestion."""

    model_config = ConfigDict(str_strip_whitespace=True)

    description: str = Field(..., min_length=1, max_length=1000)
    unit: str = ""
    classification: dict[str, Any] = Field(default_factory=dict)
    region: str | None = None


class RateMatch(BaseModel):
    """A single rate match from vector search results.

    v3 §10 - ``rate`` is money; ``score`` stays float (similarity 0.0-1.0).
    """

    code: str
    description: str
    rate: FiniteDecimal = Decimal("0")
    region: str
    score: float

    @field_serializer("rate", when_used="json")
    def _ser_rate(self, v: Decimal) -> str | None:
        return _serialise_money(v)


class SuggestRateResponse(BaseModel):
    """Response containing a suggested market rate with supporting matches.

    v3 §10 - ``suggested_rate`` is money; ``confidence`` stays float (ratio).
    """

    suggested_rate: Decimal = Decimal("0")
    confidence: float = Field(ge=0.0, le=1.0)
    source: str = "vector_search"
    matches: list[RateMatch] = Field(default_factory=list)

    @field_serializer("suggested_rate", when_used="json")
    def _ser_suggested_rate(self, v: Decimal) -> str | None:
        return _serialise_money(v)


# ── Anomaly Detection schemas ──────────────────────────────────────────────


class PricingAnomaly(BaseModel):
    """A pricing anomaly detected in a BOQ position."""

    position_id: str
    field: str = "unit_rate"
    current_value: float
    market_range: dict[str, float] = Field(
        default_factory=dict,
        description="Market rate percentiles: p25, median, p75",
    )
    severity: str = Field(pattern=r"^(warning|error)$")
    message: str
    suggestion: float


class AnomalyCheckResponse(BaseModel):
    """Response from a BOQ pricing anomaly check."""

    anomalies: list[PricingAnomaly] = Field(default_factory=list)
    positions_checked: int = 0


# ── AI Cost Finder (vector search) ──────────────────────────────────────────


class CostItemSearchRequest(BaseModel):
    """Request body for AI-powered cost item search."""

    model_config = ConfigDict(str_strip_whitespace=True)

    query: str = Field(..., min_length=1, max_length=500)
    unit: str | None = Field(default=None, max_length=20)
    region: str | None = Field(default=None, max_length=50)
    limit: int = Field(default=15, ge=1, le=30)
    min_score: float = Field(default=0.3, ge=0.0, le=1.0)


class CostItemSearchResult(BaseModel):
    """A single cost item result from vector search."""

    id: str
    code: str
    description: str
    unit: str
    rate: float
    region: str
    score: float = Field(ge=0.0, le=1.0)
    classification: dict[str, str] = Field(default_factory=dict)
    components: list[dict[str, Any]] = Field(default_factory=list)
    # Empty when the underlying CostItem row has no currency; the
    # frontend renders bare numbers in that case rather than mis-stamping
    # EUR onto a USD/GBP/JPY-currency catalogue row.
    currency: str = ""


class CostItemSearchResponse(BaseModel):
    """Response from AI cost item search."""

    results: list[CostItemSearchResult] = Field(default_factory=list)
    total_found: int = 0
    query_embedding_ms: float = 0.0
    search_ms: float = 0.0


# ── LLM-powered AI features ─────────────────────────────────────────────────


class EnhanceDescriptionRequest(BaseModel):
    """Request to enhance a BOQ position description via LLM."""

    description: str = Field(..., min_length=2, max_length=500)
    unit: str = "m2"
    classification: dict[str, str] = Field(default_factory=dict)
    locale: str = Field(default="en", max_length=10)


class EnhanceDescriptionResponse(BaseModel):
    """Enhanced description with specs and standards."""

    enhanced_description: str
    specifications: list[str] = Field(default_factory=list)
    standards: list[str] = Field(default_factory=list)
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    model_used: str = ""
    tokens_used: int = 0


class SuggestPrerequisitesRequest(BaseModel):
    """Request to suggest prerequisite/related positions."""

    description: str = Field(..., min_length=2, max_length=500)
    unit: str = "m2"
    classification: dict[str, str] = Field(default_factory=dict)
    existing_descriptions: list[str] = Field(default_factory=list)
    locale: str = Field(default="en", max_length=10)


class PrerequisiteItem(BaseModel):
    """A single suggested prerequisite/companion position.

    v3 §10 - ``typical_rate_eur`` is money; Decimal-as-string in JSON.
    """

    description: str
    unit: str
    typical_rate_eur: FiniteDecimal = Decimal("0")
    relationship: str = "companion"  # prerequisite | companion | successor
    reason: str = ""

    @field_serializer("typical_rate_eur", when_used="json")
    def _ser_typical_rate(self, v: Decimal) -> str | None:
        return _serialise_money(v)


class SuggestPrerequisitesResponse(BaseModel):
    """List of suggested prerequisite positions."""

    suggestions: list[PrerequisiteItem] = Field(default_factory=list)
    model_used: str = ""
    tokens_used: int = 0


class CheckScopeRequest(BaseModel):
    """Request to check BOQ scope completeness.

    Region / currency default to empty so the LLM scope analysis runs
    without DACH-biased trade packages (Bauhauptgewerbe / Ausbaugewerbe
    only make sense in German practice). The AI prompt is responsible
    for picking region-appropriate trade lists when these are populated.
    """

    project_type: str = "general"  # residential, commercial, industrial, infrastructure
    region: str = ""
    currency: str = ""
    locale: str = Field(default="en", max_length=10)


class ScopeMissingItem(BaseModel):
    """A single missing scope item.

    v3 §10 - ``estimated_rate`` is money; Decimal-as-string in JSON.
    """

    description: str
    category: str = ""
    priority: str = "medium"  # high | medium | low
    reason: str = ""
    estimated_rate: FiniteDecimal = Decimal("0")
    unit: str = "lsum"

    @field_serializer("estimated_rate", when_used="json")
    def _ser_estimated_rate(self, v: Decimal) -> str | None:
        return _serialise_money(v)


class CheckScopeResponse(BaseModel):
    """Scope completeness analysis result."""

    completeness_score: float = Field(default=0.0, ge=0.0, le=1.0)
    missing_items: list[ScopeMissingItem] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    summary: str = ""
    model_used: str = ""
    tokens_used: int = 0


class UnitRateAverage(BaseModel):
    """Average unit rate of the priced lines that share one unit and one currency."""

    unit: str
    currency: str
    avg_unit_rate: FiniteDecimal = Decimal("0")
    position_count: int = 0

    @field_serializer("avg_unit_rate", when_used="json")
    def _ser_money(self, v: Decimal) -> str | None:
        return _serialise_money(v)


class BOQStatisticsResponse(TotalFlags):
    """Aggregated statistics for a BOQ.

    v3 §10 - ``direct_cost`` / ``grand_total`` / ``avg_unit_rate`` are
    money; emitted as Decimal-as-string. Percentage fields stay float.
    """

    boq_id: str
    boq_name: str
    status: str
    position_count: int = 0
    section_count: int = 0
    direct_cost: Decimal = Decimal("0")
    grand_total: Decimal = Decimal("0")
    # One figure only when every priced line shares a unit and a currency: an
    # average of a rate per m3 and a rate per t is no rate of anything.
    avg_unit_rate: Decimal | None = None
    avg_unit_rate_by_unit: list[UnitRateAverage] = Field(default_factory=list)
    completion_pct: float = Field(
        default=0.0,
        description="Percentage of positions with both quantity > 0 and unit_rate > 0",
    )
    unit_breakdown: dict[str, int] = Field(
        default_factory=dict,
        description="Count of positions per unit type (m2, m3, kg, etc.)",
    )
    source_breakdown: dict[str, int] = Field(
        default_factory=dict,
        description="Count of positions per source (manual, template, gaeb_import, etc.)",
    )
    classification_coverage_pct: float = Field(
        default=0.0,
        description="Percentage of positions with at least one classification code",
    )
    created_at: datetime
    updated_at: datetime

    @field_serializer("direct_cost", "grand_total", "avg_unit_rate", when_used="json")
    def _ser_money(self, v: Decimal | None) -> str | None:
        return _serialise_money(v)


class EscalateRateRequest(BaseModel):
    """Request to escalate a rate to current prices.

    Currency / region default to empty so the AI prompt pipes blank
    strings into the LLM template - interpreted as "no constraint
    specified". Hardcoding EUR + DACH steered every escalation toward
    a German construction cost index, even on US/UK projects
    where a US or UK construction cost index would be the right index.
    """

    description: str = Field(..., min_length=2, max_length=500)
    unit: str = "m2"
    rate: float = Field(..., gt=0)
    currency: str = ""
    base_year: int = Field(default=2023, ge=2000, le=2030)
    target_year: int = Field(default=2026, ge=2000, le=2035)
    region: str = ""
    locale: str = Field(default="en", max_length=10)


class EscalationFactors(BaseModel):
    """Breakdown of escalation factors.

    v3 §10 - ``labor_cost_change`` is money (annual labour cost delta);
    Decimal-as-string in JSON. ``material_inflation`` and
    ``regional_adjustment`` stay float (they are pure ratios/percentages).
    """

    material_inflation: float = 0.0
    labor_cost_change: FiniteDecimal = Decimal("0")
    regional_adjustment: float = 0.0

    @field_serializer("labor_cost_change", when_used="json")
    def _ser_labor_cost_change(self, v: Decimal) -> str | None:
        return _serialise_money(v)


class EscalateRateResponse(BaseModel):
    """Rate escalation result.

    v3 §10 - ``original_rate`` and ``escalated_rate`` are money;
    Decimal-as-string in JSON.
    """

    original_rate: Decimal = Decimal("0")
    escalated_rate: Decimal = Decimal("0")
    escalation_percent: float
    factors: EscalationFactors = Field(default_factory=EscalationFactors)
    confidence: str = "medium"  # high | medium | low
    reasoning: str = ""
    model_used: str = ""
    tokens_used: int = 0

    @field_serializer("original_rate", "escalated_rate", when_used="json")
    def _ser_money(self, v: Decimal) -> str | None:
        return _serialise_money(v)


# ── Project Intelligence (RFC 25) ───────────────────────────────────────────


class LineItemResponse(BaseModel):
    """A single line item in the cost-drivers Pareto widget.

    v3 §10 - ``unit_rate`` and ``total_cost`` are money; Decimal-as-string
    in JSON.
    """

    position_id: str
    description: str = ""
    unit: str = ""
    quantity: float = 0.0
    unit_rate: Decimal = Decimal("0")
    total_cost: Decimal = Decimal("0")

    @field_serializer("unit_rate", "total_cost", when_used="json")
    def _ser_money(self, v: Decimal) -> str | None:
        return _serialise_money(v)

    share_of_total: float = Field(0.0, description="Share of the aggregate project total - 0.0 to 1.0")
    #: Currency of ``total_cost``; ``unit_rate`` stays as entered, in ``unit_rate_currency``.
    currency: str = ""
    unit_rate_currency: str = ""
    #: False when the project total behind ``share_of_total`` leaves money out.
    is_share_complete: bool = True
    fx_missing: list[FxMissingAmount] = Field(default_factory=list)


class CostRollupItem(TotalFlags):
    """One row in the classification-grouped cost rollup."""

    code: str = ""
    label: str = ""
    total: FiniteDecimal = Decimal("0")
    currency: str = ""
    position_count: int = 0

    @field_serializer("total", when_used="json")
    def _ser_total(self, v: Decimal) -> str | None:
        return _serialise_money(v)


class AnomalyResponse(BaseModel):
    """Single anomaly flag on a BOQ position.

    Anomaly detection for v1.9.1 is pure statistics (z-score on unit_rate
    within the same classification group, neighbour-median jump detection,
    and simple missing-field checks). ML-based detection is deferred to
    v1.9.2 - see RFC 25.
    """

    position_id: str
    ordinal: str = ""
    description: str = ""
    type: str = Field(..., description="outlier | jump | format")
    severity: str = Field("warning", description="info | warning | error")
    detail: str = ""
    value: float | None = None
    reference: float | None = None


# ── Feature 1: model→BOQ quantity-link schemas ────────────────────────────────

# The canonical aggregation modes a link may apply across its bound
# elements. Kept as a Literal so a typo is a 422, not a silent "sum".
QuantityAggregation = Literal["sum", "max", "min", "count", "first"]


class QuantityLinkCreate(BaseModel):
    """Bind a BOQ position numeric field to one or more BIM elements.

    The link is an *extraction rule*, never a cached value. Creating it
    does NOT mutate the position quantity - call the refresh + confirm
    endpoints to pull and (human-)apply values.
    """

    model_config = ConfigDict(str_strip_whitespace=True)

    # Issue #592: an 'inherit' link names no model or elements of its own; it
    # reads those of the nearest BIM-linked ancestor section at compute time.
    model_id: UUID | None = None
    element_stable_ids: list[str] = Field(default_factory=list)
    element_source: Literal["own", "inherit"] = "own"
    variable_overrides: dict[str, str] = Field(default_factory=dict)
    # Inherit only: drop the line's own element links and quantity links in
    # the same transaction instead of answering 409.
    replace_own: bool = False
    # Issue #347: quantity_field is required in 'field' mode and ignored in
    # 'formula' mode, so it is optional here and cross-checked below.
    quantity_field: str | None = Field(default=None, max_length=64)
    target_field: Literal["quantity"] = "quantity"
    aggregation: QuantityAggregation = "sum"
    # Issue #347: per-element projection. 'field' reads quantity_field off each
    # element; 'formula' evaluates ``formula`` per element then aggregates.
    projection_mode: Literal["field", "formula"] = "field"
    formula: str | None = Field(default=None, max_length=512)

    @field_validator("element_stable_ids")
    @classmethod
    def _dedupe_non_empty(cls, v: list[str]) -> list[str]:
        """Strip blanks and duplicates while preserving first-seen order."""
        seen: set[str] = set()
        out: list[str] = []
        for raw in v:
            s = str(raw).strip()
            if s and s not in seen:
                seen.add(s)
                out.append(s)
        return out

    @field_validator("variable_overrides", mode="before")
    @classmethod
    def _check_overrides(cls, v: object) -> dict[str, str]:
        """Imposed values: formula identifiers mapped to exact decimal strings."""
        return normalize_variable_overrides(v)

    @model_validator(mode="after")
    def _check_projection(self) -> "QuantityLinkCreate":
        """Enforce the mode-specific requirements and pre-validate the formula.

        'field' mode needs a non-empty ``quantity_field``. 'formula' mode needs
        a non-empty ``formula`` that parses under the safe grammar (rejected as
        a 422 here rather than surfacing at refresh time); ``quantity_field`` is
        normalised to "" so the NOT NULL column can store it.
        """
        from app.modules.boq.quantity_formula import FormulaError, validate_formula

        if self.element_source == "own":
            if self.model_id is None:
                raise ValueError("model_id is required when element_source is 'own'")
            if not self.element_stable_ids:
                raise ValueError("element_stable_ids must contain at least one id")
        else:
            # The elements come from the ancestor section; any sent are ignored.
            self.element_stable_ids = []
        if self.projection_mode == "formula":
            if not (self.formula or "").strip():
                raise ValueError("formula is required when projection_mode is 'formula'")
            try:
                validate_formula(self.formula or "")
            except FormulaError as exc:
                raise ValueError(f"invalid formula: {exc}") from exc
            if self.quantity_field is None:
                self.quantity_field = ""
        else:
            if not (self.quantity_field or "").strip():
                raise ValueError("quantity_field is required when projection_mode is 'field'")
            # A field-mode link never carries a formula.
            self.formula = None
        return self


def normalize_variable_overrides(v: object) -> dict[str, str]:
    """Validate imposed formula variables: identifier keys, finite decimal values.

    Values are kept as decimal strings so an imposed ``0.1`` stays exact.
    Raises ``ValueError`` (a 422 through pydantic) on a bad name or value.
    """
    from decimal import Decimal, InvalidOperation

    from app.modules.boq.quantity_formula import normalize_var_name

    if v is None:
        return {}
    if not isinstance(v, dict):
        raise ValueError("variable_overrides must be an object")
    if len(v) > 50:
        raise ValueError("at most 50 imposed variables")
    out: dict[str, str] = {}
    for raw_key, raw_value in v.items():
        key = str(raw_key).strip()
        if not key or normalize_var_name(key) != key:
            raise ValueError(f"invalid variable name: {raw_key!r}")
        if isinstance(raw_value, bool) or raw_value is None:
            raise ValueError(f"invalid value for {key}")
        try:
            number = Decimal(str(raw_value).strip())
        except (InvalidOperation, ValueError) as exc:
            raise ValueError(f"invalid value for {key}") from exc
        if not number.is_finite():
            raise ValueError(f"invalid value for {key}")
        out[key] = str(number)
    return out


class QuantityLinkUpdate(BaseModel):
    """Replace the imposed variables of a link (Issue #592), optionally its formula."""

    model_config = ConfigDict(str_strip_whitespace=True)

    variable_overrides: dict[str, str] = Field(default_factory=dict)
    formula: str | None = Field(default=None, max_length=512)
    aggregation: QuantityAggregation | None = None

    @field_validator("variable_overrides", mode="before")
    @classmethod
    def _check_overrides(cls, v: object) -> dict[str, str]:
        return normalize_variable_overrides(v)

    @field_validator("formula")
    @classmethod
    def _check_formula(cls, v: str | None) -> str | None:
        from app.modules.boq.quantity_formula import FormulaError, validate_formula

        if v is None:
            return None
        if not v.strip():
            raise ValueError("formula must not be empty")
        try:
            validate_formula(v)
        except FormulaError as exc:
            raise ValueError(f"invalid formula: {exc}") from exc
        return v


class QuantityLinkHealth(BaseModel):
    """What the last compute of a link found (Issue #592).

    ``kept`` elements fed the quantity, ``left_out`` did not (vanished from the
    model, or lacking a variable the formula needs, listed in
    ``missing_variables``). For an inherit link ``ancestor_position_id`` is the
    section it read from; ``ancestor_has_elements`` is False when no ancestor
    is linked to the model any more.
    """

    kept: int = 0
    left_out: int = 0
    missing_variables: list[str] = Field(default_factory=list)
    ancestor_position_id: UUID | None = None
    ancestor_has_elements: bool = True
    checked_at: str | None = None


class QuantityLinkResponse(BaseModel):
    """A persisted quantity link returned from the API."""

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: UUID
    position_id: UUID
    boq_id: UUID
    model_id: UUID
    element_stable_ids: list[str]
    quantity_field: str
    target_field: str
    aggregation: str
    # Issue #347: per-element formula projection. ``projection_mode`` reads as
    # 'field' for legacy rows (server_default); ``formula`` is None in that mode.
    projection_mode: str = "field"
    formula: str | None = None
    # Issue #592: own elements or the ancestor section's; imposed variables;
    # the health of the last compute (from ``metadata["health"]``).
    element_source: str = "own"
    variable_overrides: dict[str, str] = Field(default_factory=dict)
    health: QuantityLinkHealth | None = None
    status: str
    source_model_version: str | None = None
    last_applied_quantity: str | None = None
    last_pulled_at: str | None = None
    last_applied_at: str | None = None
    created_at: datetime
    updated_at: datetime

    @field_validator("projection_mode", mode="before")
    @classmethod
    def _default_projection_mode(cls, v: object) -> str:
        """Coerce a NULL projection_mode (legacy rows) to 'field'."""
        return str(v) if v else "field"

    @field_validator("element_source", mode="before")
    @classmethod
    def _default_element_source(cls, v: object) -> str:
        return str(v) if v else "own"

    @field_validator("variable_overrides", mode="before")
    @classmethod
    def _default_overrides(cls, v: object) -> dict[str, str]:
        return {str(k): str(val) for k, val in v.items()} if isinstance(v, dict) else {}

    @model_validator(mode="before")
    @classmethod
    def _health_from_metadata(cls, data: object) -> object:
        """Lift ``metadata_["health"]`` off an ORM row into ``health``."""
        if isinstance(data, dict):
            return data
        meta = getattr(data, "metadata_", None)
        health = meta.get("health") if isinstance(meta, dict) else None
        fields = {name: getattr(data, name, None) for name in cls.model_fields if name != "health"}
        fields["health"] = health if isinstance(health, dict) else None
        return fields


class QuantityLinkRefreshRow(BaseModel):
    """Per-position review row produced by the refresh endpoint.

    ``new_quantity`` is what the bound elements compute *now* (post the
    latest model version). ``old_quantity`` is the position's current
    stored value. ``delta`` = new − old. Nothing is written until the
    confirm endpoint is called for the chosen links (the architecture guide §7).
    """

    link_id: UUID
    position_id: UUID
    ordinal: str
    description: str
    quantity_field: str
    target_field: str
    aggregation: str
    unit: str
    old_quantity: str
    new_quantity: str
    delta: str
    changed: bool
    status: str
    contributing_elements: list[str]
    missing_element_ids: list[str]
    message: str = ""
    # Issue #592
    element_source: str = "own"
    inherited_from_position_id: UUID | None = None
    missing_variables: list[str] = Field(default_factory=list)


class QuantityLinkRefreshResponse(BaseModel):
    """Result of probing every link in a BOQ against the latest model."""

    boq_id: UUID
    checked: int
    stale: int
    rows: list[QuantityLinkRefreshRow]


class QuantityLinkApplyRequest(BaseModel):
    """Confirm payload - explicit list of link ids to apply (human gate)."""

    model_config = ConfigDict(str_strip_whitespace=True)

    link_ids: list[UUID] = Field(..., min_length=1)


class QuantityLinkApplyResultRow(BaseModel):
    """Outcome of applying one re-pulled quantity to its position."""

    link_id: UUID
    position_id: UUID
    ordinal: str
    applied: bool
    old_quantity: str
    new_quantity: str
    message: str = ""


class QuantityLinkApplyResponse(BaseModel):
    """Aggregate result of a confirm/apply call."""

    boq_id: UUID
    applied: int
    skipped: int
    results: list[QuantityLinkApplyResultRow]


# ── Feature 2: estimate baseline / line-level compare schemas ─────────────────

# How a position pairs across the two BOQs and what (if anything) moved.
CompareChangeType = Literal["added", "removed", "qty_changed", "rate_changed", "changed", "unchanged"]


class ComparePositionRow(BaseModel):
    """One classified line in a BOQ-to-BOQ comparison.

    Money/quantity fields are emitted as plain decimal strings (same
    contract as :class:`PositionResponse`) so large totals round-trip
    exactly and stay locale-neutral. ``*_base`` totals are the position
    totals rebased into the project base currency via the existing FX
    table so a multi-currency estimate compares apples to apples.
    """

    change_type: CompareChangeType
    match_key: str
    reference_code: str | None = None
    ordinal: str
    description: str
    unit: str

    old_quantity: str | None = None
    new_quantity: str | None = None
    old_unit_rate: str | None = None
    new_unit_rate: str | None = None
    old_total: str | None = None
    new_total: str | None = None
    old_total_base: str | None = None
    new_total_base: str | None = None
    currency: str = ""
    #: Null when the two bills have no common currency to subtract in.
    total_delta_base: str | None = "0"


class CompareSummary(BaseModel):
    """Roll-up counts + base-currency money deltas for a comparison."""

    base_currency: str = ""
    added: int = 0
    removed: int = 0
    qty_changed: int = 0
    rate_changed: int = 0
    changed: int = 0
    unchanged: int = 0
    old_direct_cost_base: str = "0"
    new_direct_cost_base: str = "0"
    #: Null when ``comparable`` is false.
    direct_cost_delta_base: str | None = "0"
    #: False when the projects differ in currency and the base project has no rate for the other.
    comparable: bool = True
    #: Currency of the ``new`` money: ``base_currency`` once converted, else the other project's own.
    other_currency: str = ""
    old_fx_missing: list[FxMissingAmount] = Field(default_factory=list)
    new_fx_missing: list[FxMissingAmount] = Field(default_factory=list)
    #: Lines that repeat a match key of their own bill; they are paired in order.
    duplicate_keys: int = 0


class BOQCompareResponse(BaseModel):
    """Side-by-side comparison of two BOQs (pure read, no mutation)."""

    base_boq_id: UUID
    other_boq_id: UUID
    base_boq_name: str
    other_boq_name: str
    summary: CompareSummary
    rows: list[ComparePositionRow]


# ── Import preview schemas ──────────────────────────────────────────────────


class ImportPreviewPosition(BaseModel):
    """One parsed position returned by the import preview endpoint.

    Mirrors the fields of :class:`ImportedPosition` (from the importer
    protocol) with an explicit ``total`` computed as ``quantity * unit_rate``.
    """

    model_config = ConfigDict(from_attributes=True)

    ordinal: str = ""
    description: str = ""
    unit: str = "pcs"
    quantity: float = 0.0
    unit_rate: FiniteDecimal = Decimal("0")
    total: FiniteDecimal = Decimal("0")
    is_section: bool = False
    classification: dict[str, Any] = Field(default_factory=dict)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_serializer("unit_rate", "total", when_used="json")
    def _ser_money(self, v: Decimal) -> str | None:
        return _serialise_money(v)


class ImportPreviewResponse(BaseModel):
    """Response schema for the import preview endpoint.

    Returns parsed positions WITHOUT persisting anything to the database.
    When the file contains more than 500 positions, the ``positions`` list
    is truncated and ``truncated`` is set to ``True``. Aggregate counts
    (``total_positions``, ``total_sections``, ``skipped``) always reflect
    the full file regardless of truncation.
    """

    source_format: str = ""
    currency: str = ""
    total_positions: int = 0
    total_sections: int = 0
    skipped: int = 0
    positions: list[ImportPreviewPosition] = Field(default_factory=list)
    warnings: list[dict[str, Any]] = Field(default_factory=list)
    errors: list[dict[str, Any]] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)
    truncated: bool = False


# ── Monte Carlo contingency applied to the estimate ─────────────────────────


class RiskContingencySuggestion(BaseModel):
    """What applying a contingency at one percentile would write (AI-free, but still a suggestion)."""

    percentile: int
    amount: FiniteDecimal
    pct_of_base: float
    base_total: FiniteDecimal
    budget: FiniteDecimal
    below_base: bool = False
    iterations: int
    seed: int
    optimistic_pct: float
    pessimistic_pct: float
    correlation: float
    convergence_status: str
    convergence_margin_pct: float
    prob_within_base: float
    confidence: float = Field(..., ge=0.0, le=1.0)
    fingerprint: str
    source: Literal["positions", "register"] = "positions"
    mode: Literal["fixed", "percentage"] = "fixed"
    #: Direct cost a percentage line refers to.
    direct_cost: FiniteDecimal | None = None
    #: Percentage the line would carry in ``percentage`` mode (4 dp, Decimal-as-string).
    percentage: FiniteDecimal | None = None
    #: Register source: number of risks used.
    items_used: int | None = None
    register_fingerprint: str | None = None

    @field_serializer("amount", "base_total", "budget", "direct_cost", when_used="json")
    def _ser_money(self, v: Decimal | None) -> str | None:
        return None if v is None else _serialise_money(v)

    @field_serializer("percentage", when_used="json")
    def _ser_percentage(self, v: Decimal | None) -> str | None:
        return None if v is None else str(v)


class AppliedRiskContingency(BaseModel):
    """The contingency line written from a risk run, with the run behind it."""

    markup_id: UUID
    name: str
    is_active: bool
    line_amount: str
    percentile: int
    amount: str
    pct_of_base: float | None = None
    base_total: str | None = None
    seed: int | None = None
    iterations: int | None = None
    optimistic_pct: float | None = None
    pessimistic_pct: float | None = None
    correlation: float | None = None
    convergence_status: str | None = None
    fingerprint: str | None = None
    applied_at: str | None = None
    applied_by: str | None = None
    applied_by_email: str | None = None
    can_undo_to_previous: bool = False
    source: Literal["positions", "register"] = "positions"
    mode: Literal["fixed", "percentage"] = "fixed"
    #: Percentage the line carries (percentage mode).
    percentage: str | None = None
    #: Register source: the risks behind the run, as they stood when it was applied.
    items_used: int | None = None
    risk_items: list[dict[str, Any]] | None = None
    register_fingerprint: str | None = None


class RiskContingencyStatus(TotalFlags):
    """Suggestion, what is applied, and how far the risk picture moved since."""

    suggestion: RiskContingencySuggestion | None = None
    applied: AppliedRiskContingency | None = None
    #: Risk inputs (line totals and bands) changed since the contingency was applied.
    stale: bool = False
    #: Like-for-like re-run (same percentile, seed, iterations, band) minus the applied amount.
    drift_amount: str | None = None
    drift_pct: float | None = None
    current_fingerprint: str | None = None
    #: Why no suggestion could be made for the requested source and mode.
    suggestion_error: str | None = None


class ApplyRiskContingencyRequest(BaseModel):
    """The estimator confirms one percentile; the server recomputes the amount.

    ``expected_amount`` is the figure the estimator saw. When the bill moved
    between preview and confirm the server refuses (409) rather than write a
    number nobody looked at.
    """

    model_config = ConfigDict(str_strip_whitespace=True)

    percentile: int = Field(..., ge=50, le=99)
    iterations: int = Field(default=5000, ge=100, le=20000)
    optimistic_pct: float = Field(default=15.0, ge=0.0, le=50.0)
    pessimistic_pct: float = Field(default=25.0, ge=0.0, le=100.0)
    correlation: float = Field(default=0.2, ge=0.0, le=0.95)
    expected_amount: FiniteDecimal | None = Field(default=None, ge=0)
    name: str | None = Field(default=None, max_length=255)
    #: ``positions`` samples the bill's ranges, ``register`` the project risk register.
    source: Literal["positions", "register"] = "positions"
    #: ``fixed`` writes the amount, ``percentage`` a share of the direct cost that follows quantity edits.
    mode: Literal["fixed", "percentage"] = "fixed"


# ── Resource price alignment with a region's price sheet ────────────────────


class PriceAlignmentRow(BaseModel):
    """One resource whose price in the bill differs from the sheet."""

    resource_key: str
    name: str
    code: str
    unit: str
    currency: str
    old_prices: list[str]
    new_price: str
    delta: str
    positions: int
    rows: int
    amount_delta: str
    position_ids: list[str]

    @field_validator("old_prices", mode="before")
    @classmethod
    def _old_as_str(cls, v: Any) -> list[str]:
        return [str(x) for x in v or []]

    @field_validator("new_price", "delta", "amount_delta", mode="before")
    @classmethod
    def _money_as_str(cls, v: Any) -> str:
        return str(v)


class CompositionComponent(BaseModel):
    """One resource row of a position and what is wrong with it."""

    index: int
    name: str
    unit: str = ""
    quantity: str
    unit_rate: str
    issues: list[str] = Field(default_factory=list)


class PositionComposition(BaseModel):
    """Stored unit rate of a position against the rate its resource rows derive."""

    stored_unit_rate: str
    derived_unit_rate: str
    delta: str
    coherent: bool
    fx_missing: list[str] = Field(default_factory=list)
    components: list[CompositionComponent] = Field(default_factory=list)


class PriceAlignmentPreview(BaseModel):
    """Dry run of aligning a bill with a region's resource price sheet."""

    boq_id: UUID
    region: str
    sheet_resources: int
    rows: list[PriceAlignmentRow]
    rows_skipped_currency: int
    amount_delta_total: str

    @field_validator("amount_delta_total", mode="before")
    @classmethod
    def _total_as_str(cls, v: Any) -> str:
        return str(v)


class PriceAlignmentApplyRequest(BaseModel):
    """The resources the estimator selected from the preview."""

    region: str = Field(..., min_length=1, max_length=50)
    resource_keys: list[str] = Field(..., min_length=1, max_length=5000)


class PriceAlignmentApplyResult(BaseModel):
    """What the alignment wrote."""

    boq_id: UUID
    region: str
    positions_changed: int
    rows_changed: int
    rates_kept: int
    audit_id: UUID
