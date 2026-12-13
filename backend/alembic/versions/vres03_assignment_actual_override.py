# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""assignment manual actual hours override.

Additive nullable column. Inspector-guarded.

Revision ID: vres03_actual_override
Revises: vres02_assignment_effort
Create Date: 2026-12-13
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "vres03_actual_override"
down_revision: str | Sequence[str] | None = "vres02_assignment_effort"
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
    if have and "actual_override_h" not in have:
        op.add_column(_T, sa.Column("actual_override_h", sa.Numeric(12, 2), nullable=True))


def downgrade() -> None:
    if "actual_override_h" in _cols():
        op.drop_column(_T, "actual_override_h")
