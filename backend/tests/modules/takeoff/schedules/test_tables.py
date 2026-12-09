# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Tables and schedules read off generated sheets whose cells are known exactly.

The generator records where every cell's text was drawn, in displayed page space,
through the same translate/rotate the PDF gets. A citation box must land on that
text, also when the table is turned or the whole page carries /Rotate.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.modules.takeoff.schedules.classify import Schedule, build_schedule
from app.modules.takeoff.schedules.grid import Table, find_tables
from app.modules.takeoff.schedules.reader import read_pdf_pages
from tests.modules.takeoff.schedules import sheetgen as g

TOL = 2.5  # points


def _tables(path: Path) -> list[Table]:
    out: list[Table] = []
    for page in read_pdf_pages(str(path)):
        out.extend(find_tables(page))
    return out


def _schedules(path: Path) -> list[Schedule]:
    res = []
    for i, t in enumerate(_tables(path)):
        s = build_schedule(t, i)
        if s:
            res.append(s)
    return res


def _close(box: tuple[float, float, float, float], truth: g.Placed) -> bool:
    return (
        abs(box[0] - truth.x0) <= TOL
        and abs(box[1] - truth.y0) <= TOL
        and abs(box[2] - truth.x1) <= TOL
        and abs(box[3] - truth.y1) <= TOL
    )


def _assert_cells_on_truth(sheet: g.Sheet, table: Table) -> None:
    grid = table.grid()
    checked = 0
    for (_, r, c), placed in sheet.cells.items():
        cell = grid[r][c]
        assert cell is not None
        assert cell.text.replace("\n", " ") == placed.text, (r, c)
        b = cell.box
        assert _close((b.x0, b.y0, b.x1, b.y1), placed), (r, c, placed.text, b, placed)
        checked += 1
    assert checked >= 20


LAYOUTS = [
    pytest.param(True, 0, 0, id="ruled"),
    pytest.param(False, 0, 0, id="unruled"),
    pytest.param(True, 90, 0, id="ruled-table-rot90"),
    pytest.param(False, 270, 0, id="unruled-table-rot270"),
    pytest.param(True, 180, 0, id="ruled-table-rot180"),
    pytest.param(True, 0, 90, id="ruled-page-rot90"),
    pytest.param(False, 0, 180, id="unruled-page-rot180"),
    pytest.param(True, 0, 270, id="ruled-page-rot270"),
    pytest.param(False, 90, 270, id="unruled-table-and-page-rotated"),
]


@pytest.mark.parametrize(("ruled", "rotate_table", "page_rotate"), LAYOUTS)
def test_door_schedule_cells_land_on_their_text(
    tmp_path: Path, ruled: bool, rotate_table: int, page_rotate: int
) -> None:
    sheet = g.door_schedule_sheet(tmp_path / "d.pdf", ruled=ruled, rotate_table=rotate_table, page_rotate=page_rotate)
    tables = _tables(sheet.path)
    assert len(tables) == 1
    t = tables[0]
    assert (t.n_rows, t.n_cols, t.ruled) == (5, 8, ruled)
    assert t.caption == "DOOR SCHEDULE"
    _assert_cells_on_truth(sheet, t)


@pytest.mark.parametrize(("ruled", "rotate_table", "page_rotate"), LAYOUTS)
def test_door_schedule_is_understood(tmp_path: Path, ruled: bool, rotate_table: int, page_rotate: int) -> None:
    sheet = g.door_schedule_sheet(tmp_path / "d.pdf", ruled=ruled, rotate_table=rotate_table, page_rotate=page_rotate)
    (s,) = _schedules(sheet.path)
    assert s.kind == "door"
    assert [c.role for c in s.columns] == [
        "mark",
        "type",
        "width",
        "height",
        "material",
        "fire_rating",
        "hardware_set",
        "qty",
    ]
    assert [r.text("mark") for r in s.rows] == ["D01", "D02", "D03", "D04"]
    d3 = s.rows[2]
    assert d3.length_mm("width") == 1800.0
    assert d3.length_mm("height") == 2100.0
    assert d3.by_role("fire_rating").parsed == {"minutes": 90}  # type: ignore[union-attr]
    assert d3.by_role("qty").parsed == {"n": 2}  # type: ignore[union-attr]
    assert s.rows[3].by_role("fire_rating") is None  # an empty cell stays empty, it does not borrow its neighbour


def test_citation_box_follows_a_cropped_page(tmp_path: Path) -> None:
    crop = (100.0, 60.0, 1100.0, 800.0)
    sheet = g.door_schedule_sheet(tmp_path / "c.pdf", crop=crop)
    (t,) = _tables(sheet.path)
    _assert_cells_on_truth(sheet, t)


def test_merged_header_over_two_columns_with_imperial_sizes(tmp_path: Path) -> None:
    for ruled in (True, False):
        sheet = g.table_sheet(
            tmp_path / f"w{ruled}.pdf",
            g.WINDOW_ROWS_IMPERIAL,
            g.WINDOW_COLS,
            caption="WINDOW SCHEDULE",
            merges=g.WINDOW_MERGES,
            ruled=ruled,
        )
        (s,) = _schedules(sheet.path)
        assert s.kind == "window", ruled
        roles = {c.index: c.role for c in s.columns}
        assert roles == {0: "mark", 1: "type", 2: "width", 3: "height", 4: "glazing", 5: "sill"}, ruled
        w2 = s.rows[1]
        assert w2.text("mark") == "W2"
        assert w2.length_mm("width") == pytest.approx(774.7, abs=0.1)  # 2'-6 1/2"
        assert w2.length_mm("height") == pytest.approx(1524.0, abs=0.1)
        assert w2.length_mm("sill") == pytest.approx(812.8, abs=0.1)  # 2'-8"
        assert w2.by_role("width").parsed["system"] == "imperial"  # type: ignore[index,union-attr]


def test_ruled_merged_cells_report_their_span(tmp_path: Path) -> None:
    sheet = g.table_sheet(
        tmp_path / "w.pdf", g.WINDOW_ROWS_IMPERIAL, g.WINDOW_COLS, caption="WINDOW SCHEDULE", merges=g.WINDOW_MERGES
    )
    (t,) = _tables(sheet.path)
    size = t.grid()[0][2]
    assert size is not None and (size.text, size.rs, size.cs) == ("SIZE", 1, 2)
    assert t.grid()[0][3] is size
    mark = t.grid()[0][0]
    assert mark is not None and (mark.text, mark.rs, mark.cs) == ("MARK", 2, 1)
    assert t.grid()[1][0] is mark


def test_hardware_sets_share_one_merged_cell(tmp_path: Path) -> None:
    sheet = g.table_sheet(
        tmp_path / "h.pdf", g.HARDWARE_ROWS, g.HARDWARE_COLS, caption="DOOR HARDWARE SCHEDULE", merges=g.HARDWARE_MERGES
    )
    (s,) = _schedules(sheet.path)
    assert s.kind == "hardware"
    sets = [r.text("hardware_set") for r in s.rows]
    assert sets == ["HW-1"] * 3 + ["HW-2"] * 4 + ["HW-3"] * 2
    assert s.rows[0].by_role("hardware_set").merged_down is False  # type: ignore[union-attr]
    assert s.rows[1].by_role("hardware_set").merged_down is True  # type: ignore[union-attr]


@pytest.mark.parametrize("ruled", [True, False])
def test_section_rows_become_groups(tmp_path: Path, ruled: bool) -> None:
    sheet = g.table_sheet(
        tmp_path / "f.pdf",
        g.FINISH_ROWS,
        g.FINISH_COLS,
        caption="ROOM FINISH SCHEDULE",
        merges=g.FINISH_MERGES,
        ruled=ruled,
    )
    (s,) = _schedules(sheet.path)
    assert s.kind == "finish"
    assert [(r.text("room_no"), r.group) for r in s.rows] == [
        ("101", "LEVEL 1"),
        ("102", "LEVEL 1"),
        ("201", "LEVEL 2"),
        ("202", "LEVEL 2"),
    ]
    assert s.rows[2].text("floor_finish") == "Carpet tile"


def test_wrapped_cell_lines_join_the_row_above(tmp_path: Path) -> None:
    rows = [
        ["MARK", "TYPE", "WIDTH", "HEIGHT", "MATERIAL"],
        ["D01", "Single flush", "900", "2100", "Solid core"],
        ["", "", "", "", "timber veneer"],
        ["D02", "Double leaf", "1800", "2100", "Steel"],
    ]
    sheet = g.table_sheet(tmp_path / "wr.pdf", rows, [44, 90, 46, 46, 110], caption="DOOR SCHEDULE", ruled=False)
    (s,) = _schedules(sheet.path)
    assert [r.text("mark") for r in s.rows] == ["D01", "D02"]
    assert s.rows[0].text("material") == "Solid core timber veneer"


def test_german_and_french_headers(tmp_path: Path) -> None:
    de = [
        ["Nr.", "Typ", "Breite (mm)", "Höhe (mm)", "Brandschutzklasse", "Beschlag", "Anzahl"],
        ["T01", "Vollholz", "885", "2010", "T30", "BS-1", "8"],
        ["T02", "Stahl", "1010", "2135", "T90", "BS-2", "3"],
    ]
    sheet = g.table_sheet(tmp_path / "de.pdf", de, [34, 60, 70, 70, 100, 50, 44], caption="TÜRLISTE")
    (s,) = _schedules(sheet.path)
    assert s.kind == "door"
    assert [c.role for c in s.columns] == ["mark", "type", "width", "height", "fire_rating", "hardware_set", "qty"]
    assert s.rows[1].length_mm("height") == 2135.0
    assert s.rows[1].by_role("fire_rating").parsed == {"minutes": 90}  # type: ignore[union-attr]
    fr = [
        ["Repère", "Type", "Largeur", "Hauteur", "Quantité"],
        ["P1", "Bloc-porte", "930", "2040", "6"],
        ["P2", "Coupe-feu", "1030", "2040", "2"],
    ]
    sheet = g.table_sheet(tmp_path / "fr.pdf", fr, [44, 80, 60, 60, 60], caption="Liste des portes")
    (s,) = _schedules(sheet.path)
    assert s.kind == "door"
    assert s.rows[0].length_mm("width") == 930.0


def test_cyrillic_headers(tmp_path: Path) -> None:
    font = g.register_unicode_font()
    if font is None:
        pytest.skip("no TTF font with Cyrillic on this machine (set TAKEOFF_TEST_FONT)")
    ru = [
        ["Марка", "Наименование", "Ширина, мм", "Высота, мм", "Кол-во"],
        ["Д-1", "Дверь однопольная", "900", "2100", "14"],
        ["Д-2", "Дверь двупольная", "1500", "2100", "3"],
    ]
    sheet = g.table_sheet(tmp_path / "ru.pdf", ru, [44, 130, 70, 70, 50], caption="Ведомость дверей", font=font)
    (s,) = _schedules(sheet.path)
    assert s.kind == "door"
    assert [c.role for c in s.columns] == ["mark", "name", "width", "height", "qty"]
    assert s.rows[1].length_mm("width") == 1500.0
    assert s.rows[1].by_role("qty").parsed == {"n": 3}  # type: ignore[union-attr]


def test_plain_text_page_has_no_schedule(tmp_path: Path) -> None:
    sheet = g.table_sheet(
        tmp_path / "n.pdf",
        [["GENERAL NOTES"], ["1. ALL DIMENSIONS IN MM"], ["2. VERIFY ON SITE"], ["3. SEE SPECIFICATION"]],
        [300],
        caption=None,
        ruled=False,
    )
    assert _schedules(sheet.path) == []


def test_overrides_rebuild_the_schedule(tmp_path: Path) -> None:
    sheet = g.door_schedule_sheet(tmp_path / "d.pdf")
    (t,) = _tables(sheet.path)
    s = build_schedule(t, 0, {"kind": "window", "columns": {"4": "glazing"}, "units": {"2": "cm"}})
    assert s is not None
    assert s.kind == "window" and s.kind_confidence == 1.0 and s.overridden
    assert s.columns[4].role == "glazing" and s.columns[4].source == "override"
    assert s.rows[0].length_mm("width") == 9000.0  # 900 read as centimetres
    assert all(
        v.parsed is None or "assumed" not in v.parsed or v.parsed["assumed"] is False
        for r in s.rows
        for v in r.values.values()
        if v.column == 2
    )


def test_schedule_serialises_with_cell_citations(tmp_path: Path) -> None:
    sheet = g.door_schedule_sheet(tmp_path / "d.pdf")
    (s,) = _schedules(sheet.path)
    d = s.to_dict()
    cell = d["rows"][0]["values"][2]
    assert cell["text"] == "900" and cell["cite"]["page"] == 1
    placed = sheet.cells[(0, 1, 2)]
    assert _close(tuple(cell["cite"]["box"]), placed)  # type: ignore[arg-type]
    assert d["columns"][2]["cite"]["text"] == "WIDTH"
