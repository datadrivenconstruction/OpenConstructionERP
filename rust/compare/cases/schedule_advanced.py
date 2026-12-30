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
    await writes_rows(world, like)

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


# ── Writes ─────────────────────────────────────────────────────────────────

W = "1ea0f000-0000-4000-8000-0000000000{:02d}"
W_MASTER, W_PLANNING, W_PULLED, W_ACTIVE, W_DONE, W_AHEAD, W_HELD, W_WEEK = (W.format(i) for i in range(1, 9))
W_PROMISE, W_REASON, W_CALENDAR, W_TAKT, W_TAKT2, W_TRADE, W_TRADE2, FOREIGN_TRADE = (W.format(i) for i in range(9, 17))
OLD_MASTER, OLD_PHASE = W.format(20), W.format(21)

MASTERS, PHASES, AHEADS = f"{API}/master-schedules/", f"{API}/phase-plans/", f"{API}/look-aheads/"
HOLDS, WEEKS, PROMISES = f"{API}/constraints/", f"{API}/weekly-work-plans/", f"{API}/commitments/"
REASONS, CALENDARS, TAKTS = f"{API}/rncs/", f"{API}/calendars/", f"{API}/takt-schedules/"
DAYS = {"planned_start": "2026-03-02", "planned_finish": "2026-03-27"}


async def writes_rows(world: World, like: Any) -> None:
    """One chain in the shared project that the writes change. Dated long ago, away from the charts."""
    old = datetime(2019, 1, 7, tzinfo=UTC)
    shared = world.projects["shared"]
    await like("master_schedule", id=W_MASTER, project_id=shared, name="writes", status="active", created_at=old)
    states = {W_PLANNING: "in_planning", W_PULLED: "pulled", W_ACTIVE: "active", W_DONE: "completed"}
    for key, state in states.items():
        await like("phase_plan", id=key, master_schedule_id=W_MASTER, pulled_status=state)
    await like(
        "look_ahead", id=W_AHEAD, master_schedule_id=W_MASTER, period_start=date(2019, 1, 7),
        period_end=date(2019, 2, 3),
    )  # fmt: skip
    await like("constraint", id=W_HELD, look_ahead_id=W_AHEAD, linked_type=None, linked_id=None)
    await like(
        "weekly_plan", id=W_WEEK, master_schedule_id=W_MASTER, week_start_date=date(2019, 1, 7),
        week_end_date=date(2019, 1, 13), status="draft",
    )  # fmt: skip
    await like("commitment", id=W_PROMISE, week_plan_id=W_WEEK)
    await like("rnc", id=W_REASON, commitment_id=W_PROMISE)
    for key in (W_TAKT, W_TAKT2):
        await world.add(
            PREFIX + "takt_schedule", id=key, master_schedule_id=W_MASTER, name="writes", created_at=old,
            **PLAIN["takt_schedule"],
        )  # fmt: skip
    await world.add(
        PREFIX + "takt_location", takt_schedule_id=W_TAKT, sequence_order=1, name="ground", description="",
        work_area_sqm=None,
    )  # fmt: skip
    for key, takt in ((W_TRADE, W_TAKT), (W_TRADE2, W_TAKT2), (FOREIGN_TRADE, FOREIGN_TAKT)):
        await world.add(
            PREFIX + "takt_activity", id=key, takt_schedule_id=takt, name="trade", activity_code="",
            sequence_order=1, planned_cycle_duration_days=5, crew_size=4, crew_skill_codes="[]",
            buffer_days_before=0, status="planned",
        )  # fmt: skip
    await world.add(
        PREFIX + "calendar", id=W_CALENDAR, project_id=shared, name="zz writes", work_days="[0, 1]",
        work_hours_per_day=Decimal("8"), holidays="[]", special_shifts="{}", is_default=False,
    )  # fmt: skip
    archived = world.projects["archived"]
    await like("master_schedule", id=OLD_MASTER, project_id=archived, name="archived", created_at=old)
    await like("phase_plan", id=OLD_PHASE, master_schedule_id=OLD_MASTER, pulled_status="pulled")


GOOD: dict[str, dict[str, Any]] = {
    "master_schedule": {"project_id": "{project_id}", "name": "Rohbau"},
    "phase_plan": {"master_schedule_id": W_MASTER, "name": "Ausbau"},
    "look_ahead": {"master_schedule_id": W_MASTER, "period_start": "2026-03-02", "period_end": "2026-04-12"},
    "constraint": {"look_ahead_id": W_AHEAD, "task_ref": W.format(40), "constraint_type": "material"},
    "weekly_plan": {"master_schedule_id": W_MASTER, "week_start_date": "2026-03-02", "week_end_date": "2026-03-08"},
    "commitment": {"week_plan_id": W_WEEK, "task_ref": W.format(40)},
    "rnc": {"commitment_id": W_PROMISE, "category": "weather"},
    "calendar": {"project_id": "{project_id}", "name": "Winter"},
}
PATHS = {
    "master_schedule": MASTERS,
    "phase_plan": PHASES,
    "look_ahead": AHEADS,
    "constraint": HOLDS,
    "weekly_plan": WEEKS,
    "commitment": PROMISES,
    "rnc": REASONS,
    "calendar": CALENDARS,
}
BODY = {"POST " + PATHS[table]: body for table, body in GOOD.items()}
BODY["PATCH " + MASTERS + "{master_id}"] = {"notes": "seen"}
BASE |= {
    "PATCH " + MASTERS + "{master_id}": MASTERS + W_MASTER,
    "DELETE " + MASTERS + "{master_id}": MASTERS + W_MASTER,
    "DELETE " + PHASES + "{phase_id}": PHASES + W_PLANNING,
    PHASES + "{phase_id}/start": PHASES + W_PULLED + "/start",
    "DELETE " + AHEADS + "{la_id}": AHEADS + W_AHEAD,
    "DELETE " + HOLDS + "{cid}": HOLDS + W_HELD,
    "DELETE " + WEEKS + "{wp_id}": WEEKS + W_WEEK,
    "DELETE " + PROMISES + "{cid}": PROMISES + W_PROMISE,
    "DELETE " + REASONS + "{rid}": REASONS + W_REASON,
    "DELETE " + CALENDARS + "{cid}": CALENDARS + W_CALENDAR,
    "DELETE " + TAKTS + "{takt_id}": TAKTS + W_TAKT,
    TAKTS + "{takt_id}/activities/{activity_id}": f"{TAKTS}{W_TAKT}/activities/{W_TRADE}",
}


def new(name: str, table: str, expect: int = 201, leaves: dict[str, int] | None = None, **how: Any) -> Case:
    """A create with the good body, changed by `with_` and without the fields in `without`."""
    body = {**GOOD[table], **how.pop("with_", {})}
    body = {key: value for key, value in body.items() if key not in how.pop("without", ())}
    if body.get("project_id") == "{project_id}":
        body["project_id"] = "{shared}"
    if leaves is None:
        leaves = {f"INSERT {PREFIX}{table}": 1} if expect == 201 else {}
    return Case(name, PATHS[table], method="POST", body=body, expect=expect, leaves=leaves, **how)


def bad(what: str, table: str, /, **changes: Any) -> Case:
    return new(what, table, 422, by="python", with_=changes)


def forwarded(what: str, table: str, /, **changes: Any) -> Case:
    """A body Python accepts and this server does not dare to read."""
    return new(what, table, by="python", with_=changes)


def patch(name: str, body: Any, expect: int = 200, changes: int = 1, key: str = W_MASTER, **how: Any) -> Case:
    leaves = {f"UPDATE {PREFIX}master_schedule": changes} if changes else {}
    how.setdefault("leaves", leaves)
    return Case(name, MASTERS + key, method="PATCH", body=body, expect=expect, **how)


def start(name: str, key: str, expect: int = 200, **how: Any) -> Case:
    how.setdefault("leaves", {f"UPDATE {PREFIX}phase_plan": 1} if expect == 200 else {})
    return Case(name, f"{PHASES}{key}/start", method="POST", expect=expect, **how)


def gone(tables: dict[str, int], kept: int = 0) -> dict[str, int]:
    found = {f"DELETE {PREFIX}{table}": count for table, count in tables.items()}
    return found | ({f"UPDATE {PREFIX}constraint": kept} if kept else {})


def removals(what: str, path: str, own: str, foreign: str, leaves: dict[str, int]) -> list[Case]:
    """The same questions for every removal. `path` has a place for the id."""

    def case(name: str, key: str, expect: int, who: str = "manager", **how: Any) -> Case:
        how.setdefault("leaves", leaves if expect == 204 else {})
        return Case(f"{what}: {name}", path.format(key), method="DELETE", who=who, expect=expect, **how)

    return [
        case("removed", own, 204),
        case("unknown", UNKNOWN, 404),
        case("unknown, German", UNKNOWN, 404, headers={"Accept-Language": "de"}),
        case("of a foreign project", foreign, 404),
        case("of a foreign project, by a stranger", foreign, 404, who="stranger"),
        case("by an editor", own, 403, who="ann"),
        case("no id", "first", 422, by="python"),
        case("twice", own, 204, again=404),
        case("at once", own, 0, together=4, statuses=(204, 404), leaves=leaves),
    ]


def under(what: str, table: str, parent: str, foreign: str) -> list[Case]:
    """What every create below a parent record is asked."""
    return [
        new(f"{what}: unknown parent", table, 404, with_={parent: UNKNOWN}),
        new(f"{what}: unknown parent, German", table, 404, with_={parent: UNKNOWN}, headers={"Accept-Language": "de"}),
        new(f"{what}: parent of a foreign project", table, 404, with_={parent: foreign}),
        new(f"{what}: by a viewer", table, 403, who="viewer"),
        bad(f"{what}: parent that is no id", table, **{parent: "first"}),
        new(f"{what}: without a parent", table, 422, by="python", without=(parent,)),
        new(f"{what}: twice", table, again=201, leaves={f"INSERT {PREFIX}{table}": 2}),
        new(f"{what}: at once", table, together=3, leaves={f"INSERT {PREFIX}{table}": 3}),
    ]


DEFAULTED = {f"INSERT {PREFIX}calendar": 1, f"UPDATE {PREFIX}calendar": 1}
WRITES = [
    new(
        "a programme, every field",
        "master_schedule",
        with_={"name": " Rohbau Süd ", "baseline_date": "2026-01-05", **DAYS, "status": "archived", "notes": " n\n"},
        check=lambda body: body["name"] == "Rohbau Süd" and body["notes"] == "n" and body["created_by"],
    ),
    new("a programme, defaults", "master_schedule", check=lambda body: body["status"] == "active"),
    new("a programme, nulls", "master_schedule", with_=dict.fromkeys(("baseline_date", *DAYS))),
    new("a programme of a foreign project", "master_schedule", 404, with_={"project_id": "{foreign}"}),
    new("a programme of an unknown project", "master_schedule", 404, with_={"project_id": UNKNOWN}),
    bad("a programme without a name", "master_schedule", name="  "),
    bad("a programme with a long name", "master_schedule", name="x" * 256),
    bad("a programme of no state", "master_schedule", status="done"),
    bad("a programme with null notes", "master_schedule", notes=None),
    bad("a programme on no day", "master_schedule", planned_start="2026-02-30"),
    new("a programme, twice", "master_schedule", again=201, leaves={f"INSERT {PREFIX}master_schedule": 2}),
    new("a programme, at once", "master_schedule", together=3, leaves={f"INSERT {PREFIX}master_schedule": 3}),
    patch(
        "every field changed",
        {"name": " Neu ", "baseline_date": "2026-01-05", **DAYS, "status": "archived", "notes": "x"},
        check=lambda body: body["name"] == "Neu" and body["planned_finish"] == "2026-03-27",
    ),
    patch("days taken away", dict.fromkeys(("baseline_date", *DAYS))),
    patch("an empty name", {"name": " "}),
    patch("the same name", {"name": "writes"}),
    patch("nothing sent", {}, changes=0),
    patch("an unknown field", {"project_id": "{foreign}"}, changes=0),
    patch("a null name", {"name": None}, 0, 0, by="python"),
    patch("a null state", {"status": None}, 0, 0, by="python"),
    patch("null notes", {"notes": None}, 0, 0, by="python"),
    patch("a state that is none", {"status": "done"}, 422, 0, by="python"),
    patch("an unknown programme", {"notes": "x"}, 404, 0, key=UNKNOWN),
    patch("an unknown programme, German", {"notes": "x"}, 404, 0, key=UNKNOWN, headers={"Accept-Language": "de"}),
    patch("a foreign programme", {"notes": "x"}, 404, 0, key=MASTER),
    patch("a programme changed by a viewer", {"notes": "x"}, 403, 0, who="viewer"),
    patch("changed twice", {"notes": "x"}, changes=2, again=200),
    patch("changed at once", {"notes": "x"}, changes=4, together=4),
    new(
        "a phase, every field",
        "phase_plan",
        with_={
            **DAYS,
            "milestone_target_id": W.format(41),
            "pulled_status": "pulled",
            "facilitator_id": "{ann}",
            "notes": "Takt",
        },
        check=lambda body: body["facilitator_id"] and body["pull_session_at"] is None,
    ),
    new("a phase, defaults", "phase_plan", check=lambda body: body["pulled_status"] == "in_planning"),
    new("a phase, nulls", "phase_plan", with_={"facilitator_id": None, "pull_session_at": None, **dict.fromkeys(DAYS)}),
    forwarded("a phase with a session", "phase_plan", pull_session_at="2026-03-02T10:00:00+02:00"),
    bad("a phase of no state", "phase_plan", pulled_status="done"),
    bad("a phase without a name", "phase_plan", name=""),
    new("a phase of an unknown person", "phase_plan", 0, by="python", with_={"facilitator_id": UNKNOWN}, leaves={}),
    *under("phase", "phase_plan", "master_schedule_id", MASTER),
    start("a pulled phase starts", W_PULLED, check=lambda body: body["pulled_status"] == "active"),
    start("an active phase starts again", W_ACTIVE),
    start("a phase in planning does not start", W_PLANNING, 400),
    start("a completed phase does not start", W_DONE, 400),
    start("a completed phase does not start, German", W_DONE, 400, headers={"Accept-Language": "de"}),
    start("an unknown phase", UNKNOWN, 404),
    start("a foreign phase", PHASE, 404),
    start("a phase of an archived project, a stranger", OLD_PHASE, 404, who="stranger"),
    start("a phase of an archived project", OLD_PHASE, 0, who="lead", leaves=None),
    start("a phase started by a viewer", W_PULLED, 403, who="viewer"),
    start("a phase that is no id", "first", 422, by="python"),
    start("started twice", W_PULLED, again=200, leaves={f"UPDATE {PREFIX}phase_plan": 2}),
    start("started at once", W_PULLED, together=4, leaves={f"UPDATE {PREFIX}phase_plan": 4}),
    new(
        "a window, every field",
        "look_ahead",
        with_={"window_weeks": 24, "status": "published", "generated_at": None},
        check=lambda body: body["window_weeks"] == 24,
    ),
    new("a window, defaults", "look_ahead", check=lambda body: (body["window_weeks"], body["status"]) == (6, "draft")),
    new("a window that ends first", "look_ahead", with_={"period_end": "2026-01-01"}),
    forwarded("a window generated", "look_ahead", generated_at="2026-03-02T10:00:00Z"),
    forwarded("a window as text", "look_ahead", window_weeks="6"),
    bad("a window too long", "look_ahead", window_weeks=25),
    bad("a window of no weeks", "look_ahead", window_weeks=0),
    bad("a window of null weeks", "look_ahead", window_weeks=None),
    bad("a window without a day", "look_ahead", period_start=None),
    *under("window", "look_ahead", "master_schedule_id", MASTER),
    new(
        "a constraint, every field",
        "constraint",
        with_={
            "description": " Rebar ",
            "owner_user_id": "{ann}",
            "target_clear_date": "2026-03-20",
            "status": "escalated",
            "linked_type": "rfi",
            "linked_id": W.format(42),
        },
        check=lambda body: body["description"] == "Rebar" and body["linked_type"] == "rfi",
    ),
    new("a constraint, defaults", "constraint", check=lambda body: body["status"] == "open"),
    new("a constraint, nulls", "constraint", with_=dict.fromkeys(("owner_user_id", "linked_type", "linked_id"))),
    new("a constraint of a null window", "constraint", 422, with_={"look_ahead_id": None}),
    new(
        "a constraint of no window, German",
        "constraint",
        422,
        without=("look_ahead_id",),
        headers={"Accept-Language": "de"},
    ),
    bad("a constraint of no kind", "constraint", constraint_type="money"),
    bad("a constraint of no link kind", "constraint", linked_type="invoice"),
    new("a constraint unknown window", "constraint", 404, with_={"look_ahead_id": UNKNOWN}),
    new("a constraint foreign window", "constraint", 404, with_={"look_ahead_id": AHEAD}),
    new("a constraint by a viewer", "constraint", 403, who="viewer"),
    new("a constraint of an unknown owner", "constraint", 0, by="python", with_={"owner_user_id": UNKNOWN}, leaves={}),
    new("a constraint, twice", "constraint", again=201, leaves={f"INSERT {PREFIX}constraint": 2}),
    new("a constraint, at once", "constraint", together=3, leaves={f"INSERT {PREFIX}constraint": 3}),
    new(
        "a week, every field",
        "weekly_plan",
        with_={"facilitator_id": "{ann}", "status": "committed", "notes": " KW 10 "},
        check=lambda body: body["notes"] == "KW 10" and body["ppc_percent"] is None,
    ),
    new("a week, defaults", "weekly_plan", check=lambda body: body["status"] == "draft"),
    new("a week, nulls", "weekly_plan", with_={"facilitator_id": None}),
    bad("a week of no state", "weekly_plan", status="open"),
    bad("a week without an end", "weekly_plan", week_end_date=None),
    *under("week", "weekly_plan", "master_schedule_id", MASTER),
    new(
        "a promise, every field",
        "commitment",
        with_={
            "worker_or_crew": " Maurer ",
            "promised_qty": "12.5",
            "unit": "m2",
            **DAYS,
            "status": "committed",
            "made_by_user_id": "{ann}",
            "made_at": None,
            "subcontractor_id": W.format(43),
            "target_progress_pct": 40,
        },
        check=lambda body: (body["promised_qty"], body["target_progress_pct"]) == ("12.5", "40"),
    ),
    new("a promise, defaults", "commitment", check=lambda body: body["promised_qty"] == "0"),
    new("a promise, nulls", "commitment", with_=dict.fromkeys(("made_by_user_id", "target_progress_pct"))),
    new(
        "a promise with more digits",
        "commitment",
        with_={"promised_qty": "1.23456", "target_progress_pct": "33.335"},
        check=lambda body: (body["promised_qty"], body["target_progress_pct"]) == ("1.235", "33.34"),
    ),
    new("a promise of a float", "commitment", with_={"promised_qty": 0.1, "target_progress_pct": 100}),
    new("a negative promise", "commitment", with_={"promised_qty": "-3"}),
    bad("a promise too large", "commitment", promised_qty="1000000000000"),
    bad("a null promise", "commitment", promised_qty=None),
    bad("a share above all", "commitment", target_progress_pct=101),
    bad("a share below none", "commitment", target_progress_pct=-1),
    bad("a promise of no state", "commitment", status="done"),
    new("a promise with a long unit", "commitment", 0, by="python", with_={"unit": "x" * 33}, leaves=None),
    forwarded("a promise with a moment", "commitment", made_at="2026-03-02T10:00:00Z"),
    *under("promise", "commitment", "week_plan_id", WEEK),
    new(
        "a reason, every field",
        "rnc",
        with_={"description": " Regen ", "recorded_at": None, "root_cause_notes": "n"},
        check=lambda body: body["description"] == "Regen" and body["recorded_at"] and body["recorded_by"],
    ),
    new("a reason, defaults", "rnc"),
    forwarded("a reason with a moment", "rnc", recorded_at="2026-03-02T10:00:00Z"),
    bad("a reason of no kind", "rnc", category="money"),
    *under("reason", "rnc", "commitment_id", PROMISE),
    new(
        "a calendar, every field",
        "calendar",
        with_={
            "name": " Sommer ",
            "work_days": [5, 0, 0],
            "work_hours_per_day": "7.5",
            "holidays": ["2026-12-25", "2027-01-01"],
            "special_shifts": {"sat": {"hours": 4.5}, "a": ["Ä", None]},
            "is_default": False,
        },
        check=lambda body: (
            (body["name"], body["work_hours_per_day"], body["work_days"]) == ("Sommer", "7.5", [5, 0, 0])
        ),
    ),
    new(
        "a calendar, defaults",
        "calendar",
        check=lambda body: (
            (body["work_hours_per_day"], body["work_days"], body["is_default"]) == ("8", [0, 1, 2, 3, 4], False)
        ),
    ),
    new("a default calendar", "calendar", with_={"is_default": True}, leaves=DEFAULTED),
    new(
        "a default calendar, twice",
        "calendar",
        with_={"is_default": True},
        again=201,
        leaves={f"INSERT {PREFIX}calendar": 2, f"UPDATE {PREFIX}calendar": 2},
    ),
    new(
        "hours with more digits",
        "calendar",
        with_={"work_hours_per_day": "7.125"},
        check=lambda b: b["work_hours_per_day"] == "7.13",
    ),
    new("no work days", "calendar", with_={"work_days": [], "holidays": []}),
    forwarded("a holiday with a time", "calendar", holidays=["2026-12-25T00:00:00"]),
    forwarded("a work day as text", "calendar", work_days=["1"]),
    forwarded("a shift with a padded key", "calendar", special_shifts={" sat ": 1}),
    bad("a holiday in another order", "calendar", holidays=["01/05/2026"]),
    bad("an eighth day", "calendar", work_days=[7]),
    bad("hours too many", "calendar", work_hours_per_day="1000"),
    bad("null hours", "calendar", work_hours_per_day=None),
    bad("a calendar without a name", "calendar", name=" "),
    bad("a default that is no flag", "calendar", is_default="perhaps"),
    new("a calendar of a foreign project", "calendar", 404, with_={"project_id": "{foreign}"}),
    new("a calendar by a viewer", "calendar", 403, who="viewer"),
    new("a calendar, twice", "calendar", again=201, leaves={f"INSERT {PREFIX}calendar": 2}),
    new("a calendar, at once", "calendar", together=3, leaves={f"INSERT {PREFIX}calendar": 3}),
    *removals(
        "programme",
        MASTERS + "{}",
        W_MASTER,
        MASTER,
        gone(
            {
                "master_schedule": 1,
                "phase_plan": 4,
                "look_ahead": 1,
                "weekly_plan": 1,
                "commitment": 1,
                "rnc": 1,
                "takt_schedule": 2,
                "takt_location": 1,
                "takt_activity": 2,
            },
            kept=1,
        ),
    ),
    *removals("phase", PHASES + "{}", W_PLANNING, PHASE, gone({"phase_plan": 1})),
    *removals("window", AHEADS + "{}", W_AHEAD, AHEAD, gone({"look_ahead": 1}, kept=1)),
    *removals("constraint", HOLDS + "{}", W_HELD, HELD, gone({"constraint": 1})),
    *removals("week", WEEKS + "{}", W_WEEK, WEEK, gone({"weekly_plan": 1, "commitment": 1, "rnc": 1})),
    *removals("promise", PROMISES + "{}", W_PROMISE, PROMISE, gone({"commitment": 1, "rnc": 1})),
    *removals("reason", REASONS + "{}", W_REASON, REASON, gone({"rnc": 1})),
    *removals("calendar", CALENDARS + "{}", W_CALENDAR, FOREIGN_CALENDAR, gone({"calendar": 1})),
    *removals(
        "takt schedule",
        TAKTS + "{}",
        W_TAKT,
        FOREIGN_TAKT,
        gone({"takt_schedule": 1, "takt_location": 1, "takt_activity": 1}),
    ),
    *removals("trade", TAKTS + W_TAKT + "/activities/{}", W_TRADE, W_TRADE2, gone({"takt_activity": 1}))[1:3],
    Case(
        "trade: removed",
        f"{TAKTS}{W_TAKT}/activities/{W_TRADE}",
        method="DELETE",
        who="manager",
        expect=204,
        leaves=gone({"takt_activity": 1}),
        again=404,
    ),
    *(
        Case(name, f"{TAKTS}{takt}/activities/{trade}", method="DELETE", who=who, expect=expect, leaves={}, **how)
        for name, takt, trade, who, expect, how in (
            ("trade of another schedule", W_TAKT, W_TRADE2, "manager", 404, {}),
            ("trade of a foreign schedule by an own one", W_TAKT, FOREIGN_TRADE, "manager", 404, {}),
            ("trade of a foreign schedule", FOREIGN_TAKT, FOREIGN_TRADE, "manager", 404, {}),
            ("trade of an unknown schedule", UNKNOWN, W_TRADE, "manager", 404, {}),
            ("trade by an editor", W_TAKT, W_TRADE, "ann", 403, {}),
            ("trade that is no id", UNKNOWN, "first", "manager", 422, {"by": "python"}),
        )
    ),
    Case("a constraint of no window is nobody's", HOLDS + LOOSE, method="DELETE", who="admin", expect=404, leaves={}),
]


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
    *WRITES,
]
