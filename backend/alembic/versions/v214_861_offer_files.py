# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""stored files of solicitation documents; the order of an offer's priced lines

Revision ID: v214_861_offer_files
Revises: v214_954_programme
Create Date: 2026-12-28
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "v214_861_offer_files"
down_revision: str | Sequence[str] | None = "v214_954_programme"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_DOCUMENT = "oe_solicitation_document"
_LINE = "oe_solicitation_offer_line"


def _columns() -> list[tuple[str, sa.Column]]:
    return [
        (_DOCUMENT, sa.Column("storage_key", sa.String(500), nullable=False, server_default="")),
        (_DOCUMENT, sa.Column("file_name", sa.String(255), nullable=False, server_default="")),
        (_DOCUMENT, sa.Column("mime_type", sa.String(100), nullable=False, server_default="")),
        (_DOCUMENT, sa.Column("file_size", sa.BigInteger(), nullable=True)),
        (_DOCUMENT, sa.Column("sha256", sa.String(64), nullable=False, server_default="")),
        (_DOCUMENT, sa.Column("uploaded_by", sa.String(36), nullable=True)),
        (_LINE, sa.Column("line_no", sa.Integer(), nullable=False, server_default="0")),
    ]


def _present(table: str) -> set[str] | None:
    inspector = sa.inspect(op.get_bind())
    if table not in inspector.get_table_names():
        return None
    return {column["name"] for column in inspector.get_columns(table)}


def upgrade() -> None:
    for table, column in _columns():
        present = _present(table)
        if present is not None and column.name not in present:
            op.add_column(table, column)


def downgrade() -> None:
    for table, column in reversed(_columns()):
        if column.name in (_present(table) or ()):
            op.drop_column(table, column.name)
