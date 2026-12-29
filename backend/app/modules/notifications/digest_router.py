# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Grouped digest endpoints, mounted under ``/api/v1/notifications/digest/``.

* ``GET/PUT  settings/``                  the caller's own digest settings
* ``GET      preview/``                   the digest as it would read now (sends nothing)
* ``POST     test/``                      send the caller a test digest on their channels
* ``GET/PUT  projects/{project_id}/``     a project's team-chat digest
* ``POST     projects/{project_id}/test/`` post a test digest to the project's connectors
* ``GET/POST unsubscribe/``               one-click unsubscribe from an e-mail link (no login)
"""

from __future__ import annotations

import html
import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from fastapi.responses import HTMLResponse
from sqlalchemy import select

from app.dependencies import CurrentUserId, RequirePermission, SessionDep, verify_project_access
from app.modules.notifications.digest_content import DIGEST_CHANNELS
from app.modules.notifications.digest_i18n import dt
from app.modules.notifications.digest_service import DigestService
from app.modules.notifications.schemas import (
    DigestPreviewResponse,
    DigestSettingRequest,
    DigestSettingResponse,
    ProjectDigestRequest,
    ProjectDigestResponse,
)

router = APIRouter(prefix="/digest", tags=["notifications"])


async def _profile(session: SessionDep, user_id: uuid.UUID) -> tuple[str | None, str | None]:
    from app.modules.users.models import User

    user = await session.get(User, user_id)
    return (user.timezone, user.locale) if user is not None else (None, None)


async def _setting_response(service: DigestService, session: SessionDep, user_id: uuid.UUID) -> DigestSettingResponse:
    row = await service.get_setting(user_id)
    tz, loc = await _profile(session, user_id)
    if row is None:
        return DigestSettingResponse(
            enabled=False,
            frequency="daily",
            channels=["email"],
            send_hour=8,
            quiet_start=None,
            quiet_end=None,
            timezone=None,
            locale=None,
            ai_summary=False,
            project_ids=[],
            last_sent_at=None,
            profile_timezone=tz,
            profile_locale=loc,
            available_channels=list(DIGEST_CHANNELS),
        )
    return DigestSettingResponse(
        enabled=row.enabled,
        frequency=row.frequency,
        channels=list(row.channels or []),
        send_hour=row.send_hour,
        quiet_start=row.quiet_start,
        quiet_end=row.quiet_end,
        timezone=row.timezone,
        locale=row.locale,
        ai_summary=row.ai_summary,
        project_ids=[str(p) for p in (row.project_ids or [])],
        last_sent_at=row.last_sent_at,
        profile_timezone=tz,
        profile_locale=loc,
        available_channels=list(DIGEST_CHANNELS),
    )


@router.get("/settings/", response_model=DigestSettingResponse)
async def get_digest_settings(user_id: CurrentUserId, session: SessionDep) -> DigestSettingResponse:
    """The caller's digest settings (defaults when none are saved yet)."""
    return await _setting_response(DigestService(session), session, uuid.UUID(str(user_id)))


@router.put("/settings/", response_model=DigestSettingResponse)
async def put_digest_settings(
    body: DigestSettingRequest, user_id: CurrentUserId, session: SessionDep
) -> DigestSettingResponse:
    """Save the caller's digest settings; omitted fields keep their value."""
    uid = uuid.UUID(str(user_id))
    service = DigestService(session)
    fields = body.model_dump(exclude_unset=True)
    # Following a project means its news in your digest: only projects you can open.
    for project_id in dict.fromkeys(fields.get("project_ids") or []):
        await verify_project_access(project_id, str(user_id), session)
    await service.upsert_setting(uid, **fields)
    return await _setting_response(service, session, uid)


def _preview(digest, result: dict | None = None) -> DigestPreviewResponse:  # type: ignore[no-untyped-def]
    return DigestPreviewResponse(
        subject=digest.subject,
        text=digest.text,
        count=digest.count,
        ai_summary=digest.ai_summary,
        sent=None if result is None else bool(result.get("sent")),
        reason=None if result is None else (result.get("reason") or None),
        channels={} if result is None else dict(result.get("channels") or {}),
    )


@router.get("/preview/", response_model=DigestPreviewResponse)
async def preview_digest(user_id: CurrentUserId, session: SessionDep) -> DigestPreviewResponse:
    """The caller's digest as it would read now. Nothing is sent or marked as sent."""
    uid = uuid.UUID(str(user_id))
    service = DigestService(session)
    row = await service.get_setting(uid) or await service.upsert_setting(uid)
    digest, _rows = await service.build_user_digest(row, now=datetime.now(UTC), test=True, with_ai=False)
    return _preview(digest)


@router.post("/test/", response_model=DigestPreviewResponse)
async def send_test_digest(user_id: CurrentUserId, session: SessionDep) -> DigestPreviewResponse:
    """Send the caller a test digest on the channels in their settings."""
    uid = uuid.UUID(str(user_id))
    service = DigestService(session)
    row = await service.get_setting(uid) or await service.upsert_setting(uid)
    if not row.channels:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="No digest channel selected")
    now = datetime.now(UTC)
    digest, _rows = await service.build_user_digest(row, now=now, test=True)
    result = await service.deliver_user(row, now=now, test=True)
    return _preview(digest, result)


async def _project_response(
    service: DigestService, session: SessionDep, project_id: uuid.UUID
) -> ProjectDigestResponse:
    from app.modules.integrations.models import IntegrationConfig
    from app.modules.notifications.digest_content import MESSENGER_CHANNELS

    row = await service.get_project_setting(project_id)
    configs = (
        (
            await session.execute(
                select(IntegrationConfig)
                .where(
                    IntegrationConfig.project_id == project_id,
                    IntegrationConfig.is_active.is_(True),
                    IntegrationConfig.integration_type.in_(MESSENGER_CHANNELS),
                )
                .order_by(IntegrationConfig.created_at, IntegrationConfig.id)
            )
        )
        .scalars()
        .all()
    )
    connectors = [{"id": str(c.id), "type": c.integration_type, "name": c.name} for c in configs]
    return ProjectDigestResponse(
        project_id=project_id,
        enabled=bool(row and row.enabled),
        frequency=row.frequency if row else "daily",
        send_hour=row.send_hour if row else 8,
        quiet_start=row.quiet_start if row else None,
        quiet_end=row.quiet_end if row else None,
        timezone=row.timezone if row else "UTC",
        locale=row.locale if row else "en",
        ai_summary=bool(row and row.ai_summary),
        integration_ids=[str(i) for i in (row.integration_ids if row else [])],
        last_sent_at=row.last_sent_at if row else None,
        connectors=connectors,
    )


@router.get(
    "/projects/{project_id}/",
    response_model=ProjectDigestResponse,
    dependencies=[Depends(RequirePermission("projects.read"))],
)
async def get_project_digest(
    project_id: uuid.UUID, user_id: CurrentUserId, session: SessionDep
) -> ProjectDigestResponse:
    """A project's digest settings and the team-chat connectors it can post to."""
    await verify_project_access(project_id, str(user_id), session)
    return await _project_response(DigestService(session), session, project_id)


@router.put(
    "/projects/{project_id}/",
    response_model=ProjectDigestResponse,
    dependencies=[Depends(RequirePermission("projects.update"))],
)
async def put_project_digest(
    project_id: uuid.UUID, body: ProjectDigestRequest, user_id: CurrentUserId, session: SessionDep
) -> ProjectDigestResponse:
    """Save a project's team-chat digest settings."""
    await verify_project_access(project_id, str(user_id), session)
    service = DigestService(session)
    await service.upsert_project_setting(project_id, uuid.UUID(str(user_id)), **body.model_dump(exclude_unset=True))
    return await _project_response(service, session, project_id)


@router.post(
    "/projects/{project_id}/test/",
    response_model=DigestPreviewResponse,
    dependencies=[Depends(RequirePermission("projects.update"))],
)
async def test_project_digest(
    project_id: uuid.UUID, user_id: CurrentUserId, session: SessionDep
) -> DigestPreviewResponse:
    """Post a test digest to the project's connectors; queued items stay queued."""
    await verify_project_access(project_id, str(user_id), session)
    service = DigestService(session)
    row = await service.get_project_setting(project_id)
    if row is None or not row.integration_ids:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="No project connector selected")
    result = await service.deliver_project(row, test=True)
    from app.modules.notifications.digest_content import render_digest

    digest = render_digest([], locale=row.locale, today=datetime.now(UTC).date(), test=True)
    out = _preview(digest, result)
    out.count = result.get("count", 0)
    out.channels = {"project": bool(result.get("sent"))}
    return out


def _unsubscribe_page(token: str, done: bool, locale: str = "en") -> str:
    label = html.escape(dt("unsubscribe", locale))
    body = (
        f"<p>{label}: OK</p>"
        if done
        else f'<form method="post" action="?token={html.escape(token, quote=True)}"><button type="submit">{label}</button></form>'
    )
    return f"<!doctype html><html><head><meta charset='utf-8'><title>{label}</title></head><body>{body}</body></html>"


@router.get("/unsubscribe/", response_class=HTMLResponse)
async def unsubscribe_page(session: SessionDep, token: str = Query(min_length=8, max_length=64)) -> HTMLResponse:
    """The page an e-mail link opens: a button, so a mail scanner opening the link changes nothing."""
    locale = await DigestService(session).unsubscribe_locale(token)
    return HTMLResponse(_unsubscribe_page(token, done=False, locale=locale))


@router.post("/unsubscribe/")
async def unsubscribe(session: SessionDep, token: str = Query(min_length=8, max_length=64)) -> Response:
    """Switch the digest off for the token's owner (also the ``List-Unsubscribe-Post`` target)."""
    service = DigestService(session)
    ok = await service.unsubscribe(token)
    if not ok:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Unknown unsubscribe link")
    return HTMLResponse(_unsubscribe_page(token, done=True, locale=await service.unsubscribe_locale(token)))
