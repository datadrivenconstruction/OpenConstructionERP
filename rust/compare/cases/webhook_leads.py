"""Lead webhooks: the generated sources and deliveries, mappings, and who sees which source."""

from datetime import UTC, datetime, timedelta
from typing import Any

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
    for key, held in (("map_one", shared), ("map_hidden", world.objects["src_foreign"])):
        world.objects[key] = await add(
            "oe_webhook_leads_mapping", source_id=held, target_field="source", source_path="$.s", required=False
        )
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

SOURCE, MAPPING, FILED, LOG = (f"oe_webhook_leads_{name}" for name in ("source", "mapping", "time_map", "log"))
ADD = MAPPINGS
MAP = ROOT + "mappings/{map_one}"
HIDDEN_MAP = ROOT + "mappings/{map_hidden}"


def add(name: str, body: Any, expect: int = 201, path: str = ADD, **how: Any) -> Case:
    how.setdefault("leaves", {f"INSERT {MAPPING}": 1} if expect == 201 else {})
    return Case(name, path, method="POST", body=body, expect=expect, **how)


def change(name: str, body: Any, expect: int = 200, path: str = MAP, **how: Any) -> Case:
    how.setdefault("leaves", {f"UPDATE {MAPPING}": 1} if expect == 200 else {})
    return Case(name, path, method="PATCH", body=body, expect=expect, **how)


def delete(name: str, path: str, expect: int = 204, **how: Any) -> Case:
    how.setdefault("leaves", {})
    return Case(name, path, method="DELETE", expect=expect, **how)


NEW = {"target_field": "contact_name", "source_path": "  $.name  ", "transform": "title", "required": True}
ONE_MAPPING = {f"DELETE {MAPPING}": 1}
FILE = ONE + "/time-map/"

RULES = {
    "external_id": "entry.id",
    "fields": {"hours": {"path": "duration", "divide": "3600", "type": "decimal"}, "date": "day"},
}


def filed(name: str, sent: Any, expect: int = 200, path: str = FILE, **how: Any) -> Case:
    return Case(name, path, method="PUT", body={"field_map": sent}, expect=expect, **how)


WRITES = [
    add("a mapping with every field", NEW),
    add("a mapping with defaults", {"target_field": "source", "source_path": "a"}),
    add("a mapping to an unknown field", {"target_field": "iban", "source_path": "a"}, 422, by="python"),
    add("a mapping with an unknown transform", {**NEW, "transform": "rot13"}, 422, by="python"),
    add("a mapping without a path", {"target_field": "source"}, 422, by="python"),
    add("a mapping on a hidden source", NEW, 404, who="stranger", by="python"),
    add("a mapping on an unknown source", NEW, 404, SOURCES + "{none}/mappings/", by="python"),
    add("a mapping without the permission", NEW, 403, who="nobody"),
    add("a mapping four times at once", NEW, together=4, leaves={f"INSERT {MAPPING}": 4}),
    change("a mapping changed", NEW),
    change("a transform taken away", {"transform": None}),
    change("a mapping as it is", {"source_path": "$.s"}),
    change("an empty change of a mapping", {}, leaves={}),
    change("a mapping turned to an unknown field", {"target_field": "iban"}, 422, by="python"),
    change("a mapping turned to no field", {"target_field": None}, 422, by="python"),
    change("a mapping of a hidden source", {"required": True}, 404, HIDDEN_MAP, by="python"),
    change("an unknown mapping", {"required": True}, 404, ROOT + "mappings/{none}", by="python"),
    change("a mapping changed without the permission", {"required": True}, 403, who="nobody"),
    delete("a mapping", MAP, leaves=ONE_MAPPING),
    delete("a mapping of a hidden source", HIDDEN_MAP, 404, by="python"),
    delete("a mapping without the permission", MAP, 403, who="nobody"),
    delete("a mapping deleted twice", MAP, again=404, leaves=ONE_MAPPING),
    delete("a mapping deleted four times at once", MAP, 0, together=4, statuses=(204, 404), leaves=ONE_MAPPING),
    filed("a time map replaced", {"external_id": "id", "fields": {"hours": "h", "note": {"const": "Ü"}}}),
    # A source of ann, who is no manager: only the administrator both sees and changes it.
    filed("a time map filed", RULES, path=SOURCES + "{src_mine}/time-map/", leaves={f"INSERT {FILED}": 1}, who="admin"),
    filed("a time map of no fields", {"external_id": "id", "fields": {}}, 422, by="python"),
    filed("a time map of an unknown field", {"external_id": "id", "fields": {"iban": "x"}}, 422, by="python"),
    filed("a time map divided by zero", {"external_id": "id", "fields": {"hours": {"path": "h", "divide": 0}}}, 422,
        by="python"),
    filed("a time map of a hidden source", RULES, 404, who="stranger", by="python"),
    filed("a time map without the permission", RULES, 403, who="nobody"),
    filed("a time map four times at once", RULES, together=4, unordered=True),
    delete("a time map", FILE, leaves={f"DELETE {FILED}": 1}),
    delete("a time map that is not filed", SOURCES + "{src_mine}/time-map/", 404, by="python", who="admin"),
    delete("a time map of a hidden source", FILE, 404, who="stranger", by="python"),
    delete("a time map without the permission", FILE, 403, who="nobody"),
    delete("a time map deleted twice", FILE, again=404, leaves={f"DELETE {FILED}": 1}),
    delete(
        "a source with all it has",
        ONE,
        leaves={
            f"DELETE {SOURCE}": 1,
            f"DELETE {MAPPING}": 4,
            f"DELETE {FILED}": 1,
            "DELETE oe_webhook_leads_time_ref": 3,
            f"UPDATE {LOG}": 1,
        },
    ),
    delete("a source of a foreign project", SOURCES + "{src_foreign}", 404, by="python"),
    delete("an unknown source", SOURCES + "{none}", 404, by="python"),
    delete("a source without the permission", ONE, 403, who="nobody"),
]
CASES += WRITES
