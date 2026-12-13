"""The SQLite shim drops PostgreSQL-only Computed columns of the norms registry, not of other tables."""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import sqlite
from sqlalchemy.schema import CreateTable

from app.modules.norms_registry import models  # noqa: F401  (registers the SQLite compile hooks)


def _ddl(table: sa.Table) -> str:
    return str(CreateTable(table).compile(dialect=sqlite.dialect()))


def test_foreign_table_keeps_its_computed_column() -> None:
    t = sa.Table(
        "other_table",
        sa.MetaData(),
        sa.Column("a", sa.Integer),
        sa.Column("b", sa.Integer, sa.Computed("a * 2", persisted=True)),
    )
    assert "GENERATED ALWAYS AS (a * 2) STORED" in _ddl(t)


def test_norms_registry_table_still_loses_its_postgres_expression() -> None:
    ddl = _ddl(models.NormClause.__table__)
    assert "GENERATED" not in ddl and "to_tsvector" not in ddl
