# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""indexes for the order the NCR, task and correspondence registers are listed in

Revision ID: v213_976_register_order
Revises: v213_938_member
Create Date: 2026-12-30
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "v213_976_register_order"
down_revision: str | Sequence[str] | None = "v213_938_member"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_INDEXES = (
    ("ix_ncr_project_created", "oe_ncr_ncr"),
    ("ix_task_project_created", "oe_tasks_task"),
    ("ix_correspondence_project_created", "oe_correspondence_correspondence"),
)


def _existing(table: str) -> set[str] | None:
    inspector = sa.inspect(op.get_bind())
    if table not in inspector.get_table_names():
        return None
    return {index["name"] for index in inspector.get_indexes(table)}


def upgrade() -> None:
    for name, table in _INDEXES:
        present = _existing(table)
        if present is not None and name not in present:
            op.create_index(name, table, ["project_id", "created_at", "id"])


def downgrade() -> None:
    for name, table in _INDEXES:
        if name in (_existing(table) or set()):
            op.drop_index(name, table_name=table)
