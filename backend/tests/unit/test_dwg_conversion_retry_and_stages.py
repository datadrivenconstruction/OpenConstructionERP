"""A failed DWG conversion can be retried from the stored file, and each stage is reported."""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException

from app.modules.dwg_takeoff import service as svc
from app.modules.dwg_takeoff.service import DwgTakeoffService


class _Repo:
    def __init__(self, drawing: Any) -> None:
        self.drawing = drawing
        self.updates: list[dict[str, Any]] = []

    async def get_by_id(self, _id: uuid.UUID) -> Any:
        return self.drawing

    async def update_fields(self, _id: uuid.UUID, **fields: Any) -> None:
        self.updates.append(fields)
        for key, value in fields.items():
            setattr(self.drawing, "metadata_" if key == "metadata_" else key, value)


class _Session:
    commits = 0

    async def commit(self) -> None:
        self.commits += 1

    async def refresh(self, _obj: Any) -> None:
        return None


def _service(drawing: Any, view_status: str) -> DwgTakeoffService:
    service = DwgTakeoffService.__new__(DwgTakeoffService)
    service.drawing_repo = _Repo(drawing)  # type: ignore[attr-defined]
    service.session = _Session()  # type: ignore[attr-defined]

    async def _view(_id: uuid.UUID) -> tuple[Any, None, str, None]:
        return drawing, None, view_status, None

    service.get_drawing_with_view_status = _view  # type: ignore[method-assign]
    return service


def _failed_drawing(path: str, fmt: str = "dwg") -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.uuid4(),
        file_path=path,
        file_format=fmt,
        status="error",
        error_message="DWG conversion timed out",
        conversion_heartbeat_at=None,
        metadata_={
            "error_code": "convert_timeout",
            "conversion_stage": "converting",
            "conversion_started_at": "2026-01-01T00:00:00+00:00",
            "keep": "me",
        },
    )


@pytest.mark.asyncio
async def test_retry_resets_the_failure_and_starts_the_conversion_again(tmp_path, monkeypatch) -> None:
    stored = tmp_path / "plan.dwg"
    stored.write_bytes(b"AC1032")
    drawing = _failed_drawing(str(stored))
    spawned: list[tuple[uuid.UUID, str]] = []
    monkeypatch.setattr(svc, "_spawn_dwg_conversion", lambda i, p: spawned.append((i, p)))

    await _service(drawing, "error").retry_conversion(drawing.id)

    assert drawing.status == "uploaded"
    assert drawing.error_message is None
    assert drawing.metadata_ == {"keep": "me"}
    assert spawned == [(drawing.id, str(stored))]


@pytest.mark.asyncio
async def test_retry_is_refused_for_a_drawing_that_did_not_fail(tmp_path) -> None:
    stored = tmp_path / "plan.dwg"
    stored.write_bytes(b"AC1032")
    drawing = _failed_drawing(str(stored))
    with pytest.raises(HTTPException) as exc:
        await _service(drawing, "ready").retry_conversion(drawing.id)
    assert exc.value.status_code == 409
    assert drawing.status == "error"


@pytest.mark.asyncio
async def test_retry_reports_a_missing_stored_file(tmp_path) -> None:
    drawing = _failed_drawing(str(tmp_path / "gone.dwg"))
    with pytest.raises(HTTPException) as exc:
        await _service(drawing, "error").retry_conversion(drawing.id)
    assert exc.value.status_code == 410


@pytest.mark.asyncio
async def test_each_stage_is_recorded_and_clears_the_entity_counter() -> None:
    drawing = _failed_drawing("x.dwg")
    drawing.metadata_ = {"conversion_progress": {"done": 5, "total": 10}}
    service = _service(drawing, "processing")

    await service._set_conversion_stage(drawing.id, "converting", begin=True)
    assert drawing.metadata_["conversion_stage"] == "converting"
    assert "conversion_started_at" in drawing.metadata_
    assert "conversion_progress" not in drawing.metadata_

    for stage in ("reading_entities", "building_layers"):
        await service._set_conversion_stage(drawing.id, stage)
        assert drawing.metadata_["conversion_stage"] == stage
