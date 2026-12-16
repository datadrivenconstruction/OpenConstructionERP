"""Merge alembic heads.

Revision ID: merge_e1bfa179
Revises: merge_4339de4f, vdoc01_chat_document_binding
"""

from collections.abc import Sequence

revision: str = "merge_e1bfa179"
down_revision: str | Sequence[str] | None = ("merge_4339de4f", "vdoc01_chat_document_binding")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
