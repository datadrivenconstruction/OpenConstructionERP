"""A viewer on a project must not write through routes that only check project access.

These routers checked only project membership, which a viewer has. Every write
route now carries a registered permission that the viewer role lacks; the few
POST routes that only read or compute stay open and are listed here.
"""

from __future__ import annotations

import pytest
from fastapi.routing import APIRoute

from app.core.permissions import Role, permission_registry
from app.dependencies import RequirePermission
from app.modules.design_options import router as design_options_router
from app.modules.design_options.permissions import register_design_options_permissions
from app.modules.formwork import router as formwork_router
from app.modules.match_elements import router as match_elements_router
from app.modules.match_elements.permissions import register_match_elements_permissions
from app.modules.phonelog import router as phonelog_router
from app.modules.phonelog.permissions import register_phonelog_permissions

WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}

#: POST routes that read or compute and write nothing a viewer could not see.
READ_ONLY_POSTS = {
    "compare_systems",
    "validate_assignment",
    "validate_project",
    "touch_session",
    "lookup_templates",
    "suggest_symbols",
}

ROUTERS = {
    "design_options": design_options_router.router,
    "formwork": formwork_router.router,
    "match_elements": match_elements_router.router,
    "phonelog": phonelog_router.router,
}


def _write_routes() -> list[tuple[str, APIRoute]]:
    routes = []
    for module, router in ROUTERS.items():
        for route in router.routes:
            if not isinstance(route, APIRoute) or route.endpoint.__name__ in READ_ONLY_POSTS:
                continue
            if route.methods & WRITE_METHODS:
                routes.append((module, route))
    return routes


def _permission_of(route: APIRoute) -> str | None:
    for dep in route.dependant.dependencies:
        if isinstance(dep.call, RequirePermission):
            return dep.call.permission
    return None


@pytest.mark.tenant_isolation
@pytest.mark.parametrize(("module", "route"), _write_routes(), ids=lambda v: getattr(v, "path", v))
def test_every_write_route_requires_a_permission_a_viewer_lacks(module: str, route: APIRoute) -> None:
    register_design_options_permissions()
    register_match_elements_permissions()
    register_phonelog_permissions()
    perm = _permission_of(route)
    assert perm is not None, f"{sorted(route.methods)} {route.path} only checks project membership"
    assert perm.startswith(f"{module}.")
    assert not permission_registry.role_has_permission(Role.VIEWER, perm)
    if perm.rsplit(".", 1)[-1] in {"create", "update", "delete"}:
        assert permission_registry.role_has_permission(Role.EDITOR, perm)


def test_every_module_has_write_routes() -> None:
    modules = {module for module, _ in _write_routes()}
    assert modules == set(ROUTERS)
