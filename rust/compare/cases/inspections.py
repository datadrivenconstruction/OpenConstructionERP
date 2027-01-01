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
PENDING, STARTED, CALLED_OFF = (f"7c2e0000-0000-4000-8001-{number:012d}" for number in (71, 72, 73))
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
        checklist_data=json.dumps([{"question": "Ü?", "passed": None, "value": 2.5}, {}]),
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
    failed = json.dumps([{"question": "Ü?", "response": "fail"}, {"question": "ok", "response": "yes"}])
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
    return lambda body: [item["title"] for item in body["items"]] == list(wanted) and body["total"] == len(wanted)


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
        check=lambda body: body["version"] == 7 and body["location_anchor"]["x"] == 0.25,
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
TOLD = {
    "pass": {**told(1), "INSERT oe_activity_log": 1},
    "fail": {**told(2), "INSERT oe_activity_log": 2, "INSERT oe_punchlist_item": 1},
}


def complete(name: str, one: str, result: str | None = None, expect: int = 200, **how: Any) -> Case:
    how.setdefault(
        "leaves",
        {f"UPDATE {TABLES[0]}": 2, **TOLD["pass" if result in (None, "pass") else "fail"]} if expect == 200 else {},
    )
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
    Case("a page of what merges changed", LIST + FULL + "/merge-audit/?offset=1&limit=1"),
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


# -- create_inspection and update_inspection ----------------------------------------------------------------

READY, RESTED, SPOILED, NAMED, ROOM, FAR = (f"7c2e0000-0000-4000-8002-{number:012d}" for number in range(1, 7))
LONG_BEFORE = START - timedelta(days=500)
GOOD = {"project_id": "{project_id}", "inspection_type": "general", "title": "Abnahme"}
BODY = {"POST " + LIST: GOOD, "PATCH " + LIST + "{inspection_id}": {"title": "Abnahme Süd"}}
RECORDS = {"PATCH " + LIST + "{inspection_id}": "changing"}
_first_seed = seed


async def seed(world: World) -> None:  # noqa: F811
    await _first_seed(world)

    async def add(one: str | None, number: int, project: str = "shared", **values: Any) -> str:
        row = {"created_at": LONG_BEFORE, "title": f"old {number}", "inspection_number": f"INS-{number:03}"}
        named = {} if one is None else {"id": one}
        return await world.add(TABLES[0], **{**PLAIN, **row, **named, "project_id": world.projects[project], **values})

    await add(READY, 21, status="in_progress", inspector_id=world.people["ben"], metadata='{"b": 1, "a": 2}')
    await add(RESTED, 22, status="failed", inspection_date="2999-01-01", version=0)
    checks = json.dumps([{"question": "Ü?", "response": "no"}])
    await add(SPOILED, 23, status="in_progress", result="pass", checklist_data=checks)
    await add(NAMED, 24, metadata='{"client_op_id": "seen-1"}')
    for at, project in enumerate(("own", "shared", "company", "foreign", "archived"), 31):
        world.objects[f"changing_{project}"] = await add(None, at, project)
    world.objects |= {f"told_{who}": world.people[who] for who in ("ann", "ben")}
    for one, project in ((ROOM, "own"), (FAR, "company")):
        await world.fill("oe_locations_location", id=one, project_id=world.projects[project], code=one[-4:])


INSERTED = {f"INSERT {TABLES[0]}": 1}
CHANGED = {f"UPDATE {TABLES[0]}": 2}
ENTRY = {"question": " Ü? ", "critical": True, "ignored": 1, "response": "no"}
WHOLE = {
    "id": None, "category": None, "question": " Ü? ", "response_type": "yes_no", "response": "no", "notes": None,
    "critical": True,
}  # fmt: skip


def plan(name: str, expect: int = 201, **how: Any) -> Case:
    """A new inspection. What is no argument of a case is a field of the body."""
    about = {
        key: how.pop(key) for key in ("who", "by", "check", "headers", "again", "together", "statuses") if key in how
    }
    about["leaves"] = how.pop("leaves", INSERTED if expect == 201 and about.get("by") != "python" else None)
    if expect >= 400:
        about["leaves"] = {}
    body = {**GOOD, "project_id": "{shared}", **how}
    return Case(f"plan: {name}", LIST, method="POST", body=body, expect=expect, **about)


CASES += [
    plan("only what is needed", check=lambda body: body["status"] == "scheduled" and body["version"] == 1),
    plan(
        "every field",
        project_id="{own}",
        who="lead",
        title="  Bewehrung  ",
        inspection_type="structural",
        description="Smeta \u00ab\u0411\u00bb",
        location="Achse 3",
        wbs_id="w-1",
        inspector_id=PERSON,
        inspection_date="2999-06-01",
        status="in_progress",
        result="partial",
        checklist_data=[ENTRY, {"question": "b", "response_type": "", "notes": "n", "category": "c", "id": "1"}],
        metadata={"z": 1, "a": {"y": None}},
        location_id=ROOM,
        check=lambda body: (
            body["title"] == "Bewehrung"
            and body["checklist_data"][0] == WHOLE
            and list(body["checklist_data"][0]) == list(WHOLE)
            and body["inspector_name"] == "\u0141ucja \u00d6z"
        ),
    ),
    plan("nulls", description=None, inspector_id=None, inspection_date=None, result=None, location_id=None),
    plan("an inspector typed by hand, in progress", status="in_progress", inspector_id="Ada, typed by hand"),
    plan("for a user who is told", leaves=None, inspector_id="{told_ben}", inspection_date="2999-06-01"),
    plan("for oneself", leaves=None, inspector_id="{told_ann}"),
    plan(
        "a day that has passed",
        inspection_date="2020-01-02",
        check=lambda body: [found["rule_id"] for found in body["validation_warnings"]] == ["inspections.not_overdue"],
    ),
    plan("a day that has passed, German", inspection_date="2020-01-02", headers=GERMAN),
    plan("a day that is none", inspection_date="2026-13-45", check=lambda body: body["validation_warnings"] == []),
    plan("completed, signed and judged", status="completed", result="pass", inspector_id=PERSON),
    plan("completed by nobody", 422, status="completed"),
    plan("completed by nobody, German", 422, status="completed", headers=GERMAN),
    plan("a pass over a failed check", 422, result="pass", checklist_data=[ENTRY]),
    plan(
        "named by the device",
        leaves={**INSERTED, f"UPDATE {TABLES[0]}": 1},
        client_op_id="op-1",
        metadata={"z": 1, "a": 2},
        check=lambda body: list(body["metadata"]) == ["z", "a", "client_op_id"],
    ),
    plan("one the device has sent", 200, leaves={}, client_op_id="seen-1", check=lambda body: body["id"] == NAMED),
    plan("a name that only looks like it", leaves=None, client_op_id="seen_1"),
    plan("sent twice by a device", leaves=None, client_op_id="op-2", again=200),
    plan("twice", leaves={f"INSERT {TABLES[0]}": 2}, again=201),
    plan("three at once", together=3, statuses=(201,), leaves={f"INSERT {TABLES[0]}": 3}),
    *(
        plan(f"refused: {name}", 422, by="python", **values)
        for name, values in {
            "a place of another project": {"location_id": FAR},
            "a type that is none": {"inspection_type": "rebar"},
            "a blank title": {"title": "  "},
            "a date with a time": {"inspection_date": "2026-01-01T00"},
            "a null status": {"status": None},
            "a question of blanks": {"checklist_data": [{"question": " "}]},
            "an answer of no kind": {"checklist_data": [{"question": "a", "response_type": "photo"}]},
            "a name with a space": {"client_op_id": "a b"},
        }.items()
    ),
    plan("without the right", 403, who="viewer"),
    plan("in a foreign project", 404, project_id="{foreign}", who="stranger"),
]


def edit(name: str, one: str, expect: int = 200, **how: Any) -> Case:
    about = {key: how.pop(key) for key in ("who", "by", "check", "headers", "again") if key in how}
    about["leaves"] = {} if expect >= 400 else how.pop("leaves", CHANGED)
    return Case(f"change: {name}", LIST + one, method="PATCH", body=how, expect=expect, **about)


CASES += [
    edit(
        "every field",
        READY,
        leaves=CHANGED,
        inspection_type="mep",
        title=" Neu ",
        description="",
        location="Achse 4",
        wbs_id="w-2",
        inspector_id=PERSON,
        inspection_date="2999-06-02",
        status="in_progress",
        result="fail",
        checklist_data=[ENTRY],
        metadata={"zz": 2, "a": 1},
        check=lambda body: body["version"] == 2 and body["metadata"] == {"a": 1, "b": 1, "zz": 2},
    ),
    edit(
        "nulls", READY, description=None, location=None, wbs_id=None, inspector_id=None, result=None, location_id=None
    ),
    edit("no field", READY, leaves={f"UPDATE {TABLES[0]}": 1}, check=lambda body: body["version"] == 2),
    edit("one that counts from zero", RESTED, title="x", check=lambda body: body["version"] == 2),
    edit(
        "the version it has",
        "{changing_own}",
        who="lead",
        version=1,
        title="x",
        check=lambda body: body["version"] == 2,
    ),
    edit("another version", READY, 409, version=9, title="x"),
    edit("another version, German", READY, 409, version=9, title="x", headers=GERMAN),
    edit("a place", "{changing_own}", who="lead", location_id=ROOM),
    edit("planned again", RESTED, status="scheduled", check=lambda body: body["status"] == "scheduled"),
    edit("planned again for a user", RESTED, leaves=None, status="scheduled", inspector_id="{told_ben}"),
    edit("a day that has passed", "{changing_shared}", inspection_date="2020-01-02"),
    edit("failed", SPOILED, leaves=None, status="failed", check=lambda body: body["status"] == "failed"),
    edit("an old fault stays", SPOILED, title="y", check=lambda body: body["validation_warnings"] == []),
    edit("a pass over a failed check", READY, 422, result="pass", checklist_data=[ENTRY]),
    edit("a pass over a failed check, German", READY, 422, result="pass", checklist_data=[ENTRY], headers=GERMAN),
    edit("a completed one", FULL, 400, title="x"),
    edit("a completed one, German", FULL, 400, title="x", headers=GERMAN),
    edit("completed this way", READY, 400, status="completed"),
    edit("a jump", RESTED, 400, status="completed"),
    edit("a jump, German", RESTED, 400, status="in_progress", headers=GERMAN),
    edit("a place of another project", READY, 422, by="python", location_id=FAR),
    edit("a version of zero", READY, 422, by="python", version=0),
    edit("an empty title", READY, 422, by="python", title=" "),
    edit("without the right", READY, 403, who="viewer", title="x"),
    edit("of a foreign project", FOREIGN, 404, who="stranger", title="x"),
    edit("unknown", UNKNOWN, 404, title="x"),
    edit("twice", RESTED, again=200, leaves={f"UPDATE {TABLES[0]}": 4}, status="scheduled"),
]
