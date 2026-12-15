# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""mcp_server - table of AI drafts left through the MCP server.

``oe_mcp_server_draft`` holds suggestions an agent made (a BOQ line, an RFI, a
note) until a person accepts or rejects them. Purely additive: a new table,
nothing existing changes. Inspector-guarded, so a database whose tables
``create_all`` already built reaches this revision and does nothing.

Revision ID: v3333_mcp_server_drafts
Revises: v3332_merge_esign_actual_override
Create Date: 2026-12-15
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

from app.database import GUID

revision: str = "v3333_mcp_server_drafts"
down_revision: Union[str, Sequence[str], None] = "v3332_merge_esign_actual_override"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLE = "oe_mcp_server_draft"


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if _TABLE in inspector.get_table_names():
        return
    op.create_table(
        _TABLE,
        sa.Column("id", GUID(), primary_key=True),
        sa.Column(
            "project_id",
            GUID(),
            sa.ForeignKey("oe_projects_project.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("kind", sa.String(30), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("title", sa.String(500), nullable=False, server_default=""),
        sa.Column("payload", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("confidence", sa.String(10), nullable=False),
        sa.Column("rationale", sa.Text(), nullable=False, server_default=""),
        sa.Column("client_name", sa.String(200), nullable=False, server_default=""),
        sa.Column("created_by", GUID(), nullable=False),
        sa.Column("reviewed_by", GUID(), nullable=True),
        sa.Column("result_id", sa.String(36), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_oe_mcp_server_draft_project_id", _TABLE, ["project_id"])
    op.create_index("ix_oe_mcp_server_draft_kind", _TABLE, ["kind"])
    op.create_index("ix_oe_mcp_server_draft_created_by", _TABLE, ["created_by"])


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if _TABLE in inspector.get_table_names():
        op.drop_table(_TABLE)
