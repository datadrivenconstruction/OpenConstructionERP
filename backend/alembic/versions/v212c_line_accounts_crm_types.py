# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""ledger account and cost type on invoice lines, type and segment on CRM accounts

Every column is nullable: an existing row simply has none yet, and nothing is
guessed for it.

Revision ID: v212c_line_accounts_crm_types
Revises: vmfa03_webauthn_challenges
Create Date: 2026-12-26
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "v212c_line_accounts_crm_types"
down_revision: str | Sequence[str] | None = "vmfa03_webauthn_challenges"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_COLUMNS = (
    ("oe_finance_invoice_item", "ledger_account_code", 100),
    ("oe_finance_invoice_item", "cost_type", 20),
    ("oe_crm_account", "account_type", 32),
    ("oe_crm_account", "market_segment", 32),
)


def _present(table: str) -> set[str] | None:
    inspector = sa.inspect(op.get_bind())
    if table not in inspector.get_table_names():
        return None
    return {c["name"] for c in inspector.get_columns(table)}


def upgrade() -> None:
    for table, column, length in _COLUMNS:
        present = _present(table)
        if present is not None and column not in present:
            op.add_column(table, sa.Column(column, sa.String(length), nullable=True))


def downgrade() -> None:
    for table, column, _length in reversed(_COLUMNS):
        if column in (_present(table) or set()):
            op.drop_column(table, column)
