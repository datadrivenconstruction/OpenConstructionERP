"""Finance: invoice category and attached documents, inbox category.

Additive and guarded: a column the boot heal or ``create_all`` already added is
left alone. Run it with ``alembic upgrade``; a stamp does not add the columns to
an install that already has the tables.

Revision ID: vinv01_invoice_category_docs
Revises: v3332_merge_esign_actual_override
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "vinv01_invoice_category_docs"
down_revision: str | Sequence[str] | None = "v3332_merge_esign_actual_override"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_INVOICE = "oe_finance_invoice"
_CAPTURE = "oe_finance_captured_invoice"
_INDEX = "ix_oe_finance_invoice_category"


def _columns(insp: sa.Inspector, table: str) -> set[str]:
    return {c["name"] for c in insp.get_columns(table)}


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    tables = set(insp.get_table_names())
    if _INVOICE in tables:
        have = _columns(insp, _INVOICE)
        if "category" not in have:
            op.add_column(_INVOICE, sa.Column("category", sa.String(length=30), nullable=True))
        if "document_ids" not in have:
            op.add_column(
                _INVOICE,
                sa.Column("document_ids", sa.JSON(), nullable=False, server_default="[]"),
            )
        if _INDEX not in {i["name"] for i in insp.get_indexes(_INVOICE)}:
            op.create_index(_INDEX, _INVOICE, ["category"])
    if _CAPTURE in tables and "category" not in _columns(insp, _CAPTURE):
        op.add_column(_CAPTURE, sa.Column("category", sa.String(length=30), nullable=True))


def downgrade() -> None:
    insp = sa.inspect(op.get_bind())
    tables = set(insp.get_table_names())
    if _CAPTURE in tables and "category" in _columns(insp, _CAPTURE):
        with op.batch_alter_table(_CAPTURE) as batch:
            batch.drop_column("category")
    if _INVOICE in tables:
        if _INDEX in {i["name"] for i in insp.get_indexes(_INVOICE)}:
            op.drop_index(_INDEX, table_name=_INVOICE)
        have = _columns(insp, _INVOICE)
        with op.batch_alter_table(_INVOICE) as batch:
            if "document_ids" in have:
                batch.drop_column("document_ids")
            if "category" in have:
                batch.drop_column("category")
