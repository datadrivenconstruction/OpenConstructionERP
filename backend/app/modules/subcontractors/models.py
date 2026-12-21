# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠Subcontractor ORM models.

Tables:
    oe_subcontractors_subcontractor              - legal entity
    oe_subcontractors_subcontractor_contact      - point of contact (FK subcontractor)
    oe_subcontractors_prequalification           - onboarding application
    oe_subcontractors_certificate                - insurance / license / iso / etc.
    oe_subcontractors_agreement                  - master contract per project
    oe_subcontractors_work_package               - scope of work under an agreement
    oe_subcontractors_change                     - change to an agreement, linked to the owner change
    oe_subcontractors_payment_application        - periodic payment claim
    oe_subcontractors_payment_application_line   - line under a payment application
    oe_subcontractors_retention_ledger           - retention accrual / release entries
    oe_subcontractors_rating                     - monthly rating rollup
    oe_subcontractors_lien_waiver                - uploaded lien waiver / W-9 form
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.database import GUID, Base


class Subcontractor(Base):
    """Legal subcontractor entity (may be linked to a Contact row)."""

    __tablename__ = "oe_subcontractors_subcontractor"

    # FK declared in alembic migration only; ORM-level FK omitted to avoid
    # metadata-level cross-module coupling in test fixtures.
    contact_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(),
        nullable=True,
        index=True,
    )
    legal_name: Mapped[str] = mapped_column(String(255), nullable=False)
    trade_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # ``natural_person`` (a sole trader) or ``legal_entity``. The rating below
    # is personal data when the firm is one person, so the form is recorded,
    # not guessed. NULL means not stated yet.
    party_kind: Mapped[str | None] = mapped_column(String(20), nullable=True)
    tax_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    trade_categories: Mapped[list] = mapped_column(  # type: ignore[assignment]
        JSON,
        nullable=False,
        default=list,
        server_default="[]",
    )
    prequalification_status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="pending",
        index=True,
    )
    rating_score: Mapped[Decimal] = mapped_column(
        Numeric(5, 2),
        nullable=False,
        default=Decimal("0"),
        server_default="0",
    )
    country: Mapped[str | None] = mapped_column(String(2), nullable=True)
    address: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # type: ignore[assignment]
    website: Mapped[str | None] = mapped_column(String(500), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    # ── Wave 4 / T12: construction management platform style prequal + insurance tracking ──
    # All nullable so legacy rows (created before v3093) still load.
    prequal_score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    insurance_expiry_date: Mapped[date | None] = mapped_column(
        Date,
        nullable=True,
        index=True,
    )
    insurance_doc_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(),
        nullable=True,
    )
    prequal_questionnaire: Mapped[dict | None] = mapped_column(  # type: ignore[assignment]
        JSON,
        nullable=True,
    )
    prequal_completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    blocked_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_blocked: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default="0",
    )
    created_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    metadata_: Mapped[dict] = mapped_column(  # type: ignore[assignment]
        "metadata",
        JSON,
        nullable=False,
        default=dict,
        server_default="{}",
    )

    def __repr__(self) -> str:
        return f"<Subcontractor {self.legal_name} ({self.prequalification_status})>"


class SubcontractorContact(Base):
    """Point of contact for a subcontractor."""

    __tablename__ = "oe_subcontractors_subcontractor_contact"

    subcontractor_id: Mapped[uuid.UUID] = mapped_column(
        GUID(),
        ForeignKey("oe_subcontractors_subcontractor.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    # FK to oe_contacts_contact lives in the migration only (ON DELETE SET NULL),
    # like Subcontractor.contact_id, to keep metadata free of cross-module coupling.
    contact_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(),
        nullable=True,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str | None] = mapped_column(String(120), nullable=True)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(64), nullable=True)
    primary: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    def __repr__(self) -> str:
        return f"<SubcontractorContact {self.name} ({self.role or '-'})>"


class PrequalificationApplication(Base):
    """Subcontractor prequalification application."""

    __tablename__ = "oe_subcontractors_prequalification"

    subcontractor_id: Mapped[uuid.UUID] = mapped_column(
        GUID(),
        ForeignKey("oe_subcontractors_subcontractor.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="draft",
        index=True,
    )
    answers: Mapped[dict] = mapped_column(  # type: ignore[assignment]
        JSON,
        nullable=False,
        default=dict,
        server_default="{}",
    )
    reviewer_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    decision_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decision_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(36), nullable=True)

    def __repr__(self) -> str:
        return f"<PrequalificationApplication sub={self.subcontractor_id} ({self.status})>"


class Certificate(Base):
    """A certificate held by a subcontractor (insurance / license / iso / safety / bond)."""

    __tablename__ = "oe_subcontractors_certificate"

    subcontractor_id: Mapped[uuid.UUID] = mapped_column(
        GUID(),
        ForeignKey("oe_subcontractors_subcontractor.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    cert_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    issued_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    issue_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    valid_until: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    document_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="valid",
        index=True,
    )
    revoked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    # A mandatory certificate that has lapsed blocks payment until renewed or overridden.
    is_mandatory: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    policy_number: Mapped[str | None] = mapped_column(String(120), nullable=True)
    coverage_amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)
    coverage_currency: Mapped[str | None] = mapped_column(String(3), nullable=True)
    metadata_: Mapped[dict] = mapped_column(  # type: ignore[assignment]
        "metadata",
        JSON,
        nullable=False,
        default=dict,
        server_default="{}",
    )

    def __repr__(self) -> str:
        return f"<Certificate {self.cert_type} valid_until={self.valid_until} ({self.status})>"


class SubcontractAgreement(Base):
    """Master contract between GC and subcontractor on a project."""

    __tablename__ = "oe_subcontractors_agreement"

    subcontractor_id: Mapped[uuid.UUID] = mapped_column(
        GUID(),
        ForeignKey("oe_subcontractors_subcontractor.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        GUID(),
        ForeignKey("oe_projects_project.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    total_value: Mapped[Decimal] = mapped_column(
        Numeric(18, 2),
        nullable=False,
        default=Decimal("0"),
        server_default="0",
    )
    currency: Mapped[str] = mapped_column(String(3), nullable=False, server_default="")
    start_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    retention_percent: Mapped[Decimal] = mapped_column(
        Numeric(5, 2),
        nullable=False,
        default=Decimal("5.0"),
        server_default="5.0",
    )
    retention_release_event: Mapped[str | None] = mapped_column(String(120), nullable=True)
    # When set, every payment application under this agreement must carry a
    # signed lien waiver (conditional/unconditional/partial/final) covering the
    # payment amount before finance approval or mark-paid is allowed. Opt-in so
    # existing agreements keep their current behaviour.
    requires_lien_waiver: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default="0",
    )
    # The GC's prime contract (``oe_contracts_contract``) this subcontract sits
    # under, which is the contract whose progress claims the subcontractor's
    # pay applications roll up into. Plain GUID with no ORM foreign key, per
    # the cross-module convention: contracts does not know subcontractors
    # exists. NULL means "not stated": the rollup then takes the single active
    # client contract on the project, and reports the agreement as ambiguous
    # when there is more than one rather than guessing between them.
    prime_contract_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True)
    # The same subcontract written in the contracts module (a contract with
    # ``counterparty_type="subcontractor"``), when there is one. Both records
    # describe one spend, so only one of them may commit the budget: when this
    # is set the agreement carries the commitment and the contract does not.
    # Plain GUID with no ORM foreign key, like ``prime_contract_id``.
    contract_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True, index=True)
    # The cost-control budget line (cost code x cost type) this subcontract
    # commits against. A live agreement without a contract twin commits its
    # value there; with a twin the contract's lines carry the commitment. Plain
    # GUID, no FK, per the cross-module convention.
    budget_line_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True, index=True)
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="draft",
        index=True,
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    metadata_: Mapped[dict] = mapped_column(  # type: ignore[assignment]
        "metadata",
        JSON,
        nullable=False,
        default=dict,
        server_default="{}",
    )

    def __repr__(self) -> str:
        return f"<SubcontractAgreement {self.title!r} ({self.status})>"


class WorkPackage(Base):
    """Scope of work under a subcontract agreement."""

    __tablename__ = "oe_subcontractors_work_package"

    agreement_id: Mapped[uuid.UUID] = mapped_column(
        GUID(),
        ForeignKey("oe_subcontractors_agreement.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(500), nullable=False)
    scope: Mapped[str | None] = mapped_column(Text, nullable=True)
    planned_value: Mapped[Decimal] = mapped_column(
        Numeric(18, 2),
        nullable=False,
        default=Decimal("0"),
        server_default="0",
    )
    completion_percent: Mapped[Decimal] = mapped_column(
        Numeric(5, 2),
        nullable=False,
        default=Decimal("0"),
        server_default="0",
    )
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="planned",
        index=True,
    )
    # The GC schedule-of-values line (``oe_contracts_contract_line``) this
    # scope bills under by default. Every pay-application line against the
    # package inherits it unless the line names its own. Plain GUID, no ORM
    # foreign key: the SOV belongs to the contracts module.
    contract_line_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True, index=True)

    def __repr__(self) -> str:
        return f"<WorkPackage {self.name!r} ({self.status})>"


class SubcontractChange(Base):
    """A change to a subcontract agreement, usually passed down from an owner change.

    ``owner_change_type``/``owner_change_id`` name the owner-side record
    (``variation_order`` in variations, ``change_order`` in changeorders) as a
    plain GUID with no FK. Approval adds ``amount`` to the agreement value
    once (``applied_amount`` records what was added) and the commitment
    follows through the finance budget sync.

    Pass-through economics: ``owner_amount`` is the owner-granted value this
    change mirrors, ``markup_pct`` the GC fee kept on a back-to-back pass-through,
    ``time_impact_days`` the signed schedule effect and ``owner_time_days`` the
    days the owner granted.
    """

    __tablename__ = "oe_subcontractors_change"
    __table_args__ = (UniqueConstraint("agreement_id", "code", name="uq_oe_subcontractors_change_code"),)

    agreement_id: Mapped[uuid.UUID] = mapped_column(
        GUID(),
        ForeignKey("oe_subcontractors_agreement.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        GUID(),
        ForeignKey("oe_projects_project.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    code: Mapped[str] = mapped_column(String(50), nullable=False)
    title: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    description: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    # Signed: an omission passed down to the subcontractor is negative.
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False, default=Decimal("0"), server_default="0")
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="", server_default="")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="draft", server_default="draft", index=True)
    # Back-to-back: the subcontractor gets exactly what the owner granted, so the
    # change must name the owner change it mirrors.
    back_to_back: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="1")
    owner_change_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    owner_change_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True, index=True)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decided_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    decision_note: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    # What approval added to the agreement value; NULL until approved, so a
    # replayed approval never adds it twice.
    applied_amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)
    owner_amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)
    markup_pct: Mapped[Decimal] = mapped_column(Numeric(7, 3), nullable=False, default=Decimal("0"), server_default="0")
    time_impact_days: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    owner_time_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    metadata_: Mapped[dict] = mapped_column(  # type: ignore[assignment]
        "metadata",
        JSON,
        nullable=False,
        default=dict,
        server_default="{}",
    )

    def __repr__(self) -> str:
        return f"<SubcontractChange {self.code} {self.amount} ({self.status})>"


class PaymentApplication(Base):
    """Periodic payment application against an agreement."""

    __tablename__ = "oe_subcontractors_payment_application"

    agreement_id: Mapped[uuid.UUID] = mapped_column(
        GUID(),
        ForeignKey("oe_subcontractors_agreement.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    application_number: Mapped[str] = mapped_column(String(40), nullable=False)
    period_start: Mapped[date | None] = mapped_column(Date, nullable=True)
    period_end: Mapped[date | None] = mapped_column(Date, nullable=True)
    gross_amount: Mapped[Decimal] = mapped_column(
        Numeric(18, 2),
        nullable=False,
        default=Decimal("0"),
        server_default="0",
    )
    retention_amount: Mapped[Decimal] = mapped_column(
        Numeric(18, 2),
        nullable=False,
        default=Decimal("0"),
        server_default="0",
    )
    net_amount: Mapped[Decimal] = mapped_column(
        Numeric(18, 2),
        nullable=False,
        default=Decimal("0"),
        server_default="0",
    )
    currency: Mapped[str] = mapped_column(String(3), nullable=False, server_default="")
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="submitted",
        index=True,
    )
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    foreman_approved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    foreman_approved_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    finance_approved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    finance_approved_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    # What finance approved to pay, set once at finance approval and empty
    # before it. The gross, retention and net above stay as the sub claimed
    # them, and the lien waiver gate reads that net; these three are the
    # payable side: the claimed gross less what was not approved on the lines,
    # retention at the agreement's rate on that, and the net paid. They equal
    # the claimed figures unless finance lowered a line.
    approved_gross_amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)
    approved_retention_amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)
    approved_net_amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rejection_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    # The GC progress claim (``oe_contracts_progress_claim``) this pay
    # application was included in. Set only by a person including it from the
    # claim's rollup, never inferred, so "which sub bills make up this month's
    # GC bill" has one stored answer. A pay application sits in at most one
    # claim; the service refuses a second inclusion with 409.
    progress_claim_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True, index=True)
    created_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    metadata_: Mapped[dict] = mapped_column(  # type: ignore[assignment]
        "metadata",
        JSON,
        nullable=False,
        default=dict,
        server_default="{}",
    )

    def __repr__(self) -> str:
        return f"<PaymentApplication {self.application_number} ({self.status})>"


class PaymentApplicationLine(Base):
    """Line item under a payment application, mapped to a work package."""

    __tablename__ = "oe_subcontractors_payment_application_line"

    payment_application_id: Mapped[uuid.UUID] = mapped_column(
        GUID(),
        ForeignKey("oe_subcontractors_payment_application.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    work_package_id: Mapped[uuid.UUID] = mapped_column(
        GUID(),
        ForeignKey("oe_subcontractors_work_package.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    claimed_amount: Mapped[Decimal] = mapped_column(
        Numeric(18, 2),
        nullable=False,
        default=Decimal("0"),
        server_default="0",
    )
    certified_amount: Mapped[Decimal] = mapped_column(
        Numeric(18, 2),
        nullable=False,
        default=Decimal("0"),
        server_default="0",
    )
    approved_amount: Mapped[Decimal] = mapped_column(
        Numeric(18, 2),
        nullable=False,
        default=Decimal("0"),
        server_default="0",
    )
    # Three-stage QS quantities
    claimed_qty: Mapped[Decimal] = mapped_column(
        Numeric(18, 4),
        nullable=False,
        default=Decimal("0"),
        server_default="0",
    )
    assessed_qty: Mapped[Decimal] = mapped_column(
        Numeric(18, 4),
        nullable=False,
        default=Decimal("0"),
        server_default="0",
    )
    certified_qty: Mapped[Decimal] = mapped_column(
        Numeric(18, 4),
        nullable=False,
        default=Decimal("0"),
        server_default="0",
    )
    # Per-line override of the work package's GC schedule-of-values line, for
    # the line that bills scope the package default does not describe. The
    # rollup resolves a line as: this value, else the package's, else unmapped.
    contract_line_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True, index=True)

    def __repr__(self) -> str:
        return f"<PaymentApplicationLine wp={self.work_package_id} approved={self.approved_amount}>"


class RetentionLedger(Base):
    """Retention accrual / release ledger entry."""

    __tablename__ = "oe_subcontractors_retention_ledger"

    agreement_id: Mapped[uuid.UUID] = mapped_column(
        GUID(),
        ForeignKey("oe_subcontractors_agreement.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    payment_application_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(),
        ForeignKey("oe_subcontractors_payment_application.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    accrued_amount: Mapped[Decimal] = mapped_column(
        Numeric(18, 2),
        nullable=False,
        default=Decimal("0"),
        server_default="0",
    )
    released_amount: Mapped[Decimal] = mapped_column(
        Numeric(18, 2),
        nullable=False,
        default=Decimal("0"),
        server_default="0",
    )
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    release_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    def __repr__(self) -> str:
        return (
            f"<RetentionLedger agreement={self.agreement_id} "
            f"accrued={self.accrued_amount} released={self.released_amount}>"
        )


class SubcontractorRating(Base):
    """Monthly rating rollup for a subcontractor.

    There is at most one row per ``(subcontractor_id, period)`` - the
    unique constraint below is the database backstop that makes the
    monthly-rollup compute idempotent: a double-compute of the same month
    (e.g. a cron re-run or a manual trigger landing twice) can never
    insert a duplicate rating row. The service still upserts via a
    read-then-write on ``get_for_period``; this constraint catches the
    race where two computes flush concurrently (TOP-30 #20, TC-10).
    """

    __tablename__ = "oe_subcontractors_rating"

    __table_args__ = (
        UniqueConstraint(
            "subcontractor_id",
            "period",
            name="uq_subcontractors_rating_period",
        ),
    )

    subcontractor_id: Mapped[uuid.UUID] = mapped_column(
        GUID(),
        ForeignKey("oe_subcontractors_subcontractor.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    period: Mapped[str] = mapped_column(String(7), nullable=False)  # "YYYY-MM"
    quality_score: Mapped[Decimal] = mapped_column(
        Numeric(5, 2),
        nullable=False,
        default=Decimal("0"),
        server_default="0",
    )
    hse_score: Mapped[Decimal] = mapped_column(
        Numeric(5, 2),
        nullable=False,
        default=Decimal("0"),
        server_default="0",
    )
    schedule_score: Mapped[Decimal] = mapped_column(
        Numeric(5, 2),
        nullable=False,
        default=Decimal("0"),
        server_default="0",
    )
    cost_score: Mapped[Decimal] = mapped_column(
        Numeric(5, 2),
        nullable=False,
        default=Decimal("0"),
        server_default="0",
    )
    overall_score: Mapped[Decimal] = mapped_column(
        Numeric(5, 2),
        nullable=False,
        default=Decimal("0"),
        server_default="0",
    )
    basis: Mapped[dict] = mapped_column(  # type: ignore[assignment]
        JSON,
        nullable=False,
        default=dict,
        server_default="{}",
    )

    def __repr__(self) -> str:
        return f"<SubcontractorRating sub={self.subcontractor_id} period={self.period} overall={self.overall_score}>"


class LienWaiver(Base):
    """A lien-waiver / W-9 / W-8 form filed against a payment application.

    Per US lien-law practice, every payment to a subcontractor must be
    accompanied by a signed lien waiver (conditional / unconditional,
    partial / final). We persist the uploaded PDF/PNG/JPEG/TIFF with a
    magic-byte gate at upload time and link it back to both the
    subcontractor and the specific payment application it covers.

    ``payment_application_id`` is nullable so a stand-alone W-9 / W-8
    upload (no payment-app linkage) can be filed against the
    subcontractor as a whole, with ``waiver_type='w9'`` or ``'w8'``.
    """

    __tablename__ = "oe_subcontractors_lien_waiver"

    subcontractor_id: Mapped[uuid.UUID] = mapped_column(
        GUID(),
        ForeignKey("oe_subcontractors_subcontractor.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    payment_application_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(),
        ForeignKey(
            "oe_subcontractors_payment_application.id",
            ondelete="SET NULL",
        ),
        nullable=True,
        index=True,
    )
    # The payable raised from the pay application, so the invoice shows the waivers behind it.
    invoice_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True, index=True)
    # Conditional / unconditional, partial / final, w9 (US), w8 (intl).
    waiver_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    # Document path under uploads/ - populated by the magic-byte-gated
    # upload endpoint, NEVER by the create-from-URL path (which would
    # let a caller smuggle a remote URL into the storage column).
    document_url: Mapped[str] = mapped_column(String(1000), nullable=False)
    # IANA mime-type derived from the detected signature, not the
    # attacker-controlled Content-Type header.
    mime_type: Mapped[str | None] = mapped_column(String(120), nullable=True)
    file_size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    signed_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    # The last day of work the waiver releases lien rights for. A waiver is
    # "through" a date, and that date is what a lender checks against the pay
    # period; the signing date says only when the paper was signed, which is
    # usually later. NULL on every waiver filed before the column existed.
    through_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    # Amount the waiver covers - informational; the actual money flows
    # through the payment_application row. Stored as Numeric(18,2)
    # like every other money column in the module.
    amount: Mapped[Decimal] = mapped_column(
        Numeric(18, 2),
        nullable=False,
        default=Decimal("0"),
        server_default="0",
    )
    currency: Mapped[str] = mapped_column(String(3), nullable=False, server_default="")
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    uploaded_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    metadata_: Mapped[dict] = mapped_column(  # type: ignore[assignment]
        "metadata",
        JSON,
        nullable=False,
        default=dict,
        server_default="{}",
    )

    def __repr__(self) -> str:
        return f"<LienWaiver sub={self.subcontractor_id} type={self.waiver_type} amount={self.amount}>"


class SubcontractDocument(Base):
    """A file attached to a subcontract agreement under a document role.

    The role says what the paper is (terms and conditions, safety agreement,
    safety plan, insurance, method statement, or ``other``), which is what the
    required-documents rule reads. The file goes in through the same
    magic-byte-gated upload as a lien waiver; ``document_url`` is only ever
    written by that endpoint, never taken from a request body.
    """

    __tablename__ = "oe_subcontractors_agreement_document"

    agreement_id: Mapped[uuid.UUID] = mapped_column(
        GUID(),
        ForeignKey("oe_subcontractors_agreement.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    # A short slug. The listed roles are the platform's own; ``other`` or any
    # other slug is a free role a tenant may name in its required list.
    doc_role: Mapped[str] = mapped_column(
        String(40), nullable=False, default="other", server_default="other", index=True
    )
    title: Mapped[str] = mapped_column(String(500), nullable=False, default="", server_default="")
    filename: Mapped[str] = mapped_column(String(500), nullable=False, default="", server_default="")
    document_url: Mapped[str] = mapped_column(String(1000), nullable=False)
    mime_type: Mapped[str | None] = mapped_column(String(120), nullable=True)
    file_size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # When the paper was signed by both sides; empty for an unsigned draft.
    signed_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    # The last day the paper is valid; empty for one that does not expire.
    valid_until: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    uploaded_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    metadata_: Mapped[dict] = mapped_column(  # type: ignore[assignment]
        "metadata",
        JSON,
        nullable=False,
        default=dict,
        server_default="{}",
    )

    def __repr__(self) -> str:
        return f"<SubcontractDocument agreement={self.agreement_id} role={self.doc_role}>"


class SubcontractDocumentPolicy(Base):
    """Which documents every subcontract needs on file, and whether a gap blocks.

    One row for the installation (``scope`` is always ``installation``: the
    platform has no tenant entity, the owner of the install is the tenant). No
    row means the built-in default list applies, in warn mode.
    """

    __tablename__ = "oe_subcontractors_document_policy"
    __table_args__ = (UniqueConstraint("scope", name="uq_oe_subcontractors_document_policy_scope"),)

    scope: Mapped[str] = mapped_column(
        String(20), nullable=False, default="installation", server_default="installation"
    )
    # ``[{"role": str, "signed": bool}]``.
    required: Mapped[list] = mapped_column(  # type: ignore[assignment]
        JSON,
        nullable=False,
        default=list,
        server_default="[]",
    )
    # ``warn`` reports a gap; ``block`` refuses activation and approval.
    enforcement: Mapped[str] = mapped_column(String(10), nullable=False, default="warn", server_default="warn")
    updated_by: Mapped[str | None] = mapped_column(String(36), nullable=True)

    def __repr__(self) -> str:
        return f"<SubcontractDocumentPolicy {self.enforcement} required={len(self.required or [])}>"


# OCR auto-extraction hook stub: deferred per Module 4 backend scope.
# When implemented, parse certificate PDFs and populate Certificate fields.
async def ocr_extract_certificate_hook(  # pragma: no cover - stub
    document_url: str,
    cert_type: str,
) -> dict:
    """Stub for OCR-based certificate field auto-extraction.

    Args:
        document_url: URL or path to the uploaded certificate.
        cert_type: Type of certificate (insurance/license/iso/safety/bond).

    Returns:
        Empty dict - real implementation populates issuer / dates / numbers.
    """
    return {}


class PaymentComplianceOverride(Base):
    """A manager's recorded decision to pay despite lapsed mandatory insurance.

    Append-only audit row: who overrode, why, and which lapsed certificates the
    decision covered. A certificate that lapses after the override is not covered.
    """

    __tablename__ = "oe_subcontractors_payment_compliance_override"

    payment_application_id: Mapped[uuid.UUID] = mapped_column(
        GUID(),
        ForeignKey("oe_subcontractors_payment_application.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    subcontractor_id: Mapped[uuid.UUID] = mapped_column(GUID(), nullable=False, index=True)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    covered_reasons: Mapped[list] = mapped_column(  # type: ignore[assignment]
        JSON,
        nullable=False,
        default=list,
        server_default="[]",
    )
    overridden_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    overridden_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    def __repr__(self) -> str:
        return f"<PaymentComplianceOverride pay_app={self.payment_application_id}>"


from app.modules.subcontractors.terms_models import (  # noqa: E402,F401
    FirmLocation,
    LevyCatalogueItem,
    SubcontractLevy,
    SubcontractorFavourite,
    SubcontractTerms,
)
