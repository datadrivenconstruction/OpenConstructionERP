"""Project skills: the generated rows, and a skill with several versions."""

import json
import re
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import shipped
from generated.project_skills import CASES as WRITTEN
from generated.project_skills import ROWS
from kit import (
    Case,
    World,
    as_sent,
    put,
)

ROOT = "/api/v1/project-skills/"
SKILL = ROOT + ROWS["oe_project_skills_skill"][0]["id"]
VERSIONS = SKILL + "/versions"

# The generated cases of this route name a version where a skill belongs.
OWN = next(row["id"] for row in ROWS["oe_project_skills_skill"] if row["project_id"] == "{own}")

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


CONTEXT = ROOT + "context?project_id={shared}"
APART = "6b1d0000-0000-4000-8000-000000000004"
SKILLS: list[dict[str, Any]] = [
    {
        "key": "sheets",
        "priority": 90,
        "instructions": "  Every sheet has a number.\n",
        "rule": {"required_sheets": ["A-101", {"code": "Ä-1"}], "share": 0.5, "empty": {}},
        "examples": [{"value": "A-101", "note": "plan"}, {"value": "x", "valid": False}, {"value": ""}, {"value": 7}],
    },
    {"key": "files", "priority": 50, "title": "File names", "instructions": "Name of a drawing", "tags": ["naming"]},
    {"key": "areas", "priority": 50, "instructions": " "},
    {"key": "long", "priority": 40, "instructions": "Status codes. " * 600},
    {"key": "switched_off", "priority": 99, "is_active": False},
]


async def arrive(world: World) -> None:
    await world.project_apart(APART)
    for skill in SKILLS:
        row = {"kind": "general", "title": "", "rule": {}, "examples": [], "tags": [], "is_active": True, **skill}
        row |= {name: json.dumps(row[name]) for name in ("rule", "examples", "tags")}
        await world.fill("oe_project_skills_skill", project_id=APART, **row)


async def leave(world: World) -> None:
    await world.clear_apart(APART, "oe_project_skills_skill")


def shows(*keys: str, last: str = "") -> Any:
    """The keys in the order in which the context writes them out, and what it only names."""

    def seen(body: dict[str, Any]) -> bool:
        found = re.findall(r"^## .*\[(\w+) v", body["context"], re.MULTILINE)
        return found == list(keys) and body["context"].endswith(last)

    return seen


def ours(case: Case) -> Case:
    """Rust refuses a foreign record itself, with the words Python uses."""
    return replace(case, by="rust") if case.name.endswith("a row of a foreign project") else case


EMPTY = [Case("a skill, no rows", SKILL, expect=404, by="python")]

CASES = [
    *(ours(case) for case in WRITTEN if not case.name.startswith("skill_versions:")),
    Case("versions", VERSIONS),
    Case("versions, one page", VERSIONS + "?limit=2&offset=1", check=lambda b: b["total"] == 4),
    Case("versions, newest first", VERSIONS, check=lambda b: b["items"][0]["version"] == 103),
    Case("versions, stranger", VERSIONS, who="stranger", expect=404),
    Case("versions, administrator", VERSIONS, who="admin"),
    Case("versions of a foreign project", f"{ROOT}{OWN}/versions", expect=404),
    Case("versions of no skill", ROOT + "{none}/versions", expect=404, by="python"),
    Case("versions, past the end", VERSIONS + "?offset=9", check=lambda b: b["items"] == []),
    Case("versions, limit too high", VERSIONS + "?limit=501", expect=422, by="python"),
    Case("versions, limit zero", VERSIONS + "?limit=0", expect=422, by="python"),
]
CASES += [
    Case("rules for an agent", CONTEXT, check=shows("sheets", "areas", "files", last="with the key): long")),
    Case(
        "rules for a question",
        CONTEXT + "&q=which%20Drawing%20naming",
        check=shows("files", "sheets", "areas", last="long"),
    ),
    Case(
        "rules for a question of short words",
        CONTEXT + "&q=a%20b-c%20to",
        check=shows("sheets", "areas", "files", last="long"),
    ),
    Case("rules in a small budget", CONTEXT + "&max_total_tokens=700", check=lambda b: b["budget_tokens"] == 140),
    Case(
        "rules in the smallest budget",
        CONTEXT + "&max_total_tokens=500",
        check=shows("areas", "files", last="sheets, long"),
    ),
    Case("rules for a question beyond ASCII", CONTEXT + "&q=gr%C3%B6%C3%9Fe", by="python"),
    Case("rules, too small a budget", CONTEXT + "&max_total_tokens=499", expect=422, by="python"),
    Case("rules, too long a question", CONTEXT + "&q=" + "x" * 2001, expect=422, by="python"),
    Case("rules of a foreign project", CONTEXT.replace("shared", "foreign"), who="stranger", expect=404),
]
CASES += shipped.cases("/api/v1/project-skills/presets")


# -- create_skill, update_skill, delete_skill ----------------------------------------------------

SKILL_TABLE = "oe_project_skills_skill"
MINE, THEIRS = (f"5c111000-0000-4000-8000-0000000000{n:02}" for n in (1, 2))
UNKNOWN_SKILL = "5c111000-0000-4000-8000-000000000099"
_read_seed = seed


async def seed(world: World) -> None:  # noqa: F811
    await _read_seed(world)
    for id, project in ((MINE, "mine"), (THEIRS, "foreign")):
        await world.add(
            SKILL_TABLE, id=id, project_id=world.projects[project], key="written", kind="custom", title="Before",
            rule='{"n": 1, "a": [true]}', instructions="", examples="[]", tags='["x"]', priority=50,
            is_active=True, version=1, source="custom",
        )  # fmt: skip


ONE_SKILL = ROOT + "{skill_id}"
NEW = {"project_id": "{project_id}", "key": "new.rule", "title": "New"}
BASE = {"PATCH " + ONE_SKILL: ROOT + MINE, "DELETE " + ONE_SKILL: ROOT + MINE}
BODY = {"POST " + ROOT: NEW, "PATCH " + ONE_SKILL: {"title": "After"}}


def create(name: str, body: dict[str, Any], expect: int = 201, **how: Any) -> Case:
    if expect != 201:
        how.setdefault("leaves", {})
    return Case(name, ROOT, method="POST", body={**NEW, "project_id": "{mine}", **body}, expect=expect, **how)


def update(name: str, body: Any, expect: int = 200, id: str = MINE, **how: Any) -> Case:
    if expect != 200:
        how.setdefault("leaves", {})
    return Case(name, ROOT + id, method="PATCH", body=body, expect=expect, **how)


def remove(name: str, id: str = MINE, expect: int = 204, **how: Any) -> Case:
    if expect != 204:
        how.setdefault("leaves", {})
    return Case(name, ROOT + id, method="DELETE", expect=expect, **how)


FULL = {
    "kind": "naming",
    "rule": {"z": 1.5, "a": ["Ü", None]},
    "instructions": " keep ",
    "examples": [{"note": "n", "value": "A-1"}, {"value": "B", "valid": False, "extra": 1}],
    "tags": ["t", ""],
    "priority": 0,
    "is_active": False,
}
CASES = [
    *CASES,
    create("a skill with every field", FULL, check=lambda body: body["version"] == 1),
    create("a skill with defaults", {}, check=lambda body: body["priority"] == 50 and body["kind"] == "custom"),
    create("a key that is taken", {"key": "written"}, 409, by="python"),
    create("a key with a capital", {"key": "A"}, 422, by="python"),
    create("another kind", {"kind": "other"}, 422, by="python"),
    create("a skill in a foreign project", {"project_id": "{foreign}"}, 404),
    create("created twice", {}, again=409),
    create("created at once", {}, 0, together=4, statuses=(201, 409), leaves=None),
    update("a new title", {"title": "After"}, check=lambda body: body["version"] == 2),
    update("every field changed", {**FULL, "change_note": "why"}),
    update("the same values", {"title": "Before", "rule": {"a": [True], "n": 1}, "tags": ["x"]}, leaves={}),
    update("one as Python counts it", {"rule": {"n": True, "a": [1]}}, leaves={}),
    update("nothing sent", {}, leaves={}),
    update("a foreign skill", {"title": "x"}, 404, id=THEIRS),
    update("an unknown skill", {"title": "x"}, 404, id=UNKNOWN_SKILL, by="python"),
    update("changed twice", {"title": "x"}, again=200),
    # Python takes no lock: who comes too late there writes the same version again and is refused.
    update("changed at once", {"title": "x"}, 0, together=4, statuses=(200, 409), leaves=None),
    remove("a skill deleted"),
    remove("a foreign skill deleted", THEIRS, 404),
    remove("an unknown skill deleted", UNKNOWN_SKILL, 404, by="python"),
    remove("deleted twice", again=404),
    remove(
        "deleted at once",
        expect=0,
        together=4,
        statuses=(204, 404),
        python_repeats=True,
        leaves={f"DELETE {SKILL_TABLE}": 1, "INSERT oe_integrations_delivery": 1},
    ),
]


# A create answers its objects as they were written, not in the order jsonb keeps.
CASES += [
    as_sent(CASES, "a skill with every field", "examples", "rule"),
]
