"""Merge alembic heads.

Revision ID: merge_b3538cab
Revises: agent_rules01_rules_runs, vtw02_webhook_time_entries
"""

from collections.abc import Sequence

revision: str = "merge_b3538cab"
down_revision: str | Sequence[str] | None = ("agent_rules01_rules_runs", "vtw02_webhook_time_entries")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
