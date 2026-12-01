# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""event digest: per-user and per-project digest settings, grouped queue rows

Revision ID: cde_n19_event_digest
Revises: vqlk01_quantity_link_inherit
Create Date: 2026-12-01
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "cde_n19_event_digest"
down_revision: str | Sequence[str] | None = "vqlk01_quantity_link_inherit"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_QUEUE = "oe_notification_digest_queue"
_USER_T = "oe_notification_digest_setting"
_PROJECT_T = "oe_notification_project_digest"


def _stamps() -> list[sa.Column]:
    return [
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    ]


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    tables = set(insp.get_table_names())

    if _QUEUE in tables:
        cols = {c["name"] for c in insp.get_columns(_QUEUE)}
        if "project_id" not in cols:
            op.add_column(_QUEUE, sa.Column("project_id", sa.String(36), nullable=True))
            op.create_index("ix_oe_notification_digest_queue_project_id", _QUEUE, ["project_id"])
        if "category" not in cols:
            op.add_column(_QUEUE, sa.Column("category", sa.String(32), nullable=True))

    if _USER_T not in tables:
        op.create_table(
            _USER_T,
            *_stamps(),
            sa.Column("user_id", sa.String(36), sa.ForeignKey("oe_users_user.id", ondelete="CASCADE"), nullable=False),
            sa.Column("enabled", sa.Boolean(), nullable=False, server_default="0"),
            sa.Column("frequency", sa.String(16), nullable=False, server_default="daily"),
            sa.Column("channels", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("send_hour", sa.Integer(), nullable=False, server_default="8"),
            sa.Column("quiet_start", sa.Integer(), nullable=True),
            sa.Column("quiet_end", sa.Integer(), nullable=True),
            sa.Column("timezone", sa.String(50), nullable=True),
            sa.Column("locale", sa.String(10), nullable=True),
            sa.Column("ai_summary", sa.Boolean(), nullable=False, server_default="0"),
            sa.Column("project_ids", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("unsubscribe_token", sa.String(64), nullable=False),
            sa.Column("last_sent_at", sa.DateTime(timezone=True), nullable=True),
            sa.UniqueConstraint("user_id", name="uq_oe_notification_digest_setting_user_id"),
        )
        op.create_index("ix_oe_notification_digest_setting_token", _USER_T, ["unsubscribe_token"])

    if _PROJECT_T not in tables:
        op.create_table(
            _PROJECT_T,
            *_stamps(),
            sa.Column(
                "project_id", sa.String(36), sa.ForeignKey("oe_projects_project.id", ondelete="CASCADE"), nullable=False
            ),
            sa.Column("enabled", sa.Boolean(), nullable=False, server_default="0"),
            sa.Column("frequency", sa.String(16), nullable=False, server_default="daily"),
            sa.Column("send_hour", sa.Integer(), nullable=False, server_default="8"),
            sa.Column("timezone", sa.String(50), nullable=False, server_default="UTC"),
            sa.Column("locale", sa.String(10), nullable=False, server_default="en"),
            sa.Column("quiet_start", sa.Integer(), nullable=True),
            sa.Column("quiet_end", sa.Integer(), nullable=True),
            sa.Column("ai_summary", sa.Boolean(), nullable=False, server_default="0"),
            sa.Column("integration_ids", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("updated_by", sa.String(36), nullable=True),
            sa.Column("last_sent_at", sa.DateTime(timezone=True), nullable=True),
            sa.UniqueConstraint("project_id", name="uq_oe_notification_project_digest_project_id"),
        )


def downgrade() -> None:
    insp = sa.inspect(op.get_bind())
    tables = set(insp.get_table_names())
    if _PROJECT_T in tables:
        op.drop_table(_PROJECT_T)
    if _USER_T in tables:
        op.drop_table(_USER_T)
    if _QUEUE in tables:
        cols = {c["name"] for c in insp.get_columns(_QUEUE)}
        if "category" in cols:
            op.drop_column(_QUEUE, "category")
        if "project_id" in cols:
            op.drop_index("ix_oe_notification_digest_queue_project_id", table_name=_QUEUE)
            op.drop_column(_QUEUE, "project_id")
