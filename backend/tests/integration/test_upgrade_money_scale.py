# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Upgrading a 21.1 install widens every money column to NUMERIC(20, 4) without changing a stored amount.

A fresh install is built by ``create_all``; an upgraded one has the NUMERIC(18, 2)
money columns of 21.1 widened by ``vmon01_money_scale3``. Both must agree on the
type of every bare ``MoneyType()`` column, existing amounts (up to the largest an
18, 2 column holds) must read back equal, and downgrade plus a second upgrade
must be clean.
"""

from __future__ import annotations

import importlib.util
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from tests._pg import transactional_session

_VERSIONS = Path(__file__).resolve().parents[2] / "alembic/versions"
_PROBE = "money_scale_upgrade_probe"
_AMOUNTS = (Decimal("9999999999999999.99"), Decimal("-9999999999999999.99"), Decimal("1250.13"), Decimal("0.01"))


def _load(name: str) -> Any:
    spec = importlib.util.spec_from_file_location(f"upgrade_{name}", _VERSIONS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _shapes(connection: sa.Connection, columns: dict[str, tuple[str, ...]]) -> dict[tuple[str, str], tuple]:
    rows = connection.execute(
        sa.text(
            "SELECT table_name, column_name, numeric_precision, numeric_scale FROM information_schema.columns "
            "WHERE table_schema = current_schema()"
        )
    ).all()
    wanted = {(t, c) for t, cs in columns.items() for c in cs}
    return {(t, c): (p, s) for t, c, p, s in rows if (t, c) in wanted}


@pytest.mark.asyncio
async def test_upgraded_21_1_money_columns_match_a_fresh_install_and_keep_every_amount(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    migration = _load("vmon01_money_scale3")
    assert migration.down_revision == "vres04_levelling_scenario"
    from app.core.db_types import MoneyType
    from app.database import Base

    declared = {
        t.name: tuple(c.name for c in t.columns if isinstance(c.type, MoneyType) and c.type.currency_scaled)
        for t in Base.metadata.tables.values()
    }
    declared = {t: cs for t, cs in declared.items() if cs}

    async with transactional_session(disable_fks=True) as session:

        def run(sync_session) -> None:
            connection = sync_session.connection()
            monkeypatch.setattr(migration, "op", Operations(MigrationContext.configure(connection)))
            # The migration names exactly the columns the models declare as bare money.
            assert {t: set(cs) for t, cs in migration._MONEY_COLUMNS.items()} == {
                t: set(cs) for t, cs in declared.items()
            }
            fresh = _shapes(connection, declared)
            assert fresh and set(fresh.values()) == {(20, 4)}, fresh

            # Back to the 21.1 schema, plus a probe holding the extremes an 18, 2 column stores.
            migration.downgrade()
            assert set(_shapes(connection, declared).values()) == {(18, 2)}
            connection.execute(sa.text(f"CREATE TABLE {_PROBE} (id int PRIMARY KEY, amount NUMERIC(18, 2))"))
            for i, amount in enumerate(_AMOUNTS):
                connection.execute(sa.text(f"INSERT INTO {_PROBE} VALUES (:i, :a)"), {"i": i, "a": amount})
            monkeypatch.setitem(migration._MONEY_COLUMNS, _PROBE, ("amount",))

            for _ in range(2):  # the second pass is a no-op
                migration.upgrade()
            assert _shapes(connection, declared) == fresh
            got = connection.execute(sa.text(f"SELECT amount FROM {_PROBE} ORDER BY id")).scalars().all()
            assert got == list(_AMOUNTS)
            assert [format(MoneyType().process_result_value(v, None), "f") for v in got] == [
                format(a, "f") for a in _AMOUNTS
            ]

            # A fils written after the upgrade survives; downgrade rounds it, upgrade is clean again.
            connection.execute(sa.text(f"UPDATE {_PROBE} SET amount = 1250.125 WHERE id = 2"))
            migration.downgrade()
            assert connection.execute(sa.text(f"SELECT amount FROM {_PROBE} WHERE id = 2")).scalar_one() == Decimal(
                "1250.13"
            )
            migration.upgrade()
            assert _shapes(connection, declared) == fresh

        await session.run_sync(run)
