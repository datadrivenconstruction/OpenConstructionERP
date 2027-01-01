"""File trash: forgetting one entry."""

from __future__ import annotations

from typing import Any

from kit import Case, World

TRASH = "oe_file_trash"
TABLES = [TRASH]
ROOT = "/api/v1/file-trash/"
ID = "f17a0000-0000-4000-8000-0000000000{:02}"
MINE, THEIRS, UNKNOWN = (ID.format(i) for i in (1, 2, 99))


async def seed(world: World) -> None:
    for id, project in ((MINE, "shared"), (THEIRS, "foreign")):
        await world.fill(
            TRASH, id=id, project_id=world.projects[project], original_id=id, restore_token="token",
            payload_json="{}",
        )  # fmt: skip


ONE = ROOT + "{trash_id}"
BASE = {"DELETE " + ONE: ROOT + MINE}
BODY = {"DELETE " + ONE: {"confirm_token": "token"}}


def purge(name: str, token: Any = "token", id: str = MINE, expect: int = 204, who: str = "manager", **how: Any) -> Case:
    if expect not in (204, 0):
        how.setdefault("leaves", {})
    body = {"confirm_token": token}
    return Case(name, ROOT + id, method="DELETE", body=body, expect=expect, who=who, **how)


GONE = {f"DELETE {TRASH}": 1}
EMPTY: list[Case] = []
CASES = [
    purge("an entry forgotten", " token ", leaves=GONE),
    purge("another token", "other", expect=403, by="python"),
    purge("an empty token", "", expect=422, by="python"),
    purge("by an editor", expect=403, who="ann"),
    purge("a foreign entry", id=THEIRS, expect=404, who="lead"),
    purge("an unknown entry", id=UNKNOWN, expect=404, by="python"),
    purge("forgotten twice", again=404),
    purge("forgotten at once", expect=0, together=4, statuses=(204, 404), leaves=GONE),
]
