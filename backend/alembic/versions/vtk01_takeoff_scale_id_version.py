# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Takeoff measurement - scale_id and version columns.

Adds to ``oe_takeoff_measurement``:

* ``scale_id`` (String(16), nullable) - id of the page calibration that produced
  the stored value. NULL on historic rows (unknown, not invented).
* ``version`` (Integer, NOT NULL, server default 1) - optimistic-lock stamp.

Strictly additive. The columns also ride ``create_all`` + ``postgres_auto_migrate``
on a normal deploy; this revision keeps the graph and DDL-restricted databases
consistent. Idempotent: skips columns that already exist.

Revision ID: vtk01_takeoff_scale_version
Revises: v3332_merge_esign_actual_override
Create Date: 2026-12-14
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "vtk01_takeoff_scale_version"
down_revision: Union[str, Sequence[str], None] = "v3332_merge_esign_actual_override"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLE = "oe_takeoff_measurement"


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if _TABLE not in inspector.get_table_names():
        return
    cols = {c["name"] for c in inspector.get_columns(_TABLE)}
    if "scale_id" not in cols:
        op.add_column(_TABLE, sa.Column("scale_id", sa.String(length=16), nullable=True))
    if "version" not in cols:
        op.add_column(_TABLE, sa.Column("version", sa.Integer(), nullable=False, server_default="1"))


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if _TABLE not in inspector.get_table_names():
        return
    cols = {c["name"] for c in inspector.get_columns(_TABLE)}
    if "version" in cols:
        op.drop_column(_TABLE, "version")
    if "scale_id" in cols:
        op.drop_column(_TABLE, "scale_id")
