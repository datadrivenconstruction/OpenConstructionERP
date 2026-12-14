# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Norms registry ORM models.

* :class:`NormDocument` - one building code, standard or regulation edition.
* :class:`NormClause` - one numbered clause of a document, with a generated
  full-text vector (``search_vector``) indexed by GIN.
* :class:`ProjectNormSelection` - which norm sets apply to a project
  (whole countries/regions, plus documents added or excluded by hand).
* :class:`NormClauseLink` - polymorphic ``(target_kind, target_id)`` link from
  a clause to any record (NCR, inspection, instruction, requirement, rule).
* :class:`NormImportDraft` - a split of an uploaded PDF/DOCX waiting for a
  person to confirm it, mirroring the ``AgentDraft`` review pattern.

The vector expression lives in :data:`SEARCH_VECTOR_SQL` and is reused
verbatim by the migration, because the schema is built by ``create_all`` on
embedded installs and by Alembic elsewhere: both must agree.
"""

from __future__ import annotations

import uuid
from datetime import date
from typing import Any

from sqlalchemy import (
    JSON,
    Computed,
    Date,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import TSVECTOR
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Mapped, mapped_column

from app.core.text_search import FOLD_FROM, FOLD_TO
from app.database import GUID, Base

#: ISO 639-1 language -> built-in PostgreSQL text search configuration.
#: Every other language (Kazakh, Arabic, Chinese, ...) indexes with ``simple``.
LANGUAGE_CONFIGS: dict[str, str] = {
    "da": "danish",
    "de": "german",
    "en": "english",
    "es": "spanish",
    "fi": "finnish",
    "fr": "french",
    "hu": "hungarian",
    "it": "italian",
    "nl": "dutch",
    "no": "norwegian",
    "pt": "portuguese",
    "ro": "romanian",
    "ru": "russian",
    "sv": "swedish",
    "tr": "turkish",
}


def _config_case(column: str) -> str:
    whens = " ".join(f"WHEN '{lang}' THEN '{cfg}'::regconfig" for lang, cfg in LANGUAGE_CONFIGS.items())
    return f"(CASE {column} {whens} ELSE 'simple'::regconfig END)"


def _fold(expr: str) -> str:
    return f"translate(lower({expr}), '{FOLD_FROM}', '{FOLD_TO}')"


_HEAD = "coalesce(number, '') || ' ' || coalesce(title, '')"
_BODY = "coalesce(summary, '') || ' ' || coalesce(body, '')"

#: Stemmed vector in the clause's own language (title weighted A, body B)
#: plus an accent-folded ``simple`` vector so any language still matches.
SEARCH_VECTOR_SQL = (
    f"setweight(to_tsvector({_config_case('language')}, {_HEAD}), 'A') || "
    f"setweight(to_tsvector({_config_case('language')}, {_BODY}), 'B') || "
    f"setweight(to_tsvector('simple'::regconfig, {_fold(_HEAD)}), 'A') || "
    f"setweight(to_tsvector('simple'::regconfig, {_fold(_BODY)}), 'C')"
)

DOCUMENT_STATUSES = ("current", "superseded", "withdrawn")
LICENCE_MODES = ("full_text", "summary", "reference")


# Metadata-only SQLite engines (schema probes) cannot parse the PostgreSQL expression; the column stays plain there.
@compiles(TSVECTOR, "sqlite")
def _tsvector_sqlite(_type: TSVECTOR, _compiler: Any, **_kw: Any) -> str:
    return "TEXT"


@compiles(Computed, "sqlite")
def _computed_sqlite(computed: Computed, compiler: Any, **_kw: Any) -> str:
    # Only this registry's PostgreSQL-only expression is dropped; any other table keeps a standard generated column.
    table = getattr(getattr(computed, "column", None), "table", None)
    if getattr(table, "name", "").startswith("oe_norms_registry_"):
        return ""
    sqltext = compiler.sql_compiler.process(computed.sqltext, include_table=False, literal_binds=True)
    suffix = "" if computed.persisted is None else (" STORED" if computed.persisted else " VIRTUAL")
    return f"GENERATED ALWAYS AS ({sqltext}){suffix}"


class NormDocument(Base):
    """One edition of a building code, standard or regulation."""

    __tablename__ = "oe_norms_registry_document"
    __table_args__ = (
        UniqueConstraint("tenant_id", "code", "edition", name="uq_oe_norms_registry_document_code_edition"),
        Index("ix_oe_norms_registry_document_country_status", "country", "status"),
    )

    #: NULL = shipped preset visible to every tenant.
    tenant_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    country: Mapped[str] = mapped_column(String(8), nullable=False, index=True)
    jurisdiction: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    issuing_body: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    code: Mapped[str] = mapped_column(String(120), nullable=False)
    title: Mapped[str] = mapped_column(String(1000), nullable=False)
    edition: Mapped[str] = mapped_column(String(60), nullable=False, default="")
    effective_from: Mapped[date | None] = mapped_column(Date, nullable=True)
    effective_to: Mapped[date | None] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="current", index=True)
    superseded_by_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("oe_norms_registry_document.id", ondelete="SET NULL"), nullable=True
    )
    language: Mapped[str] = mapped_column(String(8), nullable=False, default="en")
    licence_mode: Mapped[str] = mapped_column(String(20), nullable=False, default="reference")
    licence_note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    source_url: Mapped[str] = mapped_column(String(1000), nullable=False, default="")
    disciplines: Mapped[list] = mapped_column(JSON, nullable=False, default=list)  # type: ignore[type-arg]
    preset_key: Mapped[str | None] = mapped_column(String(60), nullable=True, index=True)
    #: ``verified`` or ``to_verify`` (seed data not yet checked against the source).
    verification: Mapped[str] = mapped_column(String(20), nullable=False, default="verified")
    created_by: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True)


class NormClause(Base):
    """One numbered clause; ``sort_key`` orders 5.2.10 after 5.2.3 and annexes last."""

    __tablename__ = "oe_norms_registry_clause"
    __table_args__ = (
        UniqueConstraint("document_id", "number", name="uq_oe_norms_registry_clause_doc_number"),
        Index("ix_oe_norms_registry_clause_doc_sort", "document_id", "sort_key"),
        Index("ix_oe_norms_registry_clause_search", "search_vector", postgresql_using="gin"),
    )

    document_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("oe_norms_registry_document.id", ondelete="CASCADE"), nullable=False, index=True
    )
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("oe_norms_registry_clause.id", ondelete="SET NULL"), nullable=True, index=True
    )
    number: Mapped[str] = mapped_column(String(60), nullable=False)
    sort_key: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    depth: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    title: Mapped[str] = mapped_column(String(1000), nullable=False, default="")
    #: Full text, only when the document's licence allows storing it.
    body: Mapped[str | None] = mapped_column(Text, nullable=True)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: Denormalised from the document: a generated column cannot join.
    language: Mapped[str] = mapped_column(String(8), nullable=False, default="en")
    tables_refs: Mapped[list] = mapped_column(JSON, nullable=False, default=list)  # type: ignore[type-arg]
    figures_refs: Mapped[list] = mapped_column(JSON, nullable=False, default=list)  # type: ignore[type-arg]
    tags: Mapped[list] = mapped_column(JSON, nullable=False, default=list)  # type: ignore[type-arg]
    discipline: Mapped[str] = mapped_column(String(60), nullable=False, default="")
    search_vector: Mapped[str | None] = mapped_column(TSVECTOR, Computed(SEARCH_VECTOR_SQL, persisted=True))


class ProjectNormSelection(Base):
    """One applicability row: a whole country/region, or one document included or excluded."""

    __tablename__ = "oe_norms_registry_project_selection"
    __table_args__ = (Index("ix_oe_norms_registry_selection_project", "project_id", "kind"),)

    project_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("oe_projects_project.id", ondelete="CASCADE"), nullable=False
    )
    #: ``country`` (every document of country/region) or ``document``.
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    country: Mapped[str] = mapped_column(String(8), nullable=False, default="")
    jurisdiction: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    document_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("oe_norms_registry_document.id", ondelete="CASCADE"), nullable=True
    )
    #: ``include`` or ``exclude`` (exclude only applies to ``document`` rows).
    mode: Mapped[str] = mapped_column(String(10), nullable=False, default="include")
    created_by: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True)


class NormClauseLink(Base):
    """A clause cited by a record of another module, polymorphic like approval routes."""

    __tablename__ = "oe_norms_registry_clause_link"
    __table_args__ = (
        UniqueConstraint("clause_id", "target_kind", "target_id", name="uq_oe_norms_registry_link"),
        Index("ix_oe_norms_registry_link_target", "target_kind", "target_id"),
    )

    clause_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("oe_norms_registry_clause.id", ondelete="CASCADE"), nullable=False, index=True
    )
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("oe_projects_project.id", ondelete="CASCADE"), nullable=True, index=True
    )
    target_kind: Mapped[str] = mapped_column(String(64), nullable=False)
    target_id: Mapped[uuid.UUID] = mapped_column(GUID(), nullable=False)
    relation: Mapped[str] = mapped_column(String(30), nullable=False, default="cites")
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_by: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True)


class NormImportDraft(Base):
    """A proposed document split; nothing is stored as norms until a person accepts it."""

    __tablename__ = "oe_norms_registry_import_draft"

    tenant_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    source_filename: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    #: ``{"document": {...}, "clauses": [{number, title, body, confidence, ...}]}``
    payload: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)  # type: ignore[type-arg]
    confidence: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    #: ``heuristic`` today; an optional AI pass may refine it later.
    engine: Mapped[str] = mapped_column(String(30), nullable=False, default="heuristic")
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending", index=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True)
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True)
    reviewed_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    review_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    applied_record_id: Mapped[str | None] = mapped_column(String(36), nullable=True)


__all__ = [
    "DOCUMENT_STATUSES",
    "LANGUAGE_CONFIGS",
    "LICENCE_MODES",
    "SEARCH_VECTOR_SQL",
    "NormClause",
    "NormClauseLink",
    "NormDocument",
    "NormImportDraft",
    "ProjectNormSelection",
]
