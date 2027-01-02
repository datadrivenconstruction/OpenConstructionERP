"""Deleting a comment."""

from typing import Any

from kit import Case, Reader, World

TABLES = ["oe_collaboration_comment"]
ROOT = "/api/v1/collaboration/comments/"
ID = "c0110000-0000-4000-8000-0000000000{:02}"


async def seed(world: World) -> None:
    for at, (who, deleted) in enumerate((("ann", False), ("ann", True), ("ben", False)), start=1):
        await world.add(
            "oe_collaboration_comment", id=ID.format(at), entity_type="task", entity_id=ID.format(90),
            author_id=world.people[who], text="Prüfen Δ", comment_type="comment", is_deleted=deleted,
            metadata="{}",
        )  # fmt: skip


def drop(name: str, at: int, expect: int = 204, **how: Any) -> Case:
    return Case(name, ROOT + ID.format(at), method="DELETE", expect=expect, **how)


ONE = {"UPDATE oe_collaboration_comment": 1}
BASE = {"DELETE " + ROOT + "{comment_id}": ROOT + ID.format(1)}
READERS = dict.fromkeys(BASE, Reader(("ann",), refused=403, admin=False, by="rust"))
EMPTY: list[Case] = []
CASES = [
    drop("delete a comment", 1, leaves=ONE, again=204),
    drop("delete a deleted comment", 2, leaves={}),
    drop("delete at once", 1, together=4, statuses=(204,)),
    drop("delete someone else's comment", 3, 403, leaves={}),
    drop("delete no comment", 99, 404, leaves={}),
    drop("delete, viewer", 1, 403, who="viewer", leaves={}),
    drop("delete, no sign-in", 1, 401, who=None),
]


# -- create_viewpoint ----------------------------------------------------------------------------

VIEWPOINTS = "/api/v1/collaboration/viewpoints/"
TABLES = [*TABLES, "oe_collaboration_viewpoint"]
MADE = {"INSERT oe_collaboration_viewpoint": 1}
_delete_seed = seed


async def seed(world: World) -> None:  # noqa: F811
    await _delete_seed(world)
    task = await world.fill("oe_tasks_task", project_id=world.projects["mine"])
    other = await world.fill("oe_tasks_task", project_id=world.projects["mine"])
    foreign = await world.fill("oe_tasks_task", project_id=world.projects["foreign"])
    world.objects |= {"vp_task": task, "vp_other": other, "vp_foreign": foreign}
    await world.add(
        "oe_collaboration_comment", id=ID.format(5), entity_type="task", entity_id=task,
        author_id=world.people["ann"], text="x", comment_type="comment", is_deleted=False, metadata="{}",
    )  # fmt: skip


def spot(kind: str, record: str, **values: Any) -> dict[str, Any]:
    return {"entity_type": kind, "entity_id": record, "viewpoint_type": "general", "data": {"z": 1, "a": [2]}, **values}


def mark(name: str, body: dict[str, Any], expect: int = 201, **how: Any) -> Case:
    how.setdefault("leaves", MADE if expect == 201 else {})
    return Case(name, VIEWPOINTS, method="POST", body=body, expect=expect, **how)


BODY = {"POST " + VIEWPOINTS: spot("project", "{shared}")}
CASES = [
    *CASES,
    mark("a viewpoint of a project", spot("project", "{shared}")),
    mark("a viewpoint of a task", spot("task", "{vp_task}", viewpoint_type="bim_section", metadata={"b": 1, "aa": 2})),
    mark("a viewpoint on a comment", spot("task", "{vp_task}", comment_id=ID.format(5))),
    mark("on a comment of another record", spot("task", "{vp_other}", comment_id=ID.format(5)), 400),
    mark("on no comment", spot("task", "{vp_task}", comment_id=ID.format(99)), 404),
    mark("of no task", spot("task", ID.format(77)), 404),
    mark("of a foreign task", spot("task", "{vp_foreign}"), 404),
    mark("of a foreign project", spot("project", "{foreign}"), 404),
    mark("of an unknown kind", spot("drawing", "{vp_task}"), 400, by="python"),
    mark("of a word for an id", spot("task", "x"), 404, by="python"),
    mark("of no kind of view", spot("project", "{shared}", viewpoint_type="plan"), 422, by="python"),
    mark("with null metadata", spot("project", "{shared}", metadata=None), 422, by="python"),
    mark("a viewpoint at once", spot("project", "{shared}"), together=3, leaves={"INSERT oe_collaboration_viewpoint": 3}),
]
