"""Cases for the file tags of a project."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from kit import Case, World

API = "/api/v1/file-tags/"
ID = "f7a90000-0000-4000-8000-{:012}"
LIST = f"{API}?project_id={{shared}}"

TABLES = ["oe_file_tag_assignment", "oe_file_tag"]


async def seed(world: World) -> None:
    for at, (name, category) in enumerate((("zeta", "b"), ("Alpha", None), ("Ärger", "a"))):
        await world.add(
            "oe_file_tag", id=ID.format(at), project_id=world.projects["shared"], name=name.lower(),
            display_name=name, color="#ff0000", category=category, created_by_id=world.people["ann"] if at else None,
        )  # fmt: skip
    for number in range(2):
        await world.add("oe_file_tag_assignment", tag_id=ID.format(0), file_kind="document", file_id=ID.format(number),
                        assigned_at=datetime(2026, 3, 1, tzinfo=UTC))  # fmt: skip


EMPTY = [Case("no tags", LIST, check=lambda body: body == [])]

CASES = [
    Case("tags", LIST, check=lambda body: [tag["assignment_count"] for tag in body] == [0, 2, 0]),
    Case("one category", f"{LIST}&category=a", check=lambda body: len(body) == 1),
    Case("an empty category", f"{LIST}&category=", check=lambda body: body == []),
    Case("someone else's", f"{API}?project_id={{foreign}}", expect=404),
    Case("without a sign-in", LIST, who=None, expect=401),
]

# ── Writes ──

ROOT = "/api/v1/file-tags/{tag_id}/"
SEEDS = API + "seed-defaults/"
ZETA, ALPHA = ID.format(0), ID.format(1)
UNKNOWN = ID.format(99)
TAG = "oe_file_tag"
LINKED = "oe_file_tag_assignment"
OF_SHARED = "?project_id={shared}"


def at(tag: str, tail: str = "") -> str:
    return f"{API}{tag}/{tail}{OF_SHARED}"


NEW = {"project_id": "{shared}", "display_name": "New"}
BASE = {
    "PATCH " + ROOT: at(ALPHA),
    "DELETE " + ROOT: at(ALPHA),
    "POST " + ROOT + "assign/": at(ALPHA, "assign/"),
    "POST " + ROOT + "unassign/": at(ZETA, "unassign/"),
}
BODY = {
    "POST " + API: {"project_id": "{project_id}", "display_name": "New"},
    "PATCH " + ROOT: {"display_name": "Renamed"},
    "POST " + ROOT + "assign/": {"file_kind": "document", "file_ids": [ID.format(7)]},
    "POST " + ROOT + "unassign/": {"file_kind": "document", "file_ids": [ID.format(0)]},
}


def write(method: str, name: str, path: str, expect: int, rows: dict[str, int], body: Any = None, **how: Any) -> Case:
    """A write that leaves `rows`, and nothing when it is refused."""
    how.setdefault("who", "manager")
    how.setdefault("leaves", rows if expect < 300 else {})
    return Case(name, path, method=method, expect=expect, body=body, **how)


def new(case: str, expect: int, **fields: Any) -> Case:
    rows = {f"INSERT {TAG}": 1}
    return write("POST", case, API, expect, rows, {"project_id": "{shared}", **fields})


def files(name: str, tag: str, verb: str, expect: int, rows: dict[str, int], *numbers: int, **how: Any) -> Case:
    body = {"file_kind": "document", "file_ids": [ID.format(number) for number in numbers]}
    return write("POST", name, at(tag, verb + "/"), expect, rows, body, **how)


WRITES = [
    new("create: every field", 201, display_name="  Bau Phase 2 ", color="#ABC", category="custom"),
    new("create: a name of its own", 201, display_name="Ärger", name=" My  Tag! "),
    new("create: a name without letters", 201, display_name="Ü", name=""),
    new("create: a taken name", 409, display_name="Zeta"),
    write("POST", "create: odd colour", API, 422, {}, {**NEW, "color": "red"}, by="python"),
    write("POST", "create: stranger", API, 404, {}, NEW, who="stranger"),
    write(
        "PATCH",
        "update: every field",
        at(ALPHA),
        200,
        {f"UPDATE {TAG}": 1},
        {"display_name": "Beta", "color": "#00FF00", "category": "phase"},
    ),
    write("PATCH", "update: what it holds already", at(ALPHA), 200, {}, {"display_name": "Alpha", "category": None}),
    write("PATCH", "update: unknown", at(UNKNOWN), 404, {}, {"display_name": "x"}),
    write("PATCH", "update: foreign", f"{API}{ALPHA}/?project_id={{foreign}}", 404, {}, {"display_name": "x"}),
    write("DELETE", "delete: with its files", at(ZETA), 204, {f"DELETE {TAG}": 1, f"DELETE {LINKED}": 2}),
    write("DELETE", "delete: unknown", at(UNKNOWN), 404, {}),
    write("DELETE", "delete: stranger", at(ALPHA), 404, {}, who="stranger"),
    files("assign: one is new", ZETA, "assign", 200, {f"INSERT {LINKED}": 1}, 0, 5),
    files("assign: all there", ZETA, "assign", 200, {}, 0, 1),
    files("assign: a file twice", ALPHA, "assign", 0, {}, 5, 5, by="python"),
    files("assign: unknown tag", UNKNOWN, "assign", 404, {}, 5),
    files("unassign: two", ZETA, "unassign", 200, {f"DELETE {LINKED}": 2}, 0, 1, 8),
    files("unassign: nothing there", ALPHA, "unassign", 200, {}, 0),
    write("POST", "defaults", SEEDS + OF_SHARED, 200, {f"INSERT {TAG}": 8}),
    write("POST", "defaults: stranger", SEEDS + OF_SHARED, 404, {}, who="stranger"),
]
CASES += WRITES
