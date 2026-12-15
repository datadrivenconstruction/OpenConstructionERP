"""Chunked uploads of BIM and DWG files reach their own ingest, with its permission.

Worked example: a 300 MB RVT arrives as 8 MiB chunks. When the last chunk is in,
completing the session assembles it on disk and gives the open file to the BIM
ingest; a user without ``bim.create`` is refused before anything is assembled.
"""

from __future__ import annotations

import json
import uuid
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.responses import JSONResponse

from app.modules.resumable_uploads import router as resumable_router


def _record(category: str):
    return SimpleNamespace(category=category, project_id=uuid.uuid4())


async def _ingest(category: str, permissions: list[str], role: str = "estimator"):
    return await resumable_router._cad_ingest(
        _record(category),
        session=None,
        background_tasks=None,
        token_payload={"sub": str(uuid.uuid4()), "role": role, "permissions": permissions},
        user_id="u",
        name="",
        discipline="",
        conversion_depth="standard",
        parent_model_id=None,
    )


@pytest.mark.asyncio
async def test_documents_keep_the_document_store():
    assert await _ingest("drawing", []) is None


@pytest.mark.asyncio
async def test_bim_and_dwg_get_an_ingest_when_permitted():
    assert callable(await _ingest("bim_cad", ["bim.create"]))
    assert callable(await _ingest("dwg_drawing", ["dwg_takeoff.create"]))
    assert callable(await _ingest("bim_cad", [], role="admin"))


@pytest.mark.asyncio
async def test_bim_without_permission_is_refused():
    with pytest.raises(HTTPException) as exc:
        await _ingest("bim_cad", ["resumable_uploads.create"], role="viewer")
    assert exc.value.status_code == 403


def test_created_id_reads_every_answer_shape():
    model = uuid.uuid4()
    assert resumable_router._created_id({"model_id": str(model)}) == model
    assert resumable_router._created_id(SimpleNamespace(id=model)) == model
    answer = JSONResponse({"status": "converter_required", "model_id": str(model)}, status_code=202)
    assert resumable_router._created_id(answer) == model
    assert json.loads(answer.body)["status"] == "converter_required"
