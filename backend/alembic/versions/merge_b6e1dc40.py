"""Merge alembic heads.

Revision ID: merge_b6e1dc40
Revises: mcp_prov01_agent_provenance, vres03_actual_override
"""

from collections.abc import Sequence

revision: str = "merge_b6e1dc40"
down_revision: str | Sequence[str] | None = ("mcp_prov01_agent_provenance", "vres03_actual_override")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
