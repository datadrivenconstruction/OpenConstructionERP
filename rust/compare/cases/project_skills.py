"""Project skills: the generated rows, and a skill with several versions."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta

from generated.project_skills import CASES as WRITTEN
from generated.project_skills import ROWS
from kit import Case, World, put

ROOT = "/api/v1/project-skills/"
SKILL = ROOT + ROWS["oe_project_skills_skill"][0]["id"]
VERSIONS = SKILL + "/versions"

TABLES = ["oe_project_skills_version", "oe_project_skills_skill"]


async def seed(world: World) -> None:
    await put(world, ROWS)
    start = datetime(2026, 3, 1, tzinfo=UTC)
    for number in (101, 102, 103):
        await world.add(
            "oe_project_skills_version",
            skill_id=ROWS["oe_project_skills_skill"][0]["id"],
            project_id=world.projects["shared"],
            version=number,
            snapshot='{"title": "Ünïcode", "n": 1.5}',
            change_note="",
            created_at=start + timedelta(seconds=number),
        )


def ours(case: Case) -> Case:
    """Rust refuses a foreign record itself, with the words Python uses."""
    return replace(case, by="rust") if case.name.endswith("a row of a foreign project") else case


EMPTY = [Case("a skill, no rows", SKILL, expect=404, by="python")]

CASES = [
    *map(ours, WRITTEN),
    Case("versions, one page", VERSIONS + "?limit=2&offset=1", check=lambda b: b["total"] == 4),
    Case("versions, newest first", VERSIONS, check=lambda b: b["items"][0]["version"] == 103),
    Case("versions, stranger", VERSIONS, who="stranger", expect=404),
    Case("versions, administrator", VERSIONS, who="admin"),
]
