# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Quantity history of a bill position and named company layouts of the bill grid.

Tables:
    oe_boq_quantity_history - one row per change of a position quantity that came from a measurement
    oe_boq_layout - a named set of custom columns a company reuses on its estimates
"""

import uuid

from sqlalchemy import JSON, Boolean, ForeignKey, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.database import GUID, Base


class BOQQuantityHistory(Base):
    """One quantity change of a position, with where the new figure came from.

    Quantities are strings, as on the position itself. ``source_ref`` is the
    measurement id for a measurement-driven change, empty for a hand edit.
    """

    __tablename__ = "oe_boq_quantity_history"
    __table_args__ = (Index("ix_boq_quantity_history_position_created", "position_id", "created_at"),)

    position_id: Mapped[uuid.UUID] = mapped_column(
        GUID(),
        ForeignKey("oe_boq_position.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    boq_id: Mapped[uuid.UUID] = mapped_column(
        GUID(),
        ForeignKey("oe_boq_boq.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    old_quantity: Mapped[str] = mapped_column(String(50), nullable=False, default="0")
    new_quantity: Mapped[str] = mapped_column(String(50), nullable=False, default="0")
    unit: Mapped[str] = mapped_column(String(20), nullable=False, default="")
    #: ``measurement`` (linked takeoff shapes), ``measurement_link`` (first link), ``drawing_group`` or ``manual``.
    source: Mapped[str] = mapped_column(String(30), nullable=False, default="measurement")
    source_ref: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    changed_by: Mapped[str | None] = mapped_column(String(36), nullable=True)

    def __repr__(self) -> str:
        return f"<BOQQuantityHistory {self.position_id} {self.old_quantity}->{self.new_quantity}>"


class BOQLayout(Base):
    """A named layout of custom columns, saved from an estimate and applied to others.

    Carries column definitions only, never values, so a layout cannot leak the
    estimate it was taken from. ``shared`` makes it visible to every user of
    the installation, which is the company; otherwise only its owner sees it.
    """

    __tablename__ = "oe_boq_layout"
    __table_args__ = (Index("ix_boq_layout_owner_name", "owner_id", "name"),)

    owner_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    shared: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="0")
    columns: Mapped[list] = mapped_column(  # type: ignore[assignment]
        JSON,
        nullable=False,
        default=list,
        server_default="[]",
    )

    def __repr__(self) -> str:
        return f"<BOQLayout {self.name}>"
