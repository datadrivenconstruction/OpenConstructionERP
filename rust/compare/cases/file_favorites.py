"""Starring and unstarring files."""

from datetime import UTC, datetime
from typing import Any

from kit import Case, World

TABLES = ["oe_file_favorite"]
PATH = "/api/v1/file-favorites/"
START = datetime(2026, 4, 2, 3, 4, 5, tzinfo=UTC)


async def seed(world: World) -> None:
    for who, project, file, pinned in (
        ("ann", "shared", "kept", False),
        ("ann", "shared", "gone", True),
        ("ben", "shared", "bens", False),
        ("ann", "mine", "elsewhere", False),
    ):
        await world.add(
            "oe_file_favorite", created_at=START, updated_at=START, user_id=world.people[who],
            project_id=world.projects[project], file_kind="document", file_id=file, pinned=pinned,
        )  # fmt: skip


def body(file: str, project: str = "{shared}", **more: Any) -> dict[str, Any]:
    return {"project_id": project, "file_kind": "document", "file_id": file, **more}


def star(name: str, sent: dict[str, Any], expect: int = 200, **how: Any) -> Case:
    return Case(name, PATH, method="POST", body=sent, expect=expect, **how)


def off(name: str, file: str, project: str = "{shared}", expect: int = 204, **how: Any) -> Case:
    query = f"?project_id={project}&file_kind=document&file_id={file}"
    return Case(name, PATH + query, method="DELETE", expect=expect, **how)


ADD, CHANGE = {"INSERT oe_file_favorite": 1}, {"UPDATE oe_file_favorite": 1}
BODY = {"POST " + PATH: body("new")}
QUERY = {"DELETE " + PATH: "?project_id={shared}&file_kind=document&file_id=gone"}
EMPTY: list[Case] = []
CASES = [
    star("a new star", body(" neu ", pinned=True), 201, leaves=ADD, again=200),
    star("a star again", body("kept"), leaves={}),
    star("pin a star", body("kept", pinned=True), leaves=CHANGE),
    star("stars at once", body("together"), 0, together=4, statuses=(200, 201), leaves=ADD),
    star("the same file another person has", body("bens"), 201, leaves=ADD),
    star("a kind Python does not know", {**body("x"), "file_kind": "other"}, 422, by="python"),
    star("no file", body("  "), 422, by="python"),
    star("someone else's project", body("x", "{foreign}"), 404, who="stranger", leaves={}),
    star("no sign-in", body("x"), 401, who=None),
    off("take a star off", "gone", leaves={"DELETE oe_file_favorite": 1}, again=204),
    off("take off at once", "gone", together=4, statuses=(204,)),
    off("a star of someone else", "bens", leaves={}),
    off("no such star", "nothing", leaves={}),
    off("in someone else's project", "kept", "{foreign}", 404, who="stranger", leaves={}),
]
