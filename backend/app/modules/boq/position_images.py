# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Representative image of a BOQ position (issue #601).

The bytes live in the Documents hub (one ``Document`` row per uploaded version,
tagged ``boq-position-image``); the position only holds ``image_document_id``.
A replaced image is never overwritten, so earlier revisions keep theirs.
"""

from __future__ import annotations

import io
import logging
import uuid
from dataclasses import dataclass
from pathlib import Path

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

IMAGE_TAG = "boq-position-image"
MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_IMAGE_SIDE = 8000
MAX_IMAGE_PIXELS = 40 * 1024 * 1024
THUMB_SIDE = 320
_FORMATS = {"JPEG": ("image/jpeg", ".jpg"), "PNG": ("image/png", ".png"), "WEBP": ("image/webp", ".webp")}


@dataclass(frozen=True)
class ImageBlob:
    data: bytes
    mime: str
    width: int
    height: int


def _bad(detail: str, code: int = status.HTTP_422_UNPROCESSABLE_CONTENT) -> HTTPException:
    return HTTPException(status_code=code, detail=detail)


def validate_image(content: bytes) -> tuple[str, str, int, int]:
    """Decode the header and the pixels; return ``(mime, extension, width, height)``.

    The format comes from the bytes, never from the file name or the request header.
    """
    if not content:
        raise _bad("Image is empty.")
    if len(content) > MAX_IMAGE_BYTES:
        raise _bad(f"Image exceeds {MAX_IMAGE_BYTES // (1024 * 1024)} MB.", status.HTTP_413_REQUEST_ENTITY_TOO_LARGE)
    from PIL import Image

    try:
        with Image.open(io.BytesIO(content)) as img:
            fmt = (img.format or "").upper()
            width, height = img.size
            if fmt not in _FORMATS:
                raise _bad("Only JPEG, PNG and WebP images are accepted.")
            if width > MAX_IMAGE_SIDE or height > MAX_IMAGE_SIDE or width * height > MAX_IMAGE_PIXELS:
                raise _bad(f"Image dimensions exceed {MAX_IMAGE_SIDE} px per side.")
            img.load()
    except HTTPException:
        raise
    except Exception as exc:
        raise _bad("File is not a valid JPEG, PNG or WebP image.") from exc
    mime, ext = _FORMATS[fmt]
    return mime, ext, width, height


def _make_thumb(content: bytes) -> bytes:
    from PIL import Image, ImageOps

    with Image.open(io.BytesIO(content)) as img:
        img = ImageOps.exif_transpose(img)
        img.thumbnail((THUMB_SIDE, THUMB_SIDE), Image.Resampling.LANCZOS)
        if img.mode in ("RGBA", "LA", "P"):
            rgba = img.convert("RGBA")
            flat = Image.new("RGB", rgba.size, (255, 255, 255))
            flat.paste(rgba, mask=rgba.split()[3])
            img = flat
        elif img.mode != "RGB":
            img = img.convert("RGB")
        out = io.BytesIO()
        img.save(out, format="JPEG", quality=82, optimize=True)
        return out.getvalue()


def _upload_dir(project_id: uuid.UUID) -> Path:
    from app.modules.documents.service import UPLOAD_BASE

    return Path(UPLOAD_BASE) / str(project_id) / "boq-images"


async def store_image(
    session: AsyncSession,
    project_id: uuid.UUID,
    user_id: str,
    filename: str | None,
    content: bytes,
):
    """Validate ``content`` and store it as a new Documents hub row of the project."""
    import asyncio

    from app.modules.documents.models import Document
    from app.modules.documents.service import _sanitize_filename

    mime, ext, width, height = validate_image(content)
    thumb = await asyncio.to_thread(_make_thumb, content)
    stem = Path(_sanitize_filename(filename or "image")).stem[:80] or "image"
    key = uuid.uuid4().hex
    folder = _upload_dir(project_id)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{key}{ext}"
    thumb_path = folder / f"{key}_thumb.jpg"
    path.write_bytes(content)
    thumb_path.write_bytes(thumb)
    doc = Document(
        project_id=project_id,
        name=f"{stem}{ext}",
        category="photo",
        file_size=len(content),
        mime_type=mime,
        file_path=str(path),
        uploaded_by=str(user_id),
        tags=[IMAGE_TAG],
        metadata_={"boq_image": {"width": width, "height": height, "thumb_path": str(thumb_path)}},
    )
    session.add(doc)
    await session.flush()
    return doc


async def get_project_image(session: AsyncSession, project_id: uuid.UUID, document_id: uuid.UUID):
    """The image document, only when it belongs to ``project_id`` and is an image; else 422."""
    from app.modules.documents.models import Document

    doc = (await session.execute(select(Document).where(Document.id == document_id))).scalar_one_or_none()
    if doc is None or doc.project_id != project_id:
        raise _bad("Image reference is not an image of this project.")
    if IMAGE_TAG not in (doc.tags or []):
        # A project photo picked from the hub: same content rules as an upload.
        if doc.mime_type not in {m for m, _ in _FORMATS.values()} or doc.file_size > MAX_IMAGE_BYTES:
            raise _bad("Only JPEG, PNG and WebP images up to 5 MB can be used.")
        data = _read(doc.file_path, doc)
        if data is None:
            raise _bad("Image file is not available.")
        validate_image(data)
    return doc


async def get_project_image_or_none(session: AsyncSession, project_id: uuid.UUID, document_id: uuid.UUID):
    """Like :func:`get_project_image` but ``None`` instead of an error."""
    try:
        return await get_project_image(session, project_id, document_id)
    except HTTPException:
        return None


def _read(path_str: str | None, doc) -> bytes | None:
    if not path_str:
        return None
    from app.modules.documents.service import stored_file

    # A stale absolute path is re-homed under the current upload root.
    path = stored_file(path_str, doc.project_id) or stored_file(
        str(_upload_dir(doc.project_id) / Path(path_str).name), doc.project_id
    )
    try:
        return path.read_bytes() if path is not None else None
    except OSError:
        return None


def _size_of(data: bytes) -> tuple[int, int]:
    from PIL import Image

    try:
        with Image.open(io.BytesIO(data)) as img:
            return img.size
    except Exception:
        return 0, 0


def read_blob(doc, *, thumb: bool) -> ImageBlob | None:
    """Bytes of the original, or of the thumbnail (falls back to the original); ``None`` if gone."""
    meta = (doc.metadata_ or {}).get("boq_image") or {}
    if thumb:
        data = _read(meta.get("thumb_path"), doc)
        if data:
            return ImageBlob(data, "image/jpeg", *_size_of(data))
    data = _read(doc.file_path, doc)
    if data and thumb:
        try:
            small = _make_thumb(data)
            return ImageBlob(small, "image/jpeg", *_size_of(small))
        except Exception:
            logger.debug("thumbnail of %s not derivable, serving the original", doc.id, exc_info=True)
    return ImageBlob(data, doc.mime_type or "image/jpeg", *_size_of(data)) if data else None


async def may_use_image(session: AsyncSession, doc, user_id: object) -> bool:
    """Whether the user may see ``doc`` through a bill.

    An image uploaded on a bill is part of the bill. One picked from the Documents hub stays
    under the grants of its folder.
    """
    if IMAGE_TAG in (doc.tags or []):
        return True
    from app.modules.documents.folder_permissions_service import may_open_document

    return await may_open_document(session, project_id=doc.project_id, category=doc.category, user_id=user_id)


async def require_usable_image(
    session: AsyncSession, image_id: uuid.UUID | None, user_id: object, *, current: uuid.UUID | None = None
) -> None:
    """422, worded as for a foreign image, when the user may not open the image they put on a line."""
    if image_id is None or image_id == current:
        return
    from app.modules.documents.models import Document

    doc = await session.get(Document, image_id)
    if doc is not None and not await may_use_image(session, doc, user_id):
        raise _bad("Image reference is not an image of this project.")


async def load_blobs(
    session: AsyncSession, document_ids: set[uuid.UUID], *, thumb: bool, user_id: object
) -> dict[uuid.UUID, ImageBlob]:
    """Blobs the user may see, for the ids that still resolve; the other images are simply absent."""
    if not document_ids:
        return {}
    from app.modules.documents.models import Document

    rows = (await session.execute(select(Document).where(Document.id.in_(document_ids)))).scalars().all()
    out: dict[uuid.UUID, ImageBlob] = {}
    for doc in rows:
        if not await may_use_image(session, doc, user_id):
            continue
        blob = read_blob(doc, thumb=thumb)
        if blob is not None:
            out[doc.id] = blob
    return out


@dataclass(frozen=True)
class ImageRow:
    id: uuid.UUID
    parent_id: uuid.UUID | None
    image_document_id: uuid.UUID | None
    is_section: bool


def group_image_fallback(rows: list[ImageRow]) -> dict[uuid.UUID, uuid.UUID]:
    """Position id -> image of its nearest ancestor section, for lines without their own image.

    Sections and lines that carry an image are absent: their own image always wins.
    """
    by_id = {r.id: r for r in rows}
    out: dict[uuid.UUID, uuid.UUID] = {}
    for row in rows:
        if row.is_section or row.image_document_id is not None:
            continue
        seen: set[uuid.UUID] = set()
        parent = by_id.get(row.parent_id) if row.parent_id else None
        while parent is not None and parent.id not in seen:
            seen.add(parent.id)
            if parent.is_section and parent.image_document_id is not None:
                out[row.id] = parent.image_document_id
                break
            parent = by_id.get(parent.parent_id) if parent.parent_id else None
    return out


async def load_group_fallback(session: AsyncSession, boq_id: uuid.UUID) -> dict[uuid.UUID, uuid.UUID]:
    """:func:`group_image_fallback` over every row of the bill, read in one query."""
    from app.modules.boq.models import Position
    from app.modules.boq.service import SECTION_UNITS, _to_decimal

    cols = (
        Position.id,
        Position.parent_id,
        Position.image_document_id,
        Position.unit,
        Position.quantity,
        Position.unit_rate,
    )
    result = await session.execute(select(*cols).where(Position.boq_id == boq_id))
    rows = [
        ImageRow(
            r.id,
            r.parent_id,
            r.image_document_id,
            (r.unit or "").strip().lower() in SECTION_UNITS
            and _to_decimal(r.quantity) == 0
            and _to_decimal(r.unit_rate) == 0,
        )
        for r in result
    ]
    return group_image_fallback(rows)


def image_id_of(pos, fallback: dict | None):
    """The image a line exports with: its own, else its group's when ``fallback`` carries one."""
    own = getattr(pos, "image_document_id", None)
    if own or not fallback:
        return own
    return fallback.get(getattr(pos, "id", None))
