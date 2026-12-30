"""Sort the read routes of the Python server, and write the repetitive part of porting one.

    python rust/port.py classes --out FILE            every GET route, sorted, as JSON
    python rust/port.py module rfi list_rfis get_rfi  the records, queries, declarations and cases
    python rust/port.py records fx RateResponse --out FILE   only the records, for hand work

`module` writes rust/modules/<name>/src/generated.rs and rust/compare/generated/<name>.py. The SQL and
the logic of a handler stay with the author: generated.rs refers to `super::<python function name>`.
What is not certain to be understood is refused with its reason, and nothing is written.
`records` is for a module whose handlers are written by hand: it takes the schemas by name, with the
table class after `=` (the schema name without `Response` when left out). It does not look at how a
handler builds them. It names the validators and serializers, which the author has to honour.

It imports the Python modules, so it runs in the environment of the backend. No database is needed.
"""

from __future__ import annotations

import argparse
import ast
import builtins
import dataclasses
import enum
import importlib
import inspect
import json
import os
import re
import subprocess
import sys
import textwrap
import types
import typing
import uuid
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
BACKEND = ROOT.parent / "backend"
SIMPLE, LOGIC, PYTHON = "simple", "logic", "python"


class Refused(Exception):
    """Something the generator does not understand. The text is the reason."""


# ── What the Python server mounts ────────────────────────────────────────────


@dataclass
class Read:
    """One GET route."""

    module: str
    path: str
    route: Any
    aliases: list[str] = field(default_factory=list)

    @property
    def name(self) -> str:
        return self.route.endpoint.__name__


def backend() -> None:
    """Make `app` importable. The address is never connected to."""
    sys.path.insert(0, str(BACKEND))
    os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://nobody@127.0.0.1:1/none")
    os.environ.setdefault("DATABASE_SYNC_URL", "postgresql+psycopg://nobody@127.0.0.1:1/none")


def module_mounts(only: str | None) -> Iterator[tuple[str, Any, str]]:
    """As `ModuleLoader._load_module` mounts them: the hyphenated prefix, then the old one."""
    for file in sorted((BACKEND / "app" / "modules").glob("*/router.py")):
        name = file.parent.name
        if only and name != only:
            continue
        router = getattr(importlib.import_module(f"app.modules.{name}.router"), "router", None)
        if router is None:
            continue
        hyphenated = name.replace("_", "-")
        yield name, router, f"/api/v1/{hyphenated}"
        if hyphenated != name:
            yield name, router, f"/api/v1/{name}"


def main_tree() -> ast.Module:
    return ast.parse((BACKEND / "app" / "main.py").read_text(encoding="utf-8"))


def main_mounts() -> Iterator[tuple[str, Any, str]]:
    """The routers `app/main.py` includes by hand."""
    tree = main_tree()
    names = {
        alias.asname or alias.name: (node.module, alias.name)
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("app.")
        for alias in node.names
    }
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "include_router" and node.args):
            continue
        name = getattr(node.args[0], "id", None)
        if name not in names:
            print(f"main.py:{node.lineno}: a router that is not imported by name is left out", file=sys.stderr)
            continue
        module, attribute = names[name]
        prefix = next((ast.literal_eval(word.value) for word in node.keywords if word.arg == "prefix"), "")
        parts = module.split(".")
        owner = parts[2] if parts[1] == "modules" else f"core.{parts[-1]}"
        yield owner, getattr(importlib.import_module(module), attribute), prefix


def reads(only: str | None = None) -> list[Read]:
    """Every GET route once, with the other addresses it answers on."""
    from fastapi.routing import APIRoute

    found: dict[tuple[int, str], Read] = {}
    mounts = [*module_mounts(only), *(() if only else main_mounts())]
    for module, router, prefix in mounts:
        for route in router.routes:
            if not isinstance(route, APIRoute) or "GET" not in route.methods:
                continue
            path = prefix + route.path_format
            key = (id(route.endpoint), route.path_format)
            if key in found:
                found[key].aliases.append(path)
            else:
                found[key] = Read(module, path, route)
    return list(found.values())


# ── What a handler reaches ───────────────────────────────────────────────────

#: Code that runs for every route, or that Rust has already.
SHARED_CODE = (
    "app.config",
    "app.dependencies",
    "app.database",
    "app.core.permissions",
    "app.core.i18n",
    "app.middleware",
)
SESSION_WRITES = {"add", "add_all", "delete", "commit", "flush", "merge", "begin_nested", "refresh"}
STATEMENT_WRITES = {"insert", "update", "delete", "pg_insert"}
REMOTE = {"httpx", "aiohttp", "requests", "urllib", "smtplib", "ftplib", "socket", "subprocess", "boto3"}
MODELS = {"anthropic", "openai", "litellm", "sentence_transformers", "qdrant_client", "torch", "lancedb"}
FILES = {"StreamingResponse", "FileResponse", "write_bytes", "write_text"}
LOADS = {"open", "read_bytes", "read_text"}


ON_SESSION = re.compile(r"(session|\bdb|_db)$")


@dataclass
class Reach:
    """What the code behind a route does, each with the function that does it."""

    python: dict[str, str] = field(default_factory=dict)
    unclear: dict[str, str] = field(default_factory=dict)
    functions: dict[Any, ast.AST] = field(default_factory=dict)
    #: What each function calls in the application, and in which function that call sits in a loop.
    calls: dict[Any, set[Any]] = field(default_factory=dict)
    looped: list[tuple[Any, str]] = field(default_factory=list)
    #: Whether the project of a record is checked somewhere on the way.
    checks_record: bool = False
    queries: set[Any] = field(default_factory=set)


_TREES: dict[str, dict[int, ast.AST]] = {}


def tree_of(function: Any) -> ast.AST | None:
    code = getattr(function, "__code__", None)
    if code is None:
        return None
    if code.co_filename not in _TREES:
        try:
            tree = ast.parse(Path(code.co_filename).read_text(encoding="utf-8"))
        except (OSError, SyntaxError, ValueError):
            return None
        _TREES[code.co_filename] = {
            min([node.lineno, *(d.lineno for d in node.decorator_list)]): node
            for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
        }
    return _TREES[code.co_filename].get(code.co_firstlineno)


def dotted(node: ast.AST) -> str:
    return ast.unparse(node) if isinstance(node, ast.Name | ast.Attribute) else ""


def returned(factory: Any) -> Any:
    """The class a dependency like `_get_service` hands out."""
    try:
        hint = typing.get_type_hints(factory).get("return")
    except Exception:  # noqa: BLE001 - a hint that only a type checker can read
        return None
    return hint if isinstance(hint, type) else None


def signature(function: Any) -> inspect.Signature:
    """From 3.14 on Python reads annotations late, where a method `list` hides the type in `list[int]`."""
    if sys.version_info < (3, 14):
        return inspect.signature(function)
    from annotationlib import Format

    return inspect.signature(function, annotation_format=Format.FORWARDREF)


class Scope:
    """The names inside one function, with the classes they stand for."""

    def __init__(self, function: Any, tree: ast.AST, owner: type | None) -> None:
        self.owner = owner
        self.names: dict[str, Any] = dict(getattr(function, "__globals__", {}))
        self.instances: dict[str, type] = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module and not node.level:
                self.local_import(node)
        for name, parameter in signature(function).parameters.items():
            self.names.pop(name, None)
            made = returned(getattr(parameter.default, "dependency", None)) or self.hinted(parameter.annotation)
            if made:
                self.instances[name] = made
        if owner:
            self.instances["self"] = owner
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.value, ast.Call):
                made = self.value(node.value.func)
                if isinstance(made, type) and made.__module__.startswith("app."):
                    self.instances[dotted(node.targets[0])] = made

    def local_import(self, node: ast.ImportFrom) -> None:
        if not node.module.startswith("app."):
            for alias in node.names:
                self.names.setdefault(alias.asname or alias.name, types.SimpleNamespace(__module__=node.module))
            return
        try:
            module = importlib.import_module(node.module)
        except ImportError:
            return
        for alias in node.names:
            value = getattr(module, alias.name, None)
            if value is None:
                try:
                    value = importlib.import_module(f"{node.module}.{alias.name}")
                except ImportError:
                    continue
            self.names[alias.asname or alias.name] = value

    def hinted(self, hint: Any) -> type | None:
        if isinstance(hint, str):
            hint = self.names.get(hint)
        return hint if isinstance(hint, type) and hint.__module__.startswith("app.") else None

    def value(self, node: ast.AST) -> Any:
        """What an expression stands for, as far as names and attributes tell."""
        if isinstance(node, ast.Name):
            return self.names.get(node.id, getattr(builtins, node.id, None))
        if isinstance(node, ast.Attribute):
            made = self.instance(node.value)
            if made:
                return inspect.getattr_static(made, node.attr, None) and getattr(made, node.attr, None)
            holder = self.value(node.value)
            return getattr(holder, node.attr, None) if isinstance(holder, types.ModuleType | type) else None
        return None

    def instance(self, node: ast.AST) -> type | None:
        if text := dotted(node):
            if text in self.instances:
                return self.instances[text]
            holder = self.instance(node.value) if isinstance(node, ast.Attribute) else None
            return attributes(holder).get(node.attr) if holder else None
        if isinstance(node, ast.Call):
            made = self.value(node.func)
            return made if isinstance(made, type) and made.__module__.startswith("app.") else None
        return None


_ATTRIBUTES: dict[type, dict[str, type]] = {}


def attributes(owner: type) -> dict[str, type]:
    """The attributes `__init__` fills with an object of the application: `self.repo = Repository(session)`."""
    if owner not in _ATTRIBUTES:
        _ATTRIBUTES[owner] = found = {}
        for base in reversed(owner.__mro__):
            init = vars(base).get("__init__")
            tree = tree_of(init) if init else None
            if tree is not None:
                scope = Scope(init, tree, None)
                found.update({name[5:]: made for name, made in scope.instances.items() if name.startswith("self.")})
    return _ATTRIBUTES[owner]


def owner_of(function: Any) -> type | None:
    parts = function.__qualname__.split(".")
    if len(parts) != 2:
        return None
    owner = getattr(sys.modules.get(function.__module__), parts[0], None)
    return owner if isinstance(owner, type) else None


def reach(function: Any) -> Reach:
    """Follow every call from a handler into the application and note what it does."""
    result = Reach()
    waiting = [(inspect.unwrap(function), owner_of(function))]
    while waiting:
        current, owner = waiting.pop()
        if current in result.functions:
            continue
        tree = tree_of(current)
        where = f"{current.__module__.removeprefix('app.')}.{current.__qualname__}"
        if tree is None:
            result.unclear[f"no source for {where}"] = where
            continue
        result.functions[current] = tree
        scope = Scope(current, tree, owner)
        awaited = {id(node.value) for node in ast.walk(tree) if isinstance(node, ast.Await)}
        repeated = in_loops(tree)
        result.calls[current] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import | ast.ImportFrom):
                note_imports(node, where, result)
            if isinstance(node, ast.Call):
                before = len(waiting)
                follow(node, scope, where, result, waiting, id(node) in awaited)
                reached = {target for target, _ in waiting[before:]}
                result.calls[current] |= reached
                if id(node) in awaited and ON_SESSION.search(dotted(getattr(node.func, "value", node))):
                    result.queries.add(current)
                    reached = {None}
                if id(node) in repeated:
                    result.looped += [(target, where) for target in reached]
    return result


def in_loops(tree: ast.AST) -> set[int]:
    """The nodes that run once per item of a loop or a comprehension."""
    found: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.For | ast.AsyncFor | ast.While):
            parts = node.body
        elif isinstance(node, ast.ListComp | ast.SetComp | ast.GeneratorExp):
            parts = [node.elt, *(test for one in node.generators for test in one.ifs)]
        elif isinstance(node, ast.DictComp):
            parts = [node.key, node.value]
        else:
            continue
        found |= {id(inner) for part in parts for inner in ast.walk(part)}
    return found


def note_imports(node: ast.Import | ast.ImportFrom, where: str, result: Reach) -> None:
    names = [node.module or ""] if isinstance(node, ast.ImportFrom) else [alias.name for alias in node.names]
    for name in names:
        if name != "urllib.parse":
            note_package(name.split(".")[0], where, result)


def note_package(package: str, where: str, result: Reach) -> None:
    if package in MODELS:
        result.python.setdefault("calls a model or a vector index", where)
    elif package in REMOTE:
        result.python.setdefault("leaves the server", where)


def follow(node: ast.Call, scope: Scope, where: str, result: Reach, waiting: list[Any], awaited: bool) -> None:
    func = node.func
    last = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
    holder = dotted(func.value) if isinstance(func, ast.Attribute) else ""
    if isinstance(func, ast.Attribute) and last in SESSION_WRITES and ON_SESSION.search(holder):
        if last not in ("refresh", "begin_nested"):
            result.python.setdefault("writes", where)
        return
    if isinstance(func, ast.Name) and last in STATEMENT_WRITES:
        target = scope.value(func)
        if getattr(target, "__module__", "").startswith("sqlalchemy"):
            result.python.setdefault("writes", where)
            return
    if last in FILES:
        result.python.setdefault("produces files", where)
        return
    if last in LOADS:
        result.unclear.setdefault(f"reads a file in {where}", where)
        return
    if last in ("publish", "publish_detached", "emit") and "bus" in holder:
        result.python.setdefault("publishes an event", where)
        return
    if root := holder.split(".")[0]:
        target = scope.names.get(root)
        if isinstance(target, types.ModuleType):
            if target.__name__ != "urllib" or "request" in holder:
                note_package(target.__name__.split(".")[0], where, result)
    target = scope.value(func)
    if getattr(target, "__name__", "") == "verify_project_access":
        about = [dotted(argument) for argument in (*node.args, *(word.value for word in node.keywords))]
        result.checks_record |= any(one.endswith("project_id") for one in about)
    if isinstance(target, type):
        if target.__name__.endswith("Response") and target.__module__.startswith(("starlette", "fastapi")):
            result.python.setdefault("answers with something else than JSON", where)
        return
    target = inspect.unwrap(target) if callable(target) else target
    target = getattr(target, "__func__", target)
    module = getattr(target, "__module__", None) or ""
    if isinstance(target, types.FunctionType) and module.startswith("app."):
        if module.startswith("app.modules.ai.") and re.search(r"call_|complete|generate", target.__name__):
            result.python.setdefault("calls a model or a vector index", where)
        elif not module.startswith(SHARED_CODE):
            waiting.append((target, owner_of(target)))
    elif awaited and target is None and not known_await(func, last, holder):
        result.unclear.setdefault(f"cannot follow `await {ast.unparse(func)[:60]}` in {where}", where)


def known_await(func: ast.AST, last: str, holder: str) -> bool:
    """Reads on the session itself."""
    return bool(ON_SESSION.search(holder)) or last in ("all", "scalars", "scalar_one_or_none")


# ── Warning signs ────────────────────────────────────────────────────────────


def signs(read: Read, reached: Reach) -> list[str]:
    """Cheap hints at what to look at by hand. A hint is no finding."""
    found = []
    if "writes" in reached.python:
        found.append(f"a write on a read: {reached.python['writes']}")
    names = {parameter.alias for parameter in read.route.dependant.query_params}
    limited = any(
        isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "limit"
        for tree in reached.functions.values()
        for node in ast.walk(tree)
    )
    listed = "list[" in str(read.route.response_model) or "List" in str(read.route.response_model)
    if listed and not limited and not names & {"limit", "page_size", "per_page"}:
        found.append("no page limit")
    querying = set(reached.queries)
    while more := {one for one, to in reached.calls.items() if to & querying} - querying:
        querying |= more
    found += sorted(
        {f"a query in a loop: {where}" for target, where in reached.looped if not target or target in querying}
    )
    for function, tree in reached.functions.items():
        where = f"{function.__module__.removeprefix('app.')}.{function.__qualname__}"
        found += [f"{sign}: {where}" for sign in query_signs(Scope(function, tree, owner_of(function)), tree)]
    return list(dict.fromkeys(found))


def query_signs(scope: Scope, tree: ast.AST) -> Iterator[str]:
    from sqlalchemy import inspect as mapped

    from app.database import Base

    def column(node: ast.AST) -> tuple[type, Any] | None:
        model = scope.names.get(getattr(getattr(node, "value", None), "id", ""))
        if not (isinstance(node, ast.Attribute) and isinstance(model, type) and issubclass(model, Base)):
            return None
        own = getattr(model, "__mapper__", None) and mapped(model).column_attrs.get(node.attr)
        return (model, own.columns[0]) if own and hasattr(own.columns[0], "table") else None

    filtered: dict[type, dict[str, bool]] = {}
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
            continue
        if node.func.attr == "order_by" and node.args and "group_by" not in ast.unparse(node):
            last = node.args[-1]
            while isinstance(last, ast.Call) and isinstance(last.func, ast.Attribute):
                last = last.func.value
            known = column(last)
            if known and not (known[1].primary_key or known[1].unique):
                yield f"sorts by {known[0].__tablename__}.{known[1].name} last, which is not unique"
        if node.func.attr in ("where", "filter"):
            for part in node.args:
                for inner in ast.walk(part):
                    if known := column(inner):
                        filtered.setdefault(known[0], {})[known[1].name] = leads_an_index(known[1])
    for model, columns in filtered.items():
        if columns and not any(columns.values()):
            yield f"filters {model.__tablename__} by {', '.join(sorted(columns))} without an index"


def leads_an_index(column: Any) -> bool:
    from sqlalchemy import UniqueConstraint

    table = column.table
    groups = [index.columns for index in table.indexes]
    groups += [rule.columns for rule in table.constraints if isinstance(rule, UniqueConstraint)]
    first = {next(iter(group)).name for group in groups if len(group)}
    return bool(column.primary_key or column.index or column.unique or column.name in first)


# ── Who may call it ──────────────────────────────────────────────────────────


def dependencies(dependant: Any) -> Iterator[Any]:
    for one in dependant.dependencies:
        yield one
        yield from dependencies(one)


def only_builds(function: Any) -> bool:
    """A factory that does nothing but `return Service(session)`."""
    tree = tree_of(function)
    if tree is None:
        return False
    body = [node for node in tree.body if not (isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant))]
    body = [node for node in body if not isinstance(node, ast.ImportFrom | ast.Import)]
    return len(body) == 1 and isinstance(body[0], ast.Return) and isinstance(body[0].value, ast.Call)


def access(read: Read, reached: Reach, answered: Answer | None) -> tuple[str, str | None]:
    """The `Access` of a route in Rust, and the rule of its project check."""
    from fastapi.security.base import SecurityBase

    from app import dependencies as known

    signed_in, permissions = False, []
    for one in dependencies(read.route.dependant):
        call = one.call
        if isinstance(call, SecurityBase):
            continue
        if call in (known.get_current_user_payload, known.get_current_user_id):
            signed_in = True
        elif isinstance(call, known.RequirePermission):
            permissions.append(call.permission)
        elif call in (known.get_session, known.get_settings) or (inspect.isfunction(call) and only_builds(call)):
            continue
        else:
            name = getattr(call, "__name__", type(call).__name__)
            raise Refused(f"the dependency {name} is not known")
    if not signed_in:
        raise Refused("answers without a sign-in")
    if len(set(permissions)) > 1:
        raise Refused(f"needs several permissions: {', '.join(sorted(set(permissions)))}")
    key = f'Some("{permissions[0]}")' if permissions else "None"
    path = [one.name for one in read.route.dependant.path_params]
    queries = {one.alias: one for one in read.route.dependant.query_params}
    checks = project_checks(read.route.endpoint)
    if "project_id" in path or ("project_id" in queries and not path):
        optional = "project_id" in queries and not queries["project_id"].field_info.is_required()
        if optional:
            raise Refused("the project in the query is optional")
        rule = next((rule for argument, rule in checks if argument == "project_id"), None)
        if rule is None:
            raise Refused("no check of the project was recognised")
        return f"Access::Project {{ permission: {key}, rule: Rule::{rule} }}", rule
    if "project_id" in queries:
        raise Refused("a project in the query beside another id in the path")
    if any("project" in name for name in queries):
        raise Refused("a project in the query under another name")
    if path:
        if reached.checks_record:
            reason = "the handler checks the project of the record"
        elif answered and not of_a_project(answered.record.model.__table__):
            reason = "the record belongs to no project"
        else:
            raise Refused("an id in the path without a recognised check of its project")
        return f'Access::NoProject {{ permission: {key}, reason: "{reason}" }}', "record"
    return (f"Access::Permission({key[5:-1]})" if permissions else "Access::SignedIn"), None


def referred(key: Any) -> str:
    """The table of a foreign key, by name: its module may not be loaded."""
    return key.target_fullname.rsplit(".", 1)[0]


def of_a_project(table: Any) -> bool:
    """Whether a table, or one it refers to, names a project."""
    seen, waiting = set(), [table]
    while waiting:
        current = waiting.pop()
        if current.name in seen or current.name == "oe_users_user":
            continue
        seen.add(current.name)
        if any("project" in column.name for column in current.columns) or "project" in current.name:
            return True
        for name in map(referred, current.foreign_keys):
            if name != "oe_users_user" and name not in current.metadata.tables:
                return True
            waiting.append(current.metadata.tables.get(name, current))
    return False


def project_checks(endpoint: Any) -> list[tuple[str, str]]:
    """The unconditional project checks of a handler: what is checked, and by which rule."""
    from app import dependencies as known

    tree = tree_of(endpoint)
    if tree is None:
        raise Refused("the source of the handler was not found")
    scope = Scope(endpoint, tree, None)
    found = []
    for statement in tree.body:
        value = getattr(statement, "value", None)
        if not (isinstance(value, ast.Await) and isinstance(value.value, ast.Call)):
            continue
        target = scope.value(value.value.func)
        arguments = [dotted(argument) for argument in value.value.args]
        arguments += [dotted(word.value) for word in value.value.keywords]
        about = next((a for a in arguments if a == "project_id" or a.endswith(".project_id")), None)
        if about and target is known.verify_project_access:
            found.append((about, "Shared"))
        elif about and getattr(target, "__module__", "") == "app.modules.projects.router":
            rule = {"_verify_project_access": "Own", "_verify_project_owner": "Owner"}.get(target.__name__)
            found += [(about, rule)] if rule else []
        elif about and inspect.isfunction(target) and only_checks(target):
            found.append((about, "Shared"))
    return found


def only_checks(function: Any) -> bool:
    """A local name for the shared check: one statement, `await verify_project_access(...)`."""
    from app import dependencies as known

    tree = tree_of(function)
    if tree is None:
        return False
    body = [node for node in tree.body if not (isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant))]
    body = [node for node in body if not isinstance(node, ast.ImportFrom)]
    call = getattr(getattr(body[0], "value", None), "value", None) if len(body) == 1 else None
    if not isinstance(call, ast.Call) or not call.args or dotted(call.args[0]) != "project_id":
        return False
    return Scope(function, tree, None).value(call.func) is known.verify_project_access


# ── The query ────────────────────────────────────────────────────────────────


@dataclass
class Asked:
    """One query parameter."""

    name: str
    kind: str
    reader: str
    rust: str
    default: Any = None
    required: bool = False
    optional: bool = True
    least: int | None = None
    most: int | None = None
    allowed: list[str] = field(default_factory=list)


def without_none(hint: Any) -> tuple[Any, bool]:
    """The type beside `None`, and whether `None` was there."""
    if typing.get_origin(hint) is typing.Annotated:
        hint = typing.get_args(hint)[0]
    if typing.get_origin(hint) in (typing.Union, types.UnionType):
        rest = [one for one in typing.get_args(hint) if one is not type(None)]
        if len(rest) != 1:
            raise Refused(f"a value of several types: {hint}")
        return rest[0], len(rest) != len(typing.get_args(hint))
    return hint, False


def few(hint: Any) -> list[str] | None:
    """The texts of a `Literal` or an enumeration of texts."""
    if typing.get_origin(hint) is typing.Literal and all(isinstance(one, str) for one in typing.get_args(hint)):
        return list(typing.get_args(hint))
    if isinstance(hint, type) and issubclass(hint, str) and issubclass(hint, enum.Enum):
        return [one.value for one in hint]
    return None


def limits(name: str, metadata: list[Any]) -> tuple[dict[str, int], list[str] | None]:
    """The bounds of a parameter, and the choice its pattern spells out."""
    bounds: dict[str, int] = {}
    allowed = None
    for rule in metadata:
        stated = {key: getattr(rule, key) for key in ("ge", "le", "min_length", "max_length") if hasattr(rule, key)}
        pattern = getattr(rule, "pattern", None)
        if pattern:
            choice = re.fullmatch(r"\^\(?(?:\?:)?([\w-]+(?:\|[\w-]+)*)\)?\$", pattern)
            if not choice or ("|" in choice[1]) != ("(" in pattern):
                raise Refused(f"the pattern of the parameter {name}")
            allowed = choice[1].split("|")
        elif stated and all(isinstance(value, int) for value in stated.values()):
            bounds |= stated
        else:
            raise Refused(f"a rule on the parameter {name}: {rule!r}")
    return bounds, allowed


def asked(parameter: Any) -> Asked:
    name, info = parameter.alias, parameter.field_info
    if not re.fullmatch(r"[a-z][a-z0-9_]*", name):
        raise Refused(f"the parameter name {name}")
    hint, optional = without_none(info.annotation)
    bounds, allowed = limits(name, info.metadata)
    required = info.is_required()
    default = None if required else info.get_default(call_default_factory=True)
    if isinstance(default, enum.Enum):
        default = default.value
    one = Asked(name, "", "", "", default, required, optional and not required)
    allowed = allowed or few(hint)
    quoted = json.dumps(name)
    if allowed:
        one.kind, one.rust, one.allowed = "one_of", "&'a str", allowed
        one.reader = f"ask::one_of(ctx, {quoted}, &[{', '.join(map(json.dumps, allowed))}])?"
    elif hint is str:
        one.kind, one.rust = "text", "&'a str"
        one.least, one.most = bounds.get("min_length", 0), bounds.get("max_length")
        longest = "usize::MAX" if one.most is None else one.most
        one.reader = f"ask::text(ctx, {quoted}, {one.least}, {longest})?"
    elif hint is int:
        one.kind, one.rust, one.least, one.most = "whole", "i64", bounds.get("ge"), bounds.get("le")
        most = "i64::MAX" if one.most is None else one.most
        one.reader = f"ask::whole(ctx, {quoted}, {one.least or 0}, {most})?"
    elif hint is bool:
        one.kind, one.rust, one.reader = "flag", "bool", f"ask::flag(ctx, {quoted})?"
    elif hint is uuid.UUID:
        one.kind, one.rust, one.reader = "id", "&'a str", f"ask::id(ctx, {quoted})?"
    elif hint is date:
        one.kind, one.rust, one.reader = "day", "Date", f"ask::day(ctx, {quoted})?"
    else:
        shown = getattr(hint, "__name__", None) if isinstance(hint, type) else str(hint)
        raise Refused(f"the parameter {name} of type {shown}")
    if required:
        one.reader = f"ask::required({one.reader})?"
    elif default is not None:
        one.optional = False
        literal = json.dumps(default) if isinstance(default, str | bool | int) else None
        if literal is None:
            raise Refused(f"the default of the parameter {name}")
        one.reader += f".unwrap_or({literal})"
    else:
        one.optional = True
    return one


def query(read: Read) -> list[Asked]:
    dependant = read.route.dependant
    every = [dependant, *dependencies(dependant)]
    if any(one.header_params or one.cookie_params or one.body_params for one in every):
        raise Refused("reads a header, a cookie or a body")
    if any(one.query_params for one in every[1:]):
        raise Refused("a dependency reads the query")
    return [asked(parameter) for parameter in dependant.query_params if parameter.alias != "project_id"]


# ── The records ──────────────────────────────────────────────────────────────


@dataclass
class Record:
    schema: type
    model: type
    #: Field name, key in the answer, column expression, Rust type.
    fields: list[tuple[str, str, str, str]]


@dataclass
class Answer:
    record: Record
    #: "one", "list" or "page".
    shape: str
    page: type | None = None
    #: The fields of the page with their Rust types.
    around: list[tuple[str, str]] = field(default_factory=list)


def plain_schema(schema: type) -> None:
    """Refuse a schema that does more than copy its fields."""
    kinds = schema.__pydantic_decorators__
    decorated = sorted(name for kind in dataclasses.fields(kinds) for name in getattr(kinds, kind.name))
    if decorated:
        raise Refused(f"{schema.__name__} computes or checks in {', '.join(decorated)}")
    for base in schema.__mro__:
        if base.__module__.startswith("app.") and (
            own := {"model_validate", "model_dump", "model_post_init", "__init__", "__get_pydantic_core_schema__"}
            & set(vars(base)) - ({"model_post_init"} if vars(base).get("model_post_init") is None else set())
        ):
            raise Refused(f"{base.__name__} has its own {', '.join(sorted(own))}")
    unknown = set(schema.model_config) - {
        "from_attributes",
        "populate_by_name",
        "validate_by_name",
        "validate_by_alias",
        "title",
        "json_schema_extra",
        "protected_namespaces",
    }
    if unknown:
        raise Refused(f"{schema.__name__} is configured with {', '.join(sorted(unknown))}")


def rust_word(name: str) -> str:
    words = "as break const crate else enum extern fn for if impl in let loop match mod move mut pub ref return self "
    words += "static struct super trait true type unsafe use where while async await dyn abstract box final macro try"
    return f"r#{name}" if name in words.split() else name


def column_of(model: type, source: str, name: str) -> Any:
    from sqlalchemy import inspect as mapped

    properties = mapped(model).column_attrs
    if source not in properties:
        raise Refused(f"{name} is no column of {model.__name__}")
    columns = properties[source].columns
    if len(columns) != 1 or columns[0].table is not model.__table__:
        raise Refused(f"{model.__name__}.{source} is no plain column")
    return columns[0]


def stored(hint: Any) -> str | None:
    """The Rust shape of a JSON column."""
    origin, inside = typing.get_origin(hint), typing.get_args(hint)
    if hint is Any:
        return "Value"
    if hint is dict or (origin is dict and inside in ((str, Any), (Any, Any))):
        return "Record"
    if hint is str:
        return "String"
    if hint is list:
        return "Vec<Value>"
    if origin is list and (one := stored(inside[0])):
        return f"Vec<{one}>"
    return None


def column_type(column: Any, hint: Any, name: str) -> tuple[str, str]:
    """The SQL that reads a column for a field of this type, and the type that holds it."""
    from sqlalchemy import types as sql

    from app.core.db_types import AwareDateTime, MoneyType, SafeDate
    from app.database import GUID

    kind, at = column.type, f"t.{column.name}"
    quoted = f't."{column.name}"' if column.name in ("order", "user", "end", "default", "desc", "group") else at
    if isinstance(kind, sql.JSON) and (shape := stored(hint)):
        return f"{quoted}::text", f"Stored<{shape}>"
    if type(kind) is GUID and hint is uuid.UUID:
        return quoted, "Id"
    if type(kind) in (sql.String, sql.Text, sql.Unicode, sql.UnicodeText) and hint is str:
        return quoted, "String"
    if isinstance(kind, sql.Boolean) and hint is bool:
        return quoted, "bool"
    if isinstance(kind, sql.Integer) and hint is int:
        wide = isinstance(kind, sql.BigInteger)
        return quoted, "i64" if wide else "i16" if isinstance(kind, sql.SmallInteger) else "i32"
    if hint is datetime and (type(kind) is AwareDateTime or (isinstance(kind, sql.DateTime) and kind.timezone)):
        return f"moment!({json.dumps(quoted)})", "String"
    if hint is date and (type(kind) is SafeDate or type(kind) is sql.Date):
        return f"to_char({quoted}, 'YYYY-MM-DD')", "String"
    if hint is Decimal and (type(kind) is MoneyType or (type(kind) is sql.Numeric and kind.asdecimal)):
        return quoted, "Money"
    if hint is float and isinstance(kind, sql.Float) and not kind.asdecimal:
        return quoted, "Fraction"
    shown = getattr(hint, "__name__", str(hint)) if isinstance(hint, type) else str(hint)
    raise Refused(f"{name}: a {type(kind).__name__} column answered as {shown}")


def record(schema: type, reached: Reach, wanted: str | None = None) -> Record:
    plain_schema(schema)
    if not schema.model_config.get("from_attributes"):
        raise Refused(f"{schema.__name__} does not read database rows")
    by_hand(schema, reached)
    sources = {}
    for name, info in schema.model_fields.items():
        source = info.validation_alias or info.alias or name
        if not isinstance(source, str):
            raise Refused(f"{schema.__name__}.{name} has several sources")
        sources[name] = source
    model = model_for(schema, set(sources.values()), reached, wanted)
    fields = []
    for name, info in schema.model_fields.items():
        if info.metadata or info.exclude:
            raise Refused(f"{schema.__name__}.{name} has a rule of its own")
        hint, optional = without_none(info.annotation)
        column = column_of(model, sources[name], f"{schema.__name__}.{name}")
        sql, rust = column_type(column, hint, f"{schema.__name__}.{name}")
        if optional:
            inner = rust.removeprefix("Stored<").removesuffix(">") if rust.startswith("Stored<") else None
            rust = f"Option<Stored<Option<{inner}>>>" if inner else f"Option<{rust}>"
        fields.append((name, info.serialization_alias or info.alias or name, sql, rust))
    return Record(schema, model, fields)


def by_hand(schema: type, reached: Reach) -> None:
    """Refuse an answer the code builds or changes field by field."""
    names = set(schema.model_fields)
    for function, tree in reached.functions.items():
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                called = dotted(node.func)
                if called.split(".")[-1] == schema.__name__ and (node.args or node.keywords):
                    raise Refused(f"{schema.__name__} is built by hand in {function.__name__}")
                if called.endswith(".model_copy") or called == "setattr":
                    raise Refused(f"{function.__name__} changes records with {called.split('.')[-1]}")
            targets = node.targets if isinstance(node, ast.Assign) else [getattr(node, "target", None)]
            for target in targets:
                if isinstance(target, ast.Attribute) and target.attr in names and dotted(target.value) != "self":
                    raise Refused(f"{function.__name__} sets {ast.unparse(target)}")


def model_for(schema: type, sources: set[str], reached: Reach, wanted: str | None) -> type:
    """The one table class, among those the code names, that holds every field."""
    from sqlalchemy import inspect as mapped

    from app.database import Base

    named: set[type] = set()
    for function, tree in reached.functions.items():
        scope = Scope(function, tree, None)
        names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
        for value in map(scope.names.get, names):
            if isinstance(value, type) and issubclass(value, Base) and value is not Base:
                named.add(value)
        owner = owner_of(function)
        own = getattr(owner, "model", None)
        if isinstance(own, type) and issubclass(own, Base):
            named.add(own)
    fitting = [model for model in named if sources <= set(mapped(model).attrs.keys())]
    if wanted:
        fitting = [model for model in fitting if model.__name__ == wanted]
    if len(fitting) != 1:
        found = ", ".join(sorted(model.__name__ for model in fitting)) or "none"
        raise Refused(f"no single table for {schema.__name__}: {found}")
    return fitting[0]


def answer(read: Read, reached: Reach, wanted: str | None = None) -> Answer:
    from pydantic import BaseModel

    route = read.route
    if route.response_model is None:
        raise Refused("no response schema")
    unusual = [
        name
        for name in ("exclude_none", "exclude_unset", "exclude_defaults", "include", "exclude")
        if getattr(route, f"response_model_{name}")
    ]
    if unusual or not route.response_model_by_alias:
        raise Refused(f"the response is filtered: {', '.join(unusual) or 'by_alias'}")
    if route.status_code not in (None, 200):
        raise Refused(f"answers with status {route.status_code}")
    schema, optional = without_none(route.response_model)
    if optional:
        raise Refused("may answer null")
    if typing.get_origin(schema) is list:
        schema = typing.get_args(schema)[0]
        if isinstance(schema, type) and issubclass(schema, BaseModel):
            return Answer(record(schema, reached, wanted), "list")
    if not (isinstance(schema, type) and issubclass(schema, BaseModel)):
        raise Refused(f"the response is no schema: {schema}")
    lists = [
        name
        for name, info in schema.model_fields.items()
        if typing.get_origin(info.annotation) is list
        and isinstance(typing.get_args(info.annotation)[0], type)
        and issubclass(typing.get_args(info.annotation)[0], BaseModel)
    ]
    scalars = {int: "i64", bool: "bool", str: "String"}
    if len(lists) == 1 and all(
        name in lists or without_none(info.annotation)[0] in scalars for name, info in schema.model_fields.items()
    ):
        plain_schema(schema)
        inner = typing.get_args(schema.model_fields[lists[0]].annotation)[0]
        around = []
        for name, info in schema.model_fields.items():
            if info.alias or info.serialization_alias or info.metadata:
                raise Refused(f"{schema.__name__}.{name} has a rule of its own")
            hint, may_miss = without_none(info.annotation)
            rust = f"Vec<{inner.__name__}>" if name in lists else scalars[hint]
            around.append((name, f"Option<{rust}>" if may_miss else rust))
        return Answer(record(inner, reached, wanted), "page", schema, around)
    return Answer(record(schema, reached, wanted), "one")


# ── Sorting ──────────────────────────────────────────────────────────────────


def tried(step: Callable[[], Any], reasons: list[str]) -> Any:
    try:
        return step()
    except Refused as reason:
        reasons.append(str(reason))
        return None


def asks_who(read: Read, reached: Reach) -> None:
    """Refuse a handler that uses the user for more than the check of the project."""
    from app import dependencies as known

    who = (known.get_current_user_payload, known.get_current_user_id)
    names = {one.name for one in read.route.dependant.dependencies if one.call in who}
    checks = {"verify_project_access", "_verify_project_access", "_verify_project_owner"}
    for function, tree in reached.functions.items():
        if function is not inspect.unwrap(read.route.endpoint):
            continue
        calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)]
        scope = Scope(function, tree, None)
        passed = {
            id(inner)
            for call in calls
            if dotted(call.func) in checks or (inspect.isfunction(at := scope.value(call.func)) and only_checks(at))
            for inner in ast.walk(call)
        }
        used = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name) and id(node) not in passed} & names
        if used:
            raise Refused(f"the answer may depend on who asks ({', '.join(sorted(used))})")


def sort_route(read: Read) -> dict[str, Any]:
    reached = reach(read.route.endpoint)
    reasons = [f"{what} ({where})" for what, where in reached.python.items()]
    kind = PYTHON if reasons else LOGIC
    if not reasons:
        reasons += reached.unclear
        answered = tried(lambda: answer(read, reached), reasons)
        tried(lambda: query(read), reasons)
        tried(lambda: access(read, reached, answered), reasons)
        tried(lambda: asks_who(read, reached), reasons)
        kind = LOGIC if reasons else SIMPLE
    row = {"module": read.module, "name": read.name, "path": read.path, "class": kind, "reasons": reasons}
    row["signs"] = signs(read, reached)
    return row | ({"aliases": read.aliases} if read.aliases else {})


def ported(refs: list[str]) -> set[str]:
    """The paths that Rust answers in this tree and in other branches."""
    texts = [file.read_text(encoding="utf-8") for file in (ROOT / "modules").glob("*/src/**/*.rs")]
    for ref in refs:
        command = ["git", "grep", "-h", "-A6", "-F", ".get(", ref, "--", ":/rust/modules"]
        texts.append(subprocess.run(command, cwd=ROOT, capture_output=True, text=True, encoding="utf-8").stdout)
    return {path for text in texts for path in re.findall(r'"(/[a-z][^"\s]*/[^"\s]*)"', text)}


def classes(out: Path | None, refs: list[str], only: str | None) -> None:
    done = ported(refs)
    rows = []
    for read in reads(only):
        if rows and rows[-1]["module"] != read.module:
            print(f"{len(rows)} routes, now {read.module}", file=sys.stderr, flush=True)
        row = sort_route(read)
        row["ported"] = read.path in done
        rows.append(row)
    if not only:
        rows += [row | {"ported": row["path"] in done} for row in inline_routes()]
    rows.sort(key=lambda row: (row["module"], row["path"], row["name"]))
    modules: dict[str, Counter[str]] = {}
    for row in rows:
        modules.setdefault(row["module"], Counter()).update([row["class"], *(["ported"] if row["ported"] else [])])
    keys = (SIMPLE, LOGIC, PYTHON, "ported")
    commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    # The first word group is what a kind of reason has in common: names are taken out.
    kinds = Counter(re.sub(r"[`(].*|\b\w*[A-Z_.]\w*\b", "…", reason)[:70] for row in rows for reason in row["reasons"])
    report = {
        "commit": commit,
        "ported_in": ["this tree", *refs],
        "routes": len(rows),
        "totals": {key: sum(count[key] for count in modules.values()) for key in keys},
        "modules": {name: {key: count[key] for key in keys} for name, count in sorted(modules.items())},
        "reasons": dict(kinds.most_common(60)),
        "signs": dict(Counter(sign for row in rows for sign in {short(sign) for sign in row["signs"]}).most_common()),
        "list": rows,
    }
    if out:
        out.write_text(json.dumps(report, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps({key: report[key] for key in ("routes", "totals")}))


def short(sign: str) -> str:
    """The kind of a warning sign."""
    return (
        "sorts by a last key that is not unique"
        if sign.startswith("sorts")
        else ("filters without an index" if sign.startswith("filters") else sign.split(":")[0])
    )


def inline_routes() -> list[dict[str, Any]]:
    """Routes declared with `@app.get` inside `create_app`: they close over local names."""
    rows = []
    for node in ast.walk(main_tree()):
        for decorator in getattr(node, "decorator_list", []):
            if isinstance(decorator, ast.Call) and dotted(decorator.func) == "app.get" and decorator.args:
                path = getattr(decorator.args[0], "value", None) or ast.unparse(decorator.args[0])
                reason = "declared inside create_app"
                rows.append(
                    {
                        "module": "core.main",
                        "name": node.name,
                        "path": path,
                        "class": LOGIC,
                        "reasons": [reason],
                        "signs": [],
                    }
                )
    return rows


# ── Writing ──────────────────────────────────────────────────────────────────


def camel(name: str) -> str:
    return "".join(part.capitalize() for part in name.strip("_").split("_"))


def snake(name: str) -> str:
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name).lower()


def rust_record(one: Record) -> str:
    name = one.schema.__name__
    lines = ["#[derive(Debug, Serialize, sqlx::FromRow)]", f"pub struct {name} {{"]
    for field_name, key, _, rust in one.fields:
        if key != field_name:
            lines.append(f"    #[serde(rename = {json.dumps(key)})]")
        lines.append(f"    pub {rust_word(field_name)}: {rust},")
    lines += ["}", "", f"/// The columns of [`{name}`], from `{one.model.__tablename__} t`."]
    lines += [f"macro_rules! {snake(name)} {{", "    () => {", "        concat!("]
    for at, (field_name, _, sql, _) in enumerate(one.fields):
        comma = "" if at + 1 == len(one.fields) else ","
        alias = (
            f' AS \\"{field_name}\\"{comma} ' if rust_word(field_name) != field_name else f" AS {field_name}{comma} "
        )
        if sql.startswith("moment!"):
            lines.append(f'            oe_core::{sql}, "{alias}",')
        elif sql == f"t.{field_name}":
            lines.append(f'            "{sql}{comma} ",')
        else:
            escaped = sql.replace('"', '\\"')
            lines.append(f'            "{escaped}{alias}",')
    return "\n".join([*lines, "        )", "    };", "}", f"pub(crate) use {snake(name)};", ""])


def records(module: str, pairs: list[str], computed: list[str], out: Path | None) -> None:
    """Write the records of the named schemas, without reading any handler.

    `computed` holds `Schema.field=SQL:Type` for what is no plain column.
    """
    package = module if module.startswith("app.") else f"app.modules.{module}"
    schemas = importlib.import_module(f"{package}.schemas")
    models = importlib.import_module(f"{package}.models")
    by_field = {}
    for one in computed:
        target, _, how = one.partition("=")
        sql, _, rust = how.rpartition(":")
        by_field[target] = (sql, rust)
    blocks = []
    for pair in pairs:
        schema_name, _, model_name = pair.partition("=")
        schema = getattr(schemas, schema_name)
        model = getattr(models, model_name or schema_name.removesuffix("Response"))
        kinds = schema.__pydantic_decorators__
        for kind in dataclasses.fields(kinds):
            if names := getattr(kinds, kind.name):
                listed = ", ".join(sorted(names))
                print(f"{schema_name}: by hand: {kind.name}: {listed}", file=sys.stderr)
        fields = []
        for name, info in schema.model_fields.items():
            label = f"{schema_name}.{name}"
            key = info.serialization_alias or info.alias or name
            if label in by_field:
                sql, rust = by_field[label]
                fields.append((name, key, sql.removesuffix(f" AS {name}"), rust))
                continue
            hint, optional = without_none(info.annotation)
            if hasattr(hint, "__metadata__"):
                hint = hint.__origin__
            source = info.validation_alias or info.alias or name
            column = column_of(model, source, label)
            sql, rust = column_type(column, hint, label)
            if optional or column.nullable:
                json_shape = rust.startswith("Stored<")
                inner = rust.removeprefix("Stored<").removesuffix(">")
                rust = f"Option<Stored<Option<{inner}>>>" if json_shape else f"Option<{rust}>"
            if optional != column.nullable:
                print(f"{label}: schema and column differ on null", file=sys.stderr)
            fields.append((name, key, sql, rust))
        blocks.append(rust_record(Record(schema, model, fields)))
    body = "\n".join(blocks)
    kinds_used = ("Fraction", "Id", "Record", "Stored")
    stored_types = [name for name in kinds_used if re.search(rf"\b{name}\b", body)]
    uses = ["Money"] if re.search(r"\bMoney\b", body) else []
    if stored_types:
        uses.append(f"stored::{{{', '.join(stored_types)}}}")
    head = ["//! The answers of Python's schemas and the columns they come from.", ""]
    head += [f"use oe_core::{{{', '.join(uses)}}};"] if uses else []
    head.append("use serde::Serialize;")
    head += ["use serde_json::Value;"] if re.search(r"\bValue\b", body) else []
    text = "\n".join(head) + "\n\n" + body
    if out:
        out.write_text(text, encoding="utf-8", newline="\n")
        subprocess.run(["rustfmt", "--edition", "2024", str(out)], check=False)
    else:
        print(text)


def rust_page(one: Answer) -> str:
    name = re.sub(r"\W+", "", one.page.__name__)  # a generic page is named `Page[X]`
    lines = ["#[derive(Debug, Serialize)]", f"pub struct {name} {{"]
    lines += [f"    pub {rust_word(name)}: {rust}," for name, rust in one.around]
    return "\n".join([*lines, "}", ""])


def rust_query(read: Read, parameters: list[Asked]) -> str:
    name = camel(read.name)
    borrowed = "<'a>" if any("'a" in one.rust for one in parameters) else ""
    lines = [f"/// The query of [`super::{read.name}`].", "#[derive(Debug)]", f"pub struct {name}{borrowed} {{"]
    lines += [
        f"    pub {rust_word(one.name)}: {f'Option<{one.rust}>' if one.optional else one.rust}," for one in parameters
    ]
    lines += ["}", "", f"impl{borrowed} {name}{borrowed} {{"]
    lines.append(f"    pub fn read(ctx: &{chr(39) + 'a ' if borrowed else ''}Ctx) -> Result<Self, Stop> {{")
    lines.append("        Ok(Self {")
    lines += [f"            {rust_word(one.name)}: {one.reader}," for one in parameters]
    return "\n".join([*lines, "        })", "    }", "}", ""])


@dataclass
class Plan:
    read: Read
    access: str
    rule: str | None
    query: list[Asked]
    answer: Answer


def plan(read: Read, wanted: str | None) -> Plan:
    reached = reach(read.route.endpoint)
    reasons = [f"{what} ({where})" for what, where in reached.python.items()] + list(reached.unclear)
    answered = tried(lambda: answer(read, reached, wanted), reasons)
    parameters = tried(lambda: query(read), reasons)
    allowed = tried(lambda: access(read, reached, answered), reasons)
    if reasons:
        raise Refused(f"{read.name}: " + "; ".join(reasons))
    return Plan(read, *allowed, parameters, answered)


def rust_file(plans: list[Plan]) -> str:
    records = {one.answer.record.schema.__name__: one.answer.record for one in plans}
    pages = {one.answer.page.__name__: one.answer for one in plans if one.answer.page}
    routes = []
    for one in plans:
        path, name = json.dumps(one.read.path), json.dumps(one.read.name)
        routes.append(f"        .get({name}, {path}, {one.access}, State::On, super::{one.read.name})")
        if one.query and one.rule not in (None, "record"):
            routes.append(f"        .reading(|ctx| {camel(one.read.name)}::read(ctx).map(drop))")
    body = [
        *(rust_record(one) for one in records.values()),
        *(rust_page(one) for one in pages.values()),
        *(rust_query(one.read, one.query) for one in plans if one.query),
        "/// Every route of this file, answered by the function of the same name in the parent.",
        "pub fn declare(module: Module) -> Module {",
        "    module",
        *routes,
        "}",
    ]
    text = "\n".join(body) + "\n"
    core = ["Access", "Module", "State"]
    core += [name for name in ("Ctx", "Stop") if re.search(rf"\b{name}\b", text)]
    core += [name for name in ("Money", "Rule") if re.search(rf"\b{name}\b", text)]
    held = [name for name in ("Fraction", "Id", "Record", "Stored") if re.search(rf"\b{name}\b", text)]
    uses = sorted(core) + (["ask"] if "ask::" in text else [])
    uses += [f"stored::{{{', '.join(held)}}}"] if held else []
    head = ["//! Written by rust/port.py.", "", f"use oe_core::{{{', '.join(uses)}}};", "use serde::Serialize;"]
    if re.search(r"\bValue\b", text):
        head.append("use serde_json::Value;")
    if re.search(r"\bDate\b", text):
        head.append("use time::Date;")
    return "\n".join([*head, "", text])


# ── The cases ────────────────────────────────────────────────────────────────

SPACE = uuid.UUID("7d5e3f0e-3a4b-4c1f-9a53-2f8a6f1f0c11")
#: The projects that get rows, and how many each.
SEEDED = ("shared", "own", "foreign", "archived")
ROWS = 5


def row_id(table: str, project: str, at: int) -> str:
    return str(uuid.uuid5(SPACE, f"{table}/{project}/{at}"))


def fits(text: str, column: Any) -> str:
    return text[: column.type.length] if getattr(column.type, "length", None) else text


def parent(column: Any) -> Any:
    """The table whose rows a column refers to, or nothing when it is left empty."""
    table = next((column.table.metadata.tables.get(name) for name in map(referred, column.foreign_keys)), None)
    return None if table is column.table else table


def of_projects(table: Any) -> bool:
    return "project_id" in table.columns and not table.columns["project_id"].nullable


def sample(column: Any, project: str, at: int) -> Any:
    """A value for one column of a seeded row: row 1 has no optional values, row 2 zeros and empty ones."""
    from sqlalchemy import types as sql

    from app.database import GUID

    kind, name = column.type, column.name
    refers = set(map(referred, column.foreign_keys))
    if name == "id":
        return row_id(column.table.name, project, at)
    if name == "project_id":
        return f"{{{project}}}" if of_projects(column.table) or at != 1 else None
    if name in ("created_at", "updated_at"):
        return {"moment": f"2026-0{at + 1}-28T0{at}:59:59{'.000120' if at == 3 else ''}+00:00"}
    if column.nullable and at == 1:
        return None
    if refers == {"oe_users_user"}:
        return "{ann}" if at % 2 == 0 else "{ben}"
    if "oe_projects_project" in refers:
        return f"{{{project}}}"
    if refers and (held := parent(column)) is not None:
        aim = next(iter(column.foreign_keys)).target_fullname.rsplit(".", 1)[1]
        return sample(held.columns[aim], project if of_projects(held) else "shared", at)
    if refers:
        if column.nullable:
            return None
        raise Refused(f"{column.table.name}.{name} refers to {', '.join(refers)}: seed it by hand")
    if type(kind) is GUID:
        return row_id(name, project, at)
    if isinstance(kind, sql.Boolean):
        return at % 2 == 0
    if isinstance(kind, sql.JSON):
        default = column.default.arg if column.default is not None and column.default.is_scalar else None
        made = column.default.arg(None) if column.default is not None and column.default.is_callable else default
        listed = isinstance(made, list) or "list" in str(getattr(column, "info", ""))
        if listed:
            return "[]"
        return ["{}", "{}", "{}", '{"z": 1, "ä": [null, true, -2.50]}', '{"b": {"y": "ß", "a": 0}}'][at]
    if isinstance(kind, sql.Integer):
        return [7, 0, 0, 2147483647 if not isinstance(kind, sql.SmallInteger) else 32767, -3][at]
    if isinstance(kind, sql.Float):
        return [0.1, 0.0, 0.0, 12345.678, -2.5][at]
    if isinstance(kind, sql.Numeric) or hasattr(kind, "precision"):
        whole = "9" * ((kind.precision or 18) - (kind.scale or 0))
        return {"decimal": ["1.5", "0", "0", whole, "-0.01"][at]}
    if isinstance(kind, sql.DateTime) or isinstance(getattr(kind, "impl", None), sql.DateTime):
        return {"moment": f"2026-12-0{at + 1}T23:00:00+00:00"}
    if isinstance(kind, sql.Date) or type(kind).__name__ == "SafeDate":
        return {"day": f"2026-12-0{at + 1}"}
    if name.endswith("_date") or name == "date":
        return fits(f"2026-12-0{at + 1}", column)
    if column.default is not None and column.default.is_scalar and isinstance(column.default.arg, str) and at < 3:
        return column.default.arg
    if at == 2 and column.nullable and not column.unique:
        return ""
    return fits(f"{at}ü {name} {project}", column)


def seeds(plans: list[Plan]) -> dict[str, list[dict[str, Any]]]:
    """Rows for every table that is read, and before them for the tables they refer to."""
    tables: dict[str, list[dict[str, Any]]] = {}

    def fill(table: Any, above: tuple[str, ...]) -> None:
        if table.name in tables or table.name in ("oe_users_user", "oe_projects_project"):
            return
        if table.name in above:
            raise Refused(f"{' and '.join(above)} refer to each other: seed them by hand")
        for column in table.columns:
            if (held := parent(column)) is not None:
                fill(held, (*above, table.name))
        tables[table.name] = [
            {column.name: sample(column, project, at) for column in table.columns if column.computed is None}
            for project in (SEEDED if of_projects(table) else ("shared",))
            for at in range(ROWS)
        ]

    for one in plans:
        record = one.answer.record
        fill(record.model.__table__, ())
        for _, _, sql, rust in record.fields:
            if "Vec<String>" in rust:
                for row in tables[record.model.__tablename__][3::ROWS]:
                    row[sql.removeprefix("t.").removesuffix("::text")] = '["b", "ä", ""]'
    return tables


def holder(one: Plan, parameter: str) -> Any:
    """The column that holds the id of the path, or nothing when that id is the record's own."""
    columns = one.answer.record.model.__table__.columns
    held = columns.get(parameter) if parameter != "id" else None
    if one.answer.shape == "one":
        return held if held is not None and parent(held) is not None else None
    if held is None:
        ending = [column for column in columns if column.name.endswith(f"_{parameter}")]
        if len(ending) != 1:
            raise Refused(f"{one.read.name}: which rows {parameter} names is not known: write the cases by hand")
        held = ending[0]
    return held


def cases(one: Plan, rows: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """Filters, pages, bad values and ids. Sign-in, roles and projects are compared for every route anyway."""
    table = one.answer.record.model.__tablename__
    base = one.read.path
    needed = {ask.name: sensible(ask, rows[table]) for ask in one.query if ask.required}
    if one.rule not in (None, "record"):
        base = base.replace("{project_id}", "{shared}")
        if "{project_id}" not in one.read.path:
            needed = {"project_id": "{shared}"} | needed
    parameters = [name for name in re.findall(r"{(\w+)}", one.read.path) if name != "project_id"]
    if len(parameters) > 1:
        raise Refused(f"{one.read.name}: several ids in the path")
    made: list[dict[str, Any]] = []

    def add(name: str, path: str = base, expect: int = 200, by: str = "rust", **values: Any) -> None:
        asks = needed | values
        text = "&".join(f"{key}={value}" for key, value in asks.items() if value is not None)
        path = path + (f"?{text}" if text else "")
        made.append({"name": f"{one.read.name}: {name}", "path": path, "expect": expect, "by": by})

    if parameters:
        hole = f"{{{parameters[0]}}}"
        model = one.answer.record.model.__table__
        column = holder(one, parameters[0])
        # A list under a parent record is asked for by the parent's id, not by the id of a row.
        above = None if column is None else parent(column)
        if column is None:
            ids = [row_id(table, "shared", at) for at in range(ROWS)]
        else:
            ids = [str(row[column.name]) for row in rows[table][:ROWS] if row[column.name] is not None]
        for at, value in enumerate(ids):
            add(f"row {at}", base.replace(hole, value))
        scoped = model if above is None else above
        if one.rule == "record" and scoped.columns.get("project_id") is not None:
            foreign = row_id(scoped.name, "own", 0)
            add("a row of a foreign project", base.replace(hole, foreign), expect=404, by="python")
        add("an unknown id", base.replace(hole, row_id(table, "nowhere", 0)), expect=404, by="python")
        add("no id", base.replace(hole, "nothing"), expect=400, by="python")
        base = base.replace(hole, ids[0])
    else:
        add("all rows")
    for ask in one.query:
        for name, value in good(ask, rows[table]):
            add(f"{ask.name} {name}", base, **{ask.name: value})
        for value in bad(ask):
            add(f"bad {ask.name}={value[:20]!r}", base, expect=422, by="python", **{ask.name: value})
        if ask.required:
            add(f"without {ask.name}", base, expect=422, by="python", **{ask.name: None})
    if {"limit", "offset"} <= {ask.name for ask in one.query}:
        add("second page of one", base, limit=1, offset=1)
        add("behind the last page", base, offset=100000)
    add("an unknown parameter", base, no_such_parameter="1")
    return made


def sensible(ask: Asked, rows: list[dict[str, Any]]) -> Any:
    return next((value for _, value in good(ask, rows)), "x")


def good(ask: Asked, rows: list[dict[str, Any]]) -> list[tuple[str, Any]]:
    from urllib.parse import quote

    if ask.kind == "one_of":
        return [(f"= {value}", value) for value in ask.allowed]
    if ask.kind == "whole":
        ends = {ask.least if ask.least is not None else 0, 2, ask.most if ask.most is not None else 1000}
        return [(f"= {value}", value) for value in sorted(ends) if (ask.least or 0) <= value <= (ask.most or 1000)]
    if ask.kind == "flag":
        return [("on", "true"), ("off", "false")]
    if ask.kind == "day":
        return [("in the seeded month", "2026-12-03"), ("long ago", "1999-01-31")]
    if ask.kind == "id":
        held = [str(row[ask.name]) for row in rows if row.get(ask.name)]
        return [*(("of a row", value) for value in held[:1]), ("of nothing", row_id("nothing", "nowhere", 0))]
    held = [row[ask.name] for row in rows if isinstance(row.get(ask.name), str) and row[ask.name]]
    texts = [*dict.fromkeys(held)][:1] + ["ü", "no such text", "%", ""]
    longest = ask.most if ask.most is not None else 10**6
    return [(f"= {text!r}", quote(text)) for text in texts if (ask.least or 0) <= len(text) <= longest]


def bad(ask: Asked) -> list[str]:
    if ask.kind == "one_of":
        return ["no_such_value", ""]
    if ask.kind == "whole":
        low = [str(ask.least - 1)] if ask.least is not None else []
        return [*low, *([str(ask.most + 1)] if ask.most is not None else []), "x", "1.5", ""]
    if ask.kind in ("flag", "id", "day"):
        return ["nothing", ""]
    short = [""] if ask.least else []
    return [*short, *(["x" * (ask.most + 1)] if ask.most is not None and ask.most <= 2000 else [])]


def python_file(plans: list[Plan]) -> str:
    rows = seeds(plans)
    every = [case for one in plans for case in cases(one, rows)]
    listed = json.dumps({"rows": rows, "cases": every}, indent=1, ensure_ascii=False)
    return (
        textwrap.dedent('''\
        """Written by rust/port.py."""

        from kit import written

        ROWS, CASES = written(r"""
        ''')
        + listed
        + '\n""")\n'
    )


def write_module(name: str, routes: list[str], wanted: str | None) -> None:
    known = {read.name: read for read in reads(name)}
    if unknown := [route for route in routes if route not in known]:
        raise Refused(f"{name} has no GET route {', '.join(unknown)}; it has {', '.join(sorted(known))}")
    plans, reasons = [], []
    for route in routes:
        if (made := tried(lambda route=route: plan(known[route], wanted), reasons)) is not None:
            plans.append(made)
    if reasons:
        raise Refused("\n".join(reasons))
    rust, python = rust_file(plans), python_file(plans)
    target = ROOT / "modules" / name / "src" / "generated.rs"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(rust, encoding="utf-8", newline="\n")
    subprocess.run(["rustfmt", "--edition", "2024", "--config-path", str(ROOT), str(target)], check=True)
    beside = ROOT / "compare" / "generated" / f"{name}.py"
    beside.parent.mkdir(parents=True, exist_ok=True)
    beside.write_text(python, encoding="utf-8", newline="\n")
    print(f"{target}\n{beside}")
    for one in plans:
        print(f"write super::{one.read.name}: {inspect.getsourcefile(one.read.route.endpoint)}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    one = commands.add_parser("classes")
    one.add_argument("--out", type=Path)
    one.add_argument("--only", help="one module")
    one.add_argument("--ported-in", action="append", default=[], metavar="REF", help="another branch with ports")
    two = commands.add_parser("module")
    two.add_argument("module")
    two.add_argument("routes", nargs="+")
    two.add_argument("--table", help="the class of the table, when several fit")
    three = commands.add_parser("records")
    three.add_argument("module", help="a module or a package with schemas and models")
    three.add_argument("schemas", nargs="+", help="Schema or Schema=Model")
    three.add_argument("--column", action="append", default=[], metavar="Schema.field=SQL:Type")
    three.add_argument("--out", type=Path)
    given = parser.parse_args()
    backend()
    try:
        if given.command == "classes":
            classes(given.out, given.ported_in, given.only)
        elif given.command == "records":
            records(given.module, given.schemas, given.column, given.out)
        else:
            write_module(given.module, given.routes, given.table)
    except Refused as reason:
        print(f"refused\n{reason}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
