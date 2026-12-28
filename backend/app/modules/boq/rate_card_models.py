# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Company rate cards for tiered charges, such as a surety's bond rates.

Table:
    oe_boq_rate_card - one version of a card: its tiers, where they come from
        and the days they are valid
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import JSON, Date, DateTime, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.database import GUID, Base

CARD_DRAFT = "draft"
CARD_REVIEWED = "reviewed"
CARD_WITHDRAWN = "withdrawn"
CARD_STATUSES: tuple[str, ...] = (CARD_DRAFT, CARD_REVIEWED, CARD_WITHDRAWN)


class BOQRateCard(Base):
    """One version of a rate card. All versions of a card share ``family_id``.

    A reviewed version is never edited, because bills were priced from it; a
    change of rates is a new version with its own validity. The platform ships
    no cards: every rate here was entered by the company that uses it.
    """

    __tablename__ = "oe_boq_rate_card"
    __table_args__ = (UniqueConstraint("family_id", "version", name="uq_boq_rate_card_version"),)

    family_id: Mapped[uuid.UUID] = mapped_column(GUID(), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    issuer: Mapped[str] = mapped_column(String(255), nullable=False, default="", server_default="")
    source: Mapped[str] = mapped_column(String(500), nullable=False, default="", server_default="")
    category: Mapped[str] = mapped_column(String(50), nullable=False, default="bond", server_default="bond")
    currency: Mapped[str] = mapped_column(String(10), nullable=False)
    valid_from: Mapped[date] = mapped_column(Date, nullable=False)
    valid_to: Mapped[date | None] = mapped_column(Date, nullable=True)
    #: ``[{"up_to": "100000" | null, "percentage": "2.5"}, ...]``, decimals as strings.
    bands: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list, server_default="[]")
    rounding_step: Mapped[str] = mapped_column(String(50), nullable=False, default="", server_default="")
    minimum_amount: Mapped[str] = mapped_column(String(50), nullable=False, default="", server_default="")
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    status: Mapped[str] = mapped_column(String(20), nullable=False, default=CARD_DRAFT, server_default=CARD_DRAFT)
    created_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    reviewed_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    def __repr__(self) -> str:
        return f"<BOQRateCard {self.name} v{self.version} {self.status}>"
