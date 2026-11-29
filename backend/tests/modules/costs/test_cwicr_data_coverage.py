"""What a CWICR base holds beyond rates: facts, resource attributes, variant price level.

Worked examples (shapes measured on the US base):

* ``S``: the lawn grid lists "Grid A • Grid B • Grid C" at "10 • 20 • 40" while the
  base's est_price min/median/max read 7.03 / 14.06 / 28.12, the same set at a
  factor of 0.703. The variants are stored at 7.03 / 14.06 / 28.12 with
  ``scale = 0.703``, and min 7.03, median 14.06, max 28.12, mean 16.40 come from
  the list. Its per-unit series holds two unit groups, so no per-unit price.
* ``P``: "X • Y" at "10 • 20" against est 5 / 25 / 30 is not one set on two
  scales: prices stay, the statistics follow the list (10, 20, mean and median
  15). Its per-unit series "m3=1.5 • 0" gives X 1.5 per m3 and Y none, never 0.
* ``M``: an excavator line (class "Excavators"), its operator (labour code shape
  on a machine row, grade 6) and its electricity; 8.23 worker hours and 4.89
  operator hours, 9 people per day, a mass of 762 ton, MasterFormat 31 00 00
  Earthwork, priced on 2026-03-14.
"""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa

from app.modules.costs import cwicr_variants, router
from app.modules.costs.models import CostItem
from tests._cwicr_upgrade import upgrade_recorded_rows
from tests._cwicr_whole_frame_import import whole_frame_import

REGION = "ZZ_COVERAGE"

_STRING = [
    "rate_code",
    "rate_original_name",
    "rate_final_name",
    "rate_unit",
    "collection_name",
    "section_name",
    "subsection_name",
    "category_type",
    "resource_name",
    "resource_code",
    "resource_unit",
    "row_type",
    "work_composition_text",
    "price_abstract_resource_variable_parts",
    "price_abstract_resource_est_price_all_values",
    "price_abstract_resource_est_price_all_values_per_unit",
    "price_abstract_resource_common_start",
    "price_abstract_resource_unit",
    "price_abstract_resource_group_per_unit",
    "masterformat_division",
    "masterformat_section_title",
    "machine_class2_name",
    "machine_class3_name",
    "mass_unit",
    "conversion_date",
]
_FLOAT = [
    "total_cost_per_position",
    "cost_of_working_hours",
    "resource_quantity",
    "resource_price_per_unit_current",
    "resource_cost",
    "price_abstract_resource_est_price_min",
    "price_abstract_resource_est_price_max",
    "price_abstract_resource_est_price_mean",
    "price_abstract_resource_est_price_median",
    "price_abstract_resource_position_count",
    "labor_hours_construction_workers",
    "labor_hours_operators",
    "labor_hours_engineers",
    "count_people_per_day",
    "mass_value",
    "personnel_operator_grade",
]
_BOOL = ["is_machine", "is_material", "is_labor"]


def _row(code: str, **values: Any) -> dict[str, Any]:
    row: dict[str, Any] = dict.fromkeys(_STRING + _FLOAT + _BOOL)
    row.update(rate_code=code, conversion_date="2026-03-14", **values)
    return row


def _head(code: str, name: str, cost: float, **extra: Any) -> dict[str, Any]:
    return _row(
        code,
        rate_original_name=name,
        rate_final_name=name,
        rate_unit="1000 CY",
        total_cost_per_position=cost,
        collection_name="Earthworks",
        section_name="Excavation",
        subsection_name="Dragline",
        cost_of_working_hours=cost / 4,
        **extra,
    )


def _res(code: str, name: str, rescode: str, row_type: str = "Resource", **extra: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "resource_name": name,
        "resource_code": rescode,
        "resource_unit": "hrs",
        "resource_quantity": 1.0,
        "resource_price_per_unit_current": 10.0,
        "resource_cost": 10.0,
        "row_type": row_type,
        "is_machine": False,
        "is_material": False,
        "is_labor": False,
    }
    values.update(extra)
    return _row(code, **values)


def _abstract(code: str, rescode: str, **extra: Any) -> dict[str, Any]:
    return _res(code, "Grid", rescode, "Abstract resource", resource_unit="SF", is_material=True, **extra)


def coverage_rows() -> list[dict[str, Any]]:
    machine = {"is_machine": True, "machine_class3_name": "Excavators", "machine_class2_name": "Earthmoving machinery"}
    return [
        _head(
            "M",
            "Excavate with dragline",
            3420.84,
            labor_hours_construction_workers=8.23,
            labor_hours_operators=4.89,
            count_people_per_day=9.0,
            masterformat_division="31 00 00",
            masterformat_section_title="Earthwork",
        ),
        _res("M", "Worker Category 1", "ME_MEKAKA_TOVO", is_labor=True, resource_quantity=3.55, resource_cost=75.58),
        _res(
            "M",
            "Dragline excavator",
            "DXME-KAME-KASA_MERIVO",
            resource_unit="Machine hours",
            resource_quantity=1.8,
            resource_price_per_unit_current=2335.89,
            resource_cost=4204.6,
            **machine,
        ),
        _res(
            "M",
            "Personnel: 3 person-hours/machine-hours",
            "PU_MEKAKA_KADXTO",
            "Equipment Operator",
            resource_quantity=1.8,
            resource_price_per_unit_current=34.49,
            resource_cost=62.08,
            personnel_operator_grade=6.0,
            **machine,
        ),
        _res("M", "Electricity", "DXME-KAME-KASA_MERIVO", "Electricity", resource_cost=356.16, **machine),
        _row("M", row_type="Mass", mass_unit="ton"),
        _row("M", row_type="Mass", mass_unit="ton", mass_value=762.0),
        _row("M", row_type="Scope of work", work_composition_text="Soil excavation."),
        _head("S", "Lay lawn grid", 1269.8),
        _abstract(
            "S",
            "KAME-LI-MERI-KALI",
            resource_quantity=1132.67,
            resource_price_per_unit_current=14.06,
            resource_cost=15925.34,
            price_abstract_resource_variable_parts="Grid A • Grid B • Grid C",
            price_abstract_resource_est_price_all_values="10 • 20 • 40",
            price_abstract_resource_est_price_all_values_per_unit="10 m2=623.7, m=93.7 • 110.8 • 145.9",
            price_abstract_resource_common_start="Lawn grid",
            price_abstract_resource_position_count=3.0,
            price_abstract_resource_est_price_min=7.03,
            price_abstract_resource_est_price_median=14.06,
            price_abstract_resource_est_price_max=28.12,
            price_abstract_resource_est_price_mean=16.4,
            price_abstract_resource_unit="SF",
        ),
        _head("P", "Place filter", 100.0),
        _abstract(
            "P",
            "KARI-RI-KARI-KAME",
            price_abstract_resource_variable_parts="X • Y",
            price_abstract_resource_est_price_all_values="10 • 20",
            price_abstract_resource_est_price_all_values_per_unit="m3=1.5 • 0",
            price_abstract_resource_position_count=2.0,
            price_abstract_resource_est_price_min=5.0,
            price_abstract_resource_est_price_median=25.0,
            price_abstract_resource_est_price_max=30.0,
            price_abstract_resource_est_price_mean=17.5,
            price_abstract_resource_unit="m3",
        ),
    ]


def write_coverage_parquet(path: Path) -> None:
    import pyarrow as pa
    import pyarrow.parquet as pq

    rows = coverage_rows()
    types = {
        **dict.fromkeys(_STRING, pa.string()),
        **dict.fromkeys(_FLOAT, pa.float64()),
        **dict.fromkeys(_BOOL, pa.bool_()),
    }
    pq.write_table(pa.table({n: pa.array([r[n] for r in rows], type=t) for n, t in types.items()}), path)


@pytest.fixture
def parquet(tmp_path: Path) -> Path:
    path = tmp_path / "coverage.parquet"
    write_coverage_parquet(path)
    return path


class _Recorder:
    def __init__(self) -> None:
        self.rows: list[tuple] = []

    def __call__(self, _url: str, rows: list[tuple]) -> int:
        self.rows.extend(tuple(r[1:]) for r in rows)
        return len(rows)


def _recorded(fn: Any, parquet: Path, monkeypatch: pytest.MonkeyPatch) -> list[tuple]:
    recorder = _Recorder()
    monkeypatch.setattr(router, "_pg_bulk_insert_cost_rows", recorder)
    monkeypatch.setattr(router, "_PARQUET_READ_ROWS", 4)
    fn(str(parquet), REGION, "postgresql+psycopg2://unused/unused")
    return recorder.rows


def _by_code(rows: list[tuple]) -> dict[str, dict[str, Any]]:
    return {
        r[0]: {"classification": json.loads(r[6]), "components": json.loads(r[8]), "metadata": json.loads(r[12])}
        for r in rows
    }


# ── Variant price level and statistics ──────────────────────────────────────


def _abstract_of(code: str) -> dict[str, Any]:
    return next(r for r in coverage_rows() if r["rate_code"] == code and r["row_type"] == "Abstract resource")


def test_a_list_on_another_price_level_is_put_on_the_bases() -> None:
    variants, stats = cwicr_variants.build_position_variants(_abstract_of("S"))  # type: ignore[misc]
    assert [v["price"] for v in variants] == [7.03, 14.06, 28.12]
    assert stats["scale"] == 0.703 and stats["basis"] == "list"
    assert (stats["min"], stats["median"], stats["max"], stats["mean"]) == (7.03, 14.06, 28.12, 16.4)
    assert stats["common_start"] == "Lawn grid" and stats["position_count"] == 3
    # Two unit groups cannot be lined up with three labels.
    assert all(v["price_per_unit"] is None for v in variants) and "per_unit" not in stats


def test_statistics_follow_the_list_and_an_unknown_per_unit_price_is_none() -> None:
    variants, stats = cwicr_variants.build_position_variants(_abstract_of("P"))  # type: ignore[misc]
    assert [v["price"] for v in variants] == [10.0, 20.0]
    assert "scale" not in stats
    assert (stats["min"], stats["median"], stats["max"], stats["mean"]) == (10.0, 15.0, 20.0, 15.0)
    assert [v["price_per_unit"] for v in variants] == [1.5, None]
    assert stats["per_unit"] == "m3"


def test_per_unit_series_with_several_unit_groups_gives_nothing() -> None:
    assert cwicr_variants.per_unit_series("10 m2=623.7, m=93.7 • 110.8") == ([], "")
    assert cwicr_variants.per_unit_series("m3=10.5 • 11") == (["10.5", "11"], "m3")


# ── Import ──────────────────────────────────────────────────────────────────


def test_the_import_stores_facts_attributes_and_the_operator(parquet: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rows = _by_code(_recorded(router._process_and_insert_cwicr, parquet, monkeypatch))
    m = rows["M"]
    meta = m["metadata"]
    assert meta["labor_hours_workers"] == 8.23 and meta["labor_hours_operators"] == 4.89
    assert "labor_hours_engineers" not in meta
    assert meta["people_per_day"] == 9.0
    assert (meta["mass_value"], meta["mass_unit"]) == (762.0, "ton")
    assert meta["scope_of_work"] == ["Soil excavation."]
    assert meta["cwicr_rev"] == cwicr_variants.CWICR_DATA_REV
    assert m["classification"]["masterformat"] == "31 00 00"
    assert m["classification"]["masterformat_title"] == "Earthwork"
    by_name = {c["name"]: c for c in m["components"]}
    assert by_name["Dragline excavator"]["type"] == "equipment"
    assert by_name["Dragline excavator"]["machine_class"] == "Excavators"
    operator = by_name["Personnel: 3 person-hours/machine-hours"]
    assert operator["type"] == "operator" and operator["grade"] == "6" and "machine_class" not in operator
    assert by_name["Electricity"]["type"] == "electricity" and "machine_class" not in by_name["Electricity"]
    assert "grade" not in by_name["Worker Category 1"]
    grid = rows["S"]["components"][0]
    assert [v["price"] for v in grid["available_variants"]] == [7.03, 14.06, 28.12]
    assert rows["S"]["metadata"]["variant_stats"]["common_start"] == "Lawn grid"


def test_an_old_import_plus_the_backfill_is_a_fresh_import(parquet: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    old = _recorded(whole_frame_import, parquet, monkeypatch)
    fresh = _by_code(_recorded(router._process_and_insert_cwicr, parquet, monkeypatch))
    assert _by_code(old) != fresh  # the oracle predates the facts
    assert _by_code(upgrade_recorded_rows(old, parquet)) == fresh


def test_the_price_date_is_the_bases_conversion_date(parquet: Path) -> None:
    assert cwicr_variants.parquet_price_date(parquet) == dt.date(2026, 3, 14)


# ── Backfill in a database ──────────────────────────────────────────────────


@pytest.fixture
def engine(tmp_path: Path):
    eng = sa.create_engine(f"sqlite:///{tmp_path / 'costs.db'}")
    CostItem.__table__.create(eng)
    yield eng
    eng.dispose()


def _store(engine: sa.Engine, rows: list[tuple]) -> None:
    with engine.begin() as conn:
        for r in rows:
            conn.execute(
                CostItem.__table__.insert().values(
                    code=r[0],
                    description=r[1],
                    unit=r[2],
                    rate=r[3],
                    currency=r[4],
                    source=r[5],
                    classification=json.loads(r[6]),
                    tags=[],
                    components=json.loads(r[8]),
                    descriptions={},
                    is_active=True,
                    region=REGION,
                    metadata=json.loads(r[12]),
                )
            )


def _stored(engine: sa.Engine) -> dict[str, dict[str, Any]]:
    c = CostItem.__table__.c
    with engine.connect() as conn:
        rows = conn.execute(sa.select(c.code, c.classification, c.components, c.metadata, c.price_as_of)).all()
    return {r[0]: {"classification": r[1], "components": r[2], "metadata": r[3], "price_as_of": r[4]} for r in rows}


def test_a_backfill_brings_an_old_region_to_a_fresh_import(
    engine: sa.Engine, parquet: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _store(engine, _recorded(whole_frame_import, parquet, monkeypatch))
    fresh = _by_code(_recorded(router._process_and_insert_cwicr, parquet, monkeypatch))

    dry = cwicr_variants.backfill_region_variants(engine, REGION, parquet)
    assert dry["rows_changed"] == 3 and dry["price_dates"] == 3
    assert all(r["price_as_of"] is None for r in _stored(engine).values())

    done = cwicr_variants.backfill_region_variants(engine, REGION, parquet, apply=True)
    assert done["rows_changed"] == 3 and done["facts_filled"] == 1 and done["price_dates"] == 3
    after = _stored(engine)
    assert {k: {f: v[f] for f in ("classification", "components", "metadata")} for k, v in after.items()} == fresh
    assert {r["price_as_of"] for r in after.values()} == {dt.date(2026, 3, 14)}

    again = cwicr_variants.backfill_region_variants(engine, REGION, parquet, apply=True)
    assert again["rows_changed"] == 0 and again["price_dates"] == 0
