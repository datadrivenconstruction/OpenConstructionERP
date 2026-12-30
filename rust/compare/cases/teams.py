"""Teams: the teams of a project, their members, the records kept to them and who can open those."""

from datetime import UTC, datetime, timedelta
from typing import Any

import shipped
from kit import Case, World

TABLES = ["oe_teams_visibility"]
API = "/api/v1/teams/"
ID = "7c2e0000-0000-4000-8021-{:012d}"
UNKNOWN = ID.format(999)
APART = ID.format(900)
SITE, OLD, THEIRS = (ID.format(i) for i in range(1, 4))
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)


async def row(world: World, table: str, at: int, **values: Any) -> None:
    moment = START + timedelta(minutes=at, microseconds=at * 7)
    values.setdefault("id", ID.format(100 + at))
    await world.add(table, created_at=moment, updated_at=START, **values)


async def seed(world: World) -> None:
    # A team of somebody else's project.
    await row(
        world,
        "oe_teams_team",
        3,
        id=THEIRS,
        project_id=world.projects["foreign"],
        name="their team",
        sort_order=0,
        is_default=False,
        is_active=True,
        metadata="{}",
    )
    # The generated cases of the record state route read `{entity_type_<project>}` and `{entity_id_<project>}`.
    for name in ("shared", "own", "company", "foreign", "archived"):
        world.objects[f"entity_type_{name}"] = "interface"
        world.objects[f"entity_id_{name}"] = "record-1"


async def arrive(world: World) -> None:
    await world.project_apart(APART)
    team = {"project_id": APART, "is_default": False}
    await row(
        world,
        "oe_teams_team",
        1,
        id=SITE,
        name="Bauleitung \u00dc",
        name_translations='{"de": "Bauleitung", "en": "Site"}',
        sort_order=2,
        is_active=True,
        metadata='{"kind": "client", "description": "on site", "n": [1, 2.5]}',
        **team,
    )
    await row(
        world,
        "oe_teams_team",
        2,
        id=OLD,
        name="old",
        sort_order=1,
        is_active=False,
        metadata='{"kind": "nobody", "description": 4}',
        **team,
    )
    for at, ident, who, role in ((4, SITE, "ben", "lead"), (5, SITE, "ann", "member"), (6, OLD, "ann", "member")):
        await row(world, "oe_teams_membership", at, team_id=ident, user_id=world.people[who], role=role)
    for at, kind, record, ident in (
        (7, "interface", "record-1", SITE),
        (8, "interface", "record-1", OLD),
        (9, "document", "Zeichnung 7", SITE),
        (10, "boq", "b-2", OLD),
    ):
        await row(world, "oe_teams_visibility", at, entity_type=kind, entity_id=record, team_id=ident)


async def leave(world: World) -> None:
    await world.clear_apart(APART)


def of(tail: str) -> str:
    return f"{API}project/{{shared}}{tail}"


def team(ident: str, tail: str) -> str:
    return f"{API}{ident}/{tail}"


BY_QUERY = API + "?project_id={shared}"

CASES = [
    Case("members", team(SITE, "members"), check=lambda body: len(body) == 2),
    Case("members slash", team(SITE, "members/")),
    Case("members of an old team", team(OLD, "members"), who="viewer"),
    Case("members of a foreign team", team(THEIRS, "members"), expect=404),
    Case("members of no team", team(UNKNOWN, "members"), expect=404),
    Case("members stranger", team(SITE, "members"), who="stranger", expect=404),
    Case("records of a team", team(SITE, "visibility"), check=lambda body: len(body) == 2),
    Case("records of a team slash", team(OLD, "visibility/")),
    Case("records of a foreign team", team(THEIRS, "visibility"), expect=404),
    Case("teams by query", BY_QUERY, check=lambda body: len(body) == 2),
    Case("teams by query bare", "/api/v1/teams?project_id={shared}&include_inactive=true"),
    Case("teams", of(""), check=lambda body: len(body) == 2),
    Case("teams slash", of("/")),
    Case("teams with the closed ones", of("?include_inactive=true"), check=lambda body: len(body) == 3),
    Case("teams viewer", of(""), who="viewer"),
    Case("teams of a foreign project", API + "project/{foreign}", expect=404),
    Case("teams stranger", of(""), who="stranger", expect=404),
    Case("state", of("/visibility/interface/record-1")),
    Case("state slash", of("/visibility/interface/record-1/"), who="ben"),
    Case("state of an outsider", of("/visibility/boq/b-2"), who="viewer"),
    Case("state open", of("/visibility/boq/nothing")),
    Case("state of an unknown kind", of("/visibility/nothing/record-1"), expect=422, by="python"),
    Case("restricted", of("/restricted"), check=lambda body: len(body) == 3),
    Case("restricted slash", of("/restricted/")),
    Case("restricted of a kind", of("/restricted?entity_type=interface"), who="viewer"),
    Case("restricted of an unknown kind", of("/restricted?entity_type=nothing"), expect=422, by="python"),
    Case("matrix", of("/access-matrix")),
    Case("matrix slash", of("/access-matrix/"), who="viewer"),
    Case("matrix stranger", of("/access-matrix"), who="stranger", expect=404),
]
CASES += shipped.cases(
    "/api/v1/teams/roster/vocabulary/",
    "/api/v1/teams/roster/vocabulary",
    "/api/v1/teams/entity-types/",
    "/api/v1/teams/entity-types",
)
EMPTY = [Case("no teams of a new project", BY_QUERY, check=lambda body: isinstance(body, list))]
LARGE = [API + "project/{mine}"]
