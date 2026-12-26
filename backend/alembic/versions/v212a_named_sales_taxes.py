# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""several named sales taxes on customer offers and outgoing invoices

Revision ID: v212a_named_sales_taxes
Revises: vmfa03_webauthn_challenges
Create Date: 2026-12-26
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "v212a_named_sales_taxes"
down_revision: str | Sequence[str] | None = "vmfa03_webauthn_challenges"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLES = ("oe_offers_offer", "oe_finance_invoice")
_COLUMN = "tax_components"


def _columns(table: str) -> set[str]:
    inspector = sa.inspect(op.get_bind())
    if table not in inspector.get_table_names():
        return set()
    return {c["name"] for c in inspector.get_columns(table)}


def upgrade() -> None:
    for table in _TABLES:
        present = _columns(table)
        if present and _COLUMN not in present:
            op.add_column(table, sa.Column(_COLUMN, sa.JSON(), nullable=False, server_default="[]"))


def downgrade() -> None:
    for table in _TABLES:
        if _COLUMN in _columns(table):
            op.drop_column(table, _COLUMN)
