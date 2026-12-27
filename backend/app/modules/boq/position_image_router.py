# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""REST surface for the representative image of a BOQ position (issue #601).

Mounted into the BOQ router, so every path sits under ``/api/v1/boq``. Setting,
replacing or removing the image goes through ``BOQService.update_position``, so
the lock check, optimistic concurrency, project isolation and activity log are
the ones every position edit already has.
"""

from __future__ import annotations

import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import select

from app.core.i18n import get_locale
from app.core.validation.messages import translate
from app.dependencies import CurrentUserId, CurrentUserPayload, RequirePermission, SessionDep
from app.modules.boq import position_images as images
from app.modules.boq.schemas import PositionResponse, PositionUpdate

position_image_router = APIRouter(tags=["boq"])


class ImageUploadResponse(BaseModel):
    """Reference to a stored image, usable as ``image_document_id`` on a position."""

    image_document_id: uuid.UUID
    mime_type: str
    width: int
    height: int
    size: int


class ImageSelect(BaseModel):
    image_document_id: uuid.UUID
    version: int | None = None


def _service(session: SessionDep) -> Any:
    from app.modules.boq.service import BOQService

    return BOQService(session)


async def _position(service: Any, session: Any, position_id: uuid.UUID, user_id: str, payload: dict | None):
    from app.modules.boq.router import _verify_boq_owner

    position = await service.position_repo.get_by_id(position_id)
    if position is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Position not found")
    await _verify_boq_owner(session, position.boq_id, user_id, payload)
    return position


async def _apply(
    service: Any, position: Any, user_id: str, image_id: uuid.UUID | None, version: int | None, action: str
) -> PositionResponse:
    from app.modules.boq.router import _log_activity, _position_to_response_with_links

    updated = await service.update_position(
        position.id, PositionUpdate(image_document_id=image_id, version=version), actor_id=user_id
    )
    await _log_activity(
        service,
        user_id=user_id,
        action=action,
        target_type="position",
        description=f"Image {'removed from' if image_id is None else 'set on'} position {position.ordinal}",
        boq_id=position.boq_id,
        target_id=position.id,
    )
    return await _position_to_response_with_links(service, updated)


async def _upload(session: Any, service: Any, boq_id: uuid.UUID, user_id: str, file: UploadFile):
    project_id = (await service.get_boq(boq_id)).project_id
    content = await file.read(images.MAX_IMAGE_BYTES + 1)
    return await images.store_image(session, project_id, user_id, file.filename, content)


def _upload_response(doc: Any) -> ImageUploadResponse:
    meta = (doc.metadata_ or {}).get("boq_image") or {}
    return ImageUploadResponse(
        image_document_id=doc.id,
        mime_type=doc.mime_type,
        width=int(meta.get("width") or 0),
        height=int(meta.get("height") or 0),
        size=doc.file_size,
    )


@position_image_router.post(
    "/boqs/{boq_id}/images/",
    response_model=ImageUploadResponse,
    status_code=201,
    summary="Upload an image and get its reference",
    dependencies=[Depends(RequirePermission("boq.update"))],
)
async def upload_boq_image(
    boq_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    file: UploadFile = File(...),  # noqa: B008
) -> ImageUploadResponse:
    """Store a JPEG/PNG/WebP image in the BOQ's project and return the reference to put on positions."""
    from app.modules.boq.router import _verify_boq_owner

    await _verify_boq_owner(session, boq_id, user_id, payload)
    doc = await _upload(session, _service(session), boq_id, user_id, file)
    return _upload_response(doc)


@position_image_router.post(
    "/positions/{position_id}/image/",
    response_model=PositionResponse,
    summary="Upload an image onto a position (replaces the current one)",
    dependencies=[Depends(RequirePermission("boq.update"))],
)
async def upload_position_image(
    position_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    file: UploadFile = File(...),  # noqa: B008
    version: int | None = Query(default=None, ge=0),
) -> PositionResponse:
    service = _service(session)
    position = await _position(service, session, position_id, user_id, payload)
    await service._ensure_boq_writable(position.boq_id)
    doc = await _upload(session, service, position.boq_id, user_id, file)
    return await _apply(service, position, user_id, doc.id, version, "position_image_set")


@position_image_router.put(
    "/positions/{position_id}/image/",
    response_model=PositionResponse,
    summary="Select an existing project image for a position",
    dependencies=[Depends(RequirePermission("boq.update"))],
)
async def select_position_image(
    position_id: uuid.UUID,
    data: ImageSelect,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
) -> PositionResponse:
    service = _service(session)
    position = await _position(service, session, position_id, user_id, payload)
    await images.require_usable_image(session, data.image_document_id, user_id, current=position.image_document_id)
    return await _apply(service, position, user_id, data.image_document_id, data.version, "position_image_set")


@position_image_router.delete(
    "/positions/{position_id}/image/",
    response_model=PositionResponse,
    summary="Remove the image of a position",
    dependencies=[Depends(RequirePermission("boq.update"))],
)
async def remove_position_image(
    position_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    version: int | None = Query(default=None, ge=0),
) -> PositionResponse:
    service = _service(session)
    position = await _position(service, session, position_id, user_id, payload)
    return await _apply(service, position, user_id, None, version, "position_image_removed")


def _image_response(blob: images.ImageBlob | None) -> Response:
    if blob is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=translate("errors.resource_not_found", locale=get_locale())
        )
    return Response(
        content=blob.data,
        media_type=blob.mime,
        headers={"Cache-Control": "private, max-age=3600", "X-Content-Type-Options": "nosniff"},
    )


@position_image_router.get(
    "/positions/{position_id}/image/",
    summary="Thumbnail or original of the position image",
    dependencies=[Depends(RequirePermission("boq.read"))],
    response_class=Response,
)
async def get_position_image(
    position_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    size: Literal["thumbnail", "original"] = "thumbnail",
) -> Response:
    service = _service(session)
    position = await _position(service, session, position_id, user_id, payload)
    if position.image_document_id is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Position has no image")
    blobs = await images.load_blobs(session, {position.image_document_id}, thumb=size == "thumbnail", user_id=user_id)
    return _image_response(blobs.get(position.image_document_id))


@position_image_router.get(
    "/images/{document_id}/",
    summary="Thumbnail or original of a stored BOQ image (also of earlier revisions)",
    dependencies=[Depends(RequirePermission("boq.read"))],
    response_class=Response,
)
async def get_boq_image(
    document_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    size: Literal["thumbnail", "original"] = "thumbnail",
) -> Response:
    from app.dependencies import verify_project_access
    from app.modules.documents.models import Document

    doc = await session.get(Document, document_id)
    if doc is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=translate("errors.resource_not_found", locale=get_locale())
        )
    await verify_project_access(doc.project_id, user_id, session)
    if not await images.may_use_image(session, doc, user_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=translate("errors.resource_not_found", locale=get_locale())
        )
    if images.IMAGE_TAG not in (doc.tags or []):
        from app.modules.boq.models import Position

        used = await session.execute(select(Position.id).where(Position.image_document_id == doc.id).limit(1))
        if used.first() is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=translate("errors.resource_not_found", locale=get_locale()),
            )
    return _image_response(images.read_blob(doc, thumb=size == "thumbnail"))
