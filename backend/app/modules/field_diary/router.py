# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠Field Diary API routes (mounted at ``/api/v1/field-diary``).

Auth model:
    * ``POST /auth/request-magic-link/`` is **unauthenticated** - it
      provisions a magic-link + PIN for the supplied phone.
    * ``POST /auth/consume/`` is also unauthenticated - exchanges
      ``(token, pin)`` for a long-lived session token.
    * Every other endpoint depends on :class:`RequirePinPlusMagicLink`
      (validates ``Authorization: Bearer <session-token>`` AND
      ``X-Field-PIN`` header) AND :class:`RequireFieldModuleGrant`
      (dedicated permission stack, bypasses standard RBAC).
    * Grant endpoints use the standard internal RBAC because they are
      operator-facing: ``POST /grants/`` is admin-only; inviting, listing
      and revoking are for managers with access to the project.
"""

from __future__ import annotations

import logging
import uuid
from datetime import date
from pathlib import Path
from typing import Annotated

from fastapi import (
    APIRouter,
    Depends,
    File,
    Header,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.core.outsider_uploads import UploadPolicy, UploadRefusedError, check_file, extension_of, too_large
from app.core.storage import module_uploads_dir
from app.dependencies import (
    CurrentUserId,
    RequireRole,
    SessionDep,
    accessible_project_ids,
    verify_project_access,
)
from app.modules.field_diary.queue_owner import check_queue_owner
from app.modules.field_diary.schemas import (
    MAX_ATTACHMENT_BYTES,
    DiaryActivityCreate,
    DiaryActivityResponse,
    DiaryAttachmentResponse,
    DiaryEntryCreate,
    DiaryEntryResponse,
    DiaryEntryUpdate,
    FieldCaptureResponse,
    FieldCrewMemberResponse,
    FieldGrantListItem,
    FieldGrantListResponse,
    FieldHaulTicketCreate,
    FieldInspectionCreate,
    FieldInviteRequest,
    FieldInviteResponse,
    FieldMagicLinkConsume,
    FieldMagicLinkRequest,
    FieldMagicLinkRequestResponse,
    FieldModuleGrantCreate,
    FieldModuleGrantResponse,
    FieldNcrCreate,
    FieldOfflinePackResponse,
    FieldPunchCreate,
    FieldSafetyObservationCreate,
    FieldScheduleProgressCreate,
    FieldSessionResponse,
    FieldSyncBatch,
    FieldSyncOpResponse,
    FieldTodayResponse,
    is_iso_date,
)
from app.modules.field_diary.service import (
    FieldDiaryService,
    FieldSyncService,
    now_utc,
)

OFFLINE_PACK_PUNCH_CAP = 200
OFFLINE_PACK_INSPECTION_CAP = 100

router = APIRouter(tags=["field_diary"])
logger = logging.getLogger(__name__)

_bearer = HTTPBearer(auto_error=False)

# On-disk storage for field-diary attachments (mirrors RFI layout). Anchored
# on the platform data dir so the location does not follow the directory the
# process was started in.
ATTACHMENTS_DIR = module_uploads_dir("field_diary", "attachments")

#: What a site manager attaches from a phone or a site office.
ATTACHMENT_POLICY = UploadPolicy(
    extensions=frozenset(
        {".pdf", ".jpg", ".jpeg", ".png", ".gif", ".webp", ".heic", ".heif", ".tif", ".tiff"}
        | {".doc", ".docx", ".xls", ".xlsx", ".csv", ".txt", ".mp4", ".mov"}
    ),
    max_bytes_for={".mp4": MAX_ATTACHMENT_BYTES, ".mov": MAX_ATTACHMENT_BYTES},
    any_photo=True,
)


def _get_service(session: SessionDep) -> FieldDiaryService:
    return FieldDiaryService(session)


# ── Combined PIN + magic-link session dependency ──────────────────────────


class RequirePinPlusMagicLink:
    """Verify ``Authorization: Bearer <session-token>`` + ``X-Field-PIN``.

    Returns the live :class:`FieldSession` on success; raises 401 on any
    failure. The session is scoped to a single ``(user, project,
    module)`` tuple - callers should compare against the resource being
    accessed.
    """

    async def __call__(
        self,
        session: SessionDep,
        credentials: Annotated[
            HTTPAuthorizationCredentials | None,
            Depends(_bearer),
        ],
        x_field_pin: Annotated[str | None, Header(alias="X-Field-PIN")] = None,
    ):
        if credentials is None or not credentials.credentials:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Missing field session token",
                headers={"WWW-Authenticate": "Bearer"},
            )
        if not x_field_pin:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Missing X-Field-PIN header",
            )
        svc = FieldDiaryService(session)
        sess = await svc.verify_session(credentials.credentials, x_field_pin)
        if sess is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or expired field session",
            )
        return sess


require_field_session = RequirePinPlusMagicLink()


async def _require_field_module_grant(
    request: Request,
    session: SessionDep,
    field_session=Depends(require_field_session),
    x_queue_owner: Annotated[str | None, Header(alias="X-Queue-Owner")] = None,
):
    """Gate every diary endpoint on the dedicated module-grant table.

    Reads ``project_id`` from the live session (NOT from the URL -
    sessions are pinned to one project, no IDOR window).
    """
    check_queue_owner(field_session.user_id, x_queue_owner)
    svc = FieldDiaryService(session)
    ok = await svc.check_module_grant(
        field_session.user_id,
        field_session.project_id,
        field_session.module_key,
    )
    if not ok:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(f"No active field-module grant for module '{field_session.module_key}' on this project"),
        )
    return field_session


def _field_email(phone: str) -> str:
    return f"field+{phone.lstrip('+')}@field.local"


async def _provision_field_user(session, phone: str):
    """Find or create the no-password ``viewer`` row a field worker signs in as.

    A dedicated ``phone`` column on ``oe_users_user`` is a follow-up; the MVP
    encodes the number in the email local-part. The row cannot sign in to the
    main app: field access comes only from a ``oe_field_module_grant``.
    """
    from sqlalchemy import select
    from sqlalchemy.exc import IntegrityError

    from app.modules.users.models import User

    synth_email = _field_email(phone)
    result = await session.execute(select(User).where(User.email == synth_email))
    user = result.scalar_one_or_none()
    if user is None:
        user = User(
            email=synth_email,
            hashed_password="!FIELD_NO_PASSWORD!",
            full_name=f"Field worker {phone}",
            # Lowest role. The model default is ``editor``, which would put
            # an anonymously created row among the editors of the workspace.
            role="viewer",
            is_active=True,
        )
        try:
            async with session.begin_nested():
                session.add(user)
        except IntegrityError:  # another request has just created the same worker
            return (await session.execute(select(User).where(User.email == synth_email))).scalar_one()
        await session.refresh(user)
    return user


# ── Auth endpoints (unauthenticated) ──────────────────────────────────────


@router.post(
    "/auth/request-magic-link/",
    response_model=FieldMagicLinkRequestResponse,
    status_code=202,
)
async def request_magic_link(
    payload: FieldMagicLinkRequest,
    request: Request,
    session: SessionDep,
    service: FieldDiaryService = Depends(_get_service),
) -> FieldMagicLinkRequestResponse:
    """Mint a PIN-gated magic link for a field worker.

    Provisions an ``oe_users_user`` row for the phone number if one
    doesn't already exist (field workers may have never logged into the
    internal app). The user has no role + no permissions - access is
    granted exclusively via the ``oe_field_module_grant`` table.

    Always returns 202 with ``accepted=true`` to avoid leaking whether
    the phone is provisioned. Only with ``EXPOSE_DEV_AUTH_SECRETS=true``
    outside ``APP_ENV=production`` are the plaintext token + PIN returned,
    so the consume flow can be driven without an SMS provider. ``APP_DEBUG``
    alone never exposes them.

    The provisioned row is a ``viewer`` with an unusable password: it
    cannot sign in to the main app, and field access comes only from an
    admin-created grant. Anonymous callers are rate-limited per IP, per
    minute and per hour, because each new phone number writes a user row.
    """
    from app.core.rate_limiter import client_identifier, login_limiter, registration_limiter
    from app.modules.field_diary.service import dev_auth_secrets_exposed

    bucket = f"fieldlink_{client_identifier(request)}"
    allowed, _ = login_limiter.is_allowed(bucket)
    if allowed:
        allowed, _ = registration_limiter.is_allowed(bucket)
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many requests. Please wait and try again.",
            headers={"Retry-After": "60"},
        )

    user = await _provision_field_user(session, payload.phone)

    link, plain_token, plain_pin = await service.request_magic_link(
        phone=payload.phone,
        project_id=payload.project_id,
        module_key=payload.module_key,
        user_id=user.id,
    )

    if dev_auth_secrets_exposed():
        return FieldMagicLinkRequestResponse(
            accepted=True,
            dev_token=plain_token,
            dev_pin=plain_pin,
            expires_at=link.expires_at,
        )
    return FieldMagicLinkRequestResponse(accepted=True)


@router.post(
    "/auth/consume/",
    response_model=FieldSessionResponse,
    status_code=200,
)
async def consume_magic_link(
    payload: FieldMagicLinkConsume,
    service: FieldDiaryService = Depends(_get_service),
) -> FieldSessionResponse:
    sess, plain = await service.consume_magic_link(
        token=payload.token,
        pin=payload.pin,
    )
    return FieldSessionResponse(
        session_token=plain,
        expires_at=sess.expires_at,
        project_id=sess.project_id,
        user_id=sess.user_id,
        module_key=sess.module_key,
    )


# ── Diary entries ─────────────────────────────────────────────────────────


@router.get("/entries/", response_model=list[DiaryEntryResponse])
async def list_entries(
    field_session=Depends(_require_field_module_grant),
    project_id: uuid.UUID | None = Query(default=None),
    date_from: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    date_to: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=500),
    service: FieldDiaryService = Depends(_get_service),
) -> list[DiaryEntryResponse]:
    """List entries for the session's project (cross-project queries are
    silently scoped down to the session project - no IDOR window)."""
    for bound in (date_from, date_to):
        if bound is not None and not is_iso_date(bound):
            raise HTTPException(
                status_code=422,
                detail="date_from / date_to must be ISO YYYY-MM-DD",
            )
    target_project = field_session.project_id
    if project_id is not None and project_id != target_project:
        # Session is pinned to one project; reject mismatching ?project_id=.
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Session is scoped to a different project",
        )
    items = await service.list_diary_entries(
        target_project,
        date_from=date_from,
        date_to=date_to,
        offset=offset,
        limit=limit,
    )
    return [DiaryEntryResponse.model_validate(i) for i in items]


@router.post("/entries/", response_model=DiaryEntryResponse, status_code=201)
async def create_entry(
    payload: DiaryEntryCreate,
    field_session=Depends(_require_field_module_grant),
    service: FieldDiaryService = Depends(_get_service),
) -> DiaryEntryResponse:
    if payload.project_id != field_session.project_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Session is scoped to a different project",
        )
    entry = await service.create_diary_entry(
        payload,
        author_id=field_session.user_id,
    )
    return DiaryEntryResponse.model_validate(entry)


@router.get("/entries/{entry_id}/", response_model=DiaryEntryResponse)
async def get_entry(
    entry_id: uuid.UUID,
    field_session=Depends(_require_field_module_grant),
    service: FieldDiaryService = Depends(_get_service),
) -> DiaryEntryResponse:
    entry = await service.get_diary_entry(entry_id)
    if entry.project_id != field_session.project_id:
        # Hide existence - match HTTP 404 semantics used elsewhere.
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Diary entry not found",
        )
    return DiaryEntryResponse.model_validate(entry)


@router.patch("/entries/{entry_id}/", response_model=DiaryEntryResponse)
async def update_entry(
    entry_id: uuid.UUID,
    payload: DiaryEntryUpdate,
    field_session=Depends(_require_field_module_grant),
    service: FieldDiaryService = Depends(_get_service),
) -> DiaryEntryResponse:
    entry = await service.get_diary_entry(entry_id)
    if entry.project_id != field_session.project_id or entry.author_id != field_session.user_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Diary entry not found",
        )
    entry = await service.update_diary_entry(entry_id, payload)
    return DiaryEntryResponse.model_validate(entry)


@router.post(
    "/entries/{entry_id}/submit/",
    response_model=DiaryEntryResponse,
)
async def submit_entry(
    entry_id: uuid.UUID,
    field_session=Depends(_require_field_module_grant),
    service: FieldDiaryService = Depends(_get_service),
) -> DiaryEntryResponse:
    entry = await service.get_diary_entry(entry_id)
    if entry.project_id != field_session.project_id or entry.author_id != field_session.user_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Diary entry not found",
        )
    entry = await service.submit_diary_entry(entry_id)
    return DiaryEntryResponse.model_validate(entry)


@router.post(
    "/entries/{entry_id}/approve/",
    response_model=DiaryEntryResponse,
    dependencies=[Depends(RequireRole("manager"))],
)
async def approve_entry(
    entry_id: uuid.UUID,
    user_id: CurrentUserId,
    service: FieldDiaryService = Depends(_get_service),
) -> DiaryEntryResponse:
    """Approve a submitted diary entry, which is what costs its hours.

    Deliberately on standard RBAC rather than the field grant every other
    route here uses. The field session belongs to the worker whose hours these
    are, and a record that posts to a budget line cannot be signed off by the
    person it pays. The desktop timesheet has always worked this way; the
    service method existed to match it and simply had no endpoint, so no diary
    entry could be approved at all and the hours were costed on submit instead.
    """
    await verify_project_access(
        (await service.get_diary_entry(entry_id)).project_id,
        user_id,
        service.session,
    )
    entry = await service.approve_diary_entry(entry_id, approver_id=uuid.UUID(user_id))
    return DiaryEntryResponse.model_validate(entry)


@router.post(
    "/entries/{entry_id}/activities/",
    response_model=DiaryActivityResponse,
    status_code=201,
)
async def append_activity(
    entry_id: uuid.UUID,
    payload: DiaryActivityCreate,
    field_session=Depends(_require_field_module_grant),
    service: FieldDiaryService = Depends(_get_service),
) -> DiaryActivityResponse:
    entry = await service.get_diary_entry(entry_id)
    if entry.project_id != field_session.project_id or entry.author_id != field_session.user_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Diary entry not found",
        )
    activity = await service.append_activity(entry_id, payload)
    return DiaryActivityResponse.model_validate(activity)


@router.post(
    "/entries/by-date/{entry_date}/activities/",
    response_model=DiaryActivityResponse,
    status_code=201,
)
async def append_activity_by_date(
    entry_date: str,
    payload: DiaryActivityCreate,
    field_session=Depends(_require_field_module_grant),
    service: FieldDiaryService = Depends(_get_service),
) -> DiaryActivityResponse:
    """Append a time activity to the session author's diary entry for a date.

    Find-or-creates the ``(project, author, date)`` entry first, so an offline
    capture replayed from the field shell needs no server entry id. The date is
    validated as ISO ``YYYY-MM-DD``; the project + author come from the live
    session (no IDOR window - the URL carries no project).
    """
    if not is_iso_date(entry_date):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="entry_date must be ISO YYYY-MM-DD",
        )
    activity = await service.append_activity_by_date(
        project_id=field_session.project_id,
        author_id=field_session.user_id,
        entry_date=entry_date,
        data=payload,
        op_kind="field.diary.activity",
    )
    return DiaryActivityResponse.model_validate(activity)


@router.post(
    "/entries/{entry_id}/attachments/",
    response_model=DiaryAttachmentResponse,
    status_code=201,
)
async def upload_attachment(
    entry_id: uuid.UUID,
    file: UploadFile = File(...),
    field_session=Depends(_require_field_module_grant),
    service: FieldDiaryService = Depends(_get_service),
) -> DiaryAttachmentResponse:
    """Upload a photo, PDF, office file or short video to the author's entry.

    Checked against :data:`ATTACHMENT_POLICY` by name and by content. The filename
    supplied by the client is kept as metadata only; the on-disk storage key is
    server-derived to defuse path-traversal attempts.
    """
    entry = await service.get_diary_entry(entry_id)
    if entry.project_id != field_session.project_id or entry.author_id != field_session.user_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Diary entry not found",
        )

    try:
        content = await file.read(MAX_ATTACHMENT_BYTES + 1)
    except Exception as exc:
        logger.exception(
            "Unable to read field-diary attachment upload",
            extra={"entry_id": str(entry_id)},
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to read uploaded attachment",
        ) from exc

    try:
        if len(content) > MAX_ATTACHMENT_BYTES:
            raise too_large(MAX_ATTACHMENT_BYTES)
        mime_type = check_file(ATTACHMENT_POLICY, file.filename or "", content)
        await service.check_attachment_room(entry_id, ATTACHMENT_POLICY)
    except UploadRefusedError as refused:
        raise refused.http() from None

    from app.core.file_signature import ALLOWED_PHOTO_TYPES, SIGNATURE_BYTES_REQUIRED, detect
    from app.core.photo_evidence import prepare_stored_photo

    # A phone photo attached to the diary follows the platform GPS privacy default.
    if detect(content[:SIGNATURE_BYTES_REQUIRED]) in ALLOWED_PHOTO_TYPES:
        content, _exif, _original_sha = prepare_stored_photo(content)

    ext = extension_of(file.filename or "")
    safe_name = f"{entry_id}_{uuid.uuid4().hex[:8]}{ext}"
    filepath = ATTACHMENTS_DIR / safe_name
    # mkdir inside the try - it is the call that fails on an unwritable storage
    # root, and outside it the failure never reached this handler.
    try:
        ATTACHMENTS_DIR.mkdir(parents=True, exist_ok=True)
        filepath.write_bytes(content)
    except Exception as exc:
        logger.exception(
            "Unable to save field-diary attachment",
            extra={"entry_id": str(entry_id)},
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to save attachment - storage error",
        ) from exc

    relative_path = f"field_diary/attachments/{safe_name}"
    attachment = await service.register_attachment(
        entry_id,
        filename=file.filename or safe_name,
        mime_type=mime_type,
        size_bytes=len(content),
        storage_key=relative_path,
        uploaded_by=field_session.user_id,
    )
    return DiaryAttachmentResponse.model_validate(attachment)


@router.delete("/entries/{entry_id}/attachments/{attachment_id}/", status_code=204)
async def remove_attachment(
    entry_id: uuid.UUID,
    attachment_id: uuid.UUID,
    field_session=Depends(_require_field_module_grant),
    service: FieldDiaryService = Depends(_get_service),
) -> Response:
    """Take back a file the session's worker attached, until the entry is submitted."""
    from app.modules.documents.service import remove_file_after_commit

    entry = await service.get_diary_entry(entry_id)
    if entry.project_id != field_session.project_id or entry.author_id != field_session.user_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Diary entry not found",
        )
    try:
        storage_key = await service.remove_attachment(entry_id, attachment_id, field_session.user_id)
    except UploadRefusedError as refused:
        raise refused.http() from None
    remove_file_after_commit(service.session, ATTACHMENTS_DIR / Path(storage_key).name)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ── Field Today screen ─────────────────────────────────────────────────────


def _field_today_iso(local_date: str | None, utc_today: date) -> str:
    """The worker's own calendar day when the phone sends one, else the UTC day.

    A UTC day is yesterday on an Australian site in the morning and tomorrow on a
    Californian one in the evening. Real offsets stay within a day of UTC, so a
    date further out is a broken clock and the UTC day is used.
    """
    try:
        day = date.fromisoformat(local_date) if local_date else None
    except ValueError:
        day = None
    if day is None or abs((day - utc_today).days) > 1:
        return utc_today.isoformat()
    return day.isoformat()


@router.get("/today/", response_model=FieldTodayResponse)
async def field_today(
    session: SessionDep,
    field_session=Depends(_require_field_module_grant),
    local_date: Annotated[str | None, Query(alias="date", max_length=10)] = None,
) -> FieldTodayResponse:
    """Single round-trip seed for the offline Today screen.

    Returns the session author's diary entry for today, open punch/inspection
    counts and the top open punch items, all scoped to the session project. The
    client caches this as its offline seed; ``server_time`` lets it reconcile
    clock skew against the device's local capture time.
    """
    import datetime as _dt

    from app.modules.field_diary.service import FieldDiaryService as _FDS
    from app.modules.inspections.repository import InspectionRepository
    from app.modules.punchlist.repository import PunchListRepository

    project_id = field_session.project_id
    today_iso = _field_today_iso(local_date, _dt.datetime.now(_dt.UTC).date())

    fds = _FDS(session)
    entries = await fds.list_diary_entries(
        project_id,
        date_from=today_iso,
        date_to=today_iso,
        limit=50,
    )
    mine = next((e for e in entries if e.author_id == field_session.user_id), None)

    punch_repo = PunchListRepository(session)
    open_punch, open_punch_total = await punch_repo.list_for_project(
        project_id,
        offset=0,
        limit=5,
        status="open",
    )
    insp_repo = InspectionRepository(session)
    _open_insp, open_insp_total = await insp_repo.list_for_project(
        project_id,
        offset=0,
        limit=1,
        status="scheduled",
    )

    return FieldTodayResponse(
        project_id=project_id,
        diary=DiaryEntryResponse.model_validate(mine) if mine is not None else None,
        open_punch_count=open_punch_total,
        top_punch=[
            {
                "id": str(p.id),
                "title": p.title,
                "priority": p.priority,
                "status": p.status,
            }
            for p in open_punch
        ],
        open_inspection_count=open_insp_total,
        server_time=now_utc().isoformat(),
    )


@router.get("/offline-pack/", response_model=FieldOfflinePackResponse)
async def field_offline_pack(
    session: SessionDep,
    svc: Annotated[FieldDiaryService, Depends(_get_service)],
    field_session=Depends(_require_field_module_grant),
) -> FieldOfflinePackResponse:
    """Open punch items, scheduled inspections with their checklists and the crew roster.

    Scoped to the session project like every other field route. Capped, and the
    response says when it was, so the phone never presents a partial list as the
    whole one.
    """
    from app.modules.inspections.repository import InspectionRepository
    from app.modules.punchlist.repository import PunchListRepository

    project_id = field_session.project_id
    punch, punch_total = await PunchListRepository(session).list_for_project(
        project_id, offset=0, limit=OFFLINE_PACK_PUNCH_CAP, status="open"
    )
    insp, insp_total = await InspectionRepository(session).list_for_project(
        project_id, offset=0, limit=OFFLINE_PACK_INSPECTION_CAP, status="scheduled"
    )
    crew = await svc.list_project_crew(project_id)
    return FieldOfflinePackResponse(
        project_id=project_id,
        server_time=now_utc().isoformat(),
        punch_items=[
            {
                "id": str(p.id),
                "title": p.title,
                "description": p.description,
                "priority": p.priority,
                "status": p.status,
                "trade": p.trade,
            }
            for p in punch
        ],
        inspections=[
            {
                "id": str(i.id),
                "title": i.title,
                "inspection_type": i.inspection_type,
                "location": i.location,
                "status": i.status,
                "checklist_data": list(i.checklist_data or []),
            }
            for i in insp
        ],
        roster=[FieldCrewMemberResponse.model_validate(c).model_dump(mode="json") for c in crew],
        punch_truncated=punch_total > len(punch),
        inspections_truncated=insp_total > len(insp),
    )


@router.get("/roster/", response_model=list[FieldCrewMemberResponse])
async def field_roster(
    svc: Annotated[FieldDiaryService, Depends(_get_service)],
    field_session=Depends(_require_field_module_grant),
) -> list[FieldCrewMemberResponse]:
    """The project's people and crews, for the phone to pick from.

    Cached by the offline shell alongside the Today seed. Hours picked off this
    list carry a ``resource_id``, which is what the timesheet reconciliation
    matches on; hours typed as a name carry nothing and get counted twice.

    Scoped to the session's project like every other field route, so a stolen
    session token still cannot enumerate another site's workforce.
    """
    rows = await svc.list_project_crew(field_session.project_id)
    return [FieldCrewMemberResponse.model_validate(row) for row in rows]


# ── Field capture (cross-module, idempotent) ───────────────────────────────


@router.post("/capture/punch/", response_model=FieldCaptureResponse, status_code=201)
async def capture_punch(
    payload: FieldPunchCreate,
    session: SessionDep,
    response: Response,
    field_session=Depends(_require_field_module_grant),
) -> FieldCaptureResponse:
    """Create a punch item from a field capture, scoped to the session project.

    Idempotent on ``client_op_id``: a replayed op returns the original punch id
    (HTTP 200) instead of creating a second row.
    """
    result = await FieldSyncService(session).capture_punch(field_session, payload)
    if result.status == "rejected":
        response.status_code = result.http_status
    return result


@router.post("/capture/inspection/", response_model=FieldCaptureResponse, status_code=201)
async def capture_inspection(
    payload: FieldInspectionCreate,
    session: SessionDep,
    response: Response,
    field_session=Depends(_require_field_module_grant),
) -> FieldCaptureResponse:
    """Create an inspection from a field capture, scoped to the session project.

    Idempotent on ``client_op_id``. The created inspection feeds the existing
    desktop ``create-defect`` / ``create-ncr`` bridges with no new bridge code.
    """
    result = await FieldSyncService(session).capture_inspection(field_session, payload)
    if result.status == "rejected":
        response.status_code = result.http_status
    return result


@router.post("/capture/ncr/", response_model=FieldCaptureResponse, status_code=201)
async def capture_ncr(
    payload: FieldNcrCreate,
    session: SessionDep,
    response: Response,
    field_session=Depends(_require_field_module_grant),
) -> FieldCaptureResponse:
    """Raise an NCR from the field, scoped to the session project. Idempotent on ``client_op_id``."""
    result = await FieldSyncService(session).capture_ncr(field_session, payload)
    if result.status == "rejected":
        response.status_code = result.http_status
    return result


@router.post("/capture/safety-observation/", response_model=FieldCaptureResponse, status_code=201)
async def capture_safety_observation(
    payload: FieldSafetyObservationCreate,
    session: SessionDep,
    response: Response,
    field_session=Depends(_require_field_module_grant),
) -> FieldCaptureResponse:
    """Raise a safety observation from the field. Idempotent on ``client_op_id``."""
    result = await FieldSyncService(session).capture_safety_observation(field_session, payload)
    if result.status == "rejected":
        response.status_code = result.http_status
    return result


@router.post("/capture/haul-ticket/", response_model=FieldCaptureResponse, status_code=201)
async def capture_haul_ticket(
    payload: FieldHaulTicketCreate,
    session: SessionDep,
    response: Response,
    field_session=Depends(_require_field_module_grant),
) -> FieldCaptureResponse:
    """Record a haul ticket or delivery receipt from the gate. Idempotent on ``client_op_id``."""
    result = await FieldSyncService(session).capture_haul_ticket(field_session, payload)
    if result.status == "rejected":
        response.status_code = result.http_status
    return result


@router.get("/schedule/activities/")
async def list_schedule_activities(
    session: SessionDep,
    field_session=Depends(_require_field_module_grant),
    date_from: str | None = Query(default=None, max_length=40),
    date_to: str | None = Query(default=None, max_length=40),
    limit: int = Query(default=200, ge=1, le=1000),
) -> list[dict]:
    """List the session-project's schedule activities for field progress capture.

    The project is read from the live field session (NOT a URL param), so a
    worker only ever sees activities of the project their session is pinned to.
    ``date_from`` / ``date_to`` filter on the activity start date (inclusive
    string compare on the ISO ``YYYY-MM-DD`` head, which sorts lexically).
    """
    from sqlalchemy import select

    from app.modules.schedule.models import Activity, Schedule

    stmt = (
        select(Activity)
        .join(Schedule, Activity.schedule_id == Schedule.id)
        .where(Schedule.project_id == field_session.project_id)
    )
    if date_from:
        stmt = stmt.where(Activity.start_date >= date_from)
    if date_to:
        stmt = stmt.where(Activity.start_date <= date_to)
    stmt = stmt.order_by(Activity.start_date, Activity.sort_order).limit(limit)

    rows = (await session.execute(stmt)).scalars().all()
    return [
        {
            "id": str(a.id),
            "schedule_id": str(a.schedule_id),
            "name": a.name,
            "wbs_code": a.wbs_code,
            "status": a.status,
            "progress_pct": a.progress_pct,
            "percent_complete_type": a.percent_complete_type,
            "start_date": a.start_date,
            "end_date": a.end_date,
            "remaining_duration": a.remaining_duration,
        }
        for a in rows
    ]


@router.post("/capture/schedule-progress/", response_model=FieldCaptureResponse, status_code=201)
async def capture_schedule_progress(
    payload: FieldScheduleProgressCreate,
    session: SessionDep,
    response: Response,
    field_session=Depends(_require_field_module_grant),
) -> FieldCaptureResponse:
    """Apply a field-captured progress update to a schedule activity (T3.4).

    Routes through the progress-rigor engine, scoped to the session project (a
    cross-project ``activity_id`` resolves to 404). Idempotent on
    ``client_op_id``: a replayed op returns the original activity id (HTTP 200).
    """
    result = await FieldSyncService(session).capture_schedule_progress(field_session, payload)
    if result.status == "rejected":
        response.status_code = result.http_status
    return result


@router.post("/capture/photo/", response_model=FieldCaptureResponse, status_code=201)
async def capture_photo(
    session: SessionDep,
    response: Response,
    field_session=Depends(_require_field_module_grant),
    file: UploadFile = File(...),
    punch_item_id: Annotated[uuid.UUID | None, Header(alias="X-Punch-Item-Id")] = None,
    client_op_id: Annotated[str | None, Header(alias="X-Client-Op-Id")] = None,
) -> FieldCaptureResponse:
    """Attach a photo to a field-captured punch item.

    The image is magic-byte gated against the photo allow-list (the request
    Content-Type is attacker-controlled), stored under ``uploads/punchlist/
    photos`` and cross-linked into the Documents hub, reusing the punchlist
    photo path. The target punch item must belong to the session project (a
    cross-project ``punch_item_id`` resolves to 404, not 403).
    """
    from app.core.file_signature import (
        ALLOWED_PHOTO_TYPES,
        SIGNATURE_BYTES_REQUIRED,
        FileSignatureMismatch,
        mime_for_signature,
    )
    from app.core.file_signature import require as require_signature
    from app.core.photo_evidence import build_evidence_record, prepare_stored_photo, read_photo_upload, sha256_hex

    # Borrow punchlist's own photo root rather than restating it. This handler
    # writes into another module's store, and two independent spellings of the
    # same directory drift the moment one of them is corrected.
    from app.modules.punchlist.router import PHOTOS_DIR as _PUNCH_PHOTOS_DIR
    from app.modules.punchlist.service import PunchListService

    if punch_item_id is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="X-Punch-Item-Id header is required for a field photo capture",
        )
    if not client_op_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="X-Client-Op-Id header is required for a field photo capture",
        )

    punch_svc = PunchListService(session)
    item = await punch_svc.get_item(punch_item_id)
    if item.project_id != field_session.project_id:
        # Hide existence - IDOR returns 404 for cross-project ids.
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Punch item not found",
        )

    try:
        content = await read_photo_upload(file)
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Unable to read field photo capture for punch %s", punch_item_id)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to read uploaded photo",
        ) from exc

    try:
        detected = require_signature(
            content[:SIGNATURE_BYTES_REQUIRED],
            ALLOWED_PHOTO_TYPES,
            filename=file.filename,
        )
    except FileSignatureMismatch as exc:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=str(exc),
        ) from exc
    safe_mime = mime_for_signature(detected)

    # Same GPS privacy default and evidence record as the office punch upload.
    content, exif_tags, original_sha256 = prepare_stored_photo(content)
    photos_dir = _PUNCH_PHOTOS_DIR
    # The name is the client's; a photo sent as ``x.html`` must not be stored as one.
    ext = ".jpg" if detected == "jpeg" else f".{detected}"
    # Content-addressed name: the offline queue re-sends a photo whose response was
    # lost, and the replay must not attach a second copy.
    safe_name = f"{punch_item_id}_{sha256_hex(content)[:16]}{ext}"
    photo_path = f"punchlist/photos/{safe_name}"
    if any(Path(stored).stem == Path(safe_name).stem for stored in item.photos or []):
        response.status_code = status.HTTP_200_OK
        return FieldCaptureResponse(
            client_op_id=client_op_id,
            status="applied",
            target_module="punchlist",
            target_kind="punch_photo",
            result_id=punch_item_id,
            http_status=200,
        )
    filepath = photos_dir / safe_name
    # mkdir inside the try - it is the call that fails on an unwritable storage
    # root, and outside it the failure never reached this handler.
    try:
        photos_dir.mkdir(parents=True, exist_ok=True)
        filepath.write_bytes(content)
    except Exception as exc:
        logger.exception("Unable to save field photo for punch %s", punch_item_id)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to save photo - storage error",
        ) from exc

    evidence = build_evidence_record(
        content,
        path=photo_path,
        exif=exif_tags,
        uploaded_by=str(field_session.user_id),
        original_sha256=original_sha256,
    )
    await punch_svc.add_photo(punch_item_id, photo_path, evidence)

    # Cross-link into the Documents hub (best-effort - the photo is persisted).
    try:
        from app.modules.documents.models import Document

        doc = Document(
            project_id=item.project_id,
            name=safe_name,
            description=f"Field punch photo for item {punch_item_id}",
            category="photo",
            file_size=len(content),
            mime_type=safe_mime,
            file_path=str(filepath),
            version=1,
            uploaded_by=str(field_session.user_id),
            tags=["punchlist", "photo", "field"],
        )
        session.add(doc)
        await session.flush()
    except Exception:
        logger.exception("Failed to cross-link field punch photo to Documents hub")

    return FieldCaptureResponse(
        client_op_id=client_op_id,
        status="applied",
        target_module="punchlist",
        target_kind="punch_photo",
        result_id=punch_item_id,
        http_status=201,
    )


# ── Sync (bulk drain + op history) ─────────────────────────────────────────


@router.post("/sync/batch/", response_model=list[FieldCaptureResponse])
async def sync_batch(
    payload: FieldSyncBatch,
    session: SessionDep,
    field_session=Depends(_require_field_module_grant),
) -> list[FieldCaptureResponse]:
    """Bulk-drain up to 50 queued ops through the idempotency ledger.

    The client may replay one op at a time against the ``capture/*`` endpoints
    or batch them here; both paths go through the same per-``client_op_id``
    dedup, so a batch that overlaps a prior single replay never double-applies.
    """
    svc = FieldSyncService(session)
    results: list[FieldCaptureResponse] = []
    # The offline queue often serializes the whole op, so payload can carry the
    # same envelope keys we pass explicitly below. Spreading both would raise
    # "got multiple values for keyword argument" and 500 the entire batch, so
    # drop the envelope keys from payload before spreading.
    _envelope_keys = {
        "client_op_id",
        "captured_at",
        "lat",
        "lon",
        "accuracy_m",
        "device_hint",
        "target_kind",
    }
    dispatch = {
        "punch_item": (FieldPunchCreate, svc.capture_punch),
        "inspection": (FieldInspectionCreate, svc.capture_inspection),
        "schedule_progress": (FieldScheduleProgressCreate, svc.capture_schedule_progress),
        "ncr": (FieldNcrCreate, svc.capture_ncr),
        "safety_observation": (FieldSafetyObservationCreate, svc.capture_safety_observation),
        "haul_ticket": (FieldHaulTicketCreate, svc.capture_haul_ticket),
    }
    for op in payload.ops:
        extra = {k: v for k, v in (op.payload or {}).items() if k not in _envelope_keys}
        schema, handler = dispatch[op.target_kind]
        body = schema(
            client_op_id=op.client_op_id,
            captured_at=op.captured_at,
            lat=op.lat,
            lon=op.lon,
            accuracy_m=op.accuracy_m,
            device_hint=op.device_hint,
            **extra,
        )
        results.append(await handler(field_session, body))
    return results


@router.get("/sync/ops/", response_model=list[FieldSyncOpResponse])
async def sync_ops(
    session: SessionDep,
    field_session=Depends(_require_field_module_grant),
    since: str | None = Query(default=None),
) -> list[FieldSyncOpResponse]:
    """The worker's own applied-op history (newest first), scoped to the session.

    Drives the "what synced / what conflicted" review surface. ``since`` is an
    optional ISO timestamp filter.
    """
    svc = FieldSyncService(session)
    ops = await svc.list_ops(field_session, since=since)
    return [FieldSyncOpResponse.model_validate(o) for o in ops]


@router.post(
    "/invitations/",
    response_model=FieldInviteResponse,
    status_code=201,
    dependencies=[Depends(RequireRole("manager"))],
)
async def invite_field_worker(
    payload: FieldInviteRequest,
    user_id: CurrentUserId,
    session: SessionDep,
    service: FieldDiaryService = Depends(_get_service),
) -> FieldInviteResponse:
    """Let a worker onto a project's field app by phone number.

    Provisions the worker, grants the module (re-using a live grant) and mints
    a one-time link, which comes back to the inviter to pass on - the SMS
    gateway is optional, so the link must not depend on it. The worker chooses
    the PIN on opening it; the inviter never learns it. Inviting somebody again
    resets their access: the old PIN, sessions and unused links stop working.
    """
    from app.modules.field_diary.service import field_link_url

    await verify_project_access(payload.project_id, user_id, session)
    worker = await _provision_field_user(session, payload.phone)
    await service.grant_repo.lock_worker(worker.id)
    grant = await service.get_live_grant(worker.id, payload.project_id, payload.module_key)
    if grant is None:
        grant = await service.create_grant(
            FieldModuleGrantCreate(user_id=worker.id, project_id=payload.project_id, module_key=payload.module_key),
            granted_by=uuid.UUID(user_id),
        )
    link, token = await service.invite(
        phone=payload.phone, project_id=payload.project_id, module_key=payload.module_key, user_id=worker.id
    )
    return FieldInviteResponse(
        user_id=worker.id,
        grant_id=grant.id,
        phone=payload.phone,
        link_url=field_link_url(token, setup=True),
        expires_at=link.expires_at,
    )


@router.get(
    "/grants/",
    response_model=FieldGrantListResponse,
    dependencies=[Depends(RequireRole("manager"))],
)
async def list_grants(
    user_id: CurrentUserId,
    session: SessionDep,
    project_id: uuid.UUID = Query(...),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=200, ge=1, le=500),
    service: FieldDiaryService = Depends(_get_service),
) -> FieldGrantListResponse:
    """Who may use the field app on a project (live grants), newest first."""
    from sqlalchemy import select

    from app.modules.users.models import User

    await verify_project_access(project_id, user_id, session)
    grants, total = await service.grant_repo.list_for_project(project_id, offset=offset, limit=limit)
    users = {}
    if grants:
        rows = await session.execute(select(User.id, User.email).where(User.id.in_([g.user_id for g in grants])))
        users = {uid: email for uid, email in rows.all()}
    out = []
    for g in grants:
        email = users.get(g.user_id, "")
        phone = "+" + email[len("field+") : -len("@field.local")] if email.startswith("field+") else None
        out.append(FieldGrantListItem(**FieldModuleGrantResponse.model_validate(g).model_dump(), phone=phone))
    return FieldGrantListResponse(items=out, total=total, offset=offset, limit=limit)


# ── Admin grant endpoints (internal RBAC) ─────────────────────────────────


@router.post(
    "/grants/",
    response_model=FieldModuleGrantResponse,
    status_code=201,
    dependencies=[Depends(RequireRole("admin"))],
)
async def create_grant(
    payload: FieldModuleGrantCreate,
    user_id: CurrentUserId,
    service: FieldDiaryService = Depends(_get_service),
) -> FieldModuleGrantResponse:
    """Operator-facing - grant a field user access to a module on a project.

    Gated by standard RBAC (``RequireRole("admin")``) because it modifies
    permissions; the data path it gates (the field worker's requests)
    uses the dedicated grant check.
    """
    grant = await service.create_grant(payload, granted_by=uuid.UUID(user_id))
    return FieldModuleGrantResponse.model_validate(grant)


@router.delete(
    "/grants/{grant_id}/",
    status_code=204,
    dependencies=[Depends(RequireRole("manager"))],
)
async def revoke_grant(
    grant_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    service: FieldDiaryService = Depends(_get_service),
) -> None:
    """Take a worker's field access away. A grant on a project the caller cannot open answers as missing."""
    await service.revoke_grant(grant_id, reachable=await accessible_project_ids(session, user_id))
