"""Punch and field photo uploads share the platform photo cap and say so in the user's language."""

from __future__ import annotations

import io

import pytest
from fastapi import HTTPException, UploadFile

from app.core import photo_evidence


@pytest.mark.asyncio
async def test_a_photo_over_the_cap_is_a_translated_413(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(photo_evidence, "max_photo_bytes", lambda: 2 * 1024 * 1024)
    big = UploadFile(file=io.BytesIO(b"\xff\xd8\xff" + b"\x00" * (2 * 1024 * 1024)), filename="site.jpg")
    with pytest.raises(HTTPException) as exc:
        await photo_evidence.read_photo_upload(big)
    assert exc.value.status_code == 413
    assert "2 MB" in exc.value.detail
    assert "api_errors" not in exc.value.detail


@pytest.mark.asyncio
async def test_a_photo_under_the_cap_is_read_whole() -> None:
    body = b"\xff\xd8\xff" + b"\x01" * 1000
    assert await photo_evidence.read_photo_upload(UploadFile(file=io.BytesIO(body), filename="a.jpg")) == body


def test_the_cap_is_the_documents_photo_cap() -> None:
    from app.modules.documents.service import MAX_PHOTO_SIZE

    assert photo_evidence.max_photo_bytes() == MAX_PHOTO_SIZE
