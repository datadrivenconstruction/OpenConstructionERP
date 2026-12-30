"""Cases written by users: own and shared ones, one case, the pins of a user."""

import json
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from kit import PEOPLE, Case, World

TABLES = ["oe_cases_pin", "oe_cases_user_case"]
ROOT = "/api/v1/cases/"
PINS = ROOT + "pins/"
START = datetime(2026, 3, 4, 5, 6, 7, tzinfo=UTC)
ID = "ca5eca5e-0000-4000-8000-0000000000{:02}"
OWN, SHARED, PRIVATE, OWN_SHARED, ODD = (ID.format(i) for i in range(5))
REORDER = PINS + "reorder"
FIRST, SECOND, OF_BEN = (ID.format(i) for i in range(20, 23))
BASE = {
    "GET " + ROOT + "{case_id}": ROOT + OWN_SHARED,
    "DELETE " + ROOT + "{case_id}": ROOT + "{case_me}",
    ROOT + "{case_id}/duplicate": ROOT + SHARED + "/duplicate",
}
QUERY = {"DELETE " + PINS: "&case_source=builtin&case_id=case-1"}
BODY = {
    "POST " + PINS: {"project_id": "{project_id}", "case_source": "builtin", "case_id": "new"},
    REORDER: {"project_id": "{project_id}", "pin_ids": ["{pin}"]},
    ROOT + "{case_id}/duplicate": {},
}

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
    for number in range(200):
        await add(world, ID.replace("ca5eca5e", f"{number:08x}").format(9), "ben", -number, [STEP], is_shared=True)
    for number, who in enumerate(PEOPLE):
        world.objects[f"case_{who}"] = ID.replace("ca5eca5e", f"{number:08x}").format(8)
        await add(world, world.objects[f"case_{who}"], who, -500, [STEP])
    await pin(world, "ann", "shared", 2, 1, id=SECOND)
    await pin(world, "ann", "shared", 1, 3, id=FIRST, note="Montag")
    await pin(world, "ann", "mine", 1, 2, case_source="custom", case_id=OWN)
    await pin(world, "ben", "shared", 0, 4, id=OF_BEN)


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

PIN, CASE = "oe_cases_pin", "oe_cases_user_case"


def to_pin(name: str, case_id: str, expect: int = 200, leaves: dict[str, int] | None = None, **how: Any) -> Case:
    sent = {"project_id": "{shared}", "case_source": "builtin", "case_id": case_id}
    sent |= {field: how.pop(field) for field in ("project_id", "case_source", "sort_order", "note") if field in how}
    return Case(name, PINS, method="POST", body=sent, expect=expect, leaves=leaves or {}, **how)


def unpin(name: str, query: str, expect: int = 204, leaves: dict[str, int] | None = None, **how: Any) -> Case:
    path = f"{PINS}?project_id={how.pop('project', '{shared}')}&{query}"
    return Case(name, path, method="DELETE", expect=expect, leaves=leaves or {}, **how)


def reorder(name: str, ids: list[str], places: list[str] | None, changes: int = 0, **how: Any) -> Case:
    if places is None:
        how = {"expect": 422, "by": "python", **how}
    else:
        how["check"] = lambda body: [(row["id"], row["sort_order"]) for row in body] == [*zip(places, range(9))]  # noqa: B905
    leaves = {f"UPDATE {PIN}": changes} if changes else {}
    return Case(name, REORDER, method="POST", body={"project_id": "{shared}", "pin_ids": ids}, leaves=leaves, **how)


def delete(name: str, id: str, expect: int = 204, **how: Any) -> Case:
    how.setdefault("leaves", {f"DELETE {CASE}": 1} if expect == 204 else {})
    return Case(name, ROOT + id, method="DELETE", expect=expect, **how)


def copy(name: str, id: str, title: Any, expect: int = 201, **how: Any) -> Case:
    leaves = {f"INSERT {CASE}": 1} if expect == 201 else {}
    path = f"{ROOT}{id}/duplicate"
    return Case(name, path, method="POST", body={"title": title}, expect=expect, **{"leaves": leaves, **how})


NEW = {f"INSERT {PIN}": 1}
WRITES = [
    to_pin("a new pin", "new", 201, NEW, sort_order=999, note=" Prüfen\n", check=lambda body: body["note"] == "Prüfen"),
    to_pin("a pin that is there", "case-1", check=lambda body: body["id"] == SECOND and body["sort_order"] == 2),
    to_pin("a pin that is there, new note", " case-1 ", 200, {f"UPDATE {PIN}": 1}, note="Dienstag", sort_order=7),
    to_pin("a pin that is there, same note", "case-3", note="Montag"),
    to_pin("a pin that is there, no note", "case-3", note=" ", check=lambda body: body["note"] == "Montag"),
    to_pin("an own case", OWN, 201, NEW, case_source="custom"),
    to_pin("a shared case", SHARED, 201, NEW, case_source="custom"),
    to_pin("a private case of someone else", PRIVATE, 404, case_source="custom"),
    to_pin("the same, German", PRIVATE, 404, case_source="custom", headers={"Accept-Language": "de"}),
    to_pin("an unknown case", ID.format(99), 404, case_source="custom"),
    to_pin("an own case that is no id", "first", 422, case_source="custom", by="python"),
    to_pin("a place too far", "new", 422, sort_order=1000, by="python"),
    to_pin("a place that is null", "new", 422, sort_order=None, by="python"),
    to_pin("no case", " ", 422, by="python"),
    to_pin("another source", "new", 422, case_source="other", by="python"),
    to_pin("a project of someone else", "new", 404, project_id="{own}"),
    to_pin("pinned twice", "new", 201, NEW, again=200),
    to_pin("pinned five times at once", "new", 0, NEW, together=5),
    unpin("a pin", "case_source=builtin&case_id=case-1", leaves={f"DELETE {PIN}": 1}),
    unpin("a pin of someone else", "case_source=builtin&case_id=case-4"),
    unpin("no such source", "case_source=other&case_id=case-1"),
    unpin("a long source", "case_source=" + "x" * 17 + "&case_id=case-1", 422, by="python"),
    unpin("no case", "case_source=builtin", 422, by="python"),
    unpin("a project of someone else", "case_source=builtin&case_id=case-1", 404, project="{own}"),
    unpin("unpinned twice", "case_source=builtin&case_id=case-1", leaves={f"DELETE {PIN}": 1}, again=204),
    unpin("unpinned at once", "case_source=builtin&case_id=case-1", leaves={f"DELETE {PIN}": 1}, together=4),
    reorder("the other way round", [SECOND, FIRST], [SECOND, FIRST], 1),
    reorder("only the first", [FIRST], [FIRST, SECOND], 2),
    reorder("others and twice", [OF_BEN, SECOND, ID.format(99), SECOND], [SECOND, FIRST], 1),
    reorder("no pin at all", [], None),
    reorder("a pin that is no id", ["first"], None),
    reorder("sorted twice", [FIRST], [FIRST, SECOND], 2, again=200),
    reorder("sorted at once", [FIRST], [FIRST, SECOND], 2, together=4),
    delete("a pinned case", OWN, leaves={f"DELETE {PIN}": 1, f"DELETE {CASE}": 1}),
    delete("a shared case of someone else", SHARED, 403),
    delete("a shared case of someone else, German", SHARED, 403, headers={"Accept-Language": "de"}),
    delete("a private case of someone else", PRIVATE, 404),
    delete("an unknown case", ID.format(99), 404),
    delete("deleted twice", OWN_SHARED, again=404),
    delete("deleted at once", OWN_SHARED, 0, together=4, statuses=(204, 404), leaves={f"DELETE {CASE}": 1}),
    copy("a copy", OWN, None, check=lambda body: body["title"] == "How we tender (copy)" and body["can_edit"]),
    copy("a copy with a title", SHARED, "  Angebot „neu“ ", check=lambda body: body["title"] == "Angebot „neu“"),
    copy("a copy with an empty title", OWN_SHARED, " ", check=lambda body: body["is_shared"] is False),
    copy("a long title", OWN, "x" * 201, 422, by="python"),
    copy("a title that is a number", OWN, 5, 422, by="python"),
    copy("a private case of someone else", PRIVATE, None, 404),
    copy("copied twice", OWN, None, again=201, leaves={f"INSERT {CASE}": 2}),
    copy("copied at once", OWN, "x", together=3, leaves={f"INSERT {CASE}": 3}),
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
    Case("no id", ROOT + "first", expect=400, by="python"),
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
    *WRITES,
]
