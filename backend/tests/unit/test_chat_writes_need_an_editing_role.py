"""A viewer holds boq.update on purpose (issue #101), but a chat write needs an editing role on top."""

from __future__ import annotations

import uuid

import pytest

from app.modules.erp_chat.actions.base import ActionContext, ActionPermissionError


@pytest.fixture(autouse=True)
def _everyone_holds_the_module_permission(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ActionContext, "has_permission", lambda self, permission: permission != "system.never_granted")


def _ctx(role: str) -> ActionContext:
    return ActionContext(session=None, user_id=uuid.uuid4(), role=role)  # type: ignore[arg-type]


def test_viewer_with_the_module_permission_cannot_apply() -> None:
    ctx = _ctx("viewer")
    assert ctx.has_permission("boq.update")
    assert not ctx.can_apply(("boq.update",))
    with pytest.raises(ActionPermissionError):
        ctx.require_permissions(("boq.update",))


@pytest.mark.parametrize("role", ["editor", "manager", "admin"])
def test_editing_roles_apply_with_the_module_permission(role: str) -> None:
    ctx = _ctx(role)
    assert ctx.can_apply(("boq.update",))
    ctx.require_permissions(("boq.update",))


def test_an_editor_without_the_permission_is_still_refused() -> None:
    assert not _ctx("editor").can_apply(("system.never_granted",))
