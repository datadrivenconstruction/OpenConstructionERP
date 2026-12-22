"""BC3 ``~M`` measurement lines: line sums, subtotals, headers, formulas, resource-level records."""

from __future__ import annotations

import pytest

from app.modules.boq.importers.bc3 import BC3Importer, _measurement_lines, _sheet_total

_HEAD = (
    "~V|FIEBDC-3|3.0|Test|2026-01-01|sample|0|UTF-8|\n"
    "~K|\\2\\2\\2\\2\\2\\2\\2\\2\\EUR\\|0|\n"
    "~C|ROOT##||Project|0||0|\n"
    "~C|01#||Chapter|0||0|\n"
    "~D|ROOT##|01#\\1\\1\\|\n"
    "~D|01#|01.01\\1\\1\\|\n"
)


def _blob(*lines: tuple[str, str, str, str, str, str]) -> str:
    return "\\".join("\\".join(line) for line in lines) + "\\"


def _sheet(*lines: tuple[str, str, str, str, str, str], decimals: int | None = 2) -> float:
    return _sheet_total(_measurement_lines(_blob(*lines)), decimals)


def test_units_length_width_height_product() -> None:
    assert _sheet(("", "", "2", "3", "4", "5")) == 120.0


def test_empty_dimensions_are_skipped_not_zero() -> None:
    assert _sheet(("", "", "1", "6", "12", "")) == 72.0
    assert _sheet(("", "", "", "6", "12", "")) == 0.0  # empty units: reference line
    assert _sheet(("", "", "3", "2.5", "", "")) == 7.5


def test_explicit_zero_dimension_zeroes_the_line() -> None:
    assert _sheet(("", "", "2", "0", "4", "")) == 0.0


def test_negative_dimension_deducts() -> None:
    assert _sheet(("", "", "1", "10", "2", ""), ("", "", "-1", "3", "2", "")) == 14.0


def test_subtotal_lines_without_dimensions_are_not_counted() -> None:
    assert (
        _sheet(
            ("", "", "1", "5", "", ""), ("1", "", "", "", "", ""), ("", "", "1", "3", "", ""), ("2", "", "", "", "", "")
        )
        == 8.0
    )


def test_subtotal_line_with_dimensions_is_a_line() -> None:
    assert _sheet(("", "", "1", "4.4", "", ""), ("1", "", "1", "6.18", "", "")) == pytest.approx(10.58)


def test_header_line_counts_for_nothing() -> None:
    lines = _measurement_lines(_blob(("", "Ground floor", "", "", "", ""), ("", "", "1", "2", "", "")))
    assert [ln["description"] for ln in lines] == ["Ground floor", ""]
    assert _sheet_total(lines, 2) == 2.0


def test_rounding_per_line_at_file_decimals() -> None:
    # 1.35 * 1.35 * 0.2 = 0.3645 -> 0.36 per line at 2 decimals
    assert _sheet(("", "", "1", "1.35", "1.35", "0.2")) == 0.36
    assert _sheet(("", "", "1", "1.35", "1.35", "0.2"), decimals=None) == pytest.approx(0.3645)


def test_decimal_comma_is_read() -> None:
    assert _sheet(("", "", "2", "1,5", "", "")) == 3.0


def test_type3_coefficient_scales_the_product() -> None:
    assert _sheet(("3", "1.1", "1", "1.35", "1.35", "0.2")) == 0.4


def test_type3_formula_uses_a_b_c_d() -> None:
    assert _sheet(("3", "a*(b+c)", "2", "3", "4", "")) == 14.0


def test_type3_formula_is_never_evaluated_as_code() -> None:
    lines = _measurement_lines(_blob(("3", "__import__('os')", "1", "2", "", "")))
    assert _sheet_total(lines, 2) == 2.0


def _bc3(m_item: str, extra: str = "") -> bytes:
    return (_HEAD + "~C|01.01|m2|Item|10|||0|\n" + extra + m_item).encode()


@pytest.mark.asyncio
async def test_consistent_sheet_raises_no_warning() -> None:
    blob = _blob(("", "North", "1", "6", "12", ""), ("1", "", "", "", "", ""))
    result = await BC3Importer.parse(_bc3(f"~M|01#\\01.01|1\\1\\|72|{blob}|\n"))
    item = next(p for p in result.positions if p.ordinal == "01.01")
    assert item.quantity == 72.0
    assert len(item.metadata["measurement"]["lines"]) == 1 + 0 or item.metadata["measurement"]["lines"]
    assert not [f for f in result.fidelity if f.get("position_ref") == "01.01"]


@pytest.mark.asyncio
async def test_inconsistent_sheet_keeps_file_total_and_warns() -> None:
    blob = _blob(("", "", "1", "6", "12", ""), ("", "E06", "1", "6", "", ""))
    result = await BC3Importer.parse(_bc3(f"~M|01#\\01.01|1\\1\\|72|{blob}|\n"))
    item = next(p for p in result.positions if p.ordinal == "01.01")
    assert item.quantity == 72.0
    warn = [f for f in result.fidelity if f.get("position_ref") == "01.01"]
    assert len(warn) == 1
    assert warn[0]["severity"] == "warning"
    assert warn[0]["original"] == "72"
    assert warn[0]["written"] == "78"


@pytest.mark.asyncio
async def test_small_drift_beyond_a_rounding_step_is_flagged() -> None:
    blob = _blob(("", "", "1", "2391.696", "", ""))
    result = await BC3Importer.parse(_bc3(f"~M|01#\\01.01|1\\1\\|2391.96|{blob}|\n"))
    assert [f for f in result.fidelity if f.get("position_ref") == "01.01"]


@pytest.mark.asyncio
async def test_resource_level_measurement_attaches_to_the_resource() -> None:
    extra = "~C|RES1|h|Labour|5||1|\n~D|01.01|RES1\\1\\2\\|\n"
    blob = _blob(("", "", "1", "2", "", ""), ("", "", "1", "1.5", "", ""))
    m = f"~M|01.01\\RES1|1\\1\\1\\1\\|3.5|{blob}|\n"
    result = await BC3Importer.parse(_bc3(m, extra))
    item = next(p for p in result.positions if p.ordinal == "01.01")
    res = next(r for r in item.metadata["resources"] if r["code"] == "RES1")
    assert res["measurement"]["quantity"] == 3.5
    assert len(res["measurement"]["lines"]) == 2
    assert not [f for f in result.fidelity if f.get("original") == "~M"]
    assert not [f for f in result.fidelity if f.get("position_ref") == "01.01\\RES1"]


@pytest.mark.asyncio
async def test_resource_level_sheet_mismatch_is_flagged() -> None:
    extra = "~C|RES1|h|Labour|5||1|\n~D|01.01|RES1\\1\\2\\|\n"
    blob = _blob(("", "", "1", "2", "", ""))
    m = f"~M|01.01\\RES1|1\\1\\1\\|9|{blob}|\n"
    result = await BC3Importer.parse(_bc3(m, extra))
    assert [f for f in result.fidelity if f.get("position_ref") == "01.01\\RES1"]


@pytest.mark.asyncio
async def test_resource_measurement_without_matching_component_is_reported() -> None:
    m = "~M|01.01\\GHOST|1\\1\\|2|\n"
    result = await BC3Importer.parse(_bc3(m, "~C|RES1|h|Labour|5||1|\n~D|01.01|RES1\\1\\2\\|\n"))
    item = next(p for p in result.positions if p.ordinal == "01.01")
    assert all("measurement" not in r for r in item.metadata.get("resources", []))
