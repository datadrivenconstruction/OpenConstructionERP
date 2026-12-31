"""The punch list: its items, under two addresses, one item, the figures and the merges."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from kit import Case, World, changed_rules

TABLES = ["oe_punchlist_item", "oe_contacts_contact"]
ROOT = "/api/v1/punchlist/"
LIST = ROOT + "items/"
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
ID = "7c2e0000-0000-4000-8002-00000000000{}"
FULL, NULLS, FOREIGN, TINY, NOON, FIRM = (ID.format(i) for i in range(6))
UNKNOWN = ID.format(9)
PLACE = "7c2e1111-0000-4000-8000-000000000002"
SUMMARY = ROOT + "summary/?project_id={shared}"
AUDIT = LIST + "{}/merge-audit/"
BASE = {LIST + "{item_id}": LIST + FULL, AUDIT.format("{item_id}"): AUDIT.format(FULL)}

_MANY = """
    INSERT INTO oe_punchlist_item (id, created_at, updated_at, project_id, title, description, priority, status,
                                   assigned_to, due_date, photos)
    SELECT gen_random_uuid()::text, $1::timestamptz - i * interval '1 minute', $1, $2, 'compare ' || i,
           repeat('x', 200), CASE WHEN i % 5 = 0 THEN 'high' ELSE 'low' END,
           CASE WHEN i % 3 = 0 THEN 'closed' ELSE 'open' END, CASE WHEN i % 2 = 0 THEN $4 ELSE 'Ada' END,
           '2026-06-01Z'::timestamptz + i * interval '1 day', '["a.jpg"]'
      FROM generate_series(1, $3::int) AS i"""

PLAIN = {"title": "item", "description": "", "priority": "medium", "status": "open"}


def add_late(row: str, **values: Any):  # noqa: ANN201
    """A row that only Python can answer. It comes late, so that it is in nobody else's way."""

    async def add(world: World) -> None:
        await world.db.execute(f"DELETE FROM {TABLES[0]} WHERE project_id = $1", world.projects["foreign"])
        await world.add(TABLES[0], **PLAIN, id=row, project_id=world.projects["foreign"], **values)

    return add


async def seed(world: World) -> None:
    async def item(at: int, project: str = "shared", **values: Any) -> str:
        row = {
            **PLAIN,
            "project_id": world.projects[project],
            "title": f"item {at}",
            "created_at": START + timedelta(minutes=at, microseconds=at % 3 * 1200),
            **values,
        }
        return await world.add(TABLES[0], **row)

    contact = {"contact_type": "subcontractor", "is_platform_user": False, "is_active": True}
    await world.add(TABLES[1], **contact, id=FIRM, company_name="Türen & Co", first_name="Ada")
    await world.db.execute(_MANY, START, world.projects["shared"], min(world.scale, 5000), world.people["ann"])
    await item(
        1,
        id=FULL,
        title="Tür Süd \u2013 klemmt",
        description='Смета «Б» "quoted"\n',
        document_id="doc",
        contract_id=PLACE,
        page=3,
        location_x=0.1,
        location_y=1.0,
        priority="critical",
        status="verified",
        assigned_to=FIRM,
        due_date=datetime(2026, 6, 1, tzinfo=UTC),
        category="structural",
        trade="Türen",
        area="Ebene 2",
        asset_kind="element",
        asset_ref="a-1",
        asset_label="Tür 7",
        photos=json.dumps(["b.jpg", "a.jpg", "c.jpg"]),
        geo_lat=52.520006599999995,
        geo_lon=-13.4,
        rework_cost="1250.50",
        rework_cost_currency="CHF",
        resolution_notes="ok",
        resolved_at=START + timedelta(microseconds=120),
        verified_at=START,
        verified_by=world.people["ben"],
        created_by=world.people["ann"],
        location_anchor=json.dumps({"kind": "sheet", "page": 2}),
        metadata=json.dumps({"b": 1, "photo_evidence": {"a.jpg": {"sha256": "x", "accuracy": 4.5}, "c.jpg": "text"}}),
        reopen_history=json.dumps([{"at": "2026-05-07", "by": None}]),
        version=3,
        location_id=PLACE,
    )
    await item(
        2,
        id=NULLS,
        photos="null",
        reopen_history="null",
        location_anchor="null",
        metadata='{"photo_evidence": []}',
        rework_cost_currency="",
        version=0,
        location_x=0.0,
        geo_lat=0.0,
        assigned_to="",
    )
    # A due date with seconds is a plain moment and shows its day in UTC.
    await item(3, due_date=datetime(2026, 6, 1, 23, 59, 58, tzinfo=UTC), assigned_to=UNKNOWN)
    await item(4, "foreign", id=FOREIGN)
    long_ago = START - timedelta(days=100)
    await item(
        5, status="closed", priority="high", created_at=long_ago, verified_at=datetime.now(UTC) - timedelta(days=2)
    )
    await merges(world)


async def merges(world: World) -> None:
    async def merge(at: int, note: dict[str, Any], **values: Any) -> None:
        row = {
            "entity_type": "punchlist_item",
            "entity_id": FULL,
            "action": "offline_merge",
            "metadata": json.dumps(note),
        }
        await world.add("oe_activity_log", **{**row, "created_at": START + timedelta(minutes=at), **values})

    note = {"field": "title", "side": "client", "device_id": "tab-1", "base_version": 2, "version": 3}
    states = {"before_state": '{"title": "Tür"}', "after_state": '{"title": "Tür Süd"}'}
    await world.db.execute("DELETE FROM oe_activity_log WHERE entity_type = 'punchlist_item' AND entity_id = $1", FULL)
    await merge(2, note, actor_id=world.people["ann"], **states)
    await merge(1, {"field": "area"}, before_state="null", after_state='{"title": "x"}')
    await merge(3, {}, created_at=START.replace(microsecond=5) + timedelta(minutes=3))
    await merge(4, note, action="updated")


def titles(*wanted: str):  # noqa: ANN201
    return lambda body: [item["title"] for item in body["items"]] == list(wanted) and body["total"] == len(wanted)


def full(body: dict[str, Any]) -> bool:
    return (
        body["assigned_to_name"] == "Türen & Co"
        and body["verified_by_name"] == "ben"
        and body["due_date"] == "2026-06-01"
        and body["photo_evidence"] == [None, {"sha256": "x", "accuracy": 4.5}, None]
    )


FIRST = "Tür Süd \u2013 klemmt"
SHARED = LIST + "?project_id={shared}"
NONE = {"items": [], "total": 0, "offset": 0, "limit": 50}
EMPTY = [
    Case("no figures", SUMMARY, check=lambda body: body["total"] == 0 and body["avg_open_age_days"] is None),
    Case("no items", SHARED, check=lambda body: body == NONE),
    Case("no items, second address", ROOT + "?project_id={shared}", check=lambda body: body == NONE),
]
CASES = [
    Case(
        "newest first",
        SHARED,
        check=lambda body: (
            body["items"][0]["due_date"] == "2026-06-01" and body["items"][4]["assigned_to_name"] == "ann"
        ),
    ),
    Case("second address", ROOT + "?project_id={shared}&trade=T%C3%BCren", check=titles(FIRST)),
    Case("second address, a bad page", ROOT + "?project_id={shared}&limit=0", expect=422, by="python"),
    Case("a page", SHARED + "&limit=3&offset=2", check=lambda body: len(body["items"]) == 3 and body["offset"] == 2),
    Case("the largest page", SHARED + "&limit=100"),
    Case("a page after the end", SHARED + "&offset=1000000", check=lambda body: body["items"] == []),
    *(
        Case(f"by {query}", f"{SHARED}&{query}", check=titles(FIRST))
        for query in (
            "status=verified",
            "priority=critical",
            "assigned_to=" + FIRM,
            "category=structural",
            "area=Ebene+2",
            "asset_ref=a-1",
            "location_id=" + PLACE,
        )
    ),
    Case("by assignee", SHARED + "&assigned_to=Ada&status=closed&priority=high&limit=5"),
    Case("by an unknown status", SHARED + "&status=nothing", check=titles()),
    Case("by an empty area", SHARED + "&area=", check=titles()),
    Case("the longest area", SHARED + "&area=" + "x" * 255, check=titles()),
    Case("German", SHARED + "&limit=5", headers={"Accept-Language": "de"}),
    *(
        Case(f"list with {query[:20]}", f"{SHARED}&{query}", expect=422, by="python")
        for query in (
            "limit=0",
            "limit=101",
            "offset=-1",
            "limit=x",
            "location_id=x",
            "location_id=",
            "area=" + "x" * 256,
            "asset_ref=" + "x" * 101,
        )
    ),
    Case("no project", LIST, expect=422, by="python"),
    Case("a bad page of a foreign project", LIST + "?project_id={foreign}&limit=0", expect=422, by="python"),
    Case("the figures", SUMMARY, check=lambda body: body["closed_last_7_days"] >= 1 and body["overdue"] >= 1),
    Case("the figures, no project", ROOT + "summary/", expect=422, by="python"),
    Case(
        "the merges, oldest first",
        AUDIT.format(FULL),
        check=lambda body: (
            [(row["field"], row["new_value"]) for row in body["items"]]
            == [("area", None), ("title", "Tür Süd"), (None, None)]
        ),
    ),
    Case("a page of merges", AUDIT.format(FULL) + "?limit=1&offset=1", check=lambda body: body["total"] == 3),
    Case("an item without merges", AUDIT.format(NULLS), check=lambda body: body["items"] == []),
    Case("merges of a foreign item", AUDIT.format(FOREIGN), who="stranger", expect=404),
    Case("merges of an unknown item", AUDIT.format(UNKNOWN), expect=404),
    Case("a page of merges that is too long", AUDIT.format(FULL) + "?limit=1001", expect=422, by="python"),
    Case("one item", LIST + FULL, check=full),
    Case("an item of nulls", LIST + NULLS, check=lambda body: body["version"] == 1 and body["location_x"] == 0),
    Case("item of a foreign project", LIST + FOREIGN, who="stranger", expect=404),
    Case("item of the default company", LIST + FOREIGN, who="clerk"),
    Case("item of a foreign project, administrator", LIST + FOREIGN, who="admin"),
    Case("unknown item", LIST + UNKNOWN, expect=404),
    Case("item id that is none", LIST + "nothing", expect=400, by="python"),
    Case("item id in capitals", LIST + FULL.upper(), by="python"),
    Case("a tiny coordinate", LIST + TINY, who="clerk", by="python", before=add_late(TINY, geo_lat=0.00001)),
    Case(
        "a due date at noon",
        LIST + "?project_id={foreign}",
        who="clerk",
        by="python",
        before=add_late(NOON, due_date=datetime(2026, 6, 1, 12, tzinfo=UTC)),
    ),
]

VALIDATE = ROOT + "validate/?project_id={shared}"
CASES += [
    Case("the photo rules", VALIDATE, check=lambda body: body["checked"] > 0),
    Case("the photo rules, German", VALIDATE, headers={"Accept-Language": "de"}),
    Case("the photo rules of a foreign project", ROOT + "validate/?project_id={foreign}", who="stranger", expect=404),
    Case("the photo rules, an outsider", VALIDATE, who="stranger", expect=404),
    Case("the photo rules, no sign-in", VALIDATE, who=None, expect=401),
]

CASES += changed_rules("punchlist", VALIDATE)
