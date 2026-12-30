"""Dashboard: the counts beside the menu entries."""

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from kit import Case, World

TABLES = [
    "oe_finance_invoice",
    "oe_rfi_rfi",
    "oe_punchlist_item",
    "oe_ncr_ncr",
    "oe_tasks_task",
    "oe_tendering_package",
]
BADGES = "/api/v1/dashboard/nav-badges/"


async def fill(world: World, table: str) -> dict[str, Any]:
    """A plain value for every column that needs one."""
    rows = await world.db.fetch(
        "SELECT column_name, data_type FROM information_schema.columns WHERE table_name = $1 "
        "AND is_nullable = 'NO' AND column_default IS NULL",
        table,
    )
    plain = {"json": "{}", "jsonb": "{}", "boolean": False, "integer": 0, "numeric": 0}
    return {row["column_name"]: plain.get(row["data_type"], "") for row in rows}


def day(ahead: int) -> str:
    return (datetime.now(UTC).date() + timedelta(days=ahead)).isoformat()


async def seed(world: World) -> None:
    filled = {table: await fill(world, table) for table in TABLES}
    number = 0

    async def add(table: str, project: str, **values: Any) -> None:
        nonlocal number
        number += 1
        row = {name: value for name, value in filled[table].items() if name not in ("id", "created_at", "updated_at")}
        row |= {name: f"compare-{number}" for name in row if name.endswith("_number")}
        await world.add(table, **{**row, "project_id": world.projects[project], **values})

    for status in ("pending", "pending", "paid", "draft"):
        await add("oe_finance_invoice", "own", status=status)
    await add("oe_finance_invoice", "foreign", status="pending")
    for project, status in (("own", "open"), ("own", "draft"), ("company", "open"), ("archived", "open")):
        await add("oe_rfi_rfi", project, status=status, raised_by=world.people["lead"])
    for status in ("open", "in_progress", "closed"):
        await add("oe_punchlist_item", "own", status=status)
    for status in ("identified", "closed", "void"):
        await add("oe_ncr_ncr", "own", status=status)
    for who, status in (("lead", "open"), ("lead", "completed"), ("ben", "open"), (None, "open")):
        await add("oe_tasks_task", "own", status=status, responsible_id=who and world.people[who])
    for status, deadline in (
        ("draft", day(0)),
        ("issued", f" {day(2)}T17:00:00+02:00 "),
        ("open", day(3)),
        ("open", day(-1)),
        ("awarded", day(1)),
        ("open", "to be agreed"),
        ("open", ""),
        ("open", None),
    ):
        await add("oe_tendering_package", "own", status=status, deadline=deadline)
    await add("oe_tendering_package", "company", status="open", deadline=day(1))


def deadline(text: str) -> Callable[[World], Awaitable[None]]:
    async def change(world: World) -> None:
        await world.db.execute(
            "UPDATE oe_tendering_package SET deadline = $2 WHERE project_id = $1 AND name = ''",
            world.projects["company"],
            text,
        )

    return change


async def many(world: World) -> None:
    await deadline(day(1))(world)
    await world.db.execute(
        "INSERT INTO oe_tendering_package SELECT (jsonb_populate_record(p, jsonb_build_object("
        "'id', gen_random_uuid()::text, 'name', 'copy'))).* FROM oe_tendering_package p, generate_series(1, 501) "
        "WHERE p.project_id = $1 AND p.name = ''",
        world.projects["company"],
    )


async def leave(world: World) -> None:
    """Other modules list the tenders of this project."""
    await world.db.execute("DELETE FROM oe_tendering_package WHERE name = 'copy'")
    await deadline(day(1))(world)


def shows(**wanted: int):  # noqa: ANN201
    return lambda body: {route[1:]: badge["count"] for route, badge in body["badges"].items()} == wanted


EMPTY = [Case("nothing to count", BADGES, who="lead", check=lambda body: body == {"project_id": None, "badges": {}})]
CASES = [
    Case("all own projects", BADGES),
    Case(
        "all projects of an owner",
        BADGES,
        who="lead",
        check=shows(finance=2, rfi=2, punchlist=2, ncr=1, issues=5, tasks=1, tendering=3),
    ),
    Case(
        "all projects of the default company",
        BADGES,
        who="clerk",
        check=lambda body: body["badges"]["/finance"]["count"] == 3,
    ),
    Case("no project at all", BADGES, who="stranger", check=lambda body: body["badges"] == {}),
    Case("every project for an administrator", BADGES, who="admin"),
    Case("administrator by title", BADGES, who="superuser"),
    Case(
        "one project",
        BADGES + "?project_id={own}",
        who="lead",
        check=shows(finance=2, rfi=1, punchlist=2, ncr=1, issues=4, tasks=1, tendering=2),
    ),
    Case(
        "due today",
        BADGES + "?project_id={own}",
        who="lead",
        check=lambda body: (
            body["badges"]["/tendering"] == {"count": 2, "kind": "due", "tone": "danger", "due_in_days": 0}
        ),
    ),
    Case(
        "due tomorrow",
        BADGES + "?project_id={company}",
        who="lead",
        check=lambda body: body["badges"]["/tendering"]["due_in_days"] == 1,
    ),
    Case("archived project", BADGES + "?project_id={archived}", who="lead", check=shows(rfi=1, issues=1)),
    Case("team member", BADGES + "?project_id={shared}"),
    Case("administrator, one project", BADGES + "?project_id={own}", who="admin"),
    Case("someone else's project", BADGES + "?project_id={foreign}", who="stranger", expect=404),
    Case("unknown project", BADGES + "?project_id={unknown}", expect=404),
    Case("unknown project, administrator", BADGES + "?project_id={unknown}", who="admin", expect=404),
    Case("no token for a project", BADGES + "?project_id={foreign}", who=None, expect=401),
    Case("project id that is none", BADGES + "?project_id=x", expect=422, by="python"),
    Case("empty project id", BADGES + "?project_id=", expect=0, by="python"),
    *(
        Case(f"deadline {text!r}", BADGES + "?project_id={company}", who="lead", by=by, before=deadline(text))
        for text, by in (("", "rust"), ("offen", "rust"), ("2026-02-30", "python"), ("31.12.2026", "python"))
    ),
    Case("more deadlines than Python reads", BADGES + "?project_id={company}", who="lead", by="python", before=many),
]
