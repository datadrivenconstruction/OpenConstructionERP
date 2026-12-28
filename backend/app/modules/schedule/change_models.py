# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""What the planner recorded about an approved change or a granted extension of time."""

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.database import GUID, Base


class ScheduleChangeRecord(Base):
    """The planner's notes on one change order, variation order or extension of time claim.

    The approval itself stays where it was given. This row says which schedule
    the change belongs to, which other record grants the same extension, which
    contract it counts on when the record names none, and who worked it into
    the schedule. No row means nobody has said anything about it yet.
    """

    __tablename__ = "oe_schedule_change_record"
    __table_args__ = (UniqueConstraint("source_kind", "source_id", name="uq_oe_schedule_change_record_source"),)

    project_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("oe_projects_project.id", ondelete="CASCADE"), nullable=False, index=True
    )
    #: change_order, variation_order, contract_eot or variation_eot.
    source_kind: Mapped[str] = mapped_column(String(30), nullable=False)
    #: Plain UUID: the approved record lives in another module.
    source_id: Mapped[uuid.UUID] = mapped_column(GUID(), nullable=False)
    schedule_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("oe_schedule_schedule.id", ondelete="SET NULL"), nullable=True, index=True
    )
    #: Plain UUID of the contract the planner counts the extension on.
    contract_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True)
    #: The record whose days count instead of this one's: both grant the same extension.
    same_as_kind: Mapped[str | None] = mapped_column(String(30), nullable=True)
    same_as_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True)
    linked_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    linked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    handled_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    handled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)

    def __repr__(self) -> str:
        return f"<ScheduleChangeRecord {self.source_kind} {self.source_id}>"
