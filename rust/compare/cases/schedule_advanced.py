"""Lean planning: the generated chain, a second programme, a foreign one and calendars."""

import json
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from generated.schedule_advanced import CASES as WRITTEN
from generated.schedule_advanced import ROWS
from kit import Case, Reader, World, changed_rules, put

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
    "oe_schedule_advanced_baseline_delta",
    "oe_schedule_relationship",
    "oe_schedule_activity",
    "oe_schedule_schedule",
    "oe_schedule_advanced_weekly_commitment",
    "oe_schedule_advanced_delay_window",
    "oe_schedule_advanced_fragnet",
    "oe_schedule_advanced_delay_event",
    "oe_schedule_advanced_delay_analysis",
    "oe_variations_eot_claim",
    "oe_activity_log",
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
            resources=CREW if at < 3 else "[]",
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
    await like("master_schedule", id=ID.format(40), project_id=world.projects["shared"], name="bare", status="x",
               created_at=START - timedelta(days=9))
    for table, key in (("takt_schedule", FOREIGN_TAKT), ("baseline", FOREIGN_KEPT)):
        await world.add(PREFIX + table, id=key, master_schedule_id=MASTER, name="foreign", **PLAIN[table])
    await writes_rows(world, like)
    await path_rows(world)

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
W_BASELINE, W_DRAFT, W_COMPUTED, W_ISSUED, W_CLAIMED, W_EVENT, W_OTHER_EVENT, W_CLAIM = (
    W.format(i) for i in range(22, 30)
)

MASTERS, PHASES, AHEADS = f"{API}/master-schedules/", f"{API}/phase-plans/", f"{API}/look-aheads/"
HOLDS, WEEKS, PROMISES = f"{API}/constraints/", f"{API}/weekly-work-plans/", f"{API}/commitments/"
REASONS, CALENDARS, TAKTS = f"{API}/rncs/", f"{API}/calendars/", f"{API}/takt-schedules/"
DAYS = {"planned_start": "2026-03-02", "planned_finish": "2026-03-27"}


#: The programme under the board, with its first three tasks.
W_SCHEDULE, W_DIG, W_POUR, W_CURE = (ID.format(i) for i in (41, 50, 51, 52))
W_MOVED, W_CUT = W.format(94), W.format(95)


CREW = json.dumps([{"name": "mason", "count": 2}, {"name": "crane"}, {"type": "labour"}])


async def path_rows(world: World) -> None:
    """Links in the board's programme, a baseline with tasks and an analysis to cut."""
    old = datetime(2019, 1, 7, tzinfo=UTC)
    shared = world.projects["shared"]
    for before, after, kind, lag in ((W_DIG, W_POUR, "SS", 2), (W_DIG, W_CURE, "FS", 0)):
        await world.add(
            "oe_schedule_relationship", schedule_id=W_SCHEDULE, predecessor_id=before, successor_id=after,
            relationship_type=kind, lag_days=lag, metadata="{}",
        )  # fmt: skip
    rows = [
        {"task_ref": W_DIG, "planned_start": "2019-01-07", "planned_finish": "2019-01-10"},
        {"id": W_POUR, "planned_finish": "2019-01-20T00:00:00"},
        {"task_ref": "not an id", "planned_finish": "2019-01-20"},
        {"task_ref": W_CURE},
    ]
    await world.add(
        PREFIX + "baseline", id=W_MOVED, master_schedule_id=W_MASTER, name="moved", captured_at=None,
        snapshot=json.dumps({"tasks": rows}), notes="", status="active", created_at=old,
    )  # fmt: skip
    await world.add(
        PREFIX + "delay_analysis", id=W_CUT, project_id=shared, schedule_id=W_SCHEDULE, method="windows",
        name="cut", status="draft", total_entitlement_days=0, data_date="2026-12-01", created_at=old,
    )  # fmt: skip
(S_MASTER, S_AHEAD, S_WEEK, S_CLOSING, S_DRAFT, S_CLOSED, S_OPEN, S_CLEARED, S_STUCK, S_PLANNED, S_BLOCKED,
 S_RUNNING, S_AIMED, S_KEPT, S_LOST, S_HELD_TASK) = (W.format(i) for i in range(60, 76))  # fmt: skip
S_REVIEWED = W.format(98)


async def signal_rows(world: World, like: Any) -> None:
    """A chain of its own for the writes that announce an event."""
    old = datetime(2019, 3, 4, tzinfo=UTC)
    shared = world.projects["shared"]
    await like("master_schedule", id=S_MASTER, project_id=shared, name="signals", status="active", created_at=old)
    await like(
        "look_ahead", id=S_AHEAD, master_schedule_id=S_MASTER, period_start=date(2019, 3, 4),
        period_end=date(2019, 3, 31),
    )  # fmt: skip
    await like(
        "look_ahead", id=S_REVIEWED, master_schedule_id=S_MASTER, period_start=date(2019, 4, 1),
        period_end=date(2019, 4, 28), status="reviewed",
    )  # fmt: skip
    for key, task, state in ((S_OPEN, S_HELD_TASK, "open"), (S_CLEARED, W.format(90), "cleared"),
                             (S_STUCK, W.format(91), "cannot_clear")):  # fmt: skip
        await like("constraint", id=key, look_ahead_id=S_AHEAD, task_ref=task, status=state, linked_type=None,
                   linked_id=None)  # fmt: skip
    weeks = ((S_WEEK, "committed", 4), (S_CLOSING, "in_progress", 11), (S_DRAFT, "draft", 18), (S_CLOSED, "closed", 25))
    for key, state, day in weeks:
        await like(
            "weekly_plan", id=key, master_schedule_id=S_MASTER, week_start_date=date(2019, 3, day),
            week_end_date=date(2019, 3, day + 6), status=state,
        )  # fmt: skip
    promises = ((S_PLANNED, "planned", None), (S_BLOCKED, "planned", None), (S_RUNNING, "committed", None),
                (S_AIMED, "committed", Decimal("50")), (S_KEPT, "completed", None), (S_LOST, "missed", None))  # fmt: skip
    for i, (key, state, target) in enumerate(promises):
        task = S_HELD_TASK if key == S_BLOCKED else W.format(92)
        await like(
            "commitment", id=key, week_plan_id=S_WEEK, task_ref=task, status=state, target_progress_pct=target,
            created_at=old + timedelta(minutes=i),
        )  # fmt: skip
    for i, state in enumerate(("completed", "missed", "planned", "committed", "missed")):
        await like(
            "commitment", id=W.format(93 + i), week_plan_id=S_CLOSING, task_ref=W.format(92), status=state,
            created_at=old + timedelta(minutes=i),
        )  # fmt: skip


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
    await world.add(
        PREFIX + "baseline", id=W_BASELINE, master_schedule_id=W_MASTER, name="writes", captured_at=old,
        snapshot="{}", notes="", status="active", created_at=old,
    )  # fmt: skip
    for key, status, claim in (
        (W_DRAFT, "draft", None),
        (W_COMPUTED, "computed", None),
        (W_ISSUED, "issued", None),
        (W_CLAIMED, "computed", W_CLAIM),
    ):
        await world.add(
            PREFIX + "delay_analysis", id=key, project_id=shared, method="tia", name="writes", status=status,
            total_entitlement_days=12, eot_claim_id=claim, created_at=old,
        )  # fmt: skip
    await world.add(
        "oe_variations_eot_claim", id=W_CLAIM, project_id=world.projects["own"], description="", root_cause_category="neutral",
        requested_days=1, critical_path_impact=False, status="draft", decision_notes="",
    )  # fmt: skip
    for key, analysis in ((W_EVENT, W_DRAFT), (W_OTHER_EVENT, W_COMPUTED)):
        await world.add(
            PREFIX + "delay_event", id=key, analysis_id=analysis, title="Regen", responsibility="neutral",
            created_at=old,
        )  # fmt: skip
    await world.add(
        PREFIX + "fragnet", delay_event_id=W_EVENT, insert_mode="lengthen_activity", insert_at_activity_ref="A",
        added_duration_days=2, fragnet_activities="[]", rewires="[]",
    )  # fmt: skip
    archived = world.projects["archived"]
    await like("master_schedule", id=OLD_MASTER, project_id=archived, name="archived", created_at=old)
    await like("phase_plan", id=OLD_PHASE, master_schedule_id=OLD_MASTER, pulled_status="pulled")
    await signal_rows(world, like)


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


BASE |= {
    PHASES + "{phase_id}/complete": PHASES + W_ACTIVE + "/complete",
    "PATCH " + PHASES + "{phase_id}": PHASES + W_PLANNING,
    "PATCH " + AHEADS + "{la_id}": AHEADS + W_AHEAD,
    AHEADS + "{la_id}/publish": AHEADS + S_REVIEWED + "/publish",
    "PATCH " + HOLDS + "{cid}": HOLDS + W_HELD,
    HOLDS + "{cid}/escalate": HOLDS + W_HELD + "/escalate",
    HOLDS + "{cid}/cannot-clear": HOLDS + W_HELD + "/cannot-clear",
    "PATCH " + WEEKS + "{wp_id}": WEEKS + W_WEEK,
    WEEKS + "{wp_id}/commit": WEEKS + W_WEEK + "/commit",
    "PATCH " + PROMISES + "{cid}": PROMISES + W_PROMISE,
    "PATCH " + REASONS + "{rid}": REASONS + W_REASON,
    "PATCH " + API + "/baselines/{bid}": f"{API}/baselines/{W_BASELINE}",
    "DELETE " + API + "/baselines/{bid}": f"{API}/baselines/{W_BASELINE}",
    "PATCH " + CALENDARS + "{cid}": CALENDARS + W_CALENDAR,
    "PATCH " + TAKTS + "{takt_id}": TAKTS + W_TAKT,
    "PATCH " + TAKTS + "{takt_id}/activities/{activity_id}": f"{TAKTS}{W_TAKT}/activities/{W_TRADE}",
    "PATCH " + API + "/delay-analyses/{analysis_id}": f"{API}/delay-analyses/{W_DRAFT}",
    "DELETE " + API + "/delay-analyses/{analysis_id}": f"{API}/delay-analyses/{W_DRAFT}",
    API + "/delay-analyses/{analysis_id}/raise-eot-claim": f"{API}/delay-analyses/{W_COMPUTED}/raise-eot-claim",
    API + "/delay-analyses/{analysis_id}/events": f"{API}/delay-analyses/{W_DRAFT}/events",
    "PATCH "
    + API
    + "/delay-analyses/{analysis_id}/events/{event_id}": f"{API}/delay-analyses/{W_DRAFT}/events/{W_EVENT}",
    "DELETE "
    + API
    + "/delay-analyses/{analysis_id}/events/{event_id}": f"{API}/delay-analyses/{W_DRAFT}/events/{W_EVENT}",
    API
    + "/delay-analyses/{analysis_id}/events/{event_id}/fragnet": f"{API}/delay-analyses/{W_DRAFT}/events/{W_EVENT}/fragnet",
    TAKTS + "{takt_id}/locations": TAKTS + W_TAKT + "/locations",
}
BODY |= {
    "PATCH " + PHASES + "{phase_id}": {"notes": "x"},
    "PATCH " + AHEADS + "{la_id}": {"window_weeks": 8},
    "PATCH " + HOLDS + "{cid}": {"description": "x"},
    "PATCH " + WEEKS + "{wp_id}": {"notes": "x"},
    "PATCH " + PROMISES + "{cid}": {"unit": "m2"},
    "PATCH " + REASONS + "{rid}": {"description": "x"},
    "PATCH " + API + "/baselines/{bid}": {"notes": "x"},
    "PATCH " + CALENDARS + "{cid}": {"name": "x"},
    "PATCH " + TAKTS + "{takt_id}": {"description": "x"},
    "PATCH " + TAKTS + "{takt_id}/activities/{activity_id}": {"crew_size": 6},
    "PATCH " + API + "/delay-analyses/{analysis_id}": {"name": "Neu"},
    API + "/delay-analyses/{analysis_id}/events": {"title": "Frost"},
    "PATCH " + API + "/delay-analyses/{analysis_id}/events/{event_id}": {"title": "x"},
    API + "/delay-analyses/{analysis_id}/events/{event_id}/fragnet": {"insert_at_activity_ref": "A"},
    TAKTS + "{takt_id}/locations": {"sequence_order": 2, "name": "first"},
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
    patch("changed at once", {"notes": "x"}, together=4),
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
    start("started at once", W_PULLED, together=4),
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
                "baseline": 2,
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


def change(name: str, path: str, body: Any, expect: int = 200, table: str = "", rows: int = 1, **how: Any) -> Case:
    """A `PATCH` that writes `rows` records of `table` when it is taken."""
    how.setdefault("leaves", {f"UPDATE {PREFIX}{table}": rows} if expect == 200 and table and rows else {})
    return Case(name, path, method="PATCH", body=body, expect=expect, **how)


def act(name: str, path: str, expect: int = 200, leaves: dict[str, int] | None = None, **how: Any) -> Case:
    return Case(name, path, method=how.pop("method", "POST"), expect=expect, leaves=leaves or {}, **how)


#: What every `PATCH` of one record is asked: path, table, a change, a record of a foreign chain.
PATCHED = [
    ("phase", PHASES + W_PLANNING, "phase_plan", {"notes": "x"}, PHASES + PHASE),
    ("window", AHEADS + W_AHEAD, "look_ahead", {"window_weeks": 8}, AHEADS + AHEAD),
    ("constraint", HOLDS + W_HELD, "constraint", {"description": "x"}, HOLDS + HELD),
    ("week", WEEKS + W_WEEK, "weekly_plan", {"notes": "x"}, WEEKS + WEEK),
    ("promise", PROMISES + W_PROMISE, "commitment", {"unit": "m2"}, PROMISES + PROMISE),
    ("reason", REASONS + W_REASON, "rnc", {"description": "x"}, REASONS + REASON),
    ("baseline", f"{API}/baselines/{W_BASELINE}", "baseline", {"notes": "x"}, f"{API}/baselines/{FOREIGN_KEPT}"),
    ("calendar", CALENDARS + W_CALENDAR, "calendar", {"name": "x"}, CALENDARS + FOREIGN_CALENDAR),
    ("takt", TAKTS + W_TAKT, "takt_schedule", {"description": "x"}, TAKTS + FOREIGN_TAKT),
    (
        "trade", f"{TAKTS}{W_TAKT}/activities/{W_TRADE}", "takt_activity", {"crew_size": 6},
        f"{TAKTS}{FOREIGN_TAKT}/activities/{FOREIGN_TRADE}",
    ),
]  # fmt: skip


def patched() -> list[Case]:
    found = []
    for what, path, table, body, foreign in PATCHED:
        unknown = path.rsplit("/", 1)[0] + "/" + UNKNOWN
        found += [
            change(f"{what}: changed", path, body, table=table),
            change(f"{what}: unknown", unknown, body, 404),
            change(f"{what}: unknown, German", unknown, body, 404, headers={"Accept-Language": "de"}),
            change(f"{what}: of a foreign project", foreign, body, 404),
            change(f"{what}: by a viewer", path, body, 403, who="viewer"),
            change(f"{what}: changed twice", path, body, table=table, rows=2, again=200),
        ]
    return found


MOVES = [
    change(
        "phase: every field",
        PHASES + W_PLANNING,
        {
            "name": " Neu ",
            **DAYS,
            "milestone_target_id": W.format(41),
            "pulled_status": "pulled",
            "facilitator_id": "{ann}",
            "notes": "n",
            "pull_session_at": "2026-03-02T10:00:00+02:00",
        },
        table="phase_plan",
        check=lambda b: b["name"] == "Neu" and b["pulled_status"] == "pulled",
    ),
    change("phase: days taken away", PHASES + W_PLANNING, dict.fromkeys(DAYS), table="phase_plan"),
    change("phase: a state it cannot reach", PHASES + W_PLANNING, {"pulled_status": "completed"}, 400),
    change("phase: a null name", PHASES + W_PLANNING, {"name": None}, 0, by="python"),
    change("phase: nothing sent", PHASES + W_PLANNING, {}, table="phase_plan", rows=0),
    change(
        "window: every field",
        AHEADS + W_AHEAD,
        {
            "period_start": "2026-03-02",
            "period_end": "2026-04-12",
            "generated_at": "2026-03-01T08:00:00Z",
            "status": "reviewed",
        },
        table="look_ahead",
    ),
    change("window: a state it cannot reach", AHEADS + W_AHEAD, {"status": "published"}, 400),
    change("window: too many weeks", AHEADS + W_AHEAD, {"window_weeks": 25}, 422, by="python"),
    change(
        "constraint: every field",
        HOLDS + W_HELD,
        {
            "look_ahead_id": W_AHEAD,
            "constraint_type": "permit",
            "owner_user_id": "{ann}",
            "target_clear_date": "2026-03-09",
            "cleared_at": "2026-03-10T09:30:00",
            "cleared_by": "{ann}",
            "status": "cleared",
            "linked_type": "rfi",
            "linked_id": W.format(42),
        },
        table="constraint",
        check=lambda b: b["status"] == "cleared",
    ),
    change("constraint: a state that is none", HOLDS + W_HELD, {"status": "done"}, 422, by="python"),
    change(
        "week: every field",
        WEEKS + W_WEEK,
        {
            "week_start_date": "2026-03-02",
            "week_end_date": "2026-03-08",
            "facilitator_id": "{ann}",
            "status": "committed",
        },
        table="weekly_plan",
    ),
    change("week: a state it cannot reach", WEEKS + W_WEEK, {"status": "closed"}, 400),
    change(
        "promise: numbers",
        PROMISES + W_PROMISE,
        {
            "promised_qty": "12.3456",
            "actual_qty": 3,
            "target_progress_pct": 55.555,
            "completed_at": "2026-03-10T09:30:00Z",
            "subcontractor_id": None,
        },
        table="commitment",
    ),
    change("promise: over the whole", PROMISES + W_PROMISE, {"target_progress_pct": 100.01}, 422, by="python"),
    change("promise: a null quantity", PROMISES + W_PROMISE, {"promised_qty": None}, 0, by="python"),
    change("reason: its category", REASONS + W_REASON, {"category": "quality"}, table="rnc"),
    change("baseline: superseded", f"{API}/baselines/{W_BASELINE}", {"status": "superseded"}, table="baseline"),
    change(
        "calendar: every field",
        CALENDARS + W_CALENDAR,
        {
            "name": " Sommer ",
            "work_days": [0, 1, 2],
            "work_hours_per_day": "7.5",
            "holidays": ["2026-12-25"],
            "special_shifts": {"sat": {"hours": 4}},
            "is_default": False,
        },
        table="calendar",
        check=lambda b: b["work_hours_per_day"] == "7.50",
    ),
    change(
        "calendar: the only default",
        CALENDARS + W_CALENDAR,
        {"is_default": True},
        table="calendar",
        rows=2,
        check=lambda b: b["is_default"],
    ),
    change("calendar: a day that is none", CALENDARS + W_CALENDAR, {"work_days": [7]}, 422, by="python"),
    change(
        "takt: every field",
        TAKTS + W_TAKT,
        {
            "name": "Takt",
            "target_cycle_days": 7,
            "takt_rhythm_tolerance_days": 2,
            "status": "active",
        },
        table="takt_schedule",
        check=lambda b: len(b["locations"]) == 1,
    ),
    change(
        "trade: every field",
        f"{TAKTS}{W_TAKT}/activities/{W_TRADE}",
        {
            "name": "Estrich",
            "activity_code": "E1",
            "sequence_order": 3,
            "planned_cycle_duration_days": 4,
            "crew_skill_codes": [" a "],
            "buffer_days_before": 1,
            "actual_cycle_duration_days": 4.25,
            "status": "completed",
        },
        table="takt_activity",
        check=lambda b: b["crew_skill_codes"] == ["a"],
    ),
    change("trade: of another schedule", f"{TAKTS}{W_TAKT}/activities/{W_TRADE2}", {"crew_size": 2}, 404),
    change("trade: unknown", f"{TAKTS}{W_TAKT}/activities/{UNKNOWN}", {"crew_size": 2}, 404),
    act(
        "phase completed, with its history",
        f"{PHASES}{W_ACTIVE}/complete",
        200,
        {f"UPDATE {PREFIX}phase_plan": 1, "INSERT oe_activity_log": 1},
    ),
    act(
        "phase completed again, with its history",
        f"{PHASES}{W_DONE}/complete",
        200,
        {f"UPDATE {PREFIX}phase_plan": 1, "INSERT oe_activity_log": 1},
    ),
    act("phase completed too early", f"{PHASES}{W_PLANNING}/complete", 400),
    act("phase completed: of a foreign project", f"{PHASES}{PHASE}/complete", 404),
    act("phase completed: by a viewer", f"{PHASES}{W_ACTIVE}/complete", 403, who="viewer"),
    Case("window published", f"{AHEADS}{S_REVIEWED}/publish", method="POST", check=lambda b: b["status"] == "published"),
    act("window published too early", f"{AHEADS}{W_AHEAD}/publish", 400),
    act("window published: of a foreign project", f"{AHEADS}{AHEAD}/publish", 404),
    act("window published: by a viewer", f"{AHEADS}{W_AHEAD}/publish", 403, who="viewer"),
    act("window published: unknown", f"{AHEADS}{UNKNOWN}/publish", 404),
    *(
        case
        for verb, done in (("escalate", "escalated"), ("cannot-clear", "cannot_clear"))
        for case in (
            act(f"constraint: {verb}", f"{HOLDS}{W_HELD}/{verb}", 0, {f"UPDATE {PREFIX}constraint": 1}),
            act(f"constraint: {verb}, of a foreign project", f"{HOLDS}{HELD}/{verb}", 404),
            act(f"constraint: {verb}, by a viewer", f"{HOLDS}{W_HELD}/{verb}", 403, who="viewer"),
            act(f"constraint: {verb}, unknown", f"{HOLDS}{UNKNOWN}/{verb}", 404),
        )
    ),
    act("week committed", f"{WEEKS}{W_WEEK}/commit", 200, {f"UPDATE {PREFIX}weekly_plan": 1}),
    act("week committed twice", f"{WEEKS}{W_WEEK}/commit", 200, {f"UPDATE {PREFIX}weekly_plan": 1}, again=200),
    act("week committed: of a foreign project", f"{WEEKS}{WEEK}/commit", 404),
    act("week committed: by a viewer", f"{WEEKS}{W_WEEK}/commit", 403, who="viewer"),
    *removals(
        "baseline",
        f"{API}/baselines/{{}}",
        W_BASELINE,
        FOREIGN_KEPT,
        gone({"baseline": 1}),
    ),
]

ANALYSES = f"{API}/delay-analyses"
HERE = f"{ANALYSES}?project_id={{shared}}"
DRAFT = f"{ANALYSES}/{W_DRAFT}"
EVENTS, ONE = f"{DRAFT}/events", f"{DRAFT}/events/{W_EVENT}"
CLAIM = "/raise-eot-claim"
SCHEDULES = f"{API}/{{}}/commitments"
WEEKLY = {"activity_id": W.format(43), "week_start": "2026-03-02"}
PLANNED = f"INSERT {PREFIX}weekly_commitment"
FRAGNET = {"insert_at_activity_ref": "A-10", "added_duration_days": 3}
LOCATED = {f"INSERT {PREFIX}takt_location": 1, f"UPDATE {PREFIX}takt_schedule": 1}
GONE_EVENT = {f"DELETE {PREFIX}delay_event": 1, f"DELETE {PREFIX}fragnet": 1}
RAISED = {"INSERT oe_variations_eot_claim": 1, f"UPDATE {PREFIX}delay_analysis": 1}


def post(name: str, path: str, body: Any, expect: int = 201, leaves: dict[str, int] | None = None, **how: Any) -> Case:
    return Case(name, path, method=how.pop("method", "POST"), body=body, expect=expect, leaves=leaves or {}, **how)


def analysis(what: str, expect: int = 201, **body: Any) -> Case:
    how = {key: body.pop(key) for key in ("who", "by", "check", "headers") if key in body}
    leaves = {f"INSERT {PREFIX}delay_analysis": 1} if expect == 201 else {}
    return post(what, HERE, {"name": "Winter", **body}, expect, leaves, **how)


DELAYS = [
    analysis("analysis: defaults", check=lambda b: b["status"] == "draft" and b["events"] == []),
    analysis(
        "analysis: every field",
        method="windows",
        description=" d ",
        oos_mode="progress_override",
        apportionment_method="none",
        data_date="2026-03-01",
        as_planned_baseline_id=W_BASELINE,
        as_built_snapshot_id=None,
        schedule_id=None,
    ),
    analysis("analysis: a schedule of another project", 404, schedule_id=FOREIGN_PLAN),
    analysis("analysis: an unknown schedule", 404, schedule_id=UNKNOWN),
    analysis("analysis: no name", 422, name=" ", by="python"),
    analysis("analysis: no method", 422, method="guess", by="python"),
    analysis("analysis: by a viewer", 403, who="viewer"),
    post("analysis: of a foreign project", f"{ANALYSES}?project_id={{foreign}}", {"name": "x"}, 404),
    change("analysis patched", DRAFT, {"name": "Neu", "data_date": "2026-03-01"}, table="delay_analysis"),
    change("analysis patched with what it holds", DRAFT, {"name": "writes"}, table="delay_analysis", rows=0),
    change("analysis computed is not patched", f"{ANALYSES}/{W_COMPUTED}", {"name": "x"}, 409),
    change("analysis patched: foreign", f"{ANALYSES}/{FOREIGN_ANALYSIS}", {"name": "x"}, 404),
    change("analysis patched: unknown", f"{ANALYSES}/{UNKNOWN}", {"name": "x"}, 404),
    change("analysis patched: by a viewer", DRAFT, {"name": "x"}, 403, who="viewer"),
    *removals(
        "analysis",
        f"{ANALYSES}/{{}}",
        W_DRAFT,
        FOREIGN_ANALYSIS,
        GONE_EVENT | {f"DELETE {PREFIX}delay_analysis": 1},
    ),
    act("analysis: an issued one stays", f"{ANALYSES}/{W_ISSUED}", 409, method="DELETE", who="manager"),
    act("analysis: a claimed one stays", f"{ANALYSES}/{W_CLAIMED}", 409, method="DELETE", who="manager"),
    act(
        "claim raised",
        f"{ANALYSES}/{W_COMPUTED}{CLAIM}",
        200,
        RAISED,
        check=lambda b: b["requested_days"] == 12,
    ),
    act("claim raised from an issued one", f"{ANALYSES}/{W_ISSUED}{CLAIM}", 200, RAISED),
    act("claim raised twice", f"{ANALYSES}/{W_COMPUTED}{CLAIM}", 200, RAISED, again=409),
    # Python looks for a claim before it takes a lock, and raises one for each request.
    act("claim raised at once", f"{ANALYSES}/{W_COMPUTED}{CLAIM}", 0, RAISED, alone=(200, 409, 409)),
    act("claim of a draft", f"{DRAFT}{CLAIM}", 409),
    act("claim there already", f"{ANALYSES}/{W_CLAIMED}{CLAIM}", 409),
    act("claim: foreign", f"{ANALYSES}/{FOREIGN_ANALYSIS}{CLAIM}", 404),
    act("claim: by a viewer", f"{ANALYSES}/{W_COMPUTED}{CLAIM}", 403, who="viewer"),
    post("event: defaults", EVENTS, {"title": "Frost"}, leaves={f"INSERT {PREFIX}delay_event": 1}),
    post(
        "event: every field",
        EVENTS,
        {
            "title": " Frost ",
            "code": "D1",
            "description": "d",
            "root_cause": "r",
            "responsibility": "shared",
            "risk_event_category": "weather",
            "is_concurrent": True,
            "concurrency_group": "g",
            "is_pacing": True,
            "source_ref_type": "rfi",
            "source_ref_id": W.format(42),
            "insert_at_activity_ref": "A-10",
            "event_start": "2026-03-02",
            "event_end": "2026-03-06",
            "start_workday": 3,
            "end_workday": 7,
        },
        leaves={f"INSERT {PREFIX}delay_event": 1},
        check=lambda b: b["title"] == "Frost" and b["fragnets"] == [],
    ),
    post("event: no title", EVENTS, {"title": " "}, 422, by="python"),
    post("event: of a computed one", f"{ANALYSES}/{W_COMPUTED}/events", {"title": "x"}, 409),
    post("event: foreign", f"{ANALYSES}/{FOREIGN_ANALYSIS}/events", {"title": "x"}, 404),
    post("event: by a viewer", EVENTS, {"title": "x"}, 403, who="viewer"),
    change(
        "event patched",
        ONE,
        {"title": "Schnee", "start_workday": 2},
        table="delay_event",
        check=lambda b: len(b["fragnets"]) == 1,
    ),
    change("event patched with what it holds", ONE, {"title": "Regen"}, table="delay_event", rows=0),
    change("event patched: of another analysis", f"{EVENTS}/{W_OTHER_EVENT}", {"title": "x"}, 404),
    change("event patched: unknown", f"{EVENTS}/{UNKNOWN}", {"title": "x"}, 404),
    change("event patched: computed", f"{ANALYSES}/{W_COMPUTED}/events/{W_OTHER_EVENT}", {"title": "x"}, 409),
    act("event removed", ONE, 204, GONE_EVENT, method="DELETE", again=404),
    act("event removed: of another analysis", f"{EVENTS}/{W_OTHER_EVENT}", 404, method="DELETE"),
    post(
        "fragnet set",
        f"{ONE}/fragnet",
        {
            **FRAGNET,
            "insert_mode": "insert_after",
            "fragnet_activities": [{"id": "n1", "duration": 2.5}],
            "rewires": [{"op": "add", "lag": 0}],
            "applies_in_window": 1,
        },
        200,
        {f"DELETE {PREFIX}fragnet": 1, f"INSERT {PREFIX}fragnet": 1},
        method="PUT",
    ),
    post("fragnet: no place", f"{ONE}/fragnet", {}, 422, by="python", method="PUT"),
    post("fragnet: of another analysis", f"{EVENTS}/{W_OTHER_EVENT}/fragnet", FRAGNET, 404, method="PUT"),
    post("fragnet: by a viewer", f"{ONE}/fragnet", FRAGNET, 403, who="viewer", method="PUT"),
    change("event patched: by a viewer", ONE, {"title": "x"}, 403, who="viewer"),
    act("event removed: by a viewer", ONE, 403, method="DELETE", who="viewer"),
    act("analysis removed: by a viewer", DRAFT, 403, method="DELETE", who="viewer"),
    post(
        "location added",
        f"{TAKTS}{W_TAKT}/locations",
        {"sequence_order": 2, "name": " first "},
        leaves=LOCATED,
        check=lambda b: b["work_area_sqm"] is None,
    ),
    post(
        "location with an area",
        f"{TAKTS}{W_TAKT}/locations",
        {"sequence_order": 2, "name": "x", "description": "d", "work_area_sqm": "12.5"},
        leaves=LOCATED,
        check=lambda b: b["work_area_sqm"] == "12.5",
    ),
    post("location: no order", f"{TAKTS}{W_TAKT}/locations", {"sequence_order": 0, "name": "x"}, 422, by="python"),
    post("location: foreign", f"{TAKTS}{FOREIGN_TAKT}/locations", {"sequence_order": 1, "name": "x"}, 404),
    post("location: unknown", f"{TAKTS}{UNKNOWN}/locations", {"sequence_order": 1, "name": "x"}, 404),
    post("location: by a viewer", f"{TAKTS}{W_TAKT}/locations", {"sequence_order": 1, "name": "x"}, 403, who="viewer"),
    *(
        post(
            f"week: {what}",
            SCHEDULES.format(PLAN),
            {**WEEKLY, **numbers},
            leaves={PLANNED: 1},
            check=lambda b, ppc=ppc: b["ppc"] == ppc,
        )
        for what, numbers, ppc in (
            ("nothing promised", {}, "0.0000"),
            ("a third", {"planned_complete_pct": "0.3", "actual_complete_pct": "0.1"}, "0.3333"),
            ("more than promised", {"planned_complete_pct": 0.5, "actual_complete_pct": 1}, "1.0000"),
            ("a half at the fifth place", {"planned_complete_pct": "0.8", "actual_complete_pct": "0.0001"}, "0.0001"),
            ("zero spelled long", {"planned_complete_pct": "0.00", "actual_complete_pct": "0.5"}, "0.0000"),
            ("long numbers", {"planned_complete_pct": "0.33333", "actual_complete_pct": 0.12345}, "0.3705"),
        )
    ),
    post("week: over the whole", SCHEDULES.format(PLAN), {**WEEKLY, "actual_complete_pct": 1.01}, 422, by="python"),
    post("week: no day", SCHEDULES.format(PLAN), {"activity_id": W.format(43)}, 422, by="python"),
    post("week: foreign schedule", SCHEDULES.format(FOREIGN_PLAN), WEEKLY, 404),
    post("week: unknown schedule", SCHEDULES.format(UNKNOWN), WEEKLY, 404),
    post("week: by a viewer", SCHEDULES.format(PLAN), WEEKLY, 403, who="viewer"),
]


CHAIN = [
    {"id": "A", "duration": 3},
    {"id": "B", "duration": 5, "predecessors": ["A"], "name": "Rohbau"},
    {"id": "C", "duration": 2, "predecessors": ["A"]},
]
PATH, MOVE = f"{API}/cpm", f"{API}/{W_SCHEDULE}/compute-cpm"
DELTA = f"{API}/baselines/{W_MOVED}/delta"
SENT = [
    {"task_ref": W_DIG, "planned_start": "2019-01-08", "planned_finish": "2019-01-15"},
    {"id": W_POUR, "planned_finish": "2019-01-18"},
    {"name": "no key"},
]
CUT = f"{API}/delay-analyses/{W_CUT}/windows/preview"
ACTIVITIES = "UPDATE oe_schedule_activity"
DELTAS = f"INSERT {PREFIX}baseline_delta"

TIA, EVM = f"{API}/tia", f"{API}/evm"
DIAMOND = [
    {"id": "A", "duration": 3},
    {"id": "B", "duration": 5, "predecessors": ["A"]},
    {"id": "C", "duration": 2, "predecessors": ["A"]},
    {"id": "D", "duration": 4, "predecessors": ["B", "C"]},
]


def earning(at: str, budget: str, percent: Any, cost: str, start: int, finish: int) -> dict[str, Any]:
    return {
        "id": at,
        "budget_at_completion": budget,
        "percent_complete": percent,
        "actual_cost": cost,
        "planned_start_workday": start,
        "planned_finish_workday": finish,
    }


EARNED = [earning("A", "1000", "50", "600", 0, 7), earning("B", "333.33", 33.3, "0", 2, 2)]

LEVEL, PREVIEW = f"{API}/{W_SCHEDULE}/level-resources", f"{API}/{W_SCHEDULE}/level-preview"
MASON = {"resource_limits": {"mason": 2}}

PATHS_CASES = [
    post("levelled", LEVEL, MASON, 200, check=lambda b: b["num_shifted"] == len(b["shifts"]) > 0),
    post("levelled: no limits", LEVEL, {}, 200, check=lambda b: b["shifts"] == [] == b["unresolvable"]),
    post("levelled: one too many", LEVEL, {"resource_limits": {"mason": 1}}, 200, check=lambda b: b["unresolvable"]),
    post("levelled: unknown", f"{API}/{UNKNOWN}/level-resources", MASON, 404),
    post("levelled: by a viewer", LEVEL, MASON, 403, who="viewer"),
    post("previewed", PREVIEW, MASON, 200, check=lambda b: b["peak_after"]["mason"] <= 2.0 < b["peak_before"]["mason"]),
    post("previewed in pieces", PREVIEW, {**MASON, "splittable": [W_POUR, W_CURE]}, 200),
    post("previewed: nothing to hold", PREVIEW, {}, 200),
    post("previewed: foreign", f"{API}/{FOREIGN_PLAN}/level-preview", MASON, 404),
    post(
        "impact: a delay that moves the end",
        TIA,
        {"activities": DIAMOND, "impacted_activity_id": "C", "delay_days": 5},
        200,
        check=lambda b: b["delta_days"] == 2 and b["newly_critical_activity_ids"] == ["C"],
    ),
    post("impact: inside the float", TIA, {"activities": DIAMOND, "impacted_activity_id": "C", "delay_days": 1}, 200),
    post("impact: of no activity", TIA, {"activities": [], "impacted_activity_id": "C", "delay_days": 1}, 200),
    post(
        "impact: days under nothing",
        TIA,
        {"activities": [], "impacted_activity_id": "C", "delay_days": -1},
        422,
        by="python",
    ),
    post("value: under way", EVM, {"activities": EARNED, "today_workday": 3}, 200),
    post("value: all over", EVM, {"activities": EARNED, "today_workday": 30}, 200),
    post("value: nothing yet", EVM, {"activities": [], "today_workday": 0}, 200, check=lambda b: b["eac"] == "0.00"),
    post("value: no day", EVM, {"activities": []}, 422, by="python"),
    post("path: by predecessors", PATH, {"activities": CHAIN}, 200, check=lambda b: b["project_finish_workday"] == 8),
    post(
        "path: by dependencies",
        PATH,
        {
            "activities": CHAIN,
            "dependencies": [{"predecessor": "B", "successor": "C"}, {"predecessor": "X", "successor": "A"}],
        },
        200,
    ),
    post(
        "path: a circle",
        PATH,
        {"activities": [{"id": "A", "duration": 1, "predecessors": ["B"]}, {"id": "B", "predecessors": ["A"]}]},
        200,
    ),
    post("path: nothing", PATH, {"activities": []}, 200),
    post("path: days under nothing", PATH, {"activities": [{"id": "A", "duration": -1}]}, 422, by="python"),
    post("path: no permission", PATH, {"activities": []}, 403, who="nobody"),
    post(
        "computed",
        MOVE,
        None,
        200,
        {ACTIVITIES: 9},
        check=lambda b: b["num_activities"] == 9 and b["project_duration_days"] == 10,
    ),
    post("computed, twice", MOVE, None, 200, {ACTIVITIES: 9}, again=200),
    post("computed: unknown", f"{API}/{UNKNOWN}/compute-cpm", None, 404),
    post("computed: foreign", f"{API}/{FOREIGN_PLAN}/compute-cpm", None, 404),
    post("computed: by a viewer", MOVE, None, 403, who="viewer"),
    post("moved", DELTA, SENT, 200, {DELTAS: 3}, check=lambda b: b["delayed_tasks"] == 1 and b["total_tasks"] == 3),
    post("moved: nothing sent", DELTA, [], 200, {DELTAS: 3}),
    post("moved, twice", DELTA, SENT, 200, {DELTAS: 6, DELTAS.replace("INSERT", "DELETE"): 3}, again=200),
    post("moved: unknown baseline", f"{API}/baselines/{UNKNOWN}/delta", [], 404),
    post("moved: foreign baseline", f"{API}/baselines/{FOREIGN_KEPT}/delta", [], 404),
    *(
        Case(f"cut by {mode}", f"{CUT}?mode={mode}", check=lambda body: len(body["windows"]) > 0)
        for mode in ("snapshot", "month", "quarter")
    ),
    Case("cut, no mode", CUT, check=lambda body: body["mode"] == "snapshot"),
    Case("cut by nothing", f"{CUT}?mode=year", expect=422, by="python"),
    Case("cut: no schedule", f"{API}/delay-analyses/{BARE}/windows/preview", expect=422),
    Case("cut: someone else's", f"{API}/delay-analyses/{FOREIGN_ANALYSIS}/windows/preview", expect=404),
    Case("cut: unknown", f"{API}/delay-analyses/{UNKNOWN}/windows/preview", expect=404),
]


CHECKED = f"{API}/delay-analyses/{W_CUT}/validation"
W_LOOP, W_SOUND = W.format(96), W.format(97)


async def fragments(world: World) -> None:
    """One event that closes a circle of links and one that only lengthens an activity."""
    step = [{"id": "N", "duration": 1, "predecessors": [[W_POUR, "FS", 0]]}]
    back = [{"successor_id": W_DIG, "pred_id": "N", "op": "add"}]
    for key, code, mode, new, rewires, day, minutes in (
        (W_LOOP, "loop", "insert_after", step, back, 9999, 1),
        (W_SOUND, "", "lengthen_activity", [], [], 0, 2),
    ):
        await world.add(
            PREFIX + "delay_event", id=key, analysis_id=W_CUT, code=code, title="Frost", responsibility="neutral",
            start_workday=day, created_at=START + timedelta(minutes=minutes),
        )  # fmt: skip
        await world.add(
            PREFIX + "fragnet", delay_event_id=key, insert_mode=mode, insert_at_activity_ref=W_DIG,
            added_duration_days=1, fragnet_activities=json.dumps(new), rewires=json.dumps(rewires),
        )  # fmt: skip


CHECKS = [
    Case("checks: no events", CHECKED, check=lambda body: len(body["results"]) == 1),
    Case("checks: a circle of links", CHECKED, before=fragments, check=lambda body: body["failed"] >= 1),
    Case("checks: no schedule", f"{API}/delay-analyses/{ANALYSIS}/validation"),
    Case("checks: empty", f"{API}/delay-analyses/{BARE}/validation"),
    Case("checks: someone else's", f"{API}/delay-analyses/{FOREIGN_ANALYSIS}/validation", expect=404),
    Case("checks: unknown", f"{API}/delay-analyses/{UNKNOWN}/validation", expect=404),
    *changed_rules("schedule_delay", CHECKED),
]


QUALITY = f"{API}/{W_SCHEDULE}/schedule-quality"
#: The path goes from one activity to the next as the table gives them, and nobody asks for an order.
UNORDERED = {f"POST {API}/{{schedule_id}}/compute-cpm"}
#: The quantity may be left out, so a form is a body without it.
FORMS = {f"POST {API}/commitments/{{cid}}/complete": 200}


async def add_link(world: World, before: str, after: str, kind: str, lag: int) -> None:
    await world.add(
        "oe_schedule_relationship", schedule_id=W_SCHEDULE, predecessor_id=before, successor_id=after,
        relationship_type=kind, lag_days=lag, metadata="{}",
    )  # fmt: skip


async def quality_findings(world: World) -> None:
    """A long lag, a lead and a hard date, which the log reports."""
    await world.db.execute("UPDATE oe_schedule_activity SET constraint_type = 'must_start_on' WHERE id = $1", W_DIG)
    await add_link(world, W_POUR, W_CURE, "FF", -1)
    await world.db.execute(
        "UPDATE oe_schedule_relationship SET relationship_type = 'SF', lag_days = 12"
        " WHERE predecessor_id = $1 AND successor_id = $2", W_DIG, W_CURE,
    )  # fmt: skip


async def quality_circle(world: World) -> None:
    await add_link(world, W_CURE, W_DIG, "FS", 0)


def quality(name: str, path: str = QUALITY, expect: int = 200, **how: Any) -> Case:
    return Case(f"quality: {name}", path, method="POST", expect=expect, **how)


QUALITIES = [
    quality("as linked"),
    quality("lags and a hard date", before=quality_findings, check=lambda body: len(body["qa_log"]) > 3),
    quality("a team member", who="manager"),
    quality("unknown schedule", f"{API}/{UNKNOWN}/schedule-quality", 404),
    quality("someone else's", f"{API}/{FOREIGN_PLAN}/schedule-quality", 404),
    quality("a circle of links", expect=422, before=quality_circle),
]
def signal(name: str, path: str, expect: int = 200, leaves: dict[str, int] | None = None, **how: Any) -> Case:
    how.setdefault("who", "manager")
    how.setdefault("by", "rust" if expect in (200, 201) else "python")
    return Case(name, f"{API}/{path}", method="POST", expect=expect, leaves=leaves or {}, **how)


PULLED = {f"UPDATE {PREFIX}phase_plan": 1}
CLEARED = {f"UPDATE {PREFIX}constraint": 1}
MOVED = {f"UPDATE {PREFIX}commitment": 1}
MISSED = MOVED | {f"INSERT {PREFIX}rnc": 1}
TOLD = {"INSERT oe_integrations_delivery": 1, "UPDATE oe_integrations_delivery": 1}
SHUT = {f"UPDATE {PREFIX}weekly_plan": 1, "INSERT oe_activity_log": 1}
KEPT_AS = {f"INSERT {PREFIX}baseline": 1}
WHY = {"commitment_id": UNKNOWN, "category": "material", "description": "  Beton fehlt  "}
SHOT = {"master_schedule_id": S_MASTER, "name": "Stand März"}
GERMAN = {"Accept-Language": "de"}

SIGNALS = [
    signal("pull a phase", f"phase-plans/{W_PLANNING}/pull", leaves=PULLED),
    signal("pull a pulled phase", f"phase-plans/{W_PULLED}/pull"),
    signal("pull a completed phase", f"phase-plans/{W_DONE}/pull", 400),
    signal("pull an unknown phase", f"phase-plans/{UNKNOWN}/pull", 404),
    signal("pull a foreign phase", f"phase-plans/{PHASE}/pull", 404),
    signal("pull a phase by a viewer", f"phase-plans/{W_PLANNING}/pull", 403, who="viewer"),
    signal("pull a phase at once", f"phase-plans/{W_PLANNING}/pull", leaves=PULLED, together=3, python_repeats=True),
    signal("clear a constraint", f"constraints/{S_OPEN}/clear", leaves=CLEARED, again=200),
    signal("clear a cleared constraint", f"constraints/{S_CLEARED}/clear"),
    signal("clear a stuck constraint", f"constraints/{S_STUCK}/clear", 400),
    signal("clear a stuck constraint, German", f"constraints/{S_STUCK}/clear", 400, headers=GERMAN),
    signal("clear a foreign constraint", f"constraints/{HELD}/clear", 404),
    signal("commit a promise", f"commitments/{S_PLANNED}/commit", leaves=MOVED, again=200),
    signal("commit a committed promise", f"commitments/{S_RUNNING}/commit"),
    signal("commit a blocked promise", f"commitments/{S_BLOCKED}/commit", 409),
    signal("commit a kept promise", f"commitments/{S_KEPT}/commit", 400),
    signal("commit a foreign promise", f"commitments/{PROMISE}/commit", 404),
    signal("complete a promise", f"commitments/{S_RUNNING}/complete", leaves=MOVED, body={"actual_qty": "12.5"}),
    signal("complete a promise, no quantity", f"commitments/{S_RUNNING}/complete", leaves=MOVED, body={}),
    signal("complete a promise with a word", f"commitments/{S_RUNNING}/complete", leaves=MOVED, by="python",
           body={"actual_qty": "viel"}),  # fmt: skip
    signal("complete a promise with an aim", f"commitments/{S_AIMED}/complete", leaves=MOVED, by="python",
           expect=0, body={}),  # fmt: skip
    signal("complete a planned promise", f"commitments/{S_PLANNED}/complete", 400, body={}),
    signal("miss a promise", f"commitments/{S_RUNNING}/miss", leaves=MISSED, body=WHY, again=200),
    signal("miss a missed promise without a reason", f"commitments/{S_LOST}/miss", leaves=MISSED,
           body=WHY),  # fmt: skip
    signal("miss a kept promise", f"commitments/{S_KEPT}/miss", 400, body=WHY),
    signal("miss a promise for no reason", f"commitments/{S_RUNNING}/miss", 422, body={"commitment_id": UNKNOWN}),
    signal("close a week", f"weekly-work-plans/{S_CLOSING}/close", leaves=SHUT, again=200),
    signal("close a committed week", f"weekly-work-plans/{S_WEEK}/close", leaves=SHUT),
    signal("close a closed week", f"weekly-work-plans/{S_CLOSED}/close"),
    signal("close a draft week", f"weekly-work-plans/{S_DRAFT}/close", 400),
    signal("close a week by a viewer", f"weekly-work-plans/{S_CLOSING}/close", 403, who="viewer"),
    signal("keep a baseline", "baselines/", 201, KEPT_AS, body=SHOT),
    signal("capture a baseline", "baselines/capture", 201, KEPT_AS, body=SHOT | {"snapshot": [{"task": "a", "n": 1}]}),
    signal("capture a baseline with a fraction", "baselines/capture", 201, KEPT_AS, by="python",
           body=SHOT | {"snapshot": [{"task": "a", "n": 1.5}]}),  # fmt: skip
    signal("capture a baseline by name", "baselines/capture", 201, KEPT_AS, body=SHOT | {"snapshot": {"a": None}}),
    signal("a baseline of an unknown programme", "baselines/", 404, body=SHOT | {"master_schedule_id": UNKNOWN}),
    signal("a baseline of a foreign programme", "baselines/", 404, body=SHOT | {"master_schedule_id": MASTER}),
    signal("a baseline without a name", "baselines/", 422, body=SHOT | {"name": "   "}),
    signal("a baseline by a viewer", "baselines/", 403, who="viewer", body=SHOT),
    signal("line of balance", f"takt-schedules/{W_TAKT}/compute-lob", leaves=TOLD),
    signal("line of balance of the charted takt", f"takt-schedules/{TAKT}/compute-lob", leaves=TOLD),
    signal("line of balance of nothing", f"takt-schedules/{W_TAKT2}/compute-lob", leaves=TOLD),
    signal("line of balance of a foreign takt", f"takt-schedules/{FOREIGN_TAKT}/compute-lob", 404),
    signal("line of balance by a viewer", f"takt-schedules/{W_TAKT}/compute-lob", 403, who="viewer"),
]


CASES = [
    *PATHS_CASES,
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
    Case("dashboard of a programme", f"{API}/master-schedules/{BOARD}/dashboard"),
    Case("dashboard of no programme", f"{API}/master-schedules/{ID.format(40)}/dashboard", expect=404, by="python"),
    Case("dashboard of someone else's programme", f"{API}/master-schedules/{MASTER}/dashboard", expect=404),
    Case("ready", f"{API}/look-aheads/{BOARD_AHEAD}/readiness", check=lambda b: len(b) > 1),
    Case("ready of no window", f"{API}/look-aheads/{ID.format(40)}/readiness", expect=404, by="python"),
    Case("ready of someone else's window", f"{API}/look-aheads/{AHEAD}/readiness", expect=404),
    Case("dashboard, someone else's", f"{API}/dashboard/project/{{foreign}}", expect=404),
    Case("trend", f"{DASHBOARD}/ppc-trend", check=lambda body: len(body) >= 5),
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
    Case("delay analyses", f"{API}/delay-analyses?project_id={{shared}}",
         check=lambda body: {ANALYSIS, BARE} <= {row["id"] for row in body}),  # fmt: skip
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
    *patched(),
    *MOVES,
    *DELAYS,
    *CHECKS,
    *QUALITIES,
    *SIGNALS,
]

# Rust words these refusals itself, and both sides answer an id that is none with 400.
BY_RUST = {
    "pull a completed phase", "pull an unknown phase", "pull a foreign phase", "clear a stuck constraint",
    "clear a stuck constraint, German", "a baseline of a foreign programme",
    "clear a foreign constraint", "commit a kept promise", "commit a foreign promise", "complete a planned promise",
    "miss a kept promise", "close a draft week", "a baseline of an unknown programme",
    "line of balance of a foreign takt",
}  # fmt: skip


def answered(case: Case) -> Case:
    if case.name in BY_RUST:
        return replace(case, by="rust")
    if case.name == "a phase that is no id" or case.name.endswith((": no id", "trade that is no id")):
        return replace(case, expect=400)
    if case.name == "dashboard of no programme":
        return replace(case, expect=200, by="rust")
    return case


CASES = [answered(case) for case in CASES]

