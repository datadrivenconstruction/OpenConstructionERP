"""Quality inspections: the register and one inspection."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from kit import Case, World

TABLES = ["oe_inspections_inspection", "oe_contacts_contact"]
LIST = "/api/v1/inspections/"
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
ID = "7c2e0000-0000-4000-8001-00000000000{}"
FULL, NULLS, FOREIGN, ODD, PERSON, FIRM = (ID.format(i) for i in range(6))
UNKNOWN = ID.format(9)
BASE = {"DELETE /api/v1/inspections/{inspection_id}": LIST + NULLS}
PENDING, STARTED, CALLED_OFF = (
    f"7c2e0000-0000-4000-8001-{number:012d}" for number in (71, 72, 73)
)
#: Older than the rest, so that they come last in the lists of the project.
LONG_AGO = START - timedelta(days=90)
PLACE = "7c2e1111-0000-4000-8000-000000000001"

_MANY = """
    INSERT INTO oe_inspections_inspection (id, created_at, updated_at, project_id, inspection_number, inspection_type,
                                           title, description, status, inspector_id)
    SELECT gen_random_uuid()::text, $1::timestamptz - i * interval '1 minute', $1, $2, 'B-' || i,
           CASE WHEN i % 5 = 0 THEN 'fire_stopping' ELSE 'concrete_pour' END, 'compare ' || i, repeat('x', 200),
           CASE WHEN i % 3 = 0 THEN 'completed' ELSE 'scheduled' END, $4
      FROM generate_series(1, $3::int) AS i"""

PLAIN = {"inspection_type": "general", "title": "inspection", "status": "scheduled"}


async def add_odd(world: World) -> None:
    """A row that only Python can answer. It comes late, so that it is in nobody else's way."""
    own = world.projects["own"]
    await world.add(
        TABLES[0],
        **PLAIN,
        id=ODD,
        project_id=own,
        inspection_number="O-1",
        metadata='{"share": 0.00001}',
    )


async def seed(world: World) -> None:
    async def inspection(at: int, project: str = "shared", **values: Any) -> str:
        row = {
            **PLAIN,
            "project_id": world.projects[project],
            "inspection_number": f"INS-{at:03}",
            "title": f"inspection {at}",
            "created_at": START + timedelta(minutes=at, microseconds=at % 3 * 1200),
            **values,
        }
        return await world.add(TABLES[0], **row)

    contact = {
        "contact_type": "subcontractor",
        "is_platform_user": False,
        "is_active": True,
    }
    await world.add(
        TABLES[1],
        **contact,
        id=PERSON,
        first_name=" Łucja ",
        last_name="Öz",
        legal_name="nobody",
    )
    await world.add(
        TABLES[1],
        **contact,
        id=FIRM,
        company_name="  ",
        first_name="",
        legal_name=" Bau-Prüf GmbH ",
    )
    await world.db.execute(
        _MANY,
        START,
        world.projects["shared"],
        min(world.scale, 5000),
        world.people["ben"],
    )
    await inspection(
        1,
        id=FULL,
        title="Bewehrung \u2013 Decke",
        description='Смета «Б» "quoted"\n',
        inspection_type="rebar",
        location="Achse 3",
        wbs_id="w-1",
        inspector_id=PERSON,
        inspection_date="2026-06-01",
        status="completed",
        result="partial",
        checklist_data=json.dumps(
            [{"question": "Ü?", "passed": None, "value": 2.5}, {}]
        ),
        created_by=world.people["ben"],
        location_anchor=json.dumps({"kind": "sheet", "x": 0.25, "page": 2}),
        metadata=json.dumps({"b": 1, "a": {"z": None, "share": 0.5}}),
        version=7,
        location_id=PLACE,
    )
    await inspection(
        2,
        id=NULLS,
        inspector_id=FIRM,
        checklist_data="null",
        location_anchor="null",
        version=0,
        inspection_date="",
    )
    await inspection(3, inspector_id="Ada, typed by hand", description="")
    await inspection(4, inspector_id=UNKNOWN)
    await inspection(5, inspector_id="")
    await inspection(6, "foreign", id=FOREIGN)
    failed = json.dumps(
        [{"question": "Ü?", "response": "fail"}, {"question": "ok", "response": "yes"}]
    )
    await inspection(7, id=PENDING, created_at=LONG_AGO, checklist_data=failed, version=3)
    await inspection(8, id=STARTED, created_at=LONG_AGO, status="in_progress", inspector_id=PERSON)
    await inspection(9, id=CALLED_OFF, created_at=LONG_AGO, status="cancelled")
    note = {
        "field": "title",
        "side": "client",
        "device_id": "tab-1",
        "base_version": 2,
        "version": 3,
    }
    for minute, about in ((2, note), (1, {"field": "result"})):
        await world.add(
            "oe_activity_log",
            entity_type="quality_inspection",
            entity_id=FULL,
            action="offline_merge",
            actor_id=world.people["ann"],
            metadata=json.dumps(about),
            before_state='{"title": "Tür", "result": null}',
            after_state='{"title": "Tür Süd", "result": "pass"}',
            created_at=START + timedelta(minutes=minute),
        )


def titles(*wanted: str):  # noqa: ANN201
    return lambda body: (
        [item["title"] for item in body["items"]] == list(wanted)
        and body["total"] == len(wanted)
    )


FIRST = "Bewehrung \u2013 Decke"
SHARED = LIST + "?project_id={shared}"
EMPTY = [
    Case(
        "no inspections",
        SHARED,
        check=lambda body: body == {"items": [], "total": 0, "offset": 0, "limit": 50},
    )
]
CASES = [
    Case(
        "newest first, with the names of the inspectors",
        SHARED,
        check=lambda body: (
            [item["inspector_name"] for item in body["items"][:6]]
            == [None, None, None, "Bau-Prüf GmbH", "Łucja Öz", "ben"]
        ),
    ),
    Case(
        "a page",
        SHARED + "&limit=3&offset=2",
        check=lambda body: len(body["items"]) == 3 and body["offset"] == 2,
    ),
    Case("the largest page", SHARED + "&limit=100"),
    Case(
        "a page after the end",
        SHARED + "&offset=1000000",
        check=lambda body: body["items"] == [],
    ),
    Case("by type", SHARED + "&type=rebar", check=titles(FIRST)),
    Case("by place", SHARED + "&location_id=" + PLACE, check=titles(FIRST)),
    Case("all filters", SHARED + "&type=fire_stopping&status=completed&limit=5"),
    Case("by an unknown status", SHARED + "&status=nothing", check=titles()),
    Case("by an empty type", SHARED + "&type=", check=titles()),
    Case("German", SHARED + "&limit=5", headers={"Accept-Language": "de"}),
    *(
        Case(f"list with {query}", f"{SHARED}&{query}", expect=422, by="python")
        for query in (
            "limit=0",
            "limit=101",
            "offset=-1",
            "limit=x",
            "location_id=x",
            "location_id=",
        )
    ),
    Case("no project", LIST, expect=422, by="python"),
    Case(
        "a bad page of a foreign project",
        LIST + "?project_id={foreign}&limit=0",
        expect=422,
        by="python",
    ),
    Case(
        "one inspection",
        LIST + FULL,
        check=lambda body: (
            body["version"] == 7 and body["location_anchor"]["x"] == 0.25
        ),
    ),
    Case(
        "an inspection of nulls",
        LIST + NULLS,
        check=lambda body: body["version"] == 1 and not body["checklist_data"],
    ),
    Case("inspection of a foreign project", LIST + FOREIGN, who="stranger", expect=404),
    Case("inspection of the default company", LIST + FOREIGN, who="clerk"),
    Case("inspection of a foreign project, administrator", LIST + FOREIGN, who="admin"),
    Case("unknown inspection", LIST + UNKNOWN, expect=404),
    Case("inspection id that is none", LIST + "nothing", expect=400, by="python"),
    Case("inspection id in capitals", LIST + FULL.upper(), by="python"),
    Case(
        "a tiny number in the metadata",
        LIST + "?project_id={own}",
        who="lead",
        by="python",
        before=add_odd,
    ),
    Case("an inspection with a tiny number", LIST + ODD, who="lead", by="python"),
]


def remove(name: str, one: str = NULLS, expect: int = 204, **how: Any) -> Case:
    how.setdefault("leaves", {f"DELETE {TABLES[0]}": 1} if expect == 204 else {})
    how.setdefault("who", "manager")
    return Case(f"delete: {name}", LIST + one, method="DELETE", expect=expect, **how)


GERMAN = {"Accept-Language": "de"}
CASES += [
    remove("a scheduled one"),
    remove("a completed one", FULL, 409),
    remove("a completed one, German", FULL, 409, headers=GERMAN),
    remove("by an editor", expect=403, who="ann"),
    remove("of others", expect=404, who="stranger"),
    remove("of a foreign project", FOREIGN, 404, who="stranger"),
    remove("unknown", UNKNOWN, 404),
    remove("unknown, German", UNKNOWN, 404, headers=GERMAN),
    remove("twice", again=404, leaves={f"DELETE {TABLES[0]}": 1}),
    remove(
        "four at once",
        expect=0,
        together=4,
        statuses=(204, 404),
        leaves={f"DELETE {TABLES[0]}": 1},
    ),
]


def told(times: int) -> dict[str, int]:
    return {f"{kind} oe_integrations_delivery": times for kind in ("INSERT", "UPDATE")}


#: A failed check also becomes an item of the punch list and a suggestion of one.
TOLD = {"pass": told(1), "fail": {**told(2), "INSERT oe_punchlist_item": 1}}


def complete(
    name: str, one: str, result: str | None = None, expect: int = 200, **how: Any
) -> Case:
    how.setdefault("leaves", {f"UPDATE {TABLES[0]}": 2, **TOLD["pass" if result in (None, "pass") else "fail"]} if expect == 200 else {})
    body = {} if result is None else {"result": result}
    return Case(
        f"complete: {name}",
        LIST + one + "/complete/",
        method="POST",
        body=body,
        expect=expect,
        **how,
    )


CASES += [
    complete(
        "partly, over a failed check",
        PENDING,
        "partial",
        check=lambda body: body["version"] == 4,
    ),
    complete("failed", PENDING, "fail"),
    complete(
        "passed with the result left out",
        STARTED,
        check=lambda body: body["result"] == "pass",
    ),
    complete("a pass over a failed check", PENDING, "pass", 422, by="python"),
    complete("a completed one", FULL, "pass", 400, by="python"),
    complete("a cancelled one", CALLED_OFF, "pass", 400, by="python"),
    complete("a result that is none", STARTED, "maybe", 422, by="python"),
    complete("of a foreign project", FOREIGN, "pass", 404, who="stranger"),
    complete("unknown", UNKNOWN, "pass", 404),
    Case(
        "what merges changed",
        LIST + FULL + "/merge-audit/",
        check=lambda body: body["total"] == 2,
    ),
    Case(
        "a page of what merges changed", LIST + FULL + "/merge-audit/?offset=1&limit=1"
    ),
    Case(
        "nothing was merged",
        LIST + NULLS + "/merge-audit/",
        check=lambda body: body["items"] == [],
    ),
    Case(
        "merges of a foreign one",
        LIST + FOREIGN + "/merge-audit/",
        who="stranger",
        expect=404,
    ),
    Case("merges of none", LIST + UNKNOWN + "/merge-audit/", expect=404),
]

# Python takes these without a body.
OPTIONAL_BODY = ["POST /api/v1/inspections/{inspection_id}/complete/"]
