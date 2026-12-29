"""Requests for every read route, made from the FastAPI signatures and the rows of the database.

Ids come from the answers of list routes and from the tables, so that a request points at something.
Nothing is random: the same database and code give the same requests.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote

import httpx
import port
from auto_data import Filler, few_of, models, nouns

#: How many requests one route gets at most.
PER_ROUTE = 24
#: How many id combinations are tried until a route answers with data.
TRIES = 8
UNKNOWN = "5f0c6c1e-93d6-4b8e-9d55-0a4a7c1b2d3e"
LIST_KEYS = ("items", "results", "data", "rows", "entries", "records")
PAGING = {"limit", "offset", "page", "page_size", "per_page", "skip"}
SORTING = {"sort", "sort_by", "sort_field", "order_by", "order", "sort_order", "sort_dir", "direction"}
SEARCHING = {"q", "search", "query", "text", "keyword", "term"}


@dataclass
class Parameter:
    name: str
    hint: Any
    required: bool
    default: Any
    least: int | None
    most: int | None
    allowed: list[str]


@dataclass
class Route:
    module: str
    name: str
    path: str
    aliases: list[str]
    path_names: list[str]
    query: list[Parameter]
    endpoint: Any

    def matches(self, template: str) -> bool:
        def shape(text: str) -> str:
            return re.sub(r"{\w+}", "{}", text).rstrip("/")

        return shape(template) in {shape(path) for path in [self.path, *self.aliases]}


@dataclass(frozen=True)
class Request:
    name: str
    path: str
    who: str | None = "owner"
    headers: tuple[tuple[str, str], ...] = ()


@dataclass
class Found:
    """The best answer of a route while looking for ids."""

    values: dict[str, str] = field(default_factory=dict)
    query: dict[str, str] = field(default_factory=dict)
    status: int = 0
    full: bool = False
    detail: str = ""
    items: list[Any] = field(default_factory=list)


def plain(hint: Any) -> Any:
    import types
    import typing

    if typing.get_origin(hint) is typing.Annotated:
        hint = typing.get_args(hint)[0]
    if typing.get_origin(hint) in (typing.Union, types.UnionType):
        rest = [one for one in typing.get_args(hint) if one is not type(None)]
        return plain(rest[0]) if rest else str
    return typing.get_origin(hint) or hint


def parameter(one: Any) -> Parameter:
    info = one.field_info
    bounds = {
        key: getattr(rule, key) for rule in info.metadata for key in ("ge", "gt", "le", "lt") if hasattr(rule, key)
    }
    required = info.is_required()
    default = None if required else info.get_default(call_default_factory=True)
    least = bounds.get("ge", bounds["gt"] + 1 if isinstance(bounds.get("gt"), int) else None)
    most = bounds.get("le", bounds["lt"] - 1 if isinstance(bounds.get("lt"), int) else None)
    hint = plain(info.annotation)
    return Parameter(one.alias, hint, required, default, least, most, few_of(info.annotation, list(info.metadata)))


def routes() -> list[Route]:
    """Every GET route the Python server mounts, each once."""
    port.backend()
    found = []
    for read in port.reads():
        every = [read.route.dependant, *port.dependencies(read.route.dependant)]
        query = {one.alias: parameter(one) for part in every for one in part.query_params}
        path_names = re.findall(r"{(\w+)(?::\w+)?}", read.path)
        found.append(
            Route(
                read.module,
                read.name,
                re.sub(r":\w+}", "}", read.path),
                read.aliases,
                path_names,
                list(query.values()),
                read.route.endpoint,
            )
        )
    found += inline({path for route in found for path in [route.path, *route.aliases]})
    return sorted(found, key=lambda route: (route.module, route.path))


def inline(known: set[str]) -> list[Route]:
    """The routes declared inside `create_app`, which belong to no router."""
    from fastapi.routing import APIRoute

    from app.main import create_app

    found = []
    for route in create_app().routes:
        if isinstance(route, APIRoute) and "GET" in route.methods and route.path_format not in known:
            every = [route.dependant, *port.dependencies(route.dependant)]
            query = {one.alias: parameter(one) for part in every for one in part.query_params}
            path = route.path_format
            names = re.findall(r"{(\w+)}", path)
            found.append(
                Route("core.main", route.endpoint.__name__, path, [], names, list(query.values()), route.endpoint)
            )
            known.add(path)
    return found


def items_of(body: Any) -> list[Any]:
    """The rows of an answer that is a list, or holds one."""
    if isinstance(body, list):
        return body
    if isinstance(body, dict):
        for key in LIST_KEYS:
            if isinstance(body.get(key), list):
                return body[key]
        listed = [value for value in body.values() if isinstance(value, list) and value and isinstance(value[0], dict)]
        if listed:
            return listed[0]
    return []


def meaningful(response: httpx.Response) -> bool:
    """A success whose body says something: not an empty list and not only zeros."""
    if response.status_code != 200 or not response.content:
        return False
    if "json" not in response.headers.get("content-type", ""):
        return True
    try:
        body = response.json()
    except ValueError:
        return True

    def says(value: Any) -> bool:
        if isinstance(value, dict):
            for key in LIST_KEYS:
                if isinstance(value.get(key), list):
                    return bool(value[key])
            held = [v for v in value.values() if isinstance(v, list | dict)]
            if held and not any(says(v) for v in held):
                return False
            return any(says(v) for k, v in value.items() if k not in PAGING and not k.endswith("_id"))
        if isinstance(value, list):
            return bool(value)
        if isinstance(value, str):
            return value not in ("", "0", "0.0", "0.00")
        return bool(value)

    return says(body)


class Ids:
    """Where the ids of a path come from."""

    def __init__(self, db: Any) -> None:
        self.db = db
        self.metadata = models()
        self.filler = Filler(self.metadata)
        self.columns: dict[str, set[str]] = {}
        #: Per list path, the ids its answers held. Per field name, the values seen under it.
        self.listed: dict[str, list[str]] = {}
        self.fields: dict[str, list[str]] = {}
        self.projects: list[str] = []
        self.ranked: dict[str, list[str]] = {}
        self.by_module: dict[str, list[str]] = {}
        self.asked: dict[str, list[str]] = {}

    async def load(self) -> None:
        for row in await self.db.fetch(
            "SELECT table_name, column_name FROM information_schema.columns WHERE table_schema = 'public'"
        ):
            self.columns.setdefault(row["table_name"], set()).add(row["column_name"])
        for table in self.filler.sorted:
            module = self.filler.module(table)
            if module and table.name in self.columns:
                self.by_module.setdefault(module, []).append(table.name)

    async def rows(self, query: str, *values: Any) -> list[str]:
        key = f"{query} {values}"
        if key not in self.asked:
            try:
                self.asked[key] = [str(row[0]) for row in await self.db.fetch(query, *values)]
            except Exception:  # noqa: BLE001 - a column of another type
                self.asked[key] = []
        return self.asked[key]

    async def of_projects(self, module: str) -> list[str]:
        """The projects, the one with most rows of the module first."""
        if module in self.ranked:
            return self.ranked[module]
        weight = dict.fromkeys(self.projects, 0)
        for table in self.by_module.get(module, []):
            if "project_id" in self.columns[table]:
                for row in await self.db.fetch(
                    f'SELECT project_id::text AS p, count(*) AS n FROM "{table}" GROUP BY 1'  # noqa: S608
                ):
                    if row["p"] in weight:
                        weight[row["p"]] += row["n"]
        self.ranked[module] = sorted(weight, key=lambda project: -weight[project])
        return self.ranked[module]

    def tables(self, module: str, name: str, before: str) -> list[str]:
        word = before.replace("-", "_").rstrip("s") if name in ("id", "item_id", "entry_id", "record_id") else name
        own = self.by_module.get(module, [])
        found: list[str] = []
        for noun in nouns(word):
            found += sorted((t for t in own if t.endswith(f"_{noun}")), key=len)
        for noun in nouns(word)[:4]:
            found += sorted((t for t in self.columns if t.endswith(f"_{noun}") and t not in own), key=len)
        if name in ("id", "item_id"):
            found += own[:4]
        return list(dict.fromkeys(found))[:5]

    async def candidates(self, route: Route, name: str, chosen: dict[str, str]) -> list[str]:
        if name == "project_id":
            return (await self.of_projects(route.module))[:4]
        template = route.path.split("{" + name + "}")[0]
        before = template.rstrip("/").rsplit("/", 1)[-1]
        found = list(self.listed.get(template.rstrip("/"), []))[:3] if name in route.path_names else []
        if name != "id":
            found += self.fields.get(name, [])[:3]
        if name == "id" or name.endswith("_id"):
            for table in self.tables(route.module, name, before):
                if "id" not in self.columns[table]:
                    continue
                narrow = [(k, v) for k, v in chosen.items() if k in self.columns[table] and k != name]
                where = " AND ".join(f'"{k}"::text = ${i}' for i, (k, _) in enumerate(narrow, 1))
                found += await self.rows(
                    f'SELECT id::text FROM "{table}"'  # noqa: S608
                    + (f" WHERE {where}" if where else "")
                    + " ORDER BY 1 LIMIT 3",
                    *[v for _, v in narrow],
                )
        else:
            found += await self.column_values(route.module, name)
        return list(dict.fromkeys(found))[:6]

    async def column_values(self, module: str, name: str) -> list[str]:
        found: list[str] = []
        for table in self.by_module.get(module, []):
            if name in self.columns[table]:
                found += await self.rows(
                    f'SELECT DISTINCT "{name}"::text FROM "{table}" WHERE "{name}" IS NOT NULL '  # noqa: S608
                    "ORDER BY 1 LIMIT 3"
                )
        return list(dict.fromkeys(found))[:4]

    def harvest(self, route: Route, found: Found) -> None:
        items = [item for item in found.items if isinstance(item, dict)]
        ids = [str(item["id"]) for item in items if isinstance(item.get("id"), str | int)]
        if ids:
            for path in [route.path, *route.aliases]:
                key = path.rstrip("/")
                self.listed[key] = list(dict.fromkeys([*self.listed.get(key, []), *ids]))[:5]
        for item in items[:20]:
            for name, value in item.items():
                if name != "id" and isinstance(value, str | int) and not isinstance(value, bool) and value != "":
                    seen = self.fields.setdefault(name, [])
                    if str(value) not in seen and len(seen) < 6 and len(str(value)) < 80:
                        seen.append(str(value))


def url(path: str, values: dict[str, str], query: dict[str, str]) -> str:
    filled = re.sub(r"{(\w+)}", lambda m: quote(values.get(m[1], UNKNOWN), safe=""), path)
    asked = "&".join(f"{quote(k)}={quote(v, safe='')}" for k, v in query.items())
    return f"{filled}?{asked}" if asked else filled


async def hit(ids: Ids, route: Route, one: Parameter, found: Found) -> str:
    """A value of the parameter that should match something."""
    if one.allowed:
        return one.allowed[0]
    name, hint = one.name, one.hint
    if name == "project_id":
        return ((await ids.of_projects(route.module)) or [UNKNOWN])[0]
    if hint is bool:
        return "false" if one.default is True else "true"
    if hint in (int, float):
        value = one.default if isinstance(one.default, int | float) and one.default else 1
        if name == "year":
            value = 2026
        return str(max(value, one.least) if one.least is not None else value)
    if hint in (dt.date, dt.datetime):
        early = any(word in name for word in ("from", "start", "since", "after"))
        day = "2020-01-01" if early else "2030-12-31"
        return day if hint is dt.date else f"{day}T00:00:00Z"
    if name in SEARCHING:
        for item in found.items:
            if isinstance(item, dict):
                for key in ("name", "title", "subject", "description", "code"):
                    if isinstance(item.get(key), str) and item[key].split():
                        return item[key].split()[0]
        return "a"
    if name.endswith("_id") or name == "id" or hint is uuid.UUID:
        return ((await ids.candidates(route, name, found.values)) or [UNKNOWN])[0]
    for item in found.items:
        if isinstance(item, dict) and isinstance(item.get(name), str) and item[name]:
            return item[name]
    values = await ids.column_values(route.module, name) or ids.fields.get(name, [])
    if values:
        return values[0]
    if "date" in name or name in ("from", "to", "month"):
        return "2026-06" if name == "month" else "2030-12-31" if name == "to" else "2020-01-01"
    return str(one.default) if one.default else "a"


def miss(one: Parameter) -> str | None:
    if one.allowed or one.hint is bool:
        return None
    if one.hint in (int, float):
        value = one.most if one.most is not None else 999999
        return str(value)
    if one.hint is dt.date:
        return "1999-01-31"
    if one.hint is dt.datetime:
        return "1999-01-31T00:00:00Z"
    if one.name.endswith("_id") or one.hint is uuid.UUID:
        return UNKNOWN
    return "zzz-no-such-ü"


def wrong(one: Parameter) -> str | None:
    if one.allowed:
        return "no_such_value"
    if one.hint in (int, float, bool, dt.date, dt.datetime, uuid.UUID) or one.name.endswith("_id"):
        return "x"
    return "x" * 2001 if one.name in SEARCHING else None


async def look(ids: Ids, route: Route, ask: Callable[[Request], Awaitable[httpx.Response | None]]) -> Found:
    """Try ids until the route answers with data, and remember what its answer held."""
    best = Found()
    names = list(route.path_names)
    needed = [one for one in route.query if one.required or one.name == "project_id"]
    choices: list[dict[str, str]] = [{}]
    for name in names:
        wider = []
        for chosen in choices:
            options = await ids.candidates(route, name, chosen) or [UNKNOWN]
            wider += [{**chosen, name: option} for option in options]
        choices = wider[: TRIES * 2]
    projects: list[str | None] = [None]
    if any(one.name == "project_id" for one in needed):
        projects = (await ids.of_projects(route.module))[:3] or [None]
    attempts = [(values, project) for values in choices for project in projects]
    # Spread over both lists, so that a long first list does not use up every try.
    attempts.sort(key=lambda pair: choices.index(pair[0]) + projects.index(pair[1]))
    for values, project in attempts[:TRIES]:
        query = {}
        for one in needed:
            query[one.name] = project or await hit(ids, route, one, Found(values=values))
        answer = await ask(Request("look", url(route.path, values, query)))
        status = answer.status_code if answer is not None else 0
        full = answer is not None and meaningful(answer)
        rank = (full, status == 200, status not in (404, 0))
        if not best.status or rank > (best.full, best.status == 200, best.status not in (404, 0)):
            best = Found(values, query, status, full)
            if answer is not None:
                if status == 200 and "json" in answer.headers.get("content-type", ""):
                    best.items = items_of(answer.json())
                else:
                    best.detail = answer.text[:200]
        if full:
            break
    ids.harvest(route, best)
    return best


async def requests(ids: Ids, route: Route, found: Found, limit: int = PER_ROUTE) -> list[Request]:
    """The requests of one route, the most telling first."""
    values, query = found.values, found.query
    base = url(route.path, values, query)
    made = [
        Request("base", base),
        Request("no sign-in", base, who=None),
        Request("missing permission", base, who="nobody"),
        Request("someone else", base, who="stranger"),
    ]

    def add(name: str, changed: dict[str, str] | None = None, ids_: dict[str, str] | None = None) -> None:
        made.append(Request(name, url(route.path, ids_ or values, {**query, **(changed or {})})))

    named = {one.name: one for one in route.query}
    for name in route.path_names:
        add(f"unknown {name}", ids_={**values, name: UNKNOWN})
    if route.path_names:
        add("an id that is none", ids_={**values, route.path_names[-1]: "nothing"})
    if "project_id" in named and not named["project_id"].required:
        made.append(
            Request("without a project", url(route.path, values, {k: v for k, v in query.items() if k != "project_id"}))
        )
    size = next((name for name in ("limit", "page_size", "per_page") if name in named), None)
    skip = next((name for name in ("offset", "page", "skip") if name in named), None)
    if size:
        most = named[size].most
        add("one per page", {size: "1"})
        add("page size zero", {size: "0"})
        add("largest page", {size: str(most if most is not None else 100000)})
        if most is not None:
            add("page too large", {size: str(most + 1)})
    if skip:
        add("second", {skip: "2" if skip == "page" else "1", **({size: "1"} if size else {})})
        add("behind the end", {skip: "100000"})
        add("negative page", {skip: "-1"})
    for name, one in named.items():
        if name in SORTING:
            keys = one.allowed
            if not keys and name in ("order", "sort_order", "sort_dir", "direction"):
                keys = ["asc", "desc"]
            if not keys:
                first = next((item for item in found.items if isinstance(item, dict)), {})
                keys = [k for k in ("created_at", "name", "title", "status", "code", "amount") if k in first][:3]
            for key in keys[:6]:
                add(f"{name}={key}", {name: key, **({size: "3"} if size else {})})
            add(f"bad {name}", {name: "no_such_value"})
    others = [one for name, one in named.items() if name not in PAGING | SORTING and name != "project_id"]
    for one in others:
        value = await hit(ids, route, one, found)
        add(f"{one.name} hits", {one.name: value})
        for extra in one.allowed[1:3]:
            add(f"{one.name}={extra}", {one.name: extra})
    for one in others:
        if (value := miss(one)) is not None:
            add(f"{one.name} misses", {one.name: value})
    for one in others:
        if (value := wrong(one)) is not None:
            add(f"bad {one.name}", {one.name: value})
    made.append(Request("German", base, headers=(("Accept-Language", "de"),)))
    unique = {(r.path, r.who, r.headers): r for r in reversed(made)}
    return [r for r in made if unique.get((r.path, r.who, r.headers)) is r][:limit]


def canon(value: Any) -> Any:
    """The same JSON with every list in one order."""
    if isinstance(value, dict):
        return {k: canon(v) for k, v in value.items()}
    if isinstance(value, list):
        return sorted((canon(v) for v in value), key=lambda v: json.dumps(v, sort_keys=True))
    return value
