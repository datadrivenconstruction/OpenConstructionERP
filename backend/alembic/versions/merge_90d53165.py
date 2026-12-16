"""Merge alembic heads.

Revision ID: merge_90d53165
Revises: mcp_prov01_agent_provenance, vsch07_activity_task_type
"""

from collections.abc import Sequence

revision: str = "merge_90d53165"
down_revision: str | Sequence[str] | None = ("mcp_prov01_agent_provenance", "vsch07_activity_task_type")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
