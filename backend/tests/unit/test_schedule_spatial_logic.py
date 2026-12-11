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
    stats: dict[str, int] = {}
    found = check_logic([huge, PIPE], {"huge": ["w"], "pipe": ["p"]}, _WP[2], [], stats)
    assert found == [] and stats["skipped_elements"] == 1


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
