"""The exported permission matrix always describes the matrix in memory, or is not there."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from app.config import get_settings
from app.core import permission_export, permission_overrides
from app.core.permissions import PermissionRegistry, Role


@pytest.fixture
def registry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> PermissionRegistry:
    monkeypatch.setattr(permission_overrides, "_data_dir", lambda: tmp_path)
    monkeypatch.setattr(permission_overrides, "_seen_mtime_ns", None)
    monkeypatch.setattr(permission_export, "_registry", None)
    monkeypatch.setattr(permission_export, "_pending", False)
    registry = PermissionRegistry()
    registry.register_module_permissions("m", {"m.read": Role.VIEWER, "permissions.admin": Role.ADMIN})
    return registry


def install(registry: PermissionRegistry) -> None:
    permission_overrides.install_refresh(registry)
    permission_export.install(registry)


def exported() -> dict[str, Any]:
    return json.loads(permission_export.export_path().read_text(encoding="utf-8"))


def test_names_the_version_and_the_roles(registry: PermissionRegistry) -> None:
    install(registry)
    content = exported()
    assert content.pop("fingerprint") == permission_export.running_fingerprint()
    assert content == {
        "version": 1,
        "app_version": get_settings().app_version,
        "overrides_mtime_ns": None,
        "permissions": {"m.read": "viewer", "permissions.admin": "admin"},
    }


def test_stored_overrides_are_applied_except_a_lowered_lockout(registry: PermissionRegistry, tmp_path: Path) -> None:
    stored = tmp_path / permission_overrides.OVERRIDES_FILENAME
    stored.write_text('{"m.read": "manager", "permissions.admin": "viewer"}', encoding="utf-8")
    install(registry)
    assert exported()["permissions"] == {"m.read": "manager", "permissions.admin": "admin"}
    assert exported()["overrides_mtime_ns"] == stored.stat().st_mtime_ns


def test_an_edit_made_elsewhere_is_exported_once_applied(registry: PermissionRegistry, tmp_path: Path) -> None:
    install(registry)
    stored = tmp_path / permission_overrides.OVERRIDES_FILENAME
    stored.write_text('{"m.read": "editor"}', encoding="utf-8")
    assert permission_overrides.refresh_if_changed(registry, force=True)
    assert exported()["permissions"]["m.read"] == "editor"
    assert exported()["overrides_mtime_ns"] == stored.stat().st_mtime_ns


def test_a_file_that_cannot_be_removed_does_not_pass_for_the_running_matrix(
    registry: PermissionRegistry, monkeypatch: pytest.MonkeyPatch
) -> None:
    install(registry)
    monkeypatch.setattr(permission_export, "discard", lambda: None)
    monkeypatch.setattr(permission_export, "write", lambda _registry: None)
    before = exported()["fingerprint"]
    registry.set_min_role("m.read", Role.MANAGER)
    assert exported()["fingerprint"] == before
    assert permission_export.running_fingerprint() != before


def test_a_module_that_leaves_takes_its_permissions_along(registry: PermissionRegistry) -> None:
    install(registry)
    registry.unregister_module_permissions("m")
    assert exported()["permissions"] == {}


def test_inside_the_server_the_file_is_gone_until_the_change_is_complete(registry: PermissionRegistry) -> None:
    install(registry)

    async def edit() -> None:
        registry.set_min_role("m.read", Role.MANAGER)
        assert not permission_export.export_path().exists()
        permission_overrides.record_permission_overrides({"m.read": Role.MANAGER})
        assert not permission_export.export_path().exists()
        await asyncio.sleep(0)

    asyncio.run(edit())
    assert exported()["permissions"]["m.read"] == "manager"
    assert exported()["overrides_mtime_ns"] == permission_overrides.applied_mtime_ns()
