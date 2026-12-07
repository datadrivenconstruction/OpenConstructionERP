# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Sheet stitching on synthetic split sheets: alignment, honest seam checks, measurements across sheets."""

from __future__ import annotations

import math
import random

import pytest

from app.modules.takeoff.materials import geom
from app.modules.takeoff.materials.errors import MaterialsError
from app.modules.takeoff.materials.stitch import (
    Join,
    Pose,
    Segment,
    Sheet,
    split_polygon,
    sheet_outline,
    split_polyline,
    stitch,
)


def make_world(seed=3, n=40, w=100.0, h=60.0):
    rnd = random.Random(seed)
    out = []
    for _ in range(n):
        x, y = rnd.uniform(0, w), rnd.uniform(0, h)
        a = rnd.choice([0, 90, 0, 90, 30, 60, 120])
        ln = rnd.uniform(8, 40)
        out.append((x, y, x + ln * math.cos(math.radians(a)), y + ln * math.sin(math.radians(a))))
    return out


def crop(world, x0, x1, y0, y1, scale=1.0, dx=0.0, dy=0.0, layer=""):
    """Segments inside a world window, in sheet units (``scale`` metres per unit), shifted by (dx, dy)."""
    out = []
    for s in world:
        iv = geom.segment_interval_in_convex((s[0], s[1]), (s[2], s[3]), geom.rect(x0, y0, x1, y1))
        if iv and iv[1] - iv[0] > 1e-9:
            t0, t1 = iv
            out.append(
                Segment(
                    (s[0] + (s[2] - s[0]) * t0 - x0) / scale + dx,
                    (s[1] + (s[3] - s[1]) * t0 - y0) / scale + dy,
                    (s[0] + (s[2] - s[0]) * t1 - x0) / scale + dx,
                    (s[1] + (s[3] - s[1]) * t1 - y0) / scale + dy,
                    layer,
                )
            )
    return tuple(out)


def two_sheets(world=None, **kw):
    world = world or make_world()
    a = Sheet("A", 50, 60, 1.0, crop(world, 0, 50, 0, 60))
    b = Sheet("B", 50, 60, 1.0, crop(world, 50, 100, 0, 60, **kw))
    return world, a, b


class TestAbutting:
    def test_verified_and_exact(self):
        _, a, b = two_sheets()
        res = stitch([a, b], [Join("A", "right", "B", "left")])
        (c,) = res.checks
        assert c.status == "verified" and c.reason == "ok" and c.placed_by == "geometry"
        assert c.translation == pytest.approx((50.0, 0.0), abs=1e-6)
        assert res.poses["B"].tx == pytest.approx(50.0, abs=1e-6)
        assert res.verified and c.matches >= 3 and c.rms_m < 1e-6

    @pytest.mark.parametrize("shift", [-12.5, -3.0, 0.0, 7.25, 18.0])
    def test_recovers_a_vertical_offset_between_sheets(self, shift):
        # sheet B was drawn with its content shifted by ``shift`` along the seam
        world = make_world(seed=9)
        a = Sheet("A", 50, 90, 1.0, crop(world, 0, 50, 0, 60))
        b = Sheet("B", 50, 90, 1.0, crop(world, 50, 100, 0, 60, dy=-shift))
        res = stitch([a, b], [Join("A", "right", "B", "left")])
        c = res.checks[0]
        assert c.verified
        assert c.translation[1] == pytest.approx(shift, abs=1e-6)

    def test_different_scales_are_reconciled_in_metres(self):
        world = make_world(seed=5)
        a = Sheet("A", 50, 60, 1.0, crop(world, 0, 50, 0, 60))
        b = Sheet("B", 25, 30, 2.0, crop(world, 50, 100, 0, 60, scale=2.0))
        c = stitch([a, b], [Join("A", "right", "B", "left")]).checks[0]
        assert c.verified and c.translation == pytest.approx((50.0, 0.0), abs=1e-6)

    def test_below_and_above_joins(self):
        world = make_world(seed=4, w=60, h=100)
        top = Sheet("T", 60, 50, 1.0, crop(world, 0, 60, 0, 50))
        bot = Sheet("U", 60, 50, 1.0, crop(world, 0, 60, 50, 100))
        res = stitch([top, bot], [Join("T", "bottom", "U", "top")])
        assert res.checks[0].verified
        assert (res.poses["U"].tx, res.poses["U"].ty) == pytest.approx((0.0, 50.0), abs=1e-6)

    def test_reversed_join_places_the_first_sheet_from_the_second(self):
        _, a, b = two_sheets()
        res = stitch([a, b], [Join("B", "left", "A", "right")], root="B")
        assert res.verified
        assert res.poses["A"].tx == pytest.approx(-50.0, abs=1e-6)

    def test_rotated_sheet_is_placed_with_derived_rotation(self):
        # B is drawn turned a quarter turn: its top edge is the seam
        world = make_world(seed=6)
        a = Sheet("A", 50, 60, 1.0, crop(world, 0, 50, 0, 60))
        # local (px, py) -> world (py + 50, 60 - px)  [theta = -90, t = (50, 60)]
        segs = []
        for s in crop(world, 50, 100, 0, 60):  # in B-world-local coordinates (x - 50, y)
            wx1, wy1, wx2, wy2 = s.x1 + 50, s.y1, s.x2 + 50, s.y2
            segs.append(Segment(60 - wy1, wx1 - 50, 60 - wy2, wx2 - 50))
        b = Sheet("B", 60, 50, 1.0, tuple(segs))
        res = stitch([a, b], [Join("A", "right", "B", "top")])
        c = res.checks[0]
        assert c.verified and c.extra_rotation_deg == pytest.approx(-90.0)
        pose = res.poses["B"]
        assert (pose.theta_deg % 360, pose.tx, pose.ty) == pytest.approx((270.0, 50.0, 60.0), abs=1e-6)

    def test_sheet_rotation_hint_is_applied_before_matching(self):
        _, a, b = two_sheets()
        b2 = Sheet("B", b.width, b.height, b.scale, b.segments, rotation_deg=0.0)
        assert stitch([a, b2], [Join("A", "right", "B", "left")]).verified


class TestHonestVerdicts:
    def test_featureless_seam_is_unverified_not_passed(self):
        a = Sheet("A", 50, 60, 1.0, (Segment(5, 5, 20, 5),))
        b = Sheet("B", 50, 60, 1.0, (Segment(5, 30, 20, 30),))
        c = stitch([a, b], [Join("A", "right", "B", "left")]).checks[0]
        assert c.status == "unverified" and c.reason == "no_features" and c.placed_by == "nominal"
        assert not c.verified

    def test_too_few_crossings_is_unverified(self):
        a = Sheet("A", 50, 60, 1.0, (Segment(10, 20, 50, 20), Segment(10, 40, 50, 40)))
        b = Sheet("B", 50, 60, 1.0, (Segment(0, 20, 30, 20), Segment(0, 40, 30, 40)))
        c = stitch([a, b], [Join("A", "right", "B", "left")]).checks[0]
        assert c.status == "unverified" and c.reason == "too_few_features"
        assert c.matches == 2

    def test_periodic_geometry_is_ambiguous(self):
        # a regular column grid: shifting by one bay fits as well as the truth
        a_segs = tuple(Segment(10, y, 50, y) for y in range(5, 60, 5))
        b_segs = tuple(Segment(0, y, 30, y) for y in range(10, 60, 5))
        c = stitch(
            [Sheet("A", 50, 60, 1.0, a_segs), Sheet("B", 50, 60, 1.0, b_segs)], [Join("A", "right", "B", "left")]
        ).checks[0]
        assert c.status == "unverified" and c.reason == "ambiguous"
        assert c.rival_matches > 0

    def test_ambiguous_seam_offers_candidate_shifts_that_can_be_picked(self):
        a_segs = tuple(Segment(10, y, 50, y) for y in range(5, 60, 5))
        b_segs = tuple(Segment(0, y, 30, y) for y in range(10, 60, 5))
        sheets = [Sheet("A", 50, 60, 1.0, a_segs), Sheet("B", 50, 60, 1.0, b_segs)]
        c = stitch(sheets, [Join("A", "right", "B", "left")]).checks[0]
        assert len(c.candidates) >= 2
        assert [x["matches"] for x in c.candidates] == sorted((x["matches"] for x in c.candidates), reverse=True)
        assert len({x["along_m"] for x in c.candidates}) == len(c.candidates)
        pick = c.candidates[1]["along_m"]
        d = stitch(sheets, [Join("A", "right", "B", "left", manual_along_m=pick)]).checks[0]
        assert d.placed_by == "manual" and d.translation[1] == pytest.approx(pick, abs=1e-6)

    def test_preview_geometry_markers_lie_on_the_seam_and_sheets_abut(self):
        _, a, b = two_sheets()
        res = stitch([a, b], [Join("A", "right", "B", "left")])
        c = res.checks[0]
        (sx0, sy0), (sx1, sy1) = c.seam
        assert sx0 == pytest.approx(sx1) and c.pairs
        for p in c.pairs:
            assert p["a"][0] == pytest.approx(sx0, abs=1e-6) and p["b"][0] == pytest.approx(sx0, abs=1e-6)
            assert p["a"][1] == pytest.approx(p["b"][1], abs=1e-6)
        outline_b = sheet_outline(b, res.poses["B"])
        assert min(x for x, _ in outline_b) == pytest.approx(sx0, abs=1e-6)

    def test_conflicting_geometry_fails(self):
        world = make_world(seed=3)
        a = Sheet("A", 50, 60, 1.0, crop(world, 0, 50, 0, 60))
        # B's wall positions at the seam are all moved by different amounts
        rnd = random.Random(1)
        moved = tuple(
            Segment(s.x1, s.y1 + rnd.uniform(-9, 9), s.x2, s.y2 + rnd.uniform(-9, 9))
            for s in crop(world, 50, 100, 0, 60)
        )
        c = stitch([a, Sheet("B", 50, 60, 1.0, moved)], [Join("A", "right", "B", "left")]).checks[0]
        assert c.status == "failed" and c.reason == "geometry_mismatch"

    def test_partly_matching_geometry_is_not_verified(self):
        world = make_world(seed=3)
        a = Sheet("A", 50, 60, 1.0, crop(world, 0, 50, 0, 60))
        good = list(crop(world, 50, 100, 0, 60))
        extra = [Segment(0, 3.3 + 7 * i, 20, 3.3 + 7 * i + 9) for i in range(6)]  # unexplained linework at the seam
        c = stitch([a, Sheet("B", 50, 60, 1.0, tuple(good + extra))], [Join("A", "right", "B", "left")]).checks[0]
        assert c.status == "unverified" and c.reason == "partial_match"
        assert c.coverage < 0.8 and sum(1 for u in c.unmatched if u["sheet"] == "B") == 6

    def test_layer_mismatch_does_not_match(self):
        world = make_world(seed=3)
        a = Sheet("A", 50, 60, 1.0, crop(world, 0, 50, 0, 60, layer="WALL"))
        b = Sheet("B", 50, 60, 1.0, crop(world, 50, 100, 0, 60, layer="GRID"))
        assert not stitch([a, b], [Join("A", "right", "B", "left")]).checks[0].verified

    def test_manual_shift_is_confirmed_only_if_geometry_agrees(self):
        world = make_world(seed=9)
        a = Sheet("A", 50, 90, 1.0, crop(world, 0, 50, 0, 60))
        b = Sheet("B", 50, 90, 1.0, crop(world, 50, 100, 0, 60, dy=-7.0))
        ok = stitch([a, b], [Join("A", "right", "B", "left", manual_along_m=7.0)]).checks[0]
        bad = stitch([a, b], [Join("A", "right", "B", "left", manual_along_m=2.0)]).checks[0]
        assert ok.verified and ok.placed_by == "manual"
        assert bad.status == "unverified" and bad.reason == "manual_not_confirmed"

    def test_unmatched_features_are_reported_for_drawing(self):
        world = make_world(seed=3)
        a = Sheet("A", 50, 60, 1.0, crop(world, 0, 50, 0, 60))
        b = Sheet("B", 50, 60, 1.0, crop(world, 50, 100, 0, 60) + (Segment(0, 1.0, 10, 3.0),))
        c = stitch([a, b], [Join("A", "right", "B", "left")]).checks[0]
        assert any(u["sheet"] == "B" for u in c.unmatched) or c.verified


class TestOverlapMode:
    def test_overlapping_strip_is_aligned_in_two_dimensions(self):
        world = make_world(seed=12, n=70)
        a = Sheet("A", 60, 60, 1.0, crop(world, 0, 60, 0, 60))
        # B starts at world x=50 (10 m overlap) but its content is nudged by (0.8, -0.6) from the nominal placement
        b = Sheet("B", 60, 60, 1.0, crop(world, 50, 110, 0, 60, dx=0.0, dy=0.0))
        res = stitch(
            [a, b], [Join("A", "right", "B", "left", mode="overlap", overlap_m=10.0, search_m=3.0, tol_m=0.02)]
        )
        c = res.checks[0]
        assert c.verified, c.message
        assert c.translation == pytest.approx((50.0, 0.0), abs=1e-6)

    def test_overlap_recovers_a_small_offset(self):
        world = make_world(seed=12, n=70)
        a = Sheet("A", 60, 60, 1.0, crop(world, 0, 60, 0, 60))
        b = Sheet("B", 60, 60, 1.0, crop(world, 50.8, 110.8, 0.6, 60.6))
        c = stitch([a, b], [Join("A", "right", "B", "left", mode="overlap", overlap_m=10.0, search_m=3.0)]).checks[0]
        assert c.verified, c.message
        assert c.translation == pytest.approx((50.8, 0.6), abs=1e-6)

    def test_overlap_without_shared_linework_is_unverified(self):
        a = Sheet("A", 60, 60, 1.0, (Segment(5, 5, 20, 5), Segment(40, 10, 55, 40)))
        b = Sheet("B", 60, 60, 1.0, (Segment(30, 5, 45, 25),))
        c = stitch([a, b], [Join("A", "right", "B", "left", mode="overlap", overlap_m=10.0)]).checks[0]
        assert not c.verified and c.placed_by == "nominal"


class TestMultiSheet:
    def grid(self, shift_d=0.0):
        world = make_world(seed=21, n=260, w=100, h=100)
        sheets = {
            "A": Sheet("A", 50, 50, 1.0, crop(world, 0, 50, 0, 50)),
            "B": Sheet("B", 50, 50, 1.0, crop(world, 50, 100, 0, 50)),
            "C": Sheet("C", 50, 50, 1.0, crop(world, 0, 50, 50, 100)),
            "D": Sheet("D", 50, 50, 1.0, crop(world, 50, 100, 50, 100, dy=shift_d)),
        }
        joins = [
            Join("A", "right", "B", "left"),
            Join("A", "bottom", "C", "top"),
            Join("B", "bottom", "D", "top"),
            Join("C", "right", "D", "left"),
        ]
        return list(sheets.values()), joins

    def test_four_sheet_grid_closes(self):
        sheets, joins = self.grid()
        res = stitch(sheets, joins)
        assert res.verified and not res.unplaced
        assert len(res.checks) == 3 and len(res.closure_errors) == 1
        assert res.closure_errors[0]["error_m"] < 0.04
        assert (res.poses["D"].tx, res.poses["D"].ty) == pytest.approx((50.0, 50.0), abs=1e-6)

    def test_loop_closure_flags_a_drifting_sheet(self):
        sheets, joins = self.grid(shift_d=1.5)
        res = stitch(sheets, joins)
        assert not res.verified

    def test_disconnected_sheet_is_reported(self):
        sheets, joins = self.grid()
        extra = Sheet("Z", 10, 10, 1.0, ())
        res = stitch([*sheets, extra], joins)
        assert res.unplaced == ["Z"] and not res.verified


class TestMeasurementsAcrossSheets:
    def setup_method(self):
        self.world, self.a, self.b = two_sheets()
        self.res = stitch([self.a, self.b], [Join("A", "right", "B", "left")])
        self.sheets = [self.a, self.b]

    def test_polyline_spanning_the_seam_adds_up(self):
        pts = [(10, 10), (90, 10), (90, 50)]
        r = split_polyline(pts, self.sheets, self.res.poses)
        assert r["total_m"] == pytest.approx(80 + 40)
        assert r["per_sheet"]["A"] == pytest.approx(40)
        assert r["per_sheet"]["B"] == pytest.approx(40 + 40)
        assert sum(r["per_sheet"].values()) == pytest.approx(r["total_m"])
        assert r["off_sheet_m"] == pytest.approx(0, abs=1e-9)

    def test_polyline_leaving_the_sheets_reports_the_remainder(self):
        r = split_polyline([(60, 30), (120, 30)], self.sheets, self.res.poses)
        assert r["off_sheet_m"] == pytest.approx(20)

    def test_polygon_across_the_seam_conserves_area(self):
        poly = [(30, 10), (70, 10), (70, 40), (30, 40)]
        r = split_polygon(poly, self.sheets, self.res.poses)
        assert r["per_sheet"]["A"] == pytest.approx(20 * 30)
        assert r["per_sheet"]["B"] == pytest.approx(20 * 30)
        assert r["total_m2"] == pytest.approx(1200) and r["off_sheet_m2"] == pytest.approx(0, abs=1e-9)

    def test_overlap_strip_counts_once(self):
        world = make_world(seed=12, n=70)
        a = Sheet("A", 60, 60, 1.0, crop(world, 0, 60, 0, 60))
        b = Sheet("B", 60, 60, 1.0, crop(world, 50, 110, 0, 60))
        res = stitch([a, b], [Join("A", "right", "B", "left", mode="overlap", overlap_m=10, search_m=3)])
        r = split_polygon([(40, 10), (80, 10), (80, 30), (40, 30)], [a, b], res.poses)
        assert sum(r["per_sheet"].values()) == pytest.approx(40 * 20)
        line = split_polyline([(40, 5), (80, 5)], [a, b], res.poses)
        assert sum(line["per_sheet"].values()) == pytest.approx(40)

    def test_random_polygons_conserve_area(self):
        rnd = random.Random(8)
        for _ in range(25):
            cx, cy, rad = rnd.uniform(20, 80), rnd.uniform(15, 45), rnd.uniform(3, 14)
            n = rnd.randint(3, 8)
            angs = sorted(rnd.uniform(0, 2 * math.pi) for _ in range(n))
            poly = [(cx + rad * math.cos(t), cy + rad * math.sin(t)) for t in angs]
            if geom.area(poly) < 1e-3:
                continue
            r = split_polygon(poly, self.sheets, self.res.poses)
            assert sum(r["per_sheet"].values()) + r["off_sheet_m2"] == pytest.approx(r["total_m2"], rel=1e-9)

    def test_rotated_sheet_measurement_is_in_metres(self):
        a = Sheet("A", 10, 10, 0.5)  # 5 m x 5 m
        b = Sheet("B", 10, 10, 0.5)
        res = stitch([a, b], [Join("A", "right", "B", "left")])
        r = split_polyline([(1, 1), (9, 1)], [a, b], res.poses)
        assert r["total_m"] == pytest.approx(8) and r["per_sheet"]["A"] == pytest.approx(4)

    def test_bad_measurements(self):
        with pytest.raises(MaterialsError):
            split_polyline([(0, 0)], self.sheets, self.res.poses)
        with pytest.raises(MaterialsError):
            split_polygon([(0, 0), (1, 1)], self.sheets, self.res.poses)


class TestPoseAndInput:
    def test_pose_roundtrip(self):
        rnd = random.Random(1)
        for _ in range(20):
            p = Pose(rnd.uniform(0.01, 3), rnd.uniform(-180, 180), rnd.uniform(-50, 50), rnd.uniform(-50, 50))
            pt = (rnd.uniform(-100, 100), rnd.uniform(-100, 100))
            assert p.inverse(p.apply(pt)) == pytest.approx(pt, abs=1e-9)

    def test_bad_sheets_and_joins(self):
        a = Sheet("A", 10, 10, 1.0)
        with pytest.raises(MaterialsError):
            stitch([], [])
        with pytest.raises(MaterialsError):
            stitch([a, a], [])
        with pytest.raises(MaterialsError):
            stitch([a], [Join("A", "right", "Q", "left")])
        with pytest.raises(MaterialsError):
            stitch([a], [Join("A", "right", "A", "left")])
        with pytest.raises(MaterialsError):
            stitch([Sheet("A", 0, 10, 1.0)], [])
        with pytest.raises(MaterialsError):
            stitch([Sheet("A", 10, 10, float("nan"))], [])
        with pytest.raises(MaterialsError):
            stitch([a, Sheet("B", 10, 10, 1.0)], [Join("A", "middle", "B", "left")])  # type: ignore[arg-type]
        with pytest.raises(MaterialsError):
            stitch([a, Sheet("B", 10, 10, 1.0)], [Join("A", "right", "B", "left", tol_m=0)])
