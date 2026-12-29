"""Reading the sidebar preferences tolerates whatever an older record holds."""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

import pytest

from app.modules.users.router import get_sidebar_preferences


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("stored", "hidden"),
    [(None, []), ("boq", []), ({"boq": True}, []), (["boq", " ", 5, None, "schedule"], ["boq", "schedule"])],
)
async def test_only_a_list_of_names_counts(stored: Any, hidden: list[str]) -> None:
    async def get_user(_user_id: uuid.UUID) -> SimpleNamespace:
        return SimpleNamespace(metadata_={"sidebar_hidden_modules": stored})

    answer = await get_sidebar_preferences(str(uuid.uuid4()), SimpleNamespace(get_user=get_user))
    assert answer.hidden_modules == hidden
