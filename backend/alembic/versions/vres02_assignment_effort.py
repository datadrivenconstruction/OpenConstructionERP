# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""assignment effort - planned/remaining hours and priority on resource assignments.

Additive nullable columns (priority has a server default). Inspector-guarded.

Revision ID: vres02_assignment_effort
Revises: vsch05_activity_actual_dates
Create Date: 2026-12-10
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "vres02_assignment_effort"
down_revision: str | Sequence[str] | None = "vsch05_activity_actual_dates"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_T = "oe_resources_assignment"


def _cols() -> set[str]:
    insp = sa.inspect(op.get_bind())
    if _T not in insp.get_table_names():
        return set()
    return {c["name"] for c in insp.get_columns(_T)}


def upgrade() -> None:
    have = _cols()
    if not have:
        return
    if "planned_effort_h" not in have:
        op.add_column(_T, sa.Column("planned_effort_h", sa.Numeric(12, 2), nullable=True))
    if "remaining_effort_h" not in have:
        op.add_column(_T, sa.Column("remaining_effort_h", sa.Numeric(12, 2), nullable=True))
    if "priority" not in have:
        op.add_column(_T, sa.Column("priority", sa.Integer(), nullable=False, server_default="3"))


def downgrade() -> None:
    have = _cols()
    for name in ("priority", "remaining_effort_h", "planned_effort_h"):
        if name in have:
            op.drop_column(_T, name)
