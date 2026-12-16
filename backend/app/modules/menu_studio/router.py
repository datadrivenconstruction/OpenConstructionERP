# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Menu Studio API, mounted at ``/api/v1/menu-studio``.

    GET  /company/                         - live menu + what the caller sees (any user)
    GET  /company/versions/                - history, newest first (any user)
    POST /company/versions/                - publish a new version (admin)
    POST /company/versions/{id}/restore/   - publish an old version again (admin)
    GET  /company/preview/?role=           - the live menu as one role sees it (any user)
    GET  /company/export/                  - the live menu as an ``oe.menu/1`` file (any user)
    POST /company/import/?dry_run=true     - validate a file, return the diff; publish when not dry (admin)
    GET  /company/templates/               - own templates plus the active pack's (any user)
    POST /company/templates/               - save a menu as a template (admin)
    DELETE /company/templates/{id}         - delete an own template (admin)
    GET  /me/  PUT /me/                    - personal density, role view and last seen version
    GET  /pack/?slug=                      - recommendations a country pack declares

Nothing here switches a module on or off; module enable state is a separate concept.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Query, status
from fastapi.responses import JSONResponse

from app.core.i18n import get_locale
from app.core.validation.messages import translate
from app.dependencies import CurrentUserId, CurrentUserPayload, RequirePermission, SessionDep
from app.modules.menu_studio.models import MenuVersion
from app.modules.menu_studio.schemas import (
    MENU_ROLES,
    CompanyMenuResponse,
    ImportResponse,
    MenuDiff,
    MenuVersionListResponse,
    MenuVersionResponse,
    PackMenuData,
    PersonalMenu,
    PublishRequest,
    PublishResponse,
    TemplateCreate,
    TemplateListResponse,
    TemplateResponse,
)
from app.modules.menu_studio.service import MenuStudioError, MenuStudioService, effective_menu

router = APIRouter(tags=["menu_studio"])

#: Sharing key of a single-company install: every user of the install is one company.
WORKSPACE_TENANT = "workspace"
#: Import files are small JSON documents; anything bigger is not a menu.
MAX_IMPORT_KEYS = 4000


def _tenant(payload: dict[str, Any]) -> str:
    raw = str(payload.get("tenant_id") or "").strip()
    return raw[:36] or WORKSPACE_TENANT


def _service(session: SessionDep, user_id: str, payload: dict[str, Any]) -> MenuStudioService:
    return MenuStudioService(session, user_id=uuid.UUID(str(user_id)), tenant_id=_tenant(payload))


def _http(exc: MenuStudioError) -> HTTPException:
    detail: Any = (
        {"message": exc.message, "findings": [f.model_dump() for f in exc.findings]} if exc.findings else exc.message
    )
    return HTTPException(status_code=exc.status, detail=detail)


def _is_admin(payload: dict[str, Any]) -> bool:
    from app.core.permissions import permission_registry

    return permission_registry.role_has_permission(str(payload.get("role") or "viewer"), "menu_studio.publish")


def _version(row: MenuVersion, diff: MenuDiff | None = None) -> MenuVersionResponse:
    return MenuVersionResponse(
        id=row.id,
        version=row.version,
        note=row.note or "",
        restored_from=row.restored_from,
        created_by=row.created_by,
        created_at=row.created_at,
        added=len(diff.added) if diff else 0,
        removed=len(diff.removed) if diff else 0,
    )


@router.get(
    "/company/", response_model=CompanyMenuResponse, dependencies=[Depends(RequirePermission("menu_studio.read"))]
)
async def get_company_menu(
    session: SessionDep, user_id: CurrentUserId, user_payload: CurrentUserPayload
) -> CompanyMenuResponse:
    """The live company menu and the caller's effective view of it (role applied)."""
    service = _service(session, user_id, user_payload)
    live = await service.live()
    personal = await service.personal()
    return CompanyMenuResponse(
        version=live.version if live else None,
        published_at=live.created_at if live else None,
        payload=live.payload if live else None,
        effective=effective_menu(live.payload if live else None, personal.role),
        personal=personal,
        can_publish=_is_admin(user_payload),
    )


@router.get(
    "/company/versions/",
    response_model=MenuVersionListResponse,
    dependencies=[Depends(RequirePermission("menu_studio.read"))],
)
async def list_versions(
    session: SessionDep, user_id: CurrentUserId, user_payload: CurrentUserPayload
) -> MenuVersionListResponse:
    """Published versions, newest first, each with rows added and removed."""
    service = _service(session, user_id, user_payload)
    items = [_version(row, diff) for row, diff in await service.versions()]
    return MenuVersionListResponse(items=items, total=len(items), limit=max(len(items), 1))


@router.post(
    "/company/versions/",
    response_model=PublishResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(RequirePermission("menu_studio.publish"))],
)
async def publish_version(
    body: PublishRequest, session: SessionDep, user_id: CurrentUserId, user_payload: CurrentUserPayload
) -> PublishResponse:
    """Publish a new company menu version."""
    service = _service(session, user_id, user_payload)
    try:
        row, findings, diff = await service.publish(body.payload, note=body.note)
    except MenuStudioError as exc:
        raise _http(exc) from exc
    return PublishResponse(version=_version(row, diff), findings=findings, diff=diff)


@router.post(
    "/company/versions/{version_id}/restore/",
    response_model=PublishResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(RequirePermission("menu_studio.publish"))],
)
async def restore_version(
    version_id: uuid.UUID, session: SessionDep, user_id: CurrentUserId, user_payload: CurrentUserPayload
) -> PublishResponse:
    """Publish an old version again as the newest one."""
    service = _service(session, user_id, user_payload)
    try:
        row, findings, diff = await service.restore(version_id)
    except MenuStudioError as exc:
        raise _http(exc) from exc
    return PublishResponse(version=_version(row, diff), findings=findings, diff=diff)


@router.get("/company/preview/", dependencies=[Depends(RequirePermission("menu_studio.read"))])
async def preview_role(
    session: SessionDep,
    user_id: CurrentUserId,
    user_payload: CurrentUserPayload,
    role: str | None = Query(default=None, max_length=40),
) -> dict[str, Any]:
    """The live menu as one role sees it."""
    if role is not None and role not in MENU_ROLES:
        raise HTTPException(status_code=422, detail=translate("errors.unknown_role", locale=get_locale(), role=role))
    live = await _service(session, user_id, user_payload).live()
    return {"version": live.version if live else None, "menu": effective_menu(live.payload if live else None, role)}


@router.get("/company/export/", dependencies=[Depends(RequirePermission("menu_studio.read"))])
async def export_menu(session: SessionDep, user_id: CurrentUserId, user_payload: CurrentUserPayload) -> JSONResponse:
    """The live company menu as a downloadable ``oe.menu/1`` file."""
    live = await _service(session, user_id, user_payload).live()
    if live is None:
        raise HTTPException(status_code=404, detail=translate("errors.menu_not_found", locale=get_locale()))
    return JSONResponse(
        content=live.payload,
        headers={"Content-Disposition": f'attachment; filename="company-menu-v{live.version}.json"'},
    )


@router.post(
    "/company/import/",
    response_model=ImportResponse,
    dependencies=[Depends(RequirePermission("menu_studio.publish"))],
)
async def import_menu(
    session: SessionDep,
    user_id: CurrentUserId,
    user_payload: CurrentUserPayload,
    document: dict[str, Any] = Body(...),
    dry_run: bool = Query(default=True),
) -> ImportResponse:
    """Validate an exported menu; dry run (default) only returns what would change."""
    if len(str(document)) > MAX_IMPORT_KEYS * 100:
        raise HTTPException(status_code=413, detail=translate("errors.menu_file_too_large", locale=get_locale()))
    service = _service(session, user_id, user_payload)
    valid, findings, diff, clean, row = await service.import_menu(document, dry_run=dry_run)
    return ImportResponse(
        dry_run=dry_run,
        valid=valid,
        findings=findings,
        diff=diff,
        payload=clean,
        version=_version(row, diff) if row else None,
    )


@router.get(
    "/company/templates/",
    response_model=TemplateListResponse,
    dependencies=[Depends(RequirePermission("menu_studio.read"))],
)
async def list_templates(
    session: SessionDep, user_id: CurrentUserId, user_payload: CurrentUserPayload
) -> TemplateListResponse:
    """Own templates, then those the active country pack ships."""
    own = [
        TemplateResponse(id=str(t.id), name=t.name, source="own", payload=t.payload)
        for t in await _service(session, user_id, user_payload).templates()
    ]
    pack = _pack_data(None)
    shipped = [
        TemplateResponse(
            id=str(t["id"]),
            name=str(t.get("name") or t["id"]),
            name_key=t.get("name_key"),
            source="pack",
            pack_slug=pack.slug,
            for_presets=list(t.get("for_presets") or []),
            modules=list(t.get("modules") or []),
        )
        for t in pack.menu_templates
    ]
    items = own + shipped
    return TemplateListResponse(items=items, total=len(items), limit=max(len(items), 1))


@router.post(
    "/company/templates/",
    response_model=TemplateResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(RequirePermission("menu_studio.publish"))],
)
async def save_template(
    body: TemplateCreate, session: SessionDep, user_id: CurrentUserId, user_payload: CurrentUserPayload
) -> TemplateResponse:
    """Save a menu as a company template."""
    try:
        row = await _service(session, user_id, user_payload).save_template(body.name, body.payload)
    except MenuStudioError as exc:
        raise _http(exc) from exc
    return TemplateResponse(id=str(row.id), name=row.name, source="own", payload=row.payload)


@router.delete(
    "/company/templates/{template_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(RequirePermission("menu_studio.publish"))],
)
async def delete_template(
    template_id: uuid.UUID, session: SessionDep, user_id: CurrentUserId, user_payload: CurrentUserPayload
) -> None:
    """Delete an own template."""
    try:
        await _service(session, user_id, user_payload).delete_template(template_id)
    except MenuStudioError as exc:
        raise _http(exc) from exc


@router.get("/me/", response_model=PersonalMenu, dependencies=[Depends(RequirePermission("menu_studio.personal"))])
async def get_personal(session: SessionDep, user_id: CurrentUserId, user_payload: CurrentUserPayload) -> PersonalMenu:
    """The caller's density, role view and the last company version they saw."""
    return await _service(session, user_id, user_payload).personal()


@router.put("/me/", response_model=PersonalMenu, dependencies=[Depends(RequirePermission("menu_studio.personal"))])
async def put_personal(
    body: PersonalMenu, session: SessionDep, user_id: CurrentUserId, user_payload: CurrentUserPayload
) -> PersonalMenu:
    """Save the caller's own menu settings; any user may, it changes only their menu."""
    try:
        return await _service(session, user_id, user_payload).save_personal(body)
    except MenuStudioError as exc:
        raise _http(exc) from exc


def _pack_data(slug: str | None) -> PackMenuData:
    from app.core.partner_pack.discovery import get_active_pack, get_pack_by_slug

    pack = get_pack_by_slug(slug) if slug else get_active_pack()
    if pack is None:
        return PackMenuData(slug=None, country=None)
    return PackMenuData(
        slug=pack.slug,
        country=pack.market_country_code,
        menu_recommendations=[r.model_dump() for r in pack.menu_recommendations],
        menu_templates=[t.model_dump() for t in pack.menu_templates],
        menu_labels=pack.menu_labels,
    )


@router.get("/pack/", response_model=PackMenuData, dependencies=[Depends(RequirePermission("menu_studio.read"))])
async def get_pack_menu_data(
    slug: str | None = Query(default=None, pattern=r"^[a-z][a-z0-9\-]{2,40}$"),
) -> PackMenuData:
    """Recommendations a country pack declares: the active pack, or ``slug`` (a project's pack)."""
    return _pack_data(slug)
