"""Markups: the stamp templates of everybody and of a project, and the changes of scales, stamps and comments."""

import json
from datetime import UTC, datetime, timedelta

from kit import Case, World

ROOT = "/api/v1/markups/stamps/templates/"
OF_SHARED = ROOT + "?project_id={shared}"

TABLES = ["oe_markups_stamp_template"]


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
TABLES += [SCALES, COMMENTS]
SCALE_LIST = "/api/v1/markups/scales/"
SCALE = SCALE_LIST + "{scale}"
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
    for table, name in ((SCALES, "scale"), (STAMPS, "stamp"), (MARKUPS, "markup")):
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
    post("a scale in square metres", SCALE_LIST, {**NEW_SCALE, "unit_label": "m2"}, by="python"),
    post("a scale of no length", SCALE_LIST, {**NEW_SCALE, "real_distance": 0}, 422, by="python"),
    delete("delete a scale", SCALE, leaves={f"DELETE {SCALES}": 1}),
    delete("a scale of somebody else", SCALE, 404, who="manager", by="python"),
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
