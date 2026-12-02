# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Opening request API.

Endpoints (``/api/v1/openings``):
    GET    /                         - list for a project (filters: status, level, host, source, q)
    POST   /                         - create by hand
    POST   /from-clash/              - create from a clash result
    POST   /from-bcf/                - create from a BCF topic
    POST   /from-markup/             - create from a sheet markup
    GET    /stats/                   - register KPIs
    GET    /register/                - approved openings by level and host element
    GET    /export/register/         - approved register as a workbook or PDF
    POST   /export/register/file/    - file the register workbook in the project documents
    GET    /export/bcf/              - requests as a BCF archive
    GET    /presets/                 - fire-rating presets
    GET    /settings/  PUT /settings/ - numbering prefix, preset and its edits
    GET    /{id}  PATCH /{id}  DELETE /{id}
    POST   /{id}/transition/         - move along the workflow
    POST   /{id}/handoff/            - create the site inspection or punch item
"""

from __future__ import annotations

import asyncio
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from fastapi.responses import StreamingResponse

from app.core.register_context import (
    AcceptLanguageHeader,
    FormatQuery,
    LocaleQuery,
    generated_now,
    load_project_header,
    register_download,
)
from app.dependencies import (
    CurrentUserId,
    CurrentUserPayload,
    RequirePermission,
    SessionDep,
    verify_project_access,
)
from app.modules.openings.models import OpeningRequest
from app.modules.openings.presets import list_presets
from app.modules.openings.register_export import (
    CATALOGUE,
    opening_register,
    opening_register_filename,
    resolve_register_locale,
)
from app.modules.openings.schemas import (
    OpeningCreate,
    OpeningFromBcf,
    OpeningFromClash,
    OpeningFromMarkup,
    OpeningHandoff,
    OpeningListResponse,
    OpeningResponse,
    OpeningSettingsResponse,
    OpeningSettingsUpdate,
    OpeningStats,
    OpeningTransition,
    OpeningUpdate,
)
from app.modules.openings.service import TRANSITION_PERMISSION, TRANSITIONS, OpeningService

router = APIRouter(tags=["openings"])

_READ = [Depends(RequirePermission("openings.read"))]
_CREATE = [Depends(RequirePermission("openings.create"))]


def _out(item: OpeningRequest) -> OpeningResponse:
    response = OpeningResponse.model_validate(item)
    response.allowed_transitions = sorted(TRANSITIONS.get(item.status, frozenset()))
    response.validation_warnings = list(getattr(item, "validation_warnings", None) or [])
    return response


async def _owned(service: OpeningService, opening_id: uuid.UUID, user_id: str) -> OpeningRequest:
    opening = await service.get(opening_id)
    await verify_project_access(opening.project_id, user_id, service.session)
    return opening


@router.get("/", response_model=OpeningListResponse, dependencies=_READ)
async def list_openings(
    session: SessionDep,
    user_id: CurrentUserId,
    project_id: uuid.UUID = Query(...),
    status_filter: list[str] | None = Query(default=None, alias="status"),
    level: str | None = Query(default=None),
    host_stable_id: str | None = Query(default=None),
    source_kind: str | None = Query(default=None),
    source_id: str | None = Query(default=None),
    q: str | None = Query(default=None, max_length=200),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=500),
) -> OpeningListResponse:
    await verify_project_access(project_id, user_id, session)
    rows, total = await OpeningService(session).repo.list_for_project(
        project_id,
        offset=offset,
        limit=limit,
        statuses=status_filter,
        level=level,
        host_stable_id=host_stable_id,
        source_kind=source_kind,
        source_id=source_id,
        search=q,
    )
    return OpeningListResponse(items=[_out(r) for r in rows], total=total, offset=offset, limit=limit)


@router.post("/", response_model=OpeningResponse, status_code=201, dependencies=_CREATE)
async def create_opening(data: OpeningCreate, session: SessionDep, user_id: CurrentUserId) -> OpeningResponse:
    await verify_project_access(data.project_id, user_id, session)
    return _out(await OpeningService(session).create(data, user_id))


async def _project_of(session: SessionDep, model: type, record_id: uuid.UUID, label: str) -> uuid.UUID:
    record = await session.get(model, record_id)
    if record is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"{label} not found")
    if hasattr(record, "project_id"):
        return record.project_id
    from app.modules.clash.models import ClashRun  # noqa: PLC0415

    run = await session.get(ClashRun, record.run_id)
    if run is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Clash run not found")
    return run.project_id


@router.post("/from-clash/", response_model=OpeningResponse, dependencies=_CREATE)
async def create_from_clash(
    data: OpeningFromClash, session: SessionDep, user_id: CurrentUserId, response: Response
) -> OpeningResponse:
    """Prefill host, penetrating element, size, level and coordinates from one clash; 200 when it already has one."""
    from app.modules.clash.models import ClashResult  # noqa: PLC0415

    await verify_project_access(
        await _project_of(session, ClashResult, data.result_id, "Clash result"), user_id, session
    )
    opening, created = await OpeningService(session).create_from_clash(data, user_id)
    response.status_code = 201 if created else 200
    return _out(opening)


@router.post("/from-bcf/", response_model=OpeningResponse, dependencies=_CREATE)
async def create_from_bcf(
    data: OpeningFromBcf, session: SessionDep, user_id: CurrentUserId, response: Response
) -> OpeningResponse:
    from app.modules.bcf.models import BCFTopic  # noqa: PLC0415

    await verify_project_access(await _project_of(session, BCFTopic, data.topic_id, "BCF topic"), user_id, session)
    opening, created = await OpeningService(session).create_from_bcf(data, user_id)
    response.status_code = 201 if created else 200
    return _out(opening)


@router.post("/from-markup/", response_model=OpeningResponse, dependencies=_CREATE)
async def create_from_markup(
    data: OpeningFromMarkup, session: SessionDep, user_id: CurrentUserId, response: Response
) -> OpeningResponse:
    from app.modules.markups.models import Markup  # noqa: PLC0415

    await verify_project_access(await _project_of(session, Markup, data.markup_id, "Markup"), user_id, session)
    opening, created = await OpeningService(session).create_from_markup(data, user_id)
    response.status_code = 201 if created else 200
    return _out(opening)


@router.get("/stats/", response_model=OpeningStats, dependencies=_READ)
async def opening_stats(
    session: SessionDep, user_id: CurrentUserId, project_id: uuid.UUID = Query(...)
) -> OpeningStats:
    await verify_project_access(project_id, user_id, session)
    return OpeningStats(**await OpeningService(session).stats(project_id))


@router.get("/register/", response_model=OpeningListResponse, dependencies=_READ)
async def approved_register(
    session: SessionDep,
    user_id: CurrentUserId,
    project_id: uuid.UUID = Query(...),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=500, ge=1, le=500),
) -> OpeningListResponse:
    """Approved, built and verified openings ordered by level, then host element."""
    await verify_project_access(project_id, user_id, session)
    rows = await OpeningService(session).approved_register(project_id)
    return OpeningListResponse(
        items=[_out(r) for r in rows[offset : offset + limit]], total=len(rows), offset=offset, limit=limit
    )


async def _register_document(session: SessionDep, project_id: uuid.UUID, doc_locale: str):  # noqa: ANN202
    rows = await OpeningService(session).approved_register(project_id)
    project = await load_project_header(session, project_id)
    document = opening_register(
        rows,
        project=project,
        locale=doc_locale,
        generated=generated_now(CATALOGUE.tr(doc_locale, "datetime_format"), project),
    )
    return document, rows


@router.get("/export/register/", dependencies=_READ)
async def export_opening_register(
    session: SessionDep,
    user_id: CurrentUserId,
    project_id: uuid.UUID = Query(...),
    export_format: FormatQuery = "xlsx",
    locale: LocaleQuery = None,
    accept_language: AcceptLanguageHeader = None,
) -> StreamingResponse:
    """Download the approved opening register as a workbook or a PDF."""
    await verify_project_access(project_id, user_id, session)
    doc_locale = resolve_register_locale(locale, accept_language)
    document, _rows = await _register_document(session, project_id, doc_locale)
    return await register_download(
        document, export_format, lambda extension: opening_register_filename(doc_locale, extension)
    )


@router.post("/export/register/file/", dependencies=[Depends(RequirePermission("openings.update"))])
async def file_opening_register(
    session: SessionDep,
    user_id: CurrentUserId,
    project_id: uuid.UUID = Query(...),
    locale: LocaleQuery = None,
    accept_language: AcceptLanguageHeader = None,
) -> dict[str, object]:
    """Store the register workbook in the project documents (a new revision when it exists) and link each opening."""
    from app.core.register_export import build_register_xlsx  # noqa: PLC0415

    await verify_project_access(project_id, user_id, session)
    doc_locale = resolve_register_locale(locale, accept_language)
    document, rows = await _register_document(session, project_id, doc_locale)
    workbook = await asyncio.to_thread(build_register_xlsx, document)
    doc = await OpeningService(session).file_register_to_cde(
        project_id, workbook.getvalue(), opening_register_filename(doc_locale, "xlsx"), user_id, rows
    )
    return {"document_id": str(doc.id), "name": doc.name, "count": len(rows), "locale": doc_locale}


@router.get("/export/bcf/", dependencies=_READ)
async def export_openings_bcf(
    session: SessionDep,
    user_id: CurrentUserId,
    project_id: uuid.UUID = Query(...),
    ids: list[uuid.UUID] | None = Query(default=None),
    status_filter: list[str] | None = Query(default=None, alias="status"),
    version: str = Query(default="2.1", pattern=r"^(2\.1|3\.0)$"),
) -> Response:
    """Opening requests as BCF topics, readable by any BCF-capable coordination tool."""
    await verify_project_access(project_id, user_id, session)
    try:
        from app.modules.openings.bcf_export import export_openings_bcf as build  # noqa: PLC0415

        archive, count = await build(
            session, project_id, ids=ids, statuses=status_filter, version=version, author=str(user_id)
        )
    except ImportError as exc:
        raise HTTPException(status_code=status.HTTP_501_NOT_IMPLEMENTED, detail="BCF module is not installed") from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return Response(
        content=archive,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": f"attachment; filename=openings_{project_id}.bcfzip",
            "X-Topic-Count": str(count),
        },
    )


@router.get("/presets/", dependencies=_READ)
async def presets() -> list[dict[str, str]]:
    return list_presets()


@router.get("/settings/", response_model=OpeningSettingsResponse, dependencies=_READ)
async def get_settings(
    session: SessionDep, user_id: CurrentUserId, project_id: uuid.UUID = Query(...)
) -> OpeningSettingsResponse:
    await verify_project_access(project_id, user_id, session)
    return OpeningSettingsResponse(**await OpeningService(session).settings_view(project_id))


@router.put(
    "/settings/",
    response_model=OpeningSettingsResponse,
    dependencies=[Depends(RequirePermission("openings.settings"))],
)
async def put_settings(
    data: OpeningSettingsUpdate, session: SessionDep, user_id: CurrentUserId, project_id: uuid.UUID = Query(...)
) -> OpeningSettingsResponse:
    await verify_project_access(project_id, user_id, session)
    return OpeningSettingsResponse(**await OpeningService(session).update_settings(project_id, data))


@router.get("/{opening_id}", response_model=OpeningResponse, dependencies=_READ)
async def get_opening(opening_id: uuid.UUID, session: SessionDep, user_id: CurrentUserId) -> OpeningResponse:
    return _out(await _owned(OpeningService(session), opening_id, user_id))


@router.patch(
    "/{opening_id}", response_model=OpeningResponse, dependencies=[Depends(RequirePermission("openings.update"))]
)
async def update_opening(
    opening_id: uuid.UUID, data: OpeningUpdate, session: SessionDep, user_id: CurrentUserId
) -> OpeningResponse:
    service = OpeningService(session)
    await _owned(service, opening_id, user_id)
    return _out(await service.update(opening_id, data, user_id))


@router.delete("/{opening_id}", status_code=204, dependencies=[Depends(RequirePermission("openings.delete"))])
async def delete_opening(opening_id: uuid.UUID, session: SessionDep, user_id: CurrentUserId) -> Response:
    service = OpeningService(session)
    await _owned(service, opening_id, user_id)
    await service.delete(opening_id)
    return Response(status_code=204)


@router.post("/{opening_id}/transition/", response_model=OpeningResponse, dependencies=_READ)
async def transition_opening(
    opening_id: uuid.UUID,
    data: OpeningTransition,
    session: SessionDep,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
) -> OpeningResponse:
    """Decisions need ``openings.approve``; built and verified need ``openings.verify``."""
    needed = TRANSITION_PERMISSION.get(data.to_status)
    if needed is None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"{data.to_status!r} is not set by hand")
    await RequirePermission(needed)(payload)
    service = OpeningService(session)
    await _owned(service, opening_id, user_id)
    return _out(await service.transition(opening_id, data.to_status, user_id=user_id, note=data.note))


@router.post(
    "/{opening_id}/handoff/",
    response_model=OpeningResponse,
    dependencies=[Depends(RequirePermission("openings.verify"))],
)
async def handoff_opening(
    opening_id: uuid.UUID, data: OpeningHandoff, session: SessionDep, user_id: CurrentUserId
) -> OpeningResponse:
    """Create the inspection or punch item that checks the opening and its seal on site."""
    service = OpeningService(session)
    opening = await _owned(service, opening_id, user_id)
    return _out(await service.handoff(opening, data.target, user_id=user_id))
