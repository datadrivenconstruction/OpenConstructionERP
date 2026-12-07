# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Design source adapter: revision package rows / groups.json -> match groups (no database).

Run:
    cd backend
    python -m pytest tests/modules/match_elements/test_design_adapter.py -q
"""

from __future__ import annotations

import json

import pytest

import app.modules.bim_hub.models  # noqa: F401
import app.modules.boq.models  # noqa: F401
import app.modules.costs.models  # noqa: F401
import app.modules.design.models  # noqa: F401
import app.modules.match_elements.models  # noqa: F401
import app.modules.projects.models  # noqa: F401
import app.modules.rfq_bidding.models  # noqa: F401
import app.modules.users.models  # noqa: F401
from app.modules.match_elements.sources.design_adapter import build_source_elements, group_key

LAYERS = [
    {
        "function": "structure",
        "material": "masonry brick 365",
        "thickness_m": 0.365,
        "area_m2": 10.0,
        "volume_m3": 3.65,
    },
    {"function": "insulation", "material": "mineral wool", "thickness_m": 0.16, "area_m2": 10.0, "volume_m3": 1.6},
]


def _row(key: str, type_key: str, area: float, **extra) -> dict:
    return {
        "element_key": key,
        "id": key,
        "type_key": type_key,
        "ifc_class": "IfcWall",
        "name": "External wall",
        "material": "masonry brick 365",
        "area_m2": area,
        "volume_m3": area * 0.525,
        **extra,
    }


def _layered_rows(scale: float = 1.0) -> list[dict]:
    layers = [{**x, "area_m2": x["area_m2"] * scale, "volume_m3": x["volume_m3"] * scale} for x in LAYERS]
    return [
        _row("w1", "wall/ext/brick-365", 10.0 * scale, layers=json.dumps(layers)),
        _row("w2", "wall/ext/brick-365", 10.0 * scale, layers=json.dumps(layers)),
        _row("s1", "slab/rc-200", 0.0, ifc_class="IfcSlab", area_m2=50.0 * scale, volume_m3=10.0 * scale),
    ]


REV = {"id": "r1", "number": 1, "bim_model_id": None}


def _by_key(elements):
    return {e.id: e for e in elements}


def test_parquet_rows_split_into_one_group_per_layer():
    out = _by_key(build_source_elements(None, _layered_rows(), REV))
    s = out[group_key("wall/ext/brick-365", "structure")]
    i = out[group_key("wall/ext/brick-365", "insulation")]
    assert s.quantities["area_m2"] == pytest.approx(20.0)
    assert i.quantities["volume_m3"] == pytest.approx(3.2)
    meta = s.attributes["_group_meta"]
    assert meta["type_key"] == "wall/ext/brick-365"
    assert meta["layer_function"] == "structure"
    assert meta["element_keys"] == ["w1", "w2"]
    # Only the structural layer keeps the element class for the matcher's filter.
    assert s.attributes["ifc_class"] == "IfcWall"
    assert i.attributes["ifc_class"] is None
    slab = out[group_key("slab/rc-200", None)]
    assert slab.quantities["area_m2"] == pytest.approx(50.0)
    assert slab.attributes["_count"] == 1


def test_groups_json_wins_and_joins_rows_when_keys_are_omitted():
    doc = {
        "schema": "ddc-groups/1",
        "groups": [
            {
                "type_key": "wall/ext/brick-365",
                "label": "External wall",
                "ifc_class": "IfcWall",
                "count": 2,
                "quantities": {"area_m2": 20.0},
                "layers": [{**x, "area_m2": 20.0} for x in LAYERS],
                "classification": {"din276": "331", "cwicr_hint": "masonry external wall"},
            }
        ],
    }
    out = _by_key(build_source_elements(doc, _layered_rows(), REV))
    assert set(out) == {group_key("wall/ext/brick-365", "structure"), group_key("wall/ext/brick-365", "insulation")}
    s = out[group_key("wall/ext/brick-365", "structure")]
    assert s.attributes["type_name"] == "masonry external wall"
    assert s.attributes["_group_meta"]["element_keys"] == ["w1", "w2"]
    assert s.attributes["_count"] == 2


def test_editor_layer_rows_guessed_function_and_missing_weight():
    rows = [
        _row(
            "w1",
            "wall/x",
            10.0,
            props=json.dumps(
                {
                    "DDC_Layers": [
                        {"i": 0, "material": "brick", "function": "structure", "function_source": "stored",
                         "thickness_m": 0.24, "area_net_m2": 10.0, "volume_m3": 2.4},
                        {"i": 1, "material": "EPS", "function": "insulation", "function_source": "guessed",
                         "thickness_m": 0.1, "area_net_m2": 10.0, "volume_m3": 1.0},
                        {"i": 2, "material": "brick", "function": "structure", "function_source": "stored",
                         "thickness_m": 0.115, "area_net_m2": 10.0, "volume_m3": 1.15},
                    ],
                    "DDC_QtyReason.weight_kg": "no_density",
                    "DDC_QtyLayer.weight_kg": "layer 2 EPS: no density",
                }
            ),
        )
    ]  # fmt: skip
    out = _by_key(build_source_elements(None, rows, REV))
    assert set(out) == {
        group_key("wall/x", "structure"),
        group_key("wall/x", "insulation"),
        group_key("wall/x", "structure#2"),
    }
    assert out[group_key("wall/x", "structure#2")].quantities["volume_m3"] == pytest.approx(1.15)
    ins = out[group_key("wall/x", "insulation")].attributes["_group_meta"]
    assert ins["function_guessed"] is True
    assert ins["needs_review"] == "layer_function_guessed"
    assert out[group_key("wall/x", "structure")].attributes["_group_meta"].get("needs_review") is None
    assert ins["quantity_notes"]["weight_kg"] == {"reason": "no_density", "layer": "layer 2 EPS: no density"}
    assert "weight_kg" not in out[group_key("wall/x", "structure")].quantities
