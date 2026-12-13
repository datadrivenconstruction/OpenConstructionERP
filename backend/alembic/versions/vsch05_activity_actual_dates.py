"""Schedule: actual start and finish on the activity.

Progress entries carried the actual dates; the activity (and so the Gantt) did
not. Guarded: columns the boot heal already added are left alone.

Revision ID: vsch05_activity_actual_dates
Revises: vdsn04_design_completeness_not_null
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "vsch05_activity_actual_dates"
down_revision: str | Sequence[str] | None = "vdsn04_design_completeness_not_null"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "oe_schedule_activity"
_COLUMNS = ("actual_start", "actual_end")


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if _TABLE not in insp.get_table_names():
        return
    have = {c["name"] for c in insp.get_columns(_TABLE)}
    for name in _COLUMNS:
        if name not in have:
            op.add_column(_TABLE, sa.Column(name, sa.String(length=20), nullable=True))


def downgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if _TABLE not in insp.get_table_names():
        return
    have = {c["name"] for c in insp.get_columns(_TABLE)}
    for name in reversed(_COLUMNS):
        if name in have:
            op.drop_column(_TABLE, name)
