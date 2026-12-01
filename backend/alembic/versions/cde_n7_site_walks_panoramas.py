# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""photos: 360 panoramas and site walks on plans

Adds the panorama flag, projection and preview path to ``oe_documents_photo``
and creates the dated site walk with its ordered capture points.

Revision ID: cde_n7_site_walks
Revises: cde_n5_issue_location_anchors
Create Date: 2026-12-01
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "cde_n7_site_walks"
down_revision: str | Sequence[str] | None = "cde_n5_issue_location_anchors"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_PHOTO = "oe_documents_photo"
_WALK = "oe_photos_site_walk"
_POINT = "oe_photos_site_walk_point"

_PHOTO_COLUMNS: tuple[tuple[str, sa.types.TypeEngine, dict], ...] = (
    ("is_panorama", sa.Boolean(), {"nullable": False, "server_default": sa.false()}),
    ("projection", sa.String(24), {"nullable": True}),
    ("preview_path", sa.String(500), {"nullable": True}),
)


def _base() -> list[sa.Column]:
    return [
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    ]


def _project_fk() -> sa.Column:
    return sa.Column(
        "project_id", sa.String(36), sa.ForeignKey("oe_projects_project.id", ondelete="CASCADE"), nullable=False
    )


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    tables = set(inspector.get_table_names())

    existing = {c["name"] for c in inspector.get_columns(_PHOTO)}
    for name, type_, kwargs in _PHOTO_COLUMNS:
        if name not in existing:
            op.add_column(_PHOTO, sa.Column(name, type_, **kwargs))

    if _WALK not in tables:
        op.create_table(
            _WALK,
            *_base(),
            _project_fk(),
            sa.Column("title", sa.String(200), nullable=False),
            sa.Column("route_key", sa.String(32), nullable=False),
            sa.Column("walk_date", sa.Date(), nullable=False),
            sa.Column("status", sa.String(16), nullable=False, server_default="planned"),
            sa.Column("document_id", sa.String(36), nullable=True),
            sa.Column("page", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("plan_level", sa.String(128), nullable=True),
            sa.Column("bim_storey", sa.String(128), nullable=True),
            sa.Column("zone", sa.String(128), nullable=True),
            sa.Column("wbs_ref", sa.String(64), nullable=True),
            sa.Column("notes", sa.Text(), nullable=True),
            sa.Column("walked_by", sa.String(36), nullable=True),
            sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_by", sa.String(36), nullable=True),
        )
        op.create_index(f"ix_{_WALK}_project_id", _WALK, ["project_id"])
        op.create_index("ix_oe_photos_site_walk_project_date", _WALK, ["project_id", "walk_date"])
        op.create_index("ix_oe_photos_site_walk_route", _WALK, ["project_id", "route_key"])
    if _POINT not in tables:
        op.create_table(
            _POINT,
            *_base(),
            sa.Column("walk_id", sa.String(36), sa.ForeignKey(f"{_WALK}.id", ondelete="CASCADE"), nullable=False),
            _project_fk(),
            sa.Column("seq", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("station", sa.String(32), nullable=False),
            sa.Column("x", sa.Float(), nullable=False),
            sa.Column("y", sa.Float(), nullable=False),
            sa.Column("heading_deg", sa.Float(), nullable=True),
            sa.Column("captured_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("photo_id", sa.String(36), sa.ForeignKey(f"{_PHOTO}.id", ondelete="SET NULL"), nullable=True),
            sa.Column("note", sa.Text(), nullable=True),
            sa.Column("zone", sa.String(128), nullable=True),
            sa.Column("wbs_ref", sa.String(64), nullable=True),
            sa.Column("bim_storey", sa.String(128), nullable=True),
            sa.Column("plan_pin_id", sa.String(36), nullable=True),
            sa.Column("issues", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("created_by", sa.String(36), nullable=True),
            sa.UniqueConstraint("walk_id", "station", name="uq_oe_photos_site_walk_point_station"),
        )
        op.create_index(f"ix_{_POINT}_project_id", _POINT, ["project_id"])
        op.create_index(f"ix_{_POINT}_photo_id", _POINT, ["photo_id"])
        op.create_index("ix_oe_photos_site_walk_point_walk_seq", _POINT, ["walk_id", "seq"])


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    tables = set(inspector.get_table_names())
    for name in (_POINT, _WALK):
        if name in tables:
            op.drop_table(name)
    existing = {c["name"] for c in inspector.get_columns(_PHOTO)}
    for name, _type, _kwargs in reversed(_PHOTO_COLUMNS):
        if name in existing:
            op.drop_column(_PHOTO, name)
