# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""mcp - provenance, idempotency and token scope for agent proposals.

Additive only, no data rewrite; every step is inspector-guarded:

* ``oe_erp_chat_action``: ``provenance`` (JSON), ``idempotency_key``, ``token_id``, and a unique
  constraint on (``requested_by``, ``idempotency_key``) so a retried proposal is a no-op. Rows from
  before this revision keep NULL, which reads as "not recorded";
* ``oe_takeoff_measurement.origin`` (JSON, NULL = not recorded);
* new table ``oe_mcp_token_scope``: agent role, project list and default stages of one MCP token.

Revision ID: mcp_prov01_agent_provenance
Revises: vsch05_activity_actual_dates
Create Date: 2026-12-07
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.database import GUID

revision: str = "mcp_prov01_agent_provenance"
down_revision: str | Sequence[str] | None = "vsch05_activity_actual_dates"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ACTION = "oe_erp_chat_action"
_MEASURE = "oe_takeoff_measurement"
_SCOPE = "oe_mcp_token_scope"
_UQ = "uq_erp_chat_action_idempotency"


def _columns(insp: sa.Inspector, table: str) -> set[str]:
    return {c["name"] for c in insp.get_columns(table)}


def upgrade() -> None:
    """Add the columns, the unique constraint and the scope table when missing."""
    bind = op.get_bind()
    insp = sa.inspect(bind)
    tables = set(insp.get_table_names())

    if _ACTION in tables:
        have = _columns(insp, _ACTION)
        if "provenance" not in have:
            op.add_column(_ACTION, sa.Column("provenance", sa.JSON(), nullable=True))
        if "idempotency_key" not in have:
            op.add_column(_ACTION, sa.Column("idempotency_key", sa.String(length=128), nullable=True))
        if "token_id" not in have:
            op.add_column(_ACTION, sa.Column("token_id", GUID(), nullable=True))
        if _UQ not in {c["name"] for c in insp.get_unique_constraints(_ACTION)}:
            op.create_unique_constraint(_UQ, _ACTION, ["requested_by", "idempotency_key"])

    if _MEASURE in tables and "origin" not in _columns(insp, _MEASURE):
        op.add_column(_MEASURE, sa.Column("origin", sa.JSON(), nullable=True))

    if _SCOPE not in tables and "oe_users_api_key" in tables:
        op.create_table(
            _SCOPE,
            sa.Column("id", GUID(), primary_key=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column(
                "token_id",
                GUID(),
                sa.ForeignKey("oe_users_api_key.id", ondelete="CASCADE"),
                nullable=False,
                unique=True,
            ),
            sa.Column("agent_role", sa.String(length=24), nullable=False, server_default="estimator"),
            sa.Column("project_ids", sa.JSON(), nullable=True),
            sa.Column("stages", sa.JSON(), nullable=True),
        )
        op.create_index("ix_oe_mcp_token_scope_token_id", _SCOPE, ["token_id"])


def downgrade() -> None:
    """Drop what upgrade added."""
    bind = op.get_bind()
    insp = sa.inspect(bind)
    tables = set(insp.get_table_names())
    if _SCOPE in tables:
        op.drop_table(_SCOPE)
    if _MEASURE in tables and "origin" in _columns(insp, _MEASURE):
        op.drop_column(_MEASURE, "origin")
    if _ACTION in tables:
        if _UQ in {c["name"] for c in insp.get_unique_constraints(_ACTION)}:
            op.drop_constraint(_UQ, _ACTION, type_="unique")
        have = _columns(insp, _ACTION)
        for col in ("token_id", "idempotency_key", "provenance"):
            if col in have:
                op.drop_column(_ACTION, col)
