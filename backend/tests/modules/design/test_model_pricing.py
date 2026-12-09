# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Model -> quantities -> money: determinism, provenance completeness, and no number from the mapping."""

from __future__ import annotations

import random

import pytest

from app.modules.design import model_pricing as mp
from app.modules.design.rules import Element


def _el(key, cls, q, *, type_key="", phase="new", storey="L1"):
    return Element(key, cls, storey, {"ifc_class": cls, "type_key": type_key, "phase": phase}, q)


ELEMENTS = [
    _el("w1", "IfcWall", {"NetSideArea": 12.5, "area_m2": 13, "volume_m3": 3.0}, type_key="wall/ext"),
    _el("w2", "IfcWall", {"NetSideArea": 7.25, "area_m2": 8, "volume_m3": 1.8}, type_key="wall/ext"),
    _el("w3", "IfcWall", {"NetSideArea": 9.0, "area_m2": 9, "volume_m3": 1.1}, type_key="wall/int"),
    _el("s1", "IfcSlab", {"volume_m3": 20.0, "area_m2": 100}),
    _el("d1", "IfcDoor", {}),
    _el("d2", "IfcDoor", {}),
    _el("x1", "IfcWall", {"area_m2": 4}, phase="existing"),
    _el("c1", "IfcColumn", {"volume_m3": 0.5}),
]
PRICES = {
    "r-wall": mp.PriceRow("r-wall", "W.01", "m2", "45.50", "EUR", "fixture"),
    "r-conc": mp.PriceRow("r-conc", "C.01", "m3", "180", "EUR", "fixture", version="2026.1"),
    "r-door": mp.PriceRow("r-door", "D.01", "pcs", "420", "EUR", "fixture"),
    "r-usd": mp.PriceRow("r-usd", "U.01", "m3", "10", "USD", "fixture"),
    "r-100": mp.PriceRow("r-100", "H.01", "100 m2", "1000", "EUR", "fixture"),
}
MAPPINGS = [
    {
        "code": "ext_walls",
        "select": {"ifc_class": ["IfcWall"], "type_key_prefix": ["wall/ext"]},
        "unit": "m2",
        "quantity_key": "NetSideArea",
        "cost_item_id": "r-wall",
    },
    {"code": "slabs", "select": {"ifc_class": ["IfcSlab"]}, "unit": "m³", "cost_item_id": "r-conc"},
    {"code": "doors", "select": {"ifc_class": ["IfcDoor"]}, "unit": "pcs", "cost_item_id": "r-door"},
]


def run(elements=ELEMENTS, mappings=MAPPINGS, prices=PRICES):
    return mp.price(elements, mp.validate_mappings(mappings), prices, currency="EUR", model_id="m-1")


def test_quantities_and_money_are_computed_from_model_and_cost_row():
    out = run()
    by = {ln["code"]: ln for ln in out["lines"]}
    assert by["ext_walls"]["quantity"] == "19.7500"
    assert by["ext_walls"]["total"] == "898.6250"
    assert by["slabs"]["unit"] == "m3"
    assert by["slabs"]["total"] == "3600.0000"
    assert by["doors"]["quantity"] == "2.0000"
    assert out["totals"]["total"] == "5338.6250"
    assert by["ext_walls"]["provenance"]["element_ids"] == ["w1", "w2"]


def test_same_input_in_any_order_gives_identical_output():
    a = run()
    for seed in range(5):
        els = ELEMENTS[:]
        random.Random(seed).shuffle(els)
        maps = MAPPINGS[:]
        random.Random(seed + 99).shuffle(maps)
        b = run(els, maps)
        assert mp.canonical(b) == mp.canonical(a)
    assert a["output_hash"] == run()["output_hash"]


def test_a_changed_element_changes_the_hashes():
    a = run()
    els = [*ELEMENTS[:-1], _el("c1", "IfcColumn", {"volume_m3": 0.6})]
    b = run(els)
    assert a["input_hash"] != b["input_hash"]


def test_every_line_has_complete_provenance():
    out = run()
    assert all(mp.provenance_complete(ln) for ln in out["lines"])
    ln = next(x for x in out["lines"] if x["code"] == "ext_walls")
    p = ln["provenance"]
    assert p["source"] == "design" and p["bim_model_id"] == "m-1"
    assert p["rule"]["version"] == mp.rule_version(mp.validate_mappings([MAPPINGS[0]])[0])
    assert p["cost_row"]["database"] == "fixture"


def test_provenance_check_fails_when_a_link_is_stripped():
    ln = run()["lines"][0]
    broken = {**ln, "provenance": {**ln["provenance"], "cost_row": None}}
    assert not mp.provenance_complete(broken)
    broken = {**ln, "provenance": {**ln["provenance"], "element_ids": []}}
    assert not mp.provenance_complete(broken)


@pytest.mark.parametrize("key", ["quantity", "unit_rate", "total", "rate"])
def test_agent_supplied_numbers_are_refused(key):
    bad = [{**MAPPINGS[0], key: 1}]
    with pytest.raises(mp.MappingError, match="not accepted"):
        mp.validate_mappings(bad)


@pytest.mark.parametrize(
    ("patch", "msg"),
    [
        ({"select": {"nope": ["x"]}}, "unknown selector"),
        ({"unit": ""}, "unit"),
        ({"cost_item_id": ""}, "cost_item_id"),
        ({"code": "bad code!"}, "code"),
        ({"extra": 1}, "unknown field"),
    ],
)
def test_bad_mappings_say_what_is_wrong(patch, msg):
    with pytest.raises(mp.MappingError, match=msg):
        mp.validate_mappings([{**MAPPINGS[0], **patch}])


def test_duplicate_codes_refused():
    with pytest.raises(mp.MappingError, match="twice"):
        mp.validate_mappings([MAPPINGS[0], MAPPINGS[0]])


@pytest.mark.parametrize(
    ("cost", "unit", "flag"),
    [("r-usd", "m3", "currency_mismatch"), ("r-door", "m3", "unit_mismatch"), ("missing", "m3", "cost_row_missing")],
)
def test_a_rate_that_does_not_fit_is_never_invented(cost, unit, flag):
    out = run(mappings=[{"code": "c", "select": {"ifc_class": ["IfcColumn"]}, "unit": unit, "cost_item_id": cost}])
    ln = out["lines"][0]
    assert ln["status"] == "unpriced" and ln["unit_rate"] is None and ln["total"] is None
    assert flag in ln["flags"]
    assert ln["quantity"] == "0.5000"
    assert out["totals"]["total"] == "0.0000"


def test_catalogue_multiplier_unit_is_converted():
    m = [{"code": "a", "select": {"ifc_class": ["IfcSlab"]}, "unit": "m2", "cost_item_id": "r-100"}]
    ln = run(mappings=m)["lines"][0]
    assert ln["unit_rate"] == "10.0000"
    assert ln["provenance"]["cost_row"]["unit_conversion"]["factor"] == "100.0000"


def test_coverage_and_unclaimed_classes():
    out = run()
    cov = out["coverage"]
    # x1 is existing (no work unless asked), so 7 elements are in scope; w3 and c1 are left.
    assert cov["elements"] == 7
    assert cov["priced"] == 5
    assert out["unclaimed_by_class"] == {"IfcColumn": 1, "IfcWall": 1}


def test_no_match_and_missing_quantity_are_flagged():
    m = [
        {"code": "none", "select": {"ifc_class": ["IfcBeam"]}, "unit": "m", "cost_item_id": "r-wall"},
        {"code": "dq", "select": {"ifc_class": ["IfcDoor"]}, "unit": "m2", "cost_item_id": "r-wall"},
    ]
    by = {ln["code"]: ln for ln in run(mappings=m)["lines"]}
    assert "no_match" in by["none"]["flags"] and by["none"]["status"] == "empty"
    assert "quantity_missing" in by["dq"]["flags"] and by["dq"]["total"] is None
