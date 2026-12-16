"""Company behaviour of the document chat and the AI takeoff: settings, prompt, action gate."""

from __future__ import annotations

import pytest

from app.modules.ai import assistant_settings as a
from app.modules.erp_chat.prompts import company_prompt_block

TRADE = "hardscape, softscape, demolition; quantities in SF/LF/CY/EA"


def test_defaults_keep_every_action_and_require_calibration() -> None:
    cfg = a.normalize(None)
    assert cfg["document_chat"]["allowed_actions"] == "all"
    assert cfg["ai_takeoff"]["require_calibration"] is True
    assert cfg["ai_takeoff"]["label_tolerance_pct"] == 2.0
    assert a.validate(cfg) == []


def test_unknown_keys_are_dropped_and_bad_values_reported() -> None:
    cfg = a.normalize({"document_chat": {"temperature": 3, "allowed_actions": "everything", "secret": 1}, "other": {}})
    assert "secret" not in cfg["document_chat"]
    assert "other" not in cfg
    errors = a.validate(cfg)
    assert "document_chat.temperature_out_of_range" in errors
    assert "document_chat.allowed_actions_invalid" in errors


def test_company_instructions_reach_the_chat_prompt() -> None:
    cfg = a.apply_patch(a.defaults(), {"document_chat.instructions": TRADE})
    block = company_prompt_block(cfg)
    assert TRADE in block
    assert "Company instructions" in block


def test_takeoff_instructions_stay_out_of_the_chat_prompt() -> None:
    cfg = a.apply_patch(a.defaults(), {"ai_takeoff.instructions": "pavers 8 in base"})
    assert "pavers" not in company_prompt_block(cfg)
    assert "pavers" in a.instructions_block(cfg, "ai_takeoff")


@pytest.mark.parametrize(
    ("level", "action", "allowed"),
    [
        ("read_only", "takeoff.propose_shapes", False),
        ("read_only", "boq.add_position", False),
        ("measure", "takeoff.propose_shapes", True),
        ("measure", "boq.add_position", False),
        ("measure_and_boq", "boq.add_position", True),
        ("measure_and_boq", "task.create", False),
        ("all", "task.create", True),
        ("read_only", "ai_settings.update", True),
    ],
)
def test_the_allowed_level_gates_proposals(level: str, action: str, allowed: bool) -> None:
    cfg = a.apply_patch(a.defaults(), {"document_chat": {"allowed_actions": level}})
    assert a.action_allowed(cfg, action) is allowed


def test_read_only_tells_the_model_not_to_propose() -> None:
    cfg = a.apply_patch(a.defaults(), {"document_chat.allowed_actions": "read_only"})
    assert "do not call any propose_" in company_prompt_block(cfg)


def test_diff_lists_only_changed_fields() -> None:
    before = a.defaults()
    after = a.apply_patch(before, {"ai_takeoff.min_confidence": 0.8})
    assert a.diff(before, after) == [{"path": "ai_takeoff.min_confidence", "before": 0.7, "after": 0.8}]


async def test_a_disallowed_action_is_refused_before_anything_is_stored(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.modules.erp_chat.actions.base import ActionPermissionError
    from app.modules.erp_chat.actions.service import ChatActionService

    cfg = a.apply_patch(a.defaults(), {"document_chat.allowed_actions": "read_only"})

    async def _load(_session):
        return cfg

    monkeypatch.setattr(a, "load", _load)

    class _Session:
        added: list = []

        def add(self, obj):  # pragma: no cover - must not be reached
            self.added.append(obj)

    session = _Session()
    with pytest.raises(ActionPermissionError) as exc:
        await ChatActionService(session).propose(
            tool_name="propose_add_boq_position", args={}, user_id="00000000-0000-0000-0000-000000000001"
        )
    assert exc.value.code == "action_disallowed_by_company"
    assert session.added == []
