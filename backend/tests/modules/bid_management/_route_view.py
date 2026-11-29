# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Flat route lists that read the same on every FastAPI version.

Newer FastAPI keeps an included router as one lazy ``_IncludedRouter`` entry in
``routes``; ``iter_route_contexts`` expands it to the effective routes.
"""

from __future__ import annotations

from typing import Any


def flat_routes(routes: Any) -> list[Any]:
    """Effective routes with ``path``, ``methods`` and ``deprecated``; included routers expanded."""
    try:
        from fastapi.routing import iter_route_contexts
    except ImportError:
        return [r for r in routes if hasattr(r, "methods") and hasattr(r, "deprecated")]
    return [r for r in iter_route_contexts(list(routes)) if getattr(r, "methods", None) and hasattr(r, "deprecated")]


def route_class_name(route: Any) -> str:
    """Class name of the route as declared on its own router."""
    return type(getattr(route, "original_route", route)).__name__
