"""Model-derived schedule logic check: one fixture per rule plus edge cases."""

from datetime import date

import pytest

from app.modules.schedule.spatial_logic import (
    ActivityWindow,
    Box,
    Element,
    check_logic,
    element_role,
)


def box(x0, y0, z0, x1, y1, z1):
    return Box(x0, y0, z0, x1, y1, z1)


def acts(**windows):
    return {
        k: ActivityWindow(k, k.title(), date.fromisoformat(s) if s else None, date.fromisoformat(e) if e else None)
        for k, (s, e) in windows.items()
    }


WALL = Element("wall", "IfcWall", box(0, 0, 0, 10, 0.2, 3), storey="L1")
SLAB = Element("slab", "IfcSlab", box(0, 0, -0.3, 10, 10, 0), storey="L1")
PIPE = Element("pipe", "IfcPipeSegment", box(4, -0.5, 1, 4.1, 0.7, 1.1), storey="L1")
DOOR = Element("door", "IfcDoor", box(2, 0, 0, 3, 0.2, 2.1), storey="L1")
TILE = Element("tile", "IfcCovering", box(0, 0.2, 0, 10, 0.21, 3), storey="L1")


def run(elements, links, activities, rels=()):
    return check_logic(elements, links, activities, list(rels))


@pytest.mark.parametrize(
    ("other", "rule"),
    [(PIPE, "penetrates"), (DOOR, "hosts"), (TILE, "substrate")],
)
def test_rule_on_wall_flags_dependent_before_host(other, rule):
    found = run(
        [WALL, other],
        {"wall": ["w"], other.id: ["o"]},
        acts(w=("2027-03-01", "2027-03-20"), o=("2027-03-10", "2027-03-15")),
    )
    assert [(f.kind, f.rule, f.predecessor_activity_id, f.successor_activity_id) for f in found] == [
        ("sequence_conflict", rule, "w", "o")
    ]
    assert found[0].days_early == 11  # starts 10 March, host finishes 20 March
    assert found[0].examples == [("wall", other.id)]
    assert found[0].room == "L1"


def test_wall_resting_on_slab_is_supported():
    found = run(
        [SLAB, WALL],
        {"slab": ["s"], "wall": ["w"]},
        acts(s=("2027-01-01", "2027-01-31"), w=("2027-02-01", "2027-02-20")),
    )
    assert [(f.kind, f.rule) for f in found] == [("missing_logic", "supports")]


@pytest.mark.parametrize(("role", "ifc"), [("wall", "IfcWall"), ("column", "IfcColumn")])
def test_upper_storey_wall_or_column_rests_on_the_one_below(role, ifc):
    lower = Element("lo", ifc, box(0, 0, 0, 1, 1, 3), storey="L1")
    upper = Element("up", ifc, box(0, 0, 3, 1, 1, 6), storey="L2")
    found = run(
        [lower, upper],
        {"lo": ["a"], "up": ["b"]},
        acts(a=("2027-03-10", "2027-03-20"), b=("2027-03-01", "2027-03-05")),
    )
    assert [(f.kind, f.rule, f.predecessor_activity_id, f.successor_activity_id) for f in found] == [
        ("sequence_conflict", "supports", "a", "b")
    ]


def test_transitive_logic_path_means_no_finding():
    found = run(
        [SLAB, WALL],
        {"slab": ["s"], "wall": ["w"]},
        acts(s=("2027-01-01", "2027-01-31"), m=("2027-02-01", "2027-02-01"), w=("2027-02-02", "2027-02-20")),
        rels=[("s", "m"), ("m", "w")],
    )
    assert found == []


def test_conflict_is_reported_even_when_logic_exists():
    found = run(
        [WALL, PIPE],
        {"wall": ["w"], "pipe": ["p"]},
        acts(w=("2027-03-01", "2027-03-20"), p=("2027-03-01", "2027-03-02")),
        rels=[("w", "p")],
    )
    assert [f.kind for f in found] == ["sequence_conflict"]


def test_pipe_ending_inside_wall_does_not_penetrate():
    stub = Element("stub", "IfcPipeSegment", box(4, -0.5, 1, 4.1, 0.1, 1.1))
    assert (
        run(
            [WALL, stub],
            {"wall": ["w"], "stub": ["p"]},
            acts(w=("2027-03-01", "2027-03-20"), p=("2027-03-01", "2027-03-02")),
        )
        == []
    )


def test_same_activity_null_box_unlinked_and_unknown_role_are_ignored():
    nobox = Element("nobox", "IfcPipeSegment", None)
    odd = Element("odd", "Proxy", box(4, -0.5, 1, 4.1, 0.7, 1.1))
    unlinked = Element("unl", "IfcDoor", box(2, 0, 0, 3, 0.2, 2.1))
    found = run(
        [WALL, PIPE, nobox, odd, unlinked],
        {"wall": ["w"], "pipe": ["w"], "nobox": ["p"], "odd": ["p"]},
        acts(w=("2027-03-01", "2027-03-20"), p=("2027-03-01", "2027-03-02")),
    )
    assert found == []


def test_pairs_aggregate_per_activity_pair_and_room_with_capped_examples():
    doors = [Element(f"d{i}", "Doors", box(i, 0, 0, i + 0.9, 0.2, 2), storey="L1") for i in range(6)]
    found = run(
        [WALL, *doors],
        {"wall": ["w"], **{d.id: ["o"] for d in doors}},
        acts(w=("2027-03-01", "2027-03-20"), o=("2027-03-05", "2027-03-06")),
    )
    assert len(found) == 1
    assert found[0].element_pairs == 6
    assert len(found[0].examples) == 3


def test_room_comes_from_containing_space():
    space = Element("sp", "IfcSpace", box(0, -1, 0, 5, 1, 3), name="Room 101")
    found = run(
        [WALL, PIPE, space],
        {"wall": ["w"], "pipe": ["p"]},
        acts(w=("2027-03-01", "2027-03-20"), p=("2027-03-01", "2027-03-02")),
    )
    assert found[0].room == "Room 101"


@pytest.mark.parametrize(
    ("text", "role"),
    [
        ("IfcWallStandardCase", "wall"),
        ("Walls", "wall"),
        ("Floors", "slab"),
        ("Pipes", "mep"),
        ("Duct Fittings", "mep"),
        ("IfcCovering", "finish"),
        ("Rooms", "space"),
        ("IfcColumn", "column"),
        (None, None),
    ],
)
def test_roles(text, role):
    assert element_role(text) == role


def test_bad_box_is_rejected():
    assert Box.parse({"min_x": 1, "min_y": 0, "min_z": 0, "max_x": 0, "max_y": 1, "max_z": 1}) is None
    assert Box.parse({"min_x": "a"}) is None
    assert Box.parse(None) is None


def _random_scene(seed: int, n: int = 300, extent: float = 20.0):
    import random

    rnd = random.Random(seed)
    types = [
        "IfcWall",
        "IfcSlab",
        "IfcBeam",
        "IfcColumn",
        "IfcPipeSegment",
        "IfcDoor",
        "IfcCovering",
        "IfcSpace",
        "Proxy",
    ]
    els, links = [], {}
    acts = {}
    for a in range(12):
        s = date(2027, 1, 1).toordinal() + rnd.randint(0, 60)
        acts[f"a{a}"] = ActivityWindow(f"a{a}", f"A{a}", date.fromordinal(s), date.fromordinal(s + rnd.randint(0, 15)))
    for i in range(n):
        x, y, z = rnd.uniform(0, extent), rnd.uniform(0, extent), rnd.choice([0.0, 3.0, 6.0])
        dx, dy, dz = rnd.choice([(6, 0.2, 3), (0.2, 6, 3), (6, 6, 0.3), (0.1, 1.2, 0.1), (1, 0.2, 2), (0.4, 0.4, 3)])
        e = Element(
            f"e{i}", rnd.choice(types), box(x, y, z, x + dx, y + dy, z + dz), storey=f"L{int(z // 3)}", name=f"S{i}"
        )
        els.append(e)
        if rnd.random() < 0.9:
            links[e.id] = rnd.sample(list(acts), rnd.choice([1, 1, 1, 2]))
    rels = [(f"a{rnd.randint(0, 11)}", f"a{rnd.randint(0, 11)}") for _ in range(10)]
    return els, links, acts, rels


@pytest.mark.parametrize("seed", range(8))
def test_vectorised_engine_matches_the_scalar_reference(seed):
    from tests.unit._spatial_logic_reference import check_logic_reference

    els, links, acts, rels = _random_scene(seed)

    def summary(found):
        return sorted(
            (f.kind, f.predecessor_activity_id, f.successor_activity_id, f.room, f.days_early, f.element_pairs)
            for f in found
        )

    want = summary(check_logic_reference(els, links, acts, rels))
    assert want, "scene too sparse to compare"
    assert summary(check_logic(els, links, acts, rels)) == want


def test_large_multi_cell_scene_matches_the_scalar_reference_within_a_time_budget():
    import time

    from tests.unit._spatial_logic_reference import check_logic_reference

    els, links, acts_, rels = _random_scene(99, n=1500, extent=60.0)

    def summary(found):
        return sorted(
            (f.kind, f.predecessor_activity_id, f.successor_activity_id, f.room, f.days_early, f.element_pairs)
            for f in found
        )

    t0 = time.perf_counter()
    got = summary(check_logic(els, links, acts_, rels))
    elapsed = time.perf_counter() - t0
    want = summary(check_logic_reference(els, links, acts_, rels))
    assert want and got == want
    assert elapsed < 20, f"vectorised engine took {elapsed:.1f}s on 1500 elements"


@pytest.mark.parametrize(
    ("factor", "declared", "expected"),
    [
        (1.0, None, 1.0),
        (1000.0, None, 0.001),
        (1 / 0.3048, "ft", 0.3048),
        (1 / 0.3048, None, 1.0),
        (1000.0, "m", 1.0),
        (1.0, "mm", 0.001),
    ],
)
def test_model_units_are_declared_or_inferred_from_wall_height(factor, declared, expected):
    from app.modules.schedule.spatial_logic import metres_per_unit

    walls = [
        Element(f"w{i}", "IfcWall", box(0, 0, 0, 5 * factor, 0.2 * factor, (2.8 + i * 0.1) * factor)) for i in range(5)
    ]
    assert metres_per_unit(walls, declared) == pytest.approx(expected)


def test_a_millimetre_model_finds_the_same_findings_as_metres():
    from app.modules.schedule.spatial_logic import check_pairs, derive_pairs

    def mm(e):
        b = e.box
        return Element(e.id, e.element_type, box(*(v * 1000 for v in (b.x0, b.y0, b.z0, b.x1, b.y1, b.z1))), e.storey)

    links = {"wall": ["w"], "pipe": ["p"]}
    windows = acts(w=("2027-03-01", "2027-03-20"), p=("2027-03-10", "2027-03-15"))
    found = check_pairs(derive_pairs([mm(WALL), mm(PIPE)], 0.001), links, windows, [])
    assert [(f.kind, f.rule) for f in found] == [("sequence_conflict", "penetrates")]


_SLAB_WALL = (
    [SLAB, WALL],
    {"slab": ["s"], "wall": ["w"]},
    acts(s=("2027-01-01", "2027-01-31"), w=("2027-02-01", "2027-02-20")),
)


@pytest.mark.parametrize(
    ("rel", "kinds"),
    [
        (("s", "w"), []),
        (("s", "w", "FS", 0), []),
        (("s", "w", "FS", 3), []),
        (("s", "w", "SS", 0), ["missing_logic"]),
        (("s", "w", "FF", 0), ["missing_logic"]),
        (("s", "w", "SF", 0), ["missing_logic"]),
        (("s", "w", "FS", -5), ["missing_logic"]),
    ],
)
def test_only_finish_to_start_with_non_negative_lag_counts_as_logic(rel, kinds):
    els, links, wins = _SLAB_WALL
    assert [f.kind for f in run(els, links, wins, rels=[rel])] == kinds


def test_a_chain_through_a_non_fs_link_is_not_logic():
    wins = acts(s=("2027-01-01", "2027-01-31"), m=("2027-02-01", "2027-02-01"), w=("2027-02-02", "2027-02-20"))
    found = run([SLAB, WALL], {"slab": ["s"], "wall": ["w"]}, wins, rels=[("s", "m", "SS", 0), ("m", "w", "FS", 0)])
    assert [f.kind for f in found] == ["missing_logic"]


def test_edges_fall_back_to_embedded_dependencies_and_drop_summaries():
    from app.modules.schedule.spatial_logic import schedule_edges

    acts_ = [
        ("a", "task", []),
        ("b", "task", [{"activity_id": "a", "type": "ss", "lag_days": 2}, "a"]),
        ("g", "summary", [{"activity_id": "a"}]),
    ]
    assert schedule_edges([], acts_) == [("a", "b", "SS", 2), ("a", "b", "FS", 0)]
    # the table wins when it has rows; embedded JSON is not merged
    assert schedule_edges([("a", "b", None, None)], acts_) == [("a", "b", "FS", 0)]
    assert schedule_edges([("a", "g", "FS", 0)], acts_) == []


def test_oversized_and_non_finite_boxes_are_skipped_not_exploded():
    from app.modules.schedule.spatial_logic import MAX_BOX_CELLS, derive_pairs

    assert Box.parse({"min_x": 0, "min_y": 0, "min_z": 0, "max_x": float("inf"), "max_y": 1, "max_z": 1}) is None
    huge = Element("big", "IfcSlab", box(0, 0, -0.3, 30000, 30000, 0), storey="L1")
    pairs = derive_pairs([huge, WALL, PIPE])
    assert pairs.skipped == 1 and pairs.size == 1  # the slab is reported, the wall/pipe pair still works
    far = Element("far", "IfcWall", box(1e12, 0, 0, 1e12 + 1, 1, 3))
    assert derive_pairs([far, PIPE]).skipped == 1
    assert MAX_BOX_CELLS < (30000 / 4) ** 2


def test_undated_activities_have_no_order_to_protect():
    els, links = [SLAB, WALL], {"slab": ["s"], "wall": ["w"]}
    assert run(els, links, acts(s=(None, None), w=("2027-02-01", "2027-02-20"))) == []
    assert run(els, links, acts(s=("2027-01-01", None), w=(None, None))) == []
    assert run(els, links, acts(s=("2027-01-01", "2027-01-31"), w=(None, "2027-02-20"))) == []


def test_tall_metre_model_is_not_mistaken_for_feet():
    from app.modules.schedule.spatial_logic import metres_per_unit

    halls = [Element(f"w{i}", "IfcWall", box(0, 0, 0, 20, 0.3, 8 + i * 0.1)) for i in range(5)]
    assert metres_per_unit(halls) == 1.0
    assert metres_per_unit(halls, "ft") == pytest.approx(0.3048)


def _grid_model(n=6):
    els = [Element("slab", "IfcSlab", box(0, 0, -0.3, 20, 20, 0), storey="L1")]
    links = {"slab": ["s"]}
    for i in range(n):
        els.append(Element(f"w{i}", "IfcWall", box(i * 3, 0, 0, i * 3 + 0.2, 8, 3), storey="L1"))
        links[f"w{i}"] = [f"a{i % 3}", "x"]
    a = acts(
        s=("2027-01-01", "2027-01-31"),
        x=("2027-02-01", "2027-02-02"),
        **{f"a{i}": ("2027-01-10", "2027-02-02") for i in range(3)},
    )
    return els, links, a


def test_candidate_join_is_streamed_in_bounded_chunks(monkeypatch):
    from app.modules.schedule import spatial_logic as sl

    els, links, a = _grid_model()
    want_pairs = sl.derive_pairs(els)
    want = sl.check_pairs(want_pairs, links, a, [])
    monkeypatch.setattr(sl, "JOIN_CHUNK_ROWS", 3)
    got_pairs = sl.derive_pairs(els)
    assert got_pairs.host.tolist() == want_pairs.host.tolist()
    assert got_pairs.other.tolist() == want_pairs.other.tolist()
    got = sl.check_pairs(got_pairs, links, a, [])
    assert [(f.key, f.kind, f.element_pairs, f.examples) for f in got] == [
        (f.key, f.kind, f.element_pairs, f.examples) for f in want
    ]
    assert want


def test_join_iter_never_exceeds_the_row_cap_for_multi_match_keys():
    import numpy as np

    from app.modules.schedule.spatial_logic import _join_iter

    left = np.array([1, 1, 2, 2, 2, 3], dtype=np.int64)
    right = np.array([1, 2, 2, 3, 3, 3], dtype=np.int64)
    chunks = list(_join_iter(left, right, 4))
    assert all(len(li) <= 4 for li, _ in chunks) and len(chunks) > 1
    assert sum(len(li) for li, _ in chunks) == 2 * 1 + 3 * 2 + 1 * 3


def test_capped_findings_keep_every_room_visible():
    from app.modules.schedule.spatial_logic import check_pairs_capped, derive_pairs

    els = [
        Element("s1", "IfcSlab", box(0, 0, -0.3, 10, 10, 0), storey="L1"),
        Element("wa", "IfcWall", box(0, 0, 0, 0.2, 5, 3), storey="L1"),
        Element("wb", "IfcWall", box(2, 0, 0, 2.2, 5, 3), storey="L1"),
        Element("s2", "IfcSlab", box(0, 0, 9.7, 10, 10, 10), storey="L2"),
        Element("wc", "IfcWall", box(0, 0, 10, 0.2, 5, 13), storey="L2"),
    ]
    links = {"s1": ["s1"], "wa": ["a"], "wb": ["b"], "s2": ["s2"], "wc": ["c"]}
    a = acts(
        s1=("2027-01-01", "2027-02-10"),
        a=("2027-01-01", "2027-01-05"),
        b=("2027-01-01", "2027-01-05"),
        s2=("2027-01-01", "2027-01-31"),
        c=("2027-01-20", "2027-01-25"),
    )
    res = check_pairs_capped(derive_pairs(els), links, a, [], limit=2)
    assert res.total == 3
    assert len(res.findings) == 2
    assert {f.room for f in res.findings} == {"L1", "L2"}
    assert {r: tuple(c) for r, c in res.room_counts.items()} == {"level:L1": (2, 0), "level:L2": (1, 0)}


_WP = (
    [WALL, PIPE],
    {"wall": ["w"], "pipe": ["p"]},
    acts(w=("2027-03-01", "2027-03-10"), p=("2027-03-12", "2027-03-15")),
)


@pytest.mark.parametrize(
    "rel",
    [("w", "p", "SS", 0), ("w", "p", "FF", 0), ("w", "p", "SF", 0), ("w", "p", "FS", -3)],
)
def test_links_that_do_not_guarantee_finish_before_start_do_not_count(rel):
    found = run(*_WP, rels=[rel])
    assert [f.kind for f in found] == ["missing_logic"]


def test_fs_with_lag_and_plain_pairs_count_as_logic():
    assert run(*_WP, rels=[("w", "p", "FS", 2)]) == []
    assert run(*_WP, rels=[("w", "p")]) == []


def test_opposite_direction_link_is_reported_as_inverted_logic():
    found = run(*_WP, rels=[("m", "x", "FS", 0), ("p", "m", "FS", 0), ("m", "w", "FS", 0)])
    assert [(f.kind, f.predecessor_activity_id) for f in found] == [("inverted_logic", "w")]


def test_long_chain_uses_targeted_search_not_per_source_sets():
    n = 3000
    chain = [(f"a{i}", f"a{i + 1}", "FS", 0) for i in range(n)]
    found = run(*_WP, rels=chain + [("w", "a0"), (f"a{n}", "p")])
    assert found == []


def test_oversized_and_non_finite_boxes_are_skipped_and_counted():
    huge = Element("huge", "IfcSlab", box(0, 0, 0, 20000, 20000, 200))
    assert Box.parse({"min_x": 0, "min_y": 0, "min_z": 0, "max_x": float("inf"), "max_y": 1, "max_z": 1}) is None
    from app.modules.schedule.spatial_logic import check_pairs, derive_pairs

    pairs = derive_pairs([huge, PIPE])
    assert check_pairs(pairs, {"huge": ["w"], "pipe": ["p"]}, _WP[2], []) == [] and pairs.skipped == 1


def test_same_space_name_on_two_storeys_does_not_merge_findings():
    def at(z, storey):
        return [
            Element(f"w{storey}", "IfcWall", box(0, 0, z, 10, 0.2, z + 3), storey=storey),
            Element(f"p{storey}", "IfcPipeSegment", box(4, -0.5, z + 1, 4.1, 0.7, z + 1.1), storey=storey),
            Element(f"s{storey}", "IfcSpace", box(0, -1, z, 5, 1, z + 3), storey=storey, name="Office"),
        ]

    els = at(0, "L1") + at(10, "L2")
    ea = {"wL1": ["w"], "pL1": ["p"], "wL2": ["w"], "pL2": ["p"]}
    found = check_logic(els, ea, acts(w=("2027-03-01", "2027-03-20"), p=("2027-03-01", "2027-03-02")), [])
    assert sorted(f.room for f in found) == ["Office (L1)", "Office (L2)"]
    assert all(f.element_pairs == 1 for f in found)


def test_overlapping_spaces_pick_the_tightest_regardless_of_order():
    big = Element("big", "IfcSpace", box(-5, -5, 0, 20, 20, 3), name="Hall")
    small = Element("small", "IfcSpace", box(0, -1, 0, 5, 1, 3), name="Room 101")
    a = acts(w=("2027-03-01", "2027-03-20"), p=("2027-03-01", "2027-03-02"))
    ea = {"wall": ["w"], "pipe": ["p"]}
    for spaces in ([big, small], [small, big]):
        assert check_logic([WALL, PIPE, *spaces], ea, a, [])[0].room == "Room 101"


def test_dateless_pairs_are_skipped_and_open_predecessor_is_a_conflict():
    els = [WALL, PIPE]
    ea = {"wall": ["w"], "pipe": ["p"]}
    assert check_logic(els, ea, acts(w=(None, None), p=("2027-03-01", "2027-03-02")), []) == []
    assert check_logic(els, ea, acts(w=("2027-03-01", "2027-03-20"), p=(None, None)), []) == []
    open_pred = check_logic(els, ea, acts(w=("2027-02-01", None), p=("2027-03-01", "2027-03-02")), [])
    assert [f.kind for f in open_pred] == ["sequence_conflict"]
    assert open_pred[0].predecessor_finish is None


def _one(host, other, host_act="h", other_act="o"):
    return run(
        [host, other],
        {host.id: [host_act], other.id: [other_act]},
        acts(h=("2027-01-01", "2027-01-31"), o=("2027-02-01", "2027-02-20")),
    )


COLUMN = Element("col", "IfcColumn", box(0, 0, 0, 0.4, 0.4, 3), storey="L1")
BEAM = Element("beam", "IfcBeam", box(0, 0, 3, 5, 0.3, 3.5), storey="L1")


@pytest.mark.parametrize(
    ("host", "other"),
    [
        (COLUMN, Element("slab2", "IfcSlab", box(-1, -1, 3, 5, 5, 3.3), storey="L1")),
        (COLUMN, BEAM),
        (WALL, Element("slab3", "IfcSlab", box(0, 0, 3, 10, 5, 3.3), storey="L1")),
        (BEAM, Element("wall2", "IfcWall", box(0, 0, 3.5, 5, 0.2, 6), storey="L1")),
        (SLAB, Element("col2", "IfcColumn", box(1, 1, 0, 1.4, 1.4, 3), storey="L1")),
    ],
)
def test_supports_in_each_direction(host, other):
    found = _one(host, other)
    assert [(f.kind, f.rule, f.confidence) for f in found] == [("missing_logic", "supports", 0.8)]


def test_window_is_hosted_by_wall_and_ceiling_finish_is_substrate():
    window = Element("win", "IfcWindow", box(2, 0, 1, 3, 0.2, 2), storey="L1")
    assert [(f.rule, f.confidence) for f in _one(WALL, window)] == [("hosts", 0.75)]
    ceiling = Element("ceil", "IfcCeiling", box(0, 0, 3, 10, 5, 3.02), storey="L1")
    lining = Element("lin", "IfcCovering", box(0, 0, 2.98, 10, 5, 3), storey="L1")
    assert [(f.rule, f.confidence) for f in _one(ceiling, lining)] == [("substrate", 0.6)]


def test_touching_within_tolerance_counts_and_a_gap_beyond_it_does_not():
    near = Element("near", "IfcWall", box(0, 0, 0.04, 1, 1, 3), storey="L1")
    far = Element("far", "IfcWall", box(0, 0, 0.3, 1, 1, 3), storey="L1")
    assert [f.rule for f in _one(SLAB, near)] == ["supports"]
    assert _one(SLAB, far) == []


def test_floor_finish_depends_on_slab_not_on_wall_touching_its_edge():
    floor = Element("floor", "IfcCovering", box(0, 0.2, 0, 10, 5, 0.02), storey="L1")
    found = run(
        [SLAB, WALL, floor],
        {"slab": ["s"], "wall": ["w"], "floor": ["f"]},
        acts(s=("2027-01-01", "2027-01-10"), w=("2027-01-11", "2027-01-31"), f=("2027-01-12", "2027-01-20")),
        rels=[("s", "w")],
    )
    assert [(f.predecessor_activity_id, f.successor_activity_id) for f in found] == [("s", "f")]


def test_spaces_sharing_a_name_get_distinct_room_ids():
    def space(i, storey, z):
        return Element(i, "IfcSpace", box(-1, -1, z, 12, 3, z + 3), storey, "Office")

    els = [
        space("s1", "L1", 0),
        space("s2", "L2", 3),
        Element("wall", "IfcWall", box(0, 0, 0, 10, 0.2, 3), "L1"),
        Element("wall2", "IfcWall", box(0, 0, 3, 10, 0.2, 6), "L2"),
        Element("pipe", "IfcPipeSegment", box(4, -0.5, 1, 4.1, 0.7, 1.1), "L1"),
        Element("pipe2", "IfcPipeSegment", box(4, -0.5, 4, 4.1, 0.7, 4.1), "L2"),
    ]
    ea = {"wall": ["w"], "wall2": ["w"], "pipe": ["p"], "pipe2": ["p"]}
    found = check_logic(els, ea, acts(w=("2027-03-01", "2027-03-20"), p=("2027-03-10", "2027-03-15")), [])
    assert sorted((f.room, f.room_id) for f in found) == [("Office (L1)", "s1"), ("Office (L2)", "s2")]
