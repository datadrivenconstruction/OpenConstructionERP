# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""boq - quantity history of a position and named custom-column layouts.

Two new tables, nothing else:

* ``oe_boq_quantity_history``: every change of a position quantity that came
  from a linked measurement, with the old and the new figure.
* ``oe_boq_layout``: a named set of custom columns a company reuses.

Both are additive. ``Base.metadata.create_all`` creates them on a running
install; the migration is inspector-guarded, so a re-run changes nothing.

Revision ID: bqx01_qty_history_layouts
Revises: vres03_actual_override
Create Date: 2026-12-14
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "bqx01_qty_history_layouts"
down_revision: str | Sequence[str] | None = "vres03_actual_override"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_HISTORY = "oe_boq_quantity_history"
_LAYOUT = "oe_boq_layout"
_GUID = sa.String(36)


def _stamps() -> list[sa.Column]:
    return [
        sa.Column("id", _GUID, nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
    ]


def upgrade() -> None:
    """Create the history and layout tables when missing."""
    existing = set(sa.inspect(op.get_bind()).get_table_names())
    if _HISTORY not in existing:
        op.create_table(
            _HISTORY,
            *_stamps(),
            sa.Column("position_id", _GUID, nullable=False),
            sa.Column("boq_id", _GUID, nullable=False),
            sa.Column("old_quantity", sa.String(50), nullable=False, server_default="0"),
            sa.Column("new_quantity", sa.String(50), nullable=False, server_default="0"),
            sa.Column("unit", sa.String(20), nullable=False, server_default=""),
            sa.Column("source", sa.String(30), nullable=False, server_default="measurement"),
            sa.Column("source_ref", sa.String(64), nullable=False, server_default=""),
            sa.Column("note", sa.Text(), nullable=False, server_default=""),
            sa.Column("changed_by", _GUID, nullable=True),
            sa.PrimaryKeyConstraint("id", name=f"pk_{_HISTORY}"),
            sa.ForeignKeyConstraint(
                ["position_id"], ["oe_boq_position.id"], name=f"fk_{_HISTORY}_position", ondelete="CASCADE"
            ),
            sa.ForeignKeyConstraint(["boq_id"], ["oe_boq_boq.id"], name=f"fk_{_HISTORY}_boq", ondelete="CASCADE"),
        )
        op.create_index(f"ix_{_HISTORY}_position_id", _HISTORY, ["position_id"])
        op.create_index(f"ix_{_HISTORY}_boq_id", _HISTORY, ["boq_id"])
        op.create_index("ix_boq_quantity_history_position_created", _HISTORY, ["position_id", "created_at"])
    if _LAYOUT not in existing:
        op.create_table(
            _LAYOUT,
            *_stamps(),
            sa.Column("owner_id", _GUID, nullable=False),
            sa.Column("name", sa.String(120), nullable=False),
            sa.Column("description", sa.Text(), nullable=False, server_default=""),
            sa.Column("shared", sa.Boolean(), nullable=False, server_default="0"),
            sa.Column("columns", sa.JSON(), nullable=False, server_default="[]"),
            sa.PrimaryKeyConstraint("id", name=f"pk_{_LAYOUT}"),
        )
        op.create_index(f"ix_{_LAYOUT}_owner_id", _LAYOUT, ["owner_id"])
        op.create_index("ix_boq_layout_owner_name", _LAYOUT, ["owner_id", "name"])


def downgrade() -> None:
    """Drop both tables when present."""
    existing = set(sa.inspect(op.get_bind()).get_table_names())
    for table in (_LAYOUT, _HISTORY):
        if table in existing:
            op.drop_table(table)
