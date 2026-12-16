# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Gate for the drawing/model -> quantities -> cost benchmark (``python -m tests.takeoff_eval cost``).

Truth comes from generator geometry. The gate pins what must hold exactly (clean files price to the cent, every
line has a source, output is deterministic) and shows every metric moves under a negative control, so a metric that
reads 0 because it measures nothing would fail here.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.modules.design import model_pricing as mp
from tests.takeoff_eval import building, cost, report


def test_building_is_deterministic_and_truth_is_geometry():
    a = building.generate(11, "clean")
    assert a.ifc == building.generate(11, "clean").ifc
    assert a.truth == building.generate(11, "clean").truth
    assert a.ifc != building.generate(12, "clean").ifc
    assert a.truth["license"] == "CC0-1.0"
    # the defects change the file, never the truth
    for preset in building.PRESETS:
        assert building.generate(11, preset).truth["positions"] == a.truth["positions"]


def test_the_step_reader_sees_every_element_and_scales_millimetres():
    clean = cost.ifc_case(11, "clean")[1]
    mm = cost.ifc_case(11, "mm")[1]
    assert len(clean) == building.generate(11, "clean").truth["elements"]
    by = {e.key: e for e in mm}
    for e in clean:
        assert by[e.key].quantities == pytest.approx(e.quantities)


def test_fixtures_are_licensed_and_consistent():
    rows, currency = cost.prices()
    assert cost.load_json("prices.json")["license"] == "CC0-1.0" and currency == "EUR"
    for name in ("mappings_ifc.json", "mappings_ifc_naive.json", "mappings_pdf.json"):
        for m in cost.mappings(name):
            assert m["cost_item_id"] in rows, (name, m["code"])


@pytest.fixture(scope="module")
def ifc():
    return cost.run(split="dev", lanes=("ifc",), seeds=1)["ifc"]


def test_ifc_clean_and_mm_price_to_the_cent(ifc):
    for preset in ("clean", "mm"):
        s = ifc["by_preset"][preset]
        assert s["coverage"] == 1.0
        assert s["qty_err_pct"]["mean"] == 0.0 and s["total_cost_err_pct_mean"] == 0.0, preset


def test_ifc_every_line_has_a_source_and_runs_are_deterministic(ifc):
    assert ifc["all"]["no_source_share"] == 0.0
    assert ifc["all"]["deterministic_rate"] == 1.0
    assert ifc["all"]["coverage"] >= 0.95


def test_ifc_file_defects_show_up_as_error(ifc):
    assert ifc["by_preset"]["missing_qto"]["qty_err_pct"]["mean"] > 0
    assert ifc["by_preset"]["dup"]["qty_err_pct"]["mean"] > 0


def test_control_naive_mappings_lose_coverage(ifc):
    naive = cost.run(split="dev", lanes=("ifc",), seeds=1, ifc_mappings="mappings_ifc_naive.json")["ifc"]
    assert naive["all"]["coverage"] <= 0.5 < ifc["all"]["coverage"]


def test_control_a_wrong_rate_moves_cost_error_not_quantity_error():
    rows, currency = cost.prices()
    sid, els, truth = cost.ifc_case(11, "clean")
    ref = cost.mappings("mappings_ifc.json")
    swapped = [
        {
            **m,
            "cost_item_id": {"fx-wall-ext": "fx-wall-int", "fx-wall-int": "fx-wall-ext"}.get(
                m["cost_item_id"], m["cost_item_id"]
            ),
        }
        for m in ref
    ]
    c = cost.score_case(sid, els, truth, swapped, rows, currency, truth_maps=ref)
    walls = {p["position"]: p for p in c["positions"]}
    assert walls["ext_walls"]["qty_err_pct"] == 0.0 and walls["ext_walls"]["cost_err_pct"] > 40
    assert c["total_cost_err_pct"] > 0


def test_control_stripped_provenance_is_counted():
    rows, currency = cost.prices()
    sid, els, _truth = cost.ifc_case(11, "clean")
    out = mp.price(els, cost.mappings("mappings_ifc.json"), rows, currency=currency, model_id=sid)
    assert cost._no_source(out["lines"]) == 0.0
    stripped = [{**ln, "provenance": {**ln["provenance"], "cost_row": None}} for ln in out["lines"]]
    assert cost._no_source(stripped) == 1.0


def test_pdf_lane_on_clean_and_rotated_sheets():
    res = cost.run(split="dev", lanes=("pdf",), seeds=1, pdf_presets=("clean", "rot90"))["pdf"]
    assert res["all"]["coverage"] == 1.0
    assert res["all"]["no_source_share"] == 0.0 and res["all"]["deterministic_rate"] == 1.0
    by_pos = res["all"]["qty_err_pct_by_position"]
    # Symbol counts and clicked rooms are exact on these sheets; wall runs from the shipped distance finder are not
    # (measured about 68 %): that number is published, and it must not get worse.
    assert all(v == 0.0 for k, v in by_pos.items() if k != "wall_run"), by_pos
    assert by_pos["wall_run"] <= 75.0


def test_results_page_has_the_tables_and_the_command(ifc):
    res = {"engine": mp.ENGINE, "split": "dev", "seconds": 1.0, "ifc": ifc}
    md = report.markdown(res, "test", "abc123")
    assert "| all |" in md and "python -m tests.takeoff_eval cost" in md and "abc123" in md
    page = report.html_page(res, "test")
    assert page.startswith("<!DOCTYPE html>") and "<table>" in page


def test_truth_cost_uses_the_catalogue_unit():
    rows, _ = cost.prices()
    maps = {m["code"]: m for m in cost.mappings("mappings_ifc.json")}
    # columns are priced per "10 m3" in the fixture: 3260 / 10 per m3
    assert cost.truth_cost("columns", Decimal("2"), maps, rows) == Decimal("652.0000")
