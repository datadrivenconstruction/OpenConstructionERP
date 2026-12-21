"""A price-list CSV in the encoding and layout Excel writes in a European locale."""

from __future__ import annotations

import io

import pytest

from app.modules.costs.router import _csv_headers_and_sample, _parse_cost_rows_from_csv

_TEXT = "Code;Beschreibung;Einheit;Preis\r\nA-1;Beton „C30/37“ 25 €;m³;1.234,50\r\nA-2;Bäume fällen;Stk;12,5\r\n"


def _rows(raw: bytes) -> list[dict[str, str]]:
    rows, _mapped = _parse_cost_rows_from_csv(raw)
    return rows


@pytest.mark.parametrize(
    "raw",
    [
        _TEXT.encode("cp1252", errors="replace").replace(b"?", b'"'),  # German Excel "CSV": Windows-1252
        _TEXT.encode("utf-8-sig"),
        _TEXT.encode("utf-16"),  # Excel "Unicode text"
    ],
    ids=["cp1252", "utf8-bom", "utf16"],
)
def test_texts_and_the_semicolon_layout_are_read(raw: bytes) -> None:
    rows = _rows(raw)

    assert len(rows) == 2
    assert rows[1]["description"] == "Bäume fällen"
    assert rows[0]["unit"] == "m³"
    assert rows[0]["rate"] == "1.234,50"


def test_the_euro_sign_of_a_windows_file_is_not_a_control_character() -> None:
    rows = _rows("Code;Beschreibung;Einheit;Preis\r\nA-1;Pauschale 25 €;Stk;5\r\n".encode("cp1252"))

    assert rows[0]["description"] == "Pauschale 25 €"


def test_a_sep_line_above_the_header_is_skipped() -> None:
    raw = "sep=;\r\nCode;Beschreibung;Einheit;Preis\r\nA-1;Wand;m2;5,5\r\n".encode("utf-8-sig")

    assert _rows(raw)[0]["description"] == "Wand"
    headers, sample = _csv_headers_and_sample(raw)
    assert headers[0] == "Code" and sample[0][3] == "5,5"


def test_a_large_file_is_read_row_by_row_not_held_as_a_list() -> None:
    import tracemalloc

    from app.modules.costs.router import _CostRows

    line = "A-{0};Beschreibung Größe {0};m³;12,5\r\n"
    raw = ("Code;Beschreibung;Einheit;Preis\r\n" + "".join(line.format(i) for i in range(60000))).encode("cp1252")
    rows, _mapped = _parse_cost_rows_from_csv(raw)
    assert isinstance(rows, _CostRows)

    tracemalloc.start()
    count = sum(1 for _ in rows)
    _current, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    assert count == 60000 == len(rows)
    assert peak < len(raw) * 2, "the rows were materialised"


def test_a_lone_1_234_follows_the_decimal_comma_of_its_column() -> None:
    from app.modules.costs.router import _rate_dot_convention, _safe_float

    assert _rate_dot_convention(["1.234", "12,5", "3.456,78"]) is True
    assert _safe_float("1.234", dot_thousands=True) == 1234.0
    assert _rate_dot_convention(["1.234", "12.5", "1,234.50"]) is False
    assert _safe_float("1.234", dot_thousands=False) == 1.234


def test_a_lone_1_250_follows_the_decimal_point_of_its_column() -> None:
    from app.modules.costs.router import _rate_dot_convention, _safe_float

    # A US price list: "$1,250" beside "$1,250.50" is one thousand two hundred fifty, not 1.25.
    assert _rate_dot_convention(["$1,250", "$1,250.50", "12.5"]) is False
    assert _safe_float("$1,250", dot_thousands=False) == 1250.0
    assert _safe_float("(1,250)", dot_thousands=False) == -1250.0
    # A column that writes decimal commas, or never says, keeps the single comma a decimal.
    assert _safe_float("1,250", dot_thousands=True) == 1.25
    assert _safe_float("1,250") == 1.25


def test_a_column_that_never_says_stays_ambiguous() -> None:
    from app.modules.costs.router import _is_ambiguous_dot_number, _rate_dot_convention

    assert _rate_dot_convention(["1.234", "2.500", "7"]) is None
    assert _is_ambiguous_dot_number("1.234") and not _is_ambiguous_dot_number("1.23")


def test_an_xlsx_price_list_is_read_lazily_and_matches_its_cells() -> None:
    from openpyxl import Workbook

    from app.modules.costs.router import _CostXlsxRows, _parse_cost_rows_from_excel

    wb = Workbook()
    ws = wb.active
    ws.append(["Code", "Beschreibung", "Einheit", "Preis"])
    for i in range(3000):
        ws.append([f"A-{i}", f"Größe {i}", "m³", 12.5 if i % 2 else "1.234,50"])
    ws.append([None, None, None, None])
    buffer = io.BytesIO()
    wb.save(buffer)

    rows, mapped = _parse_cost_rows_from_excel(buffer.getvalue())

    assert isinstance(rows, _CostXlsxRows) and {"code", "description", "rate"} <= mapped
    assert len(rows) == 3000 == sum(1 for _ in rows)
    assert rows[1]["rate"] == 12.5 and rows[0]["rate"] == "1.234,50" and rows[2999]["description"] == "Größe 2999"
