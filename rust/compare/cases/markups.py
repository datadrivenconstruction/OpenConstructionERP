"""Markups: the stamp templates of everybody and of a project, and the changes of scales, stamps and comments."""

import json
from datetime import UTC, datetime, timedelta

from kit import (
    Case,
    Reader,
    World,
    as_sent,
)

ROOT = "/api/v1/markups/stamps/templates/"
OF_SHARED = ROOT + "?project_id={shared}"

TABLES = ["oe_markups_stamp_template", "oe_markups_comment", "oe_markups_markup"]
#: Python counts the rows as they come, so the names of its counts are in no order.
UNORDERED = {"GET /api/v1/markups/summary/"}


async def seed(world: World) -> None:
    start = datetime(2026, 3, 1, 8, 0, 0, tzinfo=UTC)
    rows = (
        ("predefined", None, True),
        ("predefined", None, False),
        ("custom", None, True),
        ("custom", "shared", True),
        ("predefined", "shared", True),
        ("custom", "foreign", True),
        ("custom", "shared", False),
    )
    for i, (category, project, active) in enumerate(rows):
        await world.add(
            "oe_markups_stamp_template",
            project_id=world.projects[project] if project else None,
            owner_id=world.people["ann"] if i % 2 else "system",
            name=f"{9 - i} Geprüft",
            category=category,
            text="GEPRÜFT",
            color="#22c55e",
            background_color=None if i % 2 else "#ffffff",
            icon=None,
            include_date=i % 2 == 0,
            include_name=True,
            is_active=active,
            metadata=json.dumps({"n": i} if i % 2 else {}),
            created_at=start + timedelta(seconds=i),
            updated_at=start + timedelta(seconds=i),
        )

    await commented(world)


async def commented(world: World) -> None:
    """A markup of "shared", one of "own" and one of "foreign", with comments of two authors."""
    for name, project in (("open", "shared"), ("lead", "own"), ("far", "foreign")):
        markup = await world.add(
            "oe_markups_markup",
            project_id=world.projects[project],
            type="note",
            color="#3b82f6",
            line_width=2,
            opacity=1.0,
            status="active",
            layer="default",
            page=1,
            geometry="{}",
            author_id=world.people["ann"],
            created_by=world.people["ann"],
            metadata="{}",
        )
        world.objects[f"markup_{name}"] = markup
        for who in ("ann", "ben"):
            world.objects[f"note_{name}_{who}"] = await world.add(
                "oe_markups_comment", markup_id=markup, user_id=world.people[who], body="Prüfen"
            )


def count(n: int):
    return lambda b: len(b) == n


EMPTY = [Case("stamps, no rows", ROOT)]

CASES = [
    Case("stamps of no project", ROOT, check=count(2)),
    Case("stamps of a project", OF_SHARED, check=count(3)),
    Case("stamps, any role", ROOT, who="viewer"),
    Case("stamps, no token", ROOT, who=None, expect=401),
    Case("stamps of a foreign project", ROOT + "?project_id={foreign}", who="stranger", expect=404),
    Case("stamps of an unknown project", ROOT + "?project_id={none}", expect=404),
    Case("stamps, project that is none", ROOT + "?project_id=nothing", expect=422, by="python"),
]

STAMPS, SCALES = TABLES[0], "oe_markups_scale_config"
MARKUPS, COMMENTS = "oe_markups_markup", "oe_markups_comment"
TABLES += [SCALES]
SCALE_LIST = "/api/v1/markups/scales/"
SCALE = SCALE_LIST + "{scale}"
MY_SCALE = SCALE_LIST + "{scale_me}"
KEEPERS = ("manager", "admin", "superuser")
STAMP = ROOT + "{stamp}"
REMARKS = "/api/v1/markups/{markup}/comments/"
NOWHERE = "7c2e0000-0000-4000-8099-000000000001"
NEW_SCALE = {"document_id": " doc ", "pixels_per_unit": 12.5, "real_distance": 3, "calibration_points": {"a": [1, 2]}}
NEW_STAMP = {"name": " Seen ", "text": "SEEN", "metadata": {"k": "v"}}


async def arrive(world: World) -> None:
    """A scale, a template of a project and a markup that only the changes need."""
    world.objects["scale"] = await world.fill(
        SCALES,
        document_id="d",
        page=1,
        unit_label="m",
        calibration_points="{}",
        created_by=world.people["ann"],
    )
    # Only its own person may remove a scale, so everybody who holds the right has one.
    for who in KEEPERS:
        world.objects[f"scale_{who}"] = await world.fill(
            SCALES,
            document_id=who,
            page=1,
            unit_label="m",
            calibration_points="{}",
            created_by=world.people[who],
        )
    world.objects["stamp"] = await world.fill(
        STAMPS,
        project_id=world.projects["shared"],
        owner_id=world.people["ann"],
        name="S",
        text="S",
        category="custom",
        metadata='{"a": 1}',
    )
    world.objects["markup"] = await world.fill(MARKUPS, project_id=world.projects["shared"])


async def leave(world: World) -> None:
    for table, name in (*((SCALES, f"scale_{who}") for who in KEEPERS), (SCALES, "scale"), (STAMPS, "stamp"), (MARKUPS, "markup")):
        await world.db.execute(f"DELETE FROM {table} WHERE id = $1", world.objects[name])


def post(name: str, path: str, body=None, expect: int = 201, **how) -> Case:  # noqa: ANN001, ANN003
    return Case(name, path, method="POST", body=body, expect=expect, **how)


def patch(name: str, path: str, body, expect: int = 200, **how) -> Case:  # noqa: ANN001, ANN003
    return Case(name, path, method="PATCH", body=body, expect=expect, **how)


def delete(name: str, path: str, expect: int = 204, **how) -> Case:  # noqa: ANN001, ANN003
    return Case(name, path, method="DELETE", expect=expect, **how)


BODY = {
    f"POST {SCALE_LIST}": NEW_SCALE,
    f"POST {ROOT}": NEW_STAMP,
    f"PATCH {ROOT}{{template_id}}": {"name": "n"},
    "POST /api/v1/markups/{markup_id}/comments/": {"body": "b"},
}

CASES += [
    post("a new scale", SCALE_LIST, NEW_SCALE),
    post("a scale in square metres", SCALE_LIST, {**NEW_SCALE, "unit_label": "m2"}, 422, by="python"),
    post("a scale of no length", SCALE_LIST, {**NEW_SCALE, "real_distance": 0}, 422, by="python"),
    delete("delete a scale", MY_SCALE, who="manager", leaves={f"DELETE {SCALES}": 1}),
    delete("delete a scale twice", MY_SCALE, who="manager", again=404, leaves={f"DELETE {SCALES}": 1}),
    delete("a scale of somebody else", SCALE, 404, who="manager", leaves={}),
    delete("a scale nobody has", SCALE_LIST + NOWHERE, 404, who="manager", leaves={}),
    post("a new stamp", ROOT, NEW_STAMP),
    post("a stamp of a project", ROOT, {**NEW_STAMP, "project_id": "{shared}", "include_date": False}),
    post("a stamp without a text", ROOT, {"name": "n"}, 422, by="python"),
    patch("change a stamp", STAMP, {"name": "T", "icon": None, "is_active": False, "metadata": {"b": 2}}),
    patch("change nothing of a stamp", STAMP, {}, leaves={}),
    patch("a stamp, an outsider", STAMP, {"name": "T"}, 404, who="stranger", leaves={}),
    patch("change an unknown stamp", ROOT + NOWHERE, {}, 404, by="python"),
    delete("delete a stamp", STAMP, leaves={f"DELETE {STAMPS}": 1}),
    post("a comment", REMARKS, {"body": " gut "}),
    post("a comment of a viewer", REMARKS, {"body": "ok"}, who="viewer"),
    post("an empty comment", REMARKS, {"body": " "}, 422, by="python"),
    post("a comment on no markup", f"/api/v1/markups/{NOWHERE}/comments/", {"body": "b"}, 404, by="python"),
]


# Removing a comment.
def note(name: str, markup: str, comment: str, expect: int = 204, **how) -> Case:
    path = f"/api/v1/markups/{{markup_{markup}}}/comments/{{{comment}}}/"
    rows = {"DELETE oe_markups_comment": 1} if expect == 204 else {}
    how = {"who": "ann", "leaves": rows} | how
    return Case(name, path, method="DELETE", expect=expect, **how)


CASES += [
    note("remove my comment", "open", "note_open_ann"),
    note("remove my comment twice", "open", "note_open_ann", again=404),
    note("remove the comment of another", "open", "note_open_ben", 403),
    note("remove as the owner of the project", "lead", "note_lead_ann", who="lead"),
    note("remove a comment of another markup", "open", "note_lead_ann", 404),
    note("remove an unknown comment", "open", "none", 404),
    note("remove a comment of a foreign project", "far", "note_far_ann", 404, by="rust"),
]

LIST = "/api/v1/markups/"
ONE = LIST + "{markup_id}"
IN_SHARED = LIST + "?project_id={shared}"
COUNTS = LIST + "summary/?project_id={shared}"
BASE = {
    "GET " + ONE: LIST + "{markup_open}",
    "GET " + ONE + "/comments/": LIST + "{markup_open}/comments/",
    f"DELETE {SCALE_LIST}{{config_id}}": MY_SCALE,
}
READERS = {
    f"DELETE {ONE}/comments/{{comment_id}}/": Reader(("ann", "ben"), admin=False, by="rust"),
}
# Reads go before the changes, which alter the same rows.
CASES[:0] = [
    Case("markups of a project", IN_SHARED),
    Case("markups filtered", IN_SHARED + "&type=note&status=active&layer=default&document_page=1&limit=1"),
    Case("markups of nobody", IN_SHARED + "&unassigned=true&offset=1"),
    Case("markups searched", IN_SHARED + "&query=not"),
    Case("markups from outside", IN_SHARED, who="stranger", expect=404),
    Case("markups without a project", LIST, expect=422, by="python"),
    Case("too many markups", IN_SHARED + "&limit=201", expect=422, by="python"),
    Case("one markup", LIST + "{markup_open}", check=lambda b: b["author_name"] is not None),
    Case("a markup of others", LIST + "{markup_far}", expect=404),
    Case("a markup from outside", LIST + "{markup_open}", who="stranger", expect=404),
    Case("an unknown markup", f"{LIST}{NOWHERE}", expect=404, by="python"),
    Case("comments", LIST + "{markup_open}/comments/", check=lambda b: len(b) == 2),
    Case("comments from outside", LIST + "{markup_open}/comments/", who="stranger", expect=404),
    Case("the counts", COUNTS, check=lambda b: b["total_markups"] >= 1),
    Case("the counts from outside", COUNTS, who="stranger", expect=404),
]


# A create answers its objects as they were written, not in the order jsonb keeps.
CASES += [
    as_sent(CASES, "a new stamp", "metadata"),
]
# Entering and changing markups.

BULK = LIST + "bulk/"
EXPORT = LIST + "export/?project_id={shared}"
NEW = {"project_id": "{shared}", "type": "text", "text": " Riss – Wand ", "geometry": {"points": [{"x": 1.5, "y": 2}]}}
MEASURED = {**NEW, "type": "distance", "measurement_value": 3, "measurement_unit": "m"}
ADDED = {f"INSERT {MARKUPS}": 1}
CHANGED = {f"UPDATE {MARKUPS}": 1, "INSERT oe_activity_log": 1}
OPEN = LIST + "{markup}"


def entered(name: str, body, expect: int = 201, path: str = LIST, **how) -> Case:  # noqa: ANN001, ANN003
    how = {"leaves": ADDED if expect == 201 else {}} | how
    return Case(name, path, method="POST", body=body, expect=expect, **how)


def altered(name: str, body, expect: int = 200, path: str = OPEN, **how) -> Case:  # noqa: ANN001, ANN003
    how = {"leaves": CHANGED if expect == 200 else {}} | how
    return Case(name, path, method="PATCH", body=body, expect=expect, **how)


SENT = {**NEW, "project_id": "{project_id}"}
BODY |= {f"POST {LIST}": SENT, f"POST {BULK}": {"markups": [NEW]}, f"PATCH {ONE}": {"label": "l"}}

CASES += [
    entered("a new markup", NEW),
    entered("a measurement", MEASURED),
    entered("a distance in square metres", {**MEASURED, "measurement_unit": "m2"}, 422, by="python"),
    entered("a point far away", {**NEW, "geometry": {"x": 2e9}}, 400, by="python"),
    entered("a markup of no kind", {**NEW, "type": "note"}, 422, by="python"),
    entered("a markup, a viewer", NEW, 403, who="viewer"),
    entered("a markup, an outsider", NEW, 404, who="stranger"),
    entered("a markup entered twice", NEW, again=201, leaves={f"INSERT {MARKUPS}": 2}),
    entered("two markups", {"markups": [NEW, MEASURED]}, path=BULK, leaves={f"INSERT {MARKUPS}": 2}),
    entered("no markups", {"markups": []}, 422, path=BULK, by="python"),
    entered(
        "markups, one of a foreign project", {"markups": [NEW, {**NEW, "project_id": "{foreign}"}]}, 404, path=BULK
    ),
    entered("markups, a viewer", {"markups": [NEW]}, 403, path=BULK, who="viewer"),
    altered("a new label", {"label": " Neu ", "text": None}),
    altered("a new state", {"status": "resolved", "metadata": {"a": 1}}),
    altered("a new measurement", {"type": "area", "measurement_value": 2.5, "measurement_unit": "m2"}),
    altered("a negative measurement", {"type": "area", "measurement_value": -1}, 422, by="python"),
    altered("nothing of a markup", {}, leaves={}),
    altered("a markup, an unknown one", {"label": "x"}, 404, path=LIST + NOWHERE, by="python"),
    altered("a markup of a foreign project", {"label": "x"}, 404, path=LIST + "{markup_far}", who="stranger"),
    altered("a markup, a viewer", {"label": "x"}, 403, who="viewer"),
    altered(
        "a markup changed at once",
        {"label": "x"},
        together=3,
        leaves={f"UPDATE {MARKUPS}": 1, "INSERT oe_activity_log": 3},
    ),
    Case("the list as a file", EXPORT, check=None),
    Case("the list as a file, filtered", EXPORT + "&type=note&status=active"),
    Case("the list as a file, another form", EXPORT + "&format=xlsx", expect=422, by="python"),
    Case("the list as a file, an outsider", EXPORT, who="stranger", expect=404),
]
