"""Merge alembic heads.

Revision ID: merge_db76eddb
Revises: merge_0d35988f, vdoc01_chat_document_binding
"""

from collections.abc import Sequence

revision: str = "merge_db76eddb"
down_revision: str | Sequence[str] | None = ("merge_0d35988f", "vdoc01_chat_document_binding")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
