"""Two devices opening the same day's diary at once: the loser gets 409, not a 500."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError

from app.modules.daily_diary.schemas import DailyDiaryCreate
from app.modules.daily_diary.service import DailyDiaryService


class _Session:
    rolled_back = False

    async def rollback(self) -> None:
        self.rolled_back = True


class _Repo:
    async def get_by_date_and_project(self, project_id: Any, diary_date: str) -> None:
        return None

    async def create(self, obj: Any) -> Any:
        raise IntegrityError("insert", {}, Exception("uq_oe_daily_diary_diary_project_date"))


@pytest.mark.asyncio
async def test_concurrent_create_returns_409() -> None:
    service = DailyDiaryService.__new__(DailyDiaryService)
    service.session = _Session()  # type: ignore[attr-defined]
    service.diary_repo = _Repo()  # type: ignore[attr-defined]

    async def _no_rules(*a: Any, **k: Any) -> None:
        return None

    service._check = _no_rules  # type: ignore[method-assign]
    from datetime import UTC, datetime

    data = DailyDiaryCreate(project_id=uuid.uuid4(), diary_date=datetime.now(UTC).strftime("%Y-%m-%d"))
    with pytest.raises(HTTPException) as exc:
        await service.create_diary(data, user_id="u")
    assert exc.value.status_code == 409
    assert service.session.rolled_back
