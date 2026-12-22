# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Solicitation ORM models.

Tables:
    oe_solicitation      - one bid invitation, with plain-UUID links to opportunity, tender and project
    oe_surety_program    - a surety's program: aggregate and single-job limits, confirmed capacity
    oe_pursuit_bond      - a bid bond registered on a solicitation, no project needed

Money columns are Numeric(18, 4) so a three-decimal currency is stored exactly. A missing amount is NULL,
never 0.
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

from sqlalchemy import JSON, Date, ForeignKey, Index, Integer, Numeric, String, Text
from sqlalchemy.orm import Mapped, mapped_column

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
    opportunity_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True, index=True)
    tender_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True, index=True)
    project_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True, index=True)
    sources: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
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
