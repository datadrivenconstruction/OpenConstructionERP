"""A viewer on a project must not write design options or phone logs.

Both routers checked only project membership, which a viewer has. Every write
route now carries a registered permission that the viewer role lacks.
"""

from __future__ import annotations

import pytest
from fastapi.routing import APIRoute

from app.core.permissions import Role, permission_registry
from app.dependencies import RequirePermission
from app.modules.design_options import router as design_options_router
from app.modules.design_options.permissions import register_design_options_permissions
from app.modules.phonelog import router as phonelog_router
from app.modules.phonelog.permissions import register_phonelog_permissions

WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def _write_routes() -> list[tuple[str, APIRoute]]:
    routes = []
    for module, router in (("design_options", design_options_router.router), ("phonelog", phonelog_router.router)):
        for route in router.routes:
            if isinstance(route, APIRoute) and route.methods & WRITE_METHODS:
                routes.append((module, route))
    return routes


def _permission_of(route: APIRoute) -> str | None:
    for dep in route.dependencies:
        if isinstance(dep.dependency, RequirePermission):
            return dep.dependency.permission
    return None


@pytest.mark.tenant_isolation
@pytest.mark.parametrize(("module", "route"), _write_routes(), ids=lambda v: getattr(v, "path", v))
def test_every_write_route_requires_a_permission_a_viewer_lacks(module: str, route: APIRoute) -> None:
    register_design_options_permissions()
    register_phonelog_permissions()
    perm = _permission_of(route)
    assert perm is not None, f"{sorted(route.methods)} {route.path} only checks project membership"
    assert perm.startswith(f"{module}.")
    assert not permission_registry.role_has_permission(Role.VIEWER, perm)
    assert permission_registry.role_has_permission(Role.EDITOR, perm)


def test_both_modules_have_write_routes() -> None:
    modules = {module for module, _ in _write_routes()}
    assert modules == {"design_options", "phonelog"}
