# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""schedule: rooms reviewed in the model-derived logic check.

Additive only. One row per (schedule, model, room) with who marked it and
when, so the room-by-room review is shared by the team instead of living in
one browser. Guarded so it is a no-op where ``create_all`` already built it.

Revision ID: vsch06_schedule_logic_review
Revises: vsch05_activity_actual_dates
Create Date: 2026-12-09
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "vsch06_schedule_logic_review"
down_revision: Union[str, Sequence[str], None] = "vsch05_activity_actual_dates"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLE = "oe_schedule_logic_review"


def upgrade() -> None:
    bind = op.get_bind()
    if _TABLE in sa.inspect(bind).get_table_names():
        return
    op.create_table(
        _TABLE,
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column(
            "schedule_id",
            sa.String(length=36),
            sa.ForeignKey("oe_schedule_schedule.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("project_id", sa.String(length=36), nullable=False),
        sa.Column("model_id", sa.String(length=36), nullable=False),
        sa.Column("room", sa.String(length=255), nullable=False),
        sa.Column("reviewed_by", sa.String(length=36), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("schedule_id", "model_id", "room", name="uq_sched_logic_review_room"),
    )
    op.create_index("ix_oe_schedule_logic_review_schedule_id", _TABLE, ["schedule_id"])
    op.create_index("ix_oe_schedule_logic_review_project_id", _TABLE, ["project_id"])


def downgrade() -> None:
    bind = op.get_bind()
    if _TABLE in sa.inspect(bind).get_table_names():
        op.drop_table(_TABLE)
