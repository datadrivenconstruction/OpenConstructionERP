"""Smart views: the views a user may read, one view, the built-in ones."""

import json
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta

from kit import ROLES, Case, World

TABLES = ["oe_smart_view", "oe_bim_federation"]
ROOT = "/api/v1/smart-views/"
START = datetime(2026, 3, 4, 5, 6, 7, tzinfo=UTC)
ID = "5a175a17-0000-4000-8000-0000000000{:02}"
OWN, PROJECT, FEDERATED, SHARED, OF_BEN, ARCHIVED, ODD = (ID.format(i) for i in range(7))
FEDERATION, FOREIGN_FEDERATION = ID.format(20), ID.format(21)
BASE = {ROOT + "{view_id}": ROOT + "{me}"}

RULES = [
    {
        "id": " walls ",
        "selector": {"ifc_class": " IfcWall ", "property": "FireRating", "operator": "between", "value": [60, 90.5]},
        "action": "color",
        "action_args": {"color": "#3B82f6", "opacity": 1, "color_by_property": None, "of_old": 1},
        "order": 3,
    },
    {"id": "doors", "selector": {"ifc_class": "IfcDoor"}, "action": "hide"},
    {
        "id": "material",
        "selector": {"property": "Material", "operator": "in", "value": ["C30/37", " Holz ", 5, None]},
        "action": "transparent",
        "action_args": {"opacity": 0.15},
        "order": -1,
    },
    {"id": "any", "selector": {"property": "A", "operator": "exists", "value": {"x": 1}}, "action": "isolate"},
]


async def view(world: World, id: str, kind: str, scope: str, author: str, minutes: int, **values: object) -> None:
    row = {
        "name": "View",
        "rules": "[]",
        "default_action": "show_all",
        "color_legend": "null",
        "created_at": START + timedelta(minutes=minutes),
        "updated_at": START,
    }
    author = world.people[author]
    await world.add("oe_smart_view", id=id, scope_type=kind, scope_id=scope, created_by=author, **{**row, **values})


async def federation(world: World, id: str, project: str) -> None:
    await world.add(
        "oe_bim_federation",
        id=id,
        project_id=world.projects[project],
        name="All trades",
        created_at=START,
        updated_at=START,
    )


async def seed(world: World) -> None:
    ann, mine = world.people["ann"], world.projects["mine"]
    await federation(world, FEDERATION, "mine")
    await federation(world, FOREIGN_FEDERATION, "foreign")
    full = {"description": "Zeile\n2", "folder": "Brandschutz", "rules": json.dumps(RULES)}
    legend = json.dumps({"F90": "#ff0000", "ü": 1.5})
    await view(world, OWN, "user", ann, "ann", 1, **full, color_legend=legend, share_token="token-of-ann")
    await view(world, PROJECT, "project", mine, "ben", 2, share_token="token-of-ben", color_legend=None)
    await view(world, FEDERATED, "federation", FEDERATION, "ann", 3, default_action="hide_all")
    await view(world, SHARED, "project", world.projects["shared"], "ann", 4)
    await view(world, OF_BEN, "user", world.people["ben"], "ben", 5)
    await view(world, ARCHIVED, "project", world.projects["archived"], "lead", 6)
    await view(world, ID.format(7), "federation", FOREIGN_FEDERATION, "ben", 7)
    for who in ROLES:
        await view(world, world.people[who], "user", world.people[who], who, 0, rules=json.dumps(RULES))
    for number in range(200):
        id = ID.replace("5a175a17", f"{number:08x}").format(9)
        await view(world, id, "user", world.people["ben"], "ben", -number, rules=json.dumps(RULES))


def refused(selector: object = None, **changes: object) -> Callable[[World], Awaitable[None]]:
    """A stored rule that Python has to judge."""

    async def change(world: World) -> None:
        await world.db.execute("DELETE FROM oe_smart_view WHERE id = $1", ODD)
        rule = {"id": "a", "selector": selector or {"ifc_class": "IfcWall"}, "action": "show", **changes}
        await view(world, ODD, "user", world.people["lead"], "lead", 9, rules=json.dumps([rule]))

    return change


EMPTY = [Case("no views", ROOT, check=lambda body: body == [])]

CASES = [
    Case("the views", ROOT, check=lambda body: [row["id"] for row in body[:3]] == [FEDERATED, PROJECT, OWN]),
    Case("of a kind", ROOT + "?scope_type=project", check=lambda body: body[0]["share_token"] is None),
    Case("of a project", ROOT + "?scope_type=project&scope_id={mine}", check=lambda body: len(body) == 1),
    Case("of a project that is not the caller's", ROOT + "?scope_type=project&scope_id={shared}"),
    Case("of no such kind", ROOT + "?scope_type=x", check=lambda body: body == []),
    Case("of a scope that is no id", ROOT + "?scope_id=x", expect=422, by="python"),
    Case("views of a project owner", ROOT, who="ben", check=lambda body: len(body) >= 3),
    Case("views without the archived project", ROOT, who="lead", check=lambda body: ARCHIVED not in str(body)),
    Case("views of an administrator", ROOT, who="admin", check=lambda body: len(body) == 1),
    Case("one view", ROOT + OWN, check=lambda body: body["share_token"] == "token-of-ann"),
    Case("a view of a project", ROOT + PROJECT, check=lambda body: body["share_token"] is None),
    Case("a view of a federation", ROOT + FEDERATED, check=lambda body: body["color_legend"] is None),
    Case("a view of an archived project", ROOT + ARCHIVED, who="lead"),
    Case("a view on a project the author does not own", ROOT + SHARED, expect=404),
    Case("a view of another user", ROOT + OF_BEN, expect=404),
    Case("a view of another user and an administrator", ROOT + OF_BEN, who="admin", expect=404),
    Case("an unknown view", ROOT + ID.format(99), expect=404),
    Case("no id", ROOT + "x", expect=400, by="python"),
    Case("the built-in views", ROOT + "presets", check=lambda body: len(body) == 6),
    *(
        Case(name, ROOT + ODD, who="lead", expect=None, by="python", before=change)
        for name, change in (
            ("a rule of no kind", refused(action="paint")),
            ("a rule for nothing", refused(selector={"ifc_class": " "})),
            ("a rule with more than Python knows", refused(extra=1)),
            ("a rule with a named color", refused(action_args={"color": "red"})),
            ("a rule with an order in decimals", refused(order=1.0)),
        )
    ),
]


BODY = {
    "POST " + ROOT: {"name": "Neu", "scope_id": "{case_me}"},
    "POST " + ROOT + "presets/{preset_id}/install": {"scope_type": "user", "scope_id": "{case_me}"},
    "PUT " + ROOT + "{view_id}": {"name": "Umbenannt"},
}
INSTALL = ROOT + "presets/walls_by_fire_rating/install"
ON_MINE = {"scope_type": "project", "scope_id": "{mine}"}


def post(name: str, path: str, body: dict | None, expect: int = 200, method: str = "POST", **how) -> Case:
    # leaves=None: the rows of the subscribers
    return Case(name, path, method=method, body=body, expect=expect, leaves=None, **how)


CASES += [
    post(
        "a new view of a project, every field",
        ROOT,
        ON_MINE
        | {
            "name": " Brandschutz ",
            "description": "Ü",
            "folder": "  ",
            "default_action": "hide_all",
            "rules": [
                {
                    "id": "a",
                    "selector": {"property": "P", "operator": "eq", "value": {"zz": 1, "a": 2}},
                    "action": "color",
                    "action_args": {"color_by_property": "FireRating", "opacity": 1},
                }
            ],
        },
        201,
    ),
    post("a new view on a federation", ROOT, {"name": "F", "scope_type": "federation", "scope_id": FEDERATION}, 201),
    post("a new view of another user", ROOT, {"name": "F", "scope_id": OF_BEN}, 403, by="python"),
    post(
        "a new view on a foreign project",
        ROOT,
        {"name": "F", "scope_type": "project", "scope_id": "{foreign}"},
        403,
        by="python",
    ),
    post("a new view without a name", ROOT, ON_MINE, 422, by="python"),
    post("a preset", INSTALL, ON_MINE, 201),
    post("a preset of three rules", ROOT + "presets/mep_by_discipline/install", ON_MINE, 201),
    post("a preset that is not there", ROOT + "presets/nothing/install", ON_MINE, 404, by="python"),
    post("a preset on a foreign project", INSTALL, ON_MINE | {"scope_id": "{foreign}"}, 403, by="python"),
    post("change every field", ROOT + OWN, {"name": "N", "description": "", "folder": "", "rules": []}, method="PUT"),
    post("change nothing", ROOT + OWN, {}, method="PUT"),
    post("change to what is there", ROOT + OWN, {"name": "View", "folder": "Brandschutz"}, method="PUT"),
    post("change the view of another author", ROOT + PROJECT, {"name": "N"}, 403, method="PUT", by="python"),
    post("change a view of another user", ROOT + OF_BEN, {"name": "N"}, 404, method="PUT", by="python"),
    post("delete a shared view", ROOT + OWN, None, 204, method="DELETE", again=404),
    post("delete the view of another author", ROOT + PROJECT, None, 403, method="DELETE", by="python"),
    post("delete no view", ROOT + "{nothing}", None, 404, method="DELETE", by="python"),
]
