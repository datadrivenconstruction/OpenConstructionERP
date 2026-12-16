# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Sheet OCR endpoints: the pinned on-device model files, and the server read used as a fallback.

The model files are public static data (no project content), so they are served without a user: the
browser worker that downloads them has no access to the session token, and the desktop app needs them
offline. Each file is verified against its sha256 pin before a byte is sent. The page read is gated like
every other takeoff document route.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app.core.i18n import get_locale
from app.core.validation.messages import translate
from app.dependencies import CurrentUserId, RequirePermission, SessionDep
from app.modules.takeoff import ocr_models

router = APIRouter(tags=["takeoff"])

# One PDFium render at a time per process, shared with the title-block reader's callers.
_RENDER_LOCK = threading.Lock()

# Most pages one project member may read on the server per minute (it is CPU heavy).
_PAGE_OCR_PER_MINUTE = 12
_recent: dict[str, list[float]] = {}
_recent_lock = threading.Lock()


class PageOcrRequest(BaseModel):
    """Languages to read with (primary codes like ``en``, ``ru``, ``ar``)."""

    langs: list[str] = Field(default_factory=lambda: ["en"], max_length=8)


@router.get("/ocr/models/")
async def list_ocr_models() -> dict[str, Any]:
    """The pinned manifest plus which files this server holds right now."""
    manifest = ocr_models.load_manifest()
    have = {row["file"]: row["present"] for row in await run_in_threadpool(ocr_models.status)}
    return {
        "license": manifest["license"],
        "source": manifest["source"],
        "autofetch": ocr_models.autofetch_enabled(),
        "models": [{**m, "present": have.get(m["file"], False)} for m in manifest["models"]],
    }


@router.get("/ocr/models/{file}")
async def get_ocr_model(file: str) -> Response:
    """One verified model file, fetched from its pinned upstream on first use when allowed."""
    model = ocr_models.by_file(file)
    if model is None:
        raise HTTPException(status_code=404, detail="unknown OCR model file")
    path = await run_in_threadpool(ocr_models.ensure, model)
    if path is None:
        raise HTTPException(status_code=404, detail="OCR model file is not available on this server")
    return FileResponse(
        path,
        media_type="application/json" if model.kind == "chars" else "application/octet-stream",
        headers={
            # content-addressed by the pin: a changed file would be a different pin and a different name
            "Cache-Control": "public, max-age=31536000, immutable",
            "ETag": f'"{model.sha256}"',
            "X-Content-Type-Options": "nosniff",
        },
    )


def _throttle(user_id: str) -> None:
    now = time.monotonic()
    with _recent_lock:
        hits = [t for t in _recent.get(user_id, []) if now - t < 60.0]
        if len(hits) >= _PAGE_OCR_PER_MINUTE:
            _recent[user_id] = hits
            raise HTTPException(status_code=429, detail=translate("errors.ocr_too_many_requests", locale=get_locale()))
        hits.append(now)
        _recent[user_id] = hits


@router.post(
    "/documents/{doc_id}/pages/{page}/ocr/",
    dependencies=[Depends(RequirePermission("takeoff.read"))],
)
async def ocr_document_page(
    doc_id: str,
    page: int,
    body: PageOcrRequest,
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    session: SessionDep = None,  # type: ignore[assignment]
) -> dict[str, Any]:
    """Read one stored sheet page on the server (fallback for the on-device reader).

    Gated like every takeoff document route: ownership through the owning project, or the uploader for a
    standalone upload.
    """
    from app.core.storage import is_within_safe_root  # noqa: PLC0415
    from app.modules.documents.sheet_ocr import OcrUnavailable, ocr_page_words  # noqa: PLC0415
    from app.modules.takeoff.router import _get_service, _verify_takeoff_doc_access  # noqa: PLC0415
    from app.modules.takeoff.service import _find_existing_takeoff_pdf  # noqa: PLC0415

    if page < 1:
        raise HTTPException(status_code=422, detail="page is 1-based")
    service = _get_service(session)
    doc = await service.get_document(doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail=translate("errors.document_not_found", locale=get_locale()))
    await _verify_takeoff_doc_access(doc, str(user_id) if user_id else "", session)
    if doc.pages and page > doc.pages:
        raise HTTPException(status_code=404, detail="page not found")

    file_path: Path | None = _find_existing_takeoff_pdf(doc_id)
    if file_path is None or not is_within_safe_root(file_path) or file_path.is_symlink():
        raise HTTPException(status_code=404, detail="PDF file not found on disk")

    _throttle(str(user_id) if user_id else "anon")
    started = time.perf_counter()
    try:
        result = await run_in_threadpool(
            ocr_page_words, file_path, page - 1, _tesseract_langs(body.langs), _RENDER_LOCK
        )
    except OcrUnavailable as exc:
        raise HTTPException(status_code=503, detail=f"Server OCR is not available: {exc}") from exc
    result["ms"] = int((time.perf_counter() - started) * 1000)
    return result


def _tesseract_langs(langs: list[str]) -> list[str]:
    from app.modules.documents.sheet_ocr import _TESSERACT_LANG  # noqa: PLC0415

    # accept bare primary codes; a few extras map to the pack that covers them
    extra = {"uk": "ukr", "bg": "bul", "el": "ell", "th": "tha", "tr": "tur", "pl": "pol", "nl": "nld", "pt": "por"}
    out: list[str] = []
    for raw in langs:
        code = raw.lower().split("-")[0].split("_")[0]
        pack = _TESSERACT_LANG.get(code) or extra.get(code)
        if pack and pack not in out:
            out.append(pack)
    return out or ["eng"]
