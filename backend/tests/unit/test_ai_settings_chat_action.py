"""Plain-language AI settings in the document chat: intent -> diff, confirm, permissions, undo."""

from __future__ import annotations

import uuid

import pytest

from app.modules.ai import assistant_settings as a
from app.modules.ai.permissions import register_ai_permissions
from app.modules.erp_chat.actions import _settings_intent as intent
from app.modules.erp_chat.actions.ai_settings_update import AISettingsUpdateSpec
from app.modules.erp_chat.actions.base import ActionContext, ActionPermissionError
from app.modules.takeoff.permissions import register_takeoff_permissions


def test_count_items_on_a_page_range_is_a_run() -> None:
    out = intent.parse("count all path lights on pages 3-5")
    assert out["target"] == "run"
    assert out["pages"] == [3, 4, 5]
    assert out["overrides"]["classes"] == {"path lights": {"geometry": "count"}}
    assert out["overrides"]["only"] == ["path lights"]


def test_depth_and_unit_for_one_item() -> None:
    out = intent.parse("pavers: use 8 in base depth, report in SF")
    assert out["overrides"]["classes"]["pavers"] == {"default_depth_m": 0.2032, "unit": "SF"}


def test_ignore_a_hatch() -> None:
    out = intent.parse("ignore the existing hardscape hatch")
    assert out["overrides"]["ignore_patterns"] == ["existing hardscape"]


def test_save_as_a_profile() -> None:
    out = intent.parse("save this as our landscape profile")
    assert out["target"] == "profile"
    assert out["save_as"] == "landscape"


def test_company_defaults_from_plain_words() -> None:
    out = intent.parse("takeoff instructions: quantities in SF/LF/CY/EA; strictness 80%")
    assert out["target"] == "company"
    assert out["company_patch"] == {
        "ai_takeoff.instructions+": "quantities in SF/LF/CY/EA",
        "ai_takeoff.min_confidence": 0.8,
    }


def test_words_without_a_setting_are_not_understood() -> None:
    assert intent.parse("what is the weather")["lines"] == []


class _Session:
    """Fails on any write, so a test proves the proposal stored nothing."""

    def add(self, obj):  # pragma: no cover
        raise AssertionError("no write before confirm")

    async def flush(self):  # pragma: no cover
        raise AssertionError("no write before confirm")


async def test_a_proposal_changes_nothing_until_confirmed(monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = a.defaults()
    saved: list = []

    async def _load(_s):
        return cfg

    async def _save(*_a, **_k):  # pragma: no cover
        saved.append(1)

    monkeypatch.setattr(a, "load", _load)
    monkeypatch.setattr(a, "save", _save)
    ctx = ActionContext(session=_Session(), user_id=uuid.uuid4(), role="admin")
    draft = await AISettingsUpdateSpec().build(ctx, {"request": "takeoff instructions: hardscape, softscape"})
    assert draft.payload["target"] == "company"
    assert any("ai_takeoff.instructions" in n.text for n in draft.notes)
    assert saved == []
    assert cfg == a.defaults()


def test_only_an_admin_may_change_company_defaults_or_profiles() -> None:
    register_ai_permissions()
    register_takeoff_permissions()
    spec = AISettingsUpdateSpec()
    editor = ActionContext(session=None, user_id=uuid.uuid4(), role="editor")  # type: ignore[arg-type]
    admin = ActionContext(session=None, user_id=uuid.uuid4(), role="admin")  # type: ignore[arg-type]
    for target in ("company", "profile"):
        assert not editor.can_apply(spec.permissions_for({"target": target}))
        with pytest.raises(ActionPermissionError):
            editor.require_permissions(spec.permissions_for({"target": target}))
        assert admin.can_apply(spec.permissions_for({"target": target}))
    assert editor.can_apply(spec.permissions_for({"target": "run"}))


async def test_undo_restores_the_previous_company_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    before = a.defaults()
    after = a.apply_patch(before, {"ai_takeoff.min_confidence": 0.8})
    store = {"cfg": after}

    async def _load(_s):
        return store["cfg"]

    async def _save(_s, cfg, **_k):
        store["cfg"] = cfg

    monkeypatch.setattr(a, "load", _load)
    monkeypatch.setattr(a, "save", _save)

    class _Action:
        payload = {"target": "company"}
        result = {"after_state": {"company": after, "previous": before}}

    ctx = ActionContext(session=None, user_id=uuid.uuid4(), role="admin")  # type: ignore[arg-type]
    await AISettingsUpdateSpec().revert(ctx, _Action())  # type: ignore[arg-type]
    assert store["cfg"] == before
