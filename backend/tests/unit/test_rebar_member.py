# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Tie zones, tie counts and cutting list of one reinforced member.

Worked example: four columns C1, 400 x 400, cover 40, 3,000 mm high. Zones 600 at 100,
1,800 at 200, 600 at 100: 6 + 9 + 6 + 1 = 22 ties. Eight bars dia 20, 3,900 mm long,
and ties dia 10 shape 51 with A 320, B 320, C 100.

BS 8666:2020, table 5, shape 51: L = 2(A + B + C) - 2.5r - 5d. Table 2 gives r = 2d = 20
for d = 10, so L = 2 x 740 - 50 - 50 = 1380. A and B are 400 - 2 x 40 = 320, the outside
size of a tie at the nominal cover. Unit weights use the schedule's d squared / 162.
"""

from __future__ import annotations

from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from app.core.validation.engine import ValidationContext
from app.modules.rebar_schedule.bbs import compute_row, totals_by_diameter
from app.modules.rebar_schedule.member_math import cutting_list, tie_checks, tie_layout
from app.modules.rebar_schedule.member_validators import RULES

ZONES = [(D("600"), D("100")), (D("1800"), D("200")), (D("600"), D("100"))]


def _bar(mark: str, code: str, dia: str, per_member: int, **dims: str) -> SimpleNamespace:
    values = compute_row(
        standard="BS8666",
        code=code,
        diameter_mm=D(dia),
        dims={k: D(v) for k, v in dims.items()},
        members_count=4,
        bars_per_member=per_member,
    )
    return SimpleNamespace(
        bar_mark=mark, diameter_mm=D(dia), steel_grade=None, members_count=4, bars_per_member=per_member, **values
    )


def _c1(ties: int = 22) -> list[SimpleNamespace]:
    return [_bar("01", "00", "20", 8, A="3900"), _bar("02", "51", "10", ties, A="320", B="320", C="100")]


def test_worked_example_ties_lengths_and_weights() -> None:
    layout = tie_layout(ZONES)
    assert layout is not None
    assert [z["spaces"] for z in layout["zones"]] == [6, 9, 6]
    assert layout["tie_count"] == 22 and layout["total_length_mm"] == D("3000")

    bars = _c1()
    main, tie = bars
    assert (main.total_length_m, main.weight_kg) == (D("124.800"), D("308.144"))
    assert (tie.cut_length_mm, tie.total_length_m, tie.weight_kg) == (D("1380"), D("121.440"), D("74.965"))
    assert sum(t["weight_kg"] for t in totals_by_diameter(bars)) == D("383.109")
    assert tie_checks(22, [("02", 1)], bars)[0]["difference"] == 0


@pytest.mark.parametrize(
    ("code", "dia", "dims", "expected"),
    [
        # BS 8666:2020 table 5, r from table 2 (2d up to 16 mm, 3.5d above), quoted to 5 mm.
        ("11", "12", {"A": "500", "B": "1000"}, "1475"),  # A + B - 0.5r - d = 1500 - 12 - 12 = 1476
        ("21", "20", {"A": "400", "B": "600", "C": "400"}, "1290"),  # 1400 - r - 2d = 1400 - 70 - 40
        ("51", "10", {"A": "320", "B": "320", "C": "100"}, "1380"),  # 1480 - 2.5r - 5d = 1480 - 50 - 50
    ],
)
def test_member_bars_follow_the_bs8666_cut_length(code: str, dia: str, dims: dict[str, str], expected: str) -> None:
    assert _bar("01", code, dia, 1, **dims).cut_length_mm == D(expected)


def test_a_zone_that_does_not_divide_evenly_is_flagged_and_never_wider_than_drawn() -> None:
    layout = tie_layout([(D("1850"), D("200"))])
    assert layout is not None
    (zone,) = layout["zones"]
    assert zone["even"] is False
    assert (zone["spaces"], zone["actual_spacing_mm"], layout["tie_count"]) == (10, D("185.0"), 11)


def test_no_zones_means_no_tie_count() -> None:
    assert tie_layout([]) is None


def test_inner_ties_used_twice_per_position_need_twice_the_count() -> None:
    (check,) = tie_checks(22, [("03", 2)], [SimpleNamespace(bar_mark="03", bars_per_member=40)])
    assert (check["expected"], check["difference"]) == (44, -4)


def test_a_tie_mark_without_a_bar_counts_as_none_scheduled() -> None:
    assert tie_checks(22, [("99", 1)], _c1())[0]["scheduled"] == 0


def test_cutting_list_joins_equal_pieces_and_puts_long_ones_first() -> None:
    bars = [
        _bar("01", "00", "20", 4, A="2000"),
        _bar("02", "00", "20", 8, A="3900"),
        _bar("03", "00", "20", 2, A="3900"),
    ]
    rows = cutting_list(bars)
    assert [(r["cut_length_mm"], r["pieces"], r["bar_marks"]) for r in rows] == [
        (D("3900"), 40, ["02", "03"]),
        (D("2000"), 16, ["01"]),
    ]
    assert sum(r["weight_kg"] for r in rows) == sum(b.weight_kg for b in bars)


async def _failed(**data) -> dict[str, str]:
    context = ValidationContext(data={"name": "C1", **data})
    results = [r for rule in RULES for r in await rule.validate(context)]
    return {r.rule_id: r.message for r in results if not r.passed}


@pytest.mark.asyncio
async def test_twenty_scheduled_ties_warn_that_two_are_missing() -> None:
    layout = tie_layout(ZONES)
    failed = await _failed(layout=layout, length_mm=D("3000"), tie_checks=tie_checks(22, [("02", 1)], _c1(20)))
    assert list(failed) == ["rebar_member.tie_count_matches_zones"]
    assert failed["rebar_member.tie_count_matches_zones"].endswith("the schedule has 20, 2 missing")


@pytest.mark.asyncio
async def test_short_uneven_zones_and_an_old_drawing_warn() -> None:
    failed = await _failed(
        layout=tie_layout([(D("1850"), D("200"))]),
        length_mm=D("3000"),
        drawing={"state": "changed", "number": "S-101", "revision": "A", "current_revision": "B"},
    )
    assert set(failed) == {
        "rebar_member.zones_divide_evenly",
        "rebar_member.zones_cover_height",
        "rebar_member.drawing_current",
    }
    assert await _failed(layout=None, length_mm=D("3000"), drawing={"state": "unlinked"}) == {}
