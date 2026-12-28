# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Bar bending schedule arithmetic and its rule set, without a database."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from types import SimpleNamespace

import pytest

from app.core.validation.engine import ValidationContext
from app.modules.rebar_schedule.bbs import (
    BbsError,
    compute_row,
    cut_length,
    render_csv,
    shape_codes,
    totals_by_diameter,
    unit_weight,
)
from app.modules.rebar_schedule.bbs_validators import (
    CutLengthCurrentRule,
    LapLengthMinRule,
    TotalVsBoqRule,
    UnitWeightRule,
)

D = Decimal


@pytest.mark.parametrize(
    ("dia", "mass", "figures"),
    # IS 1786:2008, table 1, nominal mass per metre.
    [("6", "0.222", "0.001"), ("8", "0.395", "0.001"), ("10", "0.617", "0.001"), ("12", "0.888", "0.001")]
    + [("16", "1.58", "0.01"), ("20", "2.47", "0.01"), ("25", "3.85", "0.01"), ("32", "6.31", "0.01")]
    + [("36", "7.99", "0.01"), ("40", "9.86", "0.01")],
)
def test_unit_weight_rounds_to_the_published_mass_table(dia: str, mass: str, figures: str) -> None:
    assert unit_weight(D(dia)).quantize(D(figures), ROUND_HALF_UP) == D(mass)


def test_every_formula_names_its_source() -> None:
    assert all(c["source"].startswith(("BS 8666:2020, ", "IS 2502:1963, ")) for c in shape_codes())


@pytest.mark.parametrize(
    ("standard", "code", "dia", "dims", "expected"),
    [
        # BS 8666:2020 shape charts; r = 2d = 24 at 12 mm.
        ("BS8666", "22", "12", {"A": "300", "B": "1000", "C": "150", "D": "400"}, "1743"),  # 1785.5 - 12 - 31.2
        ("BS8666", "33", "16", {"A": "600", "B": "200", "C": "150"}, "1776"),  # 1200 + 340 + 300 - 64
        ("BS8666", "12", "20", {"A": "500", "B": "800", "C": "150"}, "1212"),  # 1300 - 64.5 - 24 = 1211.5
        ("BS8666", "77", "10", {"A": "400", "B": "75", "C": "10"}, "12253"),  # 10 x pi x 390 = 12252.2
        ("BS8666", "99", "12", {"A": "2345.5"}, "2345.5"),
        # IS 2502:1963, rounded up to 25 mm by clause 5.1.1.
        ("IS2502", "III-C", "12", {"A": "3000", "B": "155"}, "3325"),  # 3310, H = 155 for cold worked steel
        ("IS2502", "V-A", "16", {"A": "500", "B": "900", "C": "64"}, "1375"),  # 1400 - 32 - 16 = 1352
        ("IS2502", "VIII-A", "8", {"A": "400", "B": "200"}, "1400"),  # 1200 + 192 = 1392
        ("IS2502", "VIII-B", "8", {"A": "400", "B": "200"}, "1375"),  # 1200 + 160 = 1360
        ("IS2502", "IX-C", "8", {"A": "300", "B": "60", "C": "5"}, "4925"),  # 5 x pi x 308 + 64 = 4902
        ("IS2502", "OTHER", "8", {"A": "1234"}, "1234"),
    ],
)
def test_published_formulas(standard: str, code: str, dia: str, dims: dict[str, str], expected: str) -> None:
    assert cut_length(standard, code, D(dia), {k: D(v) for k, v in dims.items()}) == D(expected)


def test_a_steep_helix_is_refused_because_the_formula_does_not_cover_it() -> None:
    with pytest.raises(BbsError, match="OTHER"):
        cut_length("IS2502", "IX-C", D("8"), {"A": D("300"), "B": D("61"), "C": D("5")})


@pytest.mark.asyncio
async def test_a_length_from_an_older_formula_is_reported() -> None:
    base = {"member": "C1", "diameter_mm": D("16"), "shape_standard": "BS8666"}
    dims = {"A": D("600"), "B": D("200"), "C": D("150")}
    rows = [
        {**base, "bar_mark": "1", "shape_code": "33", "dims": dims, "cut_length_mm": D("1710")},
        {**base, "bar_mark": "2", "shape_code": "33", "dims": dims, "cut_length_mm": D("1776.0")},
        {
            **base,
            "bar_mark": "3",
            "shape_standard": "IS2502",
            "shape_code": "F",
            "dims": dims,
            "cut_length_mm": D("1265"),
        },
    ]
    results = await CutLengthCurrentRule().validate(ValidationContext(data={"rows": rows}))
    assert [r.passed for r in results] == [False, True, False]
    assert "gives 1776 mm" in results[0].message and "no confirmed formula" in results[2].message


def test_every_shape_code_evaluates() -> None:
    codes = shape_codes()
    assert {c["standard"] for c in codes} == {"BS8666", "IS2502"}
    for c in codes:
        dims = dict.fromkeys(c["dimensions"], D("600"))
        if "max_b_of_a" in c:
            dims["B"] = D("120")
        assert cut_length(c["standard"], c["code"], D("12"), dims) > 0, c


def test_bs8666_shape_21_deducts_radius_and_two_diameters() -> None:
    # 16 mm bar: r = 2d = 32; 300 + 1000 + 300 - 32 - 32 = 1536
    assert cut_length("BS8666", "21", D("16"), {"A": D("300"), "B": D("1000"), "C": D("300")}) == D("1536")


def test_missing_dimension_is_refused() -> None:
    with pytest.raises(BbsError, match="B"):
        cut_length("BS8666", "11", D("12"), {"A": D("500")})


def test_row_totals_and_diameter_summary() -> None:
    row = compute_row(
        standard="BS8666",
        code="00",
        diameter_mm=D("12"),
        dims={"A": D("6000")},
        members_count=4,
        bars_per_member=10,
    )
    assert row["total_length_m"] == D("240.000")
    assert row["weight_kg"] == D("213.072")
    rows = [
        SimpleNamespace(diameter_mm=D("12"), members_count=4, bars_per_member=10, **row),
        SimpleNamespace(diameter_mm=D("12.00"), members_count=1, bars_per_member=5, **row),
    ]
    totals = totals_by_diameter(rows)
    assert len(totals) == 1
    assert totals[0]["bar_count"] == 45


def test_csv_has_header_rows_and_totals() -> None:
    row = SimpleNamespace(
        member="B1",
        bar_mark="01",
        shape_standard="BS8666",
        shape_code="00",
        diameter_mm=D("12"),
        dim_a=D("6000"),
        dim_b=None,
        dim_c=None,
        dim_d=None,
        dim_e=None,
        members_count=1,
        bars_per_member=2,
        cut_length_mm=D("6000"),
        total_length_m=D("12.000"),
        unit_weight_kg_m=D("0.8878"),
        weight_kg=D("10.654"),
        steel_grade=None,
        lap_length_mm=None,
        notes=None,
    )
    text = render_csv([row])
    assert text.splitlines()[0].startswith("member,bar_mark")
    assert "B1,01,BS8666,00,12" in text
    assert "12,2,12.000,10.654" in text


def _ctx(data: dict) -> ValidationContext:
    return ValidationContext(data=data)


@pytest.mark.asyncio
async def test_lap_length_rule_uses_configured_multiple() -> None:
    rows = [{"member": "C1", "bar_mark": "1", "diameter_mm": D("16"), "lap_length_mm": D("640")}]
    short = await LapLengthMinRule().validate(_ctx({"rows": rows, "lap_multiple": D("50")}))
    ok = await LapLengthMinRule().validate(_ctx({"rows": rows, "lap_multiple": D("40")}))
    assert not short[0].passed
    assert ok[0].passed


@pytest.mark.asyncio
async def test_unit_weight_rule_flags_a_wrong_figure() -> None:
    rows = [{"member": "C1", "bar_mark": "1", "diameter_mm": D("16"), "unit_weight_kg_m": D("1.21")}]
    res = await UnitWeightRule().validate(_ctx({"rows": rows}))
    assert not res[0].passed


@pytest.mark.asyncio
async def test_total_vs_boq_in_tonnes_with_tolerance() -> None:
    rows = [{"weight_kg": D("1030"), "boq_position_id": "p1"}]
    positions = {"p1": {"ordinal": "05.010", "unit": "t", "quantity": "1"}}
    within = await TotalVsBoqRule().validate(_ctx({"rows": rows, "positions": positions, "tolerance_pct": D("5")}))
    beyond = await TotalVsBoqRule().validate(_ctx({"rows": rows, "positions": positions, "tolerance_pct": D("2")}))
    assert within[0].passed
    assert not beyond[0].passed
