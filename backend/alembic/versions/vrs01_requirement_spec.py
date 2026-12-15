# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""requirement_spec - source profiles, source state, articles, targets, releases, verifications.

Six new project-scoped tables. The requirements stay rows of ``oe_requirements_item``. Every step is
inspector-guarded, so a database whose tables ``create_all`` already built reaches this revision and
does nothing. Constraint and index names match the models.

Revision ID: vrs01_requirement_spec
Revises: vsch05_activity_actual_dates
Create Date: 2026-12-09
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

import sqlalchemy as sa
from alembic import op

from app.database import GUID

revision: str = "vrs01_requirement_spec"
down_revision: str | Sequence[str] | None = "vsch05_activity_actual_dates"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _base() -> list[sa.Column]:
    return [
        sa.Column("id", GUID(), primary_key=True, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    ]


def _fk(col: str, target: str, name: str, ondelete: str = "CASCADE", nullable: bool = False) -> sa.Column:
    return sa.Column(col, GUID(), sa.ForeignKey(target, ondelete=ondelete, name=name), nullable=nullable)


def _project(name: str) -> sa.Column:
    return _fk("project_id", "oe_projects_project.id", name)


def _str(name: str, length: int, default: str | None = "") -> sa.Column:
    return sa.Column(name, sa.String(length=length), nullable=False, server_default=default)


def _text(name: str) -> sa.Column:
    return sa.Column(name, sa.Text(), nullable=False, server_default="")


def _int(name: str, default: int = 0) -> sa.Column:
    return sa.Column(name, sa.Integer(), nullable=False, server_default=str(default))


def _guid(name: str) -> sa.Column:
    return sa.Column(name, GUID(), nullable=True)


def _ts(name: str, nullable: bool = True) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable)


def _json(name: str) -> sa.Column:
    return sa.Column(name, sa.JSON(), nullable=False)


_TABLES: list[tuple[str, Callable[[], list], list[tuple[str, list[str]]]]] = [
    (
        "oe_reqspec_profile",
        lambda: [
            _project("fk_oe_rs_profile_project"),
            _str("code", 40, None),
            _str("name", 255),
            _str("source_kind", 20, "document"),
            _str("element_scheme", 20, "any"),
            _json("mapping"),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
            _guid("created_by"),
            sa.UniqueConstraint("project_id", "code", name="uq_oe_rs_profile_code"),
        ],
        [],
    ),
    (
        "oe_reqspec_source",
        lambda: [
            _project("fk_oe_rs_source_project"),
            _fk("profile_id", "oe_reqspec_profile.id", "fk_oe_rs_source_profile"),
            _str("source_ref", 500, None),
            _str("source_hash", 64),
            _str("status", 20, "registered"),
            _fk("requirement_set_id", "oe_requirements_set.id", "fk_oe_rs_source_req_set", "SET NULL", True),
            _int("requirement_count"),
            _ts("extracted_at"),
            _guid("reviewed_by"),
            _ts("reviewed_at"),
            _text("note"),
            sa.UniqueConstraint("profile_id", "source_ref", name="uq_oe_rs_source_ref"),
        ],
        [("ix_oe_rs_source_project", ["project_id"])],
    ),
    (
        "oe_reqspec_article",
        lambda: [
            _project("fk_oe_rs_article_project"),
            _str("code", 60, None),
            _str("title", 255),
            _text("description"),
            _str("article_kind", 30, "component"),
            _json("attributes"),
            _str("status", 20, "draft"),
            _int("released_version"),
            _guid("created_by"),
            _int("version", 1),
            sa.UniqueConstraint("project_id", "code", name="uq_oe_rs_article_code"),
        ],
        [],
    ),
    (
        "oe_reqspec_target",
        lambda: [
            _project("fk_oe_rs_target_project"),
            _fk("article_id", "oe_reqspec_article.id", "fk_oe_rs_target_article"),
            _fk("requirement_id", "oe_requirements_item.id", "fk_oe_rs_target_req"),
            _str("selector_kind", 20, "any"),
            _str("selector_ref", 255),
            _str("link_source", 20, "manual"),
            sa.Column("confidence", sa.Numeric(4, 3), nullable=True),
            _guid("confirmed_by"),
            _ts("confirmed_at"),
            sa.UniqueConstraint(
                "article_id", "requirement_id", "selector_kind", "selector_ref", name="uq_oe_rs_target"
            ),
        ],
        [("ix_oe_rs_target_project", ["project_id"]), ("ix_oe_rs_target_requirement", ["requirement_id"])],
    ),
    (
        "oe_reqspec_release",
        lambda: [
            _project("fk_oe_rs_release_project"),
            _fk("article_id", "oe_reqspec_article.id", "fk_oe_rs_release_article"),
            _int("version_no", 1),
            _str("status", 20, "current"),
            _json("snapshot"),
            _str("snapshot_hash", 64, None),
            _int("line_count"),
            _guid("brief_issue_id"),
            _guid("released_by"),
            _ts("released_at", nullable=False),
            _text("note"),
            sa.UniqueConstraint("article_id", "version_no", name="uq_oe_rs_release_version"),
        ],
        [("ix_oe_rs_release_project", ["project_id"])],
    ),
    (
        "oe_reqspec_verification",
        lambda: [
            _project("fk_oe_rs_verification_project"),
            _fk("article_id", "oe_reqspec_article.id", "fk_oe_rs_verification_article"),
            _fk("release_id", "oe_reqspec_release.id", "fk_oe_rs_verification_release", "SET NULL", True),
            _fk("requirement_id", "oe_requirements_item.id", "fk_oe_rs_verification_req"),
            _str("method", 50),
            _str("outcome", 20, "pending"),
            _str("actual_value", 500),
            _str("evidence_ref", 500),
            _text("note"),
            _guid("verified_by"),
            _ts("verified_at", nullable=False),
        ],
        [
            ("ix_oe_rs_verification_project", ["project_id"]),
            ("ix_oe_rs_verification_article", ["article_id", "requirement_id"]),
        ],
    ),
]


def upgrade() -> None:
    """Create the six tables and their indexes, each only when missing."""
    bind = op.get_bind()
    for table, columns, indexes in _TABLES:
        if table not in sa.inspect(bind).get_table_names():
            op.create_table(table, *_base(), *columns())
        existing = {ix["name"] for ix in sa.inspect(bind).get_indexes(table)}
        for name, cols in indexes:
            if name not in existing:
                op.create_index(name, table, cols)


def downgrade() -> None:
    """Drop the six tables, children before the parents they reference."""
    bind = op.get_bind()
    for table, _columns, _indexes in reversed(_TABLES):
        if table in sa.inspect(bind).get_table_names():
            op.drop_table(table)
