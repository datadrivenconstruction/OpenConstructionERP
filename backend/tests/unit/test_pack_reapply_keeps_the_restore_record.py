"""Re-applying or switching packs keeps what un-apply has to restore.

The applied-pack state file is the only record of the modules an apply hid and
of the projects it scoped. A second apply used to overwrite it: re-applying the
same pack without confirming the disables recorded no hidden modules, so
un-apply left them off for good, and switching to another pack left the first
pack's projects tagged, hidden under every later pack.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from app.core.partner_pack import apply as apply_mod


class _Harness:
    def __init__(self, monkeypatch: pytest.MonkeyPatch, *, disabled: set[str] | None = None) -> None:
        self.state: Any = None
        self.disabled: set[str] = set(disabled or ())
        self.untagged: list[str] = []
        self.enable_calls: list[str] = []
        mp = monkeypatch
        mp.setattr(apply_mod, "load_applied_state", lambda: self.state)
        mp.setattr(apply_mod, "save_applied_state", self._save)
        mp.setattr(apply_mod, "clear_applied_state", self._clear)
        mp.setattr(apply_mod, "reset_cache", lambda: None)
        mp.setattr(apply_mod, "get_pack_by_slug", self._pack)
        mp.setattr(apply_mod, "_plan", self._plan)
        mp.setattr(apply_mod, "_untag_pack_projects", self._untag)
        mp.setattr(apply_mod.module_loader, "is_enabled", lambda name: name not in self.disabled)
        mp.setattr(apply_mod.module_loader, "disable_module", self._disable)
        mp.setattr(apply_mod.module_loader, "enable_module", self._enable)

    def _save(self, state: Any) -> None:
        self.state = state

    def _clear(self) -> None:
        self.state = None

    @staticmethod
    def _pack(slug: str) -> Any:
        return SimpleNamespace(slug=slug, pack_version="1.0.0", to_public_dict=lambda: {"slug": slug})

    @staticmethod
    def _plan(m: Any, **_: Any) -> dict[str, Any]:
        hidden = {"pack-a": ["bim_viewer"], "pack-b": ["carbon"]}[m.slug]
        return {
            "modules_to_enable": [],
            "modules_to_disable": hidden,
            "rule_sets_pending_modules": [],
            "warnings": [],
        }

    async def _untag(self, slug: str) -> int:
        self.untagged.append(slug)
        return 1

    async def _disable(self, name: str, app: Any) -> dict[str, Any]:
        self.disabled.add(name)
        return {}

    async def _enable(self, name: str, app: Any) -> dict[str, Any]:
        self.disabled.discard(name)
        self.enable_calls.append(name)
        return {}


_APP: Any = object()


@pytest.mark.asyncio
async def test_reapply_without_confirm_keeps_the_hidden_modules_on_record(monkeypatch: pytest.MonkeyPatch) -> None:
    h = _Harness(monkeypatch)
    await apply_mod.apply_pack("pack-a", confirm_disables=True, install_demo=False, app=_APP)
    await apply_mod.apply_pack("pack-a", confirm_disables=False, install_demo=False, app=_APP)
    assert h.state.effects["modules_disabled"] == ["bim_viewer"]

    result = await apply_mod.unapply(app=_APP)
    assert result["restored_modules"] == ["bim_viewer"]
    assert "bim_viewer" not in h.disabled


@pytest.mark.asyncio
async def test_reapply_with_confirm_does_not_lose_or_duplicate_the_record(monkeypatch: pytest.MonkeyPatch) -> None:
    h = _Harness(monkeypatch)
    await apply_mod.apply_pack("pack-a", confirm_disables=True, install_demo=False, app=_APP)
    await apply_mod.apply_pack("pack-a", confirm_disables=True, install_demo=False, app=_APP)
    assert h.state.effects["modules_disabled"] == ["bim_viewer"]
    assert h.untagged == []  # same pack: its projects stay scoped


@pytest.mark.asyncio
async def test_a_module_the_user_had_switched_off_stays_off_after_unapply(monkeypatch: pytest.MonkeyPatch) -> None:
    h = _Harness(monkeypatch, disabled={"bim_viewer"})
    await apply_mod.apply_pack("pack-a", confirm_disables=True, install_demo=False, app=_APP)
    assert h.state.effects["modules_disabled"] == []

    await apply_mod.unapply(app=_APP)
    assert "bim_viewer" in h.disabled
    assert h.enable_calls == []


@pytest.mark.asyncio
async def test_switching_packs_releases_the_first_packs_projects_and_modules(monkeypatch: pytest.MonkeyPatch) -> None:
    h = _Harness(monkeypatch)
    await apply_mod.apply_pack("pack-a", confirm_disables=True, install_demo=False, app=_APP)
    await apply_mod.apply_pack("pack-b", confirm_disables=True, install_demo=False, app=_APP)
    assert h.untagged == ["pack-a"]
    assert h.state.slug == "pack-b"
    assert h.state.effects["modules_disabled"] == ["bim_viewer", "carbon"]

    result = await apply_mod.unapply(app=_APP)
    assert sorted(result["restored_modules"]) == ["bim_viewer", "carbon"]
    assert h.untagged == ["pack-a", "pack-b"]
    assert h.disabled == set()
