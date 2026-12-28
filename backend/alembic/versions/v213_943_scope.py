# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""scope list of the quantity takeoff

Revision ID: v213_943_scope
Revises: v212d_claim_quantity_recorded
Create Date: 2026-12-27
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "v213_943_scope"
down_revision: str | Sequence[str] | None = "v212d_claim_quantity_recorded"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_T = "oe_takeoff_scope_item"
_IX = "ix_oe_takeoff_scope_item_project_id"


def _text(name: str, length: int, default: str = "") -> sa.Column:
    return sa.Column(name, sa.String(length), nullable=False, server_default=default)


def upgrade() -> None:
    if _T in sa.inspect(op.get_bind()).get_table_names():
        return
    op.create_table(
        _T,
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column(
            "project_id",
            sa.String(36),
            sa.ForeignKey("oe_projects_project.id", ondelete="CASCADE"),
            nullable=False,
        ),
        _text("trade", 120),
        _text("zone", 120),
        sa.Column("title", sa.String(500), nullable=False),
        sa.Column("unit", sa.String(20), nullable=False),
        _text("responsibility", 20, "own"),
        sa.Column("reason", sa.Text(), nullable=False, server_default=""),
        sa.Column("package_id", sa.String(36), nullable=True),
        _text("measurement_group", 100),
        sa.Column("boq_position_id", sa.String(36), nullable=True),
        _text("created_by", 255),
    )
    op.create_index(_IX, _T, ["project_id"])


def downgrade() -> None:
    if _T in sa.inspect(op.get_bind()).get_table_names():
        op.drop_table(_T)
