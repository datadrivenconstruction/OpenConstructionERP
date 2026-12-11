# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""XER import keeps the WBS tree and converts hours with the task's calendar."""

from __future__ import annotations

from app.modules.schedule.router import _parse_xer_tables
from app.modules.schedule.xer_plan import hours_per_day, hours_to_days, plan_rows

XER = "\n".join(
    [
        "ERMHDR\t8.4",
        "%T\tCALENDAR",
        "%F\tclndr_id\tday_hr_cnt",
        "%R\t1\t10",
        "%T\tPROJWBS",
        "%F\twbs_id\tproj_id\tproj_node_flag\tparent_wbs_id\twbs_short_name\twbs_name\tseq_num",
        "%R\t100\t1\tY\t\tTWR\tTower",
        "%R\t101\t1\tN\t100\tSTR\tStructure",
        "%R\t102\t1\tN\t101\tFND\tFoundations",
        "%R\t103\t1\tN\t100\tFIN\tFinishes",
        "%T\tTASK",
        "%F\ttask_id\ttask_code\twbs_id\ttask_name\tclndr_id\ttarget_drtn_hr_cnt",
        "%R\t1\tA10\t102\tExcavate\t1\t30",
        "%R\t2\tA20\t103\tPaint\t1\t4",
        "%R\t3\tA30\t999\tStray\t1\t8",
    ]
)


def test_wbs_tree_is_kept_as_parents_before_their_tasks() -> None:
    rows = plan_rows(_parse_xer_tables(XER))
    seq = [(r["kind"], r.get("code"), r["parent"]) for r in rows]
    assert seq[0] == ("wbs", "STR", None)
    assert ("wbs", "STR.FND", "101") in seq
    assert ("task", "STR.FND", "102") in seq
    assert ("wbs", "FIN", None) in seq
    assert seq[-1] == ("task", "", None)
    assert not any(r["kind"] == "wbs" and r["id"] == "100" for r in rows)


def test_hours_use_the_calendar_day_length() -> None:
    tables = _parse_xer_tables(XER)
    hpd = hours_per_day(tables, "1")
    assert hpd == 10
    assert hours_to_days(30, hpd) == 3
    assert hours_to_days(4, hpd, at_least_one=True) == 1
    assert hours_to_days(-6, hpd) == -1
