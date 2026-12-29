# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""events stored with the change they describe, waiting for the event bus

Written by the Rust front server in the transaction of a change and delivered by the
consumer in ``app.core.event_outbox``. The table stays empty while Python answers every write.

Revision ID: v213_960_event_outbox
Revises: v213_938_member
Create Date: 2026-12-29
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.database import GUID

revision: str = "v213_960_event_outbox"
down_revision: str | Sequence[str] | None = "v213_938_member"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "oe_core_event_outbox"


def upgrade() -> None:
    if _TABLE in sa.inspect(op.get_bind()).get_table_names():
        return
    now = sa.func.now()
    op.create_table(
        _TABLE,
        sa.Column("id", GUID(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=now),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=now),
        sa.Column("seq", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("object_key", sa.String(200), nullable=False),
        sa.Column("event_name", sa.String(200), nullable=False),
        sa.Column("payload", sa.Text(), nullable=False),
        sa.Column("source_module", sa.String(100), nullable=True),
        sa.Column("context", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("handlers_done", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("handler_running", sa.Text(), nullable=True),
        sa.Column("interrupted", sa.Text(), nullable=False, server_default=""),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=False, server_default=now),
        sa.Column("stuck_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=False, server_default=""),
        sa.UniqueConstraint("seq", name="uq_oe_core_event_outbox_seq"),
    )
    op.create_index("ix_oe_core_event_outbox_object", _TABLE, ["object_key", "seq"])


def downgrade() -> None:
    if _TABLE in sa.inspect(op.get_bind()).get_table_names():
        op.drop_table(_TABLE)
