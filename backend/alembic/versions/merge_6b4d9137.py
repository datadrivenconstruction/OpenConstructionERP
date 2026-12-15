"""Merge alembic heads.

Revision ID: merge_6b4d9137
Revises: vesg01_company_activity_site, vres03_actual_override
"""

from collections.abc import Sequence

revision: str = "merge_6b4d9137"
down_revision: str | Sequence[str] | None = ("vesg01_company_activity_site", "vres03_actual_override")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
