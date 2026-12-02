# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Signed file link routes, mounted at ``/api/v1/file-links``.

* ``GET /d/{token}`` - public: redeem a signed link (stream locally, 302 to S3).
* ``POST /revoke/`` - rotate a file's nonce so every earlier link dies.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import FileResponse, RedirectResponse, Response, StreamingResponse

from app.core.rate_limiter import client_identifier, client_ip, share_link_limiter
from app.core.signed_urls import FileRef, content_disposition, get_file_resolver
from app.dependencies import CurrentUserId, CurrentUserPayload, RequirePermission, SessionDep, verify_project_access
from app.modules.file_links import service
from app.modules.file_links.schemas import RevokeRequest, RevokeResponse

router = APIRouter(tags=["File links"])

_NO_STORE = {"Cache-Control": "private, no-store", "Referrer-Policy": "no-referrer"}


@router.get("/d/{token}", response_model=None)
async def download(token: str, request: Request, session: SessionDep) -> Response:
    """Serve the file a signed link names; any failure is 404 or 410 with no detail."""
    ok, _ = share_link_limiter.is_allowed(f"file-link:{client_identifier(request)}")
    if not ok:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="Too many requests")
    try:
        claims, resolved = await service.redeem(session, token, ip_address=client_ip(request))
    except service.LinkRefused as exc:
        await session.commit()  # keep the refusal in the audit log
        raise HTTPException(
            status_code=exc.status,
            detail={"code": "link_unavailable", "message_key": "file_links.unavailable", "message": "Link unavailable"},
        ) from exc
    await session.commit()  # the one-time use is spent before a single byte leaves
    disposition = content_disposition(claims.disposition, resolved.filename)
    headers = {**_NO_STORE, "Content-Disposition": disposition}
    if resolved.local_path is not None:
        return FileResponse(resolved.local_path, media_type=resolved.media_type, headers=headers)

    from app.core.storage import get_storage_backend

    backend = get_storage_backend()
    key = resolved.storage_key or ""
    disk = backend.local_path(key)
    if disk is not None:
        return FileResponse(disk, media_type=resolved.media_type, headers=headers)
    presigned = backend.url_for(key, expires_in=service.S3_REDIRECT_TTL_SECONDS, content_disposition=disposition)
    if presigned:
        return RedirectResponse(presigned, status_code=status.HTTP_302_FOUND, headers=_NO_STORE)
    return StreamingResponse(backend.open_stream(key), media_type=resolved.media_type, headers=headers)


@router.post(
    "/revoke/",
    response_model=RevokeResponse,
    dependencies=[Depends(RequirePermission("file_links.revoke"))],
)
async def revoke(
    body: RevokeRequest, session: SessionDep, user_id: CurrentUserId, payload: CurrentUserPayload
) -> RevokeResponse:
    """Invalidate every signed link issued so far for one file."""
    resolver = get_file_resolver(body.file_kind)
    if resolver is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unknown file kind")
    resolved = await resolver(session, body.file_id)
    if resolved is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="File not found")
    if resolved.project_id:
        await verify_project_access(uuid.UUID(str(resolved.project_id)), user_id, session)
    elif payload.get("role") != "admin":
        # A file outside any project (a raw storage key) is revocable by an admin only.
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="File not found")
    await service.revoke(session, FileRef(body.file_kind, body.file_id), actor_id=user_id)
    return RevokeResponse(file_kind=body.file_kind, file_id=body.file_id, revoked=True)
