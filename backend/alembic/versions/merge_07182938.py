"""Merge alembic heads.

Revision ID: merge_07182938
Revises: merge_3ee5b97d, merge_71da3704, merge_b6e1dc40, vrs01_requirement_spec
"""

from collections.abc import Sequence

revision: str = "merge_07182938"
down_revision: str | Sequence[str] | None = (
    "merge_3ee5b97d",
    "merge_71da3704",
    "merge_b6e1dc40",
    "vrs01_requirement_spec",
)
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
