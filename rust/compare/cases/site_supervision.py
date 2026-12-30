"""Site supervision: visits, entries, and what the two add up to."""

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta

from generated.site_supervision import CASES as GENERATED
from generated.site_supervision import ROWS
from kit import UNKNOWN, Case, World, put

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
