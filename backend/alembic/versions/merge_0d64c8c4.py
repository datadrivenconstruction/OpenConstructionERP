"""Merge alembic heads.

Revision ID: merge_0d64c8c4
Revises: merge_db76eddb, merge_e1bfa179
"""

from collections.abc import Sequence

revision: str = "merge_0d64c8c4"
down_revision: str | Sequence[str] | None = ("merge_db76eddb", "merge_e1bfa179")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
