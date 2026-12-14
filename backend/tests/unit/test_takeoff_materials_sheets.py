# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Sheet goods: tile/board layout, cut list, offcut reuse, openings, edge cases."""

from __future__ import annotations

import math
import random

import pytest

from app.modules.takeoff.materials import geom
from app.modules.takeoff.materials.errors import MaterialsError
from app.modules.takeoff.materials.sheets import SheetSpec, plan_sheets


def rect(w, h):
    return [(0, 0), (w, 0), (w, h), (0, h)]


T60 = SheetSpec(0.6, 0.6)


class TestCounts:
    def test_aligned_room_needs_no_cuts(self):
        r = plan_sheets(rect(3.0, 2.4), T60)
        assert (r["whole_units"], r["cut_pieces_count"], r["units"]) == (20, 0, 20)
        assert r["waste_area"] == pytest.approx(0, abs=1e-9)

    def test_pinned_origin_counts_edge_cuts(self):
        r = plan_sheets(rect(1.0, 1.2), T60, angle_deg=0, origin=(0, 0))
        assert r["whole_units"] == 2 and r["cut_pieces_count"] == 2 and r["units"] == 4

    def test_origin_search_never_loses_to_a_pinned_origin(self):
        for w, h in [(2.5, 2.5), (3.7, 4.1), (1.1, 5.3)]:
            free = plan_sheets(rect(w, h), T60, angle_deg=0)
            pinned = plan_sheets(rect(w, h), T60, angle_deg=0, origin=(0, 0))
            assert free["units"] <= pinned["units"]

    def test_units_cover_the_area(self):
        rnd = random.Random(2)
        for _ in range(15):
            w, h = rnd.uniform(0.7, 6), rnd.uniform(0.7, 6)
            r = plan_sheets(rect(w, h), SheetSpec(0.45, 0.3, gap=0.003), angle_deg=0)
            assert r["units"] * 0.453 * 0.303 >= w * h - 1e-6
            assert r["units"] == r["whole_units"] + r["units_from_stock_for_cuts"]

    def test_every_cut_piece_fits_one_unit(self):
        r = plan_sheets(rect(4.3, 3.1), SheetSpec(0.6, 0.3, gap=0.002, pattern="running"), angle_deg=0)
        assert r["cut_pieces"]
        for c in r["cut_pieces"]:
            assert c["width"] <= 0.6 + 1e-9 and c["height"] <= 0.3 + 1e-9


class TestOffcutReuse:
    def test_leftover_of_one_cut_serves_the_next(self):
        # two 0.2 x 0.6 end pieces: one tile gives both (0.2 + 0.2 <= 0.6)
        r = plan_sheets(rect(1.4, 1.2), T60, angle_deg=0, origin=(0, 0))
        assert r["whole_units"] == 4
        assert r["cut_pieces_count"] == 2 and r["units_from_stock_for_cuts"] == 1
        assert r["units"] == 5
        assert {c["source"] for c in r["cut_pieces"]} == {"new", "offcut"}

    def test_pieces_too_big_for_a_leftover_need_their_own_tile(self):
        r = plan_sheets(rect(1.0, 1.2), T60, angle_deg=0, origin=(0, 0))  # two 0.4 pieces: 0.4 + 0.4 > 0.6
        assert r["units_from_stock_for_cuts"] == 2

    def test_rotation_of_leftovers_is_opt_in(self):
        # pieces 0.5 x 0.2 and 0.2 x 0.5 from 0.6-square tiles
        poly = [(0, 0), (0.5, 0), (0.5, 0.2), (0.2, 0.2), (0.2, 0.7), (0, 0.7)]
        plain = plan_sheets(poly, SheetSpec(0.6, 0.6), angle_deg=0, origin=(0, 0))
        turned = plan_sheets(poly, SheetSpec(0.6, 0.6, allow_rotate_offcuts=True), angle_deg=0, origin=(0, 0))
        assert turned["units"] <= plain["units"]


class TestOpenings:
    def test_a_hole_covering_a_whole_tile_removes_it(self):
        hole = [(0.6, 0.6), (1.2, 0.6), (1.2, 1.2), (0.6, 1.2)]
        r = plan_sheets(rect(1.8, 1.8), T60, angle_deg=0, origin=(0, 0), holes=[hole])
        assert r["units"] == 8 and r["net_area"] == pytest.approx(1.8 * 1.8 - 0.36)

    def test_a_hole_off_the_grid_forces_cut_tiles(self):
        hole = [(0.3, 0.3), (0.9, 0.3), (0.9, 0.9), (0.3, 0.9)]
        r = plan_sheets(rect(1.8, 1.8), T60, angle_deg=0, origin=(0, 0), holes=[hole])
        # the four tiles around the hole are partly covered by it; all four are still needed
        assert r["units"] == 9

    def test_hole_swallowing_everything_is_an_error(self):
        with pytest.raises(MaterialsError) as e:
            plan_sheets(rect(1, 1), T60, holes=[rect(1, 1)])
        assert e.value.code == "polygon_degenerate"


class TestPatterns:
    def test_running_bond_shifts_alternate_rows(self):
        grid = plan_sheets(rect(3.0, 1.2), SheetSpec(0.6, 0.3), angle_deg=0, origin=(0, 0))
        brick = plan_sheets(rect(3.0, 1.2), SheetSpec(0.6, 0.3, pattern="running"), angle_deg=0, origin=(0, 0))
        assert grid["cut_pieces_count"] == 0
        assert brick["cut_pieces_count"] == 4  # a half tile at each end of the two shifted rows
        assert brick["whole_units"] == 18
        assert brick["units"] == 20  # each half tile's other half serves the next cut

    def test_diagonal_layout_costs_more_than_straight_on_a_square_room(self):
        straight = plan_sheets(rect(3.0, 3.0), T60, angle_deg=0)
        diag = plan_sheets(rect(3.0, 3.0), T60, angle_deg=45, origin=(1.5, 1.5))
        assert diag["units"] > straight["units"]

    def test_auto_angle_picks_the_cheaper_layout(self):
        auto = plan_sheets(rect(3.0, 3.0), T60, angle_deg=None)
        assert auto["angle_deg"] == 0 and auto["units"] == 25

    def test_gap_is_part_of_the_pitch(self):
        r = plan_sheets(rect(2.0, 0.3), SheetSpec(0.3, 0.3, gap=0.1), angle_deg=0, origin=(0, 0))
        # pitch 0.4: tiles at 0, 0.4, ... 1.6 -> five tiles, the last one cut at 2.0
        assert r["units"] == 5


class TestPurchase:
    def test_reserve_and_boxes_round_up(self):
        r = plan_sheets(rect(3.0, 2.4), SheetSpec(0.6, 0.6, waste_pct=10, units_per_box=8))
        assert r["units"] == 20 and r["units_with_reserve"] == 22 and r["boxes"] == 3

    def test_reserve_does_not_overbuy_on_exact_multiples(self):
        r = plan_sheets(rect(3.0, 2.4), SheetSpec(0.6, 0.6, waste_pct=0, units_per_box=10))
        assert r["boxes"] == 2

    def test_formula_reproduces_boxes(self):
        from app.modules.boq.quantity_formula import evaluate_formula

        r = plan_sheets(rect(3.7, 2.9), SheetSpec(0.6, 0.6, waste_pct=7, units_per_box=6))
        v = r["variables"]
        got = evaluate_formula(
            "ceil(layout_units * (1 + waste_pct / 100) / units_per_box)",
            {"layout_units": v["units"], "waste_pct": v["waste_pct"], "units_per_box": v["units_per_box"]},
        )
        assert int(got) == r["boxes"]

    def test_min_cut_flags_slivers_and_search_avoids_them(self):
        spec = SheetSpec(0.6, 0.6, min_cut=0.1)
        pinned = plan_sheets(rect(1.25, 1.2), spec, angle_deg=0, origin=(0, 0))
        free = plan_sheets(rect(1.25, 1.2), spec, angle_deg=0)
        assert pinned["sliver_cuts"] > 0
        assert free["sliver_cuts"] < pinned["sliver_cuts"] or free["sliver_cuts"] == 0


class TestGeometry:
    def test_l_shaped_room(self):
        poly = [(0, 0), (3.6, 0), (3.6, 1.8), (1.8, 1.8), (1.8, 3.6), (0, 3.6)]
        r = plan_sheets(poly, T60, angle_deg=0, origin=(0, 0))
        assert r["net_area"] == pytest.approx(3.6 * 3.6 - 1.8 * 1.8)
        assert r["units"] == 27 and r["cut_pieces_count"] == 0

    def test_rotated_room_with_matching_angle_is_cut_free(self):
        room = geom.rotate(rect(3.0, 2.4), 20)
        r = plan_sheets(room, T60, angle_deg=20)
        assert r["units"] == 20

    def test_negative_coordinates_and_offsets(self):
        room = [(x - 10, y + 7) for x, y in rect(3.0, 2.4)]
        assert plan_sheets(room, T60)["units"] == 20

    def test_clockwise_polygon(self):
        assert plan_sheets(list(reversed(rect(3.0, 2.4))), T60)["units"] == 20

    def test_large_room_is_fast_and_exact(self):
        import time

        t = time.perf_counter()
        r = plan_sheets(rect(30.0, 18.0), SheetSpec(0.3, 0.3, gap=0.003), angle_deg=0)
        assert r["units"] >= math.ceil(540 / (0.303 * 0.303) - 1)
        assert time.perf_counter() - t < 25


class TestBadInput:
    @pytest.mark.parametrize(
        ("spec", "code"),
        [
            (SheetSpec(0, 0.3), "non_positive_value"),
            (SheetSpec(0.3, -1), "non_positive_value"),
            (SheetSpec(0.3, 0.3, gap=0.3), "gap_too_large"),
            (SheetSpec(0.3, 0.3, gap=-0.1), "negative_value"),
            (SheetSpec(0.3, 0.3, stagger=1.0), "invalid_value"),
            (SheetSpec(0.3, 0.3, units_per_box=0), "invalid_value"),
            (SheetSpec(0.3, 0.3, pattern="spiral"), "invalid_value"),  # type: ignore[arg-type]
            (SheetSpec(float("inf"), 0.3), "non_positive_value"),
        ],
    )
    def test_bad_spec(self, spec, code):
        with pytest.raises(MaterialsError) as e:
            plan_sheets(rect(3, 3), spec)
        assert e.value.code == code

    def test_bad_polygon_and_angle(self):
        with pytest.raises(MaterialsError):
            plan_sheets([(0, 0), (1, 0)], T60)
        with pytest.raises(MaterialsError):
            plan_sheets(rect(3, 3), T60, angle_deg=float("nan"))
        with pytest.raises(MaterialsError):
            plan_sheets(rect(3, 3), T60, origin=(float("nan"), 0))

    def test_runaway_unit_count_is_refused(self):
        with pytest.raises(MaterialsError) as e:
            plan_sheets(rect(2000, 2000), SheetSpec(0.1, 0.1), angle_deg=0)
        assert e.value.code == "too_many_units"
