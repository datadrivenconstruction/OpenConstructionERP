# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Project locations and progress by zone.

Creates ``oe_locations_location`` (site > building > level > zone / room / grid area tree with codes,
sheet outlines and model mapping) and ``oe_locations_settings``. Adds a nullable, indexed
``location_id`` (VARCHAR(36), no foreign key so the locations module stays a leaf) to NCRs, punch
items, RFIs, quality inspections, as-built records, gallery photos, progress entries and progress
plan points; free-text location fields are left as they are. Progress entries also get
``activity_id``, ``work_package`` and ``quantity_done`` for zone readings.

Strictly additive and idempotent: every create and add is guarded by the inspector.

Revision ID: cde_n10_locations_zone_progress
Revises: vqlk01_quantity_link_inherit
Create Date: 2026-12-01
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "cde_n10_locations_zone_progress"
down_revision: str | Sequence[str] | None = "vqlk01_quantity_link_inherit"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_LOCATION = "oe_locations_location"
_SETTINGS = "oe_locations_settings"
_LOCATION_ID_TABLES = (
    "oe_ncr_ncr",
    "oe_punchlist_item",
    "oe_rfi_rfi",
    "oe_inspections_inspection",
    "oe_cc_asbuilt_record",
    "oe_documents_photo",
    "oe_progress_entry",
    "oe_progress_plan",
)
_ENTRY = "oe_progress_entry"


def _has_table(inspector: sa.engine.reflection.Inspector, name: str) -> bool:
    return name in inspector.get_table_names()


def _has_column(inspector: sa.engine.reflection.Inspector, table: str, column: str) -> bool:
    if not _has_table(inspector, table):
        return False
    return any(c["name"] == column for c in inspector.get_columns(table))


def _has_index(inspector: sa.engine.reflection.Inspector, table: str, name: str) -> bool:
    return any(ix["name"] == name for ix in inspector.get_indexes(table))


def _base_columns() -> list[sa.Column]:
    return [
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    ]


def upgrade() -> None:
    """Create the location tables and add the location columns (idempotent)."""
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    if not _has_table(inspector, _LOCATION):
        op.create_table(
            _LOCATION,
            *_base_columns(),
            sa.Column(
                "project_id",
                sa.String(36),
                sa.ForeignKey("oe_projects_project.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("parent_id", sa.String(36), sa.ForeignKey(f"{_LOCATION}.id", ondelete="CASCADE"), nullable=True),
            sa.Column("kind", sa.String(20), nullable=False, server_default="zone"),
            sa.Column("code", sa.String(64), nullable=False),
            sa.Column("name", sa.String(255), nullable=False),
            sa.Column("description", sa.Text(), nullable=False, server_default=""),
            sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("sheet_document_id", sa.String(36), nullable=True),
            sa.Column("sheet_page", sa.Integer(), nullable=True),
            sa.Column("polygon", sa.JSON(), nullable=True),
            sa.Column("bim_storey", sa.String(255), nullable=True),
            sa.Column("bim_group_id", sa.String(36), nullable=True),
            sa.Column("bim_element_ids", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("takt_location_id", sa.String(36), nullable=True),
            sa.Column("area_sqm", sa.Numeric(12, 2), nullable=True),
            sa.Column("metadata", sa.JSON(), nullable=False, server_default="{}"),
            sa.UniqueConstraint("project_id", "code", name="uq_locations_location_project_code"),
        )
        op.create_index("ix_oe_locations_location_project_id", _LOCATION, ["project_id"])
        op.create_index("ix_locations_location_project_parent", _LOCATION, ["project_id", "parent_id"])
        op.create_index("ix_oe_locations_location_takt_location_id", _LOCATION, ["takt_location_id"])

    if not _has_table(inspector, _SETTINGS):
        op.create_table(
            _SETTINGS,
            *_base_columns(),
            sa.Column(
                "project_id",
                sa.String(36),
                sa.ForeignKey("oe_projects_project.id", ondelete="CASCADE"),
                nullable=False,
                unique=True,
            ),
            sa.Column("preset", sa.String(32), nullable=False, server_default="iso19650"),
            sa.Column("require_progress_evidence", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("auto_writeback", sa.Boolean(), nullable=False, server_default=sa.false()),
        )

    for table in _LOCATION_ID_TABLES:
        if not _has_table(inspector, table):
            continue
        if not _has_column(inspector, table, "location_id"):
            op.add_column(table, sa.Column("location_id", sa.String(36), nullable=True))
        index = f"ix_{table}_location_id"
        if not _has_index(inspector, table, index):
            op.create_index(index, table, ["location_id"])

    if _has_table(inspector, _ENTRY):
        for name, column in (
            ("activity_id", sa.Column("activity_id", sa.String(36), nullable=True)),
            ("work_package", sa.Column("work_package", sa.String(64), nullable=True)),
            ("quantity_done", sa.Column("quantity_done", sa.Numeric(18, 4), nullable=True)),
        ):
            if not _has_column(inspector, _ENTRY, name):
                op.add_column(_ENTRY, column)


def downgrade() -> None:
    """Drop the added columns and the location tables."""
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if _has_table(inspector, _ENTRY):
        for name in ("quantity_done", "work_package", "activity_id"):
            if _has_column(inspector, _ENTRY, name):
                op.drop_column(_ENTRY, name)
    for table in _LOCATION_ID_TABLES:
        if _has_column(inspector, table, "location_id"):
            index = f"ix_{table}_location_id"
            if _has_index(inspector, table, index):
                op.drop_index(index, table_name=table)
            op.drop_column(table, "location_id")
    for table in (_SETTINGS, _LOCATION):
        if _has_table(inspector, table):
            op.drop_table(table)
