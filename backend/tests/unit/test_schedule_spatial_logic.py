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


def _random_scene(seed: int):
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
    for i in range(300):
        x, y, z = rnd.uniform(0, 20), rnd.uniform(0, 20), rnd.choice([0.0, 3.0, 6.0])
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


@pytest.mark.parametrize(
    ("factor", "declared", "expected"),
    [(1.0, None, 1.0), (1000.0, None, 0.001), (1 / 0.3048, None, 0.3048), (1000.0, "m", 1.0), (1.0, "mm", 0.001)],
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


_SLAB_WALL = ([SLAB, WALL], {"slab": ["s"], "wall": ["w"]}, acts(s=("2027-01-01", "2027-01-31"), w=("2027-02-01", "2027-02-20")))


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
    assert (30000 / 4) ** 2 > MAX_BOX_CELLS
