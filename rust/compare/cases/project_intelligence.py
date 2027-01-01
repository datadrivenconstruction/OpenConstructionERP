"""The live forecast of a project from its snapshot, schedule and risk register."""

from kit import Case, World

TABLES: list[str] = []
ID = "9f1c0000-0000-4000-8020-0000000000{:02}"
SNAPSHOT, SCHEDULE, BASELINE, RISK = (ID.format(i) for i in range(4))
ACTIVITIES = (("2026-01-01", "2026-03-01", "100"), ("2026-02-01", "2026-08-01", "25"))
FORECAST = "/api/v1/project_intelligence/{}/forecast"
PLACES = ("{mine}", "{shared}", "{own}", "{company}", "{foreign}", "{archived}", "{plain}")
MOMENTS = {FORECAST.format(place): "generated_at" for place in PLACES}
APART = "9f1c0000-0000-4000-8020-000000000099"


async def seed(world: World) -> None:
    return None


async def arrive(world: World) -> None:
    """A project behind its plan, over its budget and with one open risk."""
    await leave(world)
    world.objects["plain"] = world.projects["shared"]
    # Money without a currency is a finding, and other modules have plans in the shared projects.
    await world.project_apart(APART)
    await world.db.execute("UPDATE oe_projects_project SET currency = 'EUR' WHERE id = $1", APART)
    project = APART
    await world.fill(
        "oe_finance_evm_snapshot",
        id=SNAPSHOT,
        project_id=project,
        snapshot_date="2026-04-01",
        bac="100000",
        pv="50000",
        ev="40000",
        ac="47000.25",
    )
    await world.fill(
        "oe_schedule_schedule",
        id=SCHEDULE,
        project_id=project,
        name="Forecast plan",
        start_date="2026-01-01",
        end_date="2026-09-30",
        data_date="2026-04-01",
    )
    for i, (start, end, progress) in enumerate(ACTIVITIES, 10):
        await world.fill(
            "oe_schedule_activity",
            id=ID.format(i),
            schedule_id=SCHEDULE,
            name=f"Activity {i}",
            start_date=start,
            end_date=end,
            progress_pct=progress,
        )
    await world.fill(
        "oe_schedule_baseline",
        id=BASELINE,
        schedule_id=SCHEDULE,
        project_id=project,
        name="Agreed",
        baseline_date="2026-10-15",
    )
    await world.fill(
        "oe_risk_register",
        id=RISK,
        project_id=project,
        code="R-1",
        title="Ground water",
        impact_severity="high",
        status="identified",
        mitigation_strategy="",
    )


async def leave(world: World) -> None:
    await world.db.execute("DELETE FROM oe_finance_evm_snapshot WHERE id = $1", SNAPSHOT)
    await world.db.execute("DELETE FROM oe_schedule_baseline WHERE id = $1", BASELINE)
    await world.db.execute("DELETE FROM oe_schedule_schedule WHERE id = $1", SCHEDULE)
    await world.db.execute("DELETE FROM oe_risk_register WHERE id = $1", RISK)
    await world.clear_apart(APART)


EMPTY = [Case("no forecast data", FORECAST.format("{mine}"))]
CASES = [
    Case("a forecast with every section", FORECAST.format("{shared}"), check=lambda b: b["risk"]["band"] != ""),
    Case("a forecast of a project with no data", FORECAST.format("{plain}")),
    Case("the forecast of a stranger", FORECAST.format("{shared}"), who="stranger", expect=404),
]
