# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Norms registry: documents, clauses with a generated full-text vector, applicability, links, import drafts.

Creates five tables. ``oe_norms_registry_clause.search_vector`` is a stored
generated ``tsvector`` built from the same expression the ORM model declares
(``SEARCH_VECTOR_SQL``), indexed with GIN. A trigram index on clause numbers is
added best-effort inside a savepoint: a cluster without ``pg_trgm`` keeps
working and the search falls back to exact and prefix number matching.

Idempotent: every table and index is guarded, so a database built by
``create_all`` and stamped is left as it is.

Revision ID: cde_n14_norms_registry
Revises: cde_n13_project_skills
Create Date: 2026-12-01
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# Frozen copy of the model's expression: a migration must not change when the model does.
SEARCH_VECTOR_SQL = "setweight(to_tsvector((CASE language WHEN 'da' THEN 'danish'::regconfig WHEN 'de' THEN 'german'::regconfig WHEN 'en' THEN 'english'::regconfig WHEN 'es' THEN 'spanish'::regconfig WHEN 'fi' THEN 'finnish'::regconfig WHEN 'fr' THEN 'french'::regconfig WHEN 'hu' THEN 'hungarian'::regconfig WHEN 'it' THEN 'italian'::regconfig WHEN 'nl' THEN 'dutch'::regconfig WHEN 'no' THEN 'norwegian'::regconfig WHEN 'pt' THEN 'portuguese'::regconfig WHEN 'ro' THEN 'romanian'::regconfig WHEN 'ru' THEN 'russian'::regconfig WHEN 'sv' THEN 'swedish'::regconfig WHEN 'tr' THEN 'turkish'::regconfig ELSE 'simple'::regconfig END), coalesce(number, '') || ' ' || coalesce(title, '')), 'A') || setweight(to_tsvector((CASE language WHEN 'da' THEN 'danish'::regconfig WHEN 'de' THEN 'german'::regconfig WHEN 'en' THEN 'english'::regconfig WHEN 'es' THEN 'spanish'::regconfig WHEN 'fi' THEN 'finnish'::regconfig WHEN 'fr' THEN 'french'::regconfig WHEN 'hu' THEN 'hungarian'::regconfig WHEN 'it' THEN 'italian'::regconfig WHEN 'nl' THEN 'dutch'::regconfig WHEN 'no' THEN 'norwegian'::regconfig WHEN 'pt' THEN 'portuguese'::regconfig WHEN 'ro' THEN 'romanian'::regconfig WHEN 'ru' THEN 'russian'::regconfig WHEN 'sv' THEN 'swedish'::regconfig WHEN 'tr' THEN 'turkish'::regconfig ELSE 'simple'::regconfig END), coalesce(summary, '') || ' ' || coalesce(body, '')), 'B') || setweight(to_tsvector('simple'::regconfig, translate(lower(coalesce(number, '') || ' ' || coalesce(title, '')), 'àáâãäåçèéêëìíîïñòóôõöùúûüýÿāăąćĉċčďēĕėęěĝğġģĥĩīĭįĵķĺļľńņňōŏőŕŗřśŝşšţťũūŭůűųŵŷźżžơưǎǐǒǔǖǘǚǜǟǡǣǧǩǫǭǯǰǵǹǻǽǿȁȃȅȇȉȋȍȏȑȓȕȗșțȟȧȩȫȭȯȱȳ', 'aaaaaaceeeeiiiinooooouuuuyyaaaccccdeeeeegggghiiiijklllnnnooorrrssssttuuuuuuwyzzzouaiouuuuuaaægkooʒjgnaæøaaeeiioorruusthaeooooy')), 'A') || setweight(to_tsvector('simple'::regconfig, translate(lower(coalesce(summary, '') || ' ' || coalesce(body, '')), 'àáâãäåçèéêëìíîïñòóôõöùúûüýÿāăąćĉċčďēĕėęěĝğġģĥĩīĭįĵķĺļľńņňōŏőŕŗřśŝşšţťũūŭůűųŵŷźżžơưǎǐǒǔǖǘǚǜǟǡǣǧǩǫǭǯǰǵǹǻǽǿȁȃȅȇȉȋȍȏȑȓȕȗșțȟȧȩȫȭȯȱȳ', 'aaaaaaceeeeiiiinooooouuuuyyaaaccccdeeeeegggghiiiijklllnnnooorrrssssttuuuuuuwyzzzouaiouuuuuaaægkooʒjgnaæøaaeeiioorruusthaeooooy')), 'C')"

revision: str = "cde_n14_norms_registry"
down_revision: str | Sequence[str] | None = "cde_n13_project_skills"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_DOC = "oe_norms_registry_document"
_CLAUSE = "oe_norms_registry_clause"
_SEL = "oe_norms_registry_project_selection"
_LINK = "oe_norms_registry_clause_link"
_DRAFT = "oe_norms_registry_import_draft"
_TRGM_INDEX = "ix_oe_norms_registry_clause_number_trgm"


def _base_columns() -> list[sa.Column]:
    return [
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
    ]


def _tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def upgrade() -> None:
    existing = _tables()
    if _DOC not in existing:
        op.create_table(
            _DOC,
            *_base_columns(),
            sa.Column("tenant_id", sa.String(36), nullable=True, index=True),
            sa.Column("country", sa.String(8), nullable=False, index=True),
            sa.Column("jurisdiction", sa.String(120), nullable=False, server_default=""),
            sa.Column("issuing_body", sa.String(255), nullable=False, server_default=""),
            sa.Column("code", sa.String(120), nullable=False),
            sa.Column("title", sa.String(1000), nullable=False),
            sa.Column("edition", sa.String(60), nullable=False, server_default=""),
            sa.Column("effective_from", sa.Date(), nullable=True),
            sa.Column("effective_to", sa.Date(), nullable=True),
            sa.Column("status", sa.String(20), nullable=False, server_default="current", index=True),
            sa.Column(
                "superseded_by_id", sa.String(36), sa.ForeignKey(f"{_DOC}.id", ondelete="SET NULL"), nullable=True
            ),
            sa.Column("language", sa.String(8), nullable=False, server_default="en"),
            sa.Column("licence_mode", sa.String(20), nullable=False, server_default="reference"),
            sa.Column("licence_note", sa.Text(), nullable=False, server_default=""),
            sa.Column("source_url", sa.String(1000), nullable=False, server_default=""),
            sa.Column("disciplines", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("preset_key", sa.String(60), nullable=True, index=True),
            sa.Column("verification", sa.String(20), nullable=False, server_default="verified"),
            sa.Column("created_by", sa.String(36), nullable=True),
            sa.UniqueConstraint("tenant_id", "code", "edition", name="uq_oe_norms_registry_document_code_edition"),
        )
        op.create_index("ix_oe_norms_registry_document_country_status", _DOC, ["country", "status"])
    if _CLAUSE not in existing:
        op.create_table(
            _CLAUSE,
            *_base_columns(),
            sa.Column("document_id", sa.String(36), sa.ForeignKey(f"{_DOC}.id", ondelete="CASCADE"), nullable=False),
            sa.Column("parent_id", sa.String(36), sa.ForeignKey(f"{_CLAUSE}.id", ondelete="SET NULL"), nullable=True),
            sa.Column("number", sa.String(60), nullable=False),
            sa.Column("sort_key", sa.String(200), nullable=False, server_default=""),
            sa.Column("depth", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("title", sa.String(1000), nullable=False, server_default=""),
            sa.Column("body", sa.Text(), nullable=True),
            sa.Column("summary", sa.Text(), nullable=True),
            sa.Column("language", sa.String(8), nullable=False, server_default="en"),
            sa.Column("tables_refs", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("figures_refs", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("tags", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("discipline", sa.String(60), nullable=False, server_default=""),
            sa.Column("search_vector", postgresql.TSVECTOR(), sa.Computed(SEARCH_VECTOR_SQL, persisted=True)),
            sa.UniqueConstraint("document_id", "number", name="uq_oe_norms_registry_clause_doc_number"),
        )
        op.create_index("ix_oe_norms_registry_clause_document_id", _CLAUSE, ["document_id"])
        op.create_index("ix_oe_norms_registry_clause_parent_id", _CLAUSE, ["parent_id"])
        op.create_index("ix_oe_norms_registry_clause_doc_sort", _CLAUSE, ["document_id", "sort_key"])
        op.create_index("ix_oe_norms_registry_clause_search", _CLAUSE, ["search_vector"], postgresql_using="gin")
    if _SEL not in existing:
        op.create_table(
            _SEL,
            *_base_columns(),
            sa.Column(
                "project_id", sa.String(36), sa.ForeignKey("oe_projects_project.id", ondelete="CASCADE"), nullable=False
            ),
            sa.Column("kind", sa.String(20), nullable=False),
            sa.Column("country", sa.String(8), nullable=False, server_default=""),
            sa.Column("jurisdiction", sa.String(120), nullable=False, server_default=""),
            sa.Column("document_id", sa.String(36), sa.ForeignKey(f"{_DOC}.id", ondelete="CASCADE"), nullable=True),
            sa.Column("mode", sa.String(10), nullable=False, server_default="include"),
            sa.Column("created_by", sa.String(36), nullable=True),
        )
        op.create_index("ix_oe_norms_registry_selection_project", _SEL, ["project_id", "kind"])
    if _LINK not in existing:
        op.create_table(
            _LINK,
            *_base_columns(),
            sa.Column("clause_id", sa.String(36), sa.ForeignKey(f"{_CLAUSE}.id", ondelete="CASCADE"), nullable=False),
            sa.Column(
                "project_id", sa.String(36), sa.ForeignKey("oe_projects_project.id", ondelete="CASCADE"), nullable=True
            ),
            sa.Column("target_kind", sa.String(64), nullable=False),
            sa.Column("target_id", sa.String(36), nullable=False),
            sa.Column("relation", sa.String(30), nullable=False, server_default="cites"),
            sa.Column("note", sa.Text(), nullable=False, server_default=""),
            sa.Column("created_by", sa.String(36), nullable=True),
            sa.UniqueConstraint("clause_id", "target_kind", "target_id", name="uq_oe_norms_registry_link"),
        )
        op.create_index("ix_oe_norms_registry_clause_link_clause_id", _LINK, ["clause_id"])
        op.create_index("ix_oe_norms_registry_clause_link_project_id", _LINK, ["project_id"])
        op.create_index("ix_oe_norms_registry_link_target", _LINK, ["target_kind", "target_id"])
    if _DRAFT not in existing:
        op.create_table(
            _DRAFT,
            *_base_columns(),
            sa.Column("tenant_id", sa.String(36), nullable=True, index=True),
            sa.Column("source_filename", sa.String(500), nullable=False, server_default=""),
            sa.Column("payload", sa.JSON(), nullable=False, server_default="{}"),
            sa.Column("confidence", sa.Float(), nullable=False, server_default="0"),
            sa.Column("engine", sa.String(30), nullable=False, server_default="heuristic"),
            sa.Column("status", sa.String(20), nullable=False, server_default="pending", index=True),
            sa.Column("created_by", sa.String(36), nullable=True),
            sa.Column("reviewed_by", sa.String(36), nullable=True),
            sa.Column("reviewed_at", sa.String(40), nullable=True),
            sa.Column("review_note", sa.Text(), nullable=True),
            sa.Column("applied_record_id", sa.String(36), nullable=True),
        )
    _trigram_index()


def _trigram_index() -> None:
    bind = op.get_bind()
    savepoint = bind.begin_nested()
    try:
        bind.execute(sa.text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
        bind.execute(sa.text(f"CREATE INDEX IF NOT EXISTS {_TRGM_INDEX} ON {_CLAUSE} USING gin (number gin_trgm_ops)"))
    except Exception:  # noqa: BLE001 - a cluster without pg_trgm keeps exact and prefix number search
        savepoint.rollback()
        return
    savepoint.commit()


def downgrade() -> None:
    op.execute(f"DROP INDEX IF EXISTS {_TRGM_INDEX}")
    existing = _tables()
    for table in (_DRAFT, _LINK, _SEL, _CLAUSE, _DOC):
        if table in existing:
            op.drop_table(table)
