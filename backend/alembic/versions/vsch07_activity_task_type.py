"""Schedule: 4D task type on the activity.

Additive. ``construct`` for every existing row, so an old schedule paints as
before. Guarded: a column the boot heal or ``create_all`` already added is left
alone.

Revision ID: vsch07_activity_task_type
Revises: vsch06_schedule_logic_review
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "vsch07_activity_task_type"
down_revision: str | Sequence[str] | None = "vsch06_schedule_logic_review"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "oe_schedule_activity"


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if _TABLE not in insp.get_table_names():
        return
    if "task_type" not in {c["name"] for c in insp.get_columns(_TABLE)}:
        op.add_column(
            _TABLE,
            sa.Column("task_type", sa.String(length=20), nullable=False, server_default="construct"),
        )


def downgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if _TABLE not in insp.get_table_names():
        return
    if "task_type" in {c["name"] for c in insp.get_columns(_TABLE)}:
        with op.batch_alter_table(_TABLE) as batch:
            batch.drop_column("task_type")
