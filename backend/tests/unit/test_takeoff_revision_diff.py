"""Linework diff and per-measurement change status on synthetic revisions with a known answer."""

from __future__ import annotations

import math

import pytest

from app.modules.takeoff import revision_diff as rd


def rect(x0, y0, x1, y1):
    return [(x0, y0, x1, y0), (x1, y0, x1, y1), (x1, y1, x0, y1), (x0, y1, x0, y0)]


def plan():
    """Two rooms side by side sharing a wall at x=500, plus a far-away room."""
    return rect(0, 0, 500, 400) + rect(500, 0, 1000, 400) + rect(0, 600, 400, 900)


def area(mid, x0, y0, x1, y1):
    return {
        "id": mid,
        "type": "area",
        "points": [{"x": x0, "y": y0}, {"x": x1, "y": y0}, {"x": x1, "y": y1}, {"x": x0, "y": y1}],
    }


ROOM_A = area("a", 0, 0, 500, 400)
ROOM_B = area("b", 500, 0, 1000, 400)
ROOM_C = area("c", 0, 600, 400, 900)
ALL = [ROOM_A, ROOM_B, ROOM_C]


def status(result):
    return {c.measurement_id: c for c in result["changes"]}


def test_identical_sheets_change_nothing():
    r = rd.analyze_page(plan(), plan(), ALL)
    assert r["diff"].identical
    assert {c.status for c in r["changes"]} == {rd.UNCHANGED}
    assert all(c.basis == rd.BASIS_LINEWORK for c in r["changes"])


def test_reexport_with_split_and_merged_lines_is_not_a_change():
    new = []
    for x0, y0, x1, y1 in plan():
        mx, my = (x0 + x1) / 2, (y0 + y1) / 2
        new += [(x0, y0, mx, my), (mx, my, x1, y1)]  # every line split in two, still the same ink
    new += [(1.0, 0.0, 0.0, 0.0)]  # stray sub-tolerance speck on top of a wall
    r = rd.analyze_page(plan(), new, ALL)
    assert r["diff"].identical
    assert {c.status for c in r["changes"]} == {rd.UNCHANGED}


def test_wall_shortened_marks_only_the_touching_rooms_affected():
    new = [s for s in plan() if not (s[0] == s[2] == 500)] + [(500, 0, 500, 280)]  # shared wall stops short
    st = status(rd.analyze_page(plan(), new, ALL))
    assert st["a"].status == rd.AFFECTED and st["a"].action == rd.ACTION_REMEASURE
    assert st["b"].status == rd.AFFECTED
    assert st["c"].status == rd.UNCHANGED
    assert st["a"].regions, "the changed place is reported for highlighting"


def test_partition_added_inside_room_is_interior_change():
    new = plan() + [(250, 0, 250, 400)]  # full-height partition in room A
    st = status(rd.analyze_page(plan(), new, ALL))
    assert st["a"].status == rd.AFFECTED and st["a"].reason in {"linework_added", "interior_changed"}
    assert st["c"].status == rd.UNCHANGED


def test_small_interior_mark_is_ignored():
    new = plan() + [(100, 100, 106, 100)]  # a tick mark, well under the interior threshold
    st = status(rd.analyze_page(plan(), new, ALL))
    assert st["a"].status == rd.UNCHANGED


def test_deleted_wall_removes_a_measurement_traced_along_it():
    old = plan() + [(100, 500, 800, 500)]
    wall = {"id": "w", "type": "distance", "points": [{"x": 100, "y": 500}, {"x": 800, "y": 500}]}
    st = status(rd.analyze_page(old, plan(), [wall, ROOM_A]))
    assert st["w"].status == rd.REMOVED and st["w"].action == rd.ACTION_REMOVE
    assert st["a"].status == rd.UNCHANGED


def test_partly_deleted_wall_is_affected_not_removed():
    old = plan() + [(100, 500, 800, 500)]
    new = plan() + [(100, 500, 500, 500)]
    wall = {"id": "w", "type": "distance", "points": [{"x": 100, "y": 500}, {"x": 800, "y": 500}]}
    c = status(rd.analyze_page(old, new, [wall]))["w"]
    assert c.status == rd.AFFECTED
    assert 0.4 < c.lost_ratio < 0.5


def test_moved_wall_gets_a_translated_proposal():
    old = plan() + [(100, 500, 800, 500), (100, 520, 100, 560)]
    new = plan() + [(100, 540, 800, 540), (100, 560, 100, 600)]  # the wall slid 40 down, with its stub
    wall = {"id": "w", "type": "distance", "points": [{"x": 100, "y": 500}, {"x": 800, "y": 500}]}
    c = status(rd.analyze_page(old, new, [wall]))["w"]
    assert c.status == rd.MOVED and c.action == rd.ACTION_MOVE
    assert c.shift == pytest.approx((0, 40), abs=1.0)
    assert [p["x"] for p in c.points_after] == pytest.approx([100, 800], abs=1.0)
    assert [p["y"] for p in c.points_after] == pytest.approx([540, 540], abs=1.0)


def test_whole_sheet_shifted_is_recovered_and_nothing_is_flagged():
    new = rd.transform_segments(plan(), 1.0, 37.5, -12.0)
    r = rd.analyze_page(plan(), new, ALL)
    assert r["transform"]["dx"] == pytest.approx(37.5, abs=0.5)
    assert r["transform"]["dy"] == pytest.approx(-12.0, abs=0.5)
    assert {c.status for c in r["changes"]} == {rd.UNCHANGED}
    # Points come back in the new space.
    assert r["changes"][0].measurement_id == "a"


def test_explicit_transform_wins_over_estimation():
    new = rd.transform_segments(plan(), 2.0, 10.0, 20.0)
    r = rd.analyze_page(plan(), new, ALL, transform=(2.0, 10.0, 20.0))
    assert r["diff"].identical and {c.status for c in r["changes"]} == {rd.UNCHANGED}


def test_measurement_on_empty_space_is_unverifiable_not_silently_ok():
    ghost = area("g", 1500, 1500, 1700, 1700)
    c = status(rd.analyze_page(plan(), plan(), [ghost]))["g"]
    assert c.basis == rd.BASIS_NONE and c.reason == "unverifiable" and c.confidence < 0.5


def test_count_marker_on_a_removed_symbol():
    sym = rect(300, 700, 320, 720)
    mark = {"id": "k", "type": "count", "points": [{"x": 310, "y": 710}]}
    st = status(rd.analyze_page(plan() + sym, plan(), [mark]))["k"]
    assert st.status == rd.REMOVED


def test_diff_pieces_are_the_exact_changed_part():
    new = plan() + [(100, 500, 300, 500)]
    d = rd.analyze_page(plan(), new, [])["diff"]
    assert d.removed == [] and len(d.added) == 1
    seg = d.added[0]
    assert math.isclose(math.hypot(seg[2] - seg[0], seg[3] - seg[1]), 200, abs_tol=1)


def test_diff_marks_removed_part_of_a_longer_line():
    old = plan() + [(100, 500, 700, 500)]
    new = plan() + [(100, 500, 400, 500)]
    d = rd.analyze_page(old, new, [])["diff"]
    assert len(d.removed) == 1 and d.added == []
    seg = d.removed[0]
    assert math.isclose(abs(seg[2] - seg[0]), 300, abs_tol=1)


@pytest.mark.parametrize(
    "bad",
    [[], [(0, 0, 0, 0)], [(float("nan"), 0, 1, 1)], [("a", 1, 2, 3)], [(1, 2)]],
)
def test_degenerate_input_never_raises(bad):
    r = rd.analyze_page(bad, plan(), ALL)
    assert len(r["changes"]) == 3
    r2 = rd.analyze_page(plan(), bad, ALL)
    assert len(r2["changes"]) == 3
    if not rd.clean_segments(bad):
        assert r["vector"] is False


def test_measurement_with_bad_points_is_reported_not_crashed():
    r = rd.analyze_page(
        plan(), plan(), [{"id": "x", "type": "area", "points": [{"x": "n"}, None]}, {"id": "y", "type": "area"}]
    )
    assert [c.reason for c in r["changes"]] == ["no_geometry", "no_geometry"]


def test_rotated_sheet_via_explicit_transform_is_not_supported_but_scale_is():
    # Metric sheet re-issued at a different paper scale (x0.5): anchors give the transform.
    new = rd.transform_segments(plan(), 0.5, 0, 0)
    r = rd.analyze_page(plan(), new, ALL, transform=(0.5, 0.0, 0.0))
    assert {c.status for c in r["changes"]} == {rd.UNCHANGED}


def test_huge_sheet_runs_fast():
    import time

    segs = []
    for i in range(150):
        for j in range(150):
            x, y = i * 40.0, j * 40.0
            segs += [(x, y, x + 30, y), (x, y, x, y + 30)]  # 45k segments
    new = segs[:-10] + [(0, 0, 500, 0.0)]
    t = time.perf_counter()
    r = rd.analyze_page(segs, new, [area("m", 0, 0, 400, 400)])
    assert time.perf_counter() - t < 25
    assert r["diff"].removed
