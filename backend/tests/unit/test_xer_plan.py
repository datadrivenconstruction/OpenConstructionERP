# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""XER import keeps the WBS tree and converts hours with the task's calendar."""

from __future__ import annotations

from app.modules.schedule.router import _parse_xer_tables
from app.modules.schedule.xer_plan import (
    hours_per_day,
    hours_to_days,
    plan_rows,
    select_project,
    task_assignments,
    task_notes,
)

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


TWO_PROJECTS = "\n".join(
    [
        "%T\tPROJECT",
        "%F\tproj_id\tproj_short_name\texport_flag\tplan_start_date",
        "%R\t7\tSITE-A\tN\t2026-03-02 08:00",
        "%R\t8\tSITE-B\tY\t2026-04-06 08:00",
        "%T\tTASK",
        "%F\ttask_id\tproj_id\ttask_code\ttask_name",
        "%R\t1\t7\tA1\tOther site",
        "%R\t2\t8\tB1\tPour",
        "%R\t3\t8\tB2\tCure",
        "%T\tTASKPRED",
        "%F\ttask_pred_id\ttask_id\tpred_task_id",
        "%R\t1\t3\t2",
        "%R\t2\t2\t1",
        "%T\tRSRC",
        "%F\trsrc_id\trsrc_name\trsrc_type",
        "%R\t40\tConcrete gang\tRT_Labor",
        "%R\t41\tPump\tRT_Equip",
        "%T\tTASKRSRC",
        "%F\ttaskrsrc_id\ttask_id\tproj_id\trsrc_id\ttarget_qty_per_hr\ttarget_qty\ttarget_cost",
        "%R\t1\t2\t8\t40\t2\t48\t1800",
        "%R\t2\t2\t8\t41\t1\t8\t950.5",
        "%R\t3\t3\t8\t99\t\t\t",
        "%T\tTASKMEMO",
        "%F\tmemo_id\ttask_id\tproj_id\ttask_memo",
        "%R\t1\t2\t8\t<html><body><p>Pour &amp; vibrate</p><br>night shift</body></html>",
    ]
)


def test_the_flagged_project_is_kept_and_the_others_are_named() -> None:
    picked = select_project(_parse_xer_tables(TWO_PROJECTS))
    assert picked["project"]["proj_short_name"] == "SITE-B"
    assert picked["skipped"] == ["SITE-A"]
    assert picked["cross_links"] == 1
    assert [t["task_id"] for t in picked["tables"]["TASK"]] == ["2", "3"]
    assert [(p["pred_task_id"], p["task_id"]) for p in picked["tables"]["TASKPRED"]] == [("2", "3")]


def test_assignments_and_notes_are_read_without_loss() -> None:
    tables = _parse_xer_tables(TWO_PROJECTS)
    rows = task_assignments(tables)
    assert [(a["name"], a["type"], a["units"], a["qty"], a["cost"]) for a in rows["2"]] == [
        ("Concrete gang", "labor", 2.0, 48.0, 1800.0),
        ("Pump", "equipment", 1.0, 8.0, 950.5),
    ]
    assert rows["3"][0]["name"] == "Resource 99" and rows["3"][0]["known"] is False
    assert task_notes(tables) == {"2": "Pour & vibrate\nnight shift"}


# P6 shape: Sunday/Saturday off, two shifts on weekdays, one holiday (2026-05-01 = 46143) and one worked exception.
CLNDR = (
    "(0||CalendarData()((0||DaysOfWeek()((0||1()())"
    + "".join(f"(0||{d}()((0||0(s|08:00|f|12:00)())(0||1(s|13:00|f|17:00)())))" for d in range(2, 7))
    + "(0||7()()))(0||VIEW(ShowTotal|Y)())(0||Exceptions()((0||0(d|46143)())"
    "(0||1(d|46144)((0||0(s|08:00|f|12:00)()))))))"
)


def test_clndr_data_gives_working_days_holidays_and_hours() -> None:
    from app.modules.schedule.xer_plan import build_clndr_data, parse_clndr_data

    parsed = parse_clndr_data(CLNDR)
    assert parsed == {"work_days": [0, 1, 2, 3, 4], "holidays": ["2026-05-01"], "hours_per_day": 8.0}
    again = parse_clndr_data(build_clndr_data([0, 1, 2, 3, 5], ["2026-12-25"], 10))
    assert again == {"work_days": [0, 1, 2, 3, 5], "holidays": ["2026-12-25"], "hours_per_day": 10.0}
    assert parse_clndr_data("") is None


def test_lag_hours_follow_the_projects_lag_calendar_rule() -> None:
    from app.modules.schedule.xer_plan import is_elapsed_lag, lag_hours_per_day, lag_rule

    assert lag_rule({}) == "rcal_Predecessor"
    assert lag_rule({"sched_calendar_on_relationship_lag": "rcal_Bogus"}) == "rcal_Predecessor"
    assert lag_rule({"sched_calendar_on_relationship_lag": "rcal_24Hour"}) == "rcal_24Hour"
    # 40 h of lag, predecessor on an 8 h day, successor on 10 h, project default 7.5 h.
    days = {
        rule: hours_to_days(40, lag_hours_per_day(rule, 8.0, 10.0, 7.5))
        for rule in ("rcal_Predecessor", "rcal_Successor", "rcal_ProjDefault", "rcal_24Hour")
    }
    assert days == {"rcal_Predecessor": 5, "rcal_Successor": 4, "rcal_ProjDefault": 5, "rcal_24Hour": 2}
    assert is_elapsed_lag({"lag_format": "elapsed"}) and not is_elapsed_lag({}) and not is_elapsed_lag(None)
