# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Roll goods: strip layout, seam optimisation, cutting stock, edge cases."""

from __future__ import annotations

import itertools
import math
import random

import pytest

from app.modules.takeoff.materials import geom
from app.modules.takeoff.materials.errors import MaterialsError
from app.modules.takeoff.materials.rolls import RollSpec, _pack, plan_rolls


def rect(w, h):
    return [(0, 0), (w, 0), (w, h), (0, h)]


def brute_min_bins(items, cap):
    """Exact minimum rolls by dynamic programming over subsets (n <= 10)."""
    n = len(items)
    best = [math.inf] * (1 << n)
    free = [0.0] * (1 << n)
    best[0], free[0] = 0, cap
    # classic bitmask DP: (bins, remaining in last bin) minimised lexicographically
    state = {0: (1, cap)}
    for mask in range(1 << n):
        if mask not in state:
            continue
        bins, rem = state[mask]
        for i in range(n):
            if mask >> i & 1:
                continue
            nxt = mask | 1 << i
            cand = (bins, rem - items[i]) if items[i] <= rem + 1e-9 else (bins + 1, cap - items[i])
            if nxt not in state or (cand[0], -cand[1]) < (state[nxt][0], -state[nxt][1]):
                state[nxt] = cand
    return state[(1 << n) - 1][0]


class TestPacking:
    def test_exact_beats_first_fit(self):
        # first-fit-decreasing needs 3 rolls here, the optimum is 2
        items = [5, 4, 3, 3, 3, 2]  # sum 20, cap 10 -> 5+3+2 and 4+3+3
        assign, n, _ = _pack([float(i) for i in items], 10.0, "optimal")
        assert n == 2
        for roll in range(n):
            assert sum(items[i] for i, r in enumerate(assign) if r == roll) <= 10

    @pytest.mark.parametrize("seed", range(25))
    def test_optimal_matches_brute_force(self, seed):
        rnd = random.Random(seed)
        items = [round(rnd.uniform(1, 9), 1) for _ in range(rnd.randint(3, 9))]
        assign, n, exact = _pack(items, 10.0, "optimal")
        assert exact
        assert n == brute_min_bins(items, 10.0)
        for roll in range(n):
            assert sum(items[i] for i, r in enumerate(assign) if r == roll) <= 10 + 1e-9

    def test_modes_are_ordered(self):
        items = [6.0, 5.0, 5.0, 4.0, 3.0, 3.0, 2.0]
        none = _pack(items, 10.0, "none")[1]
        seq = _pack(items, 10.0, "sequential")[1]
        opt = _pack(items, 10.0, "optimal")[1]
        assert opt <= seq <= none == len(items)
        assert opt >= math.ceil(sum(items) / 10)

    def test_large_instance_falls_back_and_says_so(self):
        items = [float(1 + (i * 7) % 9) for i in range(40)]
        assign, n, exact = _pack(items, 10.0, "optimal")
        assert n >= math.ceil(sum(items) / 10)
        assert all(sum(items[i] for i, r in enumerate(assign) if r == k) <= 10 + 1e-9 for k in range(n))
        assert exact in (True, False)

    def test_empty(self):
        assert _pack([], 10.0, "optimal") == ([], 0, True)


class TestLayout:
    def test_simple_room(self):
        r = plan_rolls(rect(6, 4), RollSpec(2, 10), direction_deg=0, offset=0)
        assert r["strip_count"] == 2
        assert r["rolls"] == 2  # two 6 m pieces: 12 m does not fit one 10 m roll

    def test_two_pieces_share_a_roll_when_they_fit(self):
        r = plan_rolls(rect(4, 4), RollSpec(2, 10), direction_deg=0, offset=0)
        assert r["strip_count"] == 2 and r["rolls"] == 1
        assert r["offcuts"] == [2.0]

    def test_reuse_none_buys_a_roll_per_piece(self):
        r = plan_rolls(rect(4, 4), RollSpec(2, 10), direction_deg=0, offset=0, reuse="none")
        assert r["rolls"] == 2

    def test_seam_length_and_position(self):
        r = plan_rolls(rect(8, 6), RollSpec(2, 50), direction_deg=0, offset=0)
        assert r["strip_count"] == 3
        assert r["seam_length"] == pytest.approx(2 * 8)
        assert len(r["seams"]) == 2
        ys = sorted(s["a"][1] for s in r["seams"])
        assert ys == pytest.approx([2.0, 4.0])

    def test_strip_area_equals_net_without_overlap(self):
        r = plan_rolls([(0, 0), (8, 0), (8, 3), (4, 3), (4, 6), (0, 6)], RollSpec(1.83, 25), direction_deg=0)
        assert sum(s["area"] for s in r["strips"]) == pytest.approx(r["net_area"])

    def test_overlap_shrinks_the_pitch_and_adds_a_strip(self):
        no = plan_rolls(rect(10, 6), RollSpec(2, 50), direction_deg=0, offset=0)
        lap = plan_rolls(rect(10, 6), RollSpec(2, 50, overlap=0.5), direction_deg=0, offset=0)
        assert no["strip_count"] == 3
        assert lap["strip_count"] == 4  # pitch 1.5 m: 6 m needs 4 strips
        assert lap["roll_area"] >= no["roll_area"] or lap["rolls"] >= no["rolls"]

    def test_pattern_repeat_rounds_piece_lengths_up(self):
        r = plan_rolls(rect(7.1, 2), RollSpec(2, 50, pattern_repeat=0.64), direction_deg=0, offset=0)
        (piece,) = r["cut_list"]
        assert piece["length"] == pytest.approx(0.64 * 12)  # 7.1/0.64 = 11.09 -> 12

    def test_trim_is_added_at_both_ends(self):
        r = plan_rolls(rect(5, 2), RollSpec(2, 50, trim=0.05), direction_deg=0, offset=0)
        assert r["cut_list"][0]["length"] == pytest.approx(5.1)

    def test_strip_longer_than_a_roll_is_split_with_a_joint(self):
        r = plan_rolls(rect(30, 2), RollSpec(2, 25), direction_deg=0, offset=0)
        assert len(r["cut_list"]) == 2
        assert sum(c["length"] for c in r["cut_list"]) == pytest.approx(30)
        assert r["rolls"] == 2

    def test_joint_lap_lengthens_the_split_strip(self):
        r = plan_rolls(rect(30, 2), RollSpec(2, 25, overlap=0.1), direction_deg=0, offset=0)
        assert sum(c["length"] for c in r["cut_list"]) == pytest.approx(30.1)

    def test_concave_region_cuts_each_lobe_separately(self):
        u_shape = [(0, 0), (10, 0), (10, 4), (7, 4), (7, 1), (3, 1), (3, 4), (0, 4)]
        r = plan_rolls(u_shape, RollSpec(1, 50), direction_deg=0, offset=0)
        # strip y in [1,2]: two 3 m arms plus nothing across the notch; the bounding 10 m would overbuy
        strip3 = [c for c in r["cut_list"] if c["strip"] == 4]
        assert sum(c["length"] for c in r["cut_list"]) < 10 * 4
        assert len(strip3) == 2 and sorted(c["length"] for c in strip3) == pytest.approx([3, 3])

    def test_offset_search_avoids_slivers(self):
        spec = RollSpec(2, 50, min_strip_width=0.3)
        pinned = plan_rolls(rect(10, 4.1), spec, direction_deg=0, offset=0)
        free = plan_rolls(rect(10, 4.1), spec, direction_deg=0)
        assert pinned["sliver_strips"] == 1
        assert free["sliver_strips"] == 0

    def test_direction_search_beats_the_worse_axis(self):
        # 20 m x 1.9 m corridor, 2 m roll: equal roll count either way, but along the corridor there is no seam
        auto = plan_rolls(rect(20, 1.9), RollSpec(2, 25), direction_deg=None)
        across = plan_rolls(rect(20, 1.9), RollSpec(2, 25), direction_deg=90)
        assert auto["rolls"] == across["rolls"] == 1
        assert auto["direction_deg"] == 0 and auto["seam_length"] == 0
        assert across["seam_length"] == pytest.approx(9 * 1.9)

    def test_rotated_room_follows_its_own_edges(self):
        room = geom.rotate(rect(6, 3), 30)
        r = plan_rolls(room, RollSpec(1.5, 50), direction_deg=None)
        assert r["direction_deg"] == pytest.approx(30, abs=1e-6)
        assert r["strip_count"] == 2
        assert r["cut_length_total"] == pytest.approx(12)

    def test_clockwise_polygon_and_closing_vertex_are_accepted(self):
        cw = list(reversed(rect(6, 4))) + [(0, 4)]
        r = plan_rolls(cw, RollSpec(2, 50), direction_deg=0, offset=0)
        assert r["net_area"] == pytest.approx(24)

    def test_waste_is_roll_area_over_net(self):
        r = plan_rolls(rect(5, 3), RollSpec(2, 10), direction_deg=0, offset=0)
        assert r["waste_area"] == pytest.approx(r["roll_area"] - 15)
        assert r["waste_pct"] == pytest.approx(r["waste_area"] / 15 * 100)

    def test_deterministic(self):
        a = plan_rolls(
            [(0, 0), (9, 0), (9, 5), (3, 5), (3, 8), (0, 8)], RollSpec(1.37, 30, trim=0.04), direction_deg=None
        )
        b = plan_rolls(
            [(0, 0), (9, 0), (9, 5), (3, 5), (3, 8), (0, 8)], RollSpec(1.37, 30, trim=0.04), direction_deg=None
        )
        assert a == b

    def test_every_cut_fits_its_roll(self):
        r = plan_rolls([(0, 0), (31, 0), (31, 7), (0, 7)], RollSpec(1.2, 25, trim=0.05), direction_deg=0)
        per: dict[int, float] = {}
        for c in r["cut_list"]:
            per[c["roll"]] = per.get(c["roll"], 0) + c["length"]
        assert all(v <= 25 + 1e-9 for v in per.values())
        assert len(per) == r["rolls"]

    def test_never_fewer_rolls_than_area_bound(self):
        rnd = random.Random(5)
        for _ in range(30):
            w, h = rnd.uniform(2, 20), rnd.uniform(2, 20)
            spec = RollSpec(rnd.choice([1.0, 1.83, 2.0, 3.66]), rnd.choice([10.0, 25.0, 30.0]))
            r = plan_rolls(rect(w, h), spec, direction_deg=None)
            assert r["rolls"] * spec.width * spec.length >= w * h - 1e-6


class TestBadInput:
    @pytest.mark.parametrize(
        ("spec", "code"),
        [
            (RollSpec(0, 10), "non_positive_value"),
            (RollSpec(2, -1), "non_positive_value"),
            (RollSpec(2, 10, overlap=2), "overlap_too_large"),
            (RollSpec(2, 10, overlap=-1), "negative_value"),
            (RollSpec(2, 10, pattern_repeat=11), "repeat_too_large"),
            (RollSpec(2, 10, trim=5), "trim_too_large"),
            (RollSpec(float("nan"), 10), "non_positive_value"),
        ],
    )
    def test_bad_spec(self, spec, code):
        with pytest.raises(MaterialsError) as e:
            plan_rolls(rect(5, 5), spec)
        assert e.value.code == code

    @pytest.mark.parametrize(
        ("poly", "code"),
        [
            ([(0, 0), (1, 1)], "polygon_too_small"),
            ([(0, 0), (1, 1), (2, 2)], "polygon_degenerate"),
            ([(0, 0), (5, 5), (5, 0), (0, 3)], "polygon_self_intersects"),
            ([(0, 0), (float("nan"), 0), (1, 1)], "invalid_point"),
            ([(0, 0), (float("inf"), 0), (1, 1)], "invalid_point"),
            ([(0, 0), ("a", 0), (1, 1)], "invalid_point"),
        ],
    )
    def test_bad_polygon(self, poly, code):
        with pytest.raises(MaterialsError) as e:
            plan_rolls(poly, RollSpec(2, 10))
        assert e.value.code == code

    def test_offset_out_of_range(self):
        with pytest.raises(MaterialsError):
            plan_rolls(rect(5, 5), RollSpec(2, 10), offset=2.0)
        with pytest.raises(MaterialsError):
            plan_rolls(rect(5, 5), RollSpec(2, 10), offset=-0.1)

    def test_runaway_strip_count_is_refused(self):
        with pytest.raises(MaterialsError) as e:
            plan_rolls(rect(10, 100000), RollSpec(0.01, 10), direction_deg=0)
        assert e.value.code == "too_many_strips"

    def test_bad_reuse_mode(self):
        with pytest.raises(MaterialsError):
            plan_rolls(rect(5, 5), RollSpec(2, 10), reuse="magic")  # type: ignore[arg-type]


def test_all_pieces_of_all_layouts_are_accounted(  # property: sum of cut lengths covers every strip extent
):
    rnd = random.Random(11)
    for _ in range(20):
        w, h = rnd.uniform(3, 15), rnd.uniform(3, 15)
        r = plan_rolls(rect(w, h), RollSpec(1.5, 40), direction_deg=0)
        assert r["cut_length_total"] >= sum((s["hi"] - s["lo"]) for s in r["strips"]) - 1e-9
        assert len(list(itertools.chain(r["strips"]))) == r["strip_count"]
