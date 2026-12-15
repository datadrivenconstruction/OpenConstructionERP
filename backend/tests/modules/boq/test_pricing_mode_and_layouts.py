"""R20 pricing mode per position with the client view, and R22 named column layouts."""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

from app.modules.boq.layouts import (
    RULE_CALCULATED_HAS_FORMULA,
    RULE_COLUMN_NAME_RESERVED,
    RULE_COLUMN_NAME_UNIQUE,
    RULE_COLUMNS_PRESENT,
    RULE_NAME_PRESENT,
    check_layout,
    clean_columns,
    merge_columns,
)
from app.modules.boq.pricing_mode import (
    MODE_BUILDUP,
    MODE_UNIT_PRICE,
    RULE_BUILDUP_WITHOUT_RESOURCES,
    RULE_MODE_KNOWN,
    RULE_PARKED_BUILDUP_DIVERGES,
    RULE_UNIT_PRICE_HAS_RATE,
    buildup_rate,
    check_position,
    client_view_row,
    hours_by_type,
    pricing_mode_of,
)

RESOURCES = [
    {"type": "labor", "unit": "h", "quantity": "2", "unit_rate": "40"},
    {"type": "equipment", "unit": "h", "quantity": "0.5", "unit_rate": "60"},
    {"type": "material", "unit": "m3", "quantity": "0.1", "unit_rate": "150"},
]


def _pos(meta=None, rate="125", unit="m2"):
    return SimpleNamespace(
        id=uuid4(),
        parent_id=None,
        ordinal="02.01",
        description="Paving",
        unit=unit,
        quantity="10",
        unit_rate=rate,
        total="1250",
        metadata_=meta or {},
    )


def test_buildup_rate_is_the_sum_of_quantity_times_rate() -> None:
    assert buildup_rate({"resources": RESOURCES}) == Decimal("125.0")
    assert buildup_rate({"resources": [{"quantity": "0", "unit_rate": "9"}]}) is None
    assert buildup_rate({}) is None


def test_hours_are_labour_and_equipment_hours_only() -> None:
    assert hours_by_type({"resources": RESOURCES}) == {"labor": Decimal("2"), "equipment": Decimal("0.5")}


def test_a_position_without_a_declared_mode_reads_none() -> None:
    assert pricing_mode_of({"resources": RESOURCES}) is None
    assert pricing_mode_of({"pricing_mode": "unit_price"}) == MODE_UNIT_PRICE
    assert pricing_mode_of({"pricing_mode": "weird"}) is None


def test_the_client_view_shows_no_hours_and_no_build_up() -> None:
    meta = {
        "resources": RESOURCES,
        "resource_breakdown": {"labor": {"total": 80}},
        "pricing_mode": MODE_BUILDUP,
        "unit_price_source": {"kind": "tender_award"},
        "custom_fields": {"Alternate": "no"},
    }
    row = client_view_row(_pos(meta))
    assert row["description"] == "Paving"
    assert (row["quantity"], row["unit_rate"], row["total"]) == ("10", "125", "1250")
    assert row["metadata"] == {"custom_fields": {"Alternate": "no"}}
    flat = repr(row)
    assert "labor" not in flat and "resources" not in flat and "equipment" not in flat


def test_pricing_mode_rules() -> None:
    ids = lambda p: [f["rule_id"] for f in check_position(p)]  # noqa: E731
    assert ids(_pos({"pricing_mode": MODE_BUILDUP})) == [RULE_BUILDUP_WITHOUT_RESOURCES]
    assert ids(_pos({"pricing_mode": MODE_UNIT_PRICE}, rate="0")) == [RULE_UNIT_PRICE_HAS_RATE]
    assert ids(_pos({"pricing_mode": "weird"})) == [RULE_MODE_KNOWN]
    assert ids(_pos({"pricing_mode": MODE_BUILDUP, "resources": RESOURCES})) == []
    assert ids(_pos({"pricing_mode": MODE_UNIT_PRICE, "resources": RESOURCES}, rate="140")) == [
        RULE_PARKED_BUILDUP_DIVERGES
    ]
    assert ids(_pos({"pricing_mode": MODE_UNIT_PRICE, "resources": RESOURCES}, rate="125")) == []
    assert ids(_pos({})) == []


COLUMNS = [
    {"name": "sub_quote", "display_name": "Sub quote", "column_type": "number", "extra": "x"},
    {"name": "markup_pct", "display_name": "Markup %", "column_type": "number"},
    {"name": "alternate", "display_name": "Alternate", "column_type": "select", "options": ["yes", "no"]},
]


def test_clean_columns_keeps_definitions_and_renumbers() -> None:
    cleaned = clean_columns(COLUMNS)
    assert [c["sort_order"] for c in cleaned] == [0, 1, 2]
    assert "extra" not in cleaned[0]


def test_layout_rules() -> None:
    assert check_layout("Company", clean_columns(COLUMNS)) == []
    rules = lambda n, c: {f["rule_id"] for f in check_layout(n, clean_columns(c))}  # noqa: E731
    assert RULE_NAME_PRESENT in rules(" ", COLUMNS)
    assert RULE_COLUMNS_PRESENT in rules("x", [])
    assert RULE_COLUMN_NAME_RESERVED in rules("x", [{"name": "Quantity", "column_type": "text"}])
    assert RULE_COLUMN_NAME_UNIQUE in rules("x", [COLUMNS[0], COLUMNS[0]])
    assert RULE_CALCULATED_HAS_FORMULA in rules("x", [{"name": "c", "column_type": "calculated"}])


def test_merging_a_layout_keeps_the_bills_own_columns() -> None:
    existing = clean_columns([{"name": "alternate", "display_name": "Mine", "column_type": "text"}])
    merged, added, kept = merge_columns(existing, clean_columns(COLUMNS), replace=False)
    assert [c["name"] for c in merged] == ["alternate", "sub_quote", "markup_pct"]
    assert merged[0]["display_name"] == "Mine"
    assert added == ["sub_quote", "markup_pct"] and kept == ["alternate"]


def test_replacing_takes_the_layout_as_is() -> None:
    merged, added, kept = merge_columns([{"name": "old", "column_type": "text"}], clean_columns(COLUMNS), replace=True)
    assert [c["name"] for c in merged] == ["sub_quote", "markup_pct", "alternate"]
    assert kept == [] and len(added) == 3


async def test_the_registered_rule_reports_a_contradicting_mode_in_words() -> None:
    from app.core.validation.engine import ValidationContext
    from app.modules.boq.validators import PricingModeIsConsistent

    positions = [
        {"id": "p1", "ordinal": "02.01", "unit": "m2", "unit_rate": "0", "metadata": {"pricing_mode": MODE_UNIT_PRICE}},
        {"id": "p2", "ordinal": "02.02", "unit": "m2", "unit_rate": "5", "metadata": {"pricing_mode": MODE_BUILDUP}},
        {"id": "p3", "ordinal": "02.03", "unit": "m2", "unit_rate": "5", "metadata": {}},
    ]

    results = await PricingModeIsConsistent().validate(ValidationContext(data={"positions": positions}))

    assert [r.element_ref for r in results] == ["p1", "p2"]
    assert "02.01" in results[0].message and "zero" in results[0].message
    assert "no resource row" in results[1].message
    assert all(not r.passed for r in results)
