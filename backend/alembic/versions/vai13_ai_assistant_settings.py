# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""company behaviour of the document chat and the AI takeoff

Additive: one new table only, no change to an existing one.

Revision ID: vai13
Revises: vinv01_invoice_category_docs
Create Date: 2026-12-16
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "vai13"
down_revision: str | Sequence[str] | None = "vinv01_invoice_category_docs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "oe_ai_assistant_settings"


def upgrade() -> None:
    if _TABLE in set(sa.inspect(op.get_bind()).get_table_names()):
        return
    op.create_table(
        _TABLE,
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("scope", sa.String(32), nullable=False, unique=True),
        sa.Column("config", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("history", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("updated_by", sa.String(64), nullable=False, server_default=""),
    )


def downgrade() -> None:
    op.drop_table(_TABLE)
