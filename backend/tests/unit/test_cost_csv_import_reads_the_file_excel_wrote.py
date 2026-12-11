"""A price-list CSV in the encoding and layout Excel writes in a European locale."""

from __future__ import annotations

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
