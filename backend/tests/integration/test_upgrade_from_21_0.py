# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Upgrading a 21.0 install (head ``vai13``) lands on the same schema a fresh 21.1 install gets.

A fresh install is built by ``create_all`` (plus the performance indexes of
``app.core.pg_optimizations``); an upgraded one by ``v3330_product_specs`` and
``vres04_levelling_scenario``. Both must agree on columns, nullability, types,
server defaults, indexes, unique constraints and foreign keys, keep existing
allowance drawdowns as drawdowns, and survive downgrade and a second upgrade.
"""

from __future__ import annotations

import importlib.util
import uuid
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import inspect

from tests._pg import transactional_session

_VERSIONS = Path(__file__).resolve().parents[2] / "alembic/versions"
_PRODUCT_SPECS = (
    "oe_product_specs_evidence",
    "oe_product_specs_event",
    "oe_product_specs_position_link",
    "oe_product_specs_candidate",
    "oe_product_specs_spec",
)
_LEVELLING = "oe_resources_levelling_scenario"
_DRAWDOWN = "oe_allowances_drawdown"
_NEW_TABLES = (*_PRODUCT_SPECS, _LEVELLING)


def _load(name: str) -> Any:
    spec = importlib.util.spec_from_file_location(f"upgrade_{name}", _VERSIONS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _type_key(column_type: Any) -> tuple:
    return (
        type(column_type).__name__,
        getattr(column_type, "length", None),
        getattr(column_type, "precision", None),
        getattr(column_type, "scale", None),
    )


def _snapshot(connection: sa.Connection, table: str) -> dict[str, Any]:
    insp = inspect(connection)
    return {
        "columns": {
            c["name"]: (_type_key(c["type"]), c["nullable"], c.get("default") is not None)
            for c in insp.get_columns(table)
        },
        "indexes": {ix["name"]: tuple(ix["column_names"]) for ix in insp.get_indexes(table)},
        "uniques": {u["name"]: tuple(u["column_names"]) for u in insp.get_unique_constraints(table)},
        "fks": {
            (tuple(fk["constrained_columns"]), fk["referred_table"], (fk.get("options") or {}).get("ondelete"))
            for fk in insp.get_foreign_keys(table)
        },
    }


def _ops(monkeypatch: pytest.MonkeyPatch, connection: sa.Connection, *migrations: Any) -> None:
    ops = Operations(MigrationContext.configure(connection))
    for migration in migrations:
        monkeypatch.setattr(migration, "op", ops)


def _add_drawdowns(connection: sa.Connection, amounts: list[Decimal]) -> list[str]:
    allowance_id = str(uuid.uuid4())
    ids: list[str] = []
    for amount in amounts:
        row_id = str(uuid.uuid4())
        connection.execute(
            sa.text(f"INSERT INTO {_DRAWDOWN} (id, allowance_id, amount) VALUES (:id, :a, :amount)"),
            {"id": row_id, "a": allowance_id, "amount": amount},
        )
        ids.append(row_id)
    return ids


@pytest.mark.asyncio
async def test_upgraded_21_0_install_matches_a_fresh_install(monkeypatch: pytest.MonkeyPatch) -> None:
    specs = _load("v3330_product_specs")
    levelling = _load("vres04_levelling_scenario")
    assert (specs.down_revision, levelling.down_revision) == ("vai13", "v3330_product_specs")

    async with transactional_session(disable_fks=True) as session:

        def run(sync_session) -> None:
            connection = sync_session.connection()
            fresh = {t: _snapshot(connection, t) for t in (*_NEW_TABLES, _DRAWDOWN)}

            # Turn the fresh schema back into a 21.0 one, with drawdowns already recorded.
            for table in _NEW_TABLES:
                connection.execute(sa.text(f"DROP TABLE {table} CASCADE"))
            connection.execute(sa.text(f"ALTER TABLE {_DRAWDOWN} DROP COLUMN kind"))
            old_ids = _add_drawdowns(connection, [Decimal("1250.5000")])

            _ops(monkeypatch, connection, specs, levelling)
            for _ in range(2):  # the second pass must be a no-op
                specs.upgrade()
                levelling.upgrade()

            diffs = []
            for table in (*_NEW_TABLES, _DRAWDOWN):
                upgraded = _snapshot(connection, table)
                for part, want in fresh[table].items():
                    got = upgraded[part]
                    if isinstance(want, dict):
                        for key in sorted(set(want) | set(got), key=str):
                            if want.get(key) != got.get(key):
                                diffs.append(f"{table}.{part}.{key}: fresh={want.get(key)} upgraded={got.get(key)}")
                    elif want != got:
                        diffs.append(f"{table}.{part}: fresh={sorted(want)} upgraded={sorted(got)}")
            assert not diffs, "\n".join(diffs)
            kind = connection.execute(
                sa.text(f"SELECT kind FROM {_DRAWDOWN} WHERE id = :id"), {"id": old_ids[0]}
            ).scalar_one()
            assert kind == "drawdown"
            for name in (n for t in _NEW_TABLES for n in fresh[t]["indexes"]):
                assert len(name) <= 63, name

        await session.run_sync(run)


@pytest.mark.asyncio
async def test_downgrade_to_21_0_keeps_allowance_totals_and_upgrades_again(monkeypatch: pytest.MonkeyPatch) -> None:
    specs = _load("v3330_product_specs")
    levelling = _load("vres04_levelling_scenario")

    async with transactional_session(disable_fks=True) as session:

        def run(sync_session) -> None:
            connection = sync_session.connection()
            _ops(monkeypatch, connection, specs, levelling)
            allowance_id = str(uuid.uuid4())
            for kind, amount in (("drawdown", "1000.0000"), ("release", "250.2500")):
                connection.execute(
                    sa.text(
                        f"INSERT INTO {_DRAWDOWN} (id, allowance_id, amount, kind) VALUES (:id, :a, :amount, :kind)"
                    ),
                    {"id": str(uuid.uuid4()), "a": allowance_id, "amount": Decimal(amount), "kind": kind},
                )

            def drawn() -> Decimal:
                return connection.execute(
                    sa.text(f"SELECT SUM(amount) FROM {_DRAWDOWN} WHERE allowance_id = :a"), {"a": allowance_id}
                ).scalar_one()

            levelling.downgrade()
            specs.downgrade()
            specs.downgrade()
            tables = set(inspect(connection).get_table_names())
            assert not set(_NEW_TABLES) & tables
            assert "kind" not in {c["name"] for c in inspect(connection).get_columns(_DRAWDOWN)}
            # 21.0 records a release as a negative drawdown; the net drawn amount is unchanged.
            assert drawn() == Decimal("749.7500")

            specs.upgrade()
            levelling.upgrade()
            assert set(_NEW_TABLES) <= set(inspect(connection).get_table_names())
            assert {k for (k,) in connection.execute(sa.text(f"SELECT DISTINCT kind FROM {_DRAWDOWN}"))} == {"drawdown"}

        await session.run_sync(run)
