"""A schedule on a sheet full of linework is read, or the sheet is named as not read (issue 967)."""

from __future__ import annotations

import pytest
from reportlab.pdfgen import canvas

from app.modules.takeoff import pdf_extract_worker as worker
from app.modules.takeoff.schedules import grid
from app.modules.takeoff.schedules.pipeline import analyze_pdf
from app.modules.takeoff.service import _parse_drawing_records

_ROWS = [["MARK", "TYPE", "WIDTH", "HEIGHT"]] + [[f"D{i:02d}", "Flush", "900", "2100"] for i in range(1, 13)]


@pytest.fixture(scope="module")
def sheet(tmp_path_factory: pytest.TempPathFactory) -> str:
    """A ruled door schedule beside 7,000 separate elevation lines."""
    path = tmp_path_factory.mktemp("heavy") / "heavy.pdf"
    pdf = canvas.Canvas(str(path), pagesize=(1190, 842))
    xs = [60, 120, 220, 280, 340]
    ys = [780 - 16 * i for i in range(len(_ROWS) + 1)]
    pdf.grid(xs, ys)
    pdf.setFont("Helvetica", 8)
    for row, y in zip(_ROWS, ys[1:], strict=True):
        for text, x in zip(row, xs, strict=False):
            pdf.drawString(x + 3, y + 5, text)
    for i in range(7000):
        x, y = 450 + (i % 100) * 7, 60 + (i // 100) * 10
        pdf.line(x, y, x + 4, y)
    pdf.showPage()
    pdf.save()
    return str(path)


def test_the_schedule_reader_reads_the_heavy_sheet(sheet: str) -> None:
    result = analyze_pdf(sheet)
    assert result["unread_pages"] == []
    assert [len(s["rows"]) for s in result["schedules"]] == [12]


def test_a_sheet_over_the_line_bound_is_named(sheet: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(grid, "MAX_SEGMENTS", 100)
    assert analyze_pdf(sheet)["unread_pages"] == [{"page": 1, "reason": "heavy"}]


def test_a_sheet_not_reached_in_time_is_named(sheet: str) -> None:
    assert analyze_pdf(sheet, budget_s=-1.0)["unread_pages"] == [{"page": 1, "reason": "time"}]


def test_extract_tables_reads_the_sheet_the_upload_skipped(sheet: str) -> None:
    assert worker.extract_pdf_data(sheet, None)["pages"][0]["tables"] == []
    records = list(worker.iter_drawing_tables(sheet, None))
    assert records[0] == {"drawing_pages": [1]}
    assert records[1]["tables"][0][1][0] == "D01"


def test_a_sheet_over_the_object_bound_is_listed_and_not_read(sheet: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(worker, "ON_DEMAND_OBJECT_LIMIT", 100)
    assert list(worker.iter_drawing_tables(sheet, None)) == [{"drawing_pages": [1]}]


def test_a_stopped_reader_keeps_the_sheets_it_finished() -> None:
    stdout = b'{"drawing_pages": [2, 5]}\n{"page": 2, "tables": []}\n{"page": 5, "tab'
    assert _parse_drawing_records(stdout) == ({2: []}, [5])
    assert _parse_drawing_records(b"") is None
