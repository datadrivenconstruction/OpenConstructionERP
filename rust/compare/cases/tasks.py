"""Tasks: the list of a project, the user's own tasks and one task."""

import json
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from kit import Case, World

TABLES = ["oe_tasks_task"]
#: Contacts, of which the last is out of use and the one before somebody else's.
WORKER, FIRM, THEIRS, GONE = (f"5e6f2222-0000-4000-8000-00000000000{i}" for i in range(4))
LIST = "/api/v1/tasks/"
MINE = "/api/v1/tasks/my-tasks/"
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
#: Fixed ids, so that a path can name them.
ID = "5e6f0000-0000-4000-8000-00000000000{}"
FULL, PRIVATE, FOREIGN, FRACTION, PLAIN, ODD = (ID.format(i) for i in range(6))
UNKNOWN = ID.format(9)
WAITING, DONE, DECISION, READY, OPEN = ("5e6f3333-0000-4000-8000-00000000000" + str(i) for i in range(5))
MEETING = "5e6f1111-0000-4000-8000-000000000001"
BATCH = LIST + "batch/"
BODY = {
    "POST /api/v1/tasks/batch/delete/": {"ids": [FULL]},
    "PATCH /api/v1/tasks/batch/status/": {"ids": [FULL], "status": "completed"},
    "POST /api/v1/tasks/batch/assign/": {"ids": [FULL], "assignee_id": "Polier"},
    "PATCH /api/v1/tasks/{task_id}": {"title": "x"},
    "POST /api/v1/tasks/{task_id}/complete/": {},
}

_MANY = """
    INSERT INTO oe_tasks_task (id, created_at, updated_at, project_id, task_type, title, description, status, priority,
                               is_private, created_by, responsible_id, checklist)
    SELECT gen_random_uuid()::text, $1::timestamptz - i * interval '1 minute', $1, $2, 'task', 'compare ' || i,
           repeat('x', 200), CASE WHEN i % 3 = 0 THEN 'open' ELSE 'draft' END, 'normal', i % 50 = 0, $3,
           CASE WHEN i % 4 = 0 THEN $4 END, '[{"id": "1", "text": "a", "completed": true}, {"id": "2", "text": "b"}]'
      FROM generate_series(1, $5::int) AS i"""


def plain(world: World) -> dict[str, Any]:
    return {
        "task_type": "task",
        "title": "task",
        "status": "open",
        "priority": "normal",
        "is_private": False,
        "created_by": world.people["ben"],
    }


def add_task(**values: Any) -> Callable[[World], Awaitable[None]]:
    """A row that only Python can answer. It comes late, so that it is in nobody else's way."""

    async def change(world: World) -> None:
        await world.add(
            "oe_tasks_task", **{**plain(world), **values, "project_id": world.projects[values["project_id"]]}
        )

    return change


async def seed(world: World) -> None:
    people = world.people

    async def task(at: int, **values: Any) -> str:
        row = {
            **plain(world),
            "project_id": world.projects["shared"],
            "title": f"task {at}",
            "created_at": START + timedelta(minutes=at, microseconds=at % 3 * 1200),
            "updated_at": START + timedelta(days=1, microseconds=at % 2 * 120),
            **values,
        }
        return await world.add("oe_tasks_task", **row)

    await world.db.execute(_MANY, START, world.projects["shared"], people["ben"], people["ann"], min(world.scale, 5000))
    first = await task(1, id=PLAIN)
    await task(
        2,
        id=FULL,
        task_type="topic",
        title="Tür Süd \u2013 prüfen",
        description='Смета «Б» "quoted"\n',
        checklist=json.dumps([{"id": "1", "text": "a", "completed": i < 3, "n": i} for i in range(16)]),
        responsible_id=people["ann"],
        persons_involved=json.dumps([people["ben"], "Polier"]),
        due_date="2026-01-31",
        milestone_id="M-1",
        meeting_id=MEETING,
        priority="high",
        result="100% fertig",
        created_by=people["ann"],
        depends_on=first,
        bim_element_ids=json.dumps(["wall-1", "wall-2"]),
        location_anchor=json.dumps({"kind": "sheet", "page": 2}),
        metadata=json.dumps({"b": 1, "a": {"z": None}}),
    )
    await task(3, id=PRIVATE, title="private of ben", is_private=True, responsible_id=people["ann"])
    await task(4, title="private of ann", is_private=True, created_by=people["ann"])
    await task(5, status="completed", due_date="2020-01-01", responsible_id=people["ben"])
    await task(6, status="completed", result="")
    await task(7, due_date=datetime.now(UTC).date().isoformat(), checklist="null", persons_involved="null")
    await task(8, due_date="", checklist=json.dumps([{"completed": "yes"}, {"completed": 0}, {}]))
    await task(9, due_date="2999-12-31", location_anchor="null", responsible_id=people["viewer"])
    await task(10, due_date="demnächst", responsible_id="Architect")
    await task(11, id=FOREIGN, project_id=world.projects["foreign"], responsible_id=people["ann"])
    await task(12, project_id=world.projects["archived"], responsible_id=people["ann"])
    old = {"created_at": START - timedelta(days=400), "updated_at": START - timedelta(days=400)}
    steps = [{"id": "1", "text": "a", "completed": True}, {"id": "2", "text": "b"}]
    await task(20, id=OPEN, description="x", metadata=json.dumps({"assignee_name": "Kolonne", "a": 1}), **old)
    await task(21, id=WAITING, depends_on=OPEN, status="in_progress", **old)
    await task(22, id=DONE, status="completed", result="ok", responsible_id=people["ben"], **old)
    await task(23, id=DECISION, task_type="decision", status="draft", checklist=json.dumps(steps), **old)
    await task(24, id=READY, depends_on=DONE, responsible_id=people["ben"], **old)
    await world.db.execute("UPDATE oe_users_user SET full_name = ' ' WHERE id = $1", people["viewer"])


async def arrive(world: World) -> None:
    for key, owner, values in (
        (WORKER, "ann", {"first_name": "Jörg", "last_name": "Maier", "user_id": world.people["ben"]}),
        (FIRM, "ann", {"company_name": "Bau GmbH"}),
        (THEIRS, "stranger", {"company_name": "x"}),
        (GONE, "ann", {"company_name": "x", "is_active": False}),
    ):
        keeper = world.people[owner]
        await world.fill("oe_contacts_contact", **{
            "id": key, "tenant_id": keeper, "created_by": keeper, "is_active": True, "first_name": None,
            "last_name": None, "company_name": None, "user_id": None, **values,
        })  # fmt: skip


async def leave(world: World) -> None:
    await world.db.execute("DELETE FROM oe_contacts_contact WHERE id = ANY($1)", [WORKER, FIRM, THEIRS, GONE])


def titles(*wanted: str):  # noqa: ANN201
    return lambda body: [item["title"] for item in body["items"]] == list(wanted) and body["total"] == len(wanted)


NOTHING = {"items": [], "total": 0, "offset": 0, "limit": 50}
SHARED = LIST + "?project_id={shared}"
EMPTY = [
    Case("no tasks", SHARED, check=lambda body: body == NOTHING),
    Case("no counts", LIST + "stats/?project_id={shared}", check=lambda body: body["avg_checklist_progress"] is None),
    Case("no own tasks", MINE, check=lambda body: body == NOTHING),
]
CASES = [
    Case(
        "newest first", SHARED, check=lambda body: body["items"][0]["title"] == "task 10" and len(body["items"]) == 50
    ),
    Case("someone else's private task is missing", SHARED + "&search=private of", check=titles("private of ann")),
    Case("the other private task", SHARED + "&search=private of", who="ben", check=titles("private of ben")),
    Case("an administrator sees no private task", SHARED + "&search=private of", who="admin", check=titles()),
    Case("a page", SHARED + "&limit=3&offset=2", check=lambda body: len(body["items"]) == 3 and body["offset"] == 2),
    Case("the largest page", SHARED + "&limit=100"),
    Case("a page after the end", SHARED + "&offset=1000000", check=lambda body: body["items"] == []),
    Case("by type", SHARED + "&type=topic", check=titles("Tür Süd \u2013 prüfen")),
    Case("by status", SHARED + "&status=completed", check=titles("task 6", "task 5", "task 22")),
    Case("by an unknown status", SHARED + "&status=nothing", check=titles()),
    Case("by an empty status", SHARED + "&status=", check=titles()),
    Case("by priority", SHARED + "&priority=high", check=titles("Tür Süd \u2013 prüfen")),
    Case("by a free-text person", SHARED + "&responsible_id=Architect", check=titles("task 10")),
    Case("by an empty person", SHARED + "&responsible_id=", check=titles()),
    Case("by meeting", SHARED + "&meeting_id=" + MEETING, check=titles("Tür Süd \u2013 prüfen")),
    Case("two filters", SHARED + "&type=topic&status=draft", check=titles()),
    Case("search in another case", SHARED + "&search=TÜR", check=titles("Tür Süd \u2013 prüfen")),
    Case("search in the description", SHARED + "&search=%20смета%20", check=titles("Tür Süd \u2013 prüfen")),
    Case("search in the result", SHARED + "&search=0% f", check=titles("Tür Süd \u2013 prüfen")),
    Case("search with a wildcard", SHARED + "&search=t_r", check=titles("Tür Süd \u2013 prüfen")),
    Case("a blank search", SHARED + "&search=%20&limit=2", check=lambda body: len(body["items"]) == 2),
    Case("an empty element", SHARED + "&bim_element_id=&limit=2"),
    Case("German", SHARED + "&limit=5", headers={"Accept-Language": "de"}),
    *(
        Case(f"list with {query}", f"{SHARED}&{query}", expect=0, by="python")
        for query in ("limit=0", "limit=101", "offset=-1", "limit=x", "bim_element_id=wall-1", "search=a%5C")
    ),
    Case("a search that is too long", SHARED + "&search=" + "x" * 201, expect=422, by="python"),
    Case("no project", LIST, expect=422, by="python"),
    Case("a bad page of a foreign project", LIST + "?project_id={foreign}&limit=0", expect=422, by="python"),
    Case("own tasks", MINE, check=lambda body: body["items"][0]["title"] == "task 12"),
    Case("own tasks by status", MINE + "?status=completed", who="ben", check=titles("task 6", "task 5", "task 22")),
    Case("own tasks, a page", MINE + "?limit=1&offset=1", check=lambda body: body["items"][0]["title"] == "task 11"),
    Case("own tasks after the end", MINE + "?offset=1000000", check=lambda body: body["items"] == []),
    Case("own tasks of nobody", MINE, who="manager", check=titles()),
    Case("own tasks with a project", MINE + "?project_id={shared}", by="python"),
    Case("own tasks, bad page", MINE + "?limit=101", expect=422, by="python"),
    Case(
        "one task",
        LIST + FULL,
        check=lambda body: (
            (body["checklist_progress"], body["assigned_to_name"], body["is_overdue"]) == (18.8, "ann", True)
        ),
    ),
    Case("a plain task", LIST + PLAIN, check=lambda body: body["assigned_to_name"] is None),
    Case("private task of someone else", LIST + PRIVATE, expect=404),
    Case("private task of someone else, administrator", LIST + PRIVATE, who="admin", expect=404),
    Case("private task of the user", LIST + PRIVATE, who="ben"),
    Case("task of a foreign project", LIST + FOREIGN, who="stranger", expect=404),
    Case("task of a foreign project, its person", LIST + FOREIGN, expect=404),
    Case("task of the default company", LIST + FOREIGN, who="clerk"),
    Case("task of a foreign project, administrator", LIST + FOREIGN, who="admin"),
    Case("unknown task", LIST + UNKNOWN, expect=404),
    Case("task id that is none", LIST + "nothing", expect=400, by="python"),
    Case("task id in capitals", LIST + FULL.upper(), expect=200, by="python"),
    Case(
        "a fraction in the metadata",
        LIST + "?project_id={own}",
        who="lead",
        by="python",
        before=add_task(id=FRACTION, project_id="own", metadata='{"share": 0.5}'),
    ),
    Case("a task with a fraction", LIST + FRACTION, who="lead", by="python"),
    Case(
        "a checklist of texts",
        LIST + "?project_id={company}",
        who="lead",
        expect=0,
        by="python",
        before=add_task(id=ODD, project_id="company", checklist='["a"]'),
    ),
    Case("a task with a checklist of texts", LIST + ODD, who="lead", expect=0, by="python"),
]


GERMAN = {"Accept-Language": "de"}
ROW = "oe_tasks_task"
METHODS = {"delete": "POST", "status": "PATCH", "assign": "POST"}


def many(kind: str, name: str, ids: Any, expect: int = 200, who: str = "manager", **how: Any) -> Case:
    body = {"ids": ids} | {key: how.pop(key) for key in ("status", "assignee_id") if key in how}
    path = f"{BATCH}{kind}/"
    return Case(f"{kind} of many: {name}", path, who=who, method=METHODS[kind], expect=expect, body=body, **how)


def shared_cases(kind: str, one: str, **values: str) -> list[Case]:
    """Whose tasks a batch takes, the same for the three."""
    changed = f"{'DELETE' if kind == 'delete' else 'UPDATE'} {ROW}"
    return [
        many(kind, "one of a foreign project among them", [one, FOREIGN], leaves={changed: 1}, **values),
        many(kind, "of others", [one, FOREIGN], who="stranger", leaves={}, **values),
        many(kind, "an administrator takes the own projects only", [FOREIGN], who="admin", leaves={}, **values),
        many(kind, "unknown", [UNKNOWN], leaves={}, **values),
        many(kind, "by a viewer", [one], 403, who="viewer", leaves={}, **values),
        many(kind, "a private task of somebody else", [PRIVATE], by="python", **values),
        many(kind, "no ids", [], 422, by="python", leaves={}, **values),
        many(kind, "an id that is none", ["x"], 0, by="python", **values),
        many(kind, "sent twice", [one], again=200, **values),
        many(kind, "four at once, nothing to change", [UNKNOWN], together=4, leaves={}, **values),
    ]


CASES += [
    many("delete", "two", [FULL, PLAIN]),
    many("delete", "one twice over", [FULL, FULL], leaves={f"DELETE {ROW}": 1}),
    many("delete", "by an editor", [FULL], 403, who="ann", leaves={}),
    *shared_cases("delete", FULL),
    many("status", "two", [FULL, PLAIN], status="completed", who="ann", leaves={f"UPDATE {ROW}": 2}),
    many("status", "a status that is none", [FULL], 400, status="done", leaves={}),
    many("status", "a status that is none, German", [FULL], 400, status="done", headers=GERMAN, leaves={}),
    many("status", "a long status", [FULL], 422, status="x" * 51, by="python", leaves={}),
    many("status", "the own private task", [PRIVATE], status="completed", who="ben", leaves={f"UPDATE {ROW}": 1}),
    *shared_cases("status", FULL, status="open"),
    many("assign", "two", [FULL, PLAIN], assignee_id=" Bauleitung ", who="ann", leaves={f"UPDATE {ROW}": 2}),
    many("assign", "nobody named", [FULL], 422, assignee_id="", by="python", leaves={}),
    many("assign", "more than the column takes", [FULL], 0, assignee_id="x" * 40, by="python"),
    *shared_cases("assign", FULL, assignee_id="Polier"),
]


AUDITED = {f"UPDATE {ROW}": 1, "INSERT oe_core_audit_log": 1, "INSERT oe_activity_log": 1}


def links(name: str, task: str = FULL, expect: int = 200, body: Any = None, **how: Any) -> Case:
    how.setdefault("leaves", AUDITED if expect == 200 else {})
    how.setdefault("who", "ann")
    body = {"bim_element_ids": [" wall-7 ", "wall-8", "wall-7", "  "]} if body is None else body
    return Case(name, f"{LIST}{task}/bim-links/", method="PATCH", body=body, expect=expect, **how)


CASES += [
    links("new links"),
    links("all links cleared", body={"bim_element_ids": []}),
    links("no list of links", body={}),
    links("links of the own private task", PRIVATE, who="ben"),
    links("links of a private task of somebody else", PRIVATE, 404),
    links("links of an unknown task", UNKNOWN, 404),
    links("links of somebody else's task", FULL, 404, who="stranger"),
    links("links without the permission", FULL, 403, who="viewer"),
    links("a link that is no text", expect=422, body={"bim_element_ids": [1]}, by="python"),
    links("links sent twice", again=200, leaves=None),
    links("links, four at once", together=4, leaves=None),
]
_STATS = LIST + "stats/?project_id="
CASES += [
    Case(
        "counts",
        _STATS + "{shared}",
        check=lambda body: body["completed_count"] == 2 and body["by_type"]["topic"] == 1 and body["total"] > 10,
    ),
    Case("counts, someone else's private tasks", _STATS + "{shared}", who="viewer"),
    Case("counts, administrator", _STATS + "{shared}", who="admin"),
    Case("counts of an empty project", _STATS + "{mine}", check=lambda body: body["by_status"] == {}),
    Case("counts of a foreign project", _STATS + "{foreign}", who="stranger", expect=404),
    Case("counts of an unknown project", _STATS + UNKNOWN, expect=404),
    Case("counts of no project", LIST + "stats/", expect=422, by="python"),
    Case("counts of an id that is none", _STATS + "nothing", expect=422, by="python"),
]


def heard(events: int) -> dict[str, int]:
    """The deliveries of the webhook that the events of a change leave."""
    return {"INSERT oe_integrations_delivery": events, "UPDATE oe_integrations_delivery": events}


def one(name: str, method: str, path: str, expect: int = 200, body: Any = None, **how: Any) -> Case:
    if expect >= 400:
        how.setdefault("leaves", {})
    return Case(name, LIST + path, method=method, expect=expect, body=body, **{"who": "ann", **how})


def edit(name: str, body: Any, task: str = OPEN, expect: int = 200, **how: Any) -> Case:
    if expect == 200:
        how.setdefault("leaves", AUDITED | heard(1))
    return one(f"edit: {name}", "PATCH", task, expect, body, **how)


def complete(name: str, task: str, body: Any, expect: int = 200, **how: Any) -> Case:
    if expect == 200:
        how.setdefault("leaves", AUDITED | heard(1))
    return one(f"completed: {name}", "POST", f"{task}/complete/", expect, body, **how)


def found(*rules: str) -> Callable[[Any], bool]:
    """The rules a write warned of."""
    return lambda body: [finding["rule_id"] for finding in body["validation_warnings"]] == [f"tasks.{r}" for r in rules]


ALL = {
    "metadata": {"b": 1, "a": {"z": None}}, "depends_on": DONE, "is_private": False, "result": " gut ",
    "priority": "urgent", "status": "in_progress", "meeting_id": "", "milestone_id": " M-2 ", "due_date": "2027-02-28",
    "persons_involved": [" Polier ", ""], "checklist": [{"completed": True, "text": " a ", "x": 1}, {"text": "b"}],
    "description": " ü ", "title": " Neu ", "task_type": " Mängel ", "project_id": UNKNOWN,
}  # fmt: skip
CASES += [
    edit("one field", {"title": "anders"}, check=found()),
    edit("all of it", ALL),
    edit("nothing", {}, leaves={}),
    edit("nulls", {"description": None, "checklist": None, "persons_involved": None, "due_date": None,
                   "milestone_id": None, "meeting_id": None, "result": None, "depends_on": None}),
    edit("nobody is responsible", {"title": "x"}, WAITING, check=found("owner_assigned")),
    edit("nobody is responsible, German", {"title": "x"}, WAITING, headers=GERMAN, check=found("owner_assigned")),
    edit("open steps", {"status": "completed"}, DECISION, check=found("checklist_closed", "decision_recorded")),
    edit("open steps, German", {"status": "completed"}, DECISION, headers=GERMAN),
    edit("a day there is not", {"due_date": "2026-02-31"}, expect=422),
    edit("a day there is not, German", {"due_date": "2026-02-31"}, expect=422, headers=GERMAN),
    edit("a day of another shape", {"due_date": "31.12.2026"}, expect=422, by="python"),
    edit("a person", {"responsible_id": "Polier"}, leaves=None),
    edit("the same person", {"responsible_id": "Polier"}, READY, leaves=None, again=200),
    edit("nobody", {"responsible_id": None}, READY, check=found("owner_assigned")),
    edit("a contact with an account", {"title": "t", "assignee_contact_id": WORKER, "metadata": {"k": 1}},
         leaves=None, check=lambda body: body["metadata"]["assignee_name"] == "Jörg Maier"),
    edit("a contact in place of a person", {"responsible_id": "x", "assignee_contact_id": FIRM}, READY,
         check=lambda body: body["responsible_id"] is None),
    edit("no contact", {"assignee_contact_id": None}),
    edit("a contact of another", {"assignee_contact_id": THEIRS}, expect=404, by="python"),
    edit("a contact out of use", {"assignee_contact_id": GONE}, expect=422, by="python"),
    edit("any contact for an administrator", {"assignee_contact_id": THEIRS}, who="admin"),
    edit("waiting for itself", {"depends_on": OPEN}, expect=400, by="python"),
    edit("a circle", {"depends_on": WAITING}, expect=400, by="python"),
    edit("waiting for another project", {"depends_on": FOREIGN}, expect=400, by="python"),
    edit("a move that is none", {"status": "draft"}, WAITING, 400, by="python"),
    edit("the same status", {"status": "open"}),
    edit("a completed one", {"title": "x"}, DONE, 400, by="python"),
    edit("opened again", {"status": "open", "title": "x"}, DONE),
    edit("no title", {"title": " "}, expect=422, by="python"),
    edit("a step without words", {"checklist": [{"id": "1"}]}, expect=422, by="python"),
    edit("a null status", {"status": None}, expect=0, by="python", leaves=None),
    edit("the own private task", {"title": "x"}, PRIVATE, who="ben"),
    edit("a private task of somebody else", {"title": "x"}, PRIVATE, 404),
    edit("foreign", {"title": "x"}, FOREIGN, 404, who="stranger"),
    edit("unknown", {"title": "x"}, UNKNOWN, 404),
    edit("by a viewer", {"title": "x"}, expect=403, who="viewer"),
    edit("four at once", {"title": "x"}, together=4, leaves=None),
    complete("with a result", OPEN, {"result": " fertig "}),
    complete("without one", READY, {}, check=found()),
    complete("a decision not told", DECISION, {"result": ""}, check=found("checklist_closed", "decision_recorded")),
    complete("no body", OPEN, None, by="python"),
    complete("waiting", WAITING, {}, 409, by="python"),
    complete("already", DONE, {}, 400, by="python"),
    complete("a long result", OPEN, {"result": "x" * 2001}, 422, by="python"),
    complete("a private task of somebody else", PRIVATE, {}, 404),
    complete("foreign", FOREIGN, {}, 404, who="stranger"),
    complete("by a viewer", OPEN, {}, 403, who="viewer"),
    one("deleted", "DELETE", OPEN, 204, who="manager", leaves={
        "DELETE oe_tasks_task": 1,
        "UPDATE oe_tasks_task": 1,
        "INSERT oe_integrations_delivery": 1,
        "UPDATE oe_integrations_delivery": 1,
    }),
    one("deleted twice", "DELETE", READY, 204, who="manager", again=404, leaves=None),
    one("deleted by an editor", "DELETE", OPEN, 403),
    one("deleted, private of somebody else", "DELETE", PRIVATE, 404, who="manager"),
    one("deleted, foreign", "DELETE", FOREIGN, 404, who="manager"),
    one("deleted, unknown", "DELETE", UNKNOWN, 404, who="manager"),
]  # fmt: skip

# Python takes these without a body.
OPTIONAL_BODY = ["POST /api/v1/tasks/{task_id}/complete/"]
