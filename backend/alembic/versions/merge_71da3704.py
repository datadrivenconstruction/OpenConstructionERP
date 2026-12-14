"""Merge alembic heads.

Revision ID: merge_71da3704
Revises: merge_b3538cab, vsch07_activity_task_type
"""

from collections.abc import Sequence

revision: str = "merge_71da3704"
down_revision: str | Sequence[str] | None = ("merge_b3538cab", "vsch07_activity_task_type")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
