"""Merge alembic heads.

Revision ID: merge_4339de4f
Revises: merge_07182938, v3332_merge_esign_actual_override
"""

from collections.abc import Sequence

revision: str = "merge_4339de4f"
down_revision: str | Sequence[str] | None = ("merge_07182938", "v3332_merge_esign_actual_override")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
