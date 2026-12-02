# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Federation as a coordination workspace: versions, per-member pin and look.

* ``oe_bim_federation.version_number`` - latest saved composition number.
* ``oe_bim_federation_model``: ``opacity``, ``pin_mode``, ``cde_container_id``,
  ``cde_revision_id``, ``cde_revision_code``, ``update_notice``.
* ``oe_bim_federation_version`` - immutable saved compositions.
* ``oe_clash_run.federation_id`` - the federation a run was launched from.

Strictly additive and idempotent (inspector-guarded). Must be RUN, not
stamped: ``create_all`` never adds columns to existing tables.

Revision ID: cde_n6_federation_workspace
Revises: vqlk01_quantity_link_inherit
Create Date: 2026-12-01
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "cde_n6_federation_workspace"
down_revision: str | Sequence[str] | None = "vqlk01_quantity_link_inherit"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _columns(inspector: sa.engine.reflection.Inspector, table: str) -> set[str]:
    if table not in inspector.get_table_names():
        return set()
    return {c["name"] for c in inspector.get_columns(table)}


def _add(table: str, column: sa.Column) -> None:
    inspector = sa.inspect(op.get_bind())
    cols = _columns(inspector, table)
    if cols and column.name not in cols:
        op.add_column(table, column)


def upgrade() -> None:
    _add(
        "oe_bim_federation",
        sa.Column("version_number", sa.Integer(), nullable=False, server_default="0"),
    )
    member = "oe_bim_federation_model"
    _add(member, sa.Column("opacity", sa.Float(), nullable=False, server_default="1.0"))
    _add(member, sa.Column("pin_mode", sa.String(10), nullable=False, server_default="pinned"))
    _add(member, sa.Column("cde_container_id", sa.String(36), nullable=True))
    _add(member, sa.Column("cde_revision_id", sa.String(36), nullable=True))
    _add(member, sa.Column("cde_revision_code", sa.String(20), nullable=True))
    _add(member, sa.Column("update_notice", sa.JSON(), nullable=True))

    inspector = sa.inspect(op.get_bind())
    if member in inspector.get_table_names():
        existing = {i["name"] for i in inspector.get_indexes(member)}
        if "ix_oe_bim_federation_model_cde_container_id" not in existing:
            op.create_index("ix_oe_bim_federation_model_cde_container_id", member, ["cde_container_id"])

    if "oe_bim_federation_version" not in inspector.get_table_names():
        op.create_table(
            "oe_bim_federation_version",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column(
                "federation_id",
                sa.String(36),
                sa.ForeignKey("oe_bim_federation.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("version_number", sa.Integer(), nullable=False),
            sa.Column("label", sa.String(255), nullable=True),
            sa.Column("note", sa.Text(), nullable=True),
            sa.Column("created_by", sa.String(36), nullable=True),
            sa.Column("composition", sa.JSON(), nullable=False, server_default="{}"),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("federation_id", "version_number", name="uq_bim_federation_version_number"),
        )
        op.create_index("ix_bim_federation_version_fed", "oe_bim_federation_version", ["federation_id"])

    _add("oe_clash_run", sa.Column("federation_id", sa.String(36), nullable=True))
    inspector = sa.inspect(op.get_bind())
    if "oe_clash_run" in inspector.get_table_names():
        existing = {i["name"] for i in inspector.get_indexes("oe_clash_run")}
        if "ix_oe_clash_run_federation_id" not in existing:
            op.create_index("ix_oe_clash_run_federation_id", "oe_clash_run", ["federation_id"])


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if "oe_clash_run" in inspector.get_table_names():
        op.drop_index("ix_oe_clash_run_federation_id", table_name="oe_clash_run")
        op.drop_column("oe_clash_run", "federation_id")
    if "oe_bim_federation_version" in inspector.get_table_names():
        op.drop_table("oe_bim_federation_version")
    member = "oe_bim_federation_model"
    op.drop_index("ix_oe_bim_federation_model_cde_container_id", table_name=member)
    for col in (
        "update_notice",
        "cde_revision_code",
        "cde_revision_id",
        "cde_container_id",
        "pin_mode",
        "opacity",
    ):
        op.drop_column(member, col)
    op.drop_column("oe_bim_federation", "version_number")
