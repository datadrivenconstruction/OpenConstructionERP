# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠Direct upload routes.

Endpoints:
    PUT  /local/{token}    - Consume an HMAC-signed token minted by
                              :meth:`LocalStorageBackend.presigned_put_url`
                              and stream the request body into the storage
                              backend (single PUT or multipart part).

The token payload is produced by
:func:`app.core.storage._sign_local_upload_token` and verified here via
:func:`app.core.storage._verify_local_upload_token`. Both helpers live in
``app.core.storage`` so this router treats them as opaque and only relies
on the documented payload shape.

Token payload shape::

    {
        "key": "<storage key>",
        "expires_at": <unix-ts>,
        "content_type": "<mime>" | "",
        # Multipart-only (W0.5):
        "upload_id": "<hex>"     ,  # optional
        "part_number": <int>     ,  # optional, 1-based
    }

When ``upload_id`` and ``part_number`` are both present the request body
is uploaded as a single multipart part. Otherwise the body is written to
``key`` via :meth:`LocalStorageBackend.put`.

This route is only valid against the local backend. When
``STORAGE_BACKEND=s3`` the S3 backend itself mints true presigned URLs
that bypass this app - calling here returns HTTP 400 to prevent
silent misroutes during operator misconfiguration.
"""

from __future__ import annotations

import hashlib
import logging
from datetime import UTC, datetime
from typing import cast

from fastapi import APIRouter, HTTPException, Request, status

from app.core.storage import (
    LocalStorageBackend,
    MultipartSession,
    _verify_local_upload_token,
    get_storage_backend,
)
from app.core.upload_streaming import read_body_bounded
from app.modules.uploads.schemas import LocalUploadResponse

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Direct Uploads"])

# A signed token names a key but no size; this bounds what one PUT (or one multipart part) may write.
_MAX_LOCAL_PUT_BYTES: int = 2 * 1024 * 1024 * 1024  # 2 GiB


async def _read_body(request: Request) -> bytes:
    """The request body, refused with 413 past :data:`_MAX_LOCAL_PUT_BYTES`."""
    return await read_body_bounded(request, _MAX_LOCAL_PUT_BYTES, what="Upload")


@router.put(
    "/local/{token}",
    response_model=LocalUploadResponse,
    status_code=status.HTTP_200_OK,
)
async def put_local_upload(token: str, request: Request) -> LocalUploadResponse:
    """Consume an HMAC-signed token and write the request body to storage.

    The signature is verified via
    :func:`app.core.storage._verify_local_upload_token`; tampered or
    expired tokens return 403. When the active backend is not a
    :class:`LocalStorageBackend`, the route returns 400 - the matching
    S3 backend mints true presigned URLs that bypass this app entirely.
    """
    backend = get_storage_backend()
    if not isinstance(backend, LocalStorageBackend):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "Local upload route only valid when STORAGE_BACKEND=local. "
                "Use the backend's native presigned URL instead."
            ),
        )

    payload = _verify_local_upload_token(token)
    if payload is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid or expired upload token",
        )

    key = payload.get("key")
    if not isinstance(key, str) or not key:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Upload token is missing a valid 'key'",
        )

    body = await _read_body(request)

    upload_id = payload.get("upload_id")
    part_number = payload.get("part_number")

    if isinstance(upload_id, str) and upload_id and isinstance(part_number, int):
        # Multipart path - reconstruct a session reference and write one
        # part. The local backend's upload_part only consults
        # session.upload_id and session.backend so we don't need the
        # original started_at/metadata; "now" is a perfectly valid
        # placeholder for resumed sessions.
        session = MultipartSession(
            upload_id=upload_id,
            key=key,
            backend="local",
            started_at=datetime.now(UTC),
            metadata={},
        )
        try:
            part = await backend.upload_part(session, part_number, body)
        except ValueError as exc:
            # Bad part_number, key escape, etc.
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            ) from exc
        logger.info(
            "Local upload part written: key=%s upload_id=%s part=%d size=%d",
            key,
            upload_id,
            part_number,
            part.size_bytes,
        )
        return LocalUploadResponse(
            key=key,
            etag=part.etag,
            size_bytes=part.size_bytes,
        )

    # Single-shot PUT path - write the whole body at the canonical key.
    try:
        await backend.put(key, body)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    # The local backend's put() returns None, so we compute the etag
    # ourselves to keep the response shape stable across part-vs-whole
    # uploads. SHA-256 hex matches what upload_part returns and what
    # the multipart pipeline uses elsewhere in storage.py.
    etag = hashlib.sha256(body).hexdigest()
    size_bytes = len(body)
    logger.info(
        "Local upload object written: key=%s size=%d",
        key,
        size_bytes,
    )
    return LocalUploadResponse(
        key=cast(str, key),
        etag=etag,
        size_bytes=size_bytes,
    )
