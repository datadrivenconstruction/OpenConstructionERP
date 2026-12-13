# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""signing - evidence columns for native in-app signatures.

Adds method, signer user id, typed name, consent flag, IP and user agent to
``oe_signing_signature``. Additive and inspector-guarded.

Revision ID: v3330_signing_native_evidence
Revises: vsch06_schedule_logic_review
Create Date: 2026-12-13
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "v3330_signing_native_evidence"
down_revision: Union[str, Sequence[str], None] = "vsch06_schedule_logic_review"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLE = "oe_signing_signature"
_COLUMNS = (
    ("method", lambda: sa.Column("method", sa.String(16), nullable=False, server_default="attested")),
    ("signer_user_id", lambda: sa.Column("signer_user_id", sa.String(36), nullable=True)),
    ("typed_name", lambda: sa.Column("typed_name", sa.String(255), nullable=True)),
    ("consent_given", lambda: sa.Column("consent_given", sa.Boolean(), nullable=False, server_default=sa.false())),
    ("signer_ip", lambda: sa.Column("signer_ip", sa.String(64), nullable=True)),
    ("signer_user_agent", lambda: sa.Column("signer_user_agent", sa.String(512), nullable=True)),
)


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if _TABLE not in inspector.get_table_names():
        return
    have = {c["name"] for c in inspector.get_columns(_TABLE)}
    for name, make in _COLUMNS:
        if name not in have:
            op.add_column(_TABLE, make())
    if "signer_user_id" not in have:
        op.create_index("ix_oe_signing_signature_signer_user_id", _TABLE, ["signer_user_id"])


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if _TABLE not in inspector.get_table_names():
        return
    have = {c["name"] for c in inspector.get_columns(_TABLE)}
    if "signer_user_id" in have:
        op.drop_index("ix_oe_signing_signature_signer_user_id", table_name=_TABLE)
    for name, _ in reversed(_COLUMNS):
        if name in have:
            op.drop_column(_TABLE, name)
