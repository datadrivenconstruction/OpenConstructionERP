"""Cases for the activity log of a project and of one record in it."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from kit import Case, World

ID = "7b3c0000-0000-4000-8000-{:012}"
LOG = "/api/v1/timeline/projects/{shared}"
RECORD = f"{LOG}/entities/boq/{ID.format(500)}"

TABLES = ["oe_activity_log"]

START = datetime(2026, 3, 1, tzinfo=UTC)
_MANY = """
    INSERT INTO oe_activity_log (id, created_at, updated_at, entity_type, entity_id, action, module, parent_entity_type,
                                 parent_entity_id, metadata)
    SELECT gen_random_uuid()::text, $1::timestamptz - i * interval '1 minute', $1, 'many', i::text, 'updated', 'many',
           'project', $2, '{"n": 1}'
      FROM generate_series(1, $3::int) AS i"""


async def entry(world: World, at: int, **values: Any) -> None:
    row = {
        "entity_type": "boq", "entity_id": ID.format(500), "action": "updated", "module": "boq",
        "parent_entity_type": "project", "parent_entity_id": world.projects["shared"], "metadata": "{}",
        "created_at": START + timedelta(hours=at), **values,
    }  # fmt: skip
    await world.add("oe_activity_log", id=ID.format(at), **row)


async def seed(world: World) -> None:
    await world.db.execute(_MANY, START, world.projects["shared"], world.scale)
    await entry(
        world, 1, action="created", actor_id=world.people["ann"], to_status="draft", reason='wegen "A"\nПричина'
    )
    await entry(world, 2, from_status="draft", to_status="final", metadata=json.dumps({"b": 1, "a": [None, 0.5]}))
    await entry(world, 3, module="rfi", entity_type="rfi", entity_id="r-1", metadata="null")
    # The project itself, once as the record and once without a parent.
    await entry(world, 4, module=None, entity_type="project", entity_id=world.projects["shared"], parent_entity_id=None)
    # Two of one moment go by their ids.
    await entry(world, 6, module="", action="a b")
    await entry(world, 5, created_at=START + timedelta(hours=6), entity_id=None)
    await entry(world, 7, parent_entity_id=world.projects["foreign"])
    await entry(world, 8, created_at=START + timedelta(hours=8, microseconds=250))


def ids(*wanted: int) -> Callable[[Any], bool]:
    """These entries in this order, and as many in all."""
    return lambda body: (
        [row["id"] for row in body["entries"]] == [ID.format(at) for at in wanted] and body["total"] == len(wanted)
    )


EMPTY = [
    Case("no entries", LOG + "?entity_type=none", check=ids()),
    Case("no entries of a record", RECORD, check=ids()),
]

CASES = [
    Case("the whole log", LOG, check=lambda body: len(body["entries"]) == 100 and body["limit"] == 100),
    Case(
        "the newest", f"{LOG}?limit=3", check=lambda body: [row["id"][-1] for row in body["entries"]] == ["8", "6", "5"]
    ),
    Case("a page", f"{LOG}?limit=5&offset=4"),
    Case("beyond the last", f"{LOG}?offset=1000000", check=lambda body: body["entries"] == []),
    Case("a module", f"{LOG}?module=rfi", check=ids(3)),
    Case("two modules", f"{LOG}?module=rfi&module=boq", check=ids(8, 5, 3, 2, 1)),
    Case("the empty module", f"{LOG}?module=", check=ids(6)),
    Case("two actions", f"{LOG}?action=created&action=a%20b", check=ids(6, 1)),
    Case("a kind of record", f"{LOG}?entity_type=project", check=ids(4)),
    Case("an actor", f"{LOG}?actor={{ann}}", check=ids(1)),
    Case("an actor that is no id", f"{LOG}?actor=ann", expect=422, by="python"),
    Case("since", f"{LOG}?since=2026-03-01T06:00:00Z", check=ids(8, 6, 5)),
    Case("since a fraction", f"{LOG}?since=2026-03-01T08:00:00.000250Z", check=ids(8)),
    Case("just after", f"{LOG}?since=2026-03-01T08:00:00.000251Z", check=ids()),
    Case("between", f"{LOG}?since=2026-03-01T01:00:00Z&until=2026-03-01T03:00:00Z", check=ids(3, 2, 1)),
    Case("until a day", f"{LOG}?until=2026-03-01", by="python"),
    Case("an offset from UTC", f"{LOG}?since=2026-03-01T06:00:00%2B02:00", by="python"),
    Case("no moment", f"{LOG}?since=soon", expect=422, by="python"),
    Case("a longer page than allowed", f"{LOG}?limit=501", expect=422, by="python"),
    Case("a record", RECORD, check=ids(8, 6, 2, 1)),
    Case(
        "a page of a record",
        f"{RECORD}?limit=1&offset=2",
        check=lambda body: body["entries"][0]["metadata"] == {"b": 1, "a": [None, 0.5]} and body["total"] == 4,
    ),
    Case("a record of another kind", f"{LOG}/entities/rfi/{ID.format(500)}", check=ids()),
    Case("a record by its number", f"{LOG}/entities/rfi/r-1", check=ids(3)),
    Case("a longer page of a record than allowed", f"{RECORD}?limit=501", expect=422, by="python"),
    Case("an escaped kind", f"{LOG}/entities/a%20b/1", by="python"),
]

LARGE = [f"{LOG}?limit=500"]
