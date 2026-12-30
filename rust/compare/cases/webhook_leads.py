"""Lead webhooks: the generated sources and deliveries, mappings, and who sees which source."""

from datetime import UTC, datetime, timedelta

from generated.webhook_leads import CASES as WRITTEN
from generated.webhook_leads import ROWS
from kit import Case, World, put

ROOT = "/api/v1/webhook-leads/"
SOURCES, LOGS = ROOT + "sources/", ROOT + "logs/"
ONE = SOURCES + "{src_shared}"
MAPPINGS, TIME_MAP, IMPORTS = ONE + "/mappings/", ONE + "/time-map/", ONE + "/time-imports/"

TABLES = [
    "oe_webhook_leads_time_ref",
    "oe_webhook_leads_time_map",
    "oe_webhook_leads_mapping",
    "oe_webhook_leads_log",
    "oe_webhook_leads_source",
]


async def seed(world: World) -> None:
    await put(world, ROWS)
    start = datetime(2026, 3, 1, 8, 0, 0, 450000, tzinfo=UTC)
    ticks = iter(range(1, 1000))

    async def add(table: str, **values: object) -> str:
        moment = start + timedelta(seconds=next(ticks))
        return await world.add(table, created_at=moment, updated_at=moment, **values)

    async def source(name: str, project: str | None, maker: str | None) -> str:
        made = await add(
            "oe_webhook_leads_source",
            name=f"Quelle Ü {name}",
            slug=f"case-{name}",
            project_id=world.projects[project] if project else None,
            created_by=world.people[maker] if maker else None,
        )
        world.objects[f"src_{name}"] = made
        await add(
            "oe_webhook_leads_log",
            source_id=made,
            source_slug=f"case-{name}",
            received_at=None,
            status="accepted",
            http_status=201,
            payload='{"name": "Ünï", "n": 1}',
        )
        return made

    shared = await source("shared", "shared", None)
    await source("foreign", "foreign", "ben")
    await source("mine", None, "ann")
    await source("loose", None, None)
    for i in range(3):
        await add(
            "oe_webhook_leads_mapping",
            source_id=shared,
            target_field=f"field_{i}",
            source_path=f"$.a.{i}",
            transform=None if i else "lower",
            required=i == 1,
        )
    await add("oe_webhook_leads_time_map", source_id=shared, field_map='{"hours": "$.h", "ü": [1]}')
    for i in range(3):
        await add(
            "oe_webhook_leads_time_ref",
            source_id=shared,
            external_id=f"ext-{i}",
            timesheet_id=world.people["ann"],
            line_id=None if i else world.people["ben"],
        )


def guarded(label: str, path: str) -> list[Case]:
    return [
        Case(label, path),
        Case(f"{label}, administrator", path, who="admin"),
        Case(f"{label}, stranger", path, who="stranger", expect=404, by="python"),
        Case(f"{label}, unknown source", path.replace("{src_shared}", "{none}"), expect=404, by="python"),
        Case(f"{label}, no permission", path, who="nobody", expect=403),
        Case(f"{label}, no token", path, who=None, expect=401),
    ]


EMPTY = [Case("sources, no rows", SOURCES), Case("logs, no rows", LOGS)]

CASES = [
    *WRITTEN,
    *guarded("one source", ONE),
    *guarded("mappings", MAPPINGS),
    *guarded("time map", TIME_MAP),
    *guarded("time imports", IMPORTS),
    Case("own source without a project", SOURCES + "{src_mine}"),
    Case("source of a foreign project", SOURCES + "{src_foreign}", expect=404, by="python"),
    Case("source of nobody", SOURCES + "{src_loose}", expect=404, by="python"),
    Case("source of nobody, administrator", SOURCES + "{src_loose}", who="admin"),
    Case("no time map filed", SOURCES + "{src_mine}/time-map/", expect=404, by="python"),
    Case("no mappings", SOURCES + "{src_mine}/mappings/", check=lambda b: b == []),
    Case("time imports, one page", IMPORTS + "?limit=1&offset=1", check=lambda b: b["total"] == 3),
    Case("time imports, limit too high", IMPORTS + "?limit=201", expect=422, by="python"),
    Case("logs of a source", LOGS + "?source_id={src_shared}", check=lambda b: len(b) == 1),
    Case("logs of a hidden source", LOGS + "?source_id={src_foreign}", check=lambda b: b == []),
    Case("logs of a hidden source, administrator", LOGS + "?source_id={src_foreign}", who="admin"),
    Case("logs accepted", LOGS + "?status=accepted", check=lambda b: len(b) == 2),
    Case("logs of an empty status", LOGS + "?status=", check=lambda b: b == []),
]
