"""Resource type of a cost item: spellings, validation, import column mapping and encoding."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.modules.costs.resource_type import normalize_classification, parse_resource_type, resource_type_of
from app.modules.costs.router import _parse_cost_rows_from_csv, _repair_mojibake
from app.modules.costs.schemas import CostItemCreate, CostItemUpdate


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Labor", "labor"),
        ("Labour", "labor"),
        ("L", "labor"),
        ("Material", "material"),
        ("M", "material"),
        ("Materials Cost", "material"),
        ("Equipment", "equipment"),
        ("E", "equipment"),
        ("Plant", "equipment"),
        ("Sub", "subcontractor"),
        ("", None),
        ("gizmo", None),
    ],
)
def test_spellings(raw: str, expected: str | None) -> None:
    assert parse_resource_type(raw) == expected


def test_create_canonicalises_and_rejects_unknown_type() -> None:
    item = CostItemCreate(code="X", unit="m", rate=1, classification={"resource_type": "Labour"})
    assert item.classification["resource_type"] == "labor"
    with pytest.raises(ValidationError):
        CostItemCreate(code="X", unit="m", rate=1, classification={"resource_type": "gizmo"})


def test_empty_type_clears_it_on_update() -> None:
    upd = CostItemUpdate(classification={"collection": "Steel", "resource_type": ""})
    assert upd.classification == {"collection": "Steel"}
    assert resource_type_of(upd.classification) is None
    assert normalize_classification({"collection": "a"}) == {"collection": "a"}


def test_import_maps_a_type_column_and_reads_cp1252_dash() -> None:
    text = "Code;Description;Unit;Price;Type\r\nA-1;Rebar \u2014 grade 60;t;900;Material\r\nA-2;Crew;h;45;L\r\n"
    rows, mapped = _parse_cost_rows_from_csv(text.encode("cp1252"))

    assert "resource_type" in mapped
    got = list(rows)
    assert got[0]["description"] == "Rebar \u2014 grade 60"
    assert [parse_resource_type(r["resource_type"]) for r in got] == ["material", "labor"]


def test_already_garbled_dash_is_repaired() -> None:
    garbled = "Rebar \u2014 grade 60".encode().decode("cp1252")
    assert "\u00e2\u20ac" in garbled
    assert _repair_mojibake(garbled) == "Rebar \u2014 grade 60"
    assert _repair_mojibake("Plain text") == "Plain text"
