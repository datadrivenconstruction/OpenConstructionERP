# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠Rebar schedule API routes.

Mounted at ``/api/v1/rebar-schedule``.

    GET    /super-groups                     - the format's super-groups and rule set
    POST   /preview                          - parse and validate without storing
    POST   /preview/file                     - dry-run an uploaded ABS file
    POST   /imports?project_id=X             - import an ABS file
    GET    /imports?project_id=X             - list a project's imports
    GET    /imports/{import_id}              - one import
    DELETE /imports/{import_id}              - delete an import and its shapes
    GET    /imports/{import_id}/shapes       - the bending shapes of one import
    GET    /imports/{import_id}/cutting      - bars and weight per bar diameter
    GET    /imports/{import_id}/export       - write the shapes back out as .abs
    GET    /shape-codes                      - BS 8666 and IS 2502 shape codes and formulas
    GET    /bbs?project_id=X                 - manual bar bending schedule with totals
    POST   /bbs                              - add a bar mark
    PATCH  /bbs/{entry_id}                   - edit a bar mark
    DELETE /bbs/{entry_id}                   - delete a bar mark
    GET    /bbs/validation?project_id=X      - bar_bending_schedule rule set
    GET    /bbs/export.csv?project_id=X      - the schedule as CSV
    GET    /bbs/from-drawing?drawing_id=X    - bar-mark callouts read from a drawing, as suggestions
    GET    /members/page?project_id=X&name=N - one member with bars, cutting list, ties, drawing, inspections
    GET    /members/options?project_id=X     - drawing sheets and inspections a member can link to
    POST   /members                          - set a member up and confirm its bars
    PATCH  /members/{member_id}              - edit a member
    DELETE /members/{member_id}              - remove the member page, the bars stay
    POST   /members/{member_id}/bars         - confirm more bars of the member
    DELETE /members/{member_id}/bars/{entry_id} - take a bar off the member

Reads need ``rebar_schedule.read``, importing needs ``rebar_schedule.import``,
deleting needs ``rebar_schedule.delete``. Every project-scoped route also
verifies the caller may reach the project.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from fastapi.responses import Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.i18n import t
from app.dependencies import (
    CurrentUserId,
    RequirePermission,
    SessionDep,
    verify_project_access,
)
from app.modules.rebar_schedule.abs_format import MAX_RECORD_LENGTH, SUPER_GROUP_KINDS, SUPER_GROUPS
from app.modules.rebar_schedule.bar_marks import suggest_from_entities
from app.modules.rebar_schedule.bbs import shape_codes
from app.modules.rebar_schedule.bbs_service import BarBendingService
from app.modules.rebar_schedule.bbs_validators import DEFAULT_LAP_MULTIPLE, DEFAULT_TOLERANCE_PCT
from app.modules.rebar_schedule.member_service import RebarMemberService
from app.modules.rebar_schedule.models import RebarMember
from app.modules.rebar_schedule.schemas import (
    AbsPreviewRequest,
    AbsPreviewResponse,
    BarMarkSuggestionResponse,
    BarMarkSuggestionsResponse,
    BbsEntryCreate,
    BbsEntryResponse,
    BbsEntryUpdate,
    BbsScheduleResponse,
    BbsValidationResponse,
    CuttingItem,
    MemberBarsRequest,
    MemberOptions,
    RebarImportListResponse,
    RebarImportResponse,
    RebarImportResult,
    RebarMemberCreate,
    RebarMemberPage,
    RebarMemberUpdate,
    RebarShapeListResponse,
    RebarShapeResponse,
    ShapeCodeInfo,
    SuperGroupInfo,
    SuperGroupsResponse,
)
from app.modules.rebar_schedule.service import RebarScheduleError, RebarScheduleService
from app.modules.rebar_schedule.validators import RULE_SET, RULES

router = APIRouter()

_READ = Depends(RequirePermission("rebar_schedule.read"))
_IMPORT = Depends(RequirePermission("rebar_schedule.import"))
_DELETE = Depends(RequirePermission("rebar_schedule.delete"))
_EDIT = Depends(RequirePermission("rebar_schedule.edit"))

#: The standard's compactness target is 1000 characters per shape. A bending
#: schedule of ten thousand shapes is already an outlier, so this cap is
#: generous while still keeping an accidental upload of the wrong file from
#: being parsed line by line.
MAX_UPLOAD_BYTES = 16 * 1024 * 1024


def _service(session: AsyncSession) -> RebarScheduleService:
    return RebarScheduleService(session)


# ── Format vocabulary (static lookup) ─────────────────────────────────────


@router.get("/super-groups", response_model=SuperGroupsResponse, include_in_schema=False, dependencies=[_READ])
@router.get("/super-groups/", response_model=SuperGroupsResponse, dependencies=[_READ])
async def list_super_groups() -> SuperGroupsResponse:
    """Return the super-groups the format defines and the rule set that checks them.

    ``kind`` is an i18n key rather than a label, so the frontend names each
    super-group in the reader's language instead of showing the German
    identifier the standard uses on the wire.
    """
    return SuperGroupsResponse(
        groups=[SuperGroupInfo(code=code, kind=SUPER_GROUP_KINDS[code]) for code in SUPER_GROUPS],
        rule_set=RULE_SET,
        rule_ids=[rule.rule_id for rule in RULES],
        max_record_length=MAX_RECORD_LENGTH,
    )


# ── Dry run ───────────────────────────────────────────────────────────────


@router.post("/preview", response_model=AbsPreviewResponse, include_in_schema=False, dependencies=[_READ])
@router.post("/preview/", response_model=AbsPreviewResponse, dependencies=[_READ])
async def preview(payload: AbsPreviewRequest, session: SessionDep) -> AbsPreviewResponse:
    """Parse and validate ABS content without storing anything.

    Lets an estimator see what a file says, and what is wrong with it, before
    deciding to take it into the project.
    """
    try:
        result = await _service(session).preview(payload.content, locale=payload.locale)
    except RebarScheduleError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    return AbsPreviewResponse.model_validate(result)


@router.post("/preview/file", response_model=AbsPreviewResponse, include_in_schema=False, dependencies=[_READ])
@router.post("/preview/file/", response_model=AbsPreviewResponse, dependencies=[_READ])
async def preview_file(
    session: SessionDep,
    locale: str | None = Query(default=None, max_length=16),
    upload: UploadFile = File(...),
) -> AbsPreviewResponse:
    """Dry-run an uploaded ABS file, reading its bytes exactly as an import would.

    The text route above has to trust whoever decoded the file. A browser
    decodes as UTF-8, which turns each cp1252 umlaut a German CAD system writes
    into a replacement character and so breaks the checksum over that record.
    Taking the same multipart upload as ``POST /imports/`` sends the bytes
    through the one decoder the import uses, so the preview shows the
    checksums and the text the import will store.
    """
    content = await upload.read(MAX_UPLOAD_BYTES + 1)
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"File exceeds the {MAX_UPLOAD_BYTES} byte limit",
        )
    if not content.strip():
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="File is empty")
    try:
        result = await _service(session).preview(content, locale=locale)
    except RebarScheduleError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    return AbsPreviewResponse.model_validate(result)


# ── Imports ───────────────────────────────────────────────────────────────


@router.post(
    "/imports",
    response_model=RebarImportResult,
    status_code=status.HTTP_201_CREATED,
    include_in_schema=False,
    dependencies=[_IMPORT],
)
@router.post(
    "/imports/",
    response_model=RebarImportResult,
    status_code=status.HTTP_201_CREATED,
    dependencies=[_IMPORT],
)
async def import_schedule(
    session: SessionDep,
    user_id: CurrentUserId,
    project_id: uuid.UUID = Query(...),
    locale: str | None = Query(default=None, max_length=16),
    upload: UploadFile = File(...),
) -> RebarImportResult:
    """Import an ABS file into a project.

    The file is parsed, validated against the ``bvbs_abs`` rule set and stored
    with its findings. A file that fails validation is still stored, so each
    finding can be shown against the shape it came from; the import's
    ``validation_status`` says whether it is clean.

    Re-uploading bytes already imported into this project returns the existing
    import untouched, with ``duplicate`` set.
    """
    await verify_project_access(project_id, user_id, session)
    content = await upload.read(MAX_UPLOAD_BYTES + 1)
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"File exceeds the {MAX_UPLOAD_BYTES} byte limit",
        )
    if not content.strip():
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="File is empty")
    try:
        result = await _service(session).import_file(
            project_id,
            upload.filename or "schedule.abs",
            content,
            created_by=user_id,
            locale=locale,
        )
    except RebarScheduleError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    await session.commit()
    return RebarImportResult(
        import_record=RebarImportResponse.model_validate(result["import_record"]),
        validation=result["validation"],
        duplicate=result["duplicate"],
    )


@router.get("/imports", response_model=RebarImportListResponse, include_in_schema=False, dependencies=[_READ])
@router.get("/imports/", response_model=RebarImportListResponse, dependencies=[_READ])
async def list_imports(
    session: SessionDep,
    user_id: CurrentUserId,
    project_id: uuid.UUID = Query(...),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=200),
    validation_status: str | None = Query(default=None, max_length=16),
) -> RebarImportListResponse:
    """List a project's imported bending schedules, newest first."""
    await verify_project_access(project_id, user_id, session)
    rows, total = await _service(session).list_imports(
        project_id,
        offset=offset,
        limit=limit,
        validation_status=validation_status,
    )
    return RebarImportListResponse(
        items=[RebarImportResponse.model_validate(row) for row in rows],
        total=total,
        offset=offset,
        limit=limit,
    )


@router.get("/imports/{import_id}", response_model=RebarImportResponse, dependencies=[_READ])
async def get_import(import_id: uuid.UUID, session: SessionDep, user_id: CurrentUserId) -> RebarImportResponse:
    """Get one import."""
    service = _service(session)
    try:
        record = await service.get_import(import_id)
    except RebarScheduleError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    await verify_project_access(record.project_id, user_id, session)
    return RebarImportResponse.model_validate(record)


@router.delete("/imports/{import_id}", status_code=status.HTTP_204_NO_CONTENT, dependencies=[_DELETE])
async def delete_import(import_id: uuid.UUID, session: SessionDep, user_id: CurrentUserId) -> Response:
    """Delete an import and every shape that came in with it."""
    service = _service(session)
    try:
        record = await service.get_import(import_id)
    except RebarScheduleError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    await verify_project_access(record.project_id, user_id, session)
    await service.delete_import(import_id)
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ── Shapes ────────────────────────────────────────────────────────────────


@router.get("/imports/{import_id}/shapes", response_model=RebarShapeListResponse, dependencies=[_READ])
async def list_shapes(
    import_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=200, ge=1, le=1000),
    super_group: str | None = Query(default=None, max_length=4),
) -> RebarShapeListResponse:
    """List one import's bending shapes, in the order the file held them."""
    service = _service(session)
    try:
        record = await service.get_import(import_id)
    except RebarScheduleError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    await verify_project_access(record.project_id, user_id, session)
    rows, total = await service.list_shapes(import_id, offset=offset, limit=limit, super_group=super_group)
    return RebarShapeListResponse(
        items=[RebarShapeResponse.model_validate(row) for row in rows],
        total=total,
        offset=offset,
        limit=limit,
    )


@router.get("/imports/{import_id}/cutting", response_model=list[CuttingItem], dependencies=[_READ])
async def cutting_summary(
    import_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
) -> list[CuttingItem]:
    """Bars and steel weight per bar diameter, for ordering and cutting."""
    service = _service(session)
    try:
        record = await service.get_import(import_id)
    except RebarScheduleError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    await verify_project_access(record.project_id, user_id, session)
    return await service.cutting_summary(import_id)


@router.get("/imports/{import_id}/export", dependencies=[_READ])
async def export_schedule(
    import_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    super_group: str | None = Query(default=None, max_length=4),
) -> Response:
    """Write an import's shapes back out as an ABS file.

    Without ``super_group`` the bytes are exactly the bytes that came in: each
    shape is written from the line it was parsed from, because the checksum
    covers those characters and a bending shop cannot tell a re-render from an
    edit.
    """
    service = _service(session)
    try:
        record = await service.get_import(import_id)
    except RebarScheduleError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    await verify_project_access(record.project_id, user_id, session)
    payload = await service.export(import_id, super_group=super_group)
    name = record.filename if record.filename.lower().endswith(".abs") else f"{record.filename}.abs"
    return Response(
        content=payload,
        media_type="text/plain; charset=us-ascii",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


# ── Manual bar bending schedule ───────────────────────────────────────────


@router.get("/shape-codes", response_model=list[ShapeCodeInfo], include_in_schema=False, dependencies=[_READ])
@router.get("/shape-codes/", response_model=list[ShapeCodeInfo], dependencies=[_READ])
async def list_shape_codes() -> list[ShapeCodeInfo]:
    """Shape codes and cut-length formulas of every standard in the data file."""
    return [ShapeCodeInfo(**s) for s in shape_codes()]


@router.get("/bbs", response_model=BbsScheduleResponse, include_in_schema=False, dependencies=[_READ])
@router.get("/bbs/", response_model=BbsScheduleResponse, dependencies=[_READ])
async def list_bbs(
    session: SessionDep, user_id: CurrentUserId, project_id: uuid.UUID = Query(...)
) -> BbsScheduleResponse:
    await verify_project_access(project_id, user_id, session)
    return BbsScheduleResponse.model_validate(
        await BarBendingService(session).schedule(project_id), from_attributes=True
    )


@router.post("/bbs", response_model=BbsEntryResponse, status_code=201, include_in_schema=False, dependencies=[_EDIT])
@router.post("/bbs/", response_model=BbsEntryResponse, status_code=201, dependencies=[_EDIT])
async def create_bbs_entry(body: BbsEntryCreate, session: SessionDep, user_id: CurrentUserId) -> BbsEntryResponse:
    await verify_project_access(body.project_id, user_id, session)
    row = await BarBendingService(session).create(body, user_id)
    await session.commit()
    return BbsEntryResponse.model_validate(row)


@router.get("/bbs/validation", response_model=BbsValidationResponse, include_in_schema=False, dependencies=[_READ])
@router.get("/bbs/validation/", response_model=BbsValidationResponse, dependencies=[_READ])
async def validate_bbs(
    session: SessionDep,
    user_id: CurrentUserId,
    project_id: uuid.UUID = Query(...),
    lap_multiple: Decimal = Query(default=DEFAULT_LAP_MULTIPLE, gt=0, le=200),
    tolerance_pct: Decimal = Query(default=DEFAULT_TOLERANCE_PCT, ge=0, le=100),
) -> BbsValidationResponse:
    await verify_project_access(project_id, user_id, session)
    result = await BarBendingService(session).validate(
        project_id, lap_multiple=lap_multiple, tolerance_pct=tolerance_pct
    )
    return BbsValidationResponse(**result)


@router.get(
    "/bbs/from-drawing", response_model=BarMarkSuggestionsResponse, include_in_schema=False, dependencies=[_READ]
)
@router.get("/bbs/from-drawing/", response_model=BarMarkSuggestionsResponse, dependencies=[_READ])
async def bar_marks_from_drawing(
    session: SessionDep, user_id: CurrentUserId, drawing_id: uuid.UUID = Query(...)
) -> BarMarkSuggestionsResponse:
    """Bar-mark callouts in the text of a converted drawing, as schedule suggestions.

    Nothing is stored: each suggestion carries a confidence score and is added to
    the schedule only when the estimator confirms it.
    """
    from app.modules.dwg_takeoff.service import DwgTakeoffService  # noqa: PLC0415

    dwg = DwgTakeoffService(session)
    drawing = await dwg.get_drawing(drawing_id)
    await verify_project_access(drawing.project_id, user_id, session)
    entities = await dwg.get_entities(drawing_id)
    texts = sum(1 for e in entities if e.get("type") == "TEXT")
    return BarMarkSuggestionsResponse(
        drawing_id=drawing_id,
        texts_read=texts,
        items=[BarMarkSuggestionResponse(**s.as_dict()) for s in suggest_from_entities(entities)],
    )


@router.get("/bbs/export.csv", dependencies=[_READ])
async def export_bbs_csv(session: SessionDep, user_id: CurrentUserId, project_id: uuid.UUID = Query(...)) -> Response:
    await verify_project_access(project_id, user_id, session)
    body = await BarBendingService(session).csv(project_id)
    return Response(
        content=body,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="bar_bending_schedule.csv"'},
    )


@router.patch("/bbs/{entry_id}", response_model=BbsEntryResponse, dependencies=[_EDIT])
async def update_bbs_entry(
    entry_id: uuid.UUID, body: BbsEntryUpdate, session: SessionDep, user_id: CurrentUserId
) -> BbsEntryResponse:
    service = BarBendingService(session)
    row = await service.entry(entry_id)
    await verify_project_access(row.project_id, user_id, session)
    row = await service.update(row, body)
    await session.commit()
    return BbsEntryResponse.model_validate(row)


@router.delete("/bbs/{entry_id}", status_code=status.HTTP_204_NO_CONTENT, dependencies=[_EDIT])
async def delete_bbs_entry(entry_id: uuid.UUID, session: SessionDep, user_id: CurrentUserId) -> Response:
    service = BarBendingService(session)
    row = await service.entry(entry_id)
    await verify_project_access(row.project_id, user_id, session)
    await service.delete(row)
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ── Member page ───────────────────────────────────────────────────────────


async def _member_page(service: RebarMemberService, member: RebarMember) -> RebarMemberPage:
    page = await service.page(member.project_id, member, member.name)
    return RebarMemberPage.model_validate(page)


async def _own_member(service: RebarMemberService, member_id: uuid.UUID, user_id: str) -> RebarMember:
    row = await service.member(member_id)
    session = service.session
    await verify_project_access(row.project_id, user_id, session)
    return row


@router.get("/members/page", response_model=RebarMemberPage, include_in_schema=False, dependencies=[_READ])
@router.get("/members/page/", response_model=RebarMemberPage, dependencies=[_READ])
async def member_page(
    session: SessionDep,
    user_id: CurrentUserId,
    project_id: uuid.UUID = Query(...),
    name: str | None = Query(default=None, min_length=1, max_length=120),
    member_id: uuid.UUID | None = Query(default=None),
) -> RebarMemberPage:
    """One member by id, or by the name its bars carry when it is not set up yet."""
    await verify_project_access(project_id, user_id, session)
    service = RebarMemberService(session)
    if member_id is not None:
        row = await service.member(member_id)
        if row.project_id != project_id:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail=t("api_errors.rebar_member_not_found"))
        return await _member_page(service, row)
    if not name or not name.strip():
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=t("api_errors.rebar_member_not_found"))
    found = await service.by_name(project_id, name)
    return RebarMemberPage.model_validate(await service.page(project_id, found, name.strip()))


@router.get("/members/options", response_model=MemberOptions, include_in_schema=False, dependencies=[_READ])
@router.get("/members/options/", response_model=MemberOptions, dependencies=[_READ])
async def member_options(
    session: SessionDep, user_id: CurrentUserId, project_id: uuid.UUID = Query(...)
) -> MemberOptions:
    await verify_project_access(project_id, user_id, session)
    return MemberOptions.model_validate(await RebarMemberService(session).options(project_id), from_attributes=True)


@router.post("/members", response_model=RebarMemberPage, status_code=201, include_in_schema=False, dependencies=[_EDIT])
@router.post("/members/", response_model=RebarMemberPage, status_code=201, dependencies=[_EDIT])
async def create_member(body: RebarMemberCreate, session: SessionDep, user_id: CurrentUserId) -> RebarMemberPage:
    await verify_project_access(body.project_id, user_id, session)
    service = RebarMemberService(session)
    page = await _member_page(service, await service.create(body, user_id))
    await session.commit()
    return page


@router.patch("/members/{member_id}", response_model=RebarMemberPage, dependencies=[_EDIT])
async def update_member(
    member_id: uuid.UUID, body: RebarMemberUpdate, session: SessionDep, user_id: CurrentUserId
) -> RebarMemberPage:
    service = RebarMemberService(session)
    row = await _own_member(service, member_id, user_id)
    page = await _member_page(service, await service.update(row, body))
    await session.commit()
    return page


@router.delete("/members/{member_id}", status_code=status.HTTP_204_NO_CONTENT, dependencies=[_EDIT])
async def delete_member(member_id: uuid.UUID, session: SessionDep, user_id: CurrentUserId) -> Response:
    service = RebarMemberService(session)
    await service.delete(await _own_member(service, member_id, user_id))
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/members/{member_id}/bars", response_model=RebarMemberPage, dependencies=[_EDIT])
async def link_member_bars(
    member_id: uuid.UUID, body: MemberBarsRequest, session: SessionDep, user_id: CurrentUserId
) -> RebarMemberPage:
    service = RebarMemberService(session)
    row = await _own_member(service, member_id, user_id)
    await service.link(row, body.entry_ids)
    page = await _member_page(service, row)
    await session.commit()
    return page


@router.delete("/members/{member_id}/bars/{entry_id}", response_model=RebarMemberPage, dependencies=[_EDIT])
async def unlink_member_bar(
    member_id: uuid.UUID, entry_id: uuid.UUID, session: SessionDep, user_id: CurrentUserId
) -> RebarMemberPage:
    service = RebarMemberService(session)
    row = await _own_member(service, member_id, user_id)
    await service.unlink(row, entry_id)
    page = await _member_page(service, row)
    await session.commit()
    return page
