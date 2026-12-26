# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The named-taxes revision fills existing documents with an empty list, runs twice and can be undone."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from tests._pg import transactional_session

_PATH = Path(__file__).resolve().parents[2] / "alembic/versions/v212a_named_sales_taxes.py"
_TABLES = ("oe_offers_offer", "oe_finance_invoice")


def _load():
    spec = importlib.util.spec_from_file_location("named_sales_taxes_migration", _PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _walk(connection, monkeypatch) -> None:
    migration = _load()
    monkeypatch.setattr(migration, "op", Operations(MigrationContext.configure(connection)))

    def column(table: str):
        return {c["name"]: c for c in sa.inspect(connection).get_columns(table)}.get("tax_components")

    migration.downgrade()
    migration.downgrade()
    assert all(column(table) is None for table in _TABLES)
    migration.upgrade()
    migration.upgrade()
    for table in _TABLES:
        assert column(table)["nullable"] is False
        assert "[]" in str(column(table)["default"])


def test_a_stored_document_gets_an_empty_list(monkeypatch) -> None:
    engine = sa.create_engine("sqlite://")
    with engine.begin() as connection:
        for table in _TABLES:
            connection.execute(sa.text(f"CREATE TABLE {table} (id INTEGER PRIMARY KEY)"))
            connection.execute(sa.text(f"INSERT INTO {table} (id) VALUES (1)"))
        _walk(connection, monkeypatch)
        for table in _TABLES:
            assert connection.execute(sa.text(f"SELECT tax_components FROM {table}")).scalar_one() == "[]"


@pytest.mark.asyncio
async def test_the_revision_runs_on_postgres(monkeypatch) -> None:
    async with transactional_session() as session:
        connection = await session.connection()
        await connection.run_sync(lambda sync: _walk(sync, monkeypatch))
