"""Commissioning: systems with their readiness, checklists, items, issues and project figures."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from kit import (
    Case,
    World,
    as_sent,
)

TABLES = [
    "oe_commissioning_issue",
    "oe_commissioning_checklist_item",
    "oe_commissioning_checklist",
    "oe_commissioning_system",
]
ROOT = "/api/v1/commissioning/"
STATS, SYSTEMS = ROOT + "stats", ROOT + "systems"
START = datetime(2026, 5, 4, 8, 0, 0, 230000, tzinfo=UTC)
ID = "c0310000-0000-4000-8000-{:012d}"
UNKNOWN = ID.format(999)


async def seed(world: World) -> None:
    shared, own, foreign = world.projects["shared"], world.projects["own"], world.projects["foreign"]
    record = json.dumps({"b": 1, "a": {"z": None, "share": 0.5}})
    # 1 two thirds passed, 2 all passed, 3 only not applicable, 4 nothing to test.
    for number, project, name, kind, state in (
        (1, shared, "Boiler «Ü»", "hvac", "functional_testing"),
        (2, shared, "Air handling", "hvac", "commissioned"),
        (3, shared, "Chiller", "electrical", "not_started"),
        (4, shared, "Drainage", "plumbing", "not_started"),
        (5, own, "Own system", "hvac", "not_started"),
        (6, foreign, "Foreign system", "hvac", "not_started"),
    ):
        await world.add(
            "oe_commissioning_system",
            id=ID.format(number),
            project_id=project,
            name=name,
            system_type=kind,
            tag=None if number % 2 else "T-1",
            location="Level 1" if number == 1 else None,
            status=state,
            commissioned_at="2026-05-01T10:00:00+00:00" if number == 2 else None,
            commissioned_by=world.people["manager"] if number == 2 else None,
            metadata=record,
        )
    for number, system, kind, title, minutes in (
        (11, 1, "functional", "Run test", 1),
        (12, 1, "prefunctional", "Installation", 2),
        (13, 1, "functional", "Second run", 0),
        (14, 2, "functional", "Air test", 0),
        (15, 3, "functional", "Skipped", 0),
    ):
        await world.add(
            "oe_commissioning_checklist",
            id=ID.format(number),
            system_id=ID.format(system),
            kind=kind,
            title=title,
            stage_code="L4" if number == 11 else None,
            metadata=record,
            created_at=START + timedelta(minutes=minutes),
        )
    for number, checklist, sequence, state in (
        (21, 11, 2, "pass"),
        (22, 11, 1, "pending"),
        (23, 13, 0, "pass"),
        (24, 11, 3, "na"),
        (25, 12, 0, "fail"),
        (26, 14, 0, "pass"),
        (27, 15, 0, "na"),
    ):
        verified = state != "pending"
        await world.add(
            "oe_commissioning_checklist_item",
            id=ID.format(number),
            checklist_id=ID.format(checklist),
            sequence=sequence,
            description=f"Check {number}",
            status=state,
            result_note="Gemessen «Ü»\n" if number == 21 else None,
            verified_by=world.people["ann"] if verified else None,
            verified_at="2026-05-02T09:30:00+00:00" if verified else None,
            metadata=record,
        )
    for number, system, severity, state, minutes in (
        (31, 1, "low", "open", 1),
        (32, 1, "critical", "closed", 2),
        (33, 1, "medium", "open", 3),
        (34, 3, "critical", "open", 0),
    ):
        await world.add(
            "oe_commissioning_issue",
            id=ID.format(number),
            system_id=ID.format(system),
            description=f"Issue {number}",
            severity=severity,
            status=state,
            resolution="Fixed" if state == "closed" else None,
            raised_by=world.people["ann"],
            closed_by=world.people["ben"] if state == "closed" else None,
            closed_at="2026-05-03T11:00:00+00:00" if state == "closed" else None,
            metadata=record,
            created_at=START + timedelta(minutes=minutes),
        )
    await records(world, record)


async def records(world: World, record: str) -> None:
    """A checklist, an item and an issue in each project, for the writes. In `shared` they sit on the
    system whose functional tests are all not applicable, so the figures the reads check stay.
    """
    systems = {"shared": 3, "own": 5, "foreign": 6, "mine": 7, "company": 8, "archived": 9}
    for offset, (project, system) in enumerate(systems.items()):
        if system > 6:
            await world.add(
                "oe_commissioning_system",
                id=ID.format(system),
                project_id=world.projects[project],
                name=f"System of {project}",
                system_type="hvac",
                status="not_started",
                metadata=record,
            )
        checklist, item, issue = ID.format(40 + offset), ID.format(50 + offset), ID.format(60 + offset)
        await world.add(
            "oe_commissioning_checklist",
            id=checklist,
            system_id=ID.format(system),
            kind="prefunctional",
            title="To change",
            description="As seeded",
            metadata=record,
            created_at=START + timedelta(minutes=10),
        )
        await world.add(
            "oe_commissioning_checklist_item",
            id=item,
            checklist_id=checklist,
            sequence=1,
            description="Item to change",
            status="pending",
            metadata=record,
        )
        await world.add(
            "oe_commissioning_issue",
            id=issue,
            system_id=ID.format(system),
            description="Issue to change",
            severity="low",
            status="open",
            metadata=record,
        )
        world.objects[f"system_id_{project}"] = ID.format(system)
        world.objects[f"checklist_id_{project}"] = checklist
        world.objects[f"item_id_{project}"] = item
        world.objects[f"issue_id_{project}"] = issue


def ids(*numbers: int):  # noqa: ANN201
    return lambda body: [item["id"] for item in body] == [ID.format(n) for n in numbers]


def by_project(what: str, path: str) -> list[Case]:
    query = "?project_id={shared}"
    return [
        Case(f"{what}, German", path + query, headers={"Accept-Language": "de"}),
        Case(f"{what} of a foreign project", path + "?project_id={foreign}", who="stranger", expect=404),
        Case(f"{what} without a project", path, expect=422, by="python"),
        Case(f"{what} of a project that is none", path + "?project_id=nothing", expect=422, by="python"),
        Case(f"{what} without sign-in", path + query, who=None, expect=401),
    ]


def by_record(what: str, path: str) -> list[Case]:
    """The cases of a path with one id; `path` has `{}` where the id goes."""
    return [
        Case(f"{what} of an unknown id", path.format(UNKNOWN), expect=404, by="python"),
        Case(f"{what} of an id that is none", path.format("nothing"), expect=0, by="python"),
    ]


ONE = SYSTEMS + "/{}"
READY = ONE + "/readiness/"
CHECKLISTS = ONE + "/checklists/"
ITEMS = ROOT + "checklists/{}/items/"
ISSUES = ONE + "/issues/"


def level(passed: float, verdict: str):  # noqa: ANN201
    return lambda body: body["readiness_pct"] == passed and body["readiness_level"] == verdict


EMPTY = [
    Case("no systems", SYSTEMS + "?project_id={shared}", check=lambda body: body == []),
    Case("no figures", STATS + "?project_id={shared}", check=lambda body: body["total_systems"] == 0),
]
CASES = []
for tail in ("", "/"):
    CASES += [
        Case(
            f"figures{tail}",
            STATS + tail + "?project_id={shared}",
            check=lambda body: body["total_systems"] == 4 and body["average_readiness_pct"] == 41.67,
        ),
        *by_project(f"figures{tail}", STATS + tail),
        Case(f"systems by name{tail}", SYSTEMS + tail + "?project_id={shared}", check=ids(2, 1, 3, 4)),
        *by_project(f"systems{tail}", SYSTEMS + tail),
    ]
PAGE = SYSTEMS + "?project_id={shared}&"
CASES += [
    Case("systems of one status", PAGE + "status=not_started", check=ids(3, 4)),
    Case("systems of one type", PAGE + "type=hvac", check=ids(2, 1)),
    Case("systems of no status", PAGE + "status=", check=ids()),
    Case("a page of systems", PAGE + "offset=1&limit=2", check=ids(1, 3)),
    Case("a page past the end", PAGE + "offset=9", check=ids()),
    Case("a limit too large", PAGE + "limit=101", expect=422, by="python"),
    Case("a negative offset", PAGE + "offset=-1", expect=422, by="python"),
    Case("one system, two thirds passed", ONE.format(ID.format(1)), check=lambda b: b["readiness"]["applicable"] == 3),
    Case("one system, German", ONE.format(ID.format(1)), headers={"Accept-Language": "de"}),
    Case("one system without sign-in", ONE.format(ID.format(1)), who=None, expect=401),
    Case("a foreign system", ONE.format(ID.format(6)), who="stranger", expect=404),
    *by_record("system", ONE),
    Case("readiness amber", READY.format(ID.format(1)), check=level(66.67, "amber")),
    Case("readiness green", READY.format(ID.format(2)), check=level(100.0, "green")),
    Case("readiness with all not applicable", READY.format(ID.format(3)), check=level(0.0, "red")),
    Case("readiness with nothing to test", READY.format(ID.format(4)), check=level(0.0, "red")),
    Case("readiness of a foreign system", READY.format(ID.format(6)), who="stranger", expect=404),
    *by_record("readiness", READY),
    Case("checklists by kind and age", CHECKLISTS.format(ID.format(1)), check=ids(13, 11, 12)),
    Case("checklists of one kind", CHECKLISTS.format(ID.format(1)) + "?kind=prefunctional", check=ids(12)),
    Case("no checklists", CHECKLISTS.format(ID.format(4)), check=ids()),
    Case("checklists of a foreign system", CHECKLISTS.format(ID.format(6)), who="stranger", expect=404),
    *by_record("checklists", CHECKLISTS),
    Case("items by sequence", ITEMS.format(ID.format(11)), check=ids(22, 21, 24)),
    Case("items of a foreign checklist", ITEMS.format(ID.format(11)), who="stranger", expect=404),
    *by_record("items", ITEMS),
    Case("open issues first, newest first", ISSUES.format(ID.format(1)), check=ids(32, 33, 31)),
    Case("open issues only", ISSUES.format(ID.format(1)) + "?status=open", check=ids(33, 31)),
    Case("issues of a foreign system", ISSUES.format(ID.format(6)), who="stranger", expect=404),
    *by_record("issues", ISSUES),
]

# ── Writes ──

CHECKLIST = ROOT + "checklists/{checklist_id}"
NEW_ITEM = ROOT + "checklists/{checklist_id}/items/"
ITEM = ROOT + "items/{item_id}"
ISSUE = ROOT + "issues/{issue_id}"
RESULT = ITEM + "/result/"
NEW_ISSUE = SYSTEMS + "/{system_id}/issues/"

# Python words these two refusals in the language of the reader.
MISSING = {
    "GET /api/v1/commissioning/checklists/{checklist_id}/items/": "python",
    "GET /api/v1/commissioning/systems/{system_id}/issues/": "python",
}
RECORDS = {CHECKLIST: True, NEW_ITEM: True, ITEM: True, ISSUE: True, RESULT: True, NEW_ISSUE: True}
BODY = {
    "PATCH " + CHECKLIST: {"title": "Renamed"},
    "POST " + NEW_ITEM: {"description": "Check the valve"},
    "PATCH " + ITEM: {"description": "Changed"},
    "PATCH " + ISSUE: {"description": "Changed"},
    "POST " + RESULT: {"status": "na"},
    "POST " + NEW_ISSUE: {"description": "Leak"},
}


def write(method: str, name: str, path: str, expect: int, rows: dict[str, int], body: Any = None, **how: Any) -> Case:
    """A write that leaves `rows`, and nothing when it is refused."""
    how.setdefault("who", "manager")
    how.setdefault("leaves", rows if expect < 300 else {})
    return Case(name, path, method=method, expect=expect, body=body, **how)


CHECKLIST_SHARED = ROOT + "checklists/{checklist_id_shared}"
ITEM_SHARED = ROOT + "items/{item_id_shared}"
ISSUE_SHARED = ROOT + "issues/{issue_id_shared}"
ADD = ROOT + "checklists/{checklist_id_shared}/items/"
LIST_ROW, ITEM_ROW, ISSUE_ROW = (
    {"UPDATE oe_commissioning_checklist": 1},
    {"UPDATE oe_commissioning_checklist_item": 1},
    {"UPDATE oe_commissioning_issue": 1},
)
NEW = {"INSERT oe_commissioning_checklist_item": 1}

WRITES = [
    write(
        "PATCH",
        "checklist: every field",
        CHECKLIST_SHARED,
        200,
        LIST_ROW,
        {"kind": "functional", "title": "  Run  ", "description": None, "metadata": {"a": 2, "new": "«Ü»"}},
    ),
    write("PATCH", "checklist: nothing sent", CHECKLIST_SHARED, 200, {}, {}),
    write("PATCH", "checklist: a title that is null", CHECKLIST_SHARED, 0, {}, {"title": None}, by="python"),
    write("PATCH", "checklist: a kind that is none", CHECKLIST_SHARED, 422, {}, {"kind": "other"}, by="python"),
    write("PATCH", "checklist: unknown", ROOT + "checklists/" + UNKNOWN, 404, {}, {"title": "x"}),
    write("PATCH", "checklist: foreign", CHECKLIST_SHARED, 404, {}, {"title": "x"}, who="stranger"),
    write(
        "DELETE",
        "checklist: with its item",
        CHECKLIST_SHARED,
        204,
        {"DELETE oe_commissioning_checklist": 1, "DELETE oe_commissioning_checklist_item": 1},
    ),
    write("DELETE", "checklist: unknown", ROOT + "checklists/" + UNKNOWN, 404, {}),
    write("DELETE", "checklist: foreign", CHECKLIST_SHARED, 404, {}, who="stranger"),
    write(
        "POST",
        "item: every field",
        ADD,
        201,
        NEW,
        {"description": " Flush ", "sequence": 3, "result_note": "", "metadata": {"b": [1, None]}},
    ),
    write("POST", "item: not applicable", ADD, 201, NEW, {"description": "Skip", "status": "na"}),
    write("POST", "item: passed", ADD, 201, NEW, {"description": "Ok", "status": "pass"}),
    write("POST", "item: failed without a note", ADD, 201, NEW, {"description": "Bad", "status": "fail"}),
    write("POST", "item: no description", ADD, 422, {}, {"sequence": 1}, by="python"),
    write("POST", "item: unknown checklist", ROOT + "checklists/" + UNKNOWN + "/items/", 404, {}, {"description": "x"}),
    write("POST", "item: foreign checklist", ADD, 404, {}, {"description": "x"}, who="stranger"),
    write(
        "PATCH",
        "item: texts",
        ITEM_SHARED,
        200,
        ITEM_ROW,
        {"description": "New", "sequence": 7, "result_note": "Seen", "metadata": {"a": None}},
    ),
    write("PATCH", "item: nothing sent", ITEM_SHARED, 200, {}, {}),
    write("PATCH", "item: a result", ITEM_SHARED, 200, ITEM_ROW, {"status": "na"}),
    write(
        "PATCH",
        "item: open again",
        ROOT + "items/" + ID.format(21),
        200,
        ITEM_ROW,
        {"status": "pending"},
        check=lambda body: body["verified_at"] is None and body["verified_by"] is None,
    ),
    write("PATCH", "item: a result that is null", ITEM_SHARED, 0, {}, {"status": None}, by="python"),
    write("PATCH", "item: a result that is none", ITEM_SHARED, 422, {}, {"status": "done"}, by="python"),
    write("PATCH", "item: unknown", ROOT + "items/" + UNKNOWN, 404, {}, {"description": "x"}),
    write("PATCH", "item: foreign", ITEM_SHARED, 404, {}, {"description": "x"}, who="stranger"),
    write("DELETE", "item: removed", ITEM_SHARED, 204, {"DELETE oe_commissioning_checklist_item": 1}),
    write("DELETE", "item: unknown", ROOT + "items/" + UNKNOWN, 404, {}),
    write("DELETE", "item: foreign", ITEM_SHARED, 404, {}, who="stranger"),
    write("PATCH", "issue: texts", ISSUE_SHARED, 200, ISSUE_ROW, {"description": "New", "metadata": {"z": 1}}),
    write("PATCH", "issue: nothing sent", ISSUE_SHARED, 200, {}, {}),
    write("PATCH", "issue: closed", ISSUE_SHARED, 200, ISSUE_ROW, {"status": "closed", "resolution": "Done"}),
    write("PATCH", "issue: a small one closed without a word", ISSUE_SHARED, 200, ISSUE_ROW, {"status": "closed"}),
    write(
        "PATCH",
        "issue: open again",
        ROOT + "issues/" + ID.format(32),
        200,
        ISSUE_ROW,
        {"status": "open", "resolution": None},
        check=lambda body: body["closed_at"] is None and body["closed_by"] is None,
    ),
    write("PATCH", "issue: a severity that is none", ISSUE_SHARED, 422, {}, {"severity": "bad"}, by="python"),
    write("PATCH", "issue: unknown", ROOT + "issues/" + UNKNOWN, 404, {}, {"description": "x"}),
    write("PATCH", "issue: foreign", ISSUE_SHARED, 404, {}, {"description": "x"}, who="stranger"),
    write("DELETE", "issue: removed", ISSUE_SHARED, 204, {"DELETE oe_commissioning_issue": 1}),
    write("DELETE", "issue: unknown", ROOT + "issues/" + UNKNOWN, 404, {}),
    write("DELETE", "issue: foreign", ISSUE_SHARED, 404, {}, who="stranger"),
]
CASES += WRITES

# Writes of systems and new checklists.

SYSTEM_ROWS = "oe_commissioning_system"
BOILER, CHILLER = ONE.format(ID.format(1)), ONE.format(ID.format(3))
LISTS = CHECKLISTS.format(ID.format(1))
MADE, CHANGED = {f"INSERT {SYSTEM_ROWS}": 1}, {f"UPDATE {SYSTEM_ROWS}": 1}
LISTED = {"INSERT oe_commissioning_checklist": 1}
NEW_SYSTEM = {"project_id": "{shared}", "name": "Pumps"}
BODY |= {
    "POST /api/v1/commissioning/systems/": {"project_id": "{shared}", "name": "Pumps"},
    "PATCH /api/v1/commissioning/systems/{system_id}": {"name": "Pumps"},
    "POST /api/v1/commissioning/systems/{system_id}/checklists/": {"title": "Start up"},
}


def send(name: str, method: str, path: str, body: object, expect: int, leaves: dict, **how: object) -> Case:
    return Case(name, path, method=method, body=body, expect=expect, leaves=leaves, **how)


def add(name: str, body: object, expect: int = 201, leaves: dict = MADE, **how: object) -> Case:
    return send(name, "POST", SYSTEMS + "/", body, expect, leaves, **how)


def change(
    name: str, body: object, expect: int = 200, leaves: dict = CHANGED, path: str = BOILER, **how: object
) -> Case:
    return send(name, "PATCH", path, body, expect, leaves, **how)


def checklist(
    name: str, body: object, expect: int = 201, leaves: dict = LISTED, path: str = LISTS, **how: object
) -> Case:
    return send(name, "POST", path, body, expect, leaves, **how)


FULL_SYSTEM = {
    **NEW_SYSTEM,
    "name": " Lüftung «Süd» ",
    "system_type": "fire",
    "tag": " F-1 ",
    "location": "Dach",
    "description": " Zwei Stränge\n",
    "status": "in_progress",
    "metadata": {"z": 1, "a": {"b": [True, None, 0.5, "ü"]}},
}

CASES += [
    add("a system with the defaults", NEW_SYSTEM, check=lambda body: body["readiness"]["applicable"] == 0),
    add("a system with every field", FULL_SYSTEM, check=lambda body: body["tag"] == "F-1"),
    add("a system born commissioned", {**NEW_SYSTEM, "status": "commissioned"}),
    add("a system born tested", {**NEW_SYSTEM, "status": "tests_complete"}, 422, {}, by="python"),
    add("a system with a plant item", {**NEW_SYSTEM, "plant_item_id": UNKNOWN}, 0, {}, by="python"),
    add("a system without a name", {"project_id": "{shared}"}, 422, {}, by="python"),
    add("a system of an unknown kind", {**NEW_SYSTEM, "system_type": "lift"}, 422, {}, by="python"),
    send("a system from outside the project", "POST", SYSTEMS + "/", NEW_SYSTEM, 404, {}, who="stranger"),
    add("a system twice", NEW_SYSTEM, leaves={f"INSERT {SYSTEM_ROWS}": 2}, again=201),
    change("a system renamed", {"name": " Kessel "}, check=lambda body: body["name"] == "Kessel"),
    change("a system with every field changed", {k: v for k, v in FULL_SYSTEM.items() if k != "project_id"}),
    change("a system emptied", {"tag": None, "location": None, "description": None, "plant_item_id": None}),
    change("the record of a system merged", {"metadata": {"b": 2, "c": "ü"}}),
    change("a system with a null record", {"metadata": None}, 500, {f"UPDATE {SYSTEM_ROWS}": 1}, by="python"),
    change("a system set to nothing", {}, leaves={}),
    change("a system given an unknown state", {"status": "functional_testing"}, 422, {}, by="python"),
    change("a system commissioned by patch", {"status": "commissioned"}, 400, {}),
    change("a system tested by patch", {"status": "tests_complete"}, 0, {}, by="python"),
    change("a system given a plant item", {"plant_item_id": UNKNOWN}, 0, {}, by="python"),
    change("a system without its name", {"name": None}, 0, {}, by="python"),
    change("a system changed twice", {"tag": "B-1"}, leaves={f"UPDATE {SYSTEM_ROWS}": 2}, again=200),
    change("a system changed at once", {"tag": "B-2"}, together=2),
    change("an unknown system changed", {"name": "x"}, 404, {}, path=ONE.format(UNKNOWN)),
    send("a system changed from outside", "PATCH", BOILER, {"name": "x"}, 404, {}, who="stranger"),
    send(
        "a system removed with all under it",
        "DELETE",
        CHILLER,
        None,
        204,
        {
            f"DELETE {SYSTEM_ROWS}": 1,
            "DELETE oe_commissioning_checklist": 2,
            "DELETE oe_commissioning_checklist_item": 2,
            "DELETE oe_commissioning_issue": 2,
        },
    ),
    send("an unknown system removed", "DELETE", ONE.format(UNKNOWN), None, 404, {}),
    send("a system removed from outside", "DELETE", BOILER, None, 404, {}, who="stranger"),
    send(
        "a system removed twice", "DELETE", ONE.format(ID.format(4)), None, 204, {f"DELETE {SYSTEM_ROWS}": 1}, again=404
    ),
    checklist("a checklist with the defaults", {"title": " Start up "}, check=lambda b: b["kind"] == "prefunctional"),
    checklist(
        "a checklist with every field",
        {"title": "Lauf", "kind": "functional", "stage_code": "L4", "description": " Ü ", "metadata": {"a": [1]}},
    ),
    checklist("a checklist twice", {"title": "Start up"}, leaves={"INSERT oe_commissioning_checklist": 2}, again=201),
    checklist("a checklist without a title", {}, 422, {}, by="python"),
    checklist("a checklist of an unknown kind", {"title": "x", "kind": "final"}, 422, {}, by="python"),
    checklist("a checklist of an unknown system", {"title": "x"}, 404, {}, path=CHECKLISTS.format(UNKNOWN)),
    checklist("a checklist from outside", {"title": "x"}, 404, {}, who="stranger"),
]

# ── Results and issues, with the rules of the module ──

GERMAN = {"Accept-Language": "de"}
SYSTEM_ROW = {"UPDATE oe_commissioning_system": 1}
NEW_ISSUE_ROW = {"INSERT oe_commissioning_issue": 1}
RAISE = SYSTEMS + "/{system_id_shared}/issues/"


def result(name: str, number: int, expect: int, body: Any, advances: bool = False, **how: Any) -> Case:
    """A result of an item, which can move the label of its system on."""
    rows = ITEM_ROW | (SYSTEM_ROW if advances else {})
    return write("POST", f"result: {name}", f"{ROOT}items/{ID.format(number)}/result/", expect, rows, body, **how)


def raised(name: str, expect: int, body: Any, **how: Any) -> Case:
    return write("POST", f"new issue: {name}", RAISE, expect, NEW_ISSUE_ROW, body, **how)


def refused(rule: str, warnings: int = 0):  # noqa: ANN201
    """The refusal names this rule first and has so many warnings."""
    return lambda body: (body["detail"]["code"], len(body["detail"]["warnings"])) == (f"commissioning.{rule}", warnings)


EARLY = "functional_after_prefunctional"
UNSAID = "issue_closed_has_resolution"
CASES += [
    result("a pre-functional check", 50, 200, {"status": "pass", "result_note": " Seen "}),
    result("a failure without a note", 50, 200, {"status": "fail"}),
    result("the first functional one", 27, 200, {"status": "pass"}, advances=True),
    result("the last functional one", 22, 200, {"status": "na"}, advances=True),
    result("of a commissioned system", 26, 200, {"status": "fail", "result_note": None}),
    result("after a failed check", 22, 422, {"status": "pass"}, check=refused(EARLY)),
    result("after a failed check, German", 22, 422, {"status": "pass"}, headers=GERMAN, check=refused(EARLY)),
    result("pending", 50, 422, {"status": "pending"}, by="python"),
    result("none", 50, 422, {}, by="python"),
    result("a long note", 50, 422, {"status": "na", "result_note": "x" * 2001}, by="python"),
    result("of an unknown item", 999, 404, {"status": "na"}),
    result("of a foreign item", 50, 404, {"status": "na"}, who="stranger"),
    result("by a viewer", 50, 403, {"status": "na"}, who="viewer"),
    result("sent again", 27, 200, {"status": "pass"}, again=200, leaves=None),
    result("at once", 50, 200, {"status": "na"}, together=3, leaves=None),
    write("PATCH", "item: passed too early", f"{ROOT}items/{ID.format(22)}", 422, {}, {"status": "pass"}),
    write(
        "POST",
        "item: passed too early when new",
        f"{ROOT}checklists/{ID.format(11)}/items/",
        422,
        {},
        {"description": "Held", "status": "pass"},
        check=refused(EARLY),
        random=r'"element_ref": ?"[0-9a-f-]{36}"',
    ),
    raised("every field", 201, {"description": " Leak ", "severity": "high", "resolution": "", "metadata": {"a": 1}}),
    raised("only words", 201, {"description": "Leak"}, check=lambda body: body["severity"] == "medium"),
    raised("closed", 201, {"description": "Leak", "severity": "critical", "status": "closed", "resolution": "Seal"}),
    raised("a small one closed without a word", 201, {"description": "Dust", "status": "closed"}),
    raised(
        "a critical one closed without a word",
        422,
        {"description": "Leak", "severity": "critical", "status": "closed", "resolution": " "},
        check=refused(UNSAID),
    ),
    raised(
        "a high one closed without a word, German",
        422,
        {"description": "Leak", "severity": "high", "status": "closed"},
        headers=GERMAN,
        check=refused(UNSAID),
    ),
    raised("no words", 422, {"description": " "}, by="python"),
    raised("a status that is none", 422, {"description": "x", "status": "done"}, by="python"),
    raised("by a viewer", 403, {"description": "x"}, who="viewer"),
    raised("from outside", 404, {"description": "x"}, who="stranger"),
    raised("sent again", 201, {"description": "x"}, again=201, leaves={"INSERT oe_commissioning_issue": 2}),
    raised("at once", 201, {"description": "x"}, together=3, leaves={"INSERT oe_commissioning_issue": 3}),
    write("POST", "new issue: unknown system", ISSUES.format(UNKNOWN), 404, {}, {"description": "x"}),
    write(
        "PATCH",
        "issue: a critical one loses its words",
        f"{ROOT}issues/{ID.format(32)}",
        422,
        {},
        {"resolution": ""},
        check=refused(UNSAID),
    ),
    write("PATCH", "issue: made high and closed", ISSUE_SHARED, 422, {}, {"severity": "high", "status": "closed"}),
]


# A create answers its objects as they were written, not in the order jsonb keeps.
CASES += [
    as_sent(CASES, "new issue: every field", "metadata"),
    as_sent(CASES, "item: every field", "metadata"),
    as_sent(CASES, "a system with the defaults", "metadata"),
    as_sent(CASES, "a checklist with the defaults", "metadata"),
]
