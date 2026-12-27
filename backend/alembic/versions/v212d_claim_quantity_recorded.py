# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""when the assessed and certified quantity of a claim line was recorded

A zero quantity could mean "nobody valued this line" or "certified at zero".
Both columns are nullable and nothing is filled in: for an existing zero the
answer was never stored.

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

_TABLE = "oe_contracts_progress_claim_line"
_COLUMNS = ("assessed_recorded_at", "certified_recorded_at")


def _present() -> set[str] | None:
    inspector = sa.inspect(op.get_bind())
    if _TABLE not in inspector.get_table_names():
        return None
    return {c["name"] for c in inspector.get_columns(_TABLE)}


def upgrade() -> None:
    present = _present()
    for column in _COLUMNS:
        if present is not None and column not in present:
            op.add_column(_TABLE, sa.Column(column, sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    present = _present() or set()
    for column in reversed(_COLUMNS):
        if column in present:
            op.drop_column(_TABLE, column)
