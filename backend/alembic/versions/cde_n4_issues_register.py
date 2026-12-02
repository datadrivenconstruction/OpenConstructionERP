# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Unified issues register: file-version linkage, scoped share links, guest responses.

* ``oe_punchlist_item.file_version_id``; ``oe_ncr_ncr`` and ``oe_rfi_rfi`` gain
  ``document_id`` + ``file_version_id`` (all nullable).
* ``oe_documents_share_link``: ``document_id`` becomes nullable; new ``project_id``,
  ``scope``, ``permission``, ``folder_id``, ``saved_view_id``, ``filter_spec``,
  ``label``, ``revoked_at``, ``last_accessed_at``. Existing rows read as
  document-scoped, view-only links.
* New tables ``oe_documents_share_link_event``, ``oe_issues_saved_view`` and
  ``oe_issues_guest_response``.

Idempotent - inspector-guarded so a re-run on a partially migrated DB skips
what is already there.

Revision ID: cde_n4_issues_register
Revises: cde_n2_design_sheet_sets
Create Date: 2026-12-01
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.database import GUID

revision: str = "cde_n4_issues_register"
down_revision: str | Sequence[str] | None = "cde_n2_design_sheet_sets"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SHARE = "oe_documents_share_link"


def _tables(bind: sa.engine.Connection) -> set[str]:
    return set(sa.inspect(bind).get_table_names())


def _columns(bind: sa.engine.Connection, table: str) -> set[str]:
    return {c["name"] for c in sa.inspect(bind).get_columns(table)}


def _add(bind: sa.engine.Connection, table: str, column: sa.Column) -> None:
    if table in _tables(bind) and column.name not in _columns(bind, table):
        op.add_column(table, column)


def _fv_column() -> sa.Column:
    return sa.Column(
        "file_version_id",
        GUID(),
        sa.ForeignKey("oe_file_version.id", ondelete="SET NULL"),
        nullable=True,
    )


def upgrade() -> None:
    """Add linkage columns, extend share links, create the register tables."""
    bind = op.get_bind()

    for table in ("oe_punchlist_item", "oe_ncr_ncr", "oe_rfi_rfi"):
        if table != "oe_punchlist_item":
            _add(bind, table, sa.Column("document_id", sa.String(36), nullable=True))
        _add(bind, table, _fv_column())
        if table in _tables(bind):
            existing = {ix["name"] for ix in sa.inspect(bind).get_indexes(table)}
            for col in ("document_id", "file_version_id"):
                name = f"ix_{table}_{col}"
                if name not in existing and not (table == "oe_punchlist_item" and col == "document_id"):
                    op.create_index(name, table, [col])

    if _SHARE in _tables(bind):
        op.alter_column(_SHARE, "document_id", existing_type=GUID(), nullable=True)
        _add(
            bind,
            _SHARE,
            sa.Column("project_id", GUID(), sa.ForeignKey("oe_projects_project.id", ondelete="CASCADE"), nullable=True),
        )
        _add(bind, _SHARE, sa.Column("scope", sa.String(16), nullable=False, server_default="document"))
        _add(bind, _SHARE, sa.Column("permission", sa.String(16), nullable=False, server_default="view"))
        _add(
            bind,
            _SHARE,
            sa.Column("folder_id", GUID(), sa.ForeignKey("oe_documents_folder.id", ondelete="CASCADE"), nullable=True),
        )
        _add(bind, _SHARE, sa.Column("saved_view_id", GUID(), nullable=True))
        _add(bind, _SHARE, sa.Column("filter_spec", sa.JSON(), nullable=False, server_default="{}"))
        _add(bind, _SHARE, sa.Column("label", sa.String(255), nullable=True))
        _add(bind, _SHARE, sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True))
        _add(bind, _SHARE, sa.Column("last_accessed_at", sa.DateTime(timezone=True), nullable=True))
        existing = {ix["name"] for ix in sa.inspect(bind).get_indexes(_SHARE)}
        if "ix_oe_documents_share_link_project_id" not in existing:
            op.create_index("ix_oe_documents_share_link_project_id", _SHARE, ["project_id"])
        # Existing links are all document links; record their project so project listings find them.
        # data-rewrite-ack: table=oe_documents_share_link growth=bounded rows=hand-made share links, a few per document
        # boot-repair: registry=documents_share_link_project
        op.execute(
            sa.text(
                "UPDATE oe_documents_share_link SET project_id = d.project_id "
                "FROM oe_documents_document d WHERE d.id = oe_documents_share_link.document_id "
                "AND oe_documents_share_link.project_id IS NULL"
            )
        )

    tables = _tables(bind)
    if "oe_documents_share_link_event" not in tables:
        op.create_table(
            "oe_documents_share_link_event",
            sa.Column("id", GUID(), primary_key=True),
            sa.Column("link_id", GUID(), sa.ForeignKey(f"{_SHARE}.id", ondelete="CASCADE"), nullable=False),
            sa.Column("action", sa.String(24), nullable=False),
            sa.Column("target_kind", sa.String(32), nullable=True),
            sa.Column("target_id", sa.String(64), nullable=True),
            sa.Column("guest_name", sa.String(255), nullable=True),
            sa.Column("guest_email", sa.String(255), nullable=True),
            sa.Column("ip_hash", sa.String(64), nullable=True),
            sa.Column("user_agent", sa.String(255), nullable=True),
            sa.Column("detail", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        )
        op.create_index(
            "ix_documents_share_link_event_link", "oe_documents_share_link_event", ["link_id", "created_at"]
        )

    if "oe_issues_saved_view" not in tables:
        op.create_table(
            "oe_issues_saved_view",
            sa.Column("id", GUID(), primary_key=True),
            sa.Column(
                "project_id", GUID(), sa.ForeignKey("oe_projects_project.id", ondelete="CASCADE"), nullable=False
            ),
            sa.Column("owner_id", GUID(), sa.ForeignKey("oe_users_user.id", ondelete="CASCADE"), nullable=False),
            sa.Column("name", sa.String(120), nullable=False),
            sa.Column("filters", sa.JSON(), nullable=False, server_default="{}"),
            sa.Column("sort", sa.String(16), nullable=False, server_default="priority"),
            sa.Column("is_shared", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        )
        op.create_index("ix_issues_saved_view_project_owner", "oe_issues_saved_view", ["project_id", "owner_id"])

    if "oe_issues_guest_response" not in tables:
        op.create_table(
            "oe_issues_guest_response",
            sa.Column("id", GUID(), primary_key=True),
            sa.Column(
                "project_id", GUID(), sa.ForeignKey("oe_projects_project.id", ondelete="CASCADE"), nullable=False
            ),
            sa.Column("share_link_id", GUID(), sa.ForeignKey(f"{_SHARE}.id", ondelete="CASCADE"), nullable=False),
            sa.Column("source", sa.String(24), nullable=False),
            sa.Column("source_id", sa.String(64), nullable=False),
            sa.Column("kind", sa.String(16), nullable=False, server_default="comment"),
            sa.Column("guest_name", sa.String(255), nullable=False),
            sa.Column("guest_email", sa.String(255), nullable=False),
            sa.Column("guest_company", sa.String(255), nullable=True),
            sa.Column("body", sa.Text(), nullable=False),
            sa.Column("acknowledged", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        )
        op.create_index(
            "ix_issues_guest_response_issue", "oe_issues_guest_response", ["project_id", "source", "source_id"]
        )
        op.create_index("ix_oe_issues_guest_response_share_link_id", "oe_issues_guest_response", ["share_link_id"])


def downgrade() -> None:
    """Drop the register tables and the added columns."""
    bind = op.get_bind()
    tables = _tables(bind)
    for table in ("oe_issues_guest_response", "oe_issues_saved_view", "oe_documents_share_link_event"):
        if table in tables:
            op.drop_table(table)
    if _SHARE in tables:
        cols = _columns(bind, _SHARE)
        if "ix_oe_documents_share_link_project_id" in {ix["name"] for ix in sa.inspect(bind).get_indexes(_SHARE)}:
            op.drop_index("ix_oe_documents_share_link_project_id", table_name=_SHARE)
        for col in (
            "last_accessed_at",
            "revoked_at",
            "label",
            "filter_spec",
            "saved_view_id",
            "folder_id",
            "permission",
            "scope",
            "project_id",
        ):
            if col in cols:
                op.drop_column(_SHARE, col)
        op.execute(sa.text("DELETE FROM oe_documents_share_link WHERE document_id IS NULL"))
        op.alter_column(_SHARE, "document_id", existing_type=GUID(), nullable=False)
    for table in ("oe_punchlist_item", "oe_ncr_ncr", "oe_rfi_rfi"):
        if table not in tables:
            continue
        cols = _columns(bind, table)
        indexes = {ix["name"] for ix in sa.inspect(bind).get_indexes(table)}
        for col in ("file_version_id", "document_id"):
            if table == "oe_punchlist_item" and col == "document_id":
                continue
            if f"ix_{table}_{col}" in indexes:
                op.drop_index(f"ix_{table}_{col}", table_name=table)
            if col in cols:
                op.drop_column(table, col)
