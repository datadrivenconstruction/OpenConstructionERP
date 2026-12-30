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
EMPTY = []
LARGE = []
