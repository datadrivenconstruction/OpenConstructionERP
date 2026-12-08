"""Agent rules: rules, their immutable versions and their runs.

Revision ID: agent_rules01_rules_runs
Revises: mcp_prov01_agent_provenance
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.database import GUID

revision: str = "agent_rules01_rules_runs"
down_revision: str | Sequence[str] | None = "mcp_prov01_agent_provenance"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_RULE = "oe_agent_rules_rule"
_VERSION = "oe_agent_rules_version"
_RUN = "oe_agent_rules_run"


def _stamps() -> list[sa.Column]:
    return [
        sa.Column("id", GUID(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    ]


def upgrade() -> None:
    tables = set(sa.inspect(op.get_bind()).get_table_names())
    if _RULE not in tables:
        op.create_table(
            _RULE,
            *_stamps(),
            sa.Column("owner_id", GUID(), sa.ForeignKey("oe_users_user.id", ondelete="CASCADE"), nullable=False),
            sa.Column(
                "project_id", GUID(), sa.ForeignKey("oe_projects_project.id", ondelete="CASCADE"), nullable=False
            ),
            sa.Column("name", sa.String(120), nullable=False),
            sa.Column("description", sa.Text(), nullable=False, server_default=""),
            sa.Column("template_key", sa.String(48), nullable=True),
            sa.Column("enabled", sa.Boolean(), nullable=False, server_default="false"),
            sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("definition", sa.JSON(), nullable=False),
            sa.Column("trigger_type", sa.String(16), nullable=False, server_default="manual"),
            sa.Column("trigger_event", sa.String(64), nullable=True),
            sa.Column("next_run_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("last_run_at", sa.DateTime(timezone=True), nullable=True),
        )
        for col in ("owner_id", "project_id", "trigger_type", "trigger_event", "next_run_at"):
            op.create_index(f"ix_{_RULE}_{col}", _RULE, [col])
    if _VERSION not in tables:
        op.create_table(
            _VERSION,
            *_stamps(),
            sa.Column("rule_id", GUID(), sa.ForeignKey(f"{_RULE}.id", ondelete="CASCADE"), nullable=False),
            sa.Column("version", sa.Integer(), nullable=False),
            sa.Column("name", sa.String(120), nullable=False),
            sa.Column("definition", sa.JSON(), nullable=False),
            sa.Column("saved_by", GUID(), nullable=False),
            sa.Column("note", sa.String(255), nullable=False, server_default=""),
            sa.UniqueConstraint("rule_id", "version", name="uq_agent_rules_version"),
        )
        op.create_index(f"ix_{_VERSION}_rule_id", _VERSION, ["rule_id"])
    if _RUN not in tables:
        op.create_table(
            _RUN,
            *_stamps(),
            sa.Column("rule_id", GUID(), sa.ForeignKey(f"{_RULE}.id", ondelete="CASCADE"), nullable=False),
            sa.Column("version", sa.Integer(), nullable=False),
            sa.Column("mode", sa.String(12), nullable=False),
            sa.Column("trigger", sa.String(80), nullable=False, server_default="manual"),
            sa.Column("status", sa.String(16), nullable=False, server_default="ok"),
            sa.Column("started_by", GUID(), nullable=False),
            sa.Column("window_days", sa.Integer(), nullable=True),
            sa.Column("scanned", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("matched", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("proposed", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("skipped", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("results", sa.JSON(), nullable=False),
            sa.Column("error", sa.JSON(), nullable=True),
            sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        )
        op.create_index(f"ix_{_RUN}_rule_id", _RUN, ["rule_id"])


def downgrade() -> None:
    for table in (_RUN, _VERSION, _RULE):
        op.drop_table(table)
