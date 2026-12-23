# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""answered WebAuthn challenges, so each is accepted once

Revision ID: vmfa03_webauthn_challenges
Revises: vmfa02_webauthn_credentials
Create Date: 2026-12-23
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "vmfa03_webauthn_challenges"
down_revision: str | Sequence[str] | None = "vmfa02_webauthn_credentials"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_T = "oe_users_webauthn_challenge"


def upgrade() -> None:
    tables = set(sa.inspect(op.get_bind()).get_table_names())
    if "oe_users_mfa" in tables:
        # Starting an authenticator setup takes the password; open setups start over.
        op.execute("UPDATE oe_users_mfa SET totp_pending_secret = NULL WHERE totp_pending_secret IS NOT NULL")
    if _T in tables:
        return
    op.create_table(
        _T,
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("token_id", sa.String(32), nullable=False, unique=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_oe_users_webauthn_challenge_expires_at", _T, ["expires_at"])


def downgrade() -> None:
    op.drop_index("ix_oe_users_webauthn_challenge_expires_at", table_name=_T)
    op.drop_table(_T)
