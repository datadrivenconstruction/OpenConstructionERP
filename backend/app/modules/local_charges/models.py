# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Local charges ORM models.

Tables:
    oe_local_charges_rule         - one version of one charge in one place. Company-wide reference
                                    data. Its content never changes after it is stored: a change is
                                    a new row in the same ``chain_id``.
    oe_local_charges_calculation  - a calculation saved in a project, with the charge lines, the
                                    rule versions and the figures as they were on that day.
"""

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import JSON, Boolean, Date, DateTime, ForeignKey, Integer, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.database import GUID, Base

_MONEY = Numeric(18, 4)


class LocalChargeRule(Base):
    """A charge set by a country, a region or a municipality, with its source and review."""

    __tablename__ = "oe_local_charges_rule"
    __table_args__ = (UniqueConstraint("chain_id", "version", name="uq_oe_local_charges_rule_chain_version"),)

    # The id of the first version; every later version of the same charge carries it.
    chain_id: Mapped[uuid.UUID] = mapped_column(GUID(), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    supersedes_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("oe_local_charges_rule.id", ondelete="SET NULL"), nullable=True, index=True
    )
    country: Mapped[str] = mapped_column(String(2), nullable=False, index=True)
    region: Mapped[str] = mapped_column(String(120), nullable=False, default="", server_default="")
    municipality: Mapped[str] = mapped_column(String(160), nullable=False, default="", server_default="")
    charge_code: Mapped[str] = mapped_column(String(80), nullable=False)
    charge_name: Mapped[str] = mapped_column(String(200), nullable=False)
    base: Mapped[str] = mapped_column(String(40), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    # Empty while nobody has read from the source how the brackets apply; such a rule gives no amount.
    method: Mapped[str | None] = mapped_column(String(20), nullable=True)
    rate_pct: Mapped[Decimal | None] = mapped_column(Numeric(12, 6), nullable=True)
    fixed_amount: Mapped[Decimal | None] = mapped_column(_MONEY, nullable=True)
    # [{"up_to": "15000000" | null, "rate_pct": "5" | null}], decimals as strings.
    brackets: Mapped[list] = mapped_column(JSON, nullable=False, default=list, server_default="[]")
    exempt_amount: Mapped[Decimal | None] = mapped_column(_MONEY, nullable=True)
    minimum: Mapped[Decimal | None] = mapped_column(_MONEY, nullable=True)
    maximum: Mapped[Decimal | None] = mapped_column(_MONEY, nullable=True)
    exemptions: Mapped[list] = mapped_column(JSON, nullable=False, default=list, server_default="[]")
    valid_from: Mapped[date] = mapped_column(Date, nullable=False)
    valid_until: Mapped[date | None] = mapped_column(Date, nullable=True)
    source_title: Mapped[str] = mapped_column(String(500), nullable=False, default="", server_default="")
    source_article: Mapped[str] = mapped_column(String(200), nullable=False, default="", server_default="")
    source_url: Mapped[str] = mapped_column(String(1000), nullable=False, default="", server_default="")
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    entered_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    reviewed_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    withdrawn_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    withdrawn_reason: Mapped[str | None] = mapped_column(Text, nullable=True)


class LocalChargeCalculation(Base):
    """A saved result. ``charges`` holds the rule ids, versions and steps it was made with."""

    __tablename__ = "oe_local_charges_calculation"

    project_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("oe_projects_project.id", ondelete="CASCADE"), nullable=False, index=True
    )
    country: Mapped[str] = mapped_column(String(2), nullable=False)
    region: Mapped[str] = mapped_column(String(120), nullable=False, default="", server_default="")
    municipality: Mapped[str] = mapped_column(String(160), nullable=False, default="", server_default="")
    on_date: Mapped[date] = mapped_column(Date, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    bases: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict, server_default="{}")
    exemptions: Mapped[list] = mapped_column(JSON, nullable=False, default=list, server_default="[]")
    charges: Mapped[list] = mapped_column(JSON, nullable=False, default=list, server_default="[]")
    total: Mapped[Decimal] = mapped_column(_MONEY, nullable=False)
    provisional_total: Mapped[Decimal] = mapped_column(_MONEY, nullable=False)
    complete: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    created_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
