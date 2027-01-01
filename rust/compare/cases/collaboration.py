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
