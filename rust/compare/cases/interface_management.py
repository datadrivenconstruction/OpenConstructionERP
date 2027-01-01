"""One interface and its history, with and without a restriction to a team."""

import json
from datetime import UTC, date, datetime, timedelta
from typing import Any

from kit import Case, World

INTERFACE = "oe_interface_mgmt_interface"
HISTORY = "oe_interface_mgmt_history"
TEAM = "oe_teams_team"
MEMBER = "oe_teams_membership"
VISIBLE = "oe_teams_visibility"
ACTION = "oe_interface_mgmt_action"
TABLES = [ACTION, HISTORY, INTERFACE]
ROOT = "/api/v1/interface-management/projects/"
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
ID = "7c2e0000-0000-4000-8013-0000000000{:02}"
OPEN, OURS, THEIRS, FOREIGN, CREW, OTHERS = (ID.format(i) for i in range(6))
UNKNOWN = ID.format(99)
BASE_PATH = ROOT + "{shared}/interfaces/"


async def seed(world: World) -> None:
    async def interface(row_id: str, at: int, project: str = "shared", **values: Any) -> None:
        row = {
            "id": row_id,
            "project_id": world.projects[project],
            "reference": f"IF-{at}",
            "title": f"Schnittstelle {at} – Süd",
            "status": "identified",
            "sort_order": at,
            "created_at": START + timedelta(minutes=at, microseconds=1200),
            **values,
        }
        await world.add(INTERFACE, **row)

    await interface(
        OPEN,
        1,
        description="d",
        owner_party="Rohbau",
        owner_subcontractor_id=UNKNOWN,
        work_package_from="A",
        interface_type="physical",
        priority="high",
        need_by_date=date(2026, 6, 1),
        schedule_activity_id=UNKNOWN,
        location_anchor=json.dumps({"page": 2, "x": 0.5}),
        created_by=world.people["ben"],
    )
    await interface(OURS, 2)
    await interface(THEIRS, 3)
    await interface(FOREIGN, 4, "foreign")
    # A record in every project the project cases open.
    world.objects |= {"interface_id_shared": OPEN, "interface_id_foreign": FOREIGN}
    for at, project in ((6, "own"), (7, "company"), (8, "archived")):
        world.objects[f"interface_id_{project}"] = ID.format(at)
        await interface(ID.format(at), at, project)
    for team, record, member in ((CREW, OURS, "ann"), (OTHERS, THEIRS, "ben")):
        await world.add(TEAM, id=team, project_id=world.projects["shared"], name=f"interface team {record}")
        await world.add(MEMBER, team_id=team, user_id=world.people[member], role="member")
        await world.add(VISIBLE, team_id=team, entity_type="interface", entity_id=record)
    for at, who in ((2, "ben"), (1, "ann"), (3, None)):
        await world.add(
            HISTORY,
            project_id=world.projects["shared"],
            interface_id=OPEN,
            event=f"step {at}",
            to_status="agreed",
            actor_id=world.people[who] if who else None,
            comment=None,
            changed_at=START + timedelta(hours=at),
        )
    for key, interface_id, project in (
        ("open", OPEN, "shared"),
        ("theirs", THEIRS, "shared"),
        ("own", ID.format(6), "own"),
        ("company", ID.format(7), "company"),
        ("archived", ID.format(8), "archived"),
        ("foreign", FOREIGN, "foreign"),
    ):
        world.objects[f"action_{key}"] = await world.add(
            ACTION,
            project_id=world.projects[project],
            interface_id=interface_id,
            description="Schnittstelle klären",
            action_party="Ausbau",
            due_date=date(2026, 6, 1),
            status="open",
            created_at=START,
            updated_at=START,
        )
    for project in ("own", "company", "archived", "foreign"):
        world.objects[f"action_id_{project}"] = world.objects[f"action_{project}"]
    world.objects["action_id_shared"] = world.objects["action_open"]
    # What a link may not point at: rows of another project.
    for key, project in (("other", "foreign"),):
        schedule = await world.fill("oe_schedule_schedule", project_id=world.projects[project], name=f"IF {key}")
        world.objects[f"activity_{key}"] = await world.fill(
            "oe_schedule_activity",
            schedule_id=schedule,
            name=f"IF {key}",
            start_date="2026-05-01",
            end_date="2026-06-01",
        )
        world.objects[f"rfi_{key}"] = await world.fill(
            "oe_rfi_rfi",
            project_id=world.projects[project],
            rfi_number=f"IF-{key}",
            subject="s",
            question="q",
            raised_by=world.people["ann"],
        )


ONE = BASE_PATH + OPEN

CASES = [
    Case("an interface", ONE),
    Case("an interface, German", ONE, headers={"Accept-Language": "de"}),
    Case("an interface of my team", BASE_PATH + OURS),
    Case("an interface of another team", BASE_PATH + THEIRS, expect=404, by="python"),
    Case("an interface of another team, the owner", BASE_PATH + THEIRS, who="ben"),
    Case("an interface of another team, an administrator", BASE_PATH + THEIRS, who="admin"),
    Case("an interface of another project", BASE_PATH + FOREIGN, expect=404, by="python"),
    Case("an interface, unknown", BASE_PATH + UNKNOWN, expect=404, by="python"),
    Case("an interface, no sign-in", ONE, who=None, expect=401),
    Case("an interface, a role without the permission", ONE, who="nobody", expect=403),
    Case(
        "an interface of a foreign project",
        ROOT + "{foreign}/interfaces/" + FOREIGN,
        who="stranger",
        expect=404,
    ),
    Case("history in order", ONE + "/history", check=lambda body: body["total"] == 3),
    Case("history, a page", ONE + "/history?limit=1&offset=1", check=lambda body: len(body["items"]) == 1),
    Case("history of another team", f"{BASE_PATH}{THEIRS}/history", expect=404, by="python"),
    Case("history of another team, the owner", f"{BASE_PATH}{THEIRS}/history", who="ben"),
    Case("history with limit=0", ONE + "/history?limit=0", expect=422, by="python"),
    Case("history, a role without the permission", ONE + "/history", who="nobody", expect=403),
]


def write(method: str, name: str, path: str, expect: int, body: object = None, **how: Any) -> Case:
    how.setdefault("who", "manager")
    how.setdefault("leaves", {})
    return Case(f"{method} {name}", path, method=method, expect=expect, body=body, **how)


ACTIONS = ONE + "/actions"
NEW = {"description": "  Rücksprache  ", "action_party": " TGA ", "due_date": "2026-07-01", "status": "done"}
MADE = {f"INSERT {ACTION}": 1}
CHANGED = {f"UPDATE {ACTION}": 1}
MINE = ROOT + "{shared}/actions/{action_open}"
GERMAN = {"Accept-Language": "de"}

CASES += [
    write("POST", "action", ACTIONS, 201, {**NEW, "completed_date": "2026-07-02"}, leaves=MADE),
    write("POST", "action, the least", ACTIONS, 201, {"description": "x"}, leaves=MADE),
    write(
        "POST", "action, nulls", ACTIONS, 201, {"description": "x", "action_party": None, "due_date": None}, leaves=MADE
    ),
    write("POST", "action, twice", ACTIONS, 201, NEW, again=201, leaves={f"INSERT {ACTION}": 2}),
    write("POST", "action, no description", ACTIONS, 422, {"status": "open"}, by="python"),
    write("POST", "action, bad state", ACTIONS, 422, {"description": "x", "status": "late"}, by="python"),
    write("POST", "action of another team", BASE_PATH + THEIRS + "/actions", 404, NEW, by="python"),
    write("POST", "action, another project", BASE_PATH + FOREIGN + "/actions", 404, NEW, by="python"),
    write("POST", "action, unknown, German", BASE_PATH + UNKNOWN + "/actions", 404, NEW, by="python", headers=GERMAN),
    write(
        "POST",
        "action, a foreign project",
        ROOT + "{foreign}/interfaces/" + FOREIGN + "/actions",
        404,
        NEW,
        who="stranger",
    ),
    write("POST", "action, a viewer", ACTIONS, 403, NEW, who="viewer"),
    write("POST", "action, no sign-in", ACTIONS, 401, NEW, who=None),
    write("PATCH", "action", MINE, 200, {**NEW, "completed_date": "2026-07-03"}, leaves=CHANGED),
    write("PATCH", "action, emptied", MINE, 200, {"action_party": None, "due_date": None}, leaves=CHANGED),
    write("PATCH", "action, nothing", MINE, 200, {}),
    write("PATCH", "action, the same", MINE, 200, {"status": "open", "due_date": "2026-06-01"}),
    write("PATCH", "action, twice", MINE, 200, {"status": "done"}, again=200, leaves=CHANGED),
    write("PATCH", "action, unknown", ROOT + "{shared}/actions/" + UNKNOWN, 404, {"status": "done"}, by="python"),
    write("PATCH", "action of another project", ROOT + "{shared}/actions/{action_own}", 404, {}, by="python"),
    write("PATCH", "action of another team", ROOT + "{shared}/actions/{action_theirs}", 404, {}, by="python"),
    write("PATCH", "action, a viewer", MINE, 403, {}, who="viewer"),
    write(
        "DELETE",
        "interface",
        ONE,
        204,
        leaves={f"DELETE {INTERFACE}": 1, f"DELETE {ACTION}": 1, f"DELETE {HISTORY}": 3},
    ),
    write(
        "DELETE",
        "interface, twice",
        ONE,
        204,
        again=404,
        leaves={f"DELETE {INTERFACE}": 1, f"DELETE {ACTION}": 1, f"DELETE {HISTORY}": 3},
    ),
    write("DELETE", "interface of another team", BASE_PATH + THEIRS, 404, by="python"),
    write("DELETE", "interface of another team, an administrator", BASE_PATH + THEIRS, 204, who="admin", leaves=None),
    write("DELETE", "interface of another project", BASE_PATH + FOREIGN, 404, by="python"),
    write("DELETE", "interface, unknown", BASE_PATH + UNKNOWN, 404, by="python"),
    write("DELETE", "interface, a viewer", ONE, 403, who="viewer"),
]
NEW_PATH = BASE_PATH.rstrip("/")
AGREEABLE = BASE_PATH + OURS
FRESH = {"reference": " IF-90 ", "title": " Neue Schnittstelle "}
ROW = {f"INSERT {INTERFACE}": 1, f"INSERT {HISTORY}": 1, "INSERT oe_activity_log": 1}
EDITED = {f"UPDATE {INTERFACE}": 1}
MOVED = {f"UPDATE {INTERFACE}": 1, f"INSERT {HISTORY}": 1, "INSERT oe_activity_log": 1}
EVERY = {
    "description": "d",
    "owner_party": " Rohbau ",
    "owner_subcontractor_id": UNKNOWN,
    "accepter_party": "TGA",
    "accepter_subcontractor_id": UNKNOWN,
    "discipline_from": "arch",
    "discipline_to": "mep",
    "work_package_from": "A",
    "work_package_to": "B",
    "interface_type": "spatial",
    "status": "agreed",
    "priority": "critical",
    "need_by_date": "2026-08-01",
    "location": "Achse 3",
    "sort_order": 4,
    "notes": "n",
}

CASES += [
    write("POST", "interface, every field", NEW_PATH, 201, {**FRESH, **EVERY}, leaves=ROW),
    write("POST", "interface, the least", NEW_PATH, 201, FRESH, leaves=ROW),
    write("POST", "interface, closed at once", NEW_PATH, 201, {**FRESH, "status": "closed"}, leaves=ROW),
    write("POST", "interface, a reference in use", NEW_PATH, 409, {**FRESH, "reference": "IF-1"}, by="python"),
    write(
        "POST", "interface, a foreign activity", NEW_PATH, 422, {**FRESH, "schedule_activity_id": "{activity_other}"}
    ),
    write("POST", "interface, a foreign request", NEW_PATH, 422, {**FRESH, "rfi_id": "{rfi_other}"}),
    write("POST", "interface, a pin", NEW_PATH, 0, {**FRESH, "location_anchor": {"z": 1, "a": 2}}, by="python"),
    write("POST", "interface, no title", NEW_PATH, 422, {"reference": "x"}, by="python"),
    write("POST", "interface, a viewer", NEW_PATH, 403, FRESH, who="viewer"),
    write("POST", "interface, twice", NEW_PATH, 201, FRESH, again=409, leaves=ROW),
    write("POST", "interface, four at once", NEW_PATH, 0, FRESH, together=4, statuses=(201, 409), leaves=ROW),
    write("PATCH", "interface, the title", ONE, 200, {"title": " Anders ", "sort_order": 9}, leaves=EDITED),
    write("PATCH", "interface, emptied", ONE, 200, {"description": None, "need_by_date": None}, leaves=EDITED),
    write("PATCH", "interface, unpinned", ONE, 200, {"location_anchor": None}, leaves=EDITED),
    write("PATCH", "interface, nothing", ONE, 200, {}),
    write(
        "PATCH", "interface, the same", ONE, 200, {"status": "identified", "reference": "IF-1", "status_comment": "x"}
    ),
    write("PATCH", "interface, agreed", ONE, 200, {"status": "agreed", "status_comment": " ok "}, leaves=MOVED),
    write("PATCH", "interface, on hold", ONE, 200, {"status": "on_hold", "title": "t"}, leaves=MOVED),
    write("PATCH", "interface, closed too early", ONE, 422, {"status": "closed"}),
    write("PATCH", "interface, closed too early, German", ONE, 422, {"status": "closed"}, headers=GERMAN),
    write("PATCH", "interface, a reference in use", ONE, 409, {"reference": "IF-2"}, by="python"),
    write("PATCH", "interface, a foreign activity", ONE, 422, {"schedule_activity_id": "{activity_other}"}),
    write("PATCH", "interface, a foreign request", ONE, 422, {"rfi_id": "{rfi_other}"}),
    write("PATCH", "interface, a null title", ONE, 0, {"title": None}, by="python"),
    write("PATCH", "interface of another team", BASE_PATH + THEIRS, 404, {"title": "t"}, by="python"),
    write("PATCH", "interface of another project", BASE_PATH + FOREIGN, 404, {"title": "t"}, by="python"),
    write("PATCH", "interface, unknown", BASE_PATH + UNKNOWN, 404, {"title": "t"}, by="python"),
    write("PATCH", "interface, a viewer", ONE, 403, {"title": "t"}, who="viewer"),
    write("PATCH", "interface, moved twice", ONE, 200, {"status": "open"}, again=200, leaves=MOVED),
    write(
        "PATCH",
        "interface, moved four at once",
        ONE,
        200,
        {"status": "open"},
        together=4,
        python_repeats=True,
        leaves=MOVED,
    ),
]
EMPTY = []
LARGE = []
