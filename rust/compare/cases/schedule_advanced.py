"""Lean planning: the generated chain, a second programme, a foreign one and calendars."""

import json
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from generated.schedule_advanced import CASES as WRITTEN
from generated.schedule_advanced import ROWS
from kit import Case, Reader, World, put

PREFIX = "oe_schedule_advanced_"
TABLES = [
    PREFIX + name
    for name in (
        "takt_activity",
        "takt_location",
        "takt_schedule",
        "baseline",
        "rnc",
        "commitment",
        "weekly_plan",
        "constraint",
        "look_ahead",
        "phase_plan",
        "calendar",
        "master_schedule",
    )
] + [
    "oe_schedule_activity",
    "oe_schedule_schedule",
    "oe_schedule_advanced_weekly_commitment",
    "oe_schedule_advanced_delay_window",
    "oe_schedule_advanced_fragnet",
    "oe_schedule_advanced_delay_event",
    "oe_schedule_advanced_delay_analysis",
    "oe_rfi_rfi",
    "oe_submittals_submittal",
    "oe_procurement_goods_receipt",
    "oe_procurement_po",
]
API = "/api/v1/schedule-advanced"
ID = "1ea00000-0000-4000-8000-0000000000{:02d}"
MASTER, PHASE, AHEAD, HELD, WEEK, PROMISE, REASON = (ID.format(i) for i in range(1, 8))
LOOSE, CALENDAR, FOREIGN_CALENDAR = (ID.format(i) for i in range(8, 11))
NOW_AHEAD, LONG_WEEK = ID.format(12), ID.format(13)
BOARD, BOARD_AHEAD, BOARD_WEEK = ID.format(14), ID.format(15), ID.format(16)
KEPT, TAKT, FOREIGN_KEPT, FOREIGN_TAKT = (ID.format(i) for i in range(30, 34))
UNKNOWN = ID.format(99)
TODAY = datetime.now(UTC).date()
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
LARGE = [f"{API}/commitments/?week_plan_id={LONG_WEEK}"]
CURRENT = f"{API}/look-aheads/current?master_schedule_id={MASTER}"
DASHBOARD = f"{API}/dashboard/project/{{shared}}"
PERIOD = "period_start=2020-01-01&period_end=2031-12-31"


#: The programme of the generated chain, which ann may open.
OWN = ROWS[PREFIX + "master_schedule"][0]["id"]
QUERY = {
    f"{API}/look-aheads/current": f"?master_schedule_id={OWN}",
    f"{API}/rncs/pareto": f"&{PERIOD}",
    API + "/dashboard/project/{project_id}/rnc-pareto": f"?{PERIOD}",
}
BASE = {
    API + "/calendars/{cid}": f"{API}/calendars/{CALENDAR}",
    API + "/master-schedules/{master_id}/constraints-log": f"{API}/master-schedules/{BOARD}/constraints-log",
    API + "/master-schedules/{master_id}/ppc-history": f"{API}/master-schedules/{BOARD}/ppc-history",
    API + "/look-aheads/{la_id}/board": f"{API}/look-aheads/{BOARD_AHEAD}/board",
    API + "/baselines/": f"{API}/baselines/?master_schedule_id={BOARD}",
    API + "/baselines/{bid}": f"{API}/baselines/{KEPT}",
    API + "/masters/{master_id}/takt-schedules": f"{API}/masters/{BOARD}/takt-schedules",
    API + "/takt-schedules/{takt_id}": f"{API}/takt-schedules/{TAKT}",
    API + "/takt-schedules/{takt_id}/activities": f"{API}/takt-schedules/{TAKT}/activities",
}


PLAIN: dict[str, dict[str, Any]] = {
    "takt_schedule": {
        "description": "",
        "target_cycle_days": 7,
        "takt_rhythm_tolerance_days": 1,
        "location_sequence_count": 0,
        "status": "draft",
    },
    "baseline": {"snapshot": "[]", "notes": "", "status": "active"},
}


async def board_rows(world: World, like: Any) -> None:
    """A programme with a schedule under it, so that the board, the log and the charts have work."""
    project = world.projects["shared"]
    ann = world.people["ann"]

    def moment(minutes: int) -> datetime:
        return START + timedelta(minutes=minutes)

    def near(days: int) -> date:
        return TODAY + timedelta(days=days)

    await like("master_schedule", id=BOARD, project_id=project, name="Ausbau", status="active", created_at=moment(2))
    await like(
        "look_ahead", id=BOARD_AHEAD, master_schedule_id=BOARD, period_start=date(2026, 3, 4),
        period_end=date(2026, 3, 29),
    )  # fmt: skip

    programme = ID.format(41)
    await world.add(
        "oe_schedule_schedule", id=programme, project_id=project, name="board", schedule_type="master",
        description="", status="active", metadata="{}",
    )  # fmt: skip
    tasks = [ID.format(50 + i) for i in range(9)]
    spans = [
        ("Estrich", "2026-03-09", "2026-03-20", "33.30", None),
        ("Anstrich", "2026-03-09", "2026-03-13", "", None),
        ("Zargen", "2026-02-02", "2026-03-04", "0", None),
        ("parent", "2026-03-02", "2026-03-27", "0", None),
        ("child", "2026-03-23T00:00:00", "2026-04-10", "100", 3),
        ("before", "2026-01-05", "2026-03-03", "0", None),
        ("after", "2026-03-30", "2026-04-03", "0", None),
        ("undated", "", "2026-03-13", "0", None),
        ("Électricité", "2026-03-09", "2026-03-13", "7", None),
    ]
    for at, (name, start, end, progress, under) in enumerate(spans):
        await world.add(
            "oe_schedule_activity", id=tasks[at], schedule_id=programme, name=name, description="",
            wbs_code=f"{at}", start_date=start, end_date=end, duration_days=5, progress_pct=progress,
            status="not_started", activity_type="task", color="#000000", sort_order=at,
            parent_id=None if under is None else tasks[under],
        )  # fmt: skip

    rfi, submittal, order, receipt = (ID.format(i) for i in range(60, 64))
    # Dated long ago: the run shares its database, and other modules check which row comes newest.
    old = datetime(2001, 1, 1, tzinfo=UTC)
    await world.add(
        "oe_rfi_rfi", id=rfi, created_at=old, project_id=project, rfi_number="RFI-SA-7", subject="s", question="?", raised_by=ann,
        status="open", cost_impact=False, schedule_impact=False,
    )  # fmt: skip
    await world.add(
        "oe_submittals_submittal", id=submittal, created_at=old, project_id=project, submittal_number="SA-1", title="Fenster «A»",
        submittal_type="shop_drawing", status="approved", current_revision=1,
    )  # fmt: skip
    await world.add(
        "oe_procurement_po", id=order, created_at=old, project_id=project, po_number="PO-SA-12", po_type="standard",
        currency_code="EUR", amount_subtotal="0", tax_amount="0", amount_total="0", status="issued", metadata="{}",
    )  # fmt: skip
    # In a project whose receipts nobody lists: the cases of procurement count those of the shared one.
    elsewhere = ID.format(64)
    await world.add(
        "oe_procurement_po", id=elsewhere, created_at=old, project_id=world.projects["foreign"], po_number="PO-SA-13",
        po_type="standard", currency_code="EUR", amount_subtotal="0", tax_amount="0", amount_total="0", status="issued",
        metadata="{}",
    )  # fmt: skip
    await world.add(
        "oe_procurement_goods_receipt", id=receipt, created_at=old, po_id=elsewhere, receipt_date="2026-03-01", status="confirmed",
        metadata="{}",
    )  # fmt: skip

    links = [
        ("open", "rfi", rfi, 0, date(2026, 3, 1), BOARD_AHEAD),
        ("cleared", "submittal", submittal, 0, date(2026, 2, 1), BOARD_AHEAD),
        ("escalated", "purchase_order", order, 1, None, BOARD_AHEAD),
        ("in_progress", "goods_receipt", receipt, 1, date(2026, 3, 1), None),
        ("open", "rfi", UNKNOWN, 2, date(2026, 1, 1), None),
        ("open", None, None, 3, None, BOARD_AHEAD),
        ("cleared", None, None, 8, None, BOARD_AHEAD),
        ("open", None, None, 40, date(2026, 5, 1), BOARD_AHEAD),
    ]
    for at, (status, kind, target, task, due, window) in enumerate(links):
        await like(
            "constraint", id=ID.format(70 + at), look_ahead_id=window, task_ref=ID.format(50 + task), status=status,
            constraint_type=("material", "info", "permit")[at % 3], linked_type=kind, linked_id=target,
            target_clear_date=due, description=f"held {at}", created_at=moment(at),
        )  # fmt: skip

    # Weeks around today for the dashboard, with every kind of promise and reason.
    weeks = [
        (BOARD_WEEK, -3, "open", None),
        (ID.format(17), -10, "closed", None),
        (ID.format(18), -17, "closed", Decimal("66.67")),
        (ID.format(19), -24, "closed", Decimal("0")),
        (ID.format(23), -31, "closed", None),
        (ID.format(24), -200, "closed", Decimal("50")),
    ]
    for key, start, status, share in weeks:
        await like(
            "weekly_plan", id=key, master_schedule_id=BOARD, week_start_date=near(start),
            week_end_date=near(start + 6), status=status, ppc_percent=share,
        )  # fmt: skip
    promised = ["completed", "completed", "missed", "planned", "committed", "at_risk", "in_progress"]
    reasons = ["manpower", "material", "material", "weather", "unheard of", "other", "changes", "info"]
    number = 0
    for week, (key, *_) in enumerate(weeks[:4]):
        for at, status in enumerate(promised[: 7 - week]):
            number += 1
            promise = f"1ea1{number:04d}-0000-4000-8000-000000000000"
            await like(
                "commitment", id=promise, week_plan_id=key, status=status, task_ref=tasks[at % 3],
                created_at=moment(number),
            )  # fmt: skip
            if status == "missed" or at == 4:
                await like(
                    "rnc", id=f"1ea2{number:04d}-0000-4000-8000-000000000000", commitment_id=promise,
                    category=reasons[number % len(reasons)],
                )  # fmt: skip

    snapshots = [
        json.dumps([{"task_ref": tasks[0], "planned_start": "2026-03-09", "days": 5}, {"z": None, "a": [1]}]),
        json.dumps({"tasks": [], "note": "Stand «März»"}),
        "{}",
    ]
    for at, snapshot in enumerate(snapshots):
        await world.add(
            PREFIX + "baseline", id=KEPT if at == 0 else ID.format(80 + at), master_schedule_id=BOARD,
            name=f"kept {at}", captured_at=moment(at) if at else None, snapshot=snapshot, notes="",
            status="superseded" if at == 2 else "active", created_at=moment(at),
        )  # fmt: skip

    for at, key in enumerate((TAKT, ID.format(83))):
        await world.add(
            PREFIX + "takt_schedule", id=key, master_schedule_id=BOARD, name=f"takt {at}",
            created_at=moment(at), **PLAIN["takt_schedule"],
        )  # fmt: skip
    for at, area in enumerate((Decimal("120.50"), None, Decimal("0"))):
        await world.add(
            PREFIX + "takt_location", takt_schedule_id=TAKT, sequence_order=3 - at, name=f"level {at}",
            description="", work_area_sqm=area,
        )  # fmt: skip
    for at, skills in enumerate(('["dry wall", "électricien"]', "[]")):
        await world.add(
            PREFIX + "takt_activity", takt_schedule_id=TAKT, name=f"trade {at}", activity_code="",
            sequence_order=2 - at, planned_cycle_duration_days=5, crew_size=4, crew_skill_codes=skills,
            buffer_days_before=at, status="planned",
            actual_cycle_duration_days=Decimal("4.5") if at else None,
        )  # fmt: skip


ANALYSIS, BARE, FOREIGN_ANALYSIS, EVENT, SECOND_EVENT = (ID.format(i) for i in range(70, 75))
PLAN, FOREIGN_PLAN = ID.format(75), ID.format(76)
#: The planned schedule stands in the project of ann alone.
READERS = {API + "/{schedule_id}/ppc": Reader(("ann",), refused=404, by="rust")}


async def delay(world: World) -> None:
    """Two analyses of a shared project, one of a foreign one, and two schedules with weekly plans."""
    moment = lambda minutes: START + timedelta(minutes=minutes, microseconds=4500)  # noqa: E731
    analysis, event = PREFIX + "delay_analysis", PREFIX + "delay_event"
    for key, project, name, minutes in (
        (ANALYSIS, "shared", "Bauzeit – Fenster", 2),
        (BARE, "shared", "leer", 1),
        (FOREIGN_ANALYSIS, "foreign", "foreign", 0),
    ):
        await world.add(
            analysis,
            id=key,
            project_id=world.projects[project],
            name=name,
            method="windows",
            result_json=json.dumps({"z": 1.5, "a": [None, "Ü"]}) if key == ANALYSIS else "{}",
            total_entitlement_days=12 if key == ANALYSIS else 0,
            issued_at="2026-05-06T07:08:09+00:00" if key == ANALYSIS else None,
            created_at=moment(minutes),
        )
    for key, code, minutes in ((SECOND_EVENT, "E2", 6), (EVENT, "E1", 5)):
        await world.add(
            event,
            id=key,
            analysis_id=ANALYSIS,
            code=code,
            title=f"Regen {code}",
            is_concurrent=code == "E1",
            source_ref_type="rfi" if code == "E1" else None,
            source_ref_id=UNKNOWN if code == "E1" else None,
            start_workday=3 if code == "E1" else None,
            created_at=moment(minutes),
        )
    for days, minutes in ((2, 9), (5, 8)):
        await world.add(
            PREFIX + "fragnet",
            delay_event_id=EVENT,
            added_duration_days=days,
            fragnet_activities=json.dumps([{"name": "Trocknung", "days": days}]),
            rewires="[]",
            created_at=moment(minutes),
        )
    for order in (2, 1):
        await world.add(
            PREFIX + "delay_window",
            analysis_id=ANALYSIS,
            sequence_order=order,
            window_start=f"2026-0{order}-01",
            net_entitlement_days=order,
            narrative="Fenster",
        )
    for schedule, project in ((PLAN, "mine"), (FOREIGN_PLAN, "foreign")):
        await world.add(
            "oe_schedule_schedule",
            id=schedule,
            project_id=world.projects[project],
            name="plan",
            schedule_type="master",
            description="",
            status="active",
            metadata="{}",
        )
        for planned, actual, ratio in (("1", "0.5", "0.5"), ("0.3333", "0.3333", "1"), ("0", "0", "0")):
            await world.add(
                PREFIX + "weekly_commitment",
                schedule_id=schedule,
                activity_id=UNKNOWN,
                week_start=date(2026, 5, 4),
                planned_complete_pct=Decimal(planned),
                actual_complete_pct=Decimal(actual),
                ppc=Decimal(ratio),
            )


async def seed(world: World) -> None:
    await put(world, ROWS)
    await delay(world)

    async def like(table: str, **values: Any) -> None:
        """A row like the first generated one of its table."""
        first = ROWS[PREFIX + table][0]
        await put(world, {PREFIX + table: [{**first, **values}]})

    def moment(minutes: int) -> datetime:
        return START + timedelta(minutes=minutes)

    # One chain of each kind in a project ann may not open.
    foreign = world.projects["foreign"]
    await like("master_schedule", id=MASTER, project_id=foreign, name="foreign", created_at=moment(1))
    await like("phase_plan", id=PHASE, master_schedule_id=MASTER)
    await like(
        "look_ahead", id=AHEAD, master_schedule_id=MASTER, period_start=date(2020, 1, 6), period_end=date(2020, 1, 27)
    )
    await like("constraint", id=HELD, look_ahead_id=AHEAD)
    await like("weekly_plan", id=WEEK, master_schedule_id=MASTER, week_start_date=date(2020, 1, 6))
    await like("commitment", id=PROMISE, week_plan_id=WEEK)
    await like("rnc", id=REASON, commitment_id=PROMISE)
    await like("constraint", id=LOOSE, look_ahead_id=None)

    # Windows around today: the newest generation wins, one that never was generated comes last.
    for at, (before, after, generated) in enumerate(((7, 14, moment(1)), (0, 21, moment(2)), (3, 3, None))):
        await like(
            "look_ahead",
            id=NOW_AHEAD if at == 1 else ID.format(20 + at),
            master_schedule_id=MASTER,
            period_start=TODAY - timedelta(days=before),
            period_end=TODAY + timedelta(days=after),
            generated_at=generated,
        )

    # A week with many promises, to measure.
    await like("weekly_plan", id=LONG_WEEK, master_schedule_id=OWN, week_start_date=date(2031, 1, 6))
    for i in range(min(world.scale, 300)):
        await like(
            "commitment",
            id=f"1ea0{i:04d}-0000-4000-8000-000000000000",
            week_plan_id=LONG_WEEK,
            created_at=moment(i),
            actual_qty=Decimal("0") if i % 2 else None,
        )

    await board_rows(world, like)
    await like("master_schedule", id=ID.format(40), project_id=world.projects["shared"], name="bare", status="x")
    for table, key in (("takt_schedule", FOREIGN_TAKT), ("baseline", FOREIGN_KEPT)):
        await world.add(PREFIX + table, id=key, master_schedule_id=MASTER, name="foreign", **PLAIN[table])

    async def calendar(key: str | None, project: str, name: str, **values: Any) -> None:
        row = {
            "project_id": world.projects[project],
            "name": name,
            "work_days": "[0, 1, 2, 3, 4]",
            "work_hours_per_day": Decimal("8"),
            "holidays": "[]",
            "special_shifts": "{}",
            "is_default": False,
            **({"id": key} if key else {}),
            **values,
        }
        await world.add(PREFIX + "calendar", **row)

    await calendar(CALENDAR, "shared", "Baustelle", is_default=True, work_hours_per_day=Decimal("7.50"))
    await calendar(None, "shared", "zweite Schicht", holidays=json.dumps(["2026-12-25", "2027-01-01"]))
    await calendar(None, "shared", "Ärzte", special_shifts=json.dumps({"sat": {"hours": 4.5}, "n": [1]}))
    await calendar(FOREIGN_CALENDAR, "foreign", "foreign")


EMPTY = [
    Case("no programmes", f"{API}/master-schedules/?project_id={{shared}}", check=lambda body: body == []),
    Case("no calendars", f"{API}/calendars/?project_id={{shared}}", check=lambda body: body == []),
    Case("a dashboard of nothing", DASHBOARD, check=lambda body: body["ppc_trend"] == []),
    Case("no trend", f"{DASHBOARD}/ppc-trend", check=lambda body: body == []),
    Case("no reasons", f"{DASHBOARD}/rnc-pareto?{PERIOD}", check=lambda body: body["total"] == 0),
    Case("no counts", f"{API}/rncs/pareto?project_id={{shared}}&{PERIOD}", check=lambda body: body["total"] == 0),
]

#: Each route by its parent or its own id, in the foreign chain.
BY_ID = {
    "master-schedules/{}": MASTER,
    "phase-plans/{}": PHASE,
    "look-aheads/{}": AHEAD,
    "constraints/{}": HELD,
    "weekly-work-plans/{}": WEEK,
    "commitments/{}": PROMISE,
    "rncs/{}": REASON,
    "calendars/{}": FOREIGN_CALENDAR,
    "phase-plans/?master_schedule_id={}": MASTER,
    "look-aheads/?master_schedule_id={}": MASTER,
    "weekly-work-plans/?master_schedule_id={}": MASTER,
    "look-aheads/current?master_schedule_id={}": MASTER,
    "constraints/?look_ahead_id={}": AHEAD,
    "commitments/?week_plan_id={}": WEEK,
    "rncs/?commitment_id={}": PROMISE,
    "master-schedules/{}/constraints-log": MASTER,
    "master-schedules/{}/ppc-history": MASTER,
    "look-aheads/{}/board": AHEAD,
    "baselines/?master_schedule_id={}": MASTER,
    "baselines/{}": FOREIGN_KEPT,
    "masters/{}/takt-schedules": MASTER,
    "takt-schedules/{}": FOREIGN_TAKT,
    "takt-schedules/{}/activities": FOREIGN_TAKT,
}


def as_answered(case: Case) -> Case:
    """A generated case, corrected for the parent these routes look up before they answer."""
    if case.name.endswith("of nothing") or case.name == "get_constraint: row 1":
        return replace(case, expect=404, by="python")
    if case.name == "get_master_schedule: a row of a foreign project":
        return replace(case, by="rust")
    return case


CASES = [
    *map(as_answered, WRITTEN),
    *(
        Case(f"{who}: {path}", f"{API}/{path.format(key)}", who=who, expect=expect)
        for path, key in BY_ID.items()
        for who, expect in (("admin", 200), ("clerk", 200), ("ann", 404), ("stranger", 404))
    ),
    *(Case(f"unknown: {path}", f"{API}/{path.format(UNKNOWN)}", expect=404, by="python") for path in BY_ID),
    Case("a constraint of no look-ahead", f"{API}/constraints/{LOOSE}", who="admin", expect=404, by="python"),
    Case("calendar", f"{API}/calendars/{CALENDAR}", check=lambda body: body["work_hours_per_day"] == "7.50"),
    Case("calendars, the default first", f"{API}/calendars/?project_id={{shared}}", check=lambda b: b[0]["is_default"]),
    Case("the window of today", CURRENT, who="admin", check=lambda body: body["id"] == NOW_AHEAD),
    Case("the window of a day", CURRENT + "&today=2020-01-06", who="admin"),
    Case("no window", CURRENT + "&today=1999-01-01", who="admin", check=lambda body: body is None),
    Case("day that is none", CURRENT + "&today=2026-02-30", who="admin", expect=422, by="python"),
    Case("programmes, a page", f"{API}/master-schedules/?project_id={{shared}}&limit=3&offset=2"),
    Case("programmes, too many", f"{API}/master-schedules/?project_id={{shared}}&limit=201", expect=422, by="python"),
    Case("programmes, empty status", f"{API}/master-schedules/?project_id={{shared}}&status="),
    Case("many promises", LARGE[0], check=lambda body: len(body) >= 100),
    Case("board", f"{API}/look-aheads/{BOARD_AHEAD}/board", check=lambda b: b["blocked_count"] > 1),
    Case(
        "constraints log",
        f"{API}/master-schedules/{BOARD}/constraints-log",
        check=lambda body: body["total"] > 6 and body["items"][0]["status"] != "cleared",
    ),
    Case("constraints log, a page", f"{API}/master-schedules/{BOARD}/constraints-log?offset=2&limit=3"),
    Case("constraints log, past the end", f"{API}/master-schedules/{BOARD}/constraints-log?offset=99"),
    Case(
        "constraints log, no limit", f"{API}/master-schedules/{BOARD}/constraints-log?limit=0", expect=422, by="python"
    ),
    Case("constraints log of nothing", f"{API}/master-schedules/{ID.format(40)}/constraints-log"),
    Case("history", f"{API}/master-schedules/{BOARD}/ppc-history", check=lambda body: len(body["weeks"]) == 6),
    Case("history of nothing", f"{API}/master-schedules/{ID.format(40)}/ppc-history"),
    Case("dashboard", DASHBOARD, check=lambda body: body["current_week_commitments"] > 0),
    Case("dashboard, someone else's", f"{API}/dashboard/project/{{foreign}}", expect=404),
    Case("trend", f"{DASHBOARD}/ppc-trend", check=lambda body: len(body) == 5),
    Case("trend, two weeks", f"{DASHBOARD}/ppc-trend?weeks=2", check=lambda body: len(body) == 2),
    Case("trend, too many", f"{DASHBOARD}/ppc-trend?weeks=105", expect=422, by="python"),
    Case("trend, someone else's", f"{API}/dashboard/project/{{foreign}}/ppc-trend", expect=404),
    Case("chart", f"{DASHBOARD}/rnc-pareto?{PERIOD}", check=lambda body: body["total"] > 3),
    Case("chart of no weeks", f"{DASHBOARD}/rnc-pareto?period_start=1999-01-01&period_end=1999-02-01"),
    Case("chart without days", f"{DASHBOARD}/rnc-pareto", expect=422, by="python"),
    Case("chart, someone else's", f"{API}/dashboard/project/{{foreign}}/rnc-pareto?{PERIOD}", expect=404),
    Case("counts", f"{API}/rncs/pareto?project_id={{shared}}&{PERIOD}", check=lambda body: body["total"] > 3),
    Case(
        "counts without an end",
        f"{API}/rncs/pareto?project_id={{shared}}&period_start=2026-01-01",
        expect=422,
        by="python",
    ),
    Case("counts, someone else's", f"{API}/rncs/pareto?project_id={{foreign}}&{PERIOD}", expect=404),
    Case("baselines", f"{API}/baselines/?master_schedule_id={BOARD}", check=lambda body: len(body) == 3),
    Case("a baseline", f"{API}/baselines/{KEPT}"),
    Case("takt schedules", f"{API}/masters/{BOARD}/takt-schedules", check=lambda body: len(body) == 2),
    Case("a takt schedule", f"{API}/takt-schedules/{TAKT}", check=lambda body: len(body["locations"]) == 3),
    Case("trades", f"{API}/takt-schedules/{TAKT}/activities", check=lambda body: len(body) == 2),
    Case("delay analyses", f"{API}/delay-analyses?project_id={{shared}}", check=lambda body: len(body) == 2),
    Case("delay analyses, none", f"{API}/delay-analyses?project_id={{own}}", who="lead", check=lambda b: b == []),
    Case("delay analyses, someone else's", f"{API}/delay-analyses?project_id={{foreign}}", expect=404),
    Case("delay analyses, an outsider", f"{API}/delay-analyses?project_id={{shared}}", who="stranger", expect=404),
    Case("delay analyses, no permission", f"{API}/delay-analyses?project_id={{shared}}", who="nobody", expect=403),
    Case("delay analyses, no sign-in", f"{API}/delay-analyses?project_id={{shared}}", who=None, expect=401),
    Case("delay analyses, no project", f"{API}/delay-analyses", expect=422, by="python"),
    Case("a delay analysis", f"{API}/delay-analyses/{ANALYSIS}", check=lambda body: len(body["events"]) == 2),
    Case("a bare delay analysis", f"{API}/delay-analyses/{BARE}", check=lambda body: body["windows"] == []),
    Case("a delay analysis, someone else's", f"{API}/delay-analyses/{FOREIGN_ANALYSIS}", expect=404),
    Case("a delay analysis, an outsider", f"{API}/delay-analyses/{ANALYSIS}", who="stranger", expect=404),
    Case("a delay analysis, no permission", f"{API}/delay-analyses/{ANALYSIS}", who="nobody", expect=403),
    Case("a delay analysis, unknown", f"{API}/delay-analyses/{UNKNOWN}", expect=404, by="python"),
    Case("a week of plans", f"{API}/{PLAN}/ppc?week=2026-05-04", check=lambda body: body["num_commitments"] == 3),
    Case("a week without plans", f"{API}/{PLAN}/ppc?week=2026-05-11", check=lambda body: body["ppc"] == "0"),
    Case("a week, someone else's", f"{API}/{FOREIGN_PLAN}/ppc?week=2026-05-04", expect=404),
    Case("a week, no permission", f"{API}/{PLAN}/ppc?week=2026-05-04", who="nobody", expect=403),
    Case("a week, unknown schedule", f"{API}/{UNKNOWN}/ppc?week=2026-05-04", expect=404, by="python"),
    Case("a week, no day", f"{API}/{PLAN}/ppc", expect=422, by="python"),
    Case("a week, a day that is none", f"{API}/{PLAN}/ppc?week=2026-13-01", expect=422, by="python"),
]
