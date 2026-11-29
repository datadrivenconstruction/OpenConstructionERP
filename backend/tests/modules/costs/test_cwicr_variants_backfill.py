"""Resource variants of a CWICR base: builder parity and the backfill of old regions.

Worked example (the hard-case parquet, item ``A``): the abstract resource 7 has
the grades "C20/25 • C25/30 • C30/37" at "100 • 110 • 0"; the zero-priced grade
is dropped, so two variants remain, the first with per-unit price 10.5. A region
imported before variant support lacks all of it, and a backfill must produce
exactly what a fresh import stores, and nothing else.
"""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa

from app.modules.costs import cwicr_variants, router
from app.modules.costs.models import CostItem
from tests._cwicr_import_cases import _head, _resource, hard_case_rows, write_hard_case_parquet
from tests._cwicr_upgrade import upgrade_recorded_rows
from tests._cwicr_whole_frame_import import whole_frame_import

REGION = "ZZ_VARIANTS"


def _rows_with_per_unit_only_item() -> list[dict[str, Any]]:
    """The hard case plus item ``V``: variants only in the per-unit series."""
    rows = hard_case_rows()
    rows.append(_head("V", "Place formwork", cost=40.0))
    rows.append(
        _resource(
            "V",
            "Formwork",
            20,
            cost=0.0,
            resource_quantity=0.0,
            row_type="Abstract resource",
            is_labor=False,
            is_material=True,
            price_abstract_resource_variable_parts="Steel • Timber",
            price_abstract_resource_est_price_all_values_per_unit="m2=5 • 6.5",
            price_abstract_resource_position_count=2,
            price_abstract_resource_est_price_min=5.0,
            price_abstract_resource_est_price_max=6.5,
            price_abstract_resource_unit="m2",
        )
    )
    return rows


@pytest.fixture
def parquet(tmp_path: Path) -> Path:
    path = tmp_path / "cwicr.parquet"
    write_hard_case_parquet(path, _rows_with_per_unit_only_item())
    return path


class _Recorder:
    def __init__(self) -> None:
        self.rows: list[tuple] = []

    def __call__(self, _url: str, rows: list[tuple]) -> int:
        self.rows.extend(tuple(r[1:]) for r in rows)
        return len(rows)


def _import(fn: Any, parquet: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, dict[str, Any]]:
    recorder = _Recorder()
    monkeypatch.setattr(router, "_pg_bulk_insert_cost_rows", recorder)
    monkeypatch.setattr(router, "_PARQUET_READ_ROWS", 3)
    fn(str(parquet), REGION, "postgresql+psycopg2://unused/unused")
    rows = upgrade_recorded_rows(recorder.rows, parquet) if fn is whole_frame_import else recorder.rows
    # Row tuple: code, description, unit, rate, currency, source, classification,
    # "[]", components, "{}", 1, region, metadata.
    return {r[0]: {"rate": r[3], "components": json.loads(r[8]), "metadata": json.loads(r[12])} for r in rows}


def _stripped(row: dict[str, Any]) -> dict[str, Any]:
    """A row as an import before variant support stored it."""
    old = copy.deepcopy(row)
    old["metadata"].pop("variants", None)
    old["metadata"].pop("variant_stats", None)
    old["metadata"].pop("cwicr_rev", None)
    for comp in old["components"]:
        comp.pop("available_variants", None)
        comp.pop("available_variant_stats", None)
    return old


def test_an_old_import_plus_the_backfill_is_a_fresh_import(parquet: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    old = _import(whole_frame_import, parquet, monkeypatch)
    new = _import(router._process_and_insert_cwicr, parquet, monkeypatch)
    assert new == old
    # The fixture really exercises both shapes.
    assert [v["price"] for v in new["A"]["metadata"]["variants"]] == [100.0, 110.0]
    assert new["A"]["metadata"]["variants"][0]["price_per_unit"] == 10.5
    assert new["V"]["metadata"]["variants"][1]["price"] == 6.5
    assert any("available_variants" in c for c in new["A"]["components"])


def test_a_backfill_rebuilds_what_a_fresh_import_stores(parquet: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fresh = _import(router._process_and_insert_cwicr, parquet, monkeypatch)
    index = cwicr_variants.build_variant_index(parquet)
    facts = cwicr_variants.build_fact_index(parquet)
    checked = 0
    for code, row in fresh.items():
        old = _stripped(row)
        plan = cwicr_variants.plan_row_update(code, old["metadata"], old["components"], index, facts.get(code))
        rebuilt = copy.deepcopy(old)
        if plan.metadata is not None:
            rebuilt["metadata"] = plan.metadata
        if plan.components is not None:
            rebuilt["components"] = plan.components
        assert rebuilt == row, code
        checked += bool(plan.what)
    assert checked >= 2  # A and V


# ── Database ────────────────────────────────────────────────────────────────


@pytest.fixture
def engine(tmp_path: Path):
    eng = sa.create_engine(f"sqlite:///{tmp_path / 'costs.db'}")
    CostItem.__table__.create(eng)
    yield eng
    eng.dispose()


def _put(engine: sa.Engine, code: str, *, region: str = REGION, source: str = "cwicr", **fields: Any) -> None:
    table = CostItem.__table__
    values: dict[str, Any] = {
        "code": code,
        "description": f"desc {code}",
        "unit": "m3",
        "rate": "100",
        "currency": "EUR",
        "source": source,
        "region": region,
        "components": [],
        "classification": {},
        "tags": [],
        "descriptions": {},
        "is_active": True,
        "metadata": {},
    }
    values.update(fields)
    with engine.begin() as conn:
        conn.execute(table.insert().values(**values))


def _get(engine: sa.Engine, code: str, region: str = REGION) -> dict[str, Any]:
    c = CostItem.__table__.c
    with engine.connect() as conn:
        row = conn.execute(
            sa.select(c.description, c.rate, c.metadata, c.components).where(c.code == code, c.region == region)
        ).one()
    return {"description": row[0], "rate": row[1], "metadata": row[2], "components": row[3]}


def _old_components() -> list[dict[str, Any]]:
    return [
        {"name": "Carpenter", "code": "1.0", "unit": "hrs", "quantity": 1.5, "unit_rate": 6.67, "cost": 10.0},
        {"name": "Concrete", "code": "7.0", "unit": "", "quantity": 0.0, "unit_rate": 0.0, "cost": 0.0},
    ]


def test_a_backfill_fills_what_is_missing_and_nothing_else(engine: sa.Engine, parquet: Path) -> None:
    _put(engine, "A", metadata={"labor_cost": 25.0, "note": "kept"}, components=_old_components(), rate="999.5")
    before = _get(engine, "A")

    seen: list[tuple[str, list[str]]] = []
    dry = cwicr_variants.backfill_region_variants(
        engine, REGION, parquet, on_change=lambda code, what: seen.append((code, what))
    )
    assert dry["rows_changed"] == 1 and dry["applied"] is False
    assert seen == [("A", ["variants", "components"])]
    assert _get(engine, "A") == before  # a dry run writes nothing

    done = cwicr_variants.backfill_region_variants(engine, REGION, parquet, apply=True)
    assert done["rows_changed"] == 1 and done["positions_filled"] == 1 and done["components_stamped"] == 1
    after = _get(engine, "A")
    assert [v["price"] for v in after["metadata"]["variants"]] == [100.0, 110.0]
    assert after["metadata"]["variant_stats"]["position_count"] == 3
    assert after["components"][1]["available_variant_stats"]["common_start"] == "Ready-mix concrete"
    assert after["components"][0] == before["components"][0]  # no variant slot, untouched
    assert [v["label"] for v in after["components"][1]["available_variants"]] == ["C20/25", "C25/30"]
    # Everything that is not a variant key is as it was.
    assert after["rate"] == "999.5" and after["description"] == before["description"]
    assert after["metadata"]["labor_cost"] == 25.0 and after["metadata"]["note"] == "kept"
    assert {k: v for k, v in after["components"][1].items() if not k.startswith("available_")} == before["components"][
        1
    ]


def test_existing_variants_and_foreign_rows_are_left_alone(engine: sa.Engine, parquet: Path) -> None:
    mine = [{"index": 0, "label": "my own", "full_label": "my own", "price": 1.0, "price_per_unit": None}]
    _put(engine, "A", metadata={"variants": mine}, components=_old_components())
    _put(engine, "V", source="custom")
    _put(engine, "V", region="OTHER")
    cwicr_variants.backfill_region_variants(engine, REGION, parquet, apply=True)

    a = _get(engine, "A")
    assert a["metadata"]["variants"] == mine and "variant_stats" not in a["metadata"]
    assert "available_variants" in a["components"][1]  # the component slot was still missing
    assert "variants" not in _get(engine, "V")["metadata"]
    assert "variants" not in _get(engine, "V", "OTHER")["metadata"]


def test_a_second_backfill_changes_nothing(engine: sa.Engine, parquet: Path) -> None:
    _put(engine, "A", components=_old_components())
    _put(engine, "V")
    first = cwicr_variants.backfill_region_variants(engine, REGION, parquet, apply=True)
    snapshot = (_get(engine, "A"), _get(engine, "V"))
    second = cwicr_variants.backfill_region_variants(engine, REGION, parquet, apply=True)
    assert first["rows_changed"] == 2
    assert second["rows_changed"] == 0
    assert (_get(engine, "A"), _get(engine, "V")) == snapshot


# ── Reloading a region ──────────────────────────────────────────────────────


class _Result:
    def __init__(self, value: int) -> None:
        self.value = value

    def scalar_one(self) -> int:
        return self.value


class _Session:
    """Enough of an async session for the already-loaded branch: counts are scripted."""

    bind = None

    def __init__(self, counts: list[int]) -> None:
        self.counts = counts

    async def execute(self, _stmt: Any) -> _Result:
        return _Result(self.counts.pop(0))

    async def commit(self) -> None:
        return None

    async def rollback(self) -> None:
        return None


async def test_loading_an_old_region_again_adds_its_variants(
    engine: sa.Engine, parquet: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for i in range(11):
        _put(engine, f"F{i}")
    _put(engine, "A", components=_old_components())

    async def _find(_db_id: str) -> Path:
        return parquet

    monkeypatch.setattr(router, "_find_cwicr_file", _find)
    monkeypatch.setenv("DATABASE_SYNC_URL", str(engine.url))
    # counts: items in the region, resource components, region holds variants (none)
    session = _Session([12, 0, 0])
    result = await router._load_cwicr_region_now(REGION, session, retry_home_language=False)  # type: ignore[arg-type]

    assert result["status"] == "already_loaded"
    assert result["variant_backfill"]["rows_changed"] == 1
    assert "variants" in _get(engine, "A")["metadata"]
    assert os.environ["DATABASE_SYNC_URL"] == str(engine.url)


async def test_loading_a_region_that_has_variants_does_not_read_the_parquet(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _boom(_db_id: str) -> Path:
        raise AssertionError("the parquet must not be located")

    monkeypatch.setattr(router, "_find_cwicr_file", _boom)
    session = _Session([12, 0, 1])
    result = await router._load_cwicr_region_now(REGION, session, retry_home_language=False)  # type: ignore[arg-type]
    assert result["status"] == "already_loaded" and "variant_backfill" not in result
