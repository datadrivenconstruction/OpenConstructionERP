# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Mutating DWG routes must require a write permission matching their verb."""

from __future__ import annotations

from app.modules.dwg_takeoff.router import router


def _permission(path: str, method: str) -> str:
    for route in router.routes:
        if getattr(route, "path", "").endswith(path) and method in getattr(route, "methods", set()):
            for dep in route.dependant.dependencies:
                perm = getattr(dep.call, "permission", None) or getattr(dep.call, "_permission", None)
                if perm:
                    return perm
            for dep in route.dependant.dependencies:
                for cell in getattr(dep.call, "__closure__", None) or ():
                    if isinstance(cell.cell_contents, str) and cell.cell_contents.startswith("dwg_takeoff."):
                        return cell.cell_contents
    raise AssertionError(f"no permission dependency on {method} {path}")


def test_scale_edit_requires_update_permission() -> None:
    assert _permission("/drawings/{drawing_id}/scale/", "PATCH") == "dwg_takeoff.update"


def test_layer_edit_requires_update_permission() -> None:
    assert _permission("/drawings/{drawing_id}/layers", "PATCH") == "dwg_takeoff.update"
