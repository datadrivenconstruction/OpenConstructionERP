"""Markups: the stamp templates of everybody and of a project."""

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
