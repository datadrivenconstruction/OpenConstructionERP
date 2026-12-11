"""Quantities of an IFC file as exporters actually write them (text parser)."""

from __future__ import annotations

import re
import time

from app.modules.bim_hub.ifc_processor import _extract_quantities_for_element, _quantity_definitions


def _ent(kind: str, args: str) -> dict:
    return {"type": kind, "args_raw": args, "strings": re.findall(r"'((?:[^']|'')*)'", args)}


def test_an_ifc4_formula_or_a_name_with_digits_is_not_the_value() -> None:
    entities = {
        10: _ent("IFCWALL", "'0wall',#2,'Wall',$,$,#5,#6,'tag',$"),
        20: _ent("IFCQUANTITYLENGTH", "'Length 300',$,$,3.5,'L+300'"),
        21: _ent("IFCQUANTITYAREA", "'NetSideArea',$,$,12.25,'H*L*2'"),
        30: _ent("IFCELEMENTQUANTITY", "'0q',#2,'Qto_WallBaseQuantities',$,$,(#20,#21)"),
        40: _ent("IFCRELDEFINESBYPROPERTIES", "'0r',#2,$,$,(#10),#30"),
    }

    assert _extract_quantities_for_element(10, entities) == {"Length 300": 3.5, "NetSideArea": 12.25}


def test_the_ifc2x3_base_set_beats_a_custom_set_listed_before_it() -> None:
    entities = {
        10: _ent("IFCSLAB", "'0s',#2,'Slab',$,$,#5,#6,'tag',$"),
        20: _ent("IFCQUANTITYAREA", "'GrossArea',$,$,50.0"),
        21: _ent("IFCQUANTITYAREA", "'GrossArea',$,$,99.0"),
        30: _ent("IFCELEMENTQUANTITY", "'0q1',#2,'Custom_Takeoff',$,$,(#21)"),
        31: _ent("IFCELEMENTQUANTITY", "'0q2',#2,'BaseQuantities',$,$,(#20)"),
        40: _ent("IFCRELDEFINESBYPROPERTIES", "'0r1',#2,$,$,(#10),#30"),
        41: _ent("IFCRELDEFINESBYPROPERTIES", "'0r2',#2,$,$,(#10),#31"),
    }

    got = _extract_quantities_for_element(10, entities)

    assert got["GrossArea"] == 50.0
    assert got["Custom_Takeoff.GrossArea"] == 99.0


def test_an_element_without_any_set_has_no_quantities() -> None:
    entities = {10: _ent("IFCBUILDINGELEMENTPROXY", "'0p',#2,'Proxy',$,$,#5,#6,'tag',$")}

    assert _extract_quantities_for_element(10, entities) == {}


def test_the_text_parser_does_not_rescan_every_relationship_per_element() -> None:
    entities: dict[int, dict] = {}
    n = 6000
    for i in range(n):
        base = 100 + i * 4
        entities[base] = _ent("IFCWALL", f"'w{i}',#2,'Wall',$,$,#5,#6,'tag',$")
        entities[base + 1] = _ent("IFCQUANTITYVOLUME", "'NetVolume',$,$,1.5")
        entities[base + 2] = _ent("IFCELEMENTQUANTITY", f"'q{i}',#2,'Qto_WallBaseQuantities',$,$,(#{base + 1})")
        entities[base + 3] = _ent("IFCRELDEFINESBYPROPERTIES", f"'r{i}',#2,$,$,(#{base}),#{base + 2}")

    start = time.perf_counter()
    defs = _quantity_definitions(entities)
    total = sum(_extract_quantities_for_element(100 + i * 4, entities, None, defs)["NetVolume"] for i in range(n))

    assert total == 1.5 * n
    assert time.perf_counter() - start < 5
