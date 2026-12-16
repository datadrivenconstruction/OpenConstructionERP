"""Hatched areas drawn as loose strokes become labelled area proposals.

The sample is a synthetic plan page stored with ``/Rotate 270``: a rectangle
filled with one-segment 45 degree hatch lines (no closed outline path), a
cross-hatched second area, and a callout ``DEMO DRIVEWAY / 375 SQF`` whose
leader ends inside the first area. Everything is read in the displayed
(rotated) space, as the viewer shows it.
"""

from __future__ import annotations

import pytest

from app.core import pdf_reader
from app.modules.takeoff import ai_pipeline as pipe
from app.modules.takeoff import ai_profiles as prof_mod
from app.modules.takeoff import hatch_regions, recognize
from tests._pdf_samples import build_pdf

# User-space rectangles (PDF points, y up).
DRIVE = (100.0, 200.0, 300.0, 400.0)  # 200 x 200 = 40,000 pt2
PATIO = (360.0, 100.0, 520.0, 220.0)  # 160 x 120 = 19,200 pt2


def _hatch(rect: tuple[float, float, float, float], slope: int, step: float) -> list[str]:
    """One ``m l S`` path per hatch line, clipped to the rectangle; ``slope`` +1 or -1."""
    x0, y0, x1, y1 = rect
    ops = []
    c = -(x1 - x0) - (y1 - y0)
    while c <= (x1 - x0) + (y1 - y0):
        pts = []
        for x in (x0, x1):
            y = y0 + slope * (x - x0) + c if slope > 0 else y1 - (x - x0) - c
            if y0 <= y <= y1:
                pts.append((x, y))
        for y in (y0, y1):
            x = x0 + (y - y0) - c if slope > 0 else x0 + (y1 - y) - c
            if x0 < x < x1:
                pts.append((x, y))
        pts = sorted(set(pts))
        if len(pts) >= 2 and (pts[-1][0] - pts[0][0]) ** 2 + (pts[-1][1] - pts[0][1]) ** 2 > 25:
            (ax, ay), (bx, by) = pts[0], pts[-1]
            ops.append(f"{ax:.2f} {ay:.2f} m {bx:.2f} {by:.2f} l S")
        c += step
    return ops


def _page_content() -> str:
    ops = ["0.6 G 0.3 w"]
    ops += _hatch(DRIVE, 1, 12.0)
    ops += _hatch(PATIO, 1, 10.0)
    ops += _hatch(PATIO, -1, 10.0)
    ops += ["0 G 1 w"]
    # The drive's edges as separate strokes, the way CAD exports often write them.
    x0, y0, x1, y1 = DRIVE
    ops += [f"{x0} {y0} m {x1} {y0} l S", f"{x1} {y0} m {x1} {y1} l S", f"{x1} {y1} m {x0} {y1} l S"]
    ops += [f"{x0} {y1} m {x0} {y0} l S"]
    # Callout: text turned against the page rotation so it reads level on screen,
    # two lines (the second one 12 pt lower on screen) and a leader into the drive.
    ops += [
        "BT /F1 10 Tf 0 -1 1 0 330 470 Tm (DEMO DRIVEWAY) Tj ET",
        "BT /F1 10 Tf 0 -1 1 0 318 470 Tm (375 SQF) Tj ET",
    ]
    ops += ["0 G 0.5 w 334 474 m 200 300 l S"]
    # A word in the middle of the drive, to find where the drive is displayed.
    ops += ["BT /F1 6 Tf 195 298 Td (x) Tj ET"]
    return "\n".join(ops)


@pytest.fixture(scope="module")
def page() -> tuple[list, list, float, float]:
    pdf = pdf_reader.open_pdf(build_pdf([{"content": _page_content(), "rotate": 270}]))
    try:
        pg = pdf[0]
        return pg.drawings(displayed=True), pg.words(displayed=True), float(pg.rect.width), float(pg.rect.height)
    finally:
        pdf.close()


def _centre(words: list, text: str) -> tuple[float, float]:
    w = next(w for w in words if w[4] == text)
    return ((w[0] + w[2]) / 2, (w[1] + w[3]) / 2)


def test_page_is_displayed_rotated(page) -> None:
    _, _, width, height = page
    assert (width, height) == (792.0, 612.0)


def test_hatched_rectangle_without_outline_path_becomes_a_region(page) -> None:
    drawings, words, _, _ = page
    regions = hatch_regions.find_hatch_regions(drawings, words)
    drive = next(r for r in regions if hatch_regions._inside(_centre(words, "x"), r.points))
    # Within 8 % of the drawn 200 x 200 pt rectangle; the outline follows the hatch extent.
    assert drive.area_pt2 == pytest.approx(40_000.0, rel=0.08)
    assert not drive.cross


def test_cross_hatch_is_one_region_flagged_cross(page) -> None:
    drawings, words, _, _ = page
    regions = hatch_regions.find_hatch_regions(drawings, words)
    patio = [r for r in regions if r.cross]
    assert len(patio) == 1
    assert patio[0].area_pt2 == pytest.approx(19_200.0, rel=0.1)


def test_callout_leader_names_the_region_and_states_square_feet(page) -> None:
    drawings, words, _, _ = page
    cands = hatch_regions.hatch_area_candidates(drawings, words, scale=None)
    named = [c for c in cands if c["label"]]
    assert len(named) == 1
    assert named[0]["label"] == "DEMO DRIVEWAY 375 SQF"
    assert named[0]["stated_quantity"]["unit"] == "SF"
    assert named[0]["stated_quantity"]["value"] == 375.0
    assert named[0]["stated_quantity"]["value_m2"] == pytest.approx(34.8387, abs=1e-3)
    assert named[0]["value"] is None


def test_scale_turns_the_region_into_square_metres(page) -> None:
    drawings, words, _, _ = page
    # 1/4" = 1'-0": 18 pt per foot = 59.055 pt per metre; 40,000 pt2 is about 11.47 m2 (123.5 SF).
    cands = hatch_regions.hatch_area_candidates(drawings, words, scale=18.0 / 0.3048)
    drive = next(c for c in cands if c["label"])
    assert drive["value"] == pytest.approx(40_000.0 / (18.0 / 0.3048) ** 2, rel=0.08)


def test_vector_recognizer_proposes_the_labelled_hatch(page) -> None:
    drawings, words, _, _ = page
    cands = recognize.recognize_candidates(drawings, None, words=words)
    labels = [c.get("label") for c in cands if c.get("match") == "hatch"]
    assert "DEMO DRIVEWAY 375 SQF" in labels


@pytest.mark.asyncio
async def test_ai_pipeline_keeps_the_callout_label(page) -> None:
    drawings, words, _, _ = page
    res = await pipe.run_pipeline(drawings=drawings, words=words, profile=prof_mod.LANDSCAPE, scale=None)
    callout = [c for c in res.candidates if c.get("match") == "callout"]
    assert [c["label"] for c in callout] == ["DEMO DRIVEWAY 375 SQF"]
    assert callout[0]["stated_quantity"]["value"] == 375.0


@pytest.mark.parametrize(
    ("text", "value", "unit"),
    [
        ("DEMO (E) DRIVEWAY CONCRETE 375 SQF", 375.0, "SF"),
        ("CLEAN GRASS AREA 1,120 SQ FT", 1120.0, "SF"),
        ("RETAINING WALL 15 LF x 2", 15.0, "LF"),
        ("PAVING 42.5 m2", 42.5, "m2"),
    ],
)
def test_stated_quantity(text: str, value: float, unit: str) -> None:
    got = hatch_regions.stated_quantity(text)
    assert got is not None
    assert (got["value"], got["unit"]) == (value, unit)


def test_plain_strokes_are_not_hatch() -> None:
    drawings = [
        {"items": [("l", (0.0, float(i * 40)), (300.0, float(i * 40)))], "type": "s", "color": (0, 0, 0), "width": 1.0}
        for i in range(3)
    ]
    assert hatch_regions.find_hatch_regions(drawings) == []
