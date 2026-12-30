"""Cases written by users: own and shared ones, one case, the pins of a user."""

import json
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta

from kit import Case, World

TABLES = ["oe_cases_pin", "oe_cases_user_case"]
ROOT = "/api/v1/cases/"
PINS = ROOT + "pins/"
START = datetime(2026, 3, 4, 5, 6, 7, tzinfo=UTC)
ID = "ca5eca5e-0000-4000-8000-0000000000{:02}"
OWN, SHARED, PRIVATE, OWN_SHARED, ODD = (ID.format(i) for i in range(5))
BASE = {ROOT + "{case_id}": ROOT + OWN}

STEP = {"id": "s1", "title": "Open the bill", "to": "/projects/:projectId/boq?tab=cost"}
FULL = {
    "id": " s2 ",
    "title": " Prüfen ",
    "what": "Look\n",
    "why": "",
    "module_label": "BOQ",
    "to": " /boq ",
    "icon": "table",
    "inputs": [" drawing ", "", "  ", "list"],
    "outputs": ["bill"],
    "inputs_hint": "what you need",
    "outputs_hint": "what you get",
    "of_old": 5,
}


async def add(world: World, id: str, owner: str, minutes: int, steps: object = (), **values: object) -> None:
    row = {
        "title": "How we tender",
        "description": "",
        "long_description": "",
        "category": "tendering",
        "company_types": "[]",
        "roles": "[]",
        "stage": "",
        "est_minutes": 10,
        "icon": "",
        "steps": json.dumps(steps),
        "source_playbook_id": "",
        "is_shared": False,
        "created_at": START,
        "updated_at": START + timedelta(minutes=minutes),
    }
    await world.add("oe_cases_user_case", id=id, owner_id=world.people[owner], **{**row, **values})


async def pin(world: World, who: str, project: str, order: int, minutes: int, **values: object) -> None:
    row = {
        "case_source": "builtin",
        "case_id": f"case-{minutes}",
        "note": "",
        "created_at": START + timedelta(minutes=minutes),
        "updated_at": START,
    }
    await world.add(
        "oe_cases_pin",
        user_id=world.people[who],
        project_id=world.projects[project],
        sort_order=order,
        **{**row, **values},
    )


async def seed(world: World) -> None:
    lists = {"company_types": '["gc", "Büro"]', "roles": '["estimator"]'}
    await add(world, OWN, "ann", 1, [STEP, FULL], **lists, stage="bid", icon="hammer", long_description="Zeile\n2")
    await add(world, SHARED, "ben", 2, [STEP], is_shared=True, category="site", source_playbook_id="first-boq")
    await add(world, PRIVATE, "ben", 3)
    await add(world, OWN_SHARED, "ann", 4, is_shared=True, est_minutes=600)
    for number in range(world.scale * 50):
        await add(world, ID.replace("ca5eca5e", f"{number:08x}").format(9), "ben", -number, [STEP], is_shared=True)
    await pin(world, "ann", "shared", 2, 1)
    await pin(world, "ann", "shared", 1, 3, note="Montag")
    await pin(world, "ann", "mine", 1, 2, case_source="custom", case_id=OWN)
    await pin(world, "ben", "shared", 0, 4)


def refused(**changes: object) -> Callable[[World], Awaitable[None]]:
    """A stored case whose step Python has to judge."""

    async def change(world: World) -> None:
        await world.db.execute("DELETE FROM oe_cases_user_case WHERE id = $1", ODD)
        await add(world, ODD, "lead", 9, [{**STEP, **changes}])

    return change


EMPTY = [
    Case("no cases", ROOT, check=lambda body: body == []),
    Case("no pins", PINS, check=lambda body: body == []),
]

CASES = [
    Case("own and shared", ROOT, check=lambda body: [row["id"] for row in body[:3]] == [OWN_SHARED, SHARED, OWN]),
    Case("only own", ROOT + "?mine_only=true", check=lambda body: all(row["can_edit"] for row in body)),
    Case("a category", ROOT + "?category=site", check=lambda body: len(body) == 1 and not body[0]["can_edit"]),
    Case("no such category", ROOT + "?category=nothing", check=lambda body: body == []),
    Case("an empty category", ROOT + "?category=&mine_only=false"),
    Case("a long category", ROOT + "?category=" + "x" * 33, expect=422, by="python"),
    Case("a stranger sees shared ones", ROOT, who="stranger", check=lambda body: len(body) >= 2),
    Case("an administrator does not see private ones", ROOT, who="admin", check=lambda body: PRIVATE not in str(body)),
    Case("one case", ROOT + OWN, check=lambda body: body["steps"][1]["inputs"] == ["drawing", "list"]),
    Case("a shared case", ROOT + SHARED, check=lambda body: body["can_edit"] is False),
    Case("a private case", ROOT + PRIVATE, expect=404),
    Case("a private case and an administrator", ROOT + PRIVATE, who="admin", expect=404),
    Case("an unknown case", ROOT + ID.format(99), expect=404),
    Case("no id", ROOT + "first", expect=422, by="python"),
    Case("pins", PINS, check=lambda body: [row["case_id"] for row in body] == [OWN, "case-3", "case-1"]),
    Case("pins of a project", PINS + "?project_id={shared}", check=lambda body: len(body) == 2),
    Case("pins of a project that is not the caller's", PINS + "?project_id={own}", expect=404),
    Case("pins of an unknown project", PINS + f"?project_id={ID.format(99)}", expect=404),
    Case("pins of no project", PINS + "?project_id=x", expect=422, by="python"),
    *(
        Case(name, ROOT + ODD, who="lead", expect=None, by="python", before=refused(**changes))
        for name, changes in (
            ("a step to another host", {"to": "//evil.example/x"}),
            ("a step up the path", {"to": "/../admin"}),
            ("a step without a title", {"title": " "}),
            ("a step with a number", {"what": 5}),
            ("a step with too many things", {"inputs": ["x"] * 13}),
        )
    ),
]
