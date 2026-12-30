"""Reporting: the generated figures and reports, and the templates."""

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta

from generated.reporting import CASES as WRITTEN
from generated.reporting import ROWS
from kit import Case, World, put

ROOT = "/api/v1/reporting/"
TEMPLATES, SCHEDULED = ROOT + "templates/", ROOT + "templates/scheduled/"

TABLES = ["oe_reporting_kpi_snapshot", "oe_reporting_generated", "oe_reporting_template"]


async def seed(world: World) -> None:
    await put(world, ROWS)
    start = datetime(2026, 3, 1, 8, 0, 0, 120000, tzinfo=UTC)
    # Far ahead: the scheduler of Python moves on a schedule that is due.
    scopes = (None, "shared", "mine", "own", "foreign", "archived", None)
    for i, scope in enumerate(scopes):
        await world.add(
            "oe_reporting_template",
            name=f"{7 - i} Bericht Ü",
            name_translations=(None, json.dumps({"de": "Bericht"}), "{}", "null")[i % 4],
            report_type="cost_report",
            description=None if i % 2 else "",
            template_data=json.dumps({"sections": ["a"], "n": i}),
            is_system=i == 0,
            created_by=None if i % 2 else world.people["ann"],
            metadata="{}",
            schedule_cron=None if i == 6 else "0 8 * * 1",
            recipients=json.dumps(["a@example.test"] if i % 2 else []),
            is_scheduled=i != 6,
            last_run_at=None if i % 2 else "2026-03-01T08:00:00",
            next_run_at=None if i % 3 == 0 else f"2099-04-0{i}T08:00:00",
            project_id_scope=world.projects[scope] if scope else None,
            created_at=start + timedelta(seconds=i),
            updated_at=start + timedelta(seconds=i),
        )


def ours(case: Case) -> Case:
    """Rust refuses a foreign record itself, with the words Python uses."""
    return replace(case, by="rust") if case.name.endswith("a row of a foreign project") else case


EMPTY = [Case("templates, no rows", TEMPLATES), Case("scheduled, no rows", SCHEDULED)]

CASES = [
    *map(ours, WRITTEN),
    Case("templates", TEMPLATES, check=lambda b: len(b) == 7),
    Case("templates, one page", TEMPLATES + "?limit=2&offset=1", check=lambda b: len(b) == 2),
    Case("templates, past the end", TEMPLATES + "?offset=99", check=lambda b: b == []),
    Case("templates, limit too high", TEMPLATES + "?limit=101", expect=422, by="python"),
    Case("templates, no permission", TEMPLATES, who="nobody", expect=403),
    Case("scheduled, someone's own", SCHEDULED, check=lambda b: len(b) == 2),
    Case("scheduled, owner of two", SCHEDULED, who="lead", check=lambda b: len(b) == 3),
    Case("scheduled, administrator", SCHEDULED, who="admin", check=lambda b: len(b) == 6),
    Case("scheduled, no token", SCHEDULED, who=None, expect=401),
]
