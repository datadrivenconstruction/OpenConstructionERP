"""File references: removing a link and marking a naming finding as read."""

from datetime import UTC, datetime
from typing import Any

from kit import Case, World

TABLES = ["oe_file_reference", "oe_file_naming_violation"]
ROOT = "/api/v1/file-references/"
ONE = ROOT + "{}/?project_id={}"
READ = ROOT + "violations/{}/acknowledge/"
ID = "f1e00000-0000-4000-8000-{:012d}"
LINK, FAR_LINK, FINDING, SEEN, FAR_FINDING, UNKNOWN = (ID.format(n) for n in range(1, 7))
BASE = {
    "DELETE " + ROOT + "{reference_id}/": ROOT + LINK + "/?project_id={shared}",
    "POST " + READ.format("{violation_id}"): READ.format(FINDING),
}
EMPTY: list[Case] = []


async def seed(world: World) -> None:
    for row, project in ((LINK, "shared"), (FAR_LINK, "foreign")):
        await world.add(
            "oe_file_reference",
            id=row,
            project_id=world.projects[project],
            file_kind="document",
            file_id="d-1",
            target_type="rfi",
            target_id=row,
            relation="references",
        )
    for row, project, seen in ((FINDING, "shared", None), (SEEN, "shared", "ben"), (FAR_FINDING, "foreign", None)):
        await world.add(
            "oe_file_naming_violation",
            id=row,
            project_id=world.projects[project],
            rule_set="iso19650",
            file_kind="document",
            file_id=row,
            filename="Plan «Ü».pdf",
            violation_codes='["missing-volume"]',
            summary="kein Band",
            acknowledged_at=datetime(2026, 3, 1, 8, 30, tzinfo=UTC) if seen else None,
            acknowledged_by_id=world.people[seen] if seen else None,
        )


def remove(name: str, link: str, project: str, expect: int = 204, **how: Any) -> Case:
    how.setdefault("leaves", {"DELETE oe_file_reference": 1} if expect == 204 else {})
    return Case(name, ONE.format(link, "{" + project + "}"), method="DELETE", expect=expect, **how)


def mark(name: str, finding: str, expect: int = 200, **how: Any) -> Case:
    how.setdefault("leaves", {"UPDATE oe_file_naming_violation": 1} if expect == 200 else {})
    return Case(name, READ.format(finding), method="POST", expect=expect, **how)


CASES = [
    remove("remove a link", LINK, "shared"),
    remove("a link of another project", FAR_LINK, "shared", 404),
    remove("a foreign project", FAR_LINK, "foreign", 404),
    remove("an outsider removes", LINK, "shared", 404, who="stranger"),
    remove("remove an unknown link", UNKNOWN, "shared", 404),
    remove("removed twice", LINK, "shared", again=404),
    Case("no project named", ROOT + LINK + "/", method="DELETE", expect=422, by="python", leaves={}),
    mark("mark a finding", FINDING),
    mark("marked before", SEEN, leaves={}),
    mark("a foreign finding", FAR_FINDING, 404),
    mark("an outsider marks", FINDING, 404, who="stranger"),
    mark("an unknown finding", UNKNOWN, 404),
    mark("marked twice", FINDING, again=200),
]
