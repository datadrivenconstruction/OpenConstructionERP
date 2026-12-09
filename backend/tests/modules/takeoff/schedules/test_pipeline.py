# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The whole read: sheet graph, links, tag counts, hardware expansion, proposals, scans, the worker."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from app.modules.takeoff.schedules.geometry import Page, Word
from app.modules.takeoff.schedules.pipeline import analyze_pages, analyze_pdf
from app.modules.takeoff.schedules.reader import page_from_words, read_pdf_pages
from app.modules.takeoff.schedules.tags import find_tags, mark_key
from tests.modules.takeoff.schedules import sheetgen as g

BACKEND = Path(__file__).resolve().parents[4]


@pytest.fixture(scope="module")
def project(tmp_path_factory: pytest.TempPathFactory) -> tuple[g.Sheet, dict]:
    path = tmp_path_factory.mktemp("set") / "set.pdf"
    sheet = g.project_set(path)
    return sheet, analyze_pdf(str(path))


def test_sheets_are_classified_and_title_blocks_read(project: tuple[g.Sheet, dict]) -> None:
    _, r = project
    sheets = {s["page"]: s for s in r["sheets"]}
    assert [sheets[i]["kind"] for i in (1, 2, 3)] == ["plan", "schedule", "detail"]
    assert [sheets[i]["number"]["value"] for i in (1, 2, 3)] == ["A-101", "A-601", "A-501"]
    assert sheets[1]["title"]["value"] == "FIRST FLOOR PLAN"
    assert sheets[1]["scale"]["value"] == "1:100"
    assert sheets[1]["revision"]["value"].endswith("B")
    # the number is located in the title block, lower right, so it can be cited
    x0, y0, x1, y1 = sheets[1]["number"]["box"]
    assert x0 > 0.7 * sheets[1]["width"] and y0 > 0.7 * sheets[1]["height"]
    assert sheets[2]["schedule_ids"] == ["p2-t0", "p2-t1"]


def test_cross_references_resolve_to_pages(project: tuple[g.Sheet, dict]) -> None:
    _, r = project
    links = {(ln["kind"], ln["target_sheet"]): ln for ln in r["links"]}
    callout = links[("callout", "A-501")]
    assert callout["detail"] == "3" and callout["target_page"] == 3 and callout["page"] == 1
    see = next(ln for ln in r["links"] if ln["kind"] == "see")
    assert see["target_page"] == 2
    assert all(ln["page"] == 1 for ln in r["links"])  # the title blocks and schedules point nowhere


def test_tags_count_only_with_geometry_and_never_inside_schedules(project: tuple[g.Sheet, dict]) -> None:
    _, r = project
    t = r["tags"]
    assert (t["D01"]["counted"], t["D02"]["counted"], t["D03"]["counted"]) == (3, 2, 1)
    # D04 appears once, in running text with no mark around it: seen, not counted
    assert (t["D04"]["counted"], t["D04"]["uncertain"]) == (0, 1)
    # the schedule page holds every mark too, and none of it was counted
    assert all(h["page"] == 1 for v in t.values() for h in v["hits"])
    assert all(h["enclosure"] for h in t["D01"]["hits"])


def test_tag_boxes_land_on_the_drawn_tags(project: tuple[g.Sheet, dict]) -> None:
    sheet, r = project
    boxes = [h["box"] for h in r["tags"]["D01"]["hits"]]
    truth = [p for p in sheet.tags if p.text == "D01"]
    assert len(boxes) == len(truth) == 3
    for tb in truth:
        assert any(abs(b[0] - tb.x0) < 3 and abs(b[1] - tb.y0) < 3 for b in boxes)


def test_a_bare_dimension_number_is_not_a_door() -> None:
    words = [Word("101", g_box(100, 100), 0, 8)]
    page = Page(1, 800, 600, words, [], [])
    (hit,) = find_tags(page, {"101"})
    assert hit.counted is False and hit.confidence <= 0.3
    from app.modules.takeoff.schedules.geometry import Shape

    page.shapes = [Shape(g_box(95, 96, 124, 112), "circle")]
    (hit,) = find_tags(page, {"101"})
    assert hit.counted  # the same text inside a bubble is a tag


def g_box(x0: float, y0: float, x1: float | None = None, y1: float | None = None):  # noqa: ANN201
    from app.modules.takeoff.schedules.geometry import Box

    return Box(x0, y0, x1 if x1 is not None else x0 + 18, y1 if y1 is not None else y0 + 8)


def test_mark_keys_ignore_separators_and_zeros_but_not_digits() -> None:
    assert mark_key("D-01") == mark_key("d1") == mark_key("D 01")
    assert mark_key("101") != mark_key("1.01")
    assert mark_key("HW-1") == mark_key("HW1")


def test_proposals_carry_quantity_source_and_citations(project: tuple[g.Sheet, dict]) -> None:
    sheet, r = project
    pos = {p["mark"]: p for p in r["proposals"] if p.get("source_kind") == "door"}
    d1 = pos["D01"]
    assert d1["quantity"] == 3 and d1["quantity_source"] == "plan_tags"
    assert d1["schedule_quantity"] == 12 and "qty_mismatch" in d1["warnings"]
    assert d1["unit"] == "pcs" and d1["status"] == "proposed"
    assert d1["attributes"]["width_mm"] == 900.0 and d1["attributes"]["fire_minutes"] == 30
    # no confident tag for D04: the schedule quantity is used and the uncertain sighting is flagged
    d4 = pos["D04"]
    assert (d4["quantity"], d4["quantity_source"]) == (1, "schedule")
    assert "uncertain_tags" in d4["warnings"]
    cite = next(c for c in d1["citations"] if c["role"] == "width")
    placed = sheet.cells[(0, 1, 2)]
    assert abs(cite["box"][0] - placed.x0) < 3 and cite["page"] == 2


def test_hardware_sets_expand_over_door_counts(project: tuple[g.Sheet, dict]) -> None:
    _, r = project
    lines = {(ln["set"], ln["item"]): ln for ln in r["hardware"]["lines"] if not ln.get("missing")}
    assert lines[("HW-1", "Butt hinge")]["total"] == 9  # 3 hinges on each of the 3 D01 doors
    assert lines[("HW-2", "Panic bar")]["total"] == 2
    assert lines[("HW-3", "Flush bolt")]["total"] == 2  # 2 bolts on the single D03
    # HW-4 is named by D04 but not listed: reported, not invented
    assert any(ln.get("missing") and ln["set"] == "HW4" for ln in r["hardware"]["lines"])
    hw = [p for p in r["proposals"] if p.get("source_kind") == "hardware" and p["type"] == "boq_position"]
    assert {p["description"].split(" (")[0] for p in hw} >= {"Butt hinge", "Panic bar"}


def test_scan_path_uses_the_page_the_ocr_lane_supplies(tmp_path: Path) -> None:
    sheet = g.door_schedule_sheet(tmp_path / "d.pdf")
    real = next(read_pdf_pages(str(sheet.path)))
    scan = Page(1, real.width, real.height, [], [], [], "text")  # a page with no text layer
    asked: list[int] = []

    def provider(number: int) -> Page:
        asked.append(number)
        words = [Word(w.text, w.box, w.angle, w.size, 0.93) for w in real.words]
        return page_from_words(number, real.width, real.height, words, segments=real.segments)

    r = analyze_pages([scan], ocr_provider=provider)
    assert asked == [1]
    (s,) = r["schedules"]
    assert s["kind"] == "door" and len(s["rows"]) == 4
    assert r["sheets"][0]["source"] == "ocr"
    # without the provider a scan simply has nothing to read
    assert analyze_pages([Page(1, 800, 600, [], [], [], "text")])["schedules"] == []


def test_worker_process_matches_in_process(tmp_path: Path) -> None:
    path = tmp_path / "w.pdf"
    g.door_schedule_sheet(path)
    proc = subprocess.run(
        [sys.executable, "-m", "app.modules.takeoff.schedules.worker", str(path)],
        capture_output=True,
        cwd=str(BACKEND),
        timeout=120,
        check=False,
        env={**__import__("os").environ, "PYTHONPATH": str(BACKEND)},
    )
    assert proc.returncode == 0, proc.stderr.decode()[-300:]
    out = json.loads(proc.stdout)
    ref = analyze_pdf(str(path))
    for d in (out, ref):
        d["stats"].pop("seconds")
    assert out == ref


def test_worker_reports_a_bad_file_without_a_traceback_in_stdout(tmp_path: Path) -> None:
    bad = tmp_path / "bad.pdf"
    bad.write_bytes(b"not a pdf")
    proc = subprocess.run(
        [sys.executable, "-m", "app.modules.takeoff.schedules.worker", str(bad)],
        capture_output=True,
        cwd=str(BACKEND),
        timeout=60,
        check=False,
        env={**__import__("os").environ, "PYTHONPATH": str(BACKEND)},
    )
    assert proc.returncode == 1 and proc.stdout == b""
