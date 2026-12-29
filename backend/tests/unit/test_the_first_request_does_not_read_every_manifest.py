# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Pack and module manifests are read at boot, and a failed read never stops the boot."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

import app.main as main
from app.core import regional_packs, solution_packages
from app.core.partner_pack import discovery
from app.main import warm_manifest_caches


def test_the_warm_up_fills_the_caches_the_first_page_reads(monkeypatch: pytest.MonkeyPatch) -> None:
    solution_packages.module_dependencies.cache_clear()
    regional_packs.pack_configs.cache_clear()
    discovery.reset_cache()

    warm_manifest_caches()

    assert solution_packages.module_dependencies.cache_info().currsize == 1
    assert regional_packs.pack_configs.cache_info().currsize == 1
    # The drop folder is still unread, so the pack list itself is not settled at boot.
    assert discovery.discover_packs.cache_info().currsize == 0
    monkeypatch.setattr(discovery, "_discover_filesystem_packs", lambda: pytest.fail("read again"))
    assert discovery.discover_packs()


def test_one_failing_step_does_not_stop_the_others(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken() -> None:
        raise OSError("unreadable")

    monkeypatch.setattr(discovery, "read_shipped_packs_ahead", broken)
    solution_packages.module_dependencies.cache_clear()

    assert warm_manifest_caches() >= 0
    assert solution_packages.module_dependencies.cache_info().currsize == 1


def _calls(node: ast.AST) -> set[str]:
    """What is awaited in ``node``, by its source text; nested functions run on their own terms."""
    found: set[str] = set()
    for child in ast.iter_child_nodes(node):
        if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda):
            continue
        if isinstance(child, ast.Await):
            found.add(ast.unparse(child.value))
        found |= _calls(child)
    return found


def test_startup_waits_for_the_warm_up() -> None:
    """Read from the source: a whole boot runs only in the api-smoke job, which checks the call itself."""
    tree = ast.parse(Path(main.__file__).read_text(encoding="utf-8"))
    functions = {node.name: node for node in ast.walk(tree) if isinstance(node, ast.AsyncFunctionDef)}
    startup = functions["_startup_impl"]
    guarded = [
        statement
        for statement in startup.body
        if isinstance(statement, ast.If) and "asyncio.to_thread(warm_manifest_caches)" in _calls(statement)
    ]
    assert [ast.unparse(statement.test) for statement in guarded] == ["not _fast_startup"]
    awaited = set().union(*(_calls(statement) for statement in guarded[0].body))
    assert {"warm_route_table(app)", "asyncio.to_thread(warm_manifest_caches)"} <= awaited
    # Both ways to boot run that sequence, and the application's startup event picks one of them.
    for name in ("_boot_inline", "_boot_behind_open_port"):
        assert "_startup_impl()" in _calls(functions[name])
    source = ast.unparse(functions["startup"])
    assert "_boot_inline()" in source
    assert "_boot_behind_open_port()" in source
