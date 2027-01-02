"""What a case file works with: the people of the test world, a case, a named difference."""

from __future__ import annotations

import json
import re
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import asyncpg

#: Every person a case can act as, with role and account state.
PEOPLE: dict[str, dict[str, Any]] = {
    "ann": {"role": "editor"},
    "ben": {"role": "editor"},
    "viewer": {"role": "viewer"},
    "manager": {"role": "manager"},
    "admin": {"role": "admin"},
    "inactive": {"role": "editor", "is_active": False},
    "moved_on": {"role": "editor", "password_changed_at": timedelta(minutes=5)},
    "shut_out": {"role": "editor"},
    # One for every other role level and for two of the titles that stand for a role.
    "field_worker": {"role": "field_worker"},
    "site_foreman": {"role": "site_foreman"},
    "site_inspector": {"role": "site_inspector"},
    "estimator": {"role": "estimator"},
    "superuser": {"role": "superuser"},
    "nobody": {"role": "no_such_role"},
    # For the project cases: all may do what a manager may, so only the project decides.
    "lead": {"role": "manager"},
    "clerk": {"role": "manager"},
    "stranger": {"role": "manager"},
}

#: Who runs the role cases of a route.
ROLES = [
    "field_worker",
    "site_foreman",
    "site_inspector",
    "viewer",
    "estimator",
    "ann",
    "manager",
    "admin",
    "superuser",
    "nobody",
]

#: The projects of the test world. In the path of a case, "{shared}" stands for the id.
PROJECTS = {
    "shared": "owned by ben, with everybody but lead, clerk and stranger in its team",
    "own": "owned by lead",
    "mine": "owned by ann",
    "foreign": "owned by ben, no team, no company named, so it belongs to the default one, which is clerk's",
    "company": "owned by ben, of the company lead works for",
    "archived": "owned by lead, archived",
    "unknown": "an id that is not on file",
}


OWNERS = {name: owner for name, text in PROJECTS.items() for owner in PEOPLE if re.match(rf"owned by {owner}\b", text)}

#: Stands for every name in a path that nobody has seeded.
UNKNOWN = "5f0c6c1e-93d6-4b8e-9d55-0a4a7c1b2d3e"
#: As the expected status: any 2xx.
SUCCESS = 2


@dataclass
class World:
    """The seeded database, shared by all case files."""

    db: asyncpg.Connection
    #: How many rows a case file should seed where volume matters.
    scale: int
    people: dict[str, str] = field(default_factory=lambda: {name: str(uuid.uuid4()) for name in PEOPLE})
    projects: dict[str, str] = field(default_factory=lambda: {name: str(uuid.uuid4()) for name in PROJECTS})

    #: Ids a case file has seeded, by the name its paths use.
    objects: dict[str, str] = field(default_factory=dict)

    def path(self, text: str, who: str | None = None) -> str:
        """A path with the names of people, projects and objects replaced by their ids.

        "{me}" stands for the person who asks, and "{case_me}" for the object "case_ann" when ann does.
        """
        who = who or "ann"
        known = self.people | self.projects | self.objects | {"me": self.people[who]}
        known |= {f"{name.removesuffix(who)}me": id for name, id in self.objects.items() if name.endswith(f"_{who}")}
        return re.sub(r"{(\w+)}", lambda match: known.get(match[1], UNKNOWN), text)

    async def add(self, table: str, **values: Any) -> str:
        """Insert one row and return its id. Columns with a database default can be left out."""
        now = datetime.now(UTC)
        row = {"id": str(uuid.uuid4()), "created_at": now, "updated_at": now, **values}
        columns = ", ".join(f'"{name}"' for name in row)
        marks = ", ".join(f"${i}" for i in range(1, len(row) + 1))
        await self.db.execute(f"INSERT INTO {table} ({columns}) VALUES ({marks})", *row.values())
        return str(row["id"])

    async def fill(self, table: str, **values: Any) -> str:
        """The same, with a neutral value in every column that needs one and is not named."""
        rows = await self.db.fetch(
            "SELECT column_name, data_type FROM information_schema.columns "
            "WHERE table_name = $1 AND is_nullable = 'NO' AND column_default IS NULL",
            table,
        )
        now = datetime.now(UTC)
        neutral = {
            "json": "{}", "jsonb": "{}", "boolean": False, "integer": 0, "bigint": 0, "double precision": 0.0,
            "numeric": Decimal(0), "date": now.date(), "timestamp with time zone": now,
        }  # fmt: skip
        own = {"id", "created_at", "updated_at"}
        needed = {
            row["column_name"]: neutral.get(row["data_type"], "") for row in rows if row["column_name"] not in own
        }
        return await self.add(table, **needed | values)

    async def one_by_one(self, *tables: str) -> None:
        """Move the rows that share their moment of creation apart, where a list is in that order alone."""
        for table in tables:
            await self.db.execute(
                f"UPDATE {table} t SET created_at = t.created_at + n.at * interval '1 microsecond' "
                f"FROM (SELECT id, row_number() OVER (PARTITION BY created_at ORDER BY id) - 1 AS at FROM {table}) n "
                "WHERE n.id = t.id AND n.at > 0"
            )

    async def spread(self, table: str, name: str, source: str, **parents: str) -> None:
        """Copy the row `source` into every other project, under the name the project cases use: "{name}_own".

        `parents` gives a column that names a record of the same project and the name of that record,
        such as run_id="run_id". A project that already has a record of the name keeps it.
        """
        row = dict(await self.db.fetchrow(f"SELECT * FROM {table} WHERE id = $1", source) or {})
        if not row:
            raise LookupError(f"{table} has no row {source}")
        self.objects.setdefault(f"{name}_shared", source)
        for project in ("own", "company", "foreign", "archived"):
            if f"{name}_{project}" in self.objects:
                continue
            place = {column: self.objects[f"{parent}_{project}"] for column, parent in parents.items()}
            if "project_id" in row:
                place["project_id"] = self.projects[project]
            self.objects[f"{name}_{project}"] = await self.add(table, **row | place | {"id": str(uuid.uuid4())})

    async def project_apart(self, project: str) -> None:
        """A copy of the shared project under this id, which "{shared}" in a path means from now on.

        For rows in tables that belong to other case files: called in `arrive`, undone in `leave`.
        """
        row = await self.db.fetchrow("SELECT * FROM oe_projects_project WHERE id = $1", self.projects["shared"])
        await self.add("oe_projects_project", **dict(row or {}) | {"id": project, "name": "apart"})
        team = await self.add("oe_teams_team", project_id=project, name="apart", metadata="{}")
        members = await self.db.fetch(
            "SELECT DISTINCT m.user_id FROM oe_teams_membership m JOIN oe_teams_team t ON t.id = m.team_id "
            "WHERE t.project_id = $1",
            self.projects["shared"],
        )
        for member in members:
            await self.add("oe_teams_membership", team_id=team, user_id=member["user_id"], role="member")
        self.objects["shared"] = project

    async def clear_apart(self, project: str, *tables: str) -> None:
        """Take the copy away with its rows in these tables. What hangs on them goes with them."""
        self.objects.pop("shared", None)
        for table in (*tables, "oe_teams_team"):
            await self.db.execute(f"DELETE FROM {table} WHERE project_id = $1", project)
        await self.db.execute("DELETE FROM oe_projects_project WHERE id = $1", project)


@dataclass(frozen=True)
class Intended:
    """A difference that is meant to be there. The run fails when it is no longer found."""

    name: str
    reason: str
    #: Where it may show: "status", "body" or a header by name. Anything else is a failure. The
    #: case needs a `check` as well, so that the answer of Rust is known to be the right one.
    fields: tuple[str, ...]


@dataclass(frozen=True)
class Case:
    """One request, sent to Python and to Rust."""

    name: str
    path: str
    who: str | None = "ann"
    expect: int = 200
    #: Which side has to have answered on the Rust address: "rust", or "python" when it forwards.
    by: str = "rust"
    headers: dict[str, str] = field(default_factory=dict)
    method: str = "GET"
    #: Claims to change in the token, or a function from the good token to the one sent.
    claims: dict[str, Any] = field(default_factory=dict)
    token: Callable[[str], str] | None = None
    #: Runs before the two requests, for example to change a row behind Python's back.
    before: Callable[[World], Awaitable[None]] | None = None
    #: Take back what `before` has changed: a general case borrows it from a case of the module.
    borrowed: bool = False
    intended: Intended | None = None
    #: Checks the JSON body, so that two servers that are wrong together do not pass.
    check: Callable[[Any], bool] | None = None
    #: For a write: how many changes it leaves, by kind and table: {"UPDATE oe_x_y": 1}.
    leaves: dict[str, int] | None = None
    #: The body: something JSON can hold, or a text that is sent as it is. Names in braces work as in the path.
    body: Any = None
    #: Send the request again when it is answered. This is the status expected then, or SUCCESS.
    again: int = 0
    #: How many of these requests are sent at once. The rows are compared as they are in the end.
    together: int = 1
    #: What those may answer when it depends on who comes first. Otherwise the answers have to be equal.
    statuses: tuple[int, ...] = ()
    #: What is asked right after it, without a pause: method, path, body and the status expected.
    then: tuple[tuple[str, str, Any, int], ...] = ()
    #: Python takes no lock here, so of several requests at once each may do it. Rust has to do it once,
    #: and only its changes have to be those in `leaves`.
    python_repeats: bool = False
    #: Python takes these rows in no order (LIMIT or SELECT without ORDER BY): lists are compared as sets.
    unordered: bool = False
    #: A subscriber writes so long after the answer that the usual pause can miss it. `LATE_EVENTS` says it of a route.
    late: bool = False
    #: Ask Rust alone, because Python gets it wrong: the statuses of the requests sent at once. "{nth}" in the
    #: body is the number of the request. The row has to hold what was accepted, and `check` sees each refusal.
    #: Without a body, `check` sees the list of all answers.
    alone: tuple[int, ...] = ()
    #: A pattern of what each server draws at random, such as a part of a stored file name.
    random: str = ""
    #: How far from now a write sets a time of its own. `SET_LATER` in the case file says it for a whole route.
    later: timedelta | None = None


Rows = dict[str, list[dict[str, Any]]]
#: Values JSON has no type for, as rust/port.py writes them.
TYPED: dict[str, Callable[[str], Any]] = {
    "moment": datetime.fromisoformat,
    "day": date.fromisoformat,
    "decimal": Decimal,
}


def written(text: str) -> tuple[Rows, list[Case]]:
    """The rows and cases of a file in compare/generated."""
    content = json.loads(text)
    return content["rows"], [Case(**case) for case in content["cases"]]


async def put(world: World, rows: Rows) -> None:
    """Insert the rows of a generated file. "{ann}" stands for a person, "{shared}" for a project."""
    names = {f"{{{name}}}": value for name, value in (world.people | world.projects).items()}

    def value(raw: Any) -> Any:
        if isinstance(raw, dict):
            ((kind, text),) = raw.items()
            return TYPED[kind](text)
        return names.get(raw, raw) if isinstance(raw, str) else raw

    for table, listed in rows.items():
        for row in listed:
            await world.add(table, **{name: value(raw) for name, raw in row.items()})


def standard_cases(path: str, anonymous: bool = False) -> list[Case]:
    """Sign-in, language and transport, the same for every ported route.

    A route that is `anonymous` also answers without sign-in. Python answers it then.
    """
    now = int(time.time())

    def tampered(token: str) -> str:
        head, body, signature = token.split(".")
        return f"{head}.{body}.{'A' if signature[0] != 'A' else 'B'}{signature[1:]}"

    def case(name: str, **how: Any) -> Case:
        if anonymous and how.get("expect") == 401:
            how |= {"expect": 0, "by": "python"}
        return Case(name=name, path=path, **how)

    return [
        case("no token", who=None, expect=401),
        case("other scheme", who=None, expect=401, headers={"Authorization": "Basic YTpi"}),
        case("token that is no token", who=None, expect=401, by="python", headers={"Authorization": "Bearer x"}),
        case("empty bearer", who=None, expect=401, by="python", headers={"Authorization": "Bearer"}),
        case("broken signature", expect=401, token=tampered),
        case("cut token", expect=401, by="python", token=lambda token: token.rsplit(".", 1)[0]),
        case("expired token", expect=401, claims={"iat": now - 7200, "exp": now - 3600}),
        case("expired token, German", expect=401, claims={"exp": now - 3600}, headers={"Accept-Language": "de"}),
        case("token of the future", expect=401, by="python", claims={"iat": now + 3600}),
        case("refresh token", expect=401, claims={"type": "refresh"}),
        case("role claimed in the token", who="viewer", expect=0, claims={"role": "admin", "permissions": ["*"]}),
        case("subject that is no id", expect=0, by="python", claims={"sub": "user-1"}),
        case("token of a module page", expect=403, by="python", claims={"oe_mod": "elsewhere"}),
        case("refresh token, module switched off", who="shut_out", expect=0, by="python", claims={"type": "refresh"}),
        case("unknown user", expect=401, claims={"sub": str(uuid.uuid4())}),
        case("inactive user", who="inactive", expect=401),
        # Older than the longest run, as the password was changed shortly before the seed.
        case("password changed since", who="moved_on", expect=401, claims={"iat": now - 6 * 3600}),
        case("password changed before", who="moved_on", expect=0),
        case("signed-out session", expect=401, claims={"sid": "signed-out"}),
        case("live session", expect=0, claims={"sid": "live"}),
        case("session not on file", expect=0, claims={"sid": "never-seen"}),
        case("session of someone else", who="ben", expect=0, claims={"sid": "signed-out"}),
        case("previous signing key", expect=0, token=lambda _: "previous"),
        case("unknown signing key", expect=401, token=lambda _: "unknown"),
        case("token without a type", expect=0, claims={"type": None}),
        case("German", expect=0, headers={"Accept-Language": "de-AT, en;q=0.5"}),
        case("Traditional Chinese", expect=0, headers={"Accept-Language": "zh-TW, ja;q=0.3"}),
        case("own request id", expect=0, headers={"X-Request-ID": "compare_1"}),
        case("bad request id", expect=0, headers={"X-Request-ID": "not valid!"}),
        case("over https", expect=0, headers={"X-Forwarded-Proto": "https"}),
        case("compressed", expect=0, headers={"Accept-Encoding": "gzip, br"}),
        case("module switched off", who="shut_out", expect=0, by="python"),
        case("API key", who=None, expect=401, by="python", headers={"X-API-Key": "oe_no_such_key"}),
        case("cross-origin", expect=0, by="python", headers={"Origin": "null"}),
        case("HEAD", expect=0, by="python", method="HEAD"),
        case("OPTIONS", expect=0, by="python", method="OPTIONS"),
    ]


#: What of the above is asked of every write of a module but the first.
ESSENTIAL = {
    "no token",
    "expired token, German",
    "unknown user",
    "live session",
    "German",
    "compressed",
    "module switched off",
    "cross-origin",
}


#: Answered by Python, with a success where the route can do without a body.
NO_BODY = {"a body that is null", "no body"}


def write_cases(path: str, body: bool, rows: bool = False) -> list[Case]:
    """What only a write is asked: pages of another origin, and bodies that are none. `rows`: it takes a list."""
    page, other = {"Origin": "http://localhost:5173"}, {"Origin": "https://elsewhere.example"}
    cases = [
        Case("a page of an allowed origin", path, headers=page),
        Case("a page of an allowed origin, refused", path, who=None, expect=401, headers=page),
        Case("a page of an allowed origin, with a cookie", path, headers={**page, "Cookie": "seen=1"}),
        Case("a page of another origin", path, headers=other),
    ]
    if not body:
        return [*cases, Case("a body nobody asked for", path, body={"a": [1]})]
    form = {"Content-Type": "application/x-www-form-urlencoded"}
    return [
        *cases,
        Case("a body that is no JSON", path, expect=422, by="python", body="{"),
        Case("a body that is no JSON, no token", path, who=None, expect=0, by="python", body="{"),
        Case("a body of another shape", path, expect=422, by="python", body="{}" if rows else "[]"),
        Case("a body that is null", path, expect=422, by="python", body="null"),
        Case("no body", path, expect=422, by="python", body=""),
        Case("no body, no token", path, who=None, expect=401, body=""),
        Case("a form", path, expect=422, by="python", body="a=1", headers=form),
        Case("NaN", path, expect=422, by="python", body='{"a": NaN}'),
    ]


def role_cases(path: str, permission: str | None) -> list[Case]:
    """Every role level, against the minimum role the running Python server exports."""
    return [
        Case(
            f"role of {who}",
            path,
            who=who,
            expect=0 if permission is None else 200 if allowed(who, permission) else 403,
        )
        for who in ROLES
    ]


@dataclass(frozen=True)
class Reader:
    """Who may read a route that is not open to every holder of its permission.

    A case file names it per route path in `READERS`; the base path of a route by id must be a record
    these people may read. `refused` is the status everyone else gets, 0 when the case file itself says
    it. `by` tells who words that refusal. `owner`: whoever owns the project in the path is a reader too. A route with `Access::Admin` has `ADMINS` without being named.
    """

    who: tuple[str, ...]
    refused: int = 403
    admin: bool = True
    by: str = "python"
    owner: bool = False

    def allows(self, who: str, path: str = "") -> bool:
        owns = self.owner and any(f"{{{project}}}" in path for project, owner in OWNERS.items() if owner == who)
        return who in self.who or owns or (self.admin and PEOPLE[who]["role"] == "admin")


#: Python's role requirement, which counts this title as an administrator and which Rust answers itself.
ADMINS = Reader(("superuser",), by="rust")


def for_readers(cases: list[Case], reader: Reader | None, stand_in: bool = False) -> list[Case]:
    """The general cases of a route with a reader.

    Where one of them expected Rust to answer somebody who is not a reader, it now expects the
    refusal. With `stand_in` an administrator asks what ann may not, so that these cases still reach
    an answer. Every other case, and every case of a route without a reader, is left as it is.
    """
    if reader is None:
        return cases

    def turned(case: Case) -> Case:
        if stand_in and case.who == "ann" and case.expect == 422 and not reader.allows("ann", case.path):
            # Python looks at the right before it looks at the body.
            return replace(case, who="admin")
        answered = case.who is not None and case.by == "rust" and case.expect in (0, 200)
        # The project is in the path or in the body.
        if not answered or reader.allows(case.who, f"{case.path} {case.body}"):
            return case
        if stand_in and case.who == "ann" and reader.allows("admin"):
            return replace(case, who="admin")
        return replace(case, expect=reader.refused, by=reader.by)

    return [turned(case) for case in cases]


def for_route(route: dict[str, Any], cases: list[Case]) -> list[Case]:
    """The general cases, with the method and the body of the route."""
    if route["method"] == "GET":
        return cases

    def fit(case: Case) -> Case:
        if case.method != "GET":
            return case
        body = example(route, usual_project(route)) if case.body is None else case.body
        expect = (route.get("always") or SUCCESS) if case.expect == 200 else case.expect
        how = {} if case.before else {"before": route.get("before"), "borrowed": True}
        return replace(case, method=route["method"], body=body, expect=expect, **how)

    return [fit(case) for case in cases]


def removal_cases(
    of: str, record: str, foreign: str, leaves: dict[str, int] | None = None, without: str = "ann", who: str = "manager"
) -> list[Case]:
    """What every delete of a record by its id is asked. `record` is in the shared project, "{}" is `of`."""

    def case(name: str, id: str, expect: int, person: str = who, **how: Any) -> Case:
        return Case(f"{of.split('/')[3]} {name}", of.format(id), method="DELETE", who=person, expect=expect, **how)

    unknown = "00000000-0000-4000-8000-00000000dead"
    return [
        case("removed", record, 204, leaves=leaves),
        case("removal without the right", record, 403, without, leaves={}),
        case("removal from outside the project", record, 404, "stranger", leaves={}),
        case("removal of a foreign record", foreign, 404, leaves={}),
        case("removal of nothing", unknown, 404, leaves={}),
        case("removal of nothing, German", unknown, 404, headers={"Accept-Language": "de"}, leaves={}),
        case("removal of no id", "first", 0, by="python"),
        case("removed twice", record, 204, again=404, leaves=leaves),
    ]


def at_once(of: str, record: str, leaves: dict[str, int] | None = None, who: str = "manager") -> Case:
    """Four removals of one record. Python answers some of them after the record has gone."""
    name = f"{of.split('/')[3]} removed four times at once"
    path = of.format(record)
    return Case(
        name,
        path,
        method="DELETE",
        who=who,
        expect=0,
        together=4,
        statuses=(204, 404),
        leaves=leaves,
        python_repeats=True,
    )


def example(route: dict[str, Any], project: str) -> Any:
    """The body the case file names for a route, for one project. See `for_project`."""
    body = route.get("example")
    if body is None or not (route.get("project_in_body") or route.get("record")):
        return body
    text = re.sub(r"{(\w+)_shared}", r"{\1}", json.dumps(body).replace("{shared}", "{project_id}"))
    return json.loads(for_project(text, project))


def usual_project(route: dict[str, Any]) -> str:
    """The project of the cases that ask nothing about projects: one that ann may open."""
    return "{mine}" if route["project"] == "owner" else "{shared}"


def _stated(rule_set: str, shipped: bool) -> Callable[[World], Awaitable[None]]:
    """Rewrite the export as Python writes it while the set runs as shipped, or while it does not."""

    async def edit(world: World) -> None:
        from app.core.permission_export import export_path

        path = export_path()
        export = json.loads(path.read_text(encoding="utf-8"))
        others = [name for name in export["rule_sets"] if name != rule_set]
        export["rule_sets"] = [*others, rule_set] if shipped else others
        path.write_text(json.dumps(export), encoding="utf-8")

    return edit


def changed_rules(rule_set: str, path: str, **how: Any) -> list[Case]:
    """A rule set that a pack has changed is judged by Python; the second case puts the export back."""
    return [
        Case(f"{rule_set}: changed rules", path, by="python", before=_stated(rule_set, False), **how),
        Case(f"{rule_set}: rules as shipped again", path, before=_stated(rule_set, True), **how),
    ]


def for_project(text: str, project: str) -> str:
    """Put a project in: "{project_id}" becomes the project, and "{area_id}" becomes "{area_id_shared}"."""
    name = project.strip("{}")
    return re.sub(r"{(\w+)}", lambda match: project if match[1] == "project_id" else f"{{{match[1]}_{name}}}", text)


def allowed(who: str, permission: str) -> bool:
    """Whether the matrix gives the permission to this person."""
    from app.core.permission_export import export_path
    from app.core.permissions import ROLE_HIERARCHY, Role, _resolve_role

    minimum = Role(json.loads(export_path().read_text(encoding="utf-8"))["permissions"][permission])
    role = _resolve_role(PEOPLE[who]["role"])
    return role is not None and ROLE_HIERARCHY[role] >= ROLE_HIERARCHY[minimum]


def project_cases(route: dict[str, Any]) -> list[Case]:
    """Who may open which project, the same for every route of a project."""
    if route["project"] == "owner":
        return owner_cases(route)
    live = route["project"] == "live"
    mapped = route["project"] == "mapped"
    strict = live or route["project"] == "own"
    refused = 403 if live else 404

    def case(name: str, who: str | None, project: str, expect: int, **how: Any) -> Case:
        return Case(name, project_path(route, project), who=who, expect=expect, body=example(route, project), **how)

    untranslated = {"by": "python"} if strict else {}
    refusal = {"by": "python"} if live or mapped else {}
    # A module may leave a record that is not on file to Python, which words that refusal.
    missing = {"by": "python"} if route.get("missing_by_python") or mapped else untranslated
    answer = 404
    if isinstance(route.get("missing"), int):
        answer = route["missing"]
    elif route.get("missing"):
        missing = {"by": route["missing"]}
    # The id of a record says nothing about how its project was written.
    by_admin = {"expect": 200} if mapped else {"expect": answer, **missing}
    ids = [
        case("project id in capitals", "lead", "0B9D0C52-6F0B-4B38-8B1E-0D8A3F0D9A11", 0, by="python"),
        case("project id that is none", "lead", "nothing", 0, by="python"),
    ]
    return [
        case("own project", "lead", "{own}", 200),
        case("team member", "manager", "{shared}", 200),
        case("project of the own company", "lead", "{company}", 200),
        case("project of the default company", "clerk", "{foreign}", 200),
        case("foreign project", "stranger", "{foreign}", refused, **refusal),
        case("foreign project, member of a company", "lead", "{foreign}", 403 if strict else 404, **refusal),
        case("foreign company", "clerk", "{company}", 403 if strict else 404, **refusal),
        case("administrator", "admin", "{foreign}", 200),
        case("administrator by title", "superuser", "{foreign}", refused, **refusal),
        case("archived project", "lead", "{archived}", 404 if strict else 200, **untranslated),
        case("archived project of someone else", "stranger", "{archived}", 404, **(refusal | untranslated)),
        case("unknown project", "lead", "{unknown}", answer, **missing),
        case("unknown project, administrator", "admin", "{unknown}", **by_admin),
        case("no token for a foreign project", None, "{foreign}", 401),
        *([] if route.get("record") else ids),
    ]


def owner_cases(route: dict[str, Any]) -> list[Case]:
    """The same for a route that only the owner and an administrator may read."""

    def case(name: str, who: str | None, project: str, expect: int, **how: Any) -> Case:
        return Case(name, project_path(route, project), who=who, expect=expect, body=example(route, project), **how)

    answer, by = 404, "python"
    if isinstance(route.get("missing"), int):
        answer = route["missing"]
    elif route.get("missing"):
        by = route["missing"]
    return [
        case("own project", "lead", "{own}", 200),
        case("administrator", "admin", "{foreign}", 200),
        case("administrator by title", "superuser", "{foreign}", 403),
        case("team member", "manager", "{shared}", 403),
        case("project of the own company", "lead", "{company}", 403),
        case("project of the default company", "clerk", "{foreign}", 403),
        case("foreign project", "stranger", "{foreign}", 403),
        case("archived project", "lead", "{archived}", 404, by="python"),
        case("archived project of someone else", "stranger", "{archived}", 404, by="python"),
        case("unknown project", "lead", "{unknown}", answer, by=by),
        case("unknown project, administrator", "admin", "{unknown}", answer, by=by),
        case("no token for a foreign project", None, "{foreign}", 401),
        case("project id in capitals", "lead", "0B9D0C52-6F0B-4B38-8B1E-0D8A3F0D9A11", 0, by="python"),
        case("project id that is none", "lead", "nothing", 0, by="python"),
    ]


def project_path(route: dict[str, Any], project: str | None = None) -> str:
    """The path of a route for one project, by default one that ann may open.

    An `{area_id}` in it becomes `{area_id_shared}`, see World.objects. A route with the project in its
    body has it only there.
    """
    project = project or usual_project(route)
    path, record = route["path"], route.get("record")
    if isinstance(record, str):
        # Routes of one module call their ids alike; the case file gives the whole path or names the records.
        path = record if "/" in record else re.sub(r"{\w+}", f"{{{record}}}", path)
    if "{project_id}" in path or route.get("record") or route.get("project_in_body"):
        return for_project(path, project) + route.get("query", "")
    return f"{path}?project_id={project}{route.get('query', '')}"


#: Keys that jsonb keeps in another order than this one.
MIXED = {"zz": 1, "a": "ü"}


def as_sent(cases: list[Case], name: str, *fields: str) -> Case:
    """The successful write `name` again, with objects whose keys a jsonb column would sort.

    A create answers them in the order they were sent in, so the answers differ when a server reads the row again.
    """
    source = next(case for case in cases if case.name == name)
    body = dict(source.body)
    for key in fields:
        value = body.get(key)
        if isinstance(value, list):
            body[key] = [{**item, **MIXED} if isinstance(item, dict) else item for item in value]
        elif value is None or isinstance(value, dict):
            body[key] = {**(value or {}), **MIXED}
    return replace(source, name=f"{name}, keys in the order sent", body=body, check=None)
