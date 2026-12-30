"""Cases for the file tags of a project."""

from __future__ import annotations

from datetime import UTC, datetime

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

QUERY = {API: "project_id={shared}"}
