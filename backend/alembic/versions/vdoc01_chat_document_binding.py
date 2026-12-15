# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""erp chat - sessions bound to a document, and who/what produced a proposal.

Additive only, no data rewrite. This revision must be EXECUTED with
``alembic upgrade`` on an installation whose tables already exist: a stamp
marks it applied without adding the columns, and ``create_all`` never adds a
column to an existing table.

* ``oe_erp_chat_session.document_kind`` / ``document_id`` / ``document_version``:
  the document a chat belongs to (nullable, so every existing chat stays a
  project-level chat), indexed to list the chats of one document.
* ``oe_erp_chat_action.ai_provider`` / ``ai_model`` / ``prompt_message_id``:
  the provider and model that proposed the change and the user message that
  asked for it, for the audit row.

Every step is inspector-guarded.

Revision ID: vdoc01_chat_document_binding
Revises: bqx01_qty_history_layouts
Create Date: 2026-12-14
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.database import GUID

revision: str = "vdoc01_chat_document_binding"
down_revision: str | Sequence[str] | None = "bqx01_qty_history_layouts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SESSION = "oe_erp_chat_session"
_ACTION = "oe_erp_chat_action"
_INDEX = "ix_oe_erp_chat_session_document"

_SESSION_COLUMNS: tuple[tuple[str, int], ...] = (("document_kind", 32), ("document_id", 64), ("document_version", 32))


def _columns(insp: sa.Inspector, table: str) -> set[str]:
    return {c["name"] for c in insp.get_columns(table)}


def upgrade() -> None:
    """Add the document binding and the proposal provenance columns when missing."""
    bind = op.get_bind()
    insp = sa.inspect(bind)
    tables = set(insp.get_table_names())

    if _SESSION in tables:
        have = _columns(insp, _SESSION)
        for name, length in _SESSION_COLUMNS:
            if name not in have:
                op.add_column(_SESSION, sa.Column(name, sa.String(length), nullable=True))
        indexes = {i["name"] for i in sa.inspect(bind).get_indexes(_SESSION)}
        if _INDEX not in indexes:
            op.create_index(_INDEX, _SESSION, ["user_id", "document_kind", "document_id"])

    if _ACTION in tables:
        have = _columns(insp, _ACTION)
        if "ai_provider" not in have:
            op.add_column(_ACTION, sa.Column("ai_provider", sa.String(40), nullable=True))
        if "ai_model" not in have:
            op.add_column(_ACTION, sa.Column("ai_model", sa.String(120), nullable=True))
        if "prompt_message_id" not in have:
            op.add_column(_ACTION, sa.Column("prompt_message_id", GUID(), nullable=True))


def downgrade() -> None:
    """Drop what upgrade added."""
    bind = op.get_bind()
    insp = sa.inspect(bind)
    tables = set(insp.get_table_names())
    if _ACTION in tables:
        have = _columns(insp, _ACTION)
        for name in ("prompt_message_id", "ai_model", "ai_provider"):
            if name in have:
                op.drop_column(_ACTION, name)
    if _SESSION in tables:
        if _INDEX in {i["name"] for i in insp.get_indexes(_SESSION)}:
            op.drop_index(_INDEX, table_name=_SESSION)
        have = _columns(insp, _SESSION)
        for name, _length in reversed(_SESSION_COLUMNS):
            if name in have:
                op.drop_column(_SESSION, name)
