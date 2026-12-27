# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""company-wide cost accounts that project accounts are linked to

Revision ID: v212b_company_accounts
Revises: vmfa03_webauthn_challenges
Create Date: 2026-12-26
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "v212b_company_accounts"
down_revision: str | Sequence[str] | None = "vmfa03_webauthn_challenges"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_T = "oe_costmodel_company_account"
_ACCOUNT = "oe_costmodel_control_account"
_LINK = "company_account_id"


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if _T not in inspector.get_table_names():
        op.create_table(
            _T,
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
            sa.Column("code", sa.String(80), nullable=False, unique=True),
            sa.Column("title", sa.String(255), nullable=False, server_default=""),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        )
    if _LINK not in {column["name"] for column in inspector.get_columns(_ACCOUNT)}:
        op.add_column(_ACCOUNT, sa.Column(_LINK, sa.String(36), nullable=True))


def downgrade() -> None:
    op.drop_column(_ACCOUNT, _LINK)
    op.drop_table(_T)
