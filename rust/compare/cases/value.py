"""Value: the hours given back on a project, by each axis."""

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from kit import Case, World

ROOT = "/api/v1/value/"
HOURS = ROOT + "projects/{shared}/hours-saved"
SUMMARY, CHECKLIST = ROOT + "projects/{}/summary", ROOT + "projects/{}/adoption-checklist"
PORTFOLIO, BENCHMARK, FACTORS = ROOT + "portfolio/summary", ROOT + "adoption-benchmark", ROOT + "admin/time-factors"

ID = "7a1e0000-0000-4000-8000-{:012}"
#: One project that uses the platform and one that hardly does, both only while these cases run.
KEEN, SLOW = ID.format(900), ID.format(901)
VARIATION, CHANGE, MOC = "oe_variations_order", "oe_changeorders_order", "oe_moc_entry"
NOTICE, REQUEST, BACK = "oe_variations_notice", "oe_variations_request", "oe_cost_recovery_back_charge"
#: The registers whose open entries grow older between two answers.
REGISTERS = (CHANGE, NOTICE, REQUEST, VARIATION, MOC)
ROUTE, STARTED, AGENT = "oe_approval_routes_route", "oe_approval_routes_instance", "oe_ai_agents_run"
BILL, MEASURED = "oe_boq_boq", "oe_takeoff_measurement"
#: Number, table, state while closed, state while open, age while open, other columns. An age counts in
#: steps of 8.64 seconds, the fourth decimal of a day.
ENTRIES: tuple[tuple[int, str, str, str, int, dict[str, Any]], ...] = (
    (1, VARIATION, "completed", " Issued ", 1000, {"final_cost_impact": "1000.10", "final_schedule_days": 5}),
    (2, VARIATION, "completed", "completed", 0, {"final_cost_impact": "-200.05", "final_schedule_days": -2}),
    (3, VARIATION, "cancelled", "draft", 2000, {"final_cost_impact": "999"}),
    (4, VARIATION, "completed", "in_progress", 3000, {"final_cost_impact": "50", "currency": "USD"}),
    (5, VARIATION, "completed", "ISSUED", 2000, {"final_cost_impact": "10", "currency": ""}),
    (6, CHANGE, "executed", "executed", 0, {"cost_impact": "300", "metadata": {"variation_order_id": ID.format(1)}}),
    (7, CHANGE, "executed", "executed", 0, {"cost_impact": "40", "metadata": {"variation_order_id": ID.format(3)}}),
    (8, CHANGE, "rejected", "submitted", 1000, {"cost_impact": "1", "ball_in_court": None}),
    (9, CHANGE, "executed", "APPROVED", 3000, {"cost_impact": "7.77", "currency": "CHF", "schedule_impact_days": 3}),
    (10, NOTICE, "responded", "issued", 50000, {}),
    (11, REQUEST, "approved", "draft", 60000, {}),
    (12, MOC, "declined", "proposed", 70000, {}),
)
#: Amount, share, currency, state, recovered.
CHARGES = (
    ("1000.01", "0.3333", "EUR", "open", "100"),
    ("100", "1", "EUR", "recovered", "250"),
    ("60", "1", "EUR", "waived", "10"),
    ("-50", "1", "EUR", "open", "5"),
    ("80", "0.5", "USD", "absorbed", "0"),
    ("0", "1", "", "open", "0"),
)
#: What the registers of the other modules held before these cases.
found: dict[str, list[tuple[str, str]]] = {}

TABLES = ["oe_activity_log", "oe_value_time_factor"]
# Around the turn of a year, where the week of a day belongs to another year than the day.
TIMES = ("2025-12-29T00:00:00", "2025-12-31T23:59:59", "2026-01-01T00:00:00", "2026-03-15T12:00:00")
DONE = (
    ("rfi", "rfi_answered", 7),
    ("changeorders", "change_order_logged", 3),
    ("claims_evidence", "evidence_pack_assembled", 1),
    ("takeoff", "takeoff_parsed", 1),
    ("own", "tuned_only", 2),
    ("unknown", "nothing_saved", 4),
    (None, "no_module", 2),
)


async def seed(world: World) -> None:
    project = world.projects["shared"]
    actors = (world.people["ann"], world.people["ben"], None)
    n = 0
    for module, action, times in DONE:
        for _ in range(times):
            moment = datetime.fromisoformat(TIMES[n % 4]).replace(tzinfo=UTC) + timedelta(microseconds=n)
            # Some rows name the project as their parent, some as the entity itself.
            await world.add(
                "oe_activity_log",
                entity_type="rfi",
                entity_id=project if n % 5 == 0 else f"row-{n}",
                parent_entity_type="project",
                parent_entity_id=None if n % 5 == 0 else project,
                module=module,
                action=action,
                actor_id=actors[n % 3],
                created_at=moment,
                updated_at=moment,
            )
            n += 1
    for who, module, action, minutes in (
        ("admin", "rfi", "rfi_answered", Decimal("12.50")),
        ("admin", "own", "tuned_only", Decimal("0.00")),
        ("ann", "rfi", "rfi_answered", Decimal("7.25")),
        ("ann", "own", "tuned_only", Decimal("90.00")),
        ("ann", "takeoff", "takeoff_parsed", Decimal("0.00")),
    ):
        await world.add(
            "oe_value_time_factor", tenant_id=world.people[who], module=module, action=action, minutes=minutes
        )


def member(project: str) -> str:
    return f"SELECT id FROM oe_teams_team WHERE project_id = '{project}'"


async def arrive(world: World) -> None:
    for name, project in (("keen", KEEN), ("slow", SLOW)):
        await world.project_apart(project)
        world.objects[f"value_{name}"] = world.objects.pop("shared")
        team = await world.db.fetchval(member(project))
        await world.add("oe_teams_membership", team_id=team, user_id=world.people["stranger"], role="member")
    for table in REGISTERS:
        found[table] = [(row["status"], row["id"]) for row in await world.db.fetch(f"SELECT id, status FROM {table}")]
        await world.db.execute(f"UPDATE {table} SET status = 'closed'")
    for number, table, state, _, _, more in ENTRIES:
        project = SLOW if table in (NOTICE, REQUEST, MOC) else KEEN
        values: dict[str, Any] = {"code": f"VAL-{number}", "title": "x", "metadata": {}, **more}
        if project == KEEN:
            values = {"currency": "EUR", "ball_in_court": world.people["ann"], **values}
        for key, value in values.items():
            if key.endswith("cost_impact"):
                values[key] = Decimal(value)
        values["metadata"] = json.dumps(values["metadata"])
        await world.fill(table, id=ID.format(number), project_id=project, status=state, **values)
    for amount, share, currency, state, recovered in CHARGES:
        await world.fill(
            BACK, project_id=KEEN, gross_amount=Decimal(amount), chargeable_pct=Decimal(share), currency=currency,
            status=state, recovered_amount=Decimal(recovered),
        )  # fmt: skip
    await world.fill(
        BACK, project_id=SLOW, gross_amount=Decimal(9), chargeable_pct=Decimal(1), currency="EUR", status="open"
    )
    logged = (("rfi", "rfi_answered", 30), ("claims_evidence", "evidence_pack_assembled", 2), ("own", "unknown", 9))
    for module, action, times in logged:
        for number in range(times):
            await world.add(
                "oe_activity_log",
                entity_type="rfi",
                entity_id=KEEN if number % 3 == 0 else "x",
                parent_entity_type="project",
                parent_entity_id=None if number % 3 == 0 else KEEN,
                module=module,
                action=action,
            )
    route = await world.fill(ROUTE, name="x", project_id=KEEN)
    await world.fill(STARTED, route_id=route)
    await world.fill(BILL, project_id=KEEN)
    await world.fill(MEASURED, project_id=KEEN)
    await world.fill(AGENT, project_id=KEEN, user_id=world.people["ann"], trust=json.dumps({"actual_outcome": "ok"}))
    await world.fill(AGENT, project_id=SLOW, user_id=world.people["ann"], trust=json.dumps({"actual_outcome": None}))


async def leave(world: World) -> None:
    await world.db.execute("DELETE FROM oe_activity_log WHERE $1 IN (parent_entity_id, entity_id)", KEEN)
    await world.db.execute(
        f"DELETE FROM {STARTED} WHERE route_id IN (SELECT id FROM {ROUTE} WHERE project_id = $1)", KEEN
    )
    for project in (KEEN, SLOW):
        await world.clear_apart(project, *REGISTERS, BACK, ROUTE, BILL, MEASURED, AGENT)
    for table, rows in found.items():
        await world.db.executemany(f"UPDATE {table} SET status = $1 WHERE id = $2", rows)


async def reopen(world: World) -> None:
    """The entries as they are while work goes on, and of an age that both servers round alike."""
    now = datetime.now(UTC)
    for number, table, _, state, age, _ in ENTRIES:
        await world.db.execute(
            f"UPDATE {table} SET status = $1, created_at = $2 WHERE id = $3",
            state,
            now - timedelta(seconds=8.64 * age),
            ID.format(number),
        )


async def close(world: World) -> None:
    for number, table, state, *_ in ENTRIES:
        await world.db.execute(f"UPDATE {table} SET status = $1 WHERE id = $2", state, ID.format(number))


def euros(body: Any) -> bool:
    row = body["by_currency"][0]
    return (row["currency"], row["overrun_exposure_managed"], body["impact_count"]) == ("EUR", "840.05", 6)


def ages(body: Any) -> bool:
    row = body["comparisons"][2]
    return (row["high_mean"], row["low_mean"], row["delta"], row["favours_high"]) == (0.2, 6.0, -5.8, True)


def score(points: int, steps: int):  # noqa: ANN201
    return lambda body: (body["adoption_score"], len(body["steps"])) == (points, steps)


EMPTY = [
    Case("summary, nothing done", SUMMARY.format("{shared}"), check=lambda b: b["by_currency"] == []),
    Case("portfolio, no project", PORTFOLIO, who="stranger", check=lambda b: b["primary_currency"] == ""),
    Case("benchmark, no project", BENCHMARK, who="stranger", check=lambda b: b["project_scores"] == []),
    Case("checklist, nothing done", CHECKLIST.format("{shared}")),
    Case("factors, none of their own", FACTORS, who="admin", check=lambda b: len(b["factors"]) == 9),
    Case("hours, nothing done", HOURS, check=lambda b: b["total_hours"] == "0.00"),
]

CASES = [
    # While entries are open their age is part of the benchmark, so it is asked for right after the hook.
    Case("summary", SUMMARY.format("{value_keen}"), before=reopen, check=euros),
    Case("summary, viewer", SUMMARY.format("{value_keen}"), who="viewer", check=euros),
    Case("portfolio of two", PORTFOLIO, who="stranger", check=euros),
    Case("portfolio", PORTFOLIO),
    Case("portfolio, everything", PORTFOLIO, who="admin"),
    Case("benchmark with ages", BENCHMARK, who="stranger", before=reopen, check=ages),
    Case("benchmark", BENCHMARK, before=close),
    Case("benchmark, everything", BENCHMARK, who="admin"),
    Case("benchmark of one with no open entry", BENCHMARK, who="stranger", check=lambda b: b["high_count"] == 1),
    Case("summary, closed", SUMMARY.format("{value_keen}"), check=euros),
    Case("summary, hardly used", SUMMARY.format("{value_slow}")),
    Case("summary, empty project", SUMMARY.format("{mine}")),
    Case("summary, foreign project", SUMMARY.format("{foreign}"), expect=404),
    Case("summary, stranger", SUMMARY.format("{shared}"), who="stranger", expect=404),
    Case("summary, unknown project", SUMMARY.format("{none}"), expect=404),
    Case("checklist", CHECKLIST.format("{value_keen}"), check=score(90, 9)),
    Case("checklist, hardly used", CHECKLIST.format("{value_slow}"), check=score(20, 9)),
    *(
        Case(f"checklist for {role!r}", CHECKLIST.format("{value_keen}") + "?role=" + role)
        for role in ("manager", "estimator", "field", "reviewer", "Manager", "", "other%20%C3%BC")
    ),
    Case("checklist, stranger", CHECKLIST.format("{shared}"), who="stranger", expect=404),
    Case("factors", FACTORS, who="admin", check=lambda b: sum(row["is_override"] for row in b["factors"]) == 2),
    Case("factors of another tenant", FACTORS, who="superuser", check=lambda b: len(b["factors"]) == 9),
    Case("factors, no administrator", FACTORS, who="manager", expect=403),
    Case("hours", HOURS, check=lambda b: b["event_count"] == 20 and len(b["buckets"]) == 7),
    Case("hours by feature", HOURS + "?by=feature"),
    Case("hours by user", HOURS + "?by=user", check=lambda b: len(b["buckets"]) == 3),
    Case("hours by user, ben", HOURS + "?by=user", who="viewer"),
    Case("hours by project", HOURS + "?by=project", check=lambda b: len(b["buckets"]) == 1),
    Case("hours by week", HOURS + "?by=period", check=lambda b: any(x["key"] == "2026-W01" for x in b["buckets"])),
    Case("hours by week, asked", HOURS + "?by=period&period=week"),
    Case("hours by month", HOURS + "?by=period&period=month", check=lambda b: len(b["buckets"]) == 3),
    Case("hours by an unknown period", HOURS + "?by=period&period=day"),
    Case("hours by an unknown axis", HOURS + "?by=nope&period=month", check=lambda b: b["by"] == "feature"),
    Case("hours, empty project", ROOT + "projects/{mine}/hours-saved", check=lambda b: b["total_hours"] == "0.00"),
    Case("hours, foreign project", ROOT + "projects/{foreign}/hours-saved", expect=404),
    Case("hours, unknown project", ROOT + "projects/{none}/hours-saved", expect=404),
]
