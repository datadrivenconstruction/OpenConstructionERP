# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Rooms marked reviewed in the model-derived logic check, shared by the project team.

One row per (schedule, model, room): who marked it and when. Removing the mark
deletes the row; both directions are written to the audit log.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import GUID, Base


class ScheduleLogicReview(Base):
    """A room of one model reviewed against one schedule."""

    __tablename__ = "oe_schedule_logic_review"
    __table_args__ = (UniqueConstraint("schedule_id", "model_id", "room", name="uq_sched_logic_review_room"),)

    schedule_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("oe_schedule_schedule.id", ondelete="CASCADE"), nullable=False, index=True
    )
    project_id: Mapped[uuid.UUID] = mapped_column(GUID(), nullable=False, index=True)
    model_id: Mapped[uuid.UUID] = mapped_column(GUID(), nullable=False)
    room: Mapped[str] = mapped_column(String(255), nullable=False)
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True)
    reviewed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
