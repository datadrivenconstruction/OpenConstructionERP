"""Merge alembic heads.

Revision ID: merge_3ee5b97d
Revises: merge_90d53165, vres03_actual_override
"""

from collections.abc import Sequence

revision: str = "merge_3ee5b97d"
down_revision: str | Sequence[str] | None = ("merge_90d53165", "vres03_actual_override")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
