# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Pack and module manifests are read at boot, and a failed read never stops the boot."""

from __future__ import annotations

import pytest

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
