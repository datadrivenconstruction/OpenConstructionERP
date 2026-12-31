"""Site supervision: visits, entries, and what the two add up to."""

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta

from generated.site_supervision import CASES as GENERATED
from generated.site_supervision import ROWS
from kit import (
    UNKNOWN,
    Case,
    World,
    as_sent,
    put,
)

ROOT = "/api/v1/site-supervision/"
VISIT, ENTRY = "oe_site_supervision_visit", "oe_site_supervision_entry"
TABLES = list(ROWS)

VISITS = [row["id"] for row in ROWS[VISIT]]
ENTRIES = [row["id"] for row in ROWS[ENTRY]]
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)

# The generated cases of the entries of a visit name an entry as the visit. A record the user may
# not open is answered here, not passed on.
LISTED = [
    replace(case, by="rust") if "a foreign project" in case.name else case
    for case in GENERATED
    if not case.name.startswith("list_visit_entries:")
]

# No two rows may tie in an order: (planned, actual, status, discipline) for the five visits of a project.
DAYS = (
    ("2020-03-01", "2020-03-02", "reported", "general"),
    ("2020-04-01", None, "planned", "structural"),
    ("2099-01-01", None, "planned", "general"),
    (None, "2020-05-05", "conducted", "structural"),
    ("2020-06-01", None, "conducted", "general"),
)
for at, row in enumerate(ROWS[VISIT]):
    planned, actual, status, discipline = DAYS[at % 5]
    row["planned_date"] = {"day": planned} if planned else None
    row["actual_date"] = {"day": actual} if actual else None
    row["status"], row["discipline"] = status, discipline
    row["photo_refs"] = json.dumps(["b", "ä"] if at % 2 else [])
    row["metadata"] = json.dumps({"z": 1, "a": [True, None, 1.5]} if at % 2 else {})

CATEGORIES = ("hidden_works", "instruction", "deviation", "hidden_works", "conformance")
STATES = ("open", "addressed", "refused_motivated", "closed", "open")
for at, row in enumerate(ROWS[ENTRY]):
    project = at // 5
    # Two entries of the first visit of a project, to be ordered by their ordinal.
    row["visit_id"] = VISITS[project * 5 + (0 if at % 5 < 2 else at % 5)]
    row["ordinal"] = f"{5 - at % 5}.1"
    row["observation"] = f"Bewehrung geprüft {at}"
    row["category"], row["status"] = CATEGORIES[at % 5], STATES[(at + project) % 5]
    row["links_to_change_ref"] = (None, "CR-1", "", "CR-2", "CR-3")[at % 5]
    row["structured_fields"] = json.dumps(
        {"zone": "B", "element": "wall", "norm_ref": None, "extra": [2, 1], "location": "axis ä"} if at % 2 else {}
    )
    row["created_at"] = {"moment": (START + timedelta(minutes=at)).isoformat()}


async def seed(world: World) -> None:
    await put(world, ROWS)


def size(count: int):  # noqa: ANN201
    return lambda body: len(body) == count


def of_project(what: str, path: str) -> list[Case]:
    path = ROOT + path + "?project_id="
    return [
        Case(f"{what} of a shared project", path + "{shared}"),
        Case(f"{what} of the own project", path + "{own}", who="lead"),
        Case(f"{what} of a foreign project", path + "{foreign}", who="stranger", expect=404),
        Case(f"{what} of nothing", path + "{company}", who="lead"),
    ]


def of_visit(what: str, tail: str) -> list[Case]:
    path = ROOT + "visits/{}" + tail
    return [
        *(Case(f"{what}, visit {at} of a project", path.format(VISITS[at])) for at in range(5)),
        Case(f"{what} of the own project", path.format(VISITS[5]), who="lead"),
        Case(f"{what} of a foreign project", path.format(VISITS[10]), who="stranger", expect=404),
        Case(f"{what}, no sign-in", path.format(VISITS[0]), who=None, expect=401),
        Case(f"{what}, a role that is none", path.format(VISITS[0]), who="nobody", expect=403),
        Case(f"{what}, unknown", path.format(UNKNOWN), expect=404, by="python"),
    ]


LIST = ROOT + "visits/?project_id={shared}"

CASES = [
    Case("the vocabularies", "/api/v1/site-supervision/meta"),
    Case("the vocabularies, German", "/api/v1/site-supervision/meta", headers={"Accept-Language": "de-AT,en;q=0.5"}),
    Case(
        "the vocabularies, Russian by the query",
        "/api/v1/site-supervision/meta?locale=ru_RU",
        headers={"Accept-Language": "es"},
    ),
    Case(
        "the vocabularies, a language without labels",
        "/api/v1/site-supervision/meta",
        headers={"Accept-Language": "fr"},
    ),
    Case("the vocabularies, a role without the permission", "/api/v1/site-supervision/meta", who="nobody", expect=403),
    Case("the vocabularies, no sign-in", "/api/v1/site-supervision/meta", who=None, expect=401),
    *LISTED,
    Case("visits", LIST, check=size(5)),
    Case("visits by state", LIST + "&status=planned", check=size(2)),
    Case("visits by discipline", LIST + "&discipline=structural", check=size(2)),
    Case("visits by both", LIST + "&status=conducted&discipline=general", check=size(1)),
    Case("visits by an empty state", LIST + "&status=", check=size(0)),
    *of_visit("visit", "/"),
    *of_visit("entries", "/entries/"),
    *of_visit("export", "/export"),
    Case("entry with its fields", f"{ROOT}entries/{ENTRIES[1]}/"),
    Case("entry of a foreign project", f"{ROOT}entries/{ENTRIES[10]}/", who="stranger", expect=404),
    Case("entry, a role that is none", f"{ROOT}entries/{ENTRIES[0]}/", who="nobody", expect=403),
    *of_project("plan against fact", "plan-vs-fact"),
    *of_project("hidden works", "hidden-works"),
    *of_project("change links", "change-links"),
    *of_project("plan coverage", "plan-coverage"),
]

EMPTY = [
    Case("no visits", LIST, check=size(0)),
    Case("no plan", ROOT + "plan-vs-fact?project_id={shared}", check=lambda body: body["defined"] is False),
    Case("no coverage", ROOT + "plan-coverage?project_id={shared}", check=lambda body: body["passed"] is True),
]


# The writes. Their records are made when the comparison reaches this module and taken away when it
# leaves, so that no list of another case counts them.

APART = "5e1d0000-0000-4000-8000-000000000800"
RECORD_PROJECTS = ("shared", "own", "company", "foreign", "archived")
#: Records of the shared project in the states a change asks for.
VISIT_STATES = ("conducted", "reported", "dated")
MADE: list[str] = []
BEFORE_US: dict[str, str | None] = {}


def made(number: int) -> str:
    return f"5e1d0000-0000-4000-8000-{number:012d}"


def name_it(world: World, name: str, ident: str) -> None:
    BEFORE_US.setdefault(name, world.objects.get(name))
    world.objects[name] = ident


async def one_of_each(world: World, names: tuple[str, str], project: str, number: int, status: str) -> None:
    visit, entry = made(number), made(number + 100)
    MADE.append(visit)
    row = {"visitor": "Ann", "discipline": "general", "summary": "as planned", "photo_refs": json.dumps(["a"])}
    dated = {"planned_date": START.date(), "actual_date": START.date() if status == "dated" else None}
    await world.add(
        VISIT,
        id=visit,
        project_id=project,
        status="planned" if status == "dated" else status,
        metadata=json.dumps({"z": 1, "a": "Süd"}),
        **row,
        **dated,
    )
    await world.add(
        ENTRY,
        id=entry,
        visit_id=visit,
        project_id=project,
        ordinal="1",
        observation="seen",
        category="deviation",
        structured_fields=json.dumps({"element": "wall"}),
        status="open",
    )
    name_it(world, names[0], visit)
    name_it(world, names[1], entry)


async def arrive(world: World) -> None:
    await world.project_apart(APART)
    world.objects.pop("shared")
    for number, project in enumerate(RECORD_PROJECTS):
        names = (f"visit_id_{project}", f"entry_id_{project}")
        of = APART if project == "shared" else world.projects[project]
        await one_of_each(world, names, of, 810 + number, "planned")
    for number, state in enumerate(VISIT_STATES):
        await one_of_each(world, (f"w_{state}_visit", f"w_{state}_entry"), APART, 830 + number, state)
    closed = made(940)
    row = {"structured_fields": json.dumps({"refusal_reason": "no drawing"}), "resolved_at": START}
    await world.add(
        ENTRY,
        id=closed,
        visit_id=made(810),
        project_id=APART,
        ordinal="2",
        observation="",
        category="conformance",
        status="refused_motivated",
        **row,
    )
    name_it(world, "w_refused_entry", closed)


async def leave(world: World) -> None:
    await world.db.execute(f"DELETE FROM {VISIT} WHERE id::text LIKE '5e1d0000-%'")
    await world.clear_apart(APART, VISIT)
    for name, value in BEFORE_US.items():
        if value is None:
            world.objects.pop(name, None)
        else:
            world.objects[name] = value
    BEFORE_US.clear()


VISITS_AT = ROOT + "visits/"
ONE_VISIT = VISITS_AT + "{visit_id}/"
CONDUCT, REPORT = VISITS_AT + "{visit_id}/conduct", VISITS_AT + "{visit_id}/report"
ENTRIES_AT = ROOT + "entries/"
ONE_ENTRY = ENTRIES_AT + "{entry_id}/"
REFUSE = ENTRIES_AT + "{entry_id}/refuse"

RECORDS = {
    f"{method} {path}": True
    for method, path in (
        ("PATCH", ONE_VISIT),
        ("DELETE", ONE_VISIT),
        ("POST", CONDUCT),
        ("POST", ENTRIES_AT),
        ("PATCH", ONE_ENTRY),
        ("DELETE", ONE_ENTRY),
        ("POST", REFUSE),
    )
}
BODY = {
    f"POST {VISITS_AT}": {"project_id": "{project_id}", "visitor": "Ann"},
    f"PATCH {ONE_VISIT}": {"summary": "seen"},
    f"POST {ENTRIES_AT}": {"visit_id": "{visit_id}", "observation": "crack"},
    f"PATCH {ONE_ENTRY}": {"observation": "gone"},
    f"POST {REFUSE}": {"reason": "no drawing"},
}


def send(name: str, method: str, path: str, expect: int = 200, **how) -> Case:  # noqa: ANN003
    how.setdefault("who", "manager")
    if expect >= 400:
        how.setdefault("leaves", {})
    return Case(name, path, method=method, expect=expect, **how)


def to(path: str, ident: str) -> str:
    """The path of one seeded record."""
    return path.replace("{visit_id}", "{" + ident + "}").replace("{entry_id}", "{" + ident + "}")


def refused(label: str, method: str, path: str, record: str, body: dict | None = None) -> list[Case]:
    mine = to(path, f"{record}_id_shared")
    german = {"Accept-Language": "de"}
    return [
        send(f"{label}: unknown", method, to(path, "nowhere"), 404, body=body),
        send(f"{label}: unknown, German", method, to(path, "nowhere"), 404, body=body, headers=german),
        send(f"{label}: somebody else's", method, to(path, f"{record}_id_foreign"), 404, who="stranger", body=body),
        send(f"{label}: without the right", method, mine, 403, who="viewer", body=body),
    ]


V, E = to(ONE_VISIT, "visit_id_shared"), to(ONE_ENTRY, "entry_id_shared")
NEW_VISIT = {"project_id": "{shared}"}
NEW_ENTRY = {"visit_id": "{visit_id_shared}"}
ONE_MORE_VISIT, ONE_MORE_ENTRY = {f"INSERT {VISIT}": 1}, {f"INSERT {ENTRY}": 1}
VISIT_CHANGED, ENTRY_CHANGED = {f"UPDATE {VISIT}": 1}, {f"UPDATE {ENTRY}": 1}


def new_visit(name: str, expect: int = 201, **values) -> Case:  # noqa: ANN003
    keys = ("by", "who", "leaves", "again", "together", "headers", "check")
    how = {key: values.pop(key) for key in keys if key in values}
    return send(name, "POST", VISITS_AT, expect, body=NEW_VISIT | values, **how)


def new_entry(name: str, expect: int = 201, **values) -> Case:  # noqa: ANN003
    keys = ("by", "who", "leaves", "again", "together", "headers", "check")
    how = {key: values.pop(key) for key in keys if key in values}
    return send(name, "POST", ENTRIES_AT, expect, body=NEW_ENTRY | values, **how)


def visit_change(name: str, body: dict, expect: int = 200, **how) -> Case:  # noqa: ANN003
    return send(name, "PATCH", V, expect, body=body, **how)


def entry_change(name: str, body: dict, expect: int = 200, **how) -> Case:  # noqa: ANN003
    return send(name, "PATCH", E, expect, body=body, **how)


WRITES = [
    new_visit(
        "plan a visit with every field",
        planned_date="2026-05-06",
        actual_date="2026-05-07",
        visitor=" Müller ",
        discipline="mep",
        status="reported",
        summary=" done ",
        photo_refs=[" a ", "ü"],
        metadata={"b": 1, "a": {"ü": [1.5, None]}},
        leaves=ONE_MORE_VISIT,
    ),
    new_visit("plan a visit with defaults", leaves=ONE_MORE_VISIT, check=lambda body: body["status"] == "planned"),
    new_visit("plan with null dates", planned_date=None, actual_date=None),
    new_visit("plan with a date and time", 201, planned_date="2026-05-06T00:00:00", by="python"),
    new_visit("plan for no such discipline", 422, discipline="magic", by="python"),
    new_visit("plan with a null visitor", 422, visitor=None, by="python"),
    new_visit("plan twice", again=201),
    new_visit("plan four at once", together=4),
    visit_change(
        "change every field of a visit",
        {
            "planned_date": "2026-06-01",
            "actual_date": "2026-06-02",
            "visitor": " B ",
            "discipline": "structure",
            "status": "planned",
            "summary": "s",
            "photo_refs": ["b"],
            "metadata": {"a": "Nord", "k": [1]},
        },
        leaves=VISIT_CHANGED,
        check=lambda body: body["metadata"] == {"z": 1, "a": "Nord", "k": [1]},
    ),
    visit_change("clear the dates", {"planned_date": None, "actual_date": None}),
    visit_change(
        "change a visit to the same",
        {"visitor": "Ann", "planned_date": "2026-05-06", "photo_refs": ["a"], "metadata": {"z": 1}},
        leaves={},
    ),
    visit_change("a value Python holds for the same", {"metadata": {"z": True}}, leaves={}),
    visit_change("change nothing of a visit", {}, leaves={}),
    visit_change("change the state by hand", {"status": "conducted"}, 400),
    visit_change("change the state by hand, German", {"status": "reported"}, 400, headers={"Accept-Language": "de"}),
    visit_change("a null summary", {"summary": None}, 422, by="python"),
    visit_change("visit changed twice", {"summary": "x"}, again=200),
    visit_change("visit changed four at once", {"summary": "x"}, together=4),
    *refused("change a visit", "PATCH", ONE_VISIT, "visit", {"summary": "x"}),
    send(
        "conduct a planned visit",
        "POST",
        to(CONDUCT, "visit_id_shared"),
        leaves=VISIT_CHANGED,
        check=lambda body: body["status"] == "conducted" and body["actual_date"],
    ),
    send("conduct a dated visit", "POST", to(CONDUCT, "w_dated_visit"), leaves=VISIT_CHANGED),
    send("conduct a conducted visit", "POST", to(CONDUCT, "w_conducted_visit"), leaves=VISIT_CHANGED),
    send("conduct a reported visit", "POST", to(CONDUCT, "w_reported_visit"), 400),
    send("conduct twice", "POST", to(CONDUCT, "visit_id_shared"), again=200),
    send("conduct four at once", "POST", to(CONDUCT, "visit_id_shared"), together=4),
    *refused("conduct", "POST", CONDUCT, "visit"),
    send("report a conducted visit", "POST", to(REPORT, "w_conducted_visit"), leaves=VISIT_CHANGED),
    send("report a planned visit", "POST", to(REPORT, "visit_id_shared"), 400),
    send("report a reported visit", "POST", to(REPORT, "w_reported_visit"), 400),
    send(
        "report a planned visit, German", "POST", to(REPORT, "visit_id_shared"), 400, headers={"Accept-Language": "de"}
    ),
    send("report twice", "POST", to(REPORT, "w_conducted_visit"), again=400),
    send("report four at once", "POST", to(REPORT, "w_conducted_visit"), 0, together=4, statuses=(200, 400)),
    send("report an unknown visit", "POST", to(REPORT, "nowhere"), 404),
    send("report, somebody else's", "POST", to(REPORT, "visit_id_foreign"), 404, who="stranger"),
    send("report without the right", "POST", to(REPORT, "w_conducted_visit"), 403, who="viewer"),
    send("delete a visit with its entries", "DELETE", V, 204),
    send("delete a visit twice", "DELETE", V, 204, again=404),
    send("delete a visit four times at once", "DELETE", V, 0, together=4, statuses=(204, 404)),
    *refused("delete a visit", "DELETE", ONE_VISIT, "visit"),
    new_entry(
        "raise an entry with every field",
        ordinal=" 2.1 ",
        observation=" Riss ",
        category="hidden_works",
        structured_fields={"element": "slab", "n": [1, 2.5]},
        links_to_change_ref=" CR-9 ",
        status="refused_motivated",
        leaves=ONE_MORE_ENTRY,
    ),
    new_entry("raise an entry with defaults", leaves=ONE_MORE_ENTRY),
    new_entry("raise on an unknown visit", 404, visit_id=made(999)),
    new_entry("raise on somebody else's visit", 404, visit_id="{visit_id_foreign}", who="stranger"),
    new_entry("raise without the right", 403, who="viewer"),
    new_entry("raise in no such category", 422, category="rumour", by="python"),
    new_entry("raise twice", again=201),
    new_entry("raise four at once", together=4),
    entry_change(
        "change every field of an entry",
        {
            "ordinal": "9",
            "observation": "o",
            "category": "instruction",
            "structured_fields": {"location": "B"},
            "links_to_change_ref": "CR-1",
            "status": "addressed",
        },
        leaves=ENTRY_CHANGED,
        check=lambda body: body["resolved_at"] is not None,
    ),
    entry_change("close an entry", {"status": "closed"}),
    entry_change("open an open entry", {"status": "open"}, leaves={}),
    entry_change("change an entry to the same", {"observation": "seen", "links_to_change_ref": None}, leaves={}),
    entry_change("change nothing of an entry", {}, leaves={}),
    entry_change("refuse by a change", {"status": "refused_motivated"}, 400),
    entry_change("refuse by a change, German", {"status": "refused_motivated"}, 400, headers={"Accept-Language": "de"}),
    entry_change("a null ordinal", {"ordinal": None}, 422, by="python"),
    send(
        "open a refused entry",
        "PATCH",
        to(ONE_ENTRY, "w_refused_entry"),
        body={"status": "open"},
        check=lambda body: body["resolved_at"] is None,
    ),
    send(
        "address a resolved entry",
        "PATCH",
        to(ONE_ENTRY, "w_refused_entry"),
        body={"status": "addressed"},
        leaves=ENTRY_CHANGED,
    ),
    send("keep a refusal", "PATCH", to(ONE_ENTRY, "w_refused_entry"), body={"status": "refused_motivated"}, leaves={}),
    entry_change("entry changed twice", {"observation": "x"}, again=200),
    entry_change("entry changed four at once", {"observation": "x"}, together=4),
    *refused("change an entry", "PATCH", ONE_ENTRY, "entry", {"observation": "x"}),
    send(
        "refuse an entry",
        "POST",
        to(REFUSE, "entry_id_shared"),
        body={"reason": " keine Zeichnung ü "},
        leaves=ENTRY_CHANGED,
        check=lambda body: body["structured_fields"] == {"element": "wall", "refusal_reason": "keine Zeichnung ü"},
    ),
    send(
        "refuse again for the same reason",
        "POST",
        to(REFUSE, "w_refused_entry"),
        body={"reason": "no drawing"},
        leaves=ENTRY_CHANGED,
    ),
    send("refuse without a reason", "POST", to(REFUSE, "entry_id_shared"), 422, body={"reason": "  "}, by="python"),
    send("refuse twice", "POST", to(REFUSE, "entry_id_shared"), body={"reason": "x"}, again=200),
    send("refuse four at once", "POST", to(REFUSE, "entry_id_shared"), body={"reason": "x"}, together=4),
    *refused("refuse", "POST", REFUSE, "entry", {"reason": "x"}),
    send("delete an entry", "DELETE", E, 204),
    send("delete an entry twice", "DELETE", E, 204, again=404),
    send("delete an entry four times at once", "DELETE", E, 0, together=4, statuses=(204, 404)),
    *refused("delete an entry", "DELETE", ONE_ENTRY, "entry"),
]

CASES += WRITES


# A create answers its objects as they were written, not in the order jsonb keeps.
CASES += [
    as_sent(CASES, "plan a visit with every field", "metadata"),
]
