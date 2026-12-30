"""Customer offer request and response schemas.

Money is a decimal string on every field, in and out.
"""

from __future__ import annotations

import re
import uuid
from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, TypeAdapter, field_validator, model_validator

from app.core.tax_components import TaxComponentIn, check_components
from app.modules.offers.pricing import LINE_ROLES, MARKUP_PRESENTATIONS, TAX_MODES, dec

StandardTextKind = Literal["intro", "payment_terms", "validity", "conditions", "warranty", "closing", "legal_notice"]
TextKind = StandardTextKind | Literal["custom"]
Status = Literal["draft", "sent", "accepted", "declined", "expired", "superseded"]
_DECIMAL = r"^-?\d{1,15}(\.\d{1,6})?$"


class InstalmentIn(BaseModel):
    """A draft instalment shaped like a contract milestone."""

    code: str = Field(default="", max_length=40)
    name: str = Field(default="", max_length=200)
    kind: Literal["deposit", "progress", "final"] = "progress"
    percent: str | None = Field(default=None, pattern=_DECIMAL)
    value: str | None = Field(default=None, pattern=_DECIMAL)
    due: dict[str, Any] = Field(default_factory=lambda: {"type": "signing"})
    lag_days: int = Field(default=0, ge=0, le=3650)
    payment_terms_days: int | None = Field(default=None, ge=0, le=365)
    basis: Literal["percent", "value"] | None = Field(
        default=None, description="Which figure was typed. A percentage follows the net; an amount stays fixed."
    )
    names: dict[str, str] | None = Field(
        default=None, description="The description in several document languages, from a company template."
    )

    @field_validator("names")
    @classmethod
    def _names(cls, v: dict[str, str] | None) -> dict[str, str] | None:
        if v is None:
            return None
        if len(v) > 60 or any(len(k) > 10 or len(text) > 200 for k, text in v.items()):
            raise ValueError("an instalment description is too long")
        return {k: text.strip() for k, text in v.items() if text.strip()}


class TextEntryIn(BaseModel):
    source: Literal["company", "project", "offer"] = "offer"
    body: str = Field(default="", max_length=8000)
    block_id: uuid.UUID | None = None
    title: str = Field(default="", max_length=120, description="Custom blocks only: the heading they print under.")
    position: StandardTextKind = Field(
        default="conditions", description="Custom blocks only: the standard text they print after."
    )


class OfferCreate(BaseModel):
    project_id: uuid.UUID
    boq_id: uuid.UUID
    contact_id: uuid.UUID | None = None
    locale: str | None = Field(default=None, max_length=10)


class OfferUpdate(BaseModel):
    """Every field optional: a PATCH changes what it names."""

    contact_id: uuid.UUID | None = None
    customer_kind: Literal["private", "business"] | None = None
    number: str | None = Field(default=None, min_length=1, max_length=60)
    issue_date: date | None = None
    validity_days: int | None = Field(default=None, ge=1, le=3650)
    valid_until: date | None = None
    payment_days: int | None = Field(default=None, ge=0, le=365)
    reference: str | None = Field(default=None, max_length=120)
    contact_person: dict[str, str] | None = None
    licence_number: str | None = Field(default=None, max_length=60)
    locale: str | None = Field(default=None, max_length=10)
    title: str | None = Field(default=None, max_length=120)
    tax_mode: str | None = None
    tax_rate: str | None = Field(default=None, pattern=r"^\d{1,3}(\.\d{1,4})?$")
    tax_components: list[TaxComponentIn] | None = Field(
        default=None, description="The named sales taxes, each on the net. One entry is an ordinary single rate."
    )
    markup_presentation: str | None = None
    site_same_as_billing: bool | None = None
    options: dict[str, Any] | None = None
    texts: dict[str, TextEntryIn | None] | None = Field(
        default=None, description="By text kind, or 'custom:<hex id>' for an own block; null removes an own block."
    )
    instalments: list[InstalmentIn] | None = None
    retention_percent: str | None = Field(default=None, pattern=r"^\d{1,3}(\.\d{1,4})?$")
    advance_security: bool | None = None

    @field_validator("tax_components")
    @classmethod
    def _components(cls, v: list[TaxComponentIn] | None) -> list[TaxComponentIn] | None:
        check_components(v or [])
        return v

    @field_validator("tax_mode")
    @classmethod
    def _mode(cls, v: str | None) -> str | None:
        if v is not None and v not in TAX_MODES:
            raise ValueError("unknown tax mode")
        return v

    @field_validator("markup_presentation")
    @classmethod
    def _presentation(cls, v: str | None) -> str | None:
        if v is not None and v not in MARKUP_PRESENTATIONS:
            raise ValueError("unknown markup presentation")
        return v


class OfferResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    project_id: uuid.UUID
    boq_id: uuid.UUID | None
    group_id: uuid.UUID
    number: str
    revision: str
    status: Status
    contact_id: uuid.UUID | None
    customer_kind: str
    customer: dict[str, Any]
    site_address: dict[str, Any]
    site_same_as_billing: bool
    pack_key: str | None
    locale: str
    title: str
    currency: str
    tax_mode: str
    tax_rate: str
    tax_label: str
    tax_components: list[dict[str, Any]] = Field(default_factory=list)
    issue_date: date
    validity_days: int | None
    valid_until: date | None
    payment_days: int | None
    reference: str
    contact_person: dict[str, Any]
    licence_number: str
    markup_presentation: str
    options: dict[str, Any]
    lines: list[dict[str, Any]]
    totals: dict[str, Any]
    estimate_net: str
    texts: dict[str, Any]
    instalments: list[dict[str, Any]]
    schedule: list[dict[str, Any]]
    retention_percent: str
    advance_security: bool
    sent_at: datetime | None
    decided_at: datetime | None
    accepted_options: list[str]
    contract_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime
    stale: bool = False
    editable: bool = True
    #: A draft revision of an earlier offer; discarding it puts the offer it replaced back.
    discardable: bool = False
    #: Draft only: what moved in the project since the draft last took it over.
    boq_changed: bool = False
    tax_changed: bool = False
    #: Draft only: the taxes the project charges now, and those of its market when they differ.
    project_taxes: list[dict[str, str]] = Field(default_factory=list)
    market_taxes: list[dict[str, str]] = Field(default_factory=list)


class RefreshRequest(BaseModel):
    """What a draft takes over from the project. ``taxes='keep'`` accepts the difference instead."""

    boq: bool = False
    taxes: Literal["apply", "keep"] | None = None


class ChangePreviewRequest(BaseModel):
    """A change to price without saving it.

    The project's taxes, taxes typed on the draft, another tax mode or markup presentation, or the estimate alone.
    """

    taxes: Literal["apply"] | None = None
    tax_components: list[TaxComponentIn] | None = None
    tax_mode: Literal["standard", "reverse_charge", "exempt"] | None = None
    markup_presentation: Literal["spread", "lines", "section"] | None = None

    @field_validator("tax_components")
    @classmethod
    def _components(cls, v: list[TaxComponentIn] | None) -> list[TaxComponentIn] | None:
        check_components(v or [])
        return v


class ChangePreview(BaseModel):
    """The totals a draft shows now and the ones it would show after the change."""

    current: dict[str, Any]
    changed: dict[str, Any]


class OfferSummary(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    boq_id: uuid.UUID | None
    number: str
    revision: str
    status: Status
    customer_name: str
    currency: str
    gross: str
    valid_until: date | None
    issue_date: date


class OffersListResponse(BaseModel):
    items: list[OfferSummary]
    total: int
    offset: int = 0
    limit: int = 50


class FindingOut(BaseModel):
    rule_id: str
    severity: Literal["error", "warning", "info"]
    message: str
    element_ref: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)
    section: Literal["customer", "details", "items", "schedule", "texts", "layout"]


class ValidationOut(BaseModel):
    findings: list[FindingOut]
    errors: int
    warnings: int
    can_send: bool
    first_error: str | None = None


_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]")
_ADDRESS = TypeAdapter(EmailStr)


class EmailWording(BaseModel):
    subject: str = Field(min_length=1, max_length=200)
    message: str = Field(min_length=1, max_length=8000, description="Plain text; it is escaped in the mail.")

    @field_validator("subject")
    @classmethod
    def _one_header_line(cls, v: str) -> str:
        if _CONTROL.search(v) or not v.strip():
            raise ValueError("the subject must be one line of text")
        return v.strip()

    @field_validator("message")
    @classmethod
    def _has_text(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("the message is empty")
        return v.strip()


class OfferEmailIn(EmailWording):
    """One mail to one mailbox; there is no way to name several."""

    to: str = Field(max_length=320, description="One bare address; anything else is refused in the caller's language.")
    issue: bool = Field(default=False, description="Confirms that sending a draft issues and freezes it.")
    include_images: bool = True

    def address(self) -> str | None:
        """``to`` when it is exactly one bare mailbox."""
        if _CONTROL.search(self.to) or any(c in self.to for c in '<>,;"'):
            return None
        try:
            return str(_ADDRESS.validate_python(self.to))
        except ValueError:
            return None


class EmailPreviewOut(BaseModel):
    html: str


class DeliveryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    recipient: str
    subject: str
    #: ``unconfirmed``: the attempt never reported back, so the mail may or may not have arrived.
    status: Literal["sending", "sent", "failed", "unconfirmed"]
    reason: str
    requested_at: datetime
    finished_at: datetime | None


class OfferEmailDraft(BaseModel):
    configured: bool
    #: Why this user may not send at all, in their language; empty when they may.
    refusal: str = ""
    to: str
    subject: str
    message: str
    reply_to: str | None
    filename: str
    rtl: bool
    deliveries: list[DeliveryOut]


class OfferEmailResult(BaseModel):
    offer: OfferResponse
    delivery: DeliveryOut


class AcceptRequest(BaseModel):
    accepted_on: date | None = None
    optional_ordinals: list[str] = Field(default_factory=list)
    create_contract: bool = True


class AcceptResponse(BaseModel):
    offer: OfferResponse
    contract_id: uuid.UUID | None = None
    milestones: int = 0
    contract_blocked: str | None = None


class PreviewResponse(BaseModel):
    pdf_base64: str
    page_count: int
    filename: str


class ContextResponse(BaseModel):
    """Everything the page needs before an offer exists."""

    project_id: uuid.UUID
    boq_id: uuid.UUID
    pack: dict[str, Any]
    locale: str
    currency: str
    client_contact_id: uuid.UUID | None
    default_validity_days: int
    default_payment_days: int | None
    default_schedule: str = Field(default="", description="The project's own default payment schedule, if it has one.")
    next_number: str
    document_languages: list[str]
    offers: list[OfferSummary]
    permissions: dict[str, bool] = Field(default_factory=dict)


class ScheduleTemplateIn(BaseModel):
    """A company payment schedule: percentages of the offer, fixed amounts, or both.

    With an amount in it the last instalment takes the rest, and the schedule fits offers in its currency only.
    """

    name: str = Field(min_length=1, max_length=40)
    currency: str = Field(default="", pattern=r"^([A-Z]{3})?$", description="The currency of the fixed amounts.")
    rows: list[InstalmentIn] = Field(min_length=1, max_length=24)

    @field_validator("name")
    @classmethod
    def _trim(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("name the payment schedule")
        return v.strip()

    @model_validator(mode="after")
    def _adds_up(self) -> ScheduleTemplateIn:
        above, last = self.rows[:-1], self.rows[-1]
        if any(r.basis == "value" for r in above):
            if not self.currency:
                raise ValueError(f"the amounts of '{self.name}' need a currency")
            for row in above:
                if dec(row.value if row.basis == "value" else row.percent) <= 0:
                    raise ValueError(f"every instalment of '{self.name}' needs a percentage or an amount above zero")
                if row.basis == "value":
                    row.percent = None
                else:
                    row.value, row.basis = None, "percent"
            if sum((dec(r.percent) for r in above), dec("0")) >= 100:
                raise ValueError(f"the instalments of '{self.name}' leave nothing for the last one")
            last.percent, last.value, last.basis = None, None, "percent"
            return self
        self.currency = ""
        if any(dec(r.percent) <= 0 for r in self.rows):
            raise ValueError(f"every instalment of '{self.name}' needs a percentage above zero")
        total = sum((dec(r.percent) for r in self.rows), dec("0"))
        if total != 100:
            raise ValueError(f"the instalments of '{self.name}' add up to {total}%, not 100%")
        for row in self.rows:
            row.value, row.basis = None, "percent"
        return self


class SettingsOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    number_pattern: str
    validity_days: int | None
    payment_days: int | None
    markup_presentation: str
    schedule_templates: list[dict[str, Any]]
    default_schedule: str
    next_number: str = ""


class SettingsUpdate(BaseModel):
    number_pattern: str | None = Field(default=None, min_length=3, max_length=60)
    validity_days: int | None = Field(default=None, ge=1, le=3650)
    payment_days: int | None = Field(default=None, ge=0, le=365)
    markup_presentation: str | None = None
    schedule_templates: list[ScheduleTemplateIn] | None = None
    default_schedule: str | None = Field(default=None, max_length=40)

    @field_validator("schedule_templates")
    @classmethod
    def _unique_names(cls, v: list[ScheduleTemplateIn] | None) -> list[ScheduleTemplateIn] | None:
        names = [t.name.casefold() for t in v or []]
        if len(set(names)) != len(names):
            raise ValueError("each payment schedule needs its own name")
        return v

    @field_validator("number_pattern")
    @classmethod
    def _needs_sequence(cls, v: str | None) -> str | None:
        if v is not None and "{seq" not in v:
            raise ValueError("the pattern needs a {seq} part")
        return v

    @field_validator("markup_presentation")
    @classmethod
    def _presentation(cls, v: str | None) -> str | None:
        if v is not None and v not in MARKUP_PRESENTATIONS:
            raise ValueError("unknown markup presentation")
        return v


class ProjectScheduleIn(BaseModel):
    """The payment schedule new offers of a project start with; empty for the company's own default."""

    project_id: uuid.UUID
    name: str = Field(default="", max_length=40)


class TextBlockIn(BaseModel):
    kind: TextKind
    name: str = Field(default="", max_length=120)
    language: str = Field(default="en", max_length=10)
    body: str = Field(default="", max_length=8000)
    scope: Literal["company", "project"] = "company"
    project_id: uuid.UUID | None = None
    is_default: bool = False
    position: StandardTextKind = "conditions"

    @model_validator(mode="after")
    def _custom_has_a_title(self) -> TextBlockIn:
        if self.kind == "custom" and not self.name.strip():
            raise ValueError("a text block of your own needs a title")
        return self


class TextBlockOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    scope: str
    project_id: uuid.UUID | None
    kind: str
    name: str
    language: str
    body: str
    is_default: bool
    pack_key: str | None
    position: str = "conditions"


class TextChange(BaseModel):
    """A library text that differs from the one a draft took over."""

    kind: str
    title: str
    old_title: str
    new_title: str
    old_position: str
    new_position: str
    old_body: str
    new_body: str
    new_source: str
    digest: str


class KeptText(BaseModel):
    kind: str
    title: str


class TextChangesOut(BaseModel):
    changes: list[TextChange]
    #: Texts that differ from the library because they were edited on this offer; they are not replaced.
    kept: list[KeptText]


class TextChangesApply(BaseModel):
    """The texts to take over, each with the digest of the wording that was shown."""

    texts: dict[str, str] = Field(min_length=1, max_length=40)


class TextBlocksListResponse(BaseModel):
    items: list[TextBlockOut]
    total: int
    offset: int = 0
    limit: int = 200


class PositionRoleIn(BaseModel):
    role: str
    alternative_of: str | None = Field(default=None, max_length=50)
    by_others: bool | None = None

    @field_validator("role")
    @classmethod
    def _role(cls, v: str) -> str:
        if v not in LINE_ROLES:
            raise ValueError("unknown line role")
        return v


class NumberCheck(BaseModel):
    number: str
    taken: bool
