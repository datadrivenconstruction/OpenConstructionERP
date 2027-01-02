"""Teams: the teams of a project, their members, the records kept to them and who can open those."""

import json
from datetime import UTC, date, datetime, timedelta
from typing import Any

import shipped
from kit import Case, Reader, World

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
    # A kind that is known, so that the unknown project is what is refused.
    world.objects["entity_type_unknown"] = "interface"


async def arrive(world: World) -> None:
    await broken(world)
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
        metadata='{"kind": "client", "description": "on site", "n": [1, 2]}',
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
        metadata='{"kind": "nobody", "description": 4, "n": [1, 2.5]}',
        **team,
    )
    for at, ident, who, role in (
        (4, SITE, "ben", "lead"),
        (5, SITE, "ann", "member"),
        (6, OLD, "ann", "member"),
    ):
        await row(
            world,
            "oe_teams_membership",
            at,
            team_id=ident,
            user_id=world.people[who],
            role=role,
        )
    for at, kind, record, ident in (
        (7, "interface", "record-1", SITE),
        (8, "interface", "record-1", OLD),
        (9, "document", "Zeichnung 7", SITE),
        (10, "boq", "b-2", OLD),
    ):
        await row(
            world,
            "oe_teams_visibility",
            at,
            entity_type=kind,
            entity_id=record,
            team_id=ident,
        )
    person = ID.format(950)
    await world.fill(
        "oe_contacts_contact",
        id=person,
        contact_type="subcontractor",
        first_name="Jürgen",
        last_name="Ost",
        company_name="Ost Bau",
        primary_email="ost@example.com",
    )
    # Not on the roster yet.
    await world.fill(
        "oe_contacts_contact",
        id=ID.format(952),
        contact_type="client",
        first_name="Ada",
        last_name=" B ",
        company_name="Firm",
        primary_email="ada@example.com",
        primary_phone="+49 1",
    )
    ticket = {
        "kind": "Crane",
        "number": "7",
        "issued_by": "BG",
        "valid_until": "2020-01-31",
    }
    lines: list[dict[str, Any]] = [
        {
            "user_id": world.people["ben"],
            "team_id": SITE,
            "site_role": "foreman",
            "trade": "concrete",
        },
        {
            "user_id": world.people["ann"],
            "site_role": "project_manager",
            "company_name": "Ost Bau",
        },
        {
            "contact_id": person,
            "trade": "hvac",
            "certifications": json.dumps([ticket, {"kind": "First aid"}]),
        },
        {
            "display_name": "Zoë",
            "company_name": "OST BAU",
            "starts_on": date(2099, 1, 1),
            "site_role": "poet",
        },
        {
            "display_name": "gone",
            "is_active": False,
            "team_id": OLD,
            "ends_on": date(2020, 1, 1),
        },
    ]
    for at, line in enumerate(lines):
        await world.fill("oe_teams_roster_member", id=ID.format(960 + at), project_id=APART, **line)
    await world.spread("oe_teams_roster_member", "member_id", NAMED)


async def leave(world: World) -> None:
    # The team of somebody else stays, and so would its row.
    await world.db.execute("DELETE FROM oe_teams_visibility WHERE team_id = $1", THEIRS)
    places = ("own", "company", "foreign", "archived")
    copies = [world.objects.pop(f"member_id_{place}", UNKNOWN) for place in places]
    await world.db.execute("DELETE FROM oe_teams_roster_member WHERE id = ANY($1)", copies)
    await world.clear_apart(OTHER)
    await world.clear_apart(APART)
    await world.db.execute("DELETE FROM oe_contacts_contact WHERE id = ANY($1)", [ID.format(950), ID.format(952)])


def of(tail: str) -> str:
    return f"{API}project/{{shared}}{tail}"


def team(ident: str, tail: str) -> str:
    return f"{API}{ident}/{tail}"


BY_QUERY = API + "?project_id={shared}"
ROSTER = of("/roster")

CASES = [
    Case("the roster", ROSTER, check=lambda body: body["total"] == 5),
    Case("the roster slash", of("/roster/"), who="viewer"),
    Case(
        "the roster of those still here",
        ROSTER + "?include_inactive=false",
        check=lambda body: body["total"] == 4,
    ),
    Case(
        "a page of the roster",
        ROSTER + "?offset=2&limit=2",
        check=lambda body: len(body["items"]) == 2,
    ),
    Case("the roster of a stranger", ROSTER, who="stranger", expect=404),
    Case(
        "what the roster adds up to",
        of("/roster/summary"),
        check=lambda body: body["company_count"] == 1,
    ),
    Case("what the roster adds up to, slash", of("/roster/summary/"), who="viewer"),
    Case(
        "people to add",
        of("/roster/candidates"),
        check=lambda body: body["total"] >= len(body["items"]) > 0,
    ),
    Case("people to add, by name", of("/roster/candidates/?q=%20OST%20&limit=1")),
    Case(
        "people to add, too long a name",
        of("/roster/candidates?q=" + "a" * 121),
        expect=422,
        by="python",
    ),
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
    Case(
        "teams with the closed ones",
        of("?include_inactive=true"),
        check=lambda body: len(body) == 3,
    ),
    Case("teams viewer", of(""), who="viewer"),
    Case("teams of a foreign project", API + "project/{foreign}", expect=404),
    Case("teams stranger", of(""), who="stranger", expect=404),
    Case("state", of("/visibility/interface/record-1")),
    Case("state slash", of("/visibility/interface/record-1/"), who="ben"),
    Case("state of an outsider", of("/visibility/boq/b-2"), who="viewer"),
    Case("state open", of("/visibility/boq/nothing")),
    Case(
        "state of an unknown kind",
        of("/visibility/nothing/record-1"),
        expect=422,
        by="python",
    ),
    Case("restricted", of("/restricted"), check=lambda body: len(body) == 3),
    Case("restricted slash", of("/restricted/")),
    Case("restricted of a kind", of("/restricted?entity_type=interface"), who="viewer"),
    Case(
        "restricted of an unknown kind",
        of("/restricted?entity_type=nothing"),
        expect=422,
        by="python",
    ),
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


# -- writes ------------------------------------------------------------------------------------------

ONE = API + "{team_id}"
MEMBERS = ONE + "/members"
MEMBER = MEMBERS + "/{member_user_id}"
KEPT = ONE + "/visibility"
KEPT_ONE = KEPT + "/{entity_type}/{entity_id}"
STATE = API + "project/{project_id}/visibility/{entity_type}/{entity_id}"
ENTER = API + "project/{project_id}/roster"
_RECORD = "/visibility/interface/record-1"

#: The path of the general cases and the body, by the address without a slash at its end.
_WRITES: dict[str, tuple[str | None, Any]] = {
    "POST " + API[:-1]: (None, {"project_id": "{project_id}", "name": "Crew"}),
    "PATCH " + ONE: (API + SITE, {"name": "after"}),
    "DELETE " + ONE: (API + SITE, None),
    "POST " + MEMBERS: (team(SITE, "members"), {"user_id": "{viewer}"}),
    "PATCH " + MEMBER: (team(SITE, "members/{ben}"), {"role": "viewer"}),
    "DELETE " + MEMBER: (team(SITE, "members/{ben}"), None),
    "POST " + KEPT: (team(SITE, "visibility"), {"entity_type": "boq", "entity_id": "b-9"}),
    "DELETE " + KEPT_ONE: (API + SITE + _RECORD, None),
    "PUT " + STATE: (None, {"team_ids": []}),
    "POST " + ENTER: (None, {"members": [{"display_name": "Nina"}]}),
}
_OWNERS = Reader(("ben",), by="rust", owner=True)
BASE: dict[str, str] = {}
BODY: dict[str, Any] = {}
READERS: dict[str, Reader] = {}
for _route, (_base, _body) in _WRITES.items():
    for _end in ("", "/"):
        if _base is not None:
            BASE[_route + _end] = _base + _end
        if _body is not None:
            BODY[_route + _end] = _body
        if not _route.endswith("/roster"):
            READERS[_route + _end] = _OWNERS


# leaves=None: what the subscribers of the events write is Python's.
def write(name: str, method: str, path: str, body: Any = None, expect: int = 200, who: str = "ben", **how: Any) -> Case:
    if expect >= 400:
        how.setdefault("leaves", {})
    return Case(name, path, method=method, body=body, expect=expect, who=who, **how)


_NEW = {"project_id": "{shared}", "name": " Trupp \u00dc "}
_EVERY = {
    **_NEW, "name_translations": {"zz": "a", "de": "b"}, "description": " d ", "kind": "client", "sort_order": 7,
    "is_default": True, "metadata": {"z": 1, "a": 2, "description": "old"},
}  # fmt: skip
_CHANGES = {
    "name": " New ", "name_translations": {"zz": "x", "a": "y"}, "description": "", "kind": "supplier",
    "sort_order": 3, "is_default": True, "is_active": False,
}  # fmt: skip
_MEMBERS = team(SITE, "members")
_KEPT = team(SITE, "visibility")
_STATE = of(_RECORD)
_ENTER = of("/roster")
_CONTACT = ID.format(950)
_LINE = {
    "display_name": " Nina ", "team_id": SITE, "company_name": "Ost Bau", "trade": "concrete", "site_role": "foreman",
    "email": "n@example.com", "phone": "1", "starts_on": "2026-01-01", "ends_on": "2049-01-01",
    "allocation_percent": 50, "resource_id": ID.format(951), "notes": " n ",
    "certifications": [
        {"kind": " Crane ", "valid_until": "2020-01-31"},
        {"kind": "First aid", "number": "7", "issued_by": "BG", "valid_until": None},
    ],
}  # fmt: skip


def enter(name: str, lines: list[dict[str, Any]], expect: int = 201, who: str = "ann", **how: Any) -> Case:
    return write(name, "POST", _ENTER, {"members": lines}, expect, who, **how)


CASES += [
    write("open a team", "POST", API, _NEW, 201, check=lambda body: body["restricted_record_count"] is None),
    write("open a team, no slash", "POST", API[:-1], _NEW, 201, "admin"),
    write("open a team with everything", "POST", API, _EVERY, 201, check=lambda body: body["description"] == "d"),
    write("open a team without a name", "POST", API, {**_NEW, "name": "  "}, 422, by="python"),
    write("open a team with a control character", "POST", API, {**_NEW, "name": "a\u0007"}, 422, by="python"),
    write("open a team of no kind", "POST", API, {**_NEW, "kind": "x"}, 422, by="python"),
    write("open a team, member", "POST", API, _NEW, 403, "ann"),
    write("open a team, member, German", "POST", API, _NEW, 403, "ann", headers={"Accept-Language": "de"}),
    write("open a team, stranger", "POST", API, _NEW, 404, "stranger"),
    write("change a team", "PATCH", API + SITE, _CHANGES, check=lambda body: body["kind"] == "supplier"),
    write("change a team, slash", "PATCH", API + OLD + "/", {"is_active": True}, who="admin"),
    write("change the description", "PATCH", API + SITE, {"description": " new "}),
    write("change the metadata", "PATCH", API + OLD, {"metadata": {"z": 1, "a": {"y": 1, "b": 2}}}),
    write("empty the metadata", "PATCH", API + OLD, {"metadata": None, "name_translations": None}),
    write("change nothing of a team", "PATCH", API + OLD, {}, leaves={}),
    write("change a name to null", "PATCH", API + SITE, {"name": None}, 0, by="python", leaves={}),
    write("change a team, member", "PATCH", API + SITE, {"name": "x"}, 403, "ann"),
    write("change a team, stranger", "PATCH", API + SITE, {"name": "x"}, 404, "stranger"),
    write("change no team", "PATCH", API + UNKNOWN, {"name": "x"}, 404),
    write("delete a team", "DELETE", API + OLD, expect=204),
    write("delete a team, slash", "DELETE", API + OLD + "/", expect=204, who="admin", again=404),
    write("delete a team, member", "DELETE", API + SITE, expect=403, who="ann"),
    write("delete a team, stranger", "DELETE", API + SITE, expect=404, who="stranger"),
    write("delete no team", "DELETE", API + UNKNOWN, expect=404),
    write("add a member", "POST", _MEMBERS, {"user_id": "{viewer}", "role": " estimator "}, 201),
    write("add a member, slash", "POST", _MEMBERS + "/", {"user_id": "{stranger}"}, 201, "admin", again=409),
    write("add a manager", "POST", _MEMBERS, {"user_id": "{lead}", "role": "project_manager"}, 201),
    write("add a member again", "POST", _MEMBERS, {"user_id": "{ann}"}, 409),
    write("add nobody", "POST", _MEMBERS, {"user_id": UNKNOWN}, 404),
    write("add somebody deactivated", "POST", _MEMBERS, {"user_id": "{inactive}"}, 400),
    write("add a member of no role", "POST", _MEMBERS, {"user_id": "{viewer}", "role": "x"}, 422, by="python"),
    write("add a member, member", "POST", _MEMBERS, {"user_id": "{viewer}"}, 403, "ann"),
    write("add a member, stranger", "POST", _MEMBERS, {"user_id": "{stranger}"}, 404, "stranger"),
    write("add a member to no team", "POST", team(UNKNOWN, "members"), {"user_id": "{viewer}"}, 404),
    write("change a role", "PATCH", _MEMBERS + "/{ann}", {"role": "owner"}),
    write("change a role, slash", "PATCH", _MEMBERS + "/{ben}/", {"role": "viewer"}, who="admin"),
    write("change a role to the same", "PATCH", _MEMBERS + "/{ann}", {"role": "member"}, leaves={}),
    write("change the role of nobody", "PATCH", _MEMBERS + "/{viewer}", {"role": "lead"}, 404),
    write("change to no role", "PATCH", _MEMBERS + "/{ann}", {"role": "x"}, 422, by="python"),
    write("change a role, member", "PATCH", _MEMBERS + "/{ann}", {"role": "owner"}, 403, "ann"),
    write("change a role, stranger", "PATCH", _MEMBERS + "/{ann}", {"role": "owner"}, 404, "stranger"),
    write("remove a member", "DELETE", _MEMBERS + "/{ann}", expect=204, again=404),
    write("remove a member, slash", "DELETE", _MEMBERS + "/{ben}/", expect=204, who="admin"),
    write("remove nobody", "DELETE", _MEMBERS + "/{viewer}", expect=404),
    write("remove a member, member", "DELETE", _MEMBERS + "/{ann}", expect=403, who="ann"),
    write("remove a member, stranger", "DELETE", _MEMBERS + "/{ann}", expect=404, who="stranger"),
    write("keep a record to a team", "POST", _KEPT, {"entity_type": "boq", "entity_id": " b-9 "}, 201, again=409),
    write("keep a record to another team", "POST", _KEPT + "/", {"entity_type": "boq", "entity_id": "b-2"}, 201),
    write("keep a record twice", "POST", _KEPT, {"entity_type": "interface", "entity_id": "record-1"}, 409),
    write("keep an unknown kind", "POST", _KEPT, {"entity_type": "x", "entity_id": "1"}, 422, by="python"),
    write("keep a record, member", "POST", _KEPT, {"entity_type": "boq", "entity_id": "b"}, 403, "ann"),
    write("keep a record, stranger", "POST", _KEPT, {"entity_type": "boq", "entity_id": "b"}, 404, "stranger"),
    write("let a record go", "DELETE", API + SITE + _RECORD, expect=204, again=404),
    write("let the last team go", "DELETE", team(OLD, "visibility/boq/b-2/"), expect=204),
    write("let an open record go", "DELETE", team(SITE, "visibility/boq/b-2"), expect=404),
    write("let an unknown kind go", "DELETE", team(SITE, "visibility/x/b-2"), expect=422, by="python"),
    write("let a record go, member", "DELETE", API + SITE + _RECORD, expect=403, who="ann"),
    write("let a record go, stranger", "DELETE", API + SITE + _RECORD, expect=404, who="stranger"),
    write("open a record", "PUT", _STATE, {"team_ids": []}, check=lambda body: body["restricted"] is False),
    write("keep a record to one of two", "PUT", _STATE + "/", {"team_ids": [SITE, SITE]}, who="admin"),
    write("keep a record to both", "PUT", of("/visibility/boq/b-2"), {"team_ids": [SITE, OLD]}),
    write("keep a record to the same", "PUT", _STATE, {"team_ids": [OLD, SITE]}, leaves={}),
    write("keep an open record open", "PUT", of("/visibility/boq/none"), {}, leaves={}),
    write("keep a record to a foreign team", "PUT", _STATE, {"team_ids": [THEIRS]}, 404),
    write("keep a record of no kind", "PUT", of("/visibility/x/1"), {"team_ids": []}, 422, by="python"),
    write("set a record, member", "PUT", _STATE, {"team_ids": []}, 403, "ann"),
    write("set a record, stranger", "PUT", _STATE, {"team_ids": []}, 404, "stranger"),
    enter("enter somebody by name", [{"display_name": "Nina"}]),
    enter("enter somebody with everything", [_LINE]),
    enter("enter a user", [{"user_id": "{viewer}", "site_role": "planner"}]),
    enter("enter a contact", [{"contact_id": ID.format(952)}]),
    enter("enter several", [{"display_name": "B"}, {"user_id": "{ben}"}, {"display_name": "A"}]),
    enter("enter who is there", [{"user_id": "{ben}"}, {"contact_id": _CONTACT}], leaves={}),
    enter("enter with access", [{"user_id": "{stranger}", "grant_project_access": True}], who="ben"),
    enter("enter with access, member", [{"user_id": "{stranger}", "grant_project_access": True}], 403),
    enter("enter nobody of the users", [{"user_id": UNKNOWN}], 404),
    enter("enter nobody of the contacts", [{"contact_id": UNKNOWN}], 404),
    enter("enter into a foreign team", [{"display_name": "N", "team_id": THEIRS}], 404),
    enter("enter without a name", [{}], 422, by="python"),
    enter("enter with an unknown trade", [{"display_name": "N", "trade": "poet"}], 422, by="python"),
    enter("enter with the end first", [{**_LINE, "ends_on": "2025-01-01"}], 422, by="python"),
    enter("enter no line", [], 422, by="python"),
    enter("enter, stranger", [{"display_name": "N"}], 404, "stranger"),
    write("enter, slash", "POST", _ENTER + "/", {"members": [{"display_name": "N"}]}, 201, "viewer"),
]
# -- one line of the roster, and the rules over a project ----------------------------------------------

LINE = API + "project/{project_id}/roster/{member_id}"
_LINES = of("/roster/")
NAMED, LEFT = ID.format(963), ID.format(964)
OTHER, THERE, LONE = (ID.format(i) for i in (901, 970, 971))
BROKEN = ID.format(972)

BASE |= {f"{method} {LINE}{end}": of(f"/roster/{NAMED}{end}") for method in ("PATCH", "DELETE") for end in ("", "/")}
BODY |= {f"PATCH {LINE}{end}": {"notes": "after"} for end in ("", "/")}


async def broken(world: World) -> None:
    # Another project: two default teams of one name, a kind nobody knows, a foreign team and old tickets.
    # It comes first, because "{shared}" means the last one set apart.
    await world.project_apart(OTHER)
    for at, key, name in ((20, THERE, "Kran Ü"), (21, LONE, " kran ü ")):
        await row(
            world, "oe_teams_team", at, id=key, project_id=OTHER, name=name, sort_order=at, is_default=True,
            is_active=True, metadata="{}",
        )  # fmt: skip
    await row(world, "oe_teams_membership", 22, team_id=THERE, user_id=world.people["ann"], role="member")
    await row(world, "oe_teams_membership", 23, team_id=THERE, user_id=world.people["ben"], role="member")
    for at, kind, record, ident in (
        (24, "interface", "i-1", THERE),
        (25, "interface", "i-1", THEIRS),
        (26, "riddle", "r-1", THERE),
        (27, "boq", "b-7", LONE),
    ):
        await row(world, "oe_teams_visibility", at, entity_type=kind, entity_id=record, team_id=ident)
    tickets = [
        {"kind": " Crane ", "number": "", "issued_by": "", "valid_until": "2020-01-31"},
        {"kind": "", "valid_until": "2021-01-31T00:00:00"},
        {"kind": "later", "valid_until": "2099-01-31"},
        {"kind": "spoken", "valid_until": "never"},
    ]
    await world.fill(
        "oe_teams_roster_member", id=BROKEN, project_id=OTHER, display_name="Jörg", user_id=world.people["ben"],
        site_role="planner", ends_on=date(2020, 1, 1), certifications=json.dumps(tickets),
    )  # fmt: skip


def line(name: str, key: str, body: Any, expect: int = 200, who: str = "ann", **how: Any) -> Case:
    if expect == 200:
        how.setdefault("leaves", {"INSERT oe_activity_log": 1, "UPDATE oe_teams_roster_member": 1})
    else:
        how.setdefault("leaves", {})
    return Case(name, _LINES + key, method="PATCH", body=body, expect=expect, who=who, **how)


def off(name: str, key: str, expect: int = 204, who: str = "ann", **how: Any) -> Case:
    how.setdefault("leaves", {"INSERT oe_activity_log": 1, "DELETE oe_teams_roster_member": 1} if expect == 204 else {})
    return Case(name, _LINES + key, method="DELETE", expect=expect, who=who, **how)


def checked(name: str, path: str, *rules: str, **how: Any) -> Case:
    def same(body: dict[str, Any]) -> bool:
        return [finding["rule_id"].removeprefix("teams.") for finding in body["findings"]] == list(rules)

    return Case(name, path, check=same, **how)


_GERMAN = {"Accept-Language": "de"}
_ALL = {
    "display_name": " Nina ", "team_id": SITE, "company_name": " Ost ", "trade": "hvac", "site_role": "planner",
    "email": "n@example.com", "phone": " 1 ", "starts_on": "2026-01-01", "ends_on": "2026-02-01",
    "allocation_percent": 50, "resource_id": ID.format(951), "notes": " n ", "is_active": False, "ignored": 1,
    "certifications": [
        {"kind": " Crane ", "valid_until": "2020-01-31"},
        {"issued_by": "BG", "kind": "First aid", "number": "7", "valid_until": None},
    ],
}  # fmt: skip
_NONE = {"team_id": None, "starts_on": None, "ends_on": None, "allocation_percent": None, "resource_id": None}

CASES += [
    line("change everything of a line", NAMED, _ALL, check=lambda body: body["expired_certification_count"] == 1),
    line("empty what can be empty", LEFT, {**_NONE, "certifications": []}, who="viewer"),
    line(
        "change a line to the same",
        NAMED,
        {"display_name": "Zoë", "starts_on": "2099-01-01"},
        leaves={"INSERT oe_activity_log": 1},
    ),
    line("change the words of a user", ID.format(960), {"company_name": "", "email": "", "trade": ""}),
    line("change nothing of a line", ID.format(962), {}, leaves={}),
    line("send only what cannot be changed", NAMED, {"user_id": "{ann}"}, leaves={}),
    line("change a line, slash", NAMED + "/", {"is_active": False}),
    line("put somebody into a foreign team", NAMED, {"team_id": THEIRS}, 404),
    line("put somebody into no team, German", NAMED, {"team_id": UNKNOWN}, 404, headers=_GERMAN),
    line("change no line", UNKNOWN, {"notes": "x"}, 404),
    line("change no line, German", UNKNOWN, {"notes": "x"}, 404, headers=_GERMAN),
    line("change a line of another project", BROKEN, {"notes": "x"}, 404),
    line("change a line, stranger", NAMED, {"notes": "x"}, 404, "stranger"),
    line("change a line to no name", NAMED, {"display_name": " "}, 422, by="python"),
    line("change a line to an unknown role", NAMED, {"site_role": "poet"}, 422, by="python"),
    line("change a line to end before it starts", NAMED, {**_ALL, "ends_on": "2025-01-01"}, 422, by="python"),
    line("change a line to a ticket without a kind", NAMED, {"certifications": [{}]}, 422, by="python"),
    line("change a line to more than all", NAMED, {"allocation_percent": 101}, 422, by="python"),
    off("take somebody off", NAMED, again=404),
    off("take a user off, slash", ID.format(960) + "/", who="viewer"),
    off("take nobody off", UNKNOWN, 404),
    off("take nobody off, German", UNKNOWN, 404, headers=_GERMAN),
    off("take somebody off another project", BROKEN, 404),
    off("take somebody off, stranger", NAMED, 404, "stranger"),
    Case("the rules over a project", of("/validate"), who="viewer", check=lambda body: body["error_count"] == 1),
    Case("the rules over a project, slash", of("/validate/"), headers=_GERMAN),
    checked(
        "the rules over a broken project",
        f"{API}project/{OTHER}/validate",
        "default_team_present",
        "restriction_has_viewer",
        "restriction_scope",
        "empty_team",
        "duplicate_team_name",
        "restriction_enforced",
        "restriction_enforced",
        "roster_ticket_valid",
        "roster_window",
        "roster_site_lead",
        "roster_covers_access",
        who="admin",
    ),  # fmt: skip
    Case("the rules over a project, stranger", of("/validate"), who="stranger", expect=404),
    Case("the rules over no project, German", f"{API}project/{UNKNOWN}/validate", expect=404, headers=_GERMAN),
]
EMPTY.append(Case("the rules over an empty project", API + "project/{shared}/validate"))
