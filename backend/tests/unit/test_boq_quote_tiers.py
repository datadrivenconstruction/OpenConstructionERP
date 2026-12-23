# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Quote tiers: the cost split of variants of one bill, and the China site-cost rule."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.core.register_export import build_register_xlsx
from app.modules.boq import quote_tiers as qt


def _pos(pid: str, ordinal: str, qty: str, total: str, resources=None, **meta):
    meta = dict(meta)
    if resources is not None:
        meta["resources"] = resources
    meta.setdefault("lineage_key", pid)
    return {
        "id": pid,
        "parent_id": None,
        "ordinal": ordinal,
        "description": f"Item {ordinal}",
        "unit": "m2",
        "quantity": qty,
        "total": total,
        "metadata": meta,
    }


def _bill(tile_rate: str):
    """Tiling position 10 m2: tile (main), adhesive (auxiliary), labour; plus a site-cost lump sum."""
    resources = [
        {"type": "material", "name": "Tile", "quantity": 1, "unit_rate": tile_rate, "total": tile_rate},
        {
            "type": "material",
            "name": "Adhesive",
            "quantity": 1,
            "unit_rate": "5",
            "total": "5",
            "material_role": "auxiliary",
        },
        {"type": "labor", "name": "Tiler", "quantity": 1, "unit_rate": "15", "total": "15"},
    ]
    total = (Decimal(tile_rate) + 20) * 10
    return {
        "positions": [
            _pos("p1", "01", "10", str(total), resources),
            _pos("p2", "02", "1", "300", None, cost_nature="site"),
        ],
        "sections": [],
        "markups": [{"amount": "50"}],
    }


def test_split_separates_main_auxiliary_labour_and_site() -> None:
    tier = qt.tier_from_structured("low", "Low", _bill("20"))
    assert tier.split["material_main"] == Decimal(200)
    assert tier.split["material_auxiliary"] == Decimal(50)
    assert tier.split["labour"] == Decimal(150)
    assert tier.split["site_costs"] == Decimal(300)
    assert tier.total == Decimal(750)


def test_what_resources_do_not_explain_stays_in_other_so_tiers_add_up() -> None:
    split = qt.split_position({"resources": [{"type": "labor", "total": "10"}]}, "2", "30")
    assert split == {"labour": Decimal(20), "other": Decimal(10)}
    assert sum(qt.split_position({}, "1", "42").values()) == Decimal(42)


def test_summary_columns_follow_the_tiers_and_sum_to_the_grand_total() -> None:
    tiers = qt.tiers_in_order([("high", _bill("60"), "High"), ("low", _bill("20"), "Low"), ("mid", _bill("40"), "Mid")])
    assert [t.key for t in tiers] == ["low", "mid", "high"]
    rows = qt.summary_rows(tiers)
    by = {r[0]: r[1:] for r in rows}
    assert by["material_main"] == [Decimal(200), Decimal(400), Decimal(600)]
    assert by["material_auxiliary"] == [Decimal(50)] * 3
    totals = [sum(r[i + 1] for r in rows) for i in range(3)]
    assert totals == [t.total for t in tiers]


def test_documents_render_in_both_views() -> None:
    tiers = qt.tiers_in_order([("low", _bill("20"), "Low"), ("high", _bill("60"), "High")])
    for view in ("summary", "positions"):
        doc = qt.comparison_document(tiers, view=view, project_name="P", country=None, currency="USD", locale="en")
        assert len(doc.columns) == (3 if view == "summary" else 5)
        assert doc.rows
        assert build_register_xlsx(doc).getvalue()[:2] == b"PK"


def test_lump_sum_measures_of_a_gb50500_bill_are_site_costs_only_with_the_china_rule(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.modules.china_pack import quote_tiers as cn

    # An application boot earlier in the run leaves the China rule registered.
    monkeypatch.setattr(qt, "_SITE_RULES", {})
    bill = {
        "positions": [_pos("m", "01", "1", "900", None, cn_measure_basis="lump_sum")],
        "sections": [],
        "markups": [],
    }
    assert qt.tier_from_structured("low", "L", bill).split == {"other": Decimal(900)}
    cn.register()
    assert qt.tier_from_structured("low", "L", bill).split == {"site_costs": Decimal(900)}


@pytest.mark.parametrize("kind", ["Labour", "labour", "operator"])
def test_labour_spellings_land_in_labour(kind: str) -> None:
    assert qt.resource_category({"type": kind}) == "labour"
