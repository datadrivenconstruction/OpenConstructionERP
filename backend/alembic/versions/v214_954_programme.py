# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""the planner's record of approved changes, and the contractual completion date

Everything is new or nullable: no contract is given a completion date, and the
marks made before this table stay readable where they are, in the metadata of
the schedule.

Revision ID: v214_954_programme
Revises: v213_938_member
Create Date: 2026-12-28
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.database import GUID

revision: str = "v214_954_programme"
down_revision: str | Sequence[str] | None = "v213_938_member"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "oe_schedule_change_record"
_CONTRACT = "oe_contracts_contract"


def _columns() -> list[sa.Column]:
    return [
        sa.Column("completion_date", sa.String(40), nullable=True),
        sa.Column("completion_source", sa.String(500), nullable=True),
        sa.Column("completion_day_basis", sa.String(20), nullable=True),
        sa.Column("completion_calendar_id", GUID(), nullable=True),
    ]


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if inspector.has_table(_CONTRACT):
        present = {c["name"] for c in inspector.get_columns(_CONTRACT)}
        for column in _columns():
            if column.name not in present:
                op.add_column(_CONTRACT, column)
    if not inspector.has_table(_TABLE):
        op.create_table(
            _TABLE,
            sa.Column("id", GUID(), primary_key=True),
            sa.Column(
                "project_id", GUID(), sa.ForeignKey("oe_projects_project.id", ondelete="CASCADE"), nullable=False
            ),
            sa.Column("source_kind", sa.String(30), nullable=False),
            sa.Column("source_id", GUID(), nullable=False),
            sa.Column(
                "schedule_id", GUID(), sa.ForeignKey("oe_schedule_schedule.id", ondelete="SET NULL"), nullable=True
            ),
            sa.Column("contract_id", GUID(), nullable=True),
            sa.Column("same_as_kind", sa.String(30), nullable=True),
            sa.Column("same_as_id", GUID(), nullable=True),
            sa.Column("linked_by", sa.String(36), nullable=True),
            sa.Column("linked_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("handled_by", sa.String(36), nullable=True),
            sa.Column("handled_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("note", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.UniqueConstraint("source_kind", "source_id", name="uq_oe_schedule_change_record_source"),
        )
        op.create_index("ix_oe_schedule_change_record_project_id", _TABLE, ["project_id"])
        op.create_index("ix_oe_schedule_change_record_schedule_id", _TABLE, ["schedule_id"])


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if inspector.has_table(_TABLE):
        op.drop_table(_TABLE)
    if inspector.has_table(_CONTRACT):
        present = {c["name"] for c in inspector.get_columns(_CONTRACT)}
        for column in reversed(_columns()):
            if column.name in present:
                op.drop_column(_CONTRACT, column.name)
