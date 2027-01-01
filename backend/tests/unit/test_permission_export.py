"""The exported permission matrix always describes the matrix in memory, or is not there."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from app.config import Settings
from app.core import permission_export, permission_overrides
from app.core.jwt_keys import key_id_for_secret
from app.core.permissions import PermissionRegistry, Role


@pytest.fixture
def registry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> PermissionRegistry:
    monkeypatch.setattr(permission_overrides, "_data_dir", lambda: tmp_path)
    monkeypatch.setattr(permission_overrides, "_seen_mtime_ns", None)
    monkeypatch.setattr(permission_export, "_registry", None)
    monkeypatch.setattr(permission_export, "_pending", False)
    monkeypatch.setattr(permission_export, "_registries", None)
    monkeypatch.setattr(permission_export, "_reading", None)
    monkeypatch.setattr(permission_export, "_rule_sets", [])
    registry = PermissionRegistry()
    registry.register_module_permissions("m", {"m.read": Role.VIEWER, "permissions.admin": Role.ADMIN})
    return registry


def install(registry: PermissionRegistry) -> None:
    permission_overrides.install_refresh(registry)
    permission_export.install(registry)


def exported() -> dict[str, Any]:
    return json.loads(permission_export.export_path().read_text(encoding="utf-8"))


def test_describes_the_running_server(registry: PermissionRegistry, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = Settings(
        jwt_secret="current-secret-0123456789-0123456789",
        jwt_previous_secrets="previous-secret-0123456789-0123456789",
        rls_enforce=True,
        demo_read_only=False,
        trusted_proxies="10.0.0.0/8",
    )
    monkeypatch.setattr("app.config.get_settings", lambda: settings)
    monkeypatch.delenv("OE_DEMO_MODE", raising=False)
    install(registry)
    content = exported()
    assert content.pop("fingerprint") == permission_export.running_fingerprint()
    storage = content["settings"].pop("storage")
    marker = Path(storage["data_dir"]) / permission_export.STORAGE_MARKER
    assert storage["marker"] == marker.read_text(encoding="ascii")
    assert storage["backend"] == "local"
    assert storage["data_dir"] in storage["roots"]
    assert content == {
        "version": 1,
        "app_version": settings.app_version,
        "overrides_mtime_ns": None,
        "permissions": {"m.read": "viewer", "permissions.admin": "admin"},
        "key_ids": [
            key_id_for_secret("current-secret-0123456789-0123456789"),
            key_id_for_secret("previous-secret-0123456789-0123456789"),
        ],
        "settings": {
            "jwt_algorithm": "HS256",
            "row_level_security": True,
            "demo_read_only": False,
            "trusted_proxies": "10.0.0.0/8",
            "heavy_disabled": False,
        },
        "registries": None,
        "active_pack": None,
        "rule_sets": [],
    }
    assert "secret" not in permission_export.export_path().read_text(encoding="utf-8")


def test_the_active_pack_is_told_with_the_registries(
    registry: PermissionRegistry, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core.partner_pack import discovery

    install(registry)
    monkeypatch.setattr(permission_export, "_registries", {"core/data": "abc"})
    for find, told in (
        (lambda: None, None),
        (lambda: SimpleNamespace(slug="oce-de"), "oce-de"),
        (lambda: 1 / 0, "?"),
    ):
        monkeypatch.setattr(discovery, "get_active_pack", find)
        before = permission_export.running_fingerprint()
        # Applying a pack and taking it off both end here.
        discovery.reset_cache()
        assert exported()["active_pack"] == told
        assert exported()["fingerprint"] == before


def test_a_rule_set_is_told_while_it_runs_as_shipped(
    registry: PermissionRegistry, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core.validation import front_rules
    from app.core.validation.engine import RuleRegistry

    rules = RuleRegistry()
    monkeypatch.setattr(front_rules, "rule_registry", rules)
    monkeypatch.setattr(permission_export, "_registries", {"core/data": "abc"})
    shipped = [type(rule) for rule in front_rules.shipped("accommodation")]

    class Stricter(shipped[0]):
        """A rule of a pack in place of the shipped one, under the same id."""

    class Added(shipped[0]):
        rule_id = "pack.added"

    def told() -> list[str]:
        assert permission_export.running_fingerprint() == exported()["fingerprint"]
        return exported()["rule_sets"]

    install(registry)
    assert told() == []
    for rule in shipped:
        rules.register(rule(), ["accommodation"])
    assert told() == ["accommodation"]
    for other in (Stricter, Added):
        rules.register(other(), ["accommodation"])
        assert told() == []
        rules.register(shipped[0](), ["accommodation"])
        rules._rule_sets["accommodation"] = [rule.rule_id for rule in shipped]
        assert told() == ["accommodation"]
    rules.get_rule(shipped[1].rule_id).enabled = False
    assert told() == []


def test_a_rule_set_of_several_files_is_compared_as_a_whole(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core.validation import front_rules
    from app.core.validation.engine import RuleRegistry

    shipped = [type(rule) for rule in front_rules.shipped("pay_application")]

    def told(classes: list[type], changed: int | None = None) -> bool:
        rules = RuleRegistry()
        monkeypatch.setattr(front_rules, "rule_registry", rules)
        for rule in classes:
            rules.register(rule(), ["pay_application"])
        if changed is not None:
            rules.get_rule(classes[changed].rule_id).enabled = False
        return "pay_application" in front_rules.as_shipped()

    assert told(shipped)
    first_of_each: dict[str, int] = {}
    for at, rule in enumerate(shipped):
        first_of_each.setdefault(rule.__module__, at)
    assert len(first_of_each) == 3
    for at in first_of_each.values():
        assert not told(shipped, changed=at)
    assert not told(shipped[1:] + shipped[:1])
    assert not told(shipped[:-1])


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


def test_the_registries_are_stated_once_a_front_server_has_asked(
    registry: PermissionRegistry, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("app.core.registry_export.digests", lambda: {"core/data": "abc"})
    install(registry)

    async def ask() -> None:
        before = permission_export.running_fingerprint()
        assert exported()["registries"] is None
        await permission_export._reading
        await asyncio.sleep(0)
        assert permission_export.running_fingerprint() != before

    asyncio.run(ask())
    assert exported()["registries"] == {"core/data": "abc"}
