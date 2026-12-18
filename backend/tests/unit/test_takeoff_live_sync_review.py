"""Review decisions and either document id reach the live-sync rooms."""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

import pytest


class _Repo:
    def __init__(self, row: Any) -> None:
        self.row = row

    async def get_by_id(self, _mid: uuid.UUID) -> Any:
        return self.row

    async def update_fields(self, _mid: uuid.UUID, **fields: object) -> None:
        for k, v in fields.items():
            setattr(self.row, k, v)


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["accept", "reject"])
async def test_review_bumps_version_and_publishes_update(action: str) -> None:
    from app.modules.takeoff.service import TakeoffService

    row = SimpleNamespace(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        document_id="doc-7",
        version=2,
        review_status="proposed",
        metadata_={},
        type="area",
        linked_boq_position_id=None,
    )
    svc = object.__new__(TakeoffService)
    svc.session = SimpleNamespace()
    svc.measurement_repo = _Repo(row)
    published: list[tuple[str, dict]] = []
    svc._publish_live = lambda name, **data: published.append((name, data))

    await svc.review_measurement(row.id, action=action, user_id="u1")

    assert row.version == 3
    assert published == [
        (
            "takeoff.measurement.updated",
            {
                "measurement_id": str(row.id),
                "project_id": str(row.project_id),
                "document_id": "doc-7",
                "version": 3,
            },
        )
    ]


class _Session:
    """Answers ``select(<model>.project_id)`` with a fixed map per model name."""

    def __init__(self, by_model: dict[str, Any]) -> None:
        self.by_model = by_model
        self.asked: list[str] = []

    async def execute(self, stmt: Any) -> Any:
        name = stmt.column_descriptions[0]["entity"].__name__
        self.asked.append(name)
        return SimpleNamespace(scalar_one_or_none=lambda: self.by_model.get(name))


@pytest.mark.asyncio
@pytest.mark.parametrize("entity_type", ["document", "takeoff_document"])
async def test_document_room_accepts_a_takeoff_upload_id_and_vice_versa(entity_type: str) -> None:
    """The viewer joins ``document`` with a takeoff upload id; that used to close with 1008."""
    from app.modules.collaboration_locks.router import _resolve_lock_entity_project_id

    pid = uuid.uuid4()
    for owner in ("Document", "TakeoffDocument"):
        sess = _Session({owner: pid})
        assert await _resolve_lock_entity_project_id(entity_type, uuid.uuid4(), sess) == pid

    assert await _resolve_lock_entity_project_id(entity_type, uuid.uuid4(), _Session({})) is None
