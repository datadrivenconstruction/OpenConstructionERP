# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""the sales taxes an accepted offer agreed, stored on its contract

Nullable and left empty: what an existing contract agreed was never stored, so
its claim invoices are raised as before.

Revision ID: v213_offer_taxes_contract
Revises: v212d_claim_quantity_recorded
Create Date: 2026-12-28
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "v213_offer_taxes_contract"
down_revision: str | Sequence[str] | None = "v212d_claim_quantity_recorded"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "oe_contracts_contract"
_COLUMN = "tax_components"


def _present() -> bool | None:
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table(_TABLE):
        return None
    return _COLUMN in {c["name"] for c in inspector.get_columns(_TABLE)}


def upgrade() -> None:
    if _present() is False:
        op.add_column(_TABLE, sa.Column(_COLUMN, sa.JSON(), nullable=True))


def downgrade() -> None:
    if _present():
        op.drop_column(_TABLE, _COLUMN)
