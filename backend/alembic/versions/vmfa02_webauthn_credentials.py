# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""passkeys (WebAuthn) registered as a second factor

Revision ID: vmfa02_webauthn_credentials
Revises: vlw01_lien_waiver_invoice_link
Create Date: 2026-12-21
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "vmfa02_webauthn_credentials"
down_revision: str | Sequence[str] | None = "vlw01_lien_waiver_invoice_link"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_T = "oe_users_webauthn_credential"


def upgrade() -> None:
    if _T in set(sa.inspect(op.get_bind()).get_table_names()):
        return
    op.create_table(
        _T,
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("oe_users_user.id", ondelete="CASCADE"), nullable=False),
        sa.Column("credential_id", sa.String(1024), nullable=False, unique=True),
        sa.Column("public_key", sa.Text(), nullable=False),
        sa.Column("sign_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("transports", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("name", sa.String(100), nullable=False, server_default=""),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_oe_users_webauthn_credential_user_id", _T, ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_oe_users_webauthn_credential_user_id", table_name=_T)
    op.drop_table(_T)
