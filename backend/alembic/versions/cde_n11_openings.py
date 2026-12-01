# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""opening and penetration requests with per-project numbering settings

Additive new tables only, so a deploy that heals its schema at boot picks them
up without ``alembic upgrade``.

Revision ID: cde_n11_openings
Revises: cde_n10_locations_zone_progress
Create Date: 2026-12-01
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "cde_n11_openings"
down_revision: str | Sequence[str] | None = "cde_n10_locations_zone_progress"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_REQ = "oe_openings_request"
_SET = "oe_openings_settings"


def _base() -> list[sa.Column]:
    return [
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    ]


def _project_fk() -> sa.Column:
    return sa.Column(
        "project_id", sa.String(36), sa.ForeignKey("oe_projects_project.id", ondelete="CASCADE"), nullable=False
    )


def upgrade() -> None:
    existing = set(sa.inspect(op.get_bind()).get_table_names())
    if _REQ not in existing:
        op.create_table(
            _REQ,
            *_base(),
            _project_fk(),
            sa.Column("seq", sa.Integer(), nullable=False),
            sa.Column("number", sa.String(40), nullable=False),
            sa.Column("title", sa.String(500), nullable=False),
            sa.Column("description", sa.Text(), nullable=False, server_default=""),
            sa.Column("status", sa.String(30), nullable=False, server_default="draft"),
            sa.Column("requesting_discipline", sa.String(64), nullable=False, server_default=""),
            sa.Column("host_discipline", sa.String(64), nullable=False, server_default=""),
            sa.Column("host_model_id", sa.String(36)),
            sa.Column("host_element_id", sa.String(36)),
            sa.Column("host_stable_id", sa.String(255)),
            sa.Column("host_element_name", sa.String(500)),
            sa.Column("host_element_type", sa.String(100)),
            sa.Column("host_thickness_mm", sa.Numeric(10, 1)),
            sa.Column("host_fire_rating", sa.String(60)),
            sa.Column("penetrating_model_id", sa.String(36)),
            sa.Column("penetrating_stable_id", sa.String(255)),
            sa.Column("penetrating_element_name", sa.String(500)),
            sa.Column("penetrating_system", sa.String(40), nullable=False, server_default="other"),
            sa.Column("shape", sa.String(10), nullable=False, server_default="rect"),
            sa.Column("width_mm", sa.Numeric(10, 1)),
            sa.Column("height_mm", sa.Numeric(10, 1)),
            sa.Column("diameter_mm", sa.Numeric(10, 1)),
            sa.Column("clearance_mm", sa.Numeric(10, 1)),
            sa.Column("fire_rating_required", sa.String(60)),
            sa.Column("seal_system", sa.String(200)),
            sa.Column("sleeve_required", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("firestop_required", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("level", sa.String(255)),
            sa.Column("elevation_m", sa.Numeric(12, 3)),
            sa.Column("x", sa.Float()),
            sa.Column("y", sa.Float()),
            sa.Column("z", sa.Float()),
            sa.Column("document_id", sa.String(36)),
            sa.Column("page", sa.Integer()),
            sa.Column("sheet_x", sa.Float()),
            sa.Column("sheet_y", sa.Float()),
            sa.Column("source_kind", sa.String(20), nullable=False, server_default="manual"),
            sa.Column("source_id", sa.String(64)),
            sa.Column("clash_result_id", sa.String(36)),
            sa.Column("clash_issue_id", sa.String(36)),
            sa.Column("clash_signature_hash", sa.String(40)),
            sa.Column("clash_resolved_run_id", sa.String(36)),
            sa.Column("clash_resolved_at", sa.DateTime(timezone=True)),
            sa.Column("reviewer_id", sa.String(36)),
            sa.Column("due_date", sa.Date()),
            sa.Column("submitted_at", sa.DateTime(timezone=True)),
            sa.Column("decided_at", sa.DateTime(timezone=True)),
            sa.Column("decided_by", sa.String(36)),
            sa.Column("decision_note", sa.Text()),
            sa.Column("built_at", sa.DateTime(timezone=True)),
            sa.Column("verified_at", sa.DateTime(timezone=True)),
            sa.Column("verified_by", sa.String(36)),
            sa.Column("inspection_id", sa.String(36)),
            sa.Column("punch_item_id", sa.String(36)),
            sa.Column("revision", sa.Integer(), nullable=False, server_default=sa.text("0")),
            sa.Column("history", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("created_by", sa.String(36)),
            sa.Column("metadata", sa.JSON(), nullable=False, server_default="{}"),
            sa.UniqueConstraint("project_id", "seq", name="uq_oe_openings_request_project_seq"),
        )
        for name, cols in (
            ("ix_oe_openings_request_project_id", ["project_id"]),
            ("ix_oe_openings_request_project_status", ["project_id", "status"]),
            ("ix_oe_openings_request_clash_issue", ["clash_issue_id"]),
            ("ix_oe_openings_request_source", ["source_kind", "source_id"]),
            ("ix_oe_openings_request_host_stable_id", ["host_stable_id"]),
            ("ix_oe_openings_request_level", ["level"]),
            ("ix_oe_openings_request_document_id", ["document_id"]),
            ("ix_oe_openings_request_reviewer_id", ["reviewer_id"]),
        ):
            op.create_index(name, _REQ, cols)
    if _SET not in existing:
        op.create_table(
            _SET,
            *_base(),
            sa.Column(
                "project_id",
                sa.String(36),
                sa.ForeignKey("oe_projects_project.id", ondelete="CASCADE"),
                nullable=False,
                unique=True,
            ),
            sa.Column("number_prefix", sa.String(16), nullable=False, server_default="OPN"),
            sa.Column("preset", sa.String(16)),
            sa.Column("fire_rating_classes", sa.JSON()),
            sa.Column("seal_systems", sa.JSON()),
            sa.Column("review_days", sa.Integer(), nullable=False, server_default=sa.text("10")),
        )


def downgrade() -> None:
    existing = set(sa.inspect(op.get_bind()).get_table_names())
    if _SET in existing:
        op.drop_table(_SET)
    if _REQ in existing:
        op.drop_table(_REQ)
