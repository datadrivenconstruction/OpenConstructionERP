# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
"""Inventory of every backend route, its access requirements, and every validation rule.

The backend moves to another runtime route by route, and a Python handler is
deleted once its replacement owns the route. This script writes down what must
survive that move, and compares the tree with the committed baseline::

    python scripts/route_inventory.py            # compare with the baseline
    python scripts/route_inventory.py --json     # print the current inventory
    python scripts/route_inventory.py --write    # accept the current state as the baseline

The inventory is built without importing the application: the source is parsed
and the small part of it that builds routers, dependencies, permissions and
rules is evaluated symbolically. That needs no third-party package, no database
and no environment, so the result is the same on every machine. Whatever the
evaluator cannot follow in one of those places is listed under ``unresolved``
instead of being skipped, and the guard test requires that list to be empty.

Fields that are exact: method, path, handler, permissions, roles, status code.
Fields that are read from source text and are therefore less certain:

* ``response_model`` is the annotation as written, not the resolved class.
* ``guards`` names the dependencies that can answer 401 or 403 by themselves.
* A check made inside a handler body (project access, ownership, a role test on
  the payload) is not a dependency and is not visible here. The few routes whose
  only gate is such a check are listed in ``HANDLER_CHECKS``; for them the scan
  sees that the call is still written, not that its answer is still obeyed.
* Every branch that depends on configuration is taken, so a route that only
  exists in development is listed too.
"""

from __future__ import annotations

import argparse
import ast
import gc
import json
import re
import sys
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND = REPO_ROOT / "backend"
BASELINE = BACKEND / "tests" / "fixtures" / "route_baseline.json"
OWNED_ROUTES = REPO_ROOT / "rust" / "owned_routes.json"

_HTTP = ("get", "post", "put", "patch", "delete", "head", "options", "trace")
_DEPS = "app.dependencies"
_SIGN_IN = {f"{_DEPS}.get_current_user_payload"}
_API_KEY = {f"{_DEPS}.get_user_from_api_key", f"{_DEPS}.resolve_api_key_principal"}
_OPTIONAL = {f"{_DEPS}.get_optional_user_payload"}
#: How strictly a route identifies its caller, weakest first.
AUTH_ORDER = ("none", "optional", "api_key", "required_or_api_key", "required")
_MAX_DEPTH = 25

#: Routes gated by a call in the handler body, and the calls that must stay there.
HANDLER_CHECKS: dict[str, tuple[str, ...]] = {
    "POST /api/v1/admin/qa-reset": ("check_gates",),
    "POST /api/v1/admin/cost-vector-reindex": ("check_gates",),
    "GET /api/v1/admin/cost-vector-reindex/status/{task_id}": ("check_gates",),
    "GET /api/v1/portal/me/bim-models/{model_id}/geometry": ("verify_session", "_portal_can_view_bim"),
}
#: A scan that finds less than this has stopped reading part of the tree.
MINIMUM = {"routes": 10_000, "validation_rules": 1_600, "permissions": 1_000}
HOW_TO_ACCEPT = (
    "If this is intended, run `python scripts/route_inventory.py --write` from the repository root "
    "and commit the new baseline on its own, so the change is reviewed as what it is."
)
#: Rule lists that are run directly instead of through the rule registry.
_RULE_LISTS = (
    ("app.modules.validation.rules.bim_model_rule", "BIM_MODEL_RULES"),
    ("app.modules.validation.rules.bim_universal", "BIM_UNIVERSAL_RULES"),
)
_ROUTE_KEYWORDS = {"path", "methods", "status_code", "dependencies", "endpoint"}


# --- Values the evaluator works with -----------------------------------------


class _Unknown:
    def __repr__(self) -> str:
        return "UNKNOWN"


UNKNOWN = _Unknown()


@dataclass(eq=False)
class Scope:
    """One namespace; ``parent`` is the enclosing function or the module."""

    module: Module
    names: dict[str, Any] = field(default_factory=dict)
    parent: Scope | None = None
    class_name: str = ""


@dataclass(eq=False)
class Module:
    """A parsed source file of the application package."""

    name: str
    path: Path
    is_package: bool
    scope: Scope = field(init=False)

    def __post_init__(self) -> None:
        self.scope = Scope(self)


@dataclass(eq=False)
class Lazy:
    """An import, followed only when somebody reads the name."""

    module: str
    attr: str | None


@dataclass(eq=False)
class External:
    """Something that lives outside the application package."""

    name: str


@dataclass(eq=False)
class Func:
    """A function or lambda together with the scope it closes over."""

    node: ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda
    scope: Scope
    bound: Any = None

    @property
    def qualname(self) -> str:
        owner = f"{self.scope.class_name}." if self.scope.class_name else ""
        return f"{self.scope.module.name}.{owner}{getattr(self.node, 'name', '<lambda>')}"


@dataclass(eq=False)
class Class:
    """An application class; ``names`` holds its own attributes."""

    name: str
    scope: Scope
    bases: list[Any]
    names: dict[str, Any]
    fields: list[str]

    @property
    def qualname(self) -> str:
        return f"{self.scope.module.name}.{self.name}"

    def mro(self) -> Iterator[Class]:
        yield self
        for base in self.bases:
            if isinstance(base, Class):
                yield from base.mro()

    def find(self, name: str) -> Any:
        return next((c.names[name] for c in self.mro() if name in c.names), UNKNOWN)


@dataclass(eq=False)
class Instance:
    """An object made by calling an application class."""

    cls: Class
    attrs: dict[str, Any] = field(default_factory=dict)


@dataclass(eq=False)
class Dep:
    """``Depends(target)``."""

    target: Any


@dataclass(eq=False)
class Annotated:
    """``Annotated[...]``, reduced to the dependencies it carries."""

    deps: list[Dep]


@dataclass(eq=False)
class RouteDecl:
    """One route as declared on a router, before any prefix is applied."""

    methods: list[str]
    path: str
    handler: Func | None
    status: int
    response: str | None
    deps: list[Any]


@dataclass(eq=False)
class Router:
    """An ``APIRouter`` or the application; ``items`` keeps declaration order."""

    prefix: str
    deps: list[Any]
    items: list[Any] = field(default_factory=list)


@dataclass(eq=False)
class Include:
    router: Router
    prefix: str
    deps: list[Any]


@dataclass(eq=False)
class Method:
    """An attribute read off a value, waiting to be called."""

    owner: Any
    name: str


class _Return(Exception):  # noqa: N818 - control flow, not an error
    def __init__(self, value: Any) -> None:
        self.value = value


class _Raise(Exception):  # noqa: N818 - control flow, not an error
    pass


_NATIVE = (str, int, float, bool, bytes, list, tuple, dict, set, frozenset, type(None))
_BUILTINS: dict[str, Any] = {
    "tuple": tuple,
    "list": list,
    "set": set,
    "frozenset": frozenset,
    "dict": dict,
    "sorted": sorted,
    "len": len,
    "str": str,
    "int": int,
    "bool": bool,
    "range": range,
    "enumerate": enumerate,
    "zip": zip,
    "reversed": reversed,
}
_ITERATORS = (range, enumerate, zip, type(reversed([])), type({}.items()), type({}.keys()), type({}.values()))


# --- The evaluator -----------------------------------------------------------


class Evaluator:
    """Evaluates the router-building subset of the application's source."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.modules: dict[str, Module | None] = {}
        self.rules: dict[str, str] = {}
        self.permissions: dict[str, str] = {}
        self.unresolved: set[str] = set()
        self.depth = 0
        self.mentions: dict[str, bool] = {}

    # Modules

    def source_path(self, name: str) -> Path | None:
        """The file of an application module, if it is one."""
        base = self.root.joinpath(*name.split("."))
        return next((p for p in (base / "__init__.py", base.with_suffix(".py")) if p.is_file()), None)

    def load(self, name: str) -> Module | None:
        """Parse and evaluate one application module, once."""
        if name in self.modules:
            return self.modules[name]
        path = self.source_path(name)
        if path is None:
            self.modules[name] = None
            return None
        module = Module(name, path, path.name == "__init__.py")
        self.modules[name] = module
        depth, self.depth = self.depth, 0
        self.run(ast.parse(path.read_text(encoding="utf-8-sig")).body, module.scope)
        self.depth = depth
        return module

    def follow(self, value: Any) -> Any:
        """The value behind an import."""
        for _ in range(_MAX_DEPTH):
            if not isinstance(value, Lazy):
                return value
            module = self.load(value.module)
            if value.attr is None:
                return module if module is not None else UNKNOWN
            if module is not None and value.attr in module.scope.names:
                value = module.scope.names[value.attr]
                continue
            child = self.load(f"{value.module}.{value.attr}") if module is None or module.is_package else None
            return child if child is not None else UNKNOWN
        return UNKNOWN

    def note(self, scope: Scope, node: ast.AST, what: str) -> None:
        """Record a place that matters and could not be followed."""
        source = " ".join(ast.unparse(node).split())[:120]
        self.unresolved.add(f"{scope.module.name}: {what}: {source}")

    # Statements

    def run(self, body: list[ast.stmt], scope: Scope) -> None:
        for stmt in body:
            self.statement(stmt, scope)

    def statement(self, stmt: ast.stmt, scope: Scope) -> None:
        match stmt:
            case ast.Import() | ast.ImportFrom():
                self.bind_import(stmt, scope)
            case ast.FunctionDef() | ast.AsyncFunctionDef():
                func = Func(stmt, scope)
                scope.names[stmt.name] = func
                for decorator in reversed(stmt.decorator_list):
                    if isinstance(decorator, ast.Call) and isinstance(decorator.func, ast.Attribute):
                        self.declare(decorator, func, scope)
                    elif isinstance(decorator, ast.Name) and decorator.id == "property":
                        scope.names[stmt.name] = UNKNOWN
            case ast.ClassDef():
                made: Any = self.make_class(stmt, scope)
                for decorator in reversed(stmt.decorator_list):
                    wrap = self.eval(decorator, scope)
                    changed = self.invoke(wrap, [made], {}) if isinstance(wrap, Func) else UNKNOWN
                    made = changed if isinstance(changed, Class) else made
                scope.names[stmt.name] = made
            case ast.Assign():
                value = self.eval(stmt.value, scope)
                for target in stmt.targets:
                    self.assign(target, value, scope)
            case ast.AnnAssign() if stmt.value is not None:
                self.assign(stmt.target, self.eval(stmt.value, scope), scope)
            case ast.AugAssign():
                value = self.binary(self.eval(stmt.target, scope), stmt.op, self.eval(stmt.value, scope))
                self.assign(stmt.target, value, scope)
            case ast.Expr():
                self.eval(stmt.value, scope)
            case ast.If():
                self.branch(stmt, scope)
            case ast.Try():
                try:
                    self.run(stmt.body, scope)
                    self.run(stmt.orelse, scope)
                except _Raise:
                    pass
                self.run(stmt.finalbody, scope)
            case ast.With() | ast.AsyncWith():
                self.run(stmt.body, scope)
            case ast.For():
                self.loop(stmt, scope)
            case ast.Return():
                raise _Return(self.eval(stmt.value, scope) if stmt.value else None)
            case ast.Raise():
                raise _Raise

    def branch(self, stmt: ast.If, scope: Scope) -> None:
        test = self.truth(self.eval(stmt.test, scope))
        if test is not None:
            self.run(stmt.body if test else stmt.orelse, scope)
            return
        if "TYPE_CHECKING" in ast.unparse(stmt.test):
            return
        # The condition is not known here: take both sides, and let neither end the function.
        for side in (stmt.body, stmt.orelse):
            try:
                self.run(side, scope)
            except (_Return, _Raise):
                pass

    def loop(self, stmt: ast.For, scope: Scope) -> None:
        items = self.iterate(self.eval(stmt.iter, scope))
        if items is None:
            body = "\n".join(ast.unparse(s) for s in stmt.body)
            if re.search(r"registry\.register|include_router|add_api_route", body):
                self.note(scope, stmt.iter, "loop over an unknown sequence")
            return
        for item in items:
            self.assign(stmt.target, item, scope)
            self.run(stmt.body, scope)

    def bind_import(self, stmt: ast.Import | ast.ImportFrom, scope: Scope) -> None:
        if isinstance(stmt, ast.Import):
            for alias in stmt.names:
                name = alias.name if alias.asname else alias.name.split(".")[0]
                inside = name.split(".")[0] == "app"
                scope.names[alias.asname or name] = Lazy(name, None) if inside else External(name)
            return
        source = stmt.module or ""
        if stmt.level:
            parts = scope.module.name.split(".")
            keep = len(parts) - stmt.level + (1 if scope.module.is_package else 0)
            source = ".".join([*parts[:keep], *([source] if source else [])])
        inside = source.split(".")[0] == "app"
        for alias in stmt.names:
            if alias.name == "*":
                module = self.load(source) if inside else None
                if module is not None:
                    scope.names.update({k: v for k, v in module.scope.names.items() if not k.startswith("_")})
                continue
            target = Lazy(source, alias.name) if inside else External(f"{source}.{alias.name}")
            scope.names[alias.asname or alias.name] = target

    def assign(self, target: ast.expr, value: Any, scope: Scope) -> None:
        if isinstance(target, ast.Name):
            scope.names[target.id] = value
        elif isinstance(target, ast.Tuple | ast.List):
            items = self.iterate(value)
            known = items is not None and len(items) == len(target.elts)
            for index, element in enumerate(target.elts):
                self.assign(element, items[index] if known else UNKNOWN, scope)
        elif isinstance(target, ast.Attribute):
            owner = self.eval(target.value, scope)
            if isinstance(owner, Instance):
                owner.attrs[target.attr] = value
            elif isinstance(owner, Class):
                owner.names[target.attr] = value
        elif isinstance(target, ast.Subscript):
            owner = self.eval(target.value, scope)
            key = self.eval(target.slice, scope)
            if isinstance(owner, dict) and isinstance(key, str | int | tuple):
                owner[key] = value

    def make_class(self, node: ast.ClassDef, scope: Scope) -> Class:
        body = Scope(scope.module, {}, scope, node.name)
        self.run(node.body, body)
        fields = [s.target.id for s in node.body if isinstance(s, ast.AnnAssign) and isinstance(s.target, ast.Name)]
        cls = Class(node.name, scope, [self.eval(b, scope) for b in node.bases], body.names, fields)
        self.announce_subclass(cls, {k.arg: self.eval(k.value, scope) for k in node.keywords if k.arg})
        return cls

    def announce_subclass(self, cls: Class, keywords: dict[str, Any]) -> None:
        for base in cls.bases:
            hook = base.find("__init_subclass__") if isinstance(base, Class) else UNKNOWN
            if isinstance(hook, Func):
                self.invoke(Func(hook.node, hook.scope, cls), [], keywords)

    # Expressions

    def lookup(self, name: str, scope: Scope) -> Any:
        at: Scope | None = scope
        while at is not None:
            # A method does not see the names of its class.
            if name in at.names and (at is scope or not at.class_name):
                return self.follow(at.names[name])
            at = at.parent
        if name in _BUILTINS or name in {"getattr", "type", "isinstance", "super", "Exception"}:
            return External(f"builtins.{name}")
        return UNKNOWN

    def truth(self, value: Any) -> bool | None:
        if isinstance(value, _NATIVE):
            return bool(value)
        if value is UNKNOWN or isinstance(value, External | Method | Lazy):
            return None
        return True

    def iterate(self, value: Any) -> list[Any] | None:
        if isinstance(value, (list, tuple, dict, *_ITERATORS)):
            return list(value)
        if isinstance(value, set | frozenset):
            return sorted(value, key=repr)
        return None

    def eval(self, node: ast.expr, scope: Scope) -> Any:
        match node:
            case ast.Constant():
                return node.value
            case ast.Name():
                return self.lookup(node.id, scope)
            case ast.Attribute():
                return self.attribute(self.eval(node.value, scope), node.attr)
            case ast.Call():
                return self.call(node, scope)
            case ast.Await() | ast.NamedExpr():
                value = self.eval(node.value, scope)
                if isinstance(node, ast.NamedExpr):
                    self.assign(node.target, value, scope)
                return value
            case ast.JoinedStr():
                return self.fstring(node, scope)
            case ast.List() | ast.Tuple() | ast.Set():
                return self.sequence(node, scope)
            case ast.Dict():
                return self.mapping(node, scope)
            case ast.Subscript():
                return self.subscript(node, scope)
            case ast.BinOp():
                return self.binary(self.eval(node.left, scope), node.op, self.eval(node.right, scope))
            case ast.BoolOp():
                return self.boolean(node, scope)
            case ast.UnaryOp(op=ast.Not()):
                truth = self.truth(self.eval(node.operand, scope))
                return UNKNOWN if truth is None else not truth
            case ast.UnaryOp(op=ast.USub(), operand=ast.Constant(value=int() | float() as number)):
                return -number
            case ast.Compare():
                return self.compare(node, scope)
            case ast.IfExp():
                test = self.truth(self.eval(node.test, scope))
                if test is None:
                    left = self.eval(node.body, scope)
                    return self.eval(node.orelse, scope) if left is None or left is UNKNOWN else left
                return self.eval(node.body if test else node.orelse, scope)
            case ast.Lambda():
                return Func(node, scope)
            case ast.ListComp() | ast.GeneratorExp() | ast.SetComp() | ast.DictComp():
                return self.comprehension(node, scope)
        return UNKNOWN

    def hint(self, node: ast.expr, scope: Scope) -> Any:
        """A parameter annotation, without parsing modules that cannot hold a dependency."""
        if isinstance(node, ast.Name):
            at: Scope | None = scope
            while at is not None and node.id not in at.names:
                at = at.parent
            value = at.names[node.id] if at is not None else UNKNOWN
            if isinstance(value, Lazy) and not self.may_hold_dependency(value.module):
                return UNKNOWN
        return self.eval(node, scope)

    def may_hold_dependency(self, name: str) -> bool:
        """Whether a module mentions ``Depends`` or re-exports the shared dependencies."""
        if name in self.modules:
            return True
        if name not in self.mentions:
            path = self.source_path(name)
            text = path.read_text(encoding="utf-8-sig") if path else ""
            self.mentions[name] = "Depends" in text or _DEPS in text
        return self.mentions[name]

    def fstring(self, node: ast.JoinedStr, scope: Scope) -> Any:
        parts: list[str] = []
        for part in node.values:
            value = self.eval(part.value if isinstance(part, ast.FormattedValue) else part, scope)
            if not isinstance(value, str | int):
                return UNKNOWN
            parts.append(str(value))
        return "".join(parts)

    def sequence(self, node: ast.List | ast.Tuple | ast.Set, scope: Scope) -> Any:
        out: list[Any] = []
        for element in node.elts:
            if isinstance(element, ast.Starred):
                items = self.iterate(self.eval(element.value, scope))
                out.extend([UNKNOWN] if items is None else items)
            else:
                out.append(self.eval(element, scope))
        if isinstance(node, ast.Tuple):
            return tuple(out)
        if isinstance(node, ast.Set):
            try:
                return set(out)
            except TypeError:
                return UNKNOWN
        return out

    def mapping(self, node: ast.Dict, scope: Scope) -> dict[Any, Any]:
        out: dict[Any, Any] = {}
        for key_node, value_node in zip(node.keys, node.values, strict=True):
            value = self.eval(value_node, scope)
            if key_node is None:
                out.update(value if isinstance(value, dict) else {UNKNOWN: UNKNOWN})
                continue
            try:
                out[self.eval(key_node, scope)] = value
            except TypeError:
                out[UNKNOWN] = UNKNOWN
        return out

    def subscript(self, node: ast.Subscript, scope: Scope) -> Any:
        owner = self.eval(node.value, scope)
        if isinstance(owner, External) and owner.name.endswith(".Annotated"):
            elements = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
            values = [self.eval(e, scope) for e in elements]
            for index, value in enumerate(values):
                # ``Annotated[Service, Depends()]`` depends on the annotated class itself.
                if isinstance(value, Dep) and value.target is None:
                    values[index] = Dep(values[0])
            deps = [v for v in values if isinstance(v, Dep)]
            return Annotated(deps + (values[0].deps if isinstance(values[0], Annotated) else []))
        if isinstance(owner, Class):
            return owner
        if isinstance(owner, list | tuple | dict | str) and not isinstance(node.slice, ast.Slice):
            try:
                return owner[self.eval(node.slice, scope)]
            except (KeyError, IndexError, TypeError):
                return UNKNOWN
        return UNKNOWN

    def binary(self, left: Any, op: ast.operator, right: Any) -> Any:
        if isinstance(op, ast.BitOr) and (isinstance(left, Annotated) or isinstance(right, Annotated)):
            return left if isinstance(left, Annotated) else right
        if not isinstance(left, _NATIVE) or not isinstance(right, _NATIVE):
            return UNKNOWN
        try:
            match op:
                case ast.Add():
                    return left + right
                case ast.BitOr():
                    return left | right
                case ast.Mod():
                    return left % right
                case ast.Sub():
                    return left - right
        except (TypeError, ValueError, KeyError):
            return UNKNOWN
        return UNKNOWN

    def boolean(self, node: ast.BoolOp, scope: Scope) -> Any:
        stop = isinstance(node.op, ast.Or)
        value: Any = UNKNOWN
        unsure = False
        for part in node.values:
            value = self.eval(part, scope)
            truth = self.truth(value)
            if truth is stop:
                return value
            unsure = unsure or truth is None
        return UNKNOWN if unsure else value

    def compare(self, node: ast.Compare, scope: Scope) -> Any:
        if len(node.ops) != 1:
            return UNKNOWN
        left, right = self.eval(node.left, scope), self.eval(node.comparators[0], scope)
        if left is UNKNOWN or right is UNKNOWN or isinstance(left, External) or isinstance(right, External):
            return UNKNOWN
        try:
            match node.ops[0]:
                case ast.Is():
                    return left is right
                case ast.IsNot():
                    return left is not right
                case ast.Eq():
                    return left == right
                case ast.NotEq():
                    return left != right
                case ast.In():
                    return left in right
                case ast.NotIn():
                    return left not in right
        except TypeError:
            return UNKNOWN
        return UNKNOWN

    def comprehension(self, node: ast.ListComp | ast.GeneratorExp | ast.SetComp | ast.DictComp, scope: Scope) -> Any:
        inner = Scope(scope.module, {}, scope)
        out: list[Any] = []

        def step(index: int) -> bool:
            if index == len(node.generators):
                if isinstance(node, ast.DictComp):
                    out.append((self.eval(node.key, inner), self.eval(node.value, inner)))
                else:
                    out.append(self.eval(node.elt, inner))
                return True
            clause = node.generators[index]
            items = self.iterate(self.eval(clause.iter, inner))
            if items is None:
                return False
            for item in items:
                self.assign(clause.target, item, inner)
                tests = [self.truth(self.eval(test, inner)) for test in clause.ifs]
                if None in tests:
                    return False
                if all(tests) and not step(index + 1):
                    return False
            return True

        if not step(0):
            return UNKNOWN
        try:
            if isinstance(node, ast.DictComp):
                return dict(out)
            return set(out) if isinstance(node, ast.SetComp) else out
        except TypeError:
            return UNKNOWN

    def attribute(self, owner: Any, name: str) -> Any:
        if isinstance(owner, Module):
            if name in owner.scope.names:
                return self.follow(owner.scope.names[name])
            child = self.load(f"{owner.name}.{name}")
            return child if child is not None else UNKNOWN
        if isinstance(owner, External):
            return External(f"{owner.name}.{name}")
        if isinstance(owner, Instance | Class):
            cls = owner.cls if isinstance(owner, Instance) else owner
            if isinstance(owner, Instance) and name in owner.attrs:
                return owner.attrs[name]
            if name in {"__name__", "name"} and isinstance(owner, Class) and name not in cls.names:
                return cls.name
            value = self.follow(cls.find(name))
            if isinstance(value, Func):
                return Func(value.node, value.scope, owner)
            if value is UNKNOWN and cls.name in {"PermissionRegistry", "RuleRegistry"}:
                return Method(owner, name)
            return value
        # An enum member is held as its plain value here, so ``.value`` is the value itself.
        if isinstance(owner, str) and name == "value":
            return owner
        if isinstance(owner, Router) or isinstance(owner, _NATIVE):
            return Method(owner, name)
        return UNKNOWN

    # Calls

    def arguments(self, node: ast.Call, scope: Scope) -> tuple[list[Any], dict[str, Any]]:
        args: list[Any] = []
        for arg in node.args:
            if isinstance(arg, ast.Starred):
                items = self.iterate(self.eval(arg.value, scope))
                args.extend([UNKNOWN] if items is None else items)
            else:
                args.append(self.eval(arg, scope))
        kwargs: dict[str, Any] = {}
        for keyword in node.keywords:
            value = self.eval(keyword.value, scope)
            if keyword.arg:
                kwargs[keyword.arg] = value
            elif isinstance(value, dict):
                kwargs.update({k: v for k, v in value.items() if isinstance(k, str)})
        return args, kwargs

    def call(self, node: ast.Call, scope: Scope) -> Any:
        target = self.super_method(node.func, scope) or self.eval(node.func, scope)
        args, kwargs = self.arguments(node, scope)
        if isinstance(target, External):
            return self.call_external(target.name, args, kwargs, node, scope)
        if isinstance(target, Method):
            return self.call_method(target, args, kwargs, node, scope)
        if isinstance(target, Class):
            return self.instantiate(target, args, kwargs, node, scope)
        if isinstance(target, Func):
            return self.call_function(target, args, kwargs, node, scope)
        return UNKNOWN

    def super_method(self, node: ast.expr, scope: Scope) -> Func | None:
        """``super().name`` inside a method, bound to the current object."""
        if not isinstance(node, ast.Attribute) or ast.unparse(node.value) != "super()" or scope.parent is None:
            return None
        owner = scope.names.get("self", scope.names.get("cls"))
        cls = owner.cls if isinstance(owner, Instance) else owner
        order = list(cls.mro()) if isinstance(cls, Class) else []
        here = next((i for i, c in enumerate(order) if c.names is scope.parent.names), len(order))
        found = next((c.names[node.attr] for c in order[here + 1 :] if node.attr in c.names), None)
        return Func(found.node, found.scope, owner) if isinstance(found, Func) else None

    def call_external(self, name: str, args: list[Any], kwargs: dict[str, Any], node: ast.Call, scope: Scope) -> Any:
        short = name.rsplit(".", 1)[-1]
        if name.startswith("fastapi"):
            if short in {"APIRouter", "FastAPI"}:
                return self.make_router(kwargs, node, scope)
            if short in {"Depends", "Security"}:
                target = args[0] if args else kwargs.get("dependency")
                if target is UNKNOWN:
                    self.note(scope, node, "dependency")
                return Dep(target)
        if not name.startswith("builtins."):
            return External(f"{name}()")
        if short == "getattr" and len(args) >= 2 and isinstance(args[1], str):
            value = self.attribute(args[0], args[1])
            return args[2] if value is UNKNOWN and len(args) > 2 and args[0] is not UNKNOWN else value
        if short == "type" and len(args) == 3 and isinstance(args[2], dict):
            cls = Class(str(args[0]), scope, list(args[1]), dict(args[2]), [])
            self.announce_subclass(cls, kwargs)
            return cls
        if short == "type" and len(args) == 1 and isinstance(args[0], Instance):
            return args[0].cls
        if short in _BUILTINS and UNKNOWN not in args and all(isinstance(a, (*_NATIVE, *_ITERATORS)) for a in args):
            try:
                value = _BUILTINS[short](*args, **kwargs)
            except (TypeError, ValueError):
                return UNKNOWN
            return value
        return UNKNOWN

    def call_method(self, target: Method, args: list[Any], kwargs: dict[str, Any], node: ast.Call, scope: Scope) -> Any:
        if isinstance(target.owner, Router):
            if target.name == "include_router":
                self.include(target.owner, args, kwargs, node, scope)
            elif target.name in {"add_api_route", "add_route", "add_api_websocket_route"}:
                handler = args[1] if len(args) > 1 else kwargs.get("endpoint")
                self.add_route(target.owner, target.name, args, kwargs, handler, node, scope)
            return UNKNOWN
        try:
            return getattr(target.owner, target.name)(*args, **kwargs)
        except Exception:  # noqa: BLE001 - a call the evaluator cannot make is simply unknown
            return UNKNOWN

    def call_function(self, func: Func, args: list[Any], kwargs: dict[str, Any], node: ast.Call, scope: Scope) -> Any:
        name = func.qualname
        if name == "app.modules.bid_management.tender_routes._without_portal" and isinstance(args[0], Router):
            return _without_portal(args[0])
        if name == "app.core.partner_pack.router._build_alias_router" and isinstance(args[0], Router):
            source = args[0]
            return Router(kwargs["prefix"], [], [r for r in source.items if isinstance(r, RouteDecl)])
        if isinstance(func.bound, Instance):
            owner = func.bound.cls.name
            if owner == "RuleRegistry" and func.node.name == "register":
                return self.register_rule(args, node, scope)
            if owner == "PermissionRegistry" and func.node.name in {"register", "register_module_permissions"}:
                return self.register_permission(args, kwargs, node, scope)
        return self.invoke(func, args, kwargs)

    def invoke(self, func: Func, args: list[Any], kwargs: dict[str, Any]) -> Any:
        """Run an application function and return what it returns."""
        if self.depth >= _MAX_DEPTH:
            return UNKNOWN
        spec = func.node.args
        local = Scope(func.scope.module, {}, func.scope)
        names = [a.arg for a in (*spec.posonlyargs, *spec.args)]
        positional = [func.bound, *args] if func.bound is not None and not _is_static(func.node) else list(args)
        defaults = dict(zip(names[len(names) - len(spec.defaults) :], spec.defaults, strict=True))
        defaults.update({a.arg: d for a, d in zip(spec.kwonlyargs, spec.kw_defaults, strict=True) if d is not None})
        for name in (*names, *(a.arg for a in spec.kwonlyargs)):
            if name in defaults:
                local.names[name] = self.eval(defaults[name], func.scope)
            else:
                local.names[name] = UNKNOWN
        local.names.update(zip(names, positional, strict=False))
        extra = {k: v for k, v in kwargs.items() if k not in local.names}
        local.names.update({k: v for k, v in kwargs.items() if k in local.names})
        if spec.vararg:
            local.names[spec.vararg.arg] = tuple(positional[len(names) :])
        if spec.kwarg:
            local.names[spec.kwarg.arg] = extra
        self.depth += 1
        try:
            if isinstance(func.node, ast.Lambda):
                return self.eval(func.node.body, local)
            self.run(func.node.body, local)
        except _Return as done:
            return done.value
        except _Raise:
            return UNKNOWN
        finally:
            self.depth -= 1
        return None

    def instantiate(
        self, cls: Class, args: list[Any], kwargs: dict[str, Any], node: ast.Call, scope: Scope
    ) -> Instance:
        made = Instance(cls)
        init = cls.find("__init__")
        if isinstance(init, Func):
            self.invoke(Func(init.node, init.scope, made), args, kwargs)
        else:
            fields = [f for c in reversed(list(cls.mro())) for f in c.fields]
            made.attrs.update(zip(dict.fromkeys(fields), args, strict=False))
            made.attrs.update(kwargs)
        if any(c.qualname == f"{_DEPS}.{c.name}" and c.name.startswith("Require") for c in cls.mro()):
            wanted = made.attrs.get("permission", made.attrs.get("required"))
            if not isinstance(wanted, str):
                self.note(scope, node, "permission name")
        return made

    # Sinks: routes, rules, permissions

    def dependency_list(self, value: Any, node: ast.AST, scope: Scope) -> list[Any]:
        if value is None:
            return []
        items = self.iterate(value)
        if items is None or any(not isinstance(i, Dep) for i in items):
            self.note(scope, node, "dependencies")
        return [i for i in items or [] if isinstance(i, Dep)]

    def make_router(self, kwargs: dict[str, Any], node: ast.Call, scope: Scope) -> Router:
        prefix = kwargs.get("prefix", "")
        if not isinstance(prefix, str):
            self.note(scope, node, "router prefix")
            prefix = "?"
        router = Router(prefix, self.dependency_list(kwargs.get("dependencies"), node, scope))
        if isinstance(kwargs.get("openapi_url"), str):
            router.items.append(RouteDecl(["GET"], kwargs["openapi_url"], None, 200, None, []))
        return router

    def include(self, owner: Router, args: list[Any], kwargs: dict[str, Any], node: ast.Call, scope: Scope) -> None:
        child = args[0] if args else kwargs.get("router")
        prefix = kwargs.get("prefix", "")
        if not isinstance(child, Router) or not isinstance(prefix, str):
            self.note(scope, node, "included router")
            return
        owner.items.append(Include(child, prefix, self.dependency_list(kwargs.get("dependencies"), node, scope)))

    def declare(self, decorator: ast.Call, func: Func, scope: Scope) -> None:
        assert isinstance(decorator.func, ast.Attribute)
        verb = decorator.func.attr
        if verb not in (*_HTTP, "api_route", "websocket", "route"):
            return
        owner = self.eval(decorator.func.value, scope)
        if not isinstance(owner, Router):
            if owner is UNKNOWN and decorator.args:
                self.note(scope, decorator, "router of a route")
            return
        # Response models and descriptions are not needed as values; reading them would load every schema.
        wanted = [k for k in decorator.keywords if k.arg in _ROUTE_KEYWORDS]
        args, kwargs = self.arguments(ast.Call(decorator.func, decorator.args, wanted), scope)
        self.add_route(owner, verb, args, kwargs, func, decorator, scope)

    def add_route(
        self,
        owner: Router,
        verb: str,
        args: list[Any],
        kwargs: dict[str, Any],
        handler: Any,
        node: ast.Call,
        scope: Scope,
    ) -> None:
        path = args[0] if args else kwargs.get("path")
        # The attribute FastAPI keeps from its own constructor argument.
        if isinstance(path, Method) and path.name == "swagger_ui_oauth2_redirect_url":
            path = "/api/docs/oauth2-redirect"
        if not isinstance(path, str) or not isinstance(handler, Func):
            self.note(scope, node, "route")
            return
        if verb in _HTTP:
            methods: Any = [verb.upper()]
        elif "websocket" in verb:
            methods = ["WEBSOCKET"]
        else:
            methods = self.iterate(kwargs.get("methods", ["GET"]))
            if methods is None or any(not isinstance(m, str) for m in methods):
                self.note(scope, node, "route methods")
                return
        status = kwargs.get("status_code", 200)
        if isinstance(status, External):
            digits = re.search(r"\.HTTP_(\d{3})_", status.name)
            status = int(digits.group(1)) if digits else UNKNOWN
        if not isinstance(status, int):
            self.note(scope, node, "status code")
            status = 0
        response = next((k.value for k in node.keywords if k.arg == "response_model"), None)
        if response is None and not isinstance(handler.node, ast.Lambda):
            response = handler.node.returns
        text = None if response is None else ast.unparse(response).strip("'\"")
        deps = self.dependency_list(kwargs.get("dependencies"), node, scope)
        owner.items.append(
            RouteDecl([m.upper() for m in methods], path, handler, status, None if text == "None" else text, deps)
        )

    def register_rule(self, args: list[Any], node: ast.Call, scope: Scope) -> None:
        rule = args[0] if args else UNKNOWN
        rule_id = self.attribute(rule, "rule_id")
        if isinstance(rule_id, str) and isinstance(rule, Instance):
            self.rules.setdefault(rule_id, rule.cls.qualname)
        else:
            self.note(scope, node, "validation rule")

    def register_permission(self, args: list[Any], kwargs: dict[str, Any], node: ast.Call, scope: Scope) -> None:
        values = [*args, *kwargs.values()]
        if isinstance(node.func, ast.Attribute) and node.func.attr == "register":
            table: Any = {values[0]: values[1] if len(values) > 1 else "editor"} if values else UNKNOWN
        else:
            table = values[1] if len(values) > 1 else UNKNOWN
        if not isinstance(table, dict):
            self.note(scope, node, "permission table")
            return
        for name, role in table.items():
            if isinstance(name, str) and isinstance(role, str):
                self.permissions[name] = role
            else:
                self.note(scope, node, "permission entry")


def _is_static(node: ast.AST) -> bool:
    return any(isinstance(d, ast.Name) and d.id == "staticmethod" for d in getattr(node, "decorator_list", []))


def _without_portal(source: Router) -> Router:
    """What ``tender_routes._without_portal`` does: drop the bidder portal, nested includes too."""
    kept: list[Any] = []
    for item in source.items:
        if isinstance(item, Include):
            kept.append(Include(_without_portal(item.router), item.prefix, item.deps))
        elif "/bid-portal/" not in source.prefix + item.path:
            kept.append(item)
    return Router(source.prefix, [*source.deps], kept)


# --- Dependencies of a route -------------------------------------------------


class Access:
    """Works out what a caller needs, from the dependency tree of a route."""

    def __init__(self, evaluator: Evaluator) -> None:
        self.ev = evaluator
        self.cache: dict[int, dict[str, set[str]]] = {}
        self.denies: dict[int, bool] = {}
        self.keep: list[Any] = []

    def of_route(self, handler: Func | None, deps: Iterable[Any]) -> dict[str, Any]:
        """Permissions, roles, sign-in level and other guards of one route."""
        found: dict[str, set[str]] = {}
        for dep in deps:
            self.merge(found, self.of_target(dep.target))
        if handler is not None:
            self.merge(found, self.of_parameters(handler))
        flags = found.get("flags", set())
        order = [level for level in AUTH_ORDER if level in flags]
        return {
            "auth": order[-1] if order else "none",
            "permissions": sorted(found.get("permissions", ())),
            "roles": sorted(found.get("roles", ())),
            "guards": sorted(found.get("guards", ())),
        }

    @staticmethod
    def merge(into: dict[str, set[str]], other: dict[str, set[str]]) -> None:
        for key, values in other.items():
            into.setdefault(key, set()).update(values)

    def of_parameters(self, func: Func) -> dict[str, set[str]]:
        found: dict[str, set[str]] = {}
        spec = func.node.args
        positional = [*spec.posonlyargs, *spec.args]
        defaults: list[ast.expr | None] = [None] * (len(positional) - len(spec.defaults)) + [*spec.defaults]
        pairs = [*zip(positional, defaults, strict=True), *zip(spec.kwonlyargs, spec.kw_defaults, strict=True)]
        for arg, default in pairs:
            annotation = arg.annotation
            if isinstance(annotation, ast.Constant) and isinstance(annotation.value, str):
                annotation = ast.parse(annotation.value, mode="eval").body
            hint = self.ev.hint(annotation, func.scope) if annotation is not None else None
            value = self.ev.eval(default, func.scope) if default is not None else None
            deps = [*hint.deps] if isinstance(hint, Annotated) else []
            if isinstance(value, Dep):
                deps.append(Dep(hint) if value.target is None else value)
            for dep in deps:
                self.merge(found, self.of_target(dep.target))
        return found

    def of_target(self, target: Any) -> dict[str, set[str]]:
        if id(target) in self.cache:
            return self.cache[id(target)]
        found: dict[str, set[str]] = {}
        self.cache[id(target)] = found
        self.keep.append(target)
        if isinstance(target, Func):
            name = target.qualname
            if name in _SIGN_IN:
                found["flags"] = {"required"}
                return found
            if name in _OPTIONAL:
                found["flags"] = {"optional"}
                return found
            if name in _API_KEY:
                found["flags"] = {"api_key"}
                return found
            self.merge(found, self.of_parameters(target))
            if self.can_deny(target):
                found.setdefault("guards", set()).add(name)
        elif isinstance(target, Instance):
            kinds = {c.name for c in target.cls.mro() if c.scope.module.name == _DEPS}
            if "RequirePermission" in kinds:
                found.update(flags={"required"}, permissions={str(target.attrs.get("permission"))})
            elif "RequirePermissionOrApiKey" in kinds:
                optional = self.ev.truth(target.attrs.get("optional", False))
                found.update(
                    flags={"optional" if optional else "required_or_api_key"},
                    permissions={f"{target.attrs.get('permission')} (or api key)"},
                )
            elif "RequireRole" in kinds:
                found.update(flags={"required"}, roles={str(target.attrs.get("required"))})
            else:
                method = target.cls.find("__call__")
                if isinstance(method, Func):
                    self.merge(found, self.of_target(method))
        elif isinstance(target, Class):
            init = target.find("__init__")
            if isinstance(init, Func):
                self.merge(found, self.of_parameters(init))
        return found

    def can_deny(self, func: Func, depth: int = 0) -> bool:
        """Whether the function, or one it calls directly, answers 401 or 403."""
        key = id(func.node)
        if key in self.denies:
            return self.denies[key]
        self.denies[key] = False
        self.keep.append(func)
        for node in ast.walk(func.node):
            if isinstance(node, ast.Raise) and node.exc and re.search(r"\b(HTTP_)?40[13]\b|HTTP_40[13]_", _text(node)):
                self.denies[key] = True
                return True
        if depth < 3:
            for node in ast.walk(func.node):
                # Capitalised names are classes; following them would parse every service.
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.func.id[0].isupper():
                    called = self.ev.lookup(node.func.id, func.scope)
                    if isinstance(called, Func) and self.can_deny(called, depth + 1):
                        self.denies[key] = True
                        return True
        return False


def _text(node: ast.AST) -> str:
    return ast.unparse(node)


# --- Mounting the application ------------------------------------------------


def _manifest_fields(path: Path) -> dict[str, Any]:
    """``name`` and ``depends`` of a module manifest, both written as literals."""
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8-sig"))):
        if isinstance(node, ast.Call) and _text(node.func) == "ModuleManifest":
            return {k.arg: ast.literal_eval(k.value) for k in node.keywords if k.arg in {"name", "depends"}}
    return {}


def _mount_modules(ev: Evaluator, app: Router) -> int:
    """Mount every shipped module the way ``ModuleLoader._load_module`` does."""
    manifests: dict[str, tuple[str, list[str]]] = {}
    for path in sorted((ev.root / "app" / "modules").glob("*/manifest.py")):
        fields = _manifest_fields(path)
        if not isinstance(fields.get("name"), str):
            ev.unresolved.add(f"app.modules.{path.parent.name}: manifest")
            continue
        manifests[fields["name"]] = (path.parent.name, fields.get("depends") or [])

    order: list[str] = []

    def visit(name: str, trail: tuple[str, ...]) -> None:
        if name in order or name in trail or name not in manifests:
            return
        for wanted in manifests[name][1]:
            visit(wanted, (*trail, name))
        order.append(name)

    for name in manifests:
        visit(name, ())

    for name in order:
        directory = manifests[name][0]
        package = ev.load(f"app.modules.{directory}")
        router_module = ev.load(f"app.modules.{directory}.router")
        router = ev.follow(router_module.scope.names.get("router")) if router_module else None
        if isinstance(router, Router):
            public = name.removeprefix("oe_")
            kebab = public.replace("_", "-")
            app.items.append(Include(router, f"/api/v1/{kebab}", []))
            if kebab != public:
                app.items.append(Include(router, f"/api/v1/{public}", []))
        elif router_module is not None and router is not None:
            ev.unresolved.add(f"app.modules.{directory}.router: router")
        for part in ("hooks", "events", "validators"):
            ev.load(f"app.modules.{directory}.{part}")
        startup = package.scope.names.get("on_startup") if package else None
        if isinstance(startup, Func):
            _run_registrations(ev, startup)
    return len(order)


def _run_registrations(ev: Evaluator, func: Func, depth: int = 0) -> None:
    """Follow a startup hook, entering only the calls that register something."""
    local = Scope(func.scope.module, {}, func.scope)
    for node in _in_order(func.node.body):
        if isinstance(node, ast.Import | ast.ImportFrom):
            ev.bind_import(node, local)
            for alias in node.names if isinstance(node, ast.ImportFrom) else ():
                if alias.name in {"validators", "permissions", "rules"}:
                    ev.lookup(alias.asname or alias.name, local)
        elif isinstance(node, ast.Call):
            target = ev.eval(node.func, local)
            if not isinstance(target, Func) or isinstance(target.node, ast.Lambda):
                continue
            if isinstance(target.node, ast.AsyncFunctionDef) or target.scope.module is func.scope.module:
                if depth < 3 and target.scope.module is func.scope.module:
                    _run_registrations(ev, target, depth + 1)
            elif re.search(r"register|rule|permission", target.node.name):
                ev.call(node, local)


def _in_order(body: list[ast.stmt]) -> Iterator[ast.AST]:
    for stmt in body:
        nodes = [n for n in ast.walk(stmt) if isinstance(n, ast.Import | ast.ImportFrom | ast.Call)]
        yield from sorted(nodes, key=lambda n: (n.lineno, n.col_offset))


def _build_app(ev: Evaluator) -> tuple[Router, int]:
    """Evaluate ``create_app`` and the mounts of its startup hook."""
    main = ev.load("app.main")
    factory = main.scope.names.get("create_app") if main else None
    if not isinstance(factory, Func):
        raise SystemExit("app.main.create_app was not found")
    scope = Scope(factory.scope.module, {}, factory.scope)
    modules = 0

    def walk(body: list[ast.stmt], at: Scope) -> None:
        nonlocal modules
        for stmt in body:
            source = ast.unparse(stmt)
            if isinstance(stmt, ast.Import | ast.ImportFrom):
                ev.bind_import(stmt, at)
            elif isinstance(stmt, ast.FunctionDef | ast.AsyncFunctionDef):
                ev.statement(stmt, at)
                if re.search(r"include_router\(|load_all\(", source):
                    startup.append(at.names[stmt.name])
            elif isinstance(stmt, ast.If | ast.Try | ast.With | ast.AsyncWith | ast.For):
                for part in ("body", "orelse", "finalbody"):
                    walk(getattr(stmt, part, []), at)
            elif isinstance(stmt, ast.Expr) and "load_all(" in source:
                app = ev.lookup("app", at)
                modules = _mount_modules(ev, app)
            elif re.match(r"app = |app\.(include_router|add_route|add_api_route)\(", source):
                ev.statement(stmt, at)

    startup: list[Func] = []
    walk(factory.node.body, scope)
    for hook in startup:
        walk(hook.node.body, Scope(hook.scope.module, {}, hook.scope))
    app = scope.names.get("app")
    if not isinstance(app, Router) or not modules:
        raise SystemExit("create_app no longer builds the application the way this script reads it")
    return app, modules


def _call(ev: Evaluator, module: str, name: str) -> None:
    func = ev.follow(Lazy(module, name))
    if isinstance(func, Func):
        ev.invoke(func, [], {})
    else:
        ev.unresolved.add(f"{module}: {name}")


def _load_rule_files(ev: Evaluator) -> None:
    """Evaluate the files that register their rules when a service imports them."""
    for path in sorted((ev.root / "app").rglob("*.py")):
        name = ".".join(path.relative_to(ev.root).with_suffix("").parts).removesuffix(".__init__")
        if name not in ev.modules and "rule_registry.register(" in path.read_text(encoding="utf-8-sig"):
            ev.load(name)


def _collect_rule_lists(ev: Evaluator) -> None:
    for module, name in _RULE_LISTS:
        if ev.source_path(module) is None:
            continue
        for rule in ev.iterate(ev.follow(Lazy(module, name))) or [UNKNOWN]:
            rule_id = ev.attribute(rule, "rule_id")
            if isinstance(rule_id, str) and rule_id:
                ev.rules.setdefault(rule_id, module)
            else:
                ev.unresolved.add(f"{module}: {name}")


def _calls_in(func: Func) -> set[str]:
    """Names of everything called in a function body, without the object they are called on."""
    calls = [n.func for n in ast.walk(func.node) if isinstance(n, ast.Call)]
    return {c.attr if isinstance(c, ast.Attribute) else c.id for c in calls if isinstance(c, ast.Attribute | ast.Name)}


def _flatten(router: Router, prefix: str, deps: list[Any]) -> Iterator[tuple[str, RouteDecl, list[Any]]]:
    prefix += router.prefix
    deps = [*deps, *router.deps]
    for item in router.items:
        if isinstance(item, Include):
            yield from _flatten(item.router, prefix + item.prefix, [*deps, *item.deps])
        else:
            yield prefix + item.path, item, [*deps, *item.deps]


# --- The inventory -----------------------------------------------------------


def build_inventory(backend: Path = BACKEND) -> dict[str, Any]:
    """Read the source tree and return the full inventory.

    Args:
        backend: The directory that holds the ``app`` package.

    Returns:
        ``routes`` (sorted, one entry per method and path), ``permissions``
        (name to the lowest role that holds it), ``role_ranks``, ``validation_rules``,
        ``duplicates`` (a route declared again behind the one that answers) and
        ``unresolved`` (places the evaluator could not follow).
    """
    # The syntax trees live until the end; collecting garbage among them doubles the run time.
    collecting = gc.isenabled()
    gc.disable()
    limit = sys.getrecursionlimit()
    sys.setrecursionlimit(max(limit, 10_000))
    try:
        return _collect(Evaluator(backend))
    finally:
        sys.setrecursionlimit(limit)
        if collecting:
            gc.enable()


def _collect(ev: Evaluator) -> dict[str, Any]:
    _call(ev, "app.core.permissions", "register_core_permissions")
    app, module_count = _build_app(ev)
    _call(ev, "app.core.validation.rules", "register_builtin_rules")
    _load_rule_files(ev)
    _collect_rule_lists(ev)

    access = Access(ev)
    app_deps, app.deps = app.deps, []
    routes: dict[tuple[str, str], dict[str, Any]] = {}
    duplicates: list[str] = []
    for path, decl, deps in _flatten(app, "", []):
        needs = access.of_route(decl.handler, deps)
        handler = decl.handler.qualname if decl.handler else "fastapi.openapi"
        owner = re.match(r"app\.modules\.(\w+)", handler)
        for method in sorted(decl.methods):
            if (path, method) in routes:
                first = routes[path, method]["handler"]
                duplicates.append(f"{method} {path}: {handler} is hidden by {first}")
                continue
            public = re.sub(r"^/api/v1/[^/{]+", lambda m: m.group(0).replace("_", "-"), path)
            wanted = HANDLER_CHECKS.get(f"{method} {public}", ())
            checks = sorted(_calls_in(decl.handler) & set(wanted)) if decl.handler and wanted else []
            routes[path, method] = {
                "method": method,
                "path": path,
                "module": owner.group(1) if owner else "core",
                "handler": handler,
                "auth": needs.pop("auth"),
                **{kind: names for kind, names in needs.items() if names},
                **({"checks": checks} if checks else {}),
                "status": decl.status,
                "response_model": decl.response,
            }
    ranks = ev.follow(Lazy("app.core.permissions", "ROLE_HIERARCHY"))
    return {
        "modules_mounted": module_count,
        "app_dependencies": sorted(d.target.qualname for d in app_deps if isinstance(d.target, Func)),
        "role_ranks": dict(sorted(ranks.items())) if isinstance(ranks, dict) else {},
        "permissions": dict(sorted(ev.permissions.items())),
        "validation_rules": sorted(ev.rules),
        "routes": [routes[key] for key in sorted(routes)],
        "duplicates": sorted(set(duplicates)),
        "unresolved": sorted(ev.unresolved),
    }


_SHORT = {
    "handler": "h",
    "auth": "a",
    "permissions": "p",
    "roles": "l",
    "guards": "g",
    "checks": "c",
    "status": "s",
    "response_model": "m",
}
#: Left out of a baseline line, and put back when it is read.
_DEFAULTS: dict[str, Any] = {"auth": "none", "status": 200, "response_model": None}


def _under(path: str, prefix: str) -> bool:
    return path == prefix or path.startswith(prefix + "/")


def _mirrors(routes: dict[tuple[str, str], dict[str, Any]]) -> list[str]:
    """Underscore prefixes whose routes repeat the hyphenated ones exactly."""
    prefixes = {m.group(0) for _, path in routes if (m := re.match(r"/api/v1/[^/{]*_[^/{]*(?=/|$)", path))}
    found: list[str] = []
    for prefix in sorted(prefixes):
        public = prefix.replace("_", "-")
        mirrored = {(m, public + p[len(prefix) :]): r for (m, p), r in routes.items() if _under(p, prefix)}
        source = {key: r for key, r in routes.items() if _under(key[1], public)}
        if mirrored.keys() == source.keys() and all(
            {**mirrored[key], "path": ""} == {**source[key], "path": ""} for key in source
        ):
            found.append(prefix)
    return found


def compact(inventory: dict[str, Any]) -> dict[str, Any]:
    """The inventory as the baseline stores it: short keys, defaults and mirrored routes left out."""
    routes = {(r["method"], r["path"]): r for r in inventory["routes"]}
    mirrors = _mirrors(routes)
    lines: list[dict[str, Any]] = []
    for route in inventory["routes"]:
        if any(_under(route["path"], prefix) for prefix in mirrors):
            continue
        line = {"r": f"{route['method']} {route['path']}"}
        for key, short in _SHORT.items():
            if key in route and (key not in _DEFAULTS or route[key] != _DEFAULTS[key]):
                line[short] = route[key]
        line["h"] = line["h"].removeprefix("app.")
        lines.append(line)
    kept = ("app_dependencies", "role_ranks", "permissions", "validation_rules")
    return {**{key: inventory[key] for key in kept}, "mirrors": mirrors, "routes": lines}


def expand(baseline: dict[str, Any]) -> dict[str, Any]:
    """Undo :func:`compact`: every route spelled out, mirrored ones included."""
    routes: list[dict[str, Any]] = []
    for line in baseline["routes"]:
        method, path = line["r"].split(" ", 1)
        handler = line["h"] if line["h"].startswith("fastapi.") else f"app.{line['h']}"
        owner = re.match(r"app\.modules\.(\w+)", handler)
        route = {"method": method, "path": path, "module": owner.group(1) if owner else "core", **_DEFAULTS}
        route.update({key: line[short] for key, short in _SHORT.items() if short in line})
        routes.append({**route, "handler": handler})
    for prefix in baseline["mirrors"]:
        public = prefix.replace("_", "-")
        routes += [{**r, "path": prefix + r["path"][len(public) :]} for r in routes if _under(r["path"], public)]
    return {**baseline, "routes": sorted(routes, key=lambda r: (r["path"], r["method"]))}


def render(baseline: dict[str, Any]) -> str:
    """JSON with one entry per line, so a diff names what changed."""
    parts: list[str] = []
    for key, value in baseline.items():
        if isinstance(value, dict):
            lines = [
                f"{json.dumps(k, ensure_ascii=False)}: {json.dumps(v, ensure_ascii=False)}" for k, v in value.items()
            ]
        else:
            lines = [json.dumps(item, ensure_ascii=False, separators=(",", ":")) for item in value]
        left, right = "{}" if isinstance(value, dict) else "[]"
        parts.append(f'"{key}": {left}\n' + ",\n".join(lines) + f"\n{right}")
    return "{\n" + ",\n".join(parts) + "\n}\n"


def load_baseline(path: Path = BASELINE) -> dict[str, Any]:
    """The committed baseline with every route spelled out."""
    return expand(json.loads(path.read_text(encoding="utf-8")))


def load_owned(path: Path = OWNED_ROUTES) -> dict[str, Any]:
    """What the Rust service declares as its own; empty while the file does not exist.

    The file is ``{"routes": [...], "validation_rules": [...]}``. A route has
    ``method`` and ``path`` as Python spells them, plus the ``auth``,
    ``permissions``, ``roles``, ``guards`` and ``checks`` it enforces, in the
    spelling of :func:`build_inventory`. The underscore spelling of a prefix is
    a route of its own and has to be declared too.
    """
    data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    return {"routes": data.get("routes", []), "validation_rules": data.get("validation_rules", [])}


def find_regressions(
    baseline: dict[str, Any],
    current: dict[str, Any],
    owned: dict[str, Any] | None = None,
    handler_checks: dict[str, tuple[str, ...]] | None = None,
) -> list[str]:
    """Everything the baseline promises that the tree no longer delivers.

    Args:
        baseline: The committed inventory, expanded.
        current: The inventory of the working tree.
        owned: What Rust declares as its own, see :func:`load_owned`.
        handler_checks: Calls that must stay in a handler body, by route.

    Returns:
        One line per lost route, weaker requirement, lost check or lost rule,
        each naming the entry. New routes and rules are not reported.
    """
    owned = owned or {"routes": [], "validation_rules": []}
    problems: list[str] = []
    python = {(r["method"], r["path"]): r for r in current["routes"]}
    rust = {(r["method"].upper(), r["path"]): r for r in owned["routes"]}
    sides = (("Python", python), ("Rust", rust))
    for route in baseline["routes"]:
        key = (route["method"], route["path"])
        label = f"{key[0]} {key[1]}"
        if key not in python and key not in rust:
            problems.append(f"route lost: {label} (was {route['handler']}, now neither in Python nor owned by Rust)")
        for side, table in sides:
            if key in table:
                problems += [f"weaker in {side}: {label}: {why}" for why in _weaker(route, table[key])]
    for label, calls in (handler_checks or {}).items():
        method, path = label.split(" ", 1)
        for side, table in sides:
            held = table.get((method, path), {"checks": calls}).get("checks", ())
            problems += [f"check gone from the {side} handler: {label}: {call}" for call in calls if call not in held]
        if (method, path) not in python and (method, path) not in rust:
            problems.append(f"route with a handler check is gone: {label}")
    ranks = {**baseline["role_ranks"], **current["role_ranks"]}
    for name, role in baseline["permissions"].items():
        now = current["permissions"].get(name)
        if now is None:
            problems.append(f"permission no longer registered: {name}")
        elif ranks.get(now, -99) < ranks.get(role, -99):
            problems.append(f"permission opened to a lower role: {name}: {role} -> {now}")
    lost = set(baseline["validation_rules"]) - set(current["validation_rules"]) - set(owned["validation_rules"])
    problems += [f"validation rule lost: {rule}" for rule in sorted(lost)]
    gone = set(baseline["app_dependencies"]) - set(current["app_dependencies"])
    problems += [f"application-wide dependency lost: {name}" for name in sorted(gone)]
    return problems


def _weaker(before: dict[str, Any], after: dict[str, Any]) -> list[str]:
    why: list[str] = []
    was, now = before["auth"], after.get("auth", "none")
    if now not in AUTH_ORDER or AUTH_ORDER.index(now) < AUTH_ORDER.index(was):
        why.append(f"sign-in {was} -> {now}")
    for kind in ("permissions", "roles", "guards", "checks"):
        held = set(after.get(kind, ()))
        for name in before.get(kind, ()):
            if name not in held and name.removesuffix(" (or api key)") not in held:
                why.append(f"{kind[:-1]} {name} is gone (now: {', '.join(sorted(held)) or 'none'})")
    return why


def too_few(inventory: dict[str, Any], owned: dict[str, Any], minimum: dict[str, int]) -> list[str]:
    """Kinds of entry the scan found suspiciously few of, Rust's share counted in."""
    found = {
        "routes": len({(r["method"], r["path"]) for r in (*inventory["routes"], *owned["routes"])}),
        "validation_rules": len({*inventory["validation_rules"], *owned["validation_rules"]}),
        "permissions": len(inventory["permissions"]),
    }
    return [
        f"the scan found only {found[kind]} {kind}, expected at least {least}: it no longer reads part of the tree "
        "(lower MINIMUM in scripts/route_inventory.py only if that many were really removed)"
        for kind, least in minimum.items()
        if found[kind] < least
    ]


def merged_for_write(old: dict[str, Any] | None, current: dict[str, Any], owned: dict[str, Any]) -> dict[str, Any]:
    """The next baseline: the current tree, plus what only Rust still serves."""
    if old is None:
        return current
    here = {(r["method"], r["path"]) for r in current["routes"]}
    rust = {(r["method"].upper(), r["path"]) for r in owned["routes"]} - here
    kept = [r for r in old["routes"] if (r["method"], r["path"]) in rust]
    rules = {*current["validation_rules"], *(set(old["validation_rules"]) & set(owned["validation_rules"]))}
    routes = sorted([*current["routes"], *kept], key=lambda r: (r["path"], r["method"]))
    return {**current, "routes": routes, "validation_rules": sorted(rules)}


def main(argv: list[str] | None = None) -> int:
    """Command line entry point."""
    parser = argparse.ArgumentParser(description="Inventory of backend routes, permissions and validation rules.")
    parser.add_argument("--write", action="store_true", help="accept the current state as the baseline")
    parser.add_argument("--json", action="store_true", help="print the current inventory in full")
    options = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    current, owned = build_inventory(), load_owned()
    if options.json:
        print(json.dumps(current, ensure_ascii=False, indent=1))
        return 0
    counts = ", ".join(f"{len(current[kind])} {kind.replace('_', ' ')}" for kind in MINIMUM)
    broken = [f"unresolved: {line}" for line in current["unresolved"]] + too_few(current, owned, MINIMUM)
    baseline = load_baseline() if BASELINE.is_file() else None
    if options.write:
        # The pinned handler checks cannot be written away: they are edited in this file.
        lost = [p for p in find_regressions(current, current, owned, HANDLER_CHECKS) if "check" in p]
        if broken or lost:
            print("\n".join([*broken, *lost, "The baseline was not written: resolve the lines above first."]))
            return 1
        text = render(compact(merged_for_write(baseline, current, owned)))
        BASELINE.write_text(text, encoding="utf-8", newline="\n")
        print(f"Wrote {BASELINE.relative_to(REPO_ROOT).as_posix()}: {counts}, {len(text.encode()) / 1e6:.2f} MB")
        return 0
    if baseline is None:
        print("There is no baseline yet; create it with --write.")
        return 1
    problems = broken + find_regressions(baseline, current, owned, HANDLER_CHECKS)
    known = {(r["method"], r["path"]) for r in baseline["routes"]}
    new = [r for r in current["routes"] if (r["method"], r["path"]) not in known]
    print("\n".join([*problems, f"{counts}, {len(new)} routes not in the baseline yet, {len(problems)} problems"]))
    if problems:
        print(HOW_TO_ACCEPT)
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
