"""The record a route is about, and the rows its body names, once in every project.

The standard cases ask who may open which project. A case file often has the record of a write in one
project only, so each other project gets a copy for the time of those cases, with the rows above it.
"""

import json
import re
import uuid
from dataclasses import dataclass, field, replace
from typing import Any

import asyncpg
from kit import Case, World, example, project_path, usual_project

UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
PLACES = ("shared", "own", "company", "foreign", "archived")
PROJECTS, USERS = "oe_projects_project", "oe_users_user"
REFERENCES = """
    SELECT a.attname AS name, c.confrelid::regclass::text AS of
    FROM pg_constraint c JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = c.conkey[1]
    WHERE c.contype = 'f' AND cardinality(c.conkey) = 1 AND c.conrelid = $1::regclass"""
COMPUTED = "SELECT attname FROM pg_attribute WHERE attrelid = $1::regclass AND attnum > 0 AND attgenerated <> ''"

KIND = "SELECT atttypid::regtype::text FROM pg_attribute WHERE attrelid = $1::regclass AND attname = 'id'"


@dataclass
class StandIns:
    """The copies for one route."""

    world: World
    tables: tuple[str, ...]
    #: The tables that refer to others, kept from route to route.
    references: dict[str, dict[str, str]]
    made: list[tuple[str, str]] = field(default_factory=list)
    copies: dict[tuple[str, str], str] = field(default_factory=dict)
    found: dict[str, str | None] = field(default_factory=dict)

    async def refers(self, table: str) -> dict[str, str]:
        if table not in self.references:
            rows = await self.world.db.fetch(REFERENCES, table)
            self.references[table] = {row["name"]: row["of"] for row in rows}
        return self.references[table]

    async def find(self, id: str) -> str | None:
        """The table of the case file that has this row."""
        if id not in self.found:
            self.found[id] = None
            for table in self.tables:
                kind = await self.world.db.fetchval(KIND, table)
                if kind and await self.world.db.fetchval(f"SELECT 1 FROM {table} WHERE id = $1::text::{kind}", id):
                    self.found[id] = table
                    break
        return self.found[id]

    async def home(self, table: str, id: str, seen: frozenset[str] = frozenset()) -> str | None:
        """The project a row belongs to, by itself or through the rows above it."""
        row = await self.world.db.fetchrow(f"SELECT * FROM {table} WHERE id::text = $1", id)
        if row is None or id in seen:
            return None
        if row.get("project_id"):
            return str(row["project_id"])
        for name, of in (await self.refers(table)).items():
            if of == PROJECTS and row[name]:
                return str(row[name])
        for name, of in (await self.refers(table)).items():
            if (
                of not in (PROJECTS, USERS)
                and row[name]
                and (found := await self.home(of, str(row[name]), seen | {id}))
            ):
                return found
        return None

    async def copy(self, table: str, id: str, source: str, target: str) -> str:
        """The same row in the project `target`: itself when it is there already."""
        if source == target:
            return id
        if (id, target) in self.copies:
            return self.copies[id, target]
        db = self.world.db
        row = dict(await db.fetchrow(f"SELECT * FROM {table} WHERE id::text = $1", id) or {})
        new = str(uuid.uuid4())
        self.copies[id, target] = new
        for name in [line["attname"] for line in await db.fetch(COMPUTED, table)]:
            row.pop(name)
        kind = type(row["id"])
        for name, of in (await self.refers(table)).items():
            above = row[name] and str(row[name])
            if above and of not in (PROJECTS, USERS) and await self.home(of, above) == source:
                row[name] = type(row[name])(await self.copy(of, above, source, target))
        for name, value in row.items():
            if name != "id" and str(value) == source:
                row[name] = type(value)(target)
        row["id"] = kind(new)
        for _ in range(3):
            try:
                await self.world.add(table, **row)
                self.made.append((table, new))
                return new
            except asyncpg.UniqueViolationError as exc:
                columns = re.findall(r"\w+", (exc.detail or "").partition("(")[2].partition(")=")[0])
                free = [
                    name for name in columns if type(row.get(name)) in (int, str) and not UUID.match(str(row[name]))
                ]
                if not free:
                    # One of its kind in every project: the one that is there.
                    asked = " AND ".join(f'"{name}" = ${at}' for at, name in enumerate(columns, 1))
                    there = await db.fetchval(f"SELECT id FROM {table} WHERE {asked}", *(row[name] for name in columns))
                    self.copies[id, target] = str(there)
                    return str(there)
                value = row[free[-1]]
                row[free[-1]] = value + 1000 if isinstance(value, int) else f"{value[:-4]}{new[:4]}"
        raise LookupError(f"no copy of {id} in {table}")

    def project(self, place: str) -> str:
        """The project a place means now: "{shared}" is a project apart in some modules."""
        return self.world.path(f"{{{place}}}")

    async def projects_in(self, text: str) -> list[str]:
        """The ids of projects in a text, also of one that only the case file knows."""
        known = {*self.world.projects.values(), self.project("shared")}
        asked = f"SELECT 1 FROM {PROJECTS} WHERE id::text = $1"
        return [id for id in UUID.findall(text) if id in known or await self.world.db.fetchval(asked, id)]

    async def moved(self, text: str, target: str, stays: frozenset[str] = frozenset()) -> str:
        """The text with every row of a project exchanged for the one in `target`, but for those that stay."""
        projects = await self.projects_in(text)
        for id in dict.fromkeys(UUID.findall(text)):
            if id in projects or id in stays or id in self.world.people.values():
                continue
            if (table := await self.find(id)) and (source := await self.home(table, id)):
                text = text.replace(id, await self.copy(table, id, source, target))
        return text

    async def settle(self, route: dict[str, Any], path: str, good: list[Case]) -> str:
        """The path for the standard cases: that of a good case where the one made up names nothing that is there.

        A case file that gives the path itself has chosen.
        """
        known = self.world.people | self.world.projects | self.world.objects
        text = path + json.dumps(route.get("example"))
        loose = any(name not in known for name in re.findall(r"{(\w+)}", path))
        named = [id for id in UUID.findall(self.world.path(text)) if await self.find(id)]
        good = [case for case in good if not route["body"] or isinstance(case.body, dict | list)]
        if route["base"] or not route["project"] or not good or not (loose or named):
            return path
        if route["body"]:
            # Names stay names, for an id may be a new one when the module is entered again.
            sent = re.sub(
                r"{(me|\w+_me)}",
                lambda match: self.world.path(match[0], good[0].who),
                json.dumps(good[0].body, ensure_ascii=False),
            )
            if route.get("project_in_body"):
                # The body says the project, so each project case puts in its own.
                named = [f"{{{name}}}" for name in re.findall(r"{(\w+)}", sent) if name in self.world.projects]
                projects = [] if "{project_id}" in sent else [*named, *await self.projects_in(sent)]
                sent = sent.replace(projects[0], "{project_id}") if projects else sent
            route["example"] = json.loads(sent)
        return good[0].path

    def told(self, route: dict[str, Any], place: str) -> str:
        """The body of the route for one project, with every name exchanged for an id that is there.

        "{area_id}" is "{area_id_own}" in the project `own`, and that of the shared project where `own` has none yet.
        """
        known = self.world.people | self.world.projects | self.world.objects

        def id(match: re.Match[str]) -> str:
            name = match[1]
            if name == "me" or name.endswith("_me"):
                return match[0]
            stem = name.removesuffix(f"_{place}")
            return next((known[one] for one in (name, f"{stem}_shared", stem) if one in known), match[0])

        return re.sub(r"{(\w+)}", id, json.dumps(example(route, f"{{{place}}}"), ensure_ascii=False))

    def held(self, route: dict[str, Any], path: str, place: str) -> str | None:
        """The path for one project by its names, where the body names rows of that project that are there.

        A copy of the record would be one those rows do not belong to.
        """
        known = self.world.people | self.world.projects | self.world.objects
        there = project_path(route, f"{{{place}}}")
        sent = re.findall(r"{(\w+)}", json.dumps(example(route, f"{{{place}}}")))
        if path != project_path(route) or any(name not in known for name in re.findall(r"{(\w+)}", there)):
            return None
        return there if any(name in self.world.objects and name.endswith(f"_{place}") for name in sent) else None

    def placed(self, route: dict[str, Any]) -> None:
        """The body of the cases that ask nothing about projects, with the ids of this moment."""
        if route.get("example") is not None:
            route["example"] = json.loads(self.told(route, usual_project(route).strip("{}")))

    async def cases(self, route: dict[str, Any], path: str, cases: list[Case]) -> list[Case]:
        """The cases, with the project cases of this route on records that are there."""
        world = self.world
        known = world.people | world.projects | world.objects
        source, sent = world.path(path), self.told(route, "shared")
        used = project_path(route, "{own}") + json.dumps(example(route, "{own}"))
        lacking = any(name not in known for name in re.findall(r"{(\w+)}", used))
        named = [id for id in UUID.findall(sent) if await self.find(id)]
        if not route["project"] or not (lacking or named or "?" in path) or not UUID.search(source + sent):
            return cases
        here = re.fullmatch(re.sub(r"\\{(\w+)\\}", r"(?P<\1>[^/]+)", re.escape(route["path"])), source.split("?")[0])
        shared = self.project("shared")
        start = next(iter(await self.projects_in(source)), shared)
        if here and "project_id" in here.groupdict():
            start = here["project_id"]

        def asked(path: str, body: Any) -> tuple[str, str]:
            return path, json.dumps(body, sort_keys=True)

        async def put(place: str, target: str) -> tuple[str, Any]:
            held = self.held(route, path, place)
            at = world.path(held) if held else (await self.moved(source, target)).replace(start, target)
            # What goes with that record is not copied either, whatever project it says it is in.
            own = {id for name, id in world.objects.items() if held and name.endswith(f"_{place}")}
            body = await self.moved(self.told(route, place), target, frozenset(own))
            body = body.replace(world.projects["shared"], target).replace(shared, target)
            return at, json.loads(body.replace(start, target))

        placed = {}
        for place in PLACES:
            key = asked(project_path(route, f"{{{place}}}"), example(route, f"{{{place}}}"))
            placed[key] = await put(place, self.project(place))
        # The cases that ask nothing about projects send the same body, on the path every case of the route has.
        usual = usual_project(route).strip("{}")
        general = asked(path, example(route, f"{{{usual}}}"))
        if general not in placed:
            # Where the body says the project, the rows it names go with it. Otherwise the path has settled it.
            own = json.loads(self.told(route, usual))
            placed[general] = await put(usual, self.project(usual)) if route.get("project_in_body") else (path, own)
        # A case about the body itself, such as one that is no JSON, keeps its own.
        return [
            replace(case, path=found[0], body=found[1]) if (found := placed.get(asked(case.path, case.body))) else case
            for case in cases
        ]

    async def leave(self) -> None:
        for table, id in reversed(self.made):
            await self.world.db.execute(f"DELETE FROM {table} WHERE id::text = $1", id)
