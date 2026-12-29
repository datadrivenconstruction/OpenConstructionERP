# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
"""No route, access requirement or validation rule disappears unnoticed.

``scripts/route_inventory.py`` reads the source and lists every route with what
it demands of the caller, and every validation rule. The committed baseline is
what was there when somebody last looked. A route may move to Rust, which then
declares it in ``rust/owned_routes.json``; it may not simply stop existing.

The scan is a small evaluator, so it can be wrong in two ways that both look
like success: it can read less than it should, and it can read a requirement
that is not there. The invented trees below cover the first per case, the floor
on the number of entries covers it for the real tree, and the last test, which
runs on CI only, compares the scan with the route table of the real application.
"""

from __future__ import annotations

import importlib
import importlib.util
import json
import os
import re
import sys
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPTS = REPO_ROOT / "scripts"


def _load_script(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(f"_parity_{name}", SCRIPTS / f"{name}.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # dataclasses resolve their annotations through sys.modules.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


inventory = _load_script("route_inventory")


# --- An invented application -------------------------------------------------

_TREE = {
    "app/dependencies.py": """
from typing import Annotated
from fastapi import Depends
async def get_current_user_payload(): ...
async def get_optional_user_payload(): ...
async def get_current_user_id(payload: Annotated[dict, Depends(get_current_user_payload)]): ...
class RequirePermission:
    def __init__(self, permission: str) -> None:
        self.permission = permission
class RequireRole:
    def __init__(self, required: str) -> None:
        self.required = required
CurrentUserId = Annotated[str, Depends(get_current_user_id)]
OptionalUser = Annotated[dict | None, Depends(get_optional_user_payload)]
""",
    "app/core/permissions.py": """
from enum import StrEnum
class Role(StrEnum):
    VIEWER = "viewer"
    EDITOR = "editor"
ROLE_HIERARCHY = {Role.VIEWER: 0, Role.EDITOR: 1}
class PermissionRegistry:
    def register_module_permissions(self, module_name, permissions): ...
permission_registry = PermissionRegistry()
def register_core_permissions():
    permission_registry.register_module_permissions("core", {"core.read": Role.VIEWER})
""",
    "app/core/validation/engine.py": """
class RuleRegistry:
    def register(self, rule, rule_sets=None): ...
rule_registry = RuleRegistry()
class ValidationRule: ...
""",
    "app/core/validation/rules/__init__.py": """
from app.core.validation.engine import ValidationRule, rule_registry
class Total(ValidationRule):
    rule_id = "core.total"
def register_builtin_rules():
    for rule, sets in [(Total(), ["core"])]:
        rule_registry.register(rule, sets)
""",
    "app/main.py": """
from fastapi import FastAPI
def create_app():
    app = FastAPI()
    @app.get("/api/health")
    async def health(): ...
    async def startup():
        await module_loader.load_all(app)
    return app
""",
    "app/modules/site_log/manifest.py": 'manifest = ModuleManifest(name="oe_site_log")\n',
    "app/modules/site_log/__init__.py": """
async def on_startup():
    from app.modules.site_log.permissions import register_site_log_permissions
    from app.modules.site_log.validators import register_site_log_rules
    register_site_log_permissions()
    register_site_log_rules()
""",
    "app/modules/site_log/permissions.py": """
from app.core.permissions import Role, permission_registry
def register_site_log_permissions():
    permission_registry.register_module_permissions("site_log", {"site_log.write": Role.EDITOR})
""",
    "app/modules/site_log/validators.py": """
from app.core.validation.engine import ValidationRule, rule_registry
class Dated(ValidationRule):
    rule_id = "site_log.dated"
class Signed(ValidationRule):
    rule_id = "site_log.signed"
RULES = (Dated, Signed)
def register_site_log_rules():
    for rule_class in RULES:
        rule_registry.register(rule_class(), ["site_log"])
""",
    "app/modules/site_log/router.py": """
from fastapi import APIRouter, Depends
from app.dependencies import CurrentUserId, RequirePermission, RequireRole
router = APIRouter()
_BASE = "/entries"
@router.get(f"{_BASE}/")
async def list_entries(user_id: CurrentUserId) -> list[dict]: ...
@router.post(f"{_BASE}/", status_code=201, dependencies=[Depends(RequirePermission("site_log.write"))])
async def add_entry(): ...
@router.delete("/entries/{entry_id}")
async def drop_entry(_: None = Depends(RequireRole("editor"))): ...
@router.post("/reset")
async def reset(token: str):
    check_token(token)
""",
}

_ROUTER = "app/modules/site_log/router.py"
_CHECKS = {"POST /api/v1/site-log/reset": ("check_token",)}


def _scan(root: Path, *edits: tuple[str, str, str]) -> dict[str, Any]:
    """Write the invented tree with some text replaced, and scan it."""
    files = dict(_TREE)
    for name, old, new in edits:
        assert old in files[name], f"{old!r} is not in {name}"
        files[name] = files[name].replace(old, new)
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return inventory.build_inventory(root)


@pytest.fixture
def before(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    monkeypatch.setattr(inventory, "HANDLER_CHECKS", _CHECKS)
    return _scan(tmp_path / "before")


def _by_key(found: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {f"{r['method']} {r['path']}": r for r in found["routes"]}


def test_the_scan_reads_routes_requirements_and_rules(before: dict[str, Any]) -> None:
    routes = _by_key(before)
    assert before["unresolved"] == []
    assert len(routes) == 1 + 2 * 4, "the module is served under site-log and under site_log"
    assert routes["GET /api/health"]["auth"] == "none"
    assert routes["GET /api/v1/site-log/entries/"]["auth"] == "required"
    added = routes["POST /api/v1/site_log/entries/"]
    assert (added["permissions"], added["status"], added["module"]) == (["site_log.write"], 201, "site_log")
    assert routes["DELETE /api/v1/site-log/entries/{entry_id}"]["roles"] == ["editor"]
    assert routes["POST /api/v1/site-log/reset"]["checks"] == ["check_token"]
    assert before["validation_rules"] == ["core.total", "site_log.dated", "site_log.signed"]
    assert before["permissions"] == {"core.read": "viewer", "site_log.write": "editor"}


def test_an_unchanged_tree_has_no_regressions(before: dict[str, Any]) -> None:
    assert inventory.find_regressions(before, before, handler_checks=_CHECKS) == []


@pytest.mark.parametrize(
    ("edit", "expected"),
    [
        pytest.param(
            (_ROUTER, '@router.delete("/entries/{entry_id}")\n', ""),
            "route lost: DELETE /api/v1/site-log/entries/{entry_id} ",
            id="a route is gone",
        ),
        pytest.param(
            (_ROUTER, "user_id: CurrentUserId", ""),
            "weaker in Python: GET /api/v1/site-log/entries/: sign-in required -> none",
            id="sign-in is gone",
        ),
        pytest.param(
            (_ROUTER, 'RequirePermission("site_log.write")', "get_current_user_id"),
            "weaker in Python: POST /api/v1/site-log/entries/: permission site_log.write is gone",
            id="a permission is gone",
        ),
        pytest.param(
            (_ROUTER, 'RequirePermission("site_log.write")', 'RequirePermission("core.read")'),
            "permission site_log.write is gone (now: core.read)",
            id="a permission is replaced",
        ),
        pytest.param(
            (_ROUTER, 'RequireRole("editor")', 'RequireRole("viewer")'),
            "role editor is gone (now: viewer)",
            id="a role is lowered",
        ),
        pytest.param(
            ("app/modules/site_log/permissions.py", "Role.EDITOR", "Role.VIEWER"),
            "permission opened to a lower role: site_log.write: editor -> viewer",
            id="a permission is opened to a lower role",
        ),
        pytest.param(
            ("app/modules/site_log/validators.py", "RULES = (Dated, Signed)", "RULES = (Dated,)"),
            "validation rule lost: site_log.signed",
            id="a rule is no longer registered",
        ),
        pytest.param(
            (_ROUTER, "    check_token(token)", "    # check_token(token)\n    return None"),
            "check gone from the Python handler: POST /api/v1/site-log/reset: check_token",
            id="a check in the handler body is commented out",
        ),
    ],
)
def test_each_loss_is_named(before: dict[str, Any], tmp_path: Path, edit: tuple[str, str, str], expected: str) -> None:
    edits = [edit]
    if edit[2] == "get_current_user_id":
        edits.append((_ROUTER, "import CurrentUserId", "import get_current_user_id, CurrentUserId"))
    after = _scan(tmp_path / "after", *edits)
    assert after["unresolved"] == []
    problems = inventory.find_regressions(before, after, handler_checks=_CHECKS)
    assert any(expected in line for line in problems), problems


def test_a_new_route_and_a_stricter_one_are_no_regression(before: dict[str, Any], tmp_path: Path) -> None:
    after = _scan(
        tmp_path / "after",
        (_ROUTER, '@router.post("/reset")', '@router.get("/new")\nasync def new(): ...\n@router.post("/reset")'),
        (_ROUTER, "async def reset(token: str)", "async def reset(token: str, user_id: CurrentUserId)"),
    )
    assert len(after["routes"]) == len(before["routes"]) + 2
    assert inventory.find_regressions(before, after, handler_checks=_CHECKS) == []


def _owned(before: dict[str, Any], **changes: Any) -> dict[str, Any]:
    gone = [r for r in before["routes"] if r["path"].endswith(("/entries/{entry_id}", "/reset"))]
    return {"routes": [{**r, **changes} for r in gone], "validation_rules": ["site_log.signed"]}


def test_rust_may_take_a_route_over_but_not_weaken_it(before: dict[str, Any], tmp_path: Path) -> None:
    after = _scan(
        tmp_path / "after",
        (_ROUTER, '@router.delete("/entries/{entry_id}")\n', ""),
        (_ROUTER, '@router.post("/reset")\n', ""),
        ("app/modules/site_log/validators.py", "RULES = (Dated, Signed)", "RULES = (Dated,)"),
    )
    assert len(inventory.find_regressions(before, after, handler_checks=_CHECKS)) >= 5
    assert inventory.find_regressions(before, after, _owned(before), _CHECKS) == []
    weak = inventory.find_regressions(before, after, _owned(before, auth="optional", roles=[], checks=[]), _CHECKS)
    label = "DELETE /api/v1/site-log/entries/{entry_id}"
    assert f"weaker in Rust: {label}: sign-in required -> optional" in weak
    assert f"weaker in Rust: {label}: role editor is gone (now: none)" in weak
    assert "check gone from the Rust handler: POST /api/v1/site-log/reset: check_token" in weak


def test_a_new_baseline_keeps_what_only_rust_serves(before: dict[str, Any], tmp_path: Path) -> None:
    after = _scan(tmp_path / "after", (_ROUTER, '@router.delete("/entries/{entry_id}")\n', ""))
    merged = inventory.merged_for_write(before, after, _owned(before))
    assert _by_key(merged).keys() == _by_key(before).keys()
    without = inventory.merged_for_write(before, after, {"routes": [], "validation_rules": []})
    assert _by_key(without).keys() == _by_key(after).keys()


def test_what_the_scan_cannot_follow_is_reported(tmp_path: Path) -> None:
    after = _scan(tmp_path, (_ROUTER, '_BASE = "/entries"', "_BASE = compute()"))
    assert after["unresolved"]


def test_too_few_entries_are_reported_and_rust_routes_count(before: dict[str, Any]) -> None:
    nothing: dict[str, Any] = {"routes": [], "validation_rules": []}
    assert inventory.too_few(before, nothing, {"routes": 9, "validation_rules": 3, "permissions": 2}) == []
    found = inventory.too_few(before, nothing, {"routes": 10, "validation_rules": 4, "permissions": 3})
    assert re.findall(r"found only \d+ (\w+)", "\n".join(found)) == ["routes", "validation_rules", "permissions"]
    elsewhere = {"routes": [{"method": "GET", "path": "/api/v1/other"}], "validation_rules": []}
    assert inventory.too_few(before, elsewhere, {"routes": 10}) == []


def test_mirrored_prefixes_are_left_out_and_put_back(before: dict[str, Any]) -> None:
    small = json.loads(inventory.render(inventory.compact(before)))
    assert small["mirrors"] == ["/api/v1/site_log"]
    assert len(small["routes"]) == 1 + 4
    assert inventory.expand(small)["routes"] == before["routes"]


def test_a_prefix_that_differs_from_its_mirror_is_stored_in_full(before: dict[str, Any]) -> None:
    odd = {**before, "routes": [dict(r) for r in before["routes"]]}
    next(r for r in odd["routes"] if r["path"] == "/api/v1/site_log/reset")["auth"] = "required"
    small = inventory.compact(odd)
    assert small["mirrors"] == []
    assert inventory.expand(small)["routes"] == odd["routes"]


# --- The real tree -----------------------------------------------------------


@pytest.fixture(scope="module")
def current() -> dict[str, Any]:
    return inventory.build_inventory()


def _report(problems: list[str]) -> str:
    shown = problems[:40]
    more = [f"... and {len(problems) - len(shown)} more"] if len(problems) > len(shown) else []
    return "\n".join([*shown, *more, inventory.HOW_TO_ACCEPT])


def test_the_scan_followed_everything_it_met(current: dict[str, Any]) -> None:
    assert current["unresolved"] == [], (
        "scripts/route_inventory.py could not follow these places, so their routes, permissions or rules are "
        "unguarded. Write them in a form it reads, or teach it the new one:\n" + "\n".join(current["unresolved"])
    )


def test_the_scan_found_a_plausible_number_of_entries(current: dict[str, Any]) -> None:
    problems = inventory.too_few(current, inventory.load_owned(), inventory.MINIMUM)
    assert not problems, "\n".join(problems)


def test_nothing_in_the_baseline_was_lost_or_weakened(current: dict[str, Any]) -> None:
    problems = inventory.find_regressions(
        inventory.load_baseline(), current, inventory.load_owned(), inventory.HANDLER_CHECKS
    )
    assert not problems, _report(problems)


def test_the_real_inventory_survives_the_compact_form(current: dict[str, Any]) -> None:
    small = json.loads(inventory.render(inventory.compact(current)))
    assert len(small["mirrors"]) > 100
    assert inventory.expand(small)["routes"] == current["routes"]


# --- The scan against the real application ------------------------------------


def _walk(routes: Any, prefix: str = "", outer: tuple[Any, ...] = ()) -> Iterator[tuple[str, Any, tuple[Any, ...]]]:
    """``served_routes`` plus the dependencies that sit on the includes instead of on the route."""
    for entry in routes:
        inner = getattr(entry, "original_router", None)
        if inner is not None:
            context = entry.include_context
            yield from _walk(inner.routes, prefix + context.prefix, (*outer, *context.dependencies))
        elif isinstance(getattr(entry, "path", None), str):
            yield prefix + entry.path, entry, outer


def _calls(dependant: Any) -> Iterator[Any]:
    for sub in dependant.dependencies:
        yield sub.call
        yield from _calls(sub)


def _real_application() -> Any:
    """The application with every router its startup mounts, built without starting it."""
    from app.core.module_loader import ModuleLoader
    from app.main import create_app

    app = create_app()
    loader = ModuleLoader()
    loader.discover()
    for name in loader.resolve_order():
        directory = name.removeprefix("oe_")
        package = f"app.modules.{directory}.router"
        try:
            router = getattr(importlib.import_module(package), "router", None)
        except ModuleNotFoundError as exc:
            if exc.name != package:
                raise
            continue
        if router is not None:
            for prefix in dict.fromkeys((directory.replace("_", "-"), directory)):
                app.include_router(router, prefix=f"/api/v1/{prefix}")
    mounts = _load_script("check_frontend_api_routes")._lifespan_mounts(REPO_ROOT / "backend" / "app" / "main.py")
    for module, attribute, prefix in mounts:
        app.include_router(getattr(importlib.import_module(module), attribute), prefix=prefix)
    return app


@pytest.mark.skipif(not os.environ.get("CI"), reason="imports every module of the application; runs on CI")
def test_the_scan_agrees_with_the_real_route_table(current: dict[str, Any]) -> None:
    from fastapi.dependencies.utils import get_dependant

    from app import dependencies as deps

    real: dict[str, tuple[Any, ...]] = {}
    for path, route, outer in _walk(_real_application().routes):
        dependant = getattr(route, "dependant", None)
        methods = set(getattr(route, "methods", None) or ())
        if dependant is None:
            # A plain Starlette route adds HEAD to every GET; mounts have no methods at all.
            real.update({f"{method} {path}": () for method in methods - {"HEAD"}})
            continue
        calls = [*_calls(dependant)]
        for extra in outer:
            calls += [extra.dependency, *_calls(get_dependant(path="/", call=extra.dependency))]
        either = {c.permission for c in calls if isinstance(c, deps.RequirePermissionOrApiKey)}
        needs = (
            sorted(
                {c.permission for c in calls if isinstance(c, deps.RequirePermission)}
                | {f"{name} (or api key)" for name in either}
            ),
            sorted({c.required for c in calls if isinstance(c, deps.RequireRole)}),
            deps.get_current_user_payload in calls,
            getattr(route, "status_code", None) or 200,
        )
        for method in methods or {"WEBSOCKET"}:
            real.setdefault(f"{method} {path}", needs)

    scanned = {
        key: (r.get("permissions", []), r.get("roles", []), r["auth"] == "required", r["status"])
        for key, r in _by_key(current).items()
    }
    assert len(real) > 10_000, f"only {len(real)} routes on the application"
    assert sorted(real.keys() - scanned.keys()) == [], "served by the application, not seen by the scan"
    assert sorted(scanned.keys() - real.keys()) == [], "seen by the scan, not served by the application"
    differing = [f"{k}: real {real[k]}, scan {scanned[k]}" for k in sorted(real) if real[k] and real[k] != scanned[k]]
    assert not differing, f"{len(differing)} routes differ\n" + "\n".join(differing[:40])
