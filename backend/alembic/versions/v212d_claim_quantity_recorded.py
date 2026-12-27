# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""when a claim line's quantities were recorded, and what a reduced claim applied for

A zero quantity could mean "nobody valued this line" or "certified at zero".
A claim certified for less keeps its submitted figures in the ``submitted_*``
columns. All are nullable and nothing is filled in: for an existing zero the
answer was never stored, and no existing certificate was reduced.

Revision ID: v212d_claim_quantity_recorded
Revises: v212c_line_accounts_crm_types
Create Date: 2026-12-27
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "v212d_claim_quantity_recorded"
down_revision: str | Sequence[str] | None = "v212c_line_accounts_crm_types"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_LINE = "oe_contracts_progress_claim_line"
_CLAIM = "oe_contracts_progress_claim"


def _columns() -> list[tuple[str, sa.Column]]:
    return [
        (_LINE, sa.Column("assessed_recorded_at", sa.DateTime(timezone=True), nullable=True)),
        (_LINE, sa.Column("certified_recorded_at", sa.DateTime(timezone=True), nullable=True)),
        (_LINE, sa.Column("submitted_qty", sa.Numeric(18, 4), nullable=True)),
        (_LINE, sa.Column("submitted_value", sa.Numeric(18, 4), nullable=True)),
        (_LINE, sa.Column("submitted_pct", sa.Numeric(7, 4), nullable=True)),
        (_CLAIM, sa.Column("submitted_gross_amount", sa.Numeric(18, 4), nullable=True)),
        (_CLAIM, sa.Column("submitted_retention_amount", sa.Numeric(18, 4), nullable=True)),
        (_CLAIM, sa.Column("submitted_net_due", sa.Numeric(18, 4), nullable=True)),
    ]


def _present(table: str) -> set[str] | None:
    inspector = sa.inspect(op.get_bind())
    if table not in inspector.get_table_names():
        return None
    return {c["name"] for c in inspector.get_columns(table)}


def upgrade() -> None:
    present = {table: _present(table) for table in (_LINE, _CLAIM)}
    for table, column in _columns():
        names = present[table]
        if names is not None and column.name not in names:
            op.add_column(table, column)


def downgrade() -> None:
    present = {table: _present(table) or set() for table in (_LINE, _CLAIM)}
    for table, column in reversed(_columns()):
        if column.name in present[table]:
            op.drop_column(table, column.name)
