"""LLM-spending agent routes count against the per-user AI rate limit.

Starting an agent run, a catalogue agent run, or asking the document assistant
costs model calls, so each carries the same per-user budget as the chat.
"""

from __future__ import annotations

import pytest

from app.dependencies import check_ai_rate_limit


def _route_dependencies(router, path: str, method: str) -> list:  # type: ignore[no-untyped-def]
    for route in router.routes:
        if getattr(route, "path", None) == path and method in getattr(route, "methods", set()):
            return [d.call for d in route.dependant.dependencies]
    raise AssertionError(f"route {method} {path} not found")


@pytest.mark.parametrize(
    ("module", "suffix", "method"),
    [
        ("app.modules.ai_agents.router", "/runs/", "POST"),
        ("app.modules.ai_agents.catalogue_router", "/catalogue/projects/{project_id}/agents/{agent_name}/run", "POST"),
        ("app.modules.doc_assistant.router", "/ask", "POST"),
        ("app.modules.doc_assistant.router", "/document-agent/ask", "POST"),
    ],
)
def test_llm_spending_routes_carry_the_ai_rate_limit(module: str, suffix: str, method: str) -> None:
    import importlib

    router = importlib.import_module(module).router
    paths = [r.path for r in router.routes if getattr(r, "path", "").endswith(suffix)]
    assert paths, f"no route ending in {suffix}"
    deps = _route_dependencies(router, paths[0], method)
    assert check_ai_rate_limit in deps
