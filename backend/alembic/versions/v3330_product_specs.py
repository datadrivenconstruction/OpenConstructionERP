# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""product specs: placeholder products, candidates, approval history.

Four tables for the product-spec module: the spec itself, the catalogue items
proposed for it, the BOQ positions it prices, and an append-only event history
so a supplier change after approval never rewrites what was approved before.

Ids are ``String(36)`` (the ORM ``GUID`` type is ``VARCHAR(36)`` on every
dialect); money is ``NUMERIC(18, 4)`` like the catalogue's unit prices. The
indexes ``app.core.pg_optimizations`` adds on the ``create_all`` path are
declared here too, so an upgraded install matches a fresh one.

It also adds ``kind`` to allowance drawdowns: a cheaper approved product hands
money back as a positive ``release`` row instead of a negative drawdown. Every
existing row is a drawdown, which the server default records.

Nothing is backfilled: there is no earlier record of product approvals.
Idempotent: every step is guarded by the inspector.

Revision ID: v3330_product_specs
Revises: vai13
Create Date: 2026-12-12
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "v3330_product_specs"
down_revision: Union[str, Sequence[str], None] = "vai13"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SPEC = "oe_product_specs_spec"
_CANDIDATE = "oe_product_specs_candidate"
_LINK = "oe_product_specs_position_link"
_EVENT = "oe_product_specs_event"
_EVIDENCE = "oe_product_specs_evidence"
_DRAWDOWN = "oe_allowances_drawdown"
_ID = sa.String(36)
_MONEY = sa.Numeric(18, 4)

_INDEXES: tuple[tuple[str, str, list[str]], ...] = (
    ("ix_oe_product_specs_spec_approved_item_id", _SPEC, ["approved_item_id"]),
    ("ix_oe_product_specs_spec_submittal_id", _SPEC, ["submittal_id"]),
    ("ix_oe_product_specs_spec_allowance_id", _SPEC, ["allowance_id"]),
    ("ix_oe_product_specs_spec_project_id_created_at", _SPEC, ["project_id", "created_at"]),
    ("ix_oe_product_specs_spec_project_id_status", _SPEC, ["project_id", "status"]),
    ("ix_oe_product_specs_candidate_spec_id", _CANDIDATE, ["spec_id"]),
    ("ix_oe_product_specs_candidate_catalog_item_id", _CANDIDATE, ["catalog_item_id"]),
    ("ix_oe_product_specs_position_link_spec_id", _LINK, ["spec_id"]),
    ("ix_oe_product_specs_position_link_boq_position_id", _LINK, ["boq_position_id"]),
    ("ix_oe_product_specs_event_spec_id", _EVENT, ["spec_id"]),
    ("ix_oe_product_specs_evidence_candidate_id", _EVIDENCE, ["candidate_id"]),
    ("ix_oe_product_specs_evidence_attachment_id", _EVIDENCE, ["attachment_id"]),
)


def _tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def _base_columns() -> list[sa.Column]:
    return [
        sa.Column("id", _ID, primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    ]


def upgrade() -> None:
    tables = _tables()
    if _SPEC not in tables:
        op.create_table(
            _SPEC,
            *_base_columns(),
            sa.Column("project_id", _ID, sa.ForeignKey("oe_projects_project.id", ondelete="CASCADE"), nullable=False),
            sa.Column("code", sa.String(64), nullable=False),
            sa.Column("name", sa.String(255), nullable=False),
            sa.Column("classification_ref", sa.String(64), nullable=True),
            sa.Column("spec_type", sa.String(30), nullable=False, server_default="performance"),
            sa.Column("unit", sa.String(20), nullable=False),
            sa.Column("required_params", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("benchmark_unit_rate", _MONEY, nullable=True),
            sa.Column("currency", sa.String(10), nullable=False, server_default=""),
            sa.Column("rate_source", sa.String(255), nullable=True),
            sa.Column("status", sa.String(20), nullable=False, server_default="placeholder"),
            sa.Column(
                "approved_item_id",
                _ID,
                sa.ForeignKey("oe_supplier_catalogs_catalog_item.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("approved_candidate_id", _ID, nullable=True),
            sa.Column("approved_unit_rate", _MONEY, nullable=True),
            sa.Column("approved_by", sa.String(36), nullable=True),
            sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("override_reason", sa.Text(), nullable=True),
            sa.Column(
                "submittal_id", _ID, sa.ForeignKey("oe_submittals_submittal.id", ondelete="SET NULL"), nullable=True
            ),
            sa.Column("notes", sa.Text(), nullable=True),
            sa.Column("created_by", sa.String(36), nullable=True),
            sa.Column(
                "allowance_id", _ID, sa.ForeignKey("oe_allowances_allowance.id", ondelete="SET NULL"), nullable=True
            ),
            sa.Column("derived_rules", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("client_approval", sa.String(20), nullable=True),
            sa.Column("client_approval_ref", sa.String(255), nullable=True),
            sa.UniqueConstraint("project_id", "code", name="uq_oe_product_specs_spec_project_code"),
        )
    if _CANDIDATE not in tables:
        op.create_table(
            _CANDIDATE,
            *_base_columns(),
            sa.Column("spec_id", _ID, sa.ForeignKey(f"{_SPEC}.id", ondelete="CASCADE"), nullable=False),
            sa.Column(
                "catalog_item_id",
                _ID,
                sa.ForeignKey("oe_supplier_catalogs_catalog_item.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("item_sku", sa.String(100), nullable=False, server_default=""),
            sa.Column("item_name", sa.String(255), nullable=False, server_default=""),
            sa.Column("unit_rate", _MONEY, nullable=True),
            sa.Column("currency", sa.String(10), nullable=False, server_default=""),
            sa.Column("compliance", sa.JSON(), nullable=False, server_default="{}"),
            sa.Column("confidence", sa.Numeric(4, 3), nullable=True),
            sa.Column("added_by", sa.String(36), nullable=True),
            sa.Column("decision", sa.String(20), nullable=False, server_default="pending"),
            sa.Column("decision_reason", sa.Text(), nullable=True),
            sa.Column("decided_by", sa.String(36), nullable=True),
            sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        )
    if _LINK not in tables:
        op.create_table(
            _LINK,
            *_base_columns(),
            sa.Column("spec_id", _ID, sa.ForeignKey(f"{_SPEC}.id", ondelete="CASCADE"), nullable=False),
            sa.Column("boq_position_id", _ID, sa.ForeignKey("oe_boq_position.id", ondelete="CASCADE"), nullable=False),
            sa.UniqueConstraint("spec_id", "boq_position_id", name="uq_oe_product_specs_link_spec_position"),
        )
    if _EVENT not in tables:
        op.create_table(
            _EVENT,
            *_base_columns(),
            sa.Column("spec_id", _ID, sa.ForeignKey(f"{_SPEC}.id", ondelete="CASCADE"), nullable=False),
            sa.Column("action", sa.String(40), nullable=False),
            sa.Column("from_item_id", _ID, nullable=True),
            sa.Column("to_item_id", _ID, nullable=True),
            sa.Column("unit_rate", _MONEY, nullable=True),
            sa.Column("reason", sa.Text(), nullable=True),
            sa.Column("actor_id", sa.String(36), nullable=True),
            sa.Column("payload", sa.JSON(), nullable=False, server_default="{}"),
        )
    if _EVIDENCE not in tables:
        op.create_table(
            _EVIDENCE,
            *_base_columns(),
            sa.Column("candidate_id", _ID, sa.ForeignKey(f"{_CANDIDATE}.id", ondelete="CASCADE"), nullable=False),
            sa.Column("evidence_type", sa.String(40), nullable=False),
            sa.Column("ref", sa.String(255), nullable=False, server_default=""),
            sa.Column("issuer", sa.String(255), nullable=True),
            sa.Column("valid_until", sa.Date(), nullable=True),
            sa.Column(
                "attachment_id",
                _ID,
                sa.ForeignKey("oe_supplier_catalogs_item_attachment.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("added_by", sa.String(36), nullable=True),
        )

    if _DRAWDOWN in tables:
        columns = {c["name"] for c in sa.inspect(op.get_bind()).get_columns(_DRAWDOWN)}
        if "kind" not in columns:
            op.add_column(_DRAWDOWN, sa.Column("kind", sa.String(10), nullable=False, server_default="drawdown"))

    inspector = sa.inspect(op.get_bind())
    existing: dict[str, set[str]] = {}
    for name, table, columns in _INDEXES:
        names = existing.setdefault(table, {ix["name"] for ix in inspector.get_indexes(table) if ix.get("name")})
        if name not in names:
            op.create_index(name, table, columns)
            names.add(name)


def downgrade() -> None:
    # Drops every recorded approval and supplier change; there is no other copy.
    tables = _tables()
    if _DRAWDOWN in tables:
        columns = {c["name"] for c in sa.inspect(op.get_bind()).get_columns(_DRAWDOWN)}
        if "kind" in columns:
            # The previous schema records a release as a negative drawdown; keep the drawn total.
            op.execute(sa.text(f"UPDATE {_DRAWDOWN} SET amount = -amount WHERE kind = 'release'"))
            op.drop_column(_DRAWDOWN, "kind")
    for table in (_EVIDENCE, _EVENT, _LINK, _CANDIDATE, _SPEC):
        if table in tables:
            op.drop_table(table)
