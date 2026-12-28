# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Solicitation ORM models.

Tables:
    oe_solicitation      - one bid invitation, with plain-UUID links to opportunity, tender and project
    oe_surety_program    - a surety's program: aggregate and single-job limits, confirmed capacity
    oe_pursuit_bond      - a bid bond registered on a solicitation, no project needed
    oe_solicitation_offer / _offer_line / _document / _award - every known proponent's offer, its priced lines,
        the source documents and the owner's award by lot
    oe_solicitation_requirement - what the invitation asks to be handed in (form, certificate, signature, ...)
    oe_solicitation_event - append-only history of decisions, approvals and checklist changes

Money columns are Numeric(18, 4) so a three-decimal currency is stored exactly. A missing amount is NULL,
never 0.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import JSON, BigInteger, Date, ForeignKey, Index, Integer, Numeric, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db_types import AwareDateTime
from app.database import GUID, Base


class Solicitation(Base):
    __tablename__ = "oe_solicitation"

    title: Mapped[str] = mapped_column(String(255), nullable=False)
    reference: Mapped[str] = mapped_column(String(120), nullable=False, default="", server_default="")
    owner_name: Mapped[str] = mapped_column(String(255), nullable=False, default="", server_default="")
    country: Mapped[str] = mapped_column(String(2), nullable=False, default="", server_default="")
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="", server_default="")
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="screening", server_default="screening")
    bid_due_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    bid_validity_until: Mapped[date | None] = mapped_column(Date, nullable=True)
    # The percentage of the bid the solicitation asks the bond to cover; NULL when it states none.
    bond_required_pct: Mapped[Decimal | None] = mapped_column(Numeric(7, 4), nullable=True)
    # Days before a bond expires at which it is reported; NULL means nobody asked to be told.
    bond_notice_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    opportunity_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True, index=True)
    tender_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True, index=True)
    project_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True, index=True)
    sources: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    # Approval to spend estimating time, and the final bid decision: two separate acts.
    assigned_to: Mapped[str | None] = mapped_column(String(36), nullable=True)
    estimating_approved_at: Mapped[date | None] = mapped_column(Date, nullable=True)
    estimating_approved_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    bid_decision: Mapped[str] = mapped_column(String(10), nullable=False, default="pending", server_default="pending")
    bid_decision_reason: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    bid_decided_at: Mapped[date | None] = mapped_column(Date, nullable=True)
    bid_decided_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    # Our own result, kept apart from the owner's offers and award; "not_submitted" records a result we saw
    # without having bid.
    our_result: Mapped[str] = mapped_column(String(20), nullable=False, default="pending", server_default="pending")
    our_result_reason: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    created_by: Mapped[str | None] = mapped_column(String(36), nullable=True)


class SuretyProgram(Base):
    __tablename__ = "oe_surety_program"
    __table_args__ = (Index("ux_surety_program_name", "surety_name", "program_name", "currency", unique=True),)

    surety_name: Mapped[str] = mapped_column(String(255), nullable=False)
    program_name: Mapped[str] = mapped_column(String(120), nullable=False, default="", server_default="")
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    aggregate_limit: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), nullable=True)
    single_job_limit: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), nullable=True)
    capacity_confirmed_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    # The guarantees credit line whose live guarantees already count as used capacity of this program.
    facility_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True)
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")


class PursuitBond(Base):
    __tablename__ = "oe_pursuit_bond"
    __table_args__ = (Index("ux_pursuit_bond_ref", "solicitation_id", "reference", unique=True),)

    solicitation_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("oe_solicitation.id", ondelete="CASCADE"), nullable=False, index=True
    )
    program_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("oe_surety_program.id", ondelete="SET NULL"), nullable=True, index=True
    )
    reference: Mapped[str] = mapped_column(String(60), nullable=False)
    issuer: Mapped[str] = mapped_column(String(255), nullable=False, default="", server_default="")
    obligee: Mapped[str] = mapped_column(String(255), nullable=False, default="", server_default="")
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    bid_amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), nullable=True)
    face_amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), nullable=True)
    # Premium or fee, a separate field from the face amount and never derived from the bond percentage.
    premium: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), nullable=True)
    premium_covers_payment_performance: Mapped[bool] = mapped_column(
        nullable=False, default=False, server_default="false"
    )
    # What the surety confirmed it reserves for this bid; NULL until confirmed.
    reserved_amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), nullable=True)
    bid_validity_until: Mapped[date | None] = mapped_column(Date, nullable=True)
    expiry_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    extensions: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    outcome: Mapped[str] = mapped_column(String(20), nullable=False, default="pending", server_default="pending")
    release_status: Mapped[str] = mapped_column(String(24), nullable=False, default="held", server_default="held")
    release_confirmed_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    last_owner_followup: Mapped[date | None] = mapped_column(Date, nullable=True)
    next_followup_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    awarded_guarantee_ids: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    created_by: Mapped[str | None] = mapped_column(String(36), nullable=True)


class SolicitationDocument(Base):
    """A document of the solicitation, or of one proponent's offer when ``offer_id`` is set."""

    __tablename__ = "oe_solicitation_document"

    solicitation_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("oe_solicitation.id", ondelete="CASCADE"), nullable=False, index=True
    )
    offer_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("oe_solicitation_offer.id", ondelete="SET NULL"), nullable=True, index=True
    )
    kind: Mapped[str] = mapped_column(String(30), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False, default="", server_default="")
    file_ref: Mapped[str] = mapped_column(String(500), nullable=False, default="", server_default="")
    published_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    #: Where the uploaded bytes are; empty for a document that is only referred to.
    storage_key: Mapped[str] = mapped_column(String(500), nullable=False, default="", server_default="")
    file_name: Mapped[str] = mapped_column(String(255), nullable=False, default="", server_default="")
    mime_type: Mapped[str] = mapped_column(String(100), nullable=False, default="", server_default="")
    file_size: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False, default="", server_default="")
    uploaded_by: Mapped[str | None] = mapped_column(String(36), nullable=True)


class SolicitationOffer(Base):
    """One proponent's offer. A NULL amount is unknown or not published, never zero."""

    __tablename__ = "oe_solicitation_offer"

    solicitation_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("oe_solicitation.id", ondelete="CASCADE"), nullable=False, index=True
    )
    parent_offer_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("oe_solicitation_offer.id", ondelete="SET NULL"), nullable=True
    )
    proponent_name: Mapped[str] = mapped_column(String(255), nullable=False)
    is_ours: Mapped[bool] = mapped_column(nullable=False, default=False, server_default="false")
    revision_label: Mapped[str] = mapped_column(String(60), nullable=False, default="", server_default="")
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="", server_default="")
    amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), nullable=True)
    amount_status: Mapped[str] = mapped_column(String(20), nullable=False, default="unknown", server_default="unknown")
    published_rank: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="submitted", server_default="submitted")
    responsiveness: Mapped[str] = mapped_column(String(20), nullable=False, default="unknown", server_default="unknown")
    status_reason: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    source_record_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True)
    source_page: Mapped[int | None] = mapped_column(Integer, nullable=True)
    verification: Mapped[str] = mapped_column(
        String(20), nullable=False, default="unverified", server_default="unverified"
    )
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")


class SolicitationOfferLine(Base):
    """One priced line of an offer: a submitted price or an awarded one, never merged."""

    __tablename__ = "oe_solicitation_offer_line"

    offer_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("oe_solicitation_offer.id", ondelete="CASCADE"), nullable=False, index=True
    )
    line_no: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    lot_code: Mapped[str] = mapped_column(String(60), nullable=False, default="", server_default="")
    item_code: Mapped[str] = mapped_column(String(60), nullable=False, default="", server_default="")
    description: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    unit: Mapped[str] = mapped_column(String(20), nullable=False, default="", server_default="")
    quantity: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), nullable=True)
    unit_price: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), nullable=True)
    amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), nullable=True)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="", server_default="")
    price_kind: Mapped[str] = mapped_column(String(12), nullable=False, default="submitted", server_default="submitted")
    source_record_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True)
    source_page: Mapped[int | None] = mapped_column(Integer, nullable=True)
    verification: Mapped[str] = mapped_column(
        String(20), nullable=False, default="unverified", server_default="unverified"
    )


class SolicitationAward(Base):
    """The owner's award of one lot or package (``lot_code`` empty = the whole solicitation)."""

    __tablename__ = "oe_solicitation_award"
    __table_args__ = (Index("ux_solicitation_award_lot", "solicitation_id", "lot_code", unique=True),)

    solicitation_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("oe_solicitation.id", ondelete="CASCADE"), nullable=False, index=True
    )
    lot_code: Mapped[str] = mapped_column(String(60), nullable=False, default="", server_default="")
    offer_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("oe_solicitation_offer.id", ondelete="SET NULL"), nullable=True
    )
    awardee_name: Mapped[str] = mapped_column(String(255), nullable=False, default="", server_default="")
    amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), nullable=True)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="", server_default="")
    awarded_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")


class SolicitationRequirement(Base):
    """One thing the invitation asks to be handed in with the bid."""

    __tablename__ = "oe_solicitation_requirement"

    solicitation_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("oe_solicitation.id", ondelete="CASCADE"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False, default="other", server_default="other")
    mandatory: Mapped[bool] = mapped_column(nullable=False, default=True, server_default="true")
    due_at: Mapped[datetime | None] = mapped_column(AwareDateTime(), nullable=True)
    # The zone the deadline was given in: the stored instant alone does not say which calendar day was meant.
    due_timezone: Mapped[str] = mapped_column(String(64), nullable=False, default="UTC", server_default="UTC")
    responsible: Mapped[str] = mapped_column(String(255), nullable=False, default="", server_default="")
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="open", server_default="open")
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    file_ref: Mapped[str] = mapped_column(String(500), nullable=False, default="", server_default="")
    prepared_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    checked_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(36), nullable=True)


class SolicitationEvent(Base):
    """One line of the history. Rows are only ever added; no route or service method changes one."""

    __tablename__ = "oe_solicitation_event"
    __table_args__ = (Index("ix_solicitation_event_sol_created", "solicitation_id", "created_at"),)

    solicitation_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("oe_solicitation.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(30), nullable=False)
    # What the event is about: the checklist item, or the estimate revision number.
    subject: Mapped[str] = mapped_column(String(255), nullable=False, default="", server_default="")
    from_value: Mapped[str] = mapped_column(String(255), nullable=False, default="", server_default="")
    to_value: Mapped[str] = mapped_column(String(255), nullable=False, default="", server_default="")
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    user_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    user_name: Mapped[str] = mapped_column(String(255), nullable=False, default="", server_default="")
    # A decision taken before the history existed: only its day is known, and maybe not even that.
    before_history: Mapped[bool] = mapped_column(nullable=False, default=False, server_default="false")
    decided_on: Mapped[date | None] = mapped_column(Date, nullable=True)


class SolicitationEstimate(Base):
    """One revision of the pre-bid estimate of a solicitation; earlier revisions are kept."""

    __tablename__ = "oe_solicitation_estimate"
    __table_args__ = (Index("ux_solicitation_estimate_rev", "solicitation_id", "revision_no", unique=True),)

    solicitation_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("oe_solicitation.id", ondelete="CASCADE"), nullable=False, index=True
    )
    revision_no: Mapped[int] = mapped_column(Integer, nullable=False)
    method: Mapped[str] = mapped_column(String(12), nullable=False, default="hybrid", server_default="hybrid")
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="draft", server_default="draft")
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="", server_default="")
    assumptions: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    approved_at: Mapped[date | None] = mapped_column(Date, nullable=True)
    approved_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    # Set once the estimate has been carried into an execution project.
    promoted_boq_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(36), nullable=True)


class SolicitationEstimateLine(Base):
    """One estimate line: top-down allowance, bottom-up resource line, or anything between."""

    __tablename__ = "oe_solicitation_estimate_line"
    __table_args__ = (Index("ux_solicitation_estimate_line_bond", "estimate_id", "source_bond_id", unique=True),)

    estimate_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("oe_solicitation_estimate.id", ondelete="CASCADE"), nullable=False, index=True
    )
    line_no: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    kind: Mapped[str] = mapped_column(String(14), nullable=False, default="other", server_default="other")
    description: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    unit: Mapped[str] = mapped_column(String(20), nullable=False, default="", server_default="")
    quantity: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), nullable=True)
    unit_cost: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), nullable=True)
    # A lump-sum or allowance line states the amount; a quantity line derives it.
    amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), nullable=True)
    assumptions: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    attachments: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    wbs_code: Mapped[str] = mapped_column(String(60), nullable=False, default="", server_default="")
    schedule_ref: Mapped[str] = mapped_column(String(120), nullable=False, default="", server_default="")
    baseline_ref: Mapped[str] = mapped_column(String(120), nullable=False, default="", server_default="")
    # The bid bond whose premium this line prices, at most once in an estimate.
    source_bond_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True)
