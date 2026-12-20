# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠Document Management API routes.

Endpoints:
    POST   /upload                  - Upload a document
    GET    /?project_id=X           - List for project (with filters)
    GET    /{id}                    - Get document metadata
    GET    /{id}/download           - Download file
    PATCH  /{id}                    - Update metadata
    DELETE /{id}                    - Delete document + file
    GET    /summary?project_id=X    - Aggregated stats

    POST   /photos/upload           - Upload a photo
    GET    /photos?project_id=X     - List photos with filters
    GET    /photos/timeline         - Photos for the gallery and timeline views
    GET    /photos/{id}             - Get photo metadata
    GET    /photos/{id}/file        - Serve photo file
    PATCH  /photos/{id}             - Update photo metadata
    DELETE /photos/{id}             - Delete photo + file
"""

import logging
import mimetypes
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Query, Request, Response, UploadFile, status
from fastapi.responses import FileResponse

from app.core.cde_naming import check_document_name, record_document_name
from app.core.demo_placeholders import materialize_placeholder
from app.core.i18n import get_locale
from app.core.rate_limiter import (
    SHARE_LINK_TOKEN_MAX_PER_MINUTE,
    client_identifier,
    share_link_limiter,
    upload_limiter,
)
from app.core.storage import is_within_project_scope, is_within_safe_root, safe_data_roots
from app.core.validation.messages import translate
from app.dependencies import (
    CurrentUserId,
    CurrentUserPayload,
    RequirePermission,
    SessionDep,
    verify_project_access,
)
from app.modules.documents.schemas import (
    DocumentActivityListResponse,
    DocumentActivityResponse,
    DocumentBatchDeleteRequest,
    DocumentBatchReferencesRequest,
    DocumentBatchReferencesResponse,
    DocumentBIMLinkCreate,
    DocumentBIMLinkListResponse,
    DocumentBIMLinkResponse,
    DocumentListResponse,
    DocumentReferencesResponse,
    DocumentResponse,
    DocumentSummary,
    DocumentUpdate,
    FolderShareFile,
    FolderShareListing,
    LinkedRecordsResponse,
    PhotoListResponse,
    PhotoResponse,
    PhotoUpdate,
    RecentPhotoResponse,
    RevisionChainItem,
    RevisionChainResponse,
    ShareLinkAccessRequest,
    ShareLinkAccessResponse,
    ShareLinkCreate,
    ShareLinkEventItem,
    ShareLinkEventListResponse,
    ShareLinkListItem,
    ShareLinkListResponse,
    ShareLinkPublicInfo,
    ShareLinkResponse,
    SheetBulkUpdate,
    SheetCompletenessRequest,
    SheetCompletenessResponse,
    SheetConfirmBulk,
    SheetConfirmBulkSummary,
    SheetConfirmRequest,
    SheetListResponse,
    SheetRereadSummary,
    SheetResponse,
    SheetUpdate,
    SheetVersionHistory,
    SignedLinkCreate,
    SignedLinkResponse,
)
from app.modules.documents.service import (
    PHOTO_BASE,
    PHOTO_THUMB_BASE,
    SHEET_THUMB_BASE,
    UPLOAD_BASE,
    DocumentBIMLinkService,
    DocumentService,
    PhotoService,
    SheetService,
    _sanitize_filename,
)

router = APIRouter(tags=["documents"])
logger = logging.getLogger(__name__)


def _get_service(session: SessionDep) -> DocumentService:
    return DocumentService(session)


# ── Folder-permission integration helpers ───────────────────────────────────
#
# ``verify_project_access`` returns 404 for any non-owner. That keeps
# cross-project IDOR clean for the strict majority of endpoints, but it
# also blocks legitimate project MEMBERS from listing files they
# nominally have access to. The folder-permissions feature (Issue #FP)
# extends the contract: project members can list / read / delete /
# upload files within the scope of any grant they have.
#
# We do NOT change ``verify_project_access`` itself - it's used by
# dozens of unrelated routers and tightening it touches risk we don't
# want here. Instead the document-list / get / delete endpoints use a
# more permissive helper that allows project members through, and then
# the folder-permissions service decides what they actually see.


async def _verify_project_membership_or_404(
    project_id: uuid.UUID,
    user_id: str,
    session,  # type: ignore[no-untyped-def]
) -> None:
    """Raise 404 unless the caller can see ``project_id`` at all.

    Allowed callers:
        * admins (matches ``verify_project_access`` admin bypass)
        * project owner
        * any member of the project's default team

    The 404 surface matches ``verify_project_access`` so attackers
    can't distinguish "wrong project id" from "project exists, you're
    not a member".
    """
    from app.modules.documents.folder_permissions_service import is_project_member
    from app.modules.users.repository import UserRepository

    user_repo = UserRepository(session)
    try:
        user = await user_repo.get_by_id(uuid.UUID(str(user_id)))
    except Exception:
        user = None

    if user is not None and getattr(user, "role", "") == "admin":
        # Make sure the project actually exists for admins too - leaking
        # "yes this id exists" on a non-existent project is undesirable.
        from app.modules.projects.repository import ProjectRepository

        proj_repo = ProjectRepository(session)
        if await proj_repo.get_by_id(project_id) is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=translate("errors.project_not_found", locale=get_locale()),
            )
        return

    if not await is_project_member(session, project_id, uuid.UUID(str(user_id))):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=translate("errors.project_not_found", locale=get_locale()),
        )


async def _assert_org_visible(session: Any, doc: Any, user_id: Any) -> None:
    """404 when the document is another organisation's work in progress (CDE task-team isolation)."""
    from app.modules.cde.organisations import assert_document_visible

    await assert_document_visible(session, doc, user_id)


async def _require_folder_access(session: Any, doc: Any, user_id: Any, *, write: bool = False) -> None:
    """404 unless the caller's folder role lets them read (or, with ``write``, change) ``doc``.

    Runs after ``verify_project_access``. A caller that check admits through a route the
    folder service does not count as membership is refused only where the folder is restricted.
    """
    from app.modules.documents.folder_permissions_service import (
        can_write,
        folder_access_for,
        kind_and_path_for_document,
        restricted_scopes_for_project,
    )

    not_found = translate("errors.document_not_found", locale=get_locale())
    kind, path = kind_and_path_for_document(doc.category)
    role = await folder_access_for(
        session,
        project_id=doc.project_id,
        user_id=uuid.UUID(str(user_id)),
        scope_kind=kind,
        scope_path=path,
    )
    if role is None:
        restricted = await restricted_scopes_for_project(session, doc.project_id)
        if (kind, path) in restricted or (path is not None and (kind, None) in restricted):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=not_found)
        role = "editor"
    if write and role != "owner" and not can_write(role):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=not_found)


def _doc_to_response(doc: object) -> DocumentResponse:
    """Build a DocumentResponse from a Document ORM object."""
    return DocumentResponse(
        id=doc.id,  # type: ignore[attr-defined]
        project_id=doc.project_id,  # type: ignore[attr-defined]
        name=doc.name,  # type: ignore[attr-defined]
        description=doc.description,  # type: ignore[attr-defined]
        category=doc.category,  # type: ignore[attr-defined]
        file_size=doc.file_size,  # type: ignore[attr-defined]
        mime_type=doc.mime_type,  # type: ignore[attr-defined]
        version=doc.version,  # type: ignore[attr-defined]
        uploaded_by=doc.uploaded_by,  # type: ignore[attr-defined]
        tags=getattr(doc, "tags", []),  # type: ignore[attr-defined]
        metadata=getattr(doc, "metadata_", {}),  # type: ignore[attr-defined]
        created_at=doc.created_at,  # type: ignore[attr-defined]
        updated_at=doc.updated_at,  # type: ignore[attr-defined]
        # CDE / revision-chain fields
        cde_state=getattr(doc, "cde_state", None),  # type: ignore[attr-defined]
        suitability_code=getattr(doc, "suitability_code", None),  # type: ignore[attr-defined]
        revision_code=getattr(doc, "revision_code", None),  # type: ignore[attr-defined]
        drawing_number=getattr(doc, "drawing_number", None),  # type: ignore[attr-defined]
        is_current_revision=getattr(doc, "is_current_revision", True),  # type: ignore[attr-defined]
        parent_document_id=getattr(doc, "parent_document_id", None),  # type: ignore[attr-defined]
        security_classification=getattr(doc, "security_classification", None),  # type: ignore[attr-defined]
        discipline=getattr(doc, "discipline", None),  # type: ignore[attr-defined]
        owner_org_id=getattr(doc, "owner_org_id", None),
    )


# ── Summary ──────────────────────────────────────────────────────────────────


@router.get("/summary/", response_model=DocumentSummary)
async def get_summary(
    session: SessionDep,
    project_id: uuid.UUID = Query(...),
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    service: DocumentService = Depends(_get_service),
) -> DocumentSummary:
    """Aggregated document stats for a project."""
    await verify_project_access(project_id, user_id, session)
    from app.modules.cde.organisations import document_visible, org_scope

    visible = document_visible(await org_scope(session, project_id, user_id))
    data = await service.get_summary(project_id, visible=visible)
    return DocumentSummary(**data)


# ── Upload ───────────────────────────────────────────────────────────────────


async def _require_project_folder(session: Any, project_id: uuid.UUID, folder_id: uuid.UUID) -> None:
    """404 unless the folder belongs to the project the file goes into."""
    from sqlalchemy import select

    from app.modules.documents.models import DocumentFolder

    found = (
        await session.execute(
            select(DocumentFolder.id).where(DocumentFolder.id == folder_id, DocumentFolder.project_id == project_id)
        )
    ).scalar_one_or_none()
    if found is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Folder not found")


@router.post("/upload/", response_model=DocumentResponse, status_code=201)
async def upload_document(
    session: SessionDep,
    project_id: uuid.UUID = Query(...),
    category: str = Query(default="other"),
    revision_code: str | None = Query(default=None, max_length=20),
    drawing_number: str | None = Query(default=None, max_length=100),
    folder_id: uuid.UUID | None = Query(default=None),
    file: UploadFile = File(...),
    content_length: int | None = Header(default=None),
    user_id: CurrentUserId = "",  # type: ignore[assignment]
    _perm: None = Depends(RequirePermission("documents.create")),
    service: DocumentService = Depends(_get_service),
) -> DocumentResponse:
    """Upload a document to a project, honoring folder permissions.

    Members can upload into folders they have an ``editor`` or
    ``owner`` grant on, OR into folders that have no grants at all
    (still open to every project member). Non-members 404.
    """
    await _verify_project_membership_or_404(project_id, user_id, session)

    from app.modules.documents.folder_permissions_service import (
        can_write,
        folder_access_for,
        kind_and_path_for_document,
    )

    kind, path = kind_and_path_for_document(category)
    role = await folder_access_for(
        session,
        project_id=project_id,
        user_id=uuid.UUID(str(user_id)),
        scope_kind=kind,
        scope_path=path,
    )
    # 404 (not 403) keeps enumeration symmetric with list/get/delete.
    if role is None or not can_write(role):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Not found",
        )
    allowed, _ = upload_limiter.is_allowed(str(user_id))
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many uploads. Please wait a moment and try again.",
            headers={"Retry-After": "60"},
        )
    if folder_id is not None:
        await _require_project_folder(session, project_id, folder_id)
    # The project's naming mask (or the folder's own) is checked before any byte is stored.
    naming = await check_document_name(session, project_id, file.filename or "", folder_id=folder_id)
    # No upload size cap - per product policy.
    try:
        doc = await service.upload_document(project_id, file, category, user_id)
        if revision_code is not None:
            doc.revision_code = revision_code
        if drawing_number is not None:
            doc.drawing_number = drawing_number
        if folder_id is not None:
            doc.folder_id = folder_id
        if revision_code is not None or drawing_number is not None or folder_id is not None:
            session.add(doc)
            await session.flush()
        await record_document_name(session, project_id, "document", doc.id, doc.name, naming)
        return _doc_to_response(doc)
    except HTTPException:
        raise
    except Exception:
        logger.exception("Failed to upload document")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to upload document",
        )


# ── List ─────────────────────────────────────────────────────────────────────


@router.get("/", response_model=DocumentListResponse)
async def list_documents(
    session: SessionDep,
    project_id: uuid.UUID = Query(...),
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=500),
    category: str | None = Query(default=None),
    search: str | None = Query(default=None),
    sort_by: str | None = Query(default=None, description="Sort field: name, created_at, category"),
    sort_order: str = Query(default="desc", pattern="^(asc|desc)$"),
    service: DocumentService = Depends(_get_service),
) -> DocumentListResponse:
    """List documents for a project, honoring folder permissions.

    Project owners (and admins) see everything. Project members see:
        * every document whose ``(scope_kind, scope_path)`` has NO
          grant on the project (those folders are "open to all
          members" by default), AND
        * every document whose ``(scope_kind, scope_path)`` has at
          least one grant covering this user.

    Documents the caller cannot see are filtered out server-side. We
    deliberately do not 404 here even when the filtered list is empty
    - knowing the project exists and being told "no files" is the
    expected surface for a member who hasn't been granted a folder
    yet.

    ``total`` counts the documents this caller may read, which is why the
    permission decision is taken before the query rather than after it. The
    page is still filtered row by row below, unchanged: that loop is the
    access control and it stays where it is. What the decision buys the count
    is that "showing 43 of 90" describes the register the member can open,
    not the one the owner can.

    A member's page can come back shorter than ``limit`` even when more
    readable documents exist, because the row filter runs after the database
    applied the limit. That is older than this envelope and is not fixed
    here; ``total`` at least makes it visible.
    """
    await _verify_project_membership_or_404(project_id, user_id, session)
    from app.modules.cde.organisations import document_visible, org_scope

    # Owners and admins bypass folder filtering entirely.
    from app.modules.documents.folder_permissions_service import (
        effective_permissions_for,
        is_project_owner,
        kind_and_path_for_document,
        readable_document_scopes,
        restricted_scopes_for_project,
    )

    user_uuid = uuid.UUID(str(user_id))
    filtered = False
    grants: dict[tuple[str, str | None], str] = {}
    restricted: set[tuple[str, str | None]] = set()
    visible_categories: frozenset[str | None] | None = None
    if not await is_project_owner(session, project_id, user_uuid):
        # Admin bypass - _verify_project_membership_or_404 already let them
        # through, but we still need to skip filtering for them.
        from app.modules.users.repository import UserRepository

        user = await UserRepository(session).get_by_id(user_uuid)
        if user is None or getattr(user, "role", "") != "admin":
            filtered = True
            grants = await effective_permissions_for(
                session,
                project_id=project_id,
                user_id=user_uuid,
            )
            restricted = await restricted_scopes_for_project(session, project_id)
            visible_categories = frozenset(readable_document_scopes(grants=grants, restricted=restricted))

    docs, total = await service.list_documents(
        project_id,
        offset=offset,
        limit=limit,
        category=category,
        search=search,
        sort_by=sort_by,
        sort_order=sort_order,
        visible_categories=visible_categories,
        org_visible=document_visible(await org_scope(session, project_id, user_id)),
    )

    if filtered:
        visible: list = []
        for doc in docs:
            kind, path = kind_and_path_for_document(doc.category)
            # If the folder has any grant, only show docs the user has
            # an explicit grant on (exact scope OR wildcard for the kind).
            is_restricted = (kind, path) in restricted or (kind, None) in restricted
            if not is_restricted:
                visible.append(doc)
                continue
            if (kind, path) in grants or (kind, None) in grants:
                visible.append(doc)
        docs = visible

    return DocumentListResponse(
        items=[_doc_to_response(d) for d in docs],
        total=total,
        offset=offset,
        limit=limit,
    )


@router.get("/file-types-by-project/")
async def file_types_by_project(
    session: SessionDep,
    user_id: CurrentUserId = None,  # type: ignore[assignment]
) -> dict[str, list[str]]:
    """Aggregate map ``{project_id: [file_types]}`` used by the Projects
    page to render "has RVT / IFC / DWG / PDF" chips on each card in a
    single round-trip (instead of N requests, one per card).

    Uses the same owner-OR-member project set as the project list and
    dashboard endpoints (admins see every project) so team-member projects
    keep their file-type chips. Returns extensions lower-cased, without the
    leading dot. Any project the caller cannot read is silently omitted.
    """
    from sqlalchemy import select as _select

    from app.modules.documents.models import Document
    from app.modules.projects.models import Project
    from app.modules.teams.access import member_project_ids_subquery
    from app.modules.users.repository import UserRepository

    if user_id is None:
        return {}
    user_uuid = uuid.UUID(str(user_id))

    # Owner-OR-member set, mirroring ``list_projects`` / ``dashboard_cards``.
    # Admins bypass the ownership check and see every project's chips.
    user = await UserRepository(session).get_by_id(user_uuid)
    is_admin = user is not None and getattr(user, "role", "") == "admin"
    if is_admin:
        proj_stmt = _select(Project.id)
    else:
        proj_stmt = _select(Project.id).where(
            (Project.owner_id == user_uuid) | (Project.id.in_(member_project_ids_subquery(user_uuid)))
        )
    visible_ids = (await session.execute(proj_stmt)).scalars().all()
    if not visible_ids:
        return {}

    rows = (
        await session.execute(
            _select(Document.project_id, Document.file_path, Document.name).where(
                Document.project_id.in_(visible_ids),
            ),
        )
    ).all()

    # Map project → set of extensions. Prefer Document.name (user-visible
    # filename) since file_path may be a storage key without an extension.
    from pathlib import Path as _Path

    out: dict[str, set[str]] = {}
    for project_id, file_path, name in rows:
        ext = (_Path(str(name or "")).suffix or _Path(str(file_path or "")).suffix).lower().lstrip(".")
        if not ext:
            continue
        out.setdefault(str(project_id), set()).add(ext)

    return {k: sorted(v) for k, v in out.items()}


# ══════════════════════════════════════════════════════════════════════════
# Photo Gallery endpoints
# NOTE: These MUST come BEFORE /{document_id} parametric routes to avoid
#       FastAPI matching "/photos" as a document_id (route shadowing).
# ══════════════════════════════════════════════════════════════════════════


def _get_photo_service(session: SessionDep) -> PhotoService:
    return PhotoService(session)


def _photo_to_response(photo: object) -> PhotoResponse:
    """Build a PhotoResponse from a ProjectPhoto ORM object."""
    return PhotoResponse(
        id=photo.id,  # type: ignore[attr-defined]
        project_id=photo.project_id,  # type: ignore[attr-defined]
        document_id=photo.document_id,  # type: ignore[attr-defined]
        filename=photo.filename,  # type: ignore[attr-defined]
        file_path="",  # Never expose full server path
        caption=photo.caption,  # type: ignore[attr-defined]
        gps_lat=photo.gps_lat,  # type: ignore[attr-defined]
        gps_lon=photo.gps_lon,  # type: ignore[attr-defined]
        tags=getattr(photo, "tags", []),  # type: ignore[attr-defined]
        taken_at=photo.taken_at,  # type: ignore[attr-defined]
        category=photo.category,  # type: ignore[attr-defined]
        metadata=getattr(photo, "metadata_", {}),  # type: ignore[attr-defined]
        created_by=photo.created_by,  # type: ignore[attr-defined]
        created_at=photo.created_at,  # type: ignore[attr-defined]
        updated_at=photo.updated_at,  # type: ignore[attr-defined]
        has_thumbnail=bool(getattr(photo, "thumbnail_path", None)),
    )


# ── Upload photo ────────────────────────────────────────────────────────


@router.post("/photos/upload/", response_model=PhotoResponse, status_code=201)
async def upload_photo(
    session: SessionDep,
    project_id: uuid.UUID = Query(...),
    category: str = Form(default="site"),
    caption: str | None = Form(default=None),
    gps_lat: float | None = Form(default=None),
    gps_lon: float | None = Form(default=None),
    tags: str | None = Form(default=None),
    taken_at: str | None = Form(default=None),
    file: UploadFile = File(...),
    user_id: CurrentUserId = "",  # type: ignore[assignment]
    _perm: None = Depends(RequirePermission("documents.create")),
    service: PhotoService = Depends(_get_photo_service),
) -> PhotoResponse:
    """Upload a photo with metadata to a project."""
    await verify_project_access(project_id, user_id, session)
    # Photos are checked only when the project's mask lists them (camera names rarely fit one).
    naming = await check_document_name(session, project_id, file.filename or "", file_kind="photo")
    # Parse tags from comma-separated string
    parsed_tags: list[str] = []
    if tags:
        parsed_tags = [t.strip() for t in tags.split(",") if t.strip()]

    # Parse taken_at datetime
    parsed_taken_at: datetime | None = None
    if taken_at:
        try:
            parsed_taken_at = datetime.fromisoformat(taken_at)
        except ValueError:
            pass

    photo = await service.upload_photo(
        project_id=project_id,
        file=file,
        category=category,
        user_id=user_id,
        caption=caption,
        gps_lat=gps_lat,
        gps_lon=gps_lon,
        tags=parsed_tags,
        taken_at=parsed_taken_at,
    )
    await record_document_name(session, project_id, "photo", photo.id, file.filename or "", naming)
    return _photo_to_response(photo)


# ── List photos ─────────────────────────────────────────────────────────


@router.get("/photos/", response_model=PhotoListResponse)
async def list_photos(
    session: SessionDep,
    project_id: uuid.UUID = Query(...),
    category: str | None = Query(default=None),
    tag: str | None = Query(default=None),
    date_from: str | None = Query(default=None),
    date_to: str | None = Query(default=None),
    search: str | None = Query(default=None),
    location_id: uuid.UUID | None = Query(default=None),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=500),
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    service: PhotoService = Depends(_get_photo_service),
) -> PhotoListResponse:
    """List photos for a project with optional filters.

    ``total`` counts what the SQL filters matched. ``tag`` is the exception:
    ``ProjectPhoto.tags`` is a JSON column with no containment operator that
    works on both SQLite and PostgreSQL, so the service narrows the page by
    tag in Python after reading it. A tagged request therefore returns a page
    the tag narrowed and a total it did not, and paging past the first page
    of a tagged query skips rows. No caller sends ``tag`` today - the gallery
    filters by category and search only - so this is recorded rather than
    worked around; the fix is a tag filter the database can run.
    """
    await verify_project_access(project_id, user_id, session)
    parsed_date_from: datetime | None = None
    parsed_date_to: datetime | None = None
    if date_from:
        try:
            parsed_date_from = datetime.fromisoformat(date_from)
        except ValueError:
            pass
    if date_to:
        try:
            parsed_date_to = datetime.fromisoformat(date_to)
        except ValueError:
            pass

    photos, total = await service.list_photos(
        project_id,
        offset=offset,
        limit=limit,
        category=category,
        tag=tag,
        date_from=parsed_date_from,
        date_to=parsed_date_to,
        search=search,
        location_id=location_id,
    )
    return PhotoListResponse(
        items=[_photo_to_response(p) for p in photos],
        total=total,
        offset=offset,
        limit=limit,
    )


# ── Timeline ────────────────────────────────────────────────────────────


GALLERY_LIMIT = 500
"""How many photos the timeline view reads in one go.

It is a "show me everything" surface with no paging control, so this cap is
the only thing between a long-running project and a response carrying every
photo it ever took. The number is not new, it has always been in the service.
What is new is that the caller is told about it.

There used to be a second route here, ``GET /photos/gallery/``, whose body was
character for character the same as ``get_timeline`` below: same service call,
same limit, same envelope. Two URLs for one payload is a question every
future reader has to answer again ("which do I call, and how do they differ?"),
so it was retired once nothing called it. The name survives on this constant
because both surfaces read the same cap.
"""


@router.get("/photos/timeline/", response_model=PhotoListResponse)
async def get_timeline(
    session: SessionDep,
    project_id: uuid.UUID = Query(...),
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    service: PhotoService = Depends(_get_photo_service),
) -> PhotoListResponse:
    """Read the project's photos for the timeline view, newest first.

    This used to answer with date groups, and a group list cannot carry an
    honest page size: truncating at ``GALLERY_LIMIT`` photos leaves a count of
    days, and a reader comparing that to a photo total is told a slice is a
    whole. The route now answers with the same photo page the gallery reads
    and the client groups by capture date, which is presentation. Grouping is
    a pure function of the rows, the date key being the leading ten characters
    of ``taken_at`` falling back to ``created_at``, so it moves to the client
    without changing what any day contains.
    """
    await verify_project_access(project_id, user_id, session)
    photos, total = await service.get_gallery(project_id, limit=GALLERY_LIMIT)
    return PhotoListResponse(
        items=[_photo_to_response(p) for p in photos],
        total=total,
        offset=0,
        limit=GALLERY_LIMIT,
    )


# ── Recent photos across the caller's projects ──────────────────────────


@router.get(
    "/photos/recent/",
    response_model=list[RecentPhotoResponse],
    dependencies=[Depends(RequirePermission("documents.read"))],
)
async def list_recent_photos(
    session: SessionDep,
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    limit: int = Query(default=12, ge=1, le=48),
    project_id: uuid.UUID | None = Query(default=None),
    service: PhotoService = Depends(_get_photo_service),
) -> list[RecentPhotoResponse]:
    """Most recent photos across every project the caller can access.

    Powers the dashboard "Latest site photos" widget. Access control is
    enforced in the service: only projects the user owns or is a member
    of (admins: all) contribute photos, so this never leaks site
    documentation from a project the caller cannot open. Ordered newest
    first by ``taken_at`` with ``created_at`` as the null fallback.

    ``project_id`` narrows the feed to one project, which is what the
    dashboard passes when a project is selected. It intersects with the
    accessible set in the service rather than replacing it, so it can only
    ever return fewer rows than the unfiltered call, never different ones.

    Each item carries the project name (joined server-side) and a
    relative thumbnail URL matching the existing ``/photos/{id}/thumb/``
    route the gallery already loads through ``AuthImage``.
    """
    rows = await service.recent_across_projects(user_id, limit=limit, project_id=project_id)
    return [
        RecentPhotoResponse(
            id=photo.id,
            project_id=photo.project_id,
            project_name=project_name,
            caption=photo.caption,
            category=photo.category,
            taken_at=photo.taken_at,
            created_at=photo.created_at,
            file_url=f"/api/v1/documents/photos/{photo.id}/thumb/",
        )
        for photo, project_name in rows
    ]


# ── Get single photo ────────────────────────────────────────────────────


@router.get(
    "/photos/{photo_id}",
    response_model=PhotoResponse,
    dependencies=[Depends(RequirePermission("documents.read"))],
)
async def get_photo(
    photo_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    service: PhotoService = Depends(_get_photo_service),
) -> PhotoResponse:
    """Get a single photo's metadata.

    IDOR-guarded via the parent project (A-DOC-04): a non-member is
    404'd before any photo metadata is disclosed - same contract as
    ``serve_photo_file`` / ``get_sheet``.
    """
    photo = await service.get_photo(photo_id)
    await verify_project_access(photo.project_id, user_id, session)
    return _photo_to_response(photo)


def _resolve_photo_blob(
    stored_path: str | None,
    active_base: Path,
    sub_parts: tuple[str, ...],
    project_id: object | None = None,
) -> Path | None:
    """Resolve a photo blob to an existing file, re-homing across data dirs.

    Photos record an ABSOLUTE ``file_path`` at upload time. When the data dir
    later changes - a fresh ``--data-dir`` per release, a restored backup, or
    ``OE_DATA_DIR`` being introduced after the fact - that absolute path goes
    stale and the blob 404s even though the same file is present under the
    current base. That is exactly why previously uploaded photos stop showing
    while freshly uploaded ones (written under the active base) still work.

    This mirrors :meth:`LocalStorageBackend._existing_path_for`: try the stored
    path first, then re-home by the tail after the base's own leaf name against
    the active base and every other platform-owned data root. Containment is
    re-checked with ``relative_to`` against each trusted base, and symlinks are
    rejected, so a crafted path can never escape a data root. Read-only; never
    used for writes. Returns ``None`` when the blob exists nowhere reachable.
    """
    if not stored_path:
        return None
    stored = Path(stored_path)
    active_base = active_base.resolve()

    # 1) Stored path as written - the common case for unchanged installs.
    try:
        primary = stored.resolve()
        if (
            primary.is_file()
            and not primary.is_symlink()
            and is_within_safe_root(primary, extra_roots=[active_base])
            and (project_id is None or is_within_project_scope(primary, project_id, extra_roots=[active_base]))
        ):
            return primary
    except OSError:
        pass

    # 2) Re-home by the tail after the base's leaf name (everything after the
    # last ``photos`` / ``thumbs`` segment), then probe the active base plus
    # each other safe data root. This is what makes a photo written under a
    # previous data dir resolve after the dir changes.
    leaf = active_base.name.lower()
    parts = stored.parts
    lowered = [seg.lower() for seg in parts]
    if leaf not in lowered:
        return None
    idx = len(lowered) - 1 - lowered[::-1].index(leaf)
    key_parts = parts[idx + 1 :]
    if not key_parts:
        return None

    candidate_bases = [active_base]
    candidate_bases.extend(root.resolve().joinpath(*sub_parts) for root in safe_data_roots())
    seen: set[Path] = set()
    for raw_base in candidate_bases:
        base = raw_base.resolve()
        if base in seen:
            continue
        seen.add(base)
        try:
            candidate = base.joinpath(*key_parts).resolve()
            candidate.relative_to(base)
        except (OSError, ValueError):
            continue
        if project_id is not None and not is_within_project_scope(candidate, project_id, extra_roots=[base]):
            continue
        if candidate.is_file() and not candidate.is_symlink():
            return candidate
    return None


# ── Serve photo file ────────────────────────────────────────────────────


@router.get(
    "/photos/{photo_id}/file/",
    dependencies=[Depends(RequirePermission("documents.read"))],
)
async def serve_photo_file(
    photo_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    service: PhotoService = Depends(_get_photo_service),
) -> FileResponse:
    """Serve the actual photo file."""
    photo = await service.get_photo(photo_id)
    await verify_project_access(photo.project_id, user_id, session)
    photo_base = Path(PHOTO_BASE).resolve()

    # Re-home the blob against the current data dir: a photo whose absolute
    # ``file_path`` was written under an earlier data dir must still resolve, or
    # previously uploaded photos silently 404 while new ones work. The helper
    # enforces safe-root containment and rejects symlinks, so this stays as
    # locked down as the previous explicit checks.
    file_path = _resolve_photo_blob(photo.file_path, photo_base, ("photos",), photo.project_id)
    if file_path is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Photo file not found on disk",
        )

    # Determine media type from extension
    ext = file_path.suffix.lower()
    media_types = {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
        ".heic": "image/heic",
        ".heif": "image/heif",
        ".tiff": "image/tiff",
        ".tif": "image/tiff",
    }
    media_type = media_types.get(ext, "image/jpeg")

    safe_dl_name = _sanitize_filename(photo.filename or f"photo{ext}")
    return FileResponse(
        path=str(file_path),
        filename=safe_dl_name,
        media_type=media_type,
        content_disposition_type="attachment",
    )


# ── Serve photo thumbnail ──────────────────────────────────────────────


@router.get(
    "/photos/{photo_id}/thumb/",
    dependencies=[Depends(RequirePermission("documents.read"))],
)
async def serve_photo_thumbnail(
    photo_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    service: PhotoService = Depends(_get_photo_service),
) -> FileResponse:
    """Serve the generated thumbnail for a photo.

    Falls back to the full-resolution file when no thumbnail was generated
    (legacy photos uploaded before the thumbnail pipeline, or images for
    which Pillow couldn't produce a thumb). The fallback keeps the gallery
    grid functional rather than showing broken-image tiles.
    """
    photo = await service.get_photo(photo_id)
    await verify_project_access(photo.project_id, user_id, session)

    thumb_base = Path(PHOTO_THUMB_BASE).resolve()
    photo_base = Path(PHOTO_BASE).resolve()

    # Re-home the thumbnail against the current data dir (same stale-absolute
    # path problem as the full-file route). Thumbs live under photos/thumbs.
    thumb_path = _resolve_photo_blob(
        getattr(photo, "thumbnail_path", None), thumb_base, ("photos", "thumbs"), photo.project_id
    )
    if thumb_path is not None:
        return FileResponse(
            path=str(thumb_path),
            media_type="image/jpeg",
            headers={"Cache-Control": "public, max-age=86400"},
        )

    # Fallback: serve the full file so the gallery never breaks, re-homed too.
    file_path = _resolve_photo_blob(photo.file_path, photo_base, ("photos",), photo.project_id)
    if file_path is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Photo file not found on disk",
        )
    ext = file_path.suffix.lower()
    media_types = {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
        ".heic": "image/heic",
        ".heif": "image/heif",
        ".tiff": "image/tiff",
        ".tif": "image/tiff",
    }
    media_type = media_types.get(ext, "image/jpeg")
    return FileResponse(
        path=str(file_path),
        media_type=media_type,
        headers={"Cache-Control": "public, max-age=3600"},
    )


# ── Update photo ────────────────────────────────────────────────────────


@router.patch("/photos/{photo_id}", response_model=PhotoResponse)
async def update_photo(
    photo_id: uuid.UUID,
    data: PhotoUpdate,
    session: SessionDep,
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    _perm: None = Depends(RequirePermission("documents.update")),
    service: PhotoService = Depends(_get_photo_service),
) -> PhotoResponse:
    """Update photo metadata (caption, tags, category).

    R7 audit: the caller must have access to the photo's parent project
    - without this guard any user with the ``documents.update``
    permission could edit a photo belonging to another tenant by
    guessing its UUID. ``verify_project_access`` collapses missing /
    cross-tenant into the same 404 surface so the response cannot be
    used as an enumeration oracle.
    """
    photo = await service.get_photo(photo_id)
    await verify_project_access(photo.project_id, user_id, session)
    photo = await service.update_photo(photo_id, data)
    return _photo_to_response(photo)


# ── Delete photo ────────────────────────────────────────────────────────


@router.delete("/photos/{photo_id}", status_code=204)
async def delete_photo(
    photo_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    _perm: None = Depends(RequirePermission("documents.delete")),
    service: PhotoService = Depends(_get_photo_service),
) -> None:
    """Delete a photo and its file.

    R7 audit: cross-tenant IDOR guard. Mirrors ``update_photo`` -
    without it, knowledge of a UUID was enough to wipe another tenant's
    site documentation.
    """
    photo = await service.get_photo(photo_id)
    await verify_project_access(photo.project_id, user_id, session)
    await service.delete_photo(photo_id)


# ══════════════════════════════════════════════════════════════════════════
# Sheet Management endpoints
# NOTE: These MUST come BEFORE /{document_id} parametric routes.
# ══════════════════════════════════════════════════════════════════════════


def _get_sheet_service(session: SessionDep) -> SheetService:
    return SheetService(session)


def _sheet_to_response(sheet: object) -> SheetResponse:
    """Build a SheetResponse from a Sheet ORM object."""
    return SheetResponse(
        id=sheet.id,  # type: ignore[attr-defined]
        project_id=sheet.project_id,  # type: ignore[attr-defined]
        document_id=sheet.document_id,  # type: ignore[attr-defined]
        page_number=sheet.page_number,  # type: ignore[attr-defined]
        sheet_number=sheet.sheet_number,  # type: ignore[attr-defined]
        sheet_title=sheet.sheet_title,  # type: ignore[attr-defined]
        discipline=sheet.discipline,  # type: ignore[attr-defined]
        revision=sheet.revision,  # type: ignore[attr-defined]
        revision_date=sheet.revision_date,  # type: ignore[attr-defined]
        scale=sheet.scale,  # type: ignore[attr-defined]
        is_current=sheet.is_current,  # type: ignore[attr-defined]
        previous_version_id=sheet.previous_version_id,  # type: ignore[attr-defined]
        thumbnail_path=sheet.thumbnail_path,  # type: ignore[attr-defined]
        metadata=getattr(sheet, "metadata_", {}),  # type: ignore[attr-defined]
        created_by=sheet.created_by,  # type: ignore[attr-defined]
        created_at=sheet.created_at,  # type: ignore[attr-defined]
        updated_at=sheet.updated_at,  # type: ignore[attr-defined]
    )


# ── List sheets ────────────────────────────────────────────────────────


@router.get("/sheets/", response_model=SheetListResponse)
async def list_sheets(
    session: SessionDep,
    response: Response,
    project_id: uuid.UUID = Query(...),
    discipline: str | None = Query(default=None),
    revision: str | None = Query(default=None),
    document_id: str | None = Query(default=None),
    current_only: bool = Query(default=False),
    needs_review: bool | None = Query(
        default=None, description="Only sheets whose title block read awaits confirmation."
    ),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=500),
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    service: SheetService = Depends(_get_sheet_service),
) -> SheetListResponse:
    """List sheets for a project with optional filters.

    ``limit`` caps at 500 and the register asks for exactly that, so without
    the count a truncated page and a whole one are the same response. The
    count now travels in the body as ``total``. ``X-Total-Count`` is still
    sent, carrying the same number, because a header costs nothing and
    anything scripted against this route already reads it.
    """
    await verify_project_access(project_id, user_id, session)
    sheets, total = await service.list_sheets(
        project_id,
        offset=offset,
        limit=limit,
        discipline=discipline,
        revision=revision,
        document_id=document_id,
        current_only=current_only,
        needs_review=needs_review,
    )
    response.headers["X-Total-Count"] = str(total)
    return SheetListResponse(
        items=[_sheet_to_response(s) for s in sheets],
        total=total,
        offset=offset,
        limit=limit,
    )


# ── Distinct disciplines ───────────────────────────────────────────────


@router.get("/sheets/disciplines/", response_model=list[str])
async def list_disciplines(
    session: SessionDep,
    project_id: uuid.UUID = Query(...),
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    service: SheetService = Depends(_get_sheet_service),
) -> list[str]:
    """List distinct discipline values for a project."""
    await verify_project_access(project_id, user_id, session)
    return await service.get_disciplines(project_id)


# ── Split PDF into sheets ──────────────────────────────────────────────


@router.post("/sheets/split-pdf/", response_model=list[SheetResponse], status_code=201)
async def split_pdf(
    session: SessionDep,
    response: Response,
    project_id: uuid.UUID = Query(...),
    file: UploadFile = File(...),
    content_length: int | None = Header(default=None),
    user_id: CurrentUserId = "",  # type: ignore[assignment]
    _perm: None = Depends(RequirePermission("documents.create")),
    service: SheetService = Depends(_get_sheet_service),
) -> list[SheetResponse]:
    """Upload a multi-page PDF and auto-split into individual sheets.

    Extracts text from each page to detect sheet number, title, scale,
    and revision. Auto-detects discipline from sheet number prefix.
    Generates thumbnails for each page.
    """
    await verify_project_access(project_id, user_id, session)
    naming = await check_document_name(session, project_id, file.filename or "", file_kind="sheet")
    # No upload size cap - per product policy.
    try:
        sheets = await service.split_pdf_to_sheets(project_id, file, user_id)
        for sheet in sheets:
            await record_document_name(session, project_id, "sheet", sheet.id, file.filename or "", naming)
        # Counts for the register's "needs review" chip; the body stays the list of sheets.
        flagged = [s for s in sheets if (s.metadata_ or {}).get("extraction", {}).get("needs_review")]
        response.headers["X-Sheets-Needs-Review"] = str(len(flagged))
        response.headers["X-Sheets-Held"] = str(
            sum(1 for s in flagged if (s.metadata_ or {}).get("status") == "pending_review")
        )
        return [_sheet_to_response(s) for s in sheets]
    except HTTPException:
        raise
    except Exception:
        logger.exception("Failed to split PDF into sheets")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to split PDF into sheets",
        )


@router.post("/sheets/reread-title-blocks/", response_model=SheetRereadSummary)
async def reread_title_blocks(
    session: SessionDep,
    project_id: uuid.UUID = Query(...),
    user_id: CurrentUserId = "",  # type: ignore[assignment]
    _perm: None = Depends(RequirePermission("documents.update")),
    service: SheetService = Depends(_get_sheet_service),
) -> SheetRereadSummary:
    """Read every sheet's title block again from the PDF already stored.

    For a register imported before the title block reader was fixed: the
    fields it got wrong are read again and the revision stacks rebuilt, with
    no re-upload. A field somebody corrected by hand is left alone.
    """
    await verify_project_access(project_id, user_id, session)
    return SheetRereadSummary.model_validate(await service.reread_title_blocks(project_id))


# ── Sheet completeness (drawing index reconciliation) ──────────────────


@router.post("/sheets/check-completeness/", response_model=SheetCompletenessResponse)
async def check_sheet_completeness(
    data: SheetCompletenessRequest,
    user_id: CurrentUserId,
    session: SessionDep,
    _perm: None = Depends(RequirePermission("documents.create")),
    service: SheetService = Depends(_get_sheet_service),
) -> SheetCompletenessResponse:
    """Reconcile the project's uploaded sheets against a drawing index.

    Parses the index (an uploaded index PDF, a pasted sheet list, or a
    structured override), diffs it against the project's actual ``Sheet`` rows,
    and persists a document-target ``ValidationReport`` under the
    ``sheet_completeness`` rule set - flagging missing sheets (error), extra
    sheets and revision mismatches (warning). Read the report back through the
    standard ``/v1/validation/reports/`` endpoints.
    """
    await verify_project_access(data.project_id, user_id, session)
    try:
        result = await service.check_completeness(
            data.project_id,
            user_id=uuid.UUID(user_id) if user_id else None,
            index_document_id=data.index_document_id,
            index_page=data.index_page,
            pasted_index=data.pasted_index,
            expected_sheets=data.expected_sheets,
            current_only=data.current_only,
        )
    except ValueError as exc:
        msg = str(exc)
        # "not found" is an IDOR-safe 404 (missing or foreign index document);
        # every other ValueError is bad/unreadable input -> 422.
        code = status.HTTP_404_NOT_FOUND if "not found" in msg.lower() else status.HTTP_422_UNPROCESSABLE_CONTENT
        raise HTTPException(status_code=code, detail=msg) from exc
    return SheetCompletenessResponse.model_validate(result)


# ── Get single sheet ───────────────────────────────────────────────────


@router.get(
    "/sheets/{sheet_id}",
    response_model=SheetResponse,
    dependencies=[Depends(RequirePermission("documents.read"))],
)
async def get_sheet(
    sheet_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    service: SheetService = Depends(_get_sheet_service),
) -> SheetResponse:
    """Get a single sheet's metadata."""
    sheet = await service.get_sheet(sheet_id)
    await verify_project_access(sheet.project_id, user_id, session)
    return _sheet_to_response(sheet)


# ── Sheet thumbnail ────────────────────────────────────────────────────


@router.get(
    "/sheets/{sheet_id}/thumbnail/",
    dependencies=[Depends(RequirePermission("documents.read"))],
)
async def get_sheet_thumbnail(
    sheet_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    service: SheetService = Depends(_get_sheet_service),
) -> FileResponse:
    """The page image rendered at split time, for the title block preview.

    Served from the sheet thumbnail directory only; the stored path is
    re-homed by file name so a data directory that moved still resolves.
    """
    sheet = await service.get_sheet(sheet_id)
    await verify_project_access(sheet.project_id, user_id, session)
    if not sheet.thumbnail_path:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Sheet has no thumbnail")
    base = Path(SHEET_THUMB_BASE).resolve()
    candidate = (base / str(sheet.project_id) / Path(sheet.thumbnail_path).name).resolve()
    if base not in candidate.parents or candidate.is_symlink() or not candidate.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Thumbnail not found on disk")
    return FileResponse(path=str(candidate), media_type="image/png")


# ── Update sheet ───────────────────────────────────────────────────────


@router.patch("/sheets/{sheet_id}", response_model=SheetResponse)
async def update_sheet(
    sheet_id: uuid.UUID,
    data: SheetUpdate,
    session: SessionDep,
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    _perm: None = Depends(RequirePermission("documents.update")),
    service: SheetService = Depends(_get_sheet_service),
) -> SheetResponse:
    """Update sheet metadata (discipline, title, revision, etc.).

    R7 audit: cross-tenant IDOR guard on the parent project. Without
    it, ``documents.update`` was enough to mutate any tenant's sheet
    metadata.
    """
    sheet = await service.get_sheet(sheet_id)
    await verify_project_access(sheet.project_id, user_id, session)
    sheet = await service.update_sheet(sheet_id, data)
    return _sheet_to_response(sheet)


@router.post("/sheets/confirm-bulk/", response_model=SheetConfirmBulkSummary)
async def confirm_sheets_bulk(
    data: SheetConfirmBulk,
    session: SessionDep,
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    _perm: None = Depends(RequirePermission("documents.update")),
    service: SheetService = Depends(_get_sheet_service),
) -> SheetConfirmBulkSummary:
    """Confirm every held sheet of a project read at or above ``min_confidence``.

    A sheet OCR could not read, or one with no sheet number, is never confirmed
    here: it needs a person.
    """
    await verify_project_access(data.project_id, user_id, session)
    return SheetConfirmBulkSummary(**await service.confirm_bulk(data.project_id, str(user_id), data.min_confidence))


@router.post("/sheets/check-intake/")
async def check_sheet_intake(
    session: SessionDep,
    project_id: uuid.UUID = Query(...),
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    _perm: None = Depends(RequirePermission("documents.create")),
    service: SheetService = Depends(_get_sheet_service),
) -> dict:
    """Run the ``sheet_intake`` rules (number present and unique, revision order, unconfirmed reads)."""
    await verify_project_access(project_id, user_id, session)
    return await service.check_intake(project_id, user_id=uuid.UUID(user_id) if user_id else None)


@router.post("/sheets/{sheet_id}/confirm-extraction/", response_model=SheetResponse)
async def confirm_sheet_extraction(
    sheet_id: uuid.UUID,
    session: SessionDep,
    data: SheetConfirmRequest | None = None,
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    _perm: None = Depends(RequirePermission("documents.update")),
    service: SheetService = Depends(_get_sheet_service),
) -> SheetResponse:
    """Accept, with optional corrections, how a sheet's title block was read.

    The corrections are recorded as hand edits, then the sheet takes its place
    in the revision stack and supersedes what it replaces. Confirming again
    changes nothing.
    """
    sheet = await service.get_sheet(sheet_id)
    await verify_project_access(sheet.project_id, user_id, session)
    sheet = await service.confirm_extraction(sheet_id, str(user_id), data.changes() if data else None)
    return _sheet_to_response(sheet)


@router.post("/sheets/bulk-update/", response_model=list[SheetResponse])
async def bulk_update_sheets(
    data: SheetBulkUpdate,
    session: SessionDep,
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    _perm: None = Depends(RequirePermission("documents.update")),
    service: SheetService = Depends(_get_sheet_service),
) -> list[SheetResponse]:
    """Set the same discipline, revision, date or scale on several sheets at once.

    Access is checked on the project the request names, and the service refuses
    any sheet that does not belong to it.
    """
    await verify_project_access(data.project_id, user_id, session)
    changes = data.changes()
    if not changes.model_fields_set:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="No field to change")
    sheets = await service.bulk_update_sheets(data.project_id, data.sheet_ids, changes)
    return [_sheet_to_response(sheet) for sheet in sheets]


# ── Delete sheet ───────────────────────────────────────────────────────


@router.delete("/sheets/{sheet_id}", status_code=204)
async def delete_sheet(
    sheet_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    _perm: None = Depends(RequirePermission("documents.delete")),
    service: SheetService = Depends(_get_sheet_service),
) -> None:
    """Hard-delete a sheet (drawing page extracted from a multi-page PDF).

    IDOR-guarded via the parent project so a 404 is returned for sheets
    the caller cannot reach.
    """
    sheet = await service.get_sheet(sheet_id)
    await verify_project_access(sheet.project_id, user_id, session)
    await service.delete_sheet(sheet_id)


# ── Version history ────────────────────────────────────────────────────


@router.get(
    "/sheets/{sheet_id}/versions/",
    response_model=SheetVersionHistory,
    dependencies=[Depends(RequirePermission("documents.read"))],
)
async def get_sheet_versions(
    sheet_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    service: SheetService = Depends(_get_sheet_service),
) -> SheetVersionHistory:
    """Get version history for a sheet."""
    sheet = await service.get_sheet(sheet_id)
    await verify_project_access(sheet.project_id, user_id, session)
    result = await service.get_version_history(sheet_id)
    return SheetVersionHistory(
        current=_sheet_to_response(result["current"]),
        history=[_sheet_to_response(s) for s in result["history"]],
    )


# ══════════════════════════════════════════════════════════════════════════
# Document ↔ BIM element links
# NOTE: These MUST come BEFORE /{document_id} parametric routes to avoid
#       FastAPI matching "/bim-links" as a document_id (route shadowing).
# ══════════════════════════════════════════════════════════════════════════


def _get_bim_link_service(session: SessionDep) -> DocumentBIMLinkService:
    return DocumentBIMLinkService(session)


def _bim_link_to_response(link: object) -> DocumentBIMLinkResponse:
    """Build a DocumentBIMLinkResponse from a DocumentBIMLink ORM object."""
    return DocumentBIMLinkResponse.model_validate(link)


@router.get("/bim-links/", response_model=DocumentBIMLinkListResponse)
async def list_bim_links(
    session: SessionDep,
    element_id: uuid.UUID | None = Query(default=None),
    document_id: uuid.UUID | None = Query(default=None),
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    _perm: None = Depends(RequirePermission("documents.read")),
    service: DocumentBIMLinkService = Depends(_get_bim_link_service),
) -> DocumentBIMLinkListResponse:
    """List Document ↔ BIM element links.

    Exactly one of ``element_id`` or ``document_id`` must be supplied:
    - ``element_id=X`` - every document linked to BIM element X
    - ``document_id=Y`` - every BIM element linked from document Y

    R7 audit: the caller must have access to the project the lookup
    keys into. Without this guard, ``documents.read`` was enough to
    enumerate every BIM ↔ document link in the database - a sizable
    cross-tenant data leak. 404 keeps the surface symmetric with the
    rest of the documents IDOR contract.
    """
    if (element_id is None) == (document_id is None):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Exactly one of 'element_id' or 'document_id' must be provided",
        )

    # Resolve the project the query keys into and 404 on missing /
    # cross-tenant. Inline imports keep the module decoupled at import
    # time while letting the helper participate in the active session.
    from app.modules.bim_hub.models import BIMElement, BIMModel
    from app.modules.documents.models import Document as _DocModel

    if element_id is not None:
        element = await session.get(BIMElement, element_id)
        if element is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="BIM element not found",
            )
        model = await session.get(BIMModel, element.model_id)
        if model is None or model.project_id is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="BIM element not found",
            )
        await verify_project_access(model.project_id, user_id, session)
        links = await service.list_links_for_element(element_id)
    else:
        assert document_id is not None  # narrowing for type-checkers
        doc = await session.get(_DocModel, document_id)
        if doc is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Document not found",
            )
        await verify_project_access(doc.project_id, user_id, session)
        links = await service.list_links_for_document(document_id)

    items = [_bim_link_to_response(link) for link in links]
    return DocumentBIMLinkListResponse(items=items, total=len(items))


@router.post(
    "/bim-links/",
    response_model=DocumentBIMLinkResponse,
    status_code=201,
)
async def create_bim_link(
    payload: DocumentBIMLinkCreate,
    session: SessionDep,
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    _perm: None = Depends(RequirePermission("documents.create")),
    service: DocumentBIMLinkService = Depends(_get_bim_link_service),
) -> DocumentBIMLinkResponse:
    """Create a new Document ↔ BIM element link.

    R7 audit: enforce project access on BOTH ends of the link before
    creating it. A caller with only ``documents.create`` previously
    could splice arbitrary BIM elements to arbitrary documents (no
    project check) - a clean cross-tenant linkage attack used to
    surface "phantom" drawings in another tenant's viewer.
    """
    from app.modules.bim_hub.models import BIMElement, BIMModel
    from app.modules.documents.models import Document as _DocModel

    doc = await session.get(_DocModel, payload.document_id)
    if doc is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document not found",
        )
    await verify_project_access(doc.project_id, user_id, session)

    element = await session.get(BIMElement, payload.bim_element_id)
    if element is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="BIM element not found",
        )
    model = await session.get(BIMModel, element.model_id)
    if model is None or model.project_id is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="BIM element not found",
        )
    await verify_project_access(model.project_id, user_id, session)

    parsed_user_id: uuid.UUID | None = None
    if user_id:
        try:
            parsed_user_id = uuid.UUID(str(user_id))
        except (ValueError, TypeError):
            parsed_user_id = None

    link = await service.create_link(payload, user_id=parsed_user_id)
    return _bim_link_to_response(link)


@router.delete("/bim-links/{link_id}", status_code=204)
async def delete_bim_link(
    link_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    _perm: None = Depends(RequirePermission("documents.delete")),
    service: DocumentBIMLinkService = Depends(_get_bim_link_service),
) -> None:
    """Delete a Document ↔ BIM element link.

    R7 audit: the caller must have access to the parent document's
    project before the link is removed. Otherwise the ``documents.delete``
    grant on tenant A let you wipe links inside tenant B.
    """
    from app.modules.documents.models import Document as _DocModel
    from app.modules.documents.models import DocumentBIMLink as _LinkModel

    link = await session.get(_LinkModel, link_id)
    if link is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="DocumentBIMLink not found",
        )
    doc = await session.get(_DocModel, link.document_id)
    if doc is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="DocumentBIMLink not found",
        )
    await verify_project_access(doc.project_id, user_id, session)
    await service.delete_link(link_id)


# ══════════════════════════════════════════════════════════════════════════
# Bulk operations (must come BEFORE parametric /{document_id})
# ══════════════════════════════════════════════════════════════════════════


async def _readable_document_ids(
    session,  # type: ignore[no-untyped-def]
    user_id: str,
    ids: list[uuid.UUID],
    *,
    for_delete: bool = False,
) -> list[uuid.UUID]:
    """The subset of ``ids`` the caller could open one by one.

    With ``for_delete`` the single ``DELETE /{document_id}`` rules also apply:
    folder write access, and editors only remove their own uploads.

    Applies the guard ``GET /{document_id}/references`` applies to a single
    document - project membership, then folder read - so asking about a batch
    never reveals more than asking about each document would. Ids the caller
    cannot see are dropped silently, the batch analogue of that endpoint's
    404. Membership and folder access are resolved once per project and
    folder, not once per document.
    """
    from sqlalchemy import select as _select

    from app.modules.documents.folder_permissions_service import (
        can_write,
        folder_access_for,
        kind_and_path_for_document,
    )
    from app.modules.documents.models import Document

    rows = (
        await session.execute(
            _select(Document.id, Document.project_id, Document.category, Document.uploaded_by).where(
                Document.id.in_(ids)
            )
        )
    ).all()

    project_ok: dict[uuid.UUID, bool] = {}
    folder_role: dict[tuple[uuid.UUID, str, str | None], str | None] = {}
    caller = uuid.UUID(str(user_id))
    readable: list[uuid.UUID] = []
    for doc_id, project_id, category, uploaded_by in rows:
        if project_id not in project_ok:
            try:
                await _verify_project_membership_or_404(project_id, user_id, session)
                project_ok[project_id] = True
            except HTTPException:
                project_ok[project_id] = False
        if not project_ok[project_id]:
            continue
        kind, path = kind_and_path_for_document(category)
        folder_key = (project_id, kind, path)
        if folder_key not in folder_role:
            folder_role[folder_key] = await folder_access_for(
                session,
                project_id=project_id,
                user_id=caller,
                scope_kind=kind,
                scope_path=path,
            )
        role = folder_role[folder_key]
        if role is None:
            continue
        if for_delete:
            if role != "owner" and not can_write(role):
                continue
            if role == "editor" and uploaded_by and str(uploaded_by) != str(user_id):
                continue
        readable.append(doc_id)
    # Another organisation's work in progress stays out of a batch too.
    from app.modules.cde.organisations import hidden_document_ids

    by_project: dict[uuid.UUID, list[str]] = {}
    for doc_id, project_id, _category, _uploaded_by in rows:
        if doc_id in readable:
            by_project.setdefault(project_id, []).append(str(doc_id))
    hidden: set[str] = set()
    for project_id, doc_ids in by_project.items():
        hidden |= await hidden_document_ids(session, project_id, user_id, doc_ids)
    readable = [d for d in readable if str(d) not in hidden]
    # Keep the caller's order, which is the order the selection was made in.
    order = {doc_id: index for index, doc_id in enumerate(ids)}
    readable.sort(key=lambda doc_id: order.get(doc_id, len(order)))
    return readable


@router.post(
    "/batch/references/",
    response_model=DocumentBatchReferencesResponse,
)
async def batch_document_references(
    body: DocumentBatchReferencesRequest,
    user_id: CurrentUserId,
    session: SessionDep,
    service: DocumentService = Depends(_get_service),
) -> DocumentBatchReferencesResponse:
    """Report what still points at any document of a bulk delete.

    The bulk counterpart of ``GET /{document_id}/references``, read before a
    multi-file delete so its prompt can say what the whole delete severs.
    Read-only, and guarded per document exactly like the single endpoint:
    documents the caller cannot open are left out rather than refused, and
    ``checked`` says how many were looked at.
    """
    readable = await _readable_document_ids(session, str(user_id), list(body.ids))
    return await service.get_references_batch(readable)


@router.post(
    "/batch/delete/",
    status_code=200,
    dependencies=[Depends(RequirePermission("documents.delete"))],
)
async def batch_delete_documents(
    body: DocumentBatchDeleteRequest,
    user_id: CurrentUserId,
    session: SessionDep,
    service: DocumentService = Depends(_get_service),
) -> dict:
    """Delete multiple documents in one request.

    Before anything is removed the batch is checked for rows elsewhere in the
    platform that still point at its documents, the same report
    ``POST /batch/references/`` gives. If any of them would be stranded or
    unlinked and the request did not set ``acknowledge_references``, nothing
    is deleted and the answer is 409 with that report under
    ``detail.references``. Rows that only retain the id (append-only audit,
    takeoff's own copy of the file) are reported but do not need the
    acknowledgement, because they lose nothing. A batch nothing points at is
    deleted as before, so existing callers see no change there.

    The report of what was severed is returned with the deletion count either
    way, so the caller can say afterwards what the delete cost.
    """
    allowed = list(dict.fromkeys(await _readable_document_ids(session, str(user_id), list(body.ids), for_delete=True)))

    references = await service.get_references_batch(allowed)
    if references.severs and not body.acknowledge_references:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "error": "document_references",
                "message": translate("errors.documents_batch_delete_referenced", locale=get_locale()),
                "references": references.model_dump(mode="json"),
            },
        )

    # Each document goes through the same delete the single endpoint uses.
    # A bare bulk DELETE of the rows skipped everything around it: no
    # ``documents.document.deleted`` (so the file-reference purge and the
    # search index never heard of it), no takeoff copy of a blob it still
    # reads, and the file left on disk for good. ``batch=True`` holds the
    # deleted event and every file removal until this request commits, so a
    # failure on a later document rolls back to a state with nothing missing.
    actor = str(user_id) if user_id else None
    for doc_id in allowed:
        await service.delete_document(doc_id, user_id=actor, batch=True)
    deleted = len(allowed)
    logger.info(
        "Bulk delete documents: requested=%d deleted=%d user=%s",
        len(body.ids),
        deleted,
        user_id,
    )
    return {
        "requested": len(body.ids),
        "deleted": deleted,
        "references": references.model_dump(mode="json"),
    }


# ══════════════════════════════════════════════════════════════════════════
# Public share-link endpoints
# NOTE: These MUST come BEFORE /{document_id} parametric routes to avoid
#       FastAPI matching "share-links" as a document_id (route shadowing).
#       Endpoints are intentionally public - they DO NOT require auth.
# ══════════════════════════════════════════════════════════════════════════


def _throttle_share_link(request: Request, token: str) -> None:
    """Refuse a public share-link call once the caller or the link is over its budget."""
    ok_ip, _ = share_link_limiter.is_allowed(f"ip:{client_identifier(request)}:{token}")
    ok_tok, _ = share_link_limiter.is_allowed(f"tok:{token}", max_requests=SHARE_LINK_TOKEN_MAX_PER_MINUTE)
    if not (ok_ip and ok_tok):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many attempts. Please wait a moment and try again.",
            headers={"Retry-After": "60"},
        )


@router.get(
    "/share-links/{token}/",
    response_model=ShareLinkPublicInfo,
)
async def get_share_link_info(
    token: str,
    request: Request,
    session: SessionDep,
) -> ShareLinkPublicInfo:
    """Public probe - what the recipient sees BEFORE entering a password.

    Returns the filename so the share page can display a meaningful
    title, plus two flags so the frontend knows whether to prompt for a
    password or render an "expired" notice. Revoked links 404 so a
    third party can't tell whether a token is wrong, revoked, or expired.
    """
    from app.modules.documents.share_service import (
        _is_expired,
        _load_link_by_token,
        get_share_link_public,
    )

    _throttle_share_link(request, token)
    probe = await _load_link_by_token(session, token)
    if probe is not None and not probe.revoked and probe.scope != "document":
        name = probe.label or ""
        if probe.scope == "folder" and probe.folder_id is not None and not name:
            from app.modules.documents.models import DocumentFolder

            folder = await session.get(DocumentFolder, probe.folder_id)
            name = folder.name if folder is not None else ""
        return ShareLinkPublicInfo(
            filename=name,
            requires_password=bool(probe.password_hash),
            expired=_is_expired(probe),
            scope=probe.scope,
            permission=probe.permission,
        )
    link, doc = await get_share_link_public(session, token)
    return ShareLinkPublicInfo(
        filename=doc.name,
        requires_password=bool(link.password_hash),
        expired=_is_expired(link),
        scope=link.scope,
        permission=link.permission,
    )


@router.post(
    "/share-links/{token}/access/",
    response_model=ShareLinkAccessResponse,
)
async def access_share_link_endpoint(
    token: str,
    body: ShareLinkAccessRequest,
    request: Request,
    session: SessionDep,
) -> ShareLinkAccessResponse:
    """Public unlock - verify password, bump count, return download URL.

    Returns 401 when a password is required and missing/wrong;
    404 when the link is unknown, revoked, or expired.
    """
    from app.modules.documents.file_links import KIND
    from app.modules.documents.share_service import access_share_link, record_event
    from app.modules.file_links.service import signed_url

    _throttle_share_link(request, token)
    link, doc = await access_share_link(
        session,
        token=token,
        password=body.password,
        request=request,
    )
    await record_event(session, link, "view", request=request, target_kind="document", target_id=str(doc.id))
    # A short signed link instead of the password riding along in a query string.
    signed = await signed_url(session, (KIND, doc.id), expires_in=600, audience="share_link")
    # Downloads go through the share link's own route so each one lands in its audit log.
    return ShareLinkAccessResponse(
        download_url=f"/api/v1/documents/share-links/{token}/file/?sig={signed.token}", filename=doc.name
    )


@router.get(
    "/share-links/{token}/file/",
)
async def serve_share_link_file(
    token: str,
    request: Request,
    session: SessionDep,
    password: str | None = Query(default=None),
    sig: str | None = Query(default=None),
) -> FileResponse:
    """Stream the actual file bytes for a share link.

    :func:`access_share_link_endpoint` returns this URL with ``sig``, a short
    signed grant minted after the password check, so no password rides in the
    query string. Without ``sig`` the token + password are re-verified (and
    the download counted) as before.

    Security: re-uses the same containment / symlink rules as the
    authenticated ``/{document_id}/download/`` route.
    """
    from app.modules.documents.share_service import access_share_link, record_event

    _throttle_share_link(request, token)
    if sig is not None:
        from app.modules.documents.share_service import open_signed_share

        link, doc = await open_signed_share(session, token=token, sig=sig)
    else:
        link, doc = await access_share_link(session, token=token, password=password, request=request)
    await record_event(session, link, "download", request=request, target_kind="document", target_id=str(doc.id))
    return _shared_file_response(doc)


@router.post("/share-links/{token}/folder/", response_model=FolderShareListing)
async def list_folder_share(
    token: str,
    body: ShareLinkAccessRequest,
    request: Request,
    session: SessionDep,
) -> FolderShareListing:
    """Public: the current files under a shared folder, read at request time."""
    from app.modules.documents.file_links import KIND
    from app.modules.documents.models import DocumentFolder
    from app.modules.documents.share_service import folder_documents, open_link, record_event
    from app.modules.file_links.service import signed_url

    _throttle_share_link(request, token)
    link = await open_link(session, token=token, password=body.password, scope="folder", request=request)
    folder = await session.get(DocumentFolder, link.folder_id) if link.folder_id else None
    docs = await folder_documents(session, link)
    await record_event(session, link, "view", request=request, target_kind="folder", target_id=str(link.folder_id))
    files = []
    for d in docs:
        # A short signed grant per file, so the password never rides in a download URL.
        signed = await signed_url(session, (KIND, d.id), expires_in=600, audience="share_link")
        files.append(
            FolderShareFile(
                id=d.id,
                name=d.name,
                file_size=d.file_size,
                mime_type=d.mime_type,
                download_url=f"/api/v1/documents/share-links/{link.token}/folder/{d.id}/file/?sig={signed.token}",
            )
        )
    return FolderShareListing(folder_name=folder.name if folder is not None else (link.label or ""), files=files)


@router.get("/share-links/{token}/folder/{document_id}/file/")
async def serve_folder_share_file(
    token: str,
    document_id: uuid.UUID,
    request: Request,
    session: SessionDep,
    sig: str = Query(..., max_length=2048),
) -> FileResponse:
    """Public: one file of a shared folder, with the ``sig`` grant the folder listing minted."""
    from app.modules.documents.share_service import open_signed_folder_file, record_event

    _throttle_share_link(request, token)
    link, doc = await open_signed_folder_file(session, token=token, document_id=document_id, sig=sig)
    link.download_count = (link.download_count or 0) + 1
    await record_event(session, link, "download", request=request, target_kind="document", target_id=str(doc.id))
    return _shared_file_response(doc)


def _shared_file_response(doc: Any) -> FileResponse:
    """Serve a shared document's bytes under the same containment rules as the owner download."""
    upload_base = Path(UPLOAD_BASE).resolve()
    raw = Path(doc.file_path) if doc.file_path else None
    if raw is None:
        # Share links cannot be issued for documents without a stored
        # path - fall through to 404 rather than re-materialise demo
        # placeholders (which is auth-side behaviour).
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="File not found on disk",
        )
    file_path = (raw if raw.is_absolute() else upload_base / raw).resolve()

    # Accept UPLOAD_BASE plus the platform-wide safe data roots, so a file
    # uploaded under an earlier release's data dir still resolves (mirrors the
    # authenticated download route), but only a blob of this document's own
    # project. is_within_safe_root preserves the case-fold + symlink-escape
    # protection of relative_to.
    if not (
        is_within_safe_root(file_path, extra_roots=[upload_base])
        and is_within_project_scope(file_path, doc.project_id, extra_roots=[upload_base, upload_base.parent])
    ):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="File not found on disk",
        )
    if file_path.is_symlink():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Symlinks not permitted",
        )
    if not file_path.exists() or not file_path.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="File not found on disk",
        )

    return FileResponse(
        path=str(file_path),
        filename=doc.name,
        media_type=_serve_media_type(doc.name, doc.mime_type),
    )


def _serve_media_type(name: str | None, stored_mime: str | None) -> str:
    """Resolve the Content-Type to serve a stored file with.

    A specific stored MIME wins. When it is missing or the generic
    ``application/octet-stream`` (what a browser sends when it uploads a video
    or other blob without a type, so that is what we recorded), fall back to a
    guess from the filename extension. Without this a ``.mp4`` served as
    ``application/octet-stream`` will not play in a ``<video>`` element and an
    image will not render inline - the browser treats it as an opaque
    download. Covers already-stored files too, since playback keys off the
    served type, not the recorded one.
    """
    generic = "application/octet-stream"
    if stored_mime and stored_mime.lower() != generic:
        return stored_mime
    guessed, _ = mimetypes.guess_type(name or "")
    return guessed or generic


def _link_to_response(link: object, public_url: str) -> ShareLinkResponse:
    """Build a ShareLinkResponse from a DocumentShareLink ORM row."""
    return ShareLinkResponse(
        id=link.id,  # type: ignore[attr-defined]
        token=link.token,  # type: ignore[attr-defined]
        url=public_url,
        document_id=link.document_id,  # type: ignore[attr-defined]
        requires_password=bool(link.password_hash),  # type: ignore[attr-defined]
        expires_at=link.expires_at,  # type: ignore[attr-defined]
        created_at=link.created_at,  # type: ignore[attr-defined]
        download_count=link.download_count or 0,  # type: ignore[attr-defined]
        revoked=link.revoked,  # type: ignore[attr-defined]
        folder_id=link.folder_id,  # type: ignore[attr-defined]
        scope=link.scope,  # type: ignore[attr-defined]
        permission=link.permission,  # type: ignore[attr-defined]
        label=link.label,  # type: ignore[attr-defined]
    )


def _link_list_item(link: Any) -> ShareLinkListItem:
    from app.modules.documents.share_service import _build_public_url

    return ShareLinkListItem(
        id=link.id,
        token=link.token,
        url=_build_public_url(link.token),
        scope=link.scope,
        permission=link.permission,
        label=link.label,
        requires_password=bool(link.password_hash),
        expires_at=link.expires_at,
        created_at=link.created_at,
        last_accessed_at=link.last_accessed_at,
        download_count=link.download_count or 0,
        revoked=link.revoked,
    )


async def _owned_link(session: Any, link_id: uuid.UUID, user_id: str) -> Any:
    """A share link of a project the caller can access, or 404."""
    from app.modules.documents.share_models import DocumentShareLink

    link = await session.get(DocumentShareLink, link_id)
    if link is None or link.project_id is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Share link not found")
    await verify_project_access(link.project_id, user_id, session)
    return link


@router.post("/folders/{folder_id}/share-links/", response_model=ShareLinkResponse, status_code=201)
async def create_folder_share_link(
    folder_id: uuid.UUID,
    body: ShareLinkCreate,
    user_id: CurrentUserId,
    session: SessionDep,
    _perm: None = Depends(RequirePermission("documents.update")),
) -> ShareLinkResponse:
    """Share a folder and everything below it; the subtree is re-read on every guest request."""
    from app.modules.documents.models import DocumentFolder
    from app.modules.documents.share_service import _build_public_url, assert_folder_shareable, create_share_link

    folder = await session.get(DocumentFolder, folder_id)
    if folder is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Folder not found")
    await verify_project_access(folder.project_id, user_id, session)
    await assert_folder_shareable(session, folder, user_id)
    link = await create_share_link(
        session,
        scope="folder",
        folder_id=folder_id,
        created_by=uuid.UUID(str(user_id)),
        password=body.password,
        expires_in_days=body.expires_in_days,
        permission="view",
        label=body.label,
    )
    return _link_to_response(link, _build_public_url(link.token))


@router.get("/folders/{folder_id}/share-links/", response_model=ShareLinkListResponse)
async def list_folder_share_links(
    folder_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=500, ge=1, le=500),
    _perm: None = Depends(RequirePermission("documents.read")),
) -> ShareLinkListResponse:
    """Active links of one folder."""
    from sqlalchemy import select as _select

    from app.modules.documents.models import DocumentFolder
    from app.modules.documents.share_models import DocumentShareLink

    folder = await session.get(DocumentFolder, folder_id)
    if folder is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Folder not found")
    await verify_project_access(folder.project_id, user_id, session)
    rows = (
        (
            await session.execute(
                _select(DocumentShareLink)
                .where(DocumentShareLink.folder_id == folder_id, DocumentShareLink.revoked.is_(False))
                .order_by(DocumentShareLink.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    return ShareLinkListResponse(
        items=[_link_list_item(link) for link in rows[offset : offset + limit]],
        total=len(rows),
        offset=offset,
        limit=limit,
    )


@router.get("/share-links/by-id/{link_id}/events/", response_model=ShareLinkEventListResponse)
async def list_share_link_events(
    link_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=500, ge=1, le=500),
    _perm: None = Depends(RequirePermission("documents.read")),
) -> ShareLinkEventListResponse:
    """Audit log of any share link (views, downloads, guest replies, refused passwords, revocation)."""
    from app.modules.documents.share_service import list_link_events

    link = await _owned_link(session, link_id, user_id)
    events = await list_link_events(session, link.id)
    return ShareLinkEventListResponse(
        items=[ShareLinkEventItem.model_validate(e) for e in events[offset : offset + limit]],
        total=len(events),
        offset=offset,
        limit=limit,
    )


@router.delete("/share-links/by-id/{link_id}/", status_code=204)
async def revoke_share_link_by_id(
    link_id: uuid.UUID,
    request: Request,
    user_id: CurrentUserId,
    session: SessionDep,
    _perm: None = Depends(RequirePermission("documents.update")),
) -> None:
    """Revoke a share link of any scope."""
    from app.modules.documents.share_service import revoke_link

    link = await _owned_link(session, link_id, user_id)
    await revoke_link(session, link, request=request)


# ══════════════════════════════════════════════════════════════════════════
# Document CRUD by ID (parametric routes - MUST be after /photos/* and /sheets/* routes)
# ══════════════════════════════════════════════════════════════════════════


# ── Get ──────────────────────────────────────────────────────────────────────


@router.get("/{document_id}", response_model=DocumentResponse)
async def get_document(
    document_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    service: DocumentService = Depends(_get_service),
) -> DocumentResponse:
    """Get a single document, honoring folder permissions.

    Non-owner project members are 404'd when the document lives in a
    restricted folder they have no grant on. The 404 (not 403) keeps
    enumeration symmetric with ``verify_project_access``.
    """
    doc = await service.get_document(document_id)
    await _verify_project_membership_or_404(doc.project_id, user_id, session)
    await _assert_org_visible(session, doc, user_id)

    from app.modules.documents.folder_permissions_service import (
        folder_access_for,
        kind_and_path_for_document,
        require_read,
    )

    kind, path = kind_and_path_for_document(doc.category)
    role = await folder_access_for(
        session,
        project_id=doc.project_id,
        user_id=uuid.UUID(str(user_id)),
        scope_kind=kind,
        scope_path=path,
    )
    require_read(role)
    return _doc_to_response(doc)


# ── Download ─────────────────────────────────────────────────────────────────


# The app runs with ``redirect_slashes=False`` (see app/main.py), so a bare
# ``/download`` (no trailing slash) does NOT auto-redirect to ``/download/``.
# The frontend downloader (features/documents/api.ts ``downloadDocumentBlob``)
# and the Geo "place drawing" picker both call the no-slash form, so the
# trailing-slash-only route 404'd at the router before the handler ever ran -
# which surfaced as "Could not place this drawing" on the map. Register BOTH
# path forms so either spelling resolves to this handler.
@router.get(
    "/{document_id}/download",
    dependencies=[Depends(RequirePermission("documents.read"))],
)
@router.get(
    "/{document_id}/download/",
    dependencies=[Depends(RequirePermission("documents.read"))],
    include_in_schema=False,
)
async def download_document(
    document_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    service: DocumentService = Depends(_get_service),
) -> FileResponse:
    """Download a document file.

    Security: uses ``Path.resolve().relative_to()`` for containment check so
    case-insensitive filesystems and symlinks cannot escape ``UPLOAD_BASE``.
    """
    doc = await service.get_document(document_id)
    await verify_project_access(doc.project_id, user_id, session)
    await _assert_org_visible(session, doc, user_id)
    await _require_folder_access(session, doc, user_id)
    upload_base = Path(UPLOAD_BASE).resolve()
    meta = getattr(doc, "metadata_", None) or {}
    is_demo = bool(meta.get("is_demo"))
    # A document is "placeholder-eligible" when its real blob may legitimately
    # be absent on this box: curated demo rows, and /files mirror documents
    # that point back at another module's upload (dwg-takeoff, takeoff) whose
    # blob can be pruned independently. For those we materialize a typed stub
    # on demand rather than 404, so every /files row downloads something valid.
    is_mirror = bool(meta.get("source_module"))
    # Seed/showcase rows (flagship, demo-asset and retail bundles) tag their
    # metadata source as "*_seed" and their blobs often never shipped in the
    # wheel. Treat them like demo rows so a missing blob materializes a valid
    # stub instead of a 404. That 404 was silently breaking every feature that
    # re-downloads a stored document - Geo "place drawing" on the map, build a
    # BIM model from a document, and PDF/DWG takeoff - on the demo projects.
    # Real user uploads never carry a "*_seed" source, so they still get the
    # truthful "file missing" 404.
    src = str(meta.get("source", "")).lower()
    is_seed = src.endswith("_seed") or "demo" in src
    placeholder_eligible = is_demo or is_mirror or is_seed

    # file_path stored in DB may be relative (demo seed records) or absolute
    # (real uploads). Normalize relatives against UPLOAD_BASE before resolving
    # so they don't escape the base via CWD.
    raw = Path(doc.file_path) if doc.file_path else None
    if raw is None:
        file_path = (upload_base / "demo" / f"{doc.id}{_placeholder_suffix(doc)}").resolve()
    else:
        file_path = (raw if raw.is_absolute() else upload_base / raw).resolve()

    # Security: path must resolve inside a directory the platform owns. The
    # blob may legitimately live under a sibling root (a /files mirror document
    # points at the dwg-takeoff or takeoff upload dir, not UPLOAD_BASE), so we
    # accept UPLOAD_BASE plus the platform-wide safe data roots. ``relative_to``
    # (not ``str.startswith``) defeats Windows case-fold and symlink escapes.
    contained = is_within_safe_root(file_path, extra_roots=[upload_base])
    # Inside a platform root is not enough: the data root also holds every other
    # project's files and platform state. The blob must belong to this document's
    # own project (or a shared, server-named store such as dwg_uploads).
    contained = contained and is_within_project_scope(
        file_path, doc.project_id, extra_roots=[upload_base, upload_base.parent]
    )

    if not contained:
        # The stored absolute path resolves outside every directory the
        # platform writes to (e.g. a demo seeded with another machine's paths,
        # or an upload dir moved between releases). The doc IS accessible to
        # this user (project_access already verified); only the stored path is
        # stale. For placeholder-eligible docs we re-anchor to a deterministic
        # safe location and materialize a stub there. For real uploads we
        # degrade to 404 ("file is missing"), the truthful error.
        if placeholder_eligible:
            file_path = (upload_base / "demo" / f"{doc.id}{_placeholder_suffix(doc)}").resolve()
            logger.info(
                "Re-anchored demo/mirror doc %s to %s (stored path outside safe roots)",
                doc.id,
                file_path,
            )
        else:
            logger.warning(
                "Document %s file_path %s resolves outside its project's storage",
                doc.id,
                doc.file_path,
            )
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="File not found on disk",
            )

    if file_path.is_symlink():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Symlinks not permitted",
        )

    if not file_path.exists() or not file_path.is_file():
        # Demo/mirror records may reference a blob that was never shipped in
        # the wheel or has been pruned. Materialize a minimal, type-correct
        # placeholder on first download so /files deeplinks land on a real
        # file (PDF for PDFs, a tiny valid DWG/IFC stub for CAD, a text note
        # otherwise) instead of a raw 404.
        if placeholder_eligible:
            try:
                _materialize_demo_placeholder(file_path, doc.name, meta.get("demo_id"))
            except Exception:  # pragma: no cover - degrade to 404 on unexpected failure
                logger.warning("Failed to materialize demo placeholder for %s", doc.id, exc_info=True)
        if not file_path.exists() or not file_path.is_file():
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="File not found on disk",
            )

    return FileResponse(
        path=str(file_path),
        filename=doc.name,
        media_type=_serve_media_type(doc.name, doc.mime_type),
    )


def _placeholder_suffix(doc: object) -> str:
    """Return the file extension to give a re-anchored placeholder for ``doc``.

    Prefer the document's own name extension (so a .dwg row stays .dwg, a .ifc
    row stays .ifc); fall back to .pdf for PDFs or anything without a usable
    extension. This keeps the materialized stub type-correct for the viewer
    the /files row links to.
    """
    name = getattr(doc, "name", "") or ""
    suffix = Path(name).suffix.lower()
    if suffix and len(suffix) <= 6:
        return suffix
    mime = (getattr(doc, "mime_type", "") or "").lower()
    if "pdf" in mime:
        return ".pdf"
    return ".pdf"


def _materialize_demo_placeholder(target: Path, name: str, demo_id: str | None) -> None:
    """Write a minimal, type-correct placeholder file to ``target``.

    Why: demo and showcase projects ship without bundled binaries, so seeded
    ``Document`` rows (and /files mirror rows pointing at another module's
    pruned upload) reference paths that may not exist on disk. Generating a
    placeholder of the right type on first download keeps ``/files`` deeplinks
    honest (PDF takeoff opens, the CAD/IFC viewer gets a real file) without
    bloating the wheel. Dispatch by extension lives in
    :mod:`app.core.demo_placeholders`.
    """
    note = f"Project: {demo_id}" if demo_id else None
    materialize_placeholder(target, name, note)


# ── Update ───────────────────────────────────────────────────────────────────


@router.patch("/{document_id}", response_model=DocumentResponse)
async def update_document(
    document_id: uuid.UUID,
    data: DocumentUpdate,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    _perm: None = Depends(RequirePermission("documents.update")),
    service: DocumentService = Depends(_get_service),
) -> DocumentResponse:
    """Update document metadata.

    The caller's app role (from the JWT payload) is passed through so the
    service can enforce the ISO 19650 CDE role gates on a state transition
    (Gate A / B / C). A non-state PATCH (rename, retag, …) is unaffected.
    """
    existing = await service.get_document(document_id)
    await verify_project_access(existing.project_id, user_id, session)
    await _assert_org_visible(session, existing, user_id)
    # Only a rename is checked: retagging or a state change must not trip over a legacy name.
    renamed = data.name is not None and data.name != existing.name
    naming = (
        await check_document_name(session, existing.project_id, data.name or "", folder_id=existing.folder_id)
        if renamed
        else None
    )
    doc = await service.update_document(
        document_id,
        data,
        user_id=str(user_id) if user_id else None,
        user_role=payload.get("role"),
    )
    if renamed:
        await record_document_name(session, doc.project_id, "document", doc.id, doc.name, naming)
    return _doc_to_response(doc)


# ── Revisions (Epic C - Document Versioning Unification) ────────────────


@router.post("/{document_id}/revisions/", response_model=DocumentResponse, status_code=201)
async def upload_document_revision(
    document_id: uuid.UUID,
    session: SessionDep,
    file: UploadFile = File(...),
    notes: str | None = Form(default=None),
    revision_code: str | None = Form(default=None, max_length=20),
    user_id: CurrentUserId = "",  # type: ignore[assignment]
    _perm: None = Depends(RequirePermission("documents.update")),
    service: DocumentService = Depends(_get_service),
) -> DocumentResponse:
    """Upload a new revision against an existing document.

    Epic C unification:
        * The chain key stays anchored to the existing document's name
          so version_number monotonically increments.
        * Stored bytes are written to disk; the Document row's
          ``file_path`` / ``file_size`` / ``mime_type`` are bumped to
          point at the new revision.
        * A new ``FileVersion`` row is inserted with ``is_current=True``
          and the prior current is superseded inside one transaction.

    Returns the (now updated) Document. The chain is queryable at
    ``GET /api/v1/file-versions/?file_id={id}&kind=document``.
    """
    existing = await service.get_document(document_id)
    await verify_project_access(existing.project_id, user_id, session)
    await _assert_org_visible(session, existing, user_id)

    # Folder-level write gate. Uploading a revision replaces the served
    # file bytes, so it must require the same write capability as
    # ``upload_document`` / ``delete_document`` - a project member who
    # holds only a ``viewer`` grant on a restricted folder (even with the
    # project-wide ``documents.update`` permission) must NOT be able to
    # overwrite protected content. 404 (not 403) keeps enumeration
    # symmetric with the rest of the documents IDOR contract.
    from app.modules.documents.folder_permissions_service import (
        can_write,
        folder_access_for,
        kind_and_path_for_document,
        require_read,
    )

    kind, path = kind_and_path_for_document(existing.category)
    role = await folder_access_for(
        session,
        project_id=existing.project_id,
        user_id=uuid.UUID(str(user_id)),
        scope_kind=kind,
        scope_path=path,
    )
    require_read(role)
    # Project owner bypasses write checks (folder_access_for returns
    # "owner" for them); a viewer grant is rejected.
    if role != "owner" and not can_write(role):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Not found",
        )

    allowed, _ = upload_limiter.is_allowed(str(user_id))
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many uploads. Please wait a moment and try again.",
            headers={"Retry-After": "60"},
        )

    # A revision keeps the document's name, so that stored name is what the mask checks.
    stored_name = getattr(existing, "name", None) or file.filename or ""
    naming = await check_document_name(
        session, existing.project_id, stored_name, folder_id=getattr(existing, "folder_id", None)
    )
    try:
        doc = await service.upload_document_revision(document_id, file, str(user_id) if user_id else "", notes=notes)
        await record_document_name(session, doc.project_id, "document", doc.id, stored_name, naming)
        if revision_code is not None:
            doc.revision_code = revision_code
            session.add(doc)
            await session.flush()
        return _doc_to_response(doc)
    except HTTPException:
        raise
    except Exception:
        logger.exception("Failed to upload document revision")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to upload document revision",
        )


# ── Delete ───────────────────────────────────────────────────────────────────


@router.get("/{document_id}/references", response_model=DocumentReferencesResponse)
async def get_document_references(
    document_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    service: DocumentService = Depends(_get_service),
) -> DocumentReferencesResponse:
    """Report what still points at a document, so a delete can be informed.

    Read-only and advisory. ``DELETE /{document_id}`` does not consult it and
    is not blocked by it: the links counted here are severable on purpose
    (``CloseoutBinding`` says so in as many words), so the call belongs to
    the person confirming rather than to the server.

    Guarded exactly like ``GET /{document_id}`` - project membership plus
    folder read - because it says no more about the document than reading it
    already does.
    """
    doc = await service.get_document(document_id)
    await _verify_project_membership_or_404(doc.project_id, user_id, session)
    await _assert_org_visible(session, doc, user_id)

    from app.modules.documents.folder_permissions_service import (
        folder_access_for,
        kind_and_path_for_document,
        require_read,
    )

    kind, path = kind_and_path_for_document(doc.category)
    role = await folder_access_for(
        session,
        project_id=doc.project_id,
        user_id=uuid.UUID(str(user_id)),
        scope_kind=kind,
        scope_path=path,
    )
    require_read(role)

    return await service.get_references(document_id)


async def _readable_document(
    document_id: uuid.UUID,
    user_id: str,
    session: SessionDep,
    service: DocumentService,
    *,
    write: bool = False,
) -> Any:
    """Load a document the caller may read: project membership plus folder read.

    ``write=True`` additionally needs a folder role that may write, so a viewer
    grant cannot change a document's revision state. A refusal is a 404, like
    every other denial here.
    """
    doc = await service.get_document(document_id)
    await _verify_project_membership_or_404(doc.project_id, user_id, session)
    await _assert_org_visible(session, doc, user_id)
    from app.modules.documents.folder_permissions_service import (
        can_write,
        folder_access_for,
        kind_and_path_for_document,
        require_read,
    )

    kind, path = kind_and_path_for_document(doc.category)
    role = await folder_access_for(
        session,
        project_id=doc.project_id,
        user_id=uuid.UUID(str(user_id)),
        scope_kind=kind,
        scope_path=path,
    )
    require_read(role)
    if write and role != "owner" and not can_write(role):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")
    return doc


@router.get("/{document_id}/revision-chain/", response_model=RevisionChainResponse)
async def get_revision_chain(
    document_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    service: DocumentService = Depends(_get_service),
) -> RevisionChainResponse:
    """List every revision of the document's chain; exactly one is current."""
    from app.modules.documents import revisions

    doc = await _readable_document(document_id, user_id, session, service)
    members = await revisions.chain_members(session, doc)
    current = [m for m in members if not revisions.is_superseded(m)]
    return RevisionChainResponse(
        items=[
            RevisionChainItem(
                id=m.id,
                name=m.name,
                revision_code=m.revision_code,
                drawing_number=m.drawing_number,
                cde_state=m.cde_state,
                is_current_revision=not revisions.is_superseded(m),
                created_at=m.created_at,
            )
            for m in members
        ],
        current_document_id=current[-1].id if current else None,
    )


@router.post("/{document_id}/make-current/", response_model=DocumentResponse)
async def make_current_revision(
    document_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    _perm: None = Depends(RequirePermission("documents.update")),
    service: DocumentService = Depends(_get_service),
) -> DocumentResponse:
    """Make this revision the current one; every other revision of the chain is superseded."""
    doc = await _readable_document(document_id, user_id, session, service, write=True)
    doc = await service.make_current_revision(doc, str(user_id))
    return _doc_to_response(doc)


@router.get("/{document_id}/linked-records/", response_model=LinkedRecordsResponse)
async def get_linked_records(
    document_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    service: DocumentService = Depends(_get_service),
) -> LinkedRecordsResponse:
    """RFIs, NCRs and change orders that point at this document."""
    from app.modules.documents import revisions

    doc = await _readable_document(document_id, user_id, session, service)
    return LinkedRecordsResponse(**await revisions.linked_records(session, doc))


@router.delete("/{document_id}", status_code=204)
async def delete_document(
    document_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    _perm: None = Depends(RequirePermission("documents.delete")),
    service: DocumentService = Depends(_get_service),
) -> None:
    """Delete a document, honoring folder permissions.

    Non-owner members are 404'd when:
        * the folder is restricted and they have no grant, OR
        * they only have a ``viewer`` grant (no write capability).

    Editors can only delete their OWN uploads - a defence in depth so
    a single member can't accidentally nuke another member's work
    just because they share an "editor" grant.
    """
    existing = await service.get_document(document_id)
    await _verify_project_membership_or_404(existing.project_id, user_id, session)
    await _assert_org_visible(session, existing, user_id)

    from app.modules.documents.folder_permissions_service import (
        can_write,
        folder_access_for,
        kind_and_path_for_document,
        require_read,
    )

    kind, path = kind_and_path_for_document(existing.category)
    role = await folder_access_for(
        session,
        project_id=existing.project_id,
        user_id=uuid.UUID(str(user_id)),
        scope_kind=kind,
        scope_path=path,
    )
    require_read(role)

    # Owner of the project bypasses write checks (folder_access_for
    # returns "owner" for them).
    if role != "owner" and not can_write(role):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Not found",
        )

    # Editors can only delete their own uploads. Folder "owner" role
    # and project owner role bypass this rule.
    if role == "editor":
        uploaded_by = str(getattr(existing, "uploaded_by", "") or "")
        if uploaded_by and uploaded_by != str(user_id):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Not found",
            )

    await service.delete_document(document_id, user_id=str(user_id) if user_id else None)


# ── Activity log ─────────────────────────────────────────────────────────────


@router.get(
    "/{document_id}/activity/",
    response_model=DocumentActivityListResponse,
)
async def list_document_activity(
    document_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    limit: int = Query(default=20, ge=1, le=100),
    service: DocumentService = Depends(_get_service),
) -> DocumentActivityListResponse:
    """Return the newest-first audit timeline for a document.

    Used by the file-preview pane to render "X uploaded this on T;
    renamed by Y on T+1; …". Returns 404 when the document is missing
    or the caller has no access to its project (mirrors the cross-module
    secret-by-id convention from :func:`verify_project_access`).

    ``total`` is every event on the document, so a drawer showing the newest
    20 of 200 can say which of the two it is.
    """
    from app.modules.documents.activity_service import list_activity

    existing = await service.get_document(document_id)
    await verify_project_access(existing.project_id, user_id, session)
    await _assert_org_visible(session, existing, user_id)
    await _require_folder_access(session, existing, user_id)
    rows, total = await list_activity(session, document_id, limit=limit)
    return DocumentActivityListResponse(
        items=[DocumentActivityResponse.model_validate(r) for r in rows],
        total=total,
        offset=0,
        limit=limit,
    )


# ── Share-link management (owner-only) ──────────────────────────────────


@router.post(
    "/{document_id}/share-links/",
    response_model=ShareLinkResponse,
    status_code=201,
)
async def create_document_share_link(
    document_id: uuid.UUID,
    body: ShareLinkCreate,
    user_id: CurrentUserId,
    session: SessionDep,
    _perm: None = Depends(RequirePermission("documents.update")),
    service: DocumentService = Depends(_get_service),
) -> ShareLinkResponse:
    """Mint a password-protected share link for a document.

    Owner-only: enforced via :func:`verify_project_access` against the
    document's parent project. Returns the new token + public URL.
    """
    from app.modules.documents.share_service import (
        _build_public_url,
        create_share_link,
    )

    existing = await service.get_document(document_id)
    await verify_project_access(existing.project_id, user_id, session)
    await _assert_org_visible(session, existing, user_id)
    await _require_folder_access(session, existing, user_id, write=True)

    try:
        created_by_uuid = uuid.UUID(str(user_id))
    except (ValueError, TypeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid user id in token",
        ) from exc

    link = await create_share_link(
        session,
        document_id=document_id,
        created_by=created_by_uuid,
        password=body.password,
        expires_in_days=body.expires_in_days,
        permission=body.permission,
        label=body.label,
    )
    return _link_to_response(link, _build_public_url(link.token))


@router.get(
    "/{document_id}/share-links/",
    response_model=list[ShareLinkListItem],
)
async def list_document_share_links(
    document_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    _perm: None = Depends(RequirePermission("documents.read")),
    service: DocumentService = Depends(_get_service),
) -> list[ShareLinkListItem]:
    """List active (non-revoked) share links for a document.

    Owner-only. Returned newest-first. Revoked links are filtered server-
    side so the UI list stays focused on the actionable surface.
    """
    from app.modules.documents.share_service import (
        list_share_links_for_document,
    )

    existing = await service.get_document(document_id)
    await verify_project_access(existing.project_id, user_id, session)
    await _assert_org_visible(session, existing, user_id)
    await _require_folder_access(session, existing, user_id)
    links = await list_share_links_for_document(session, document_id)
    return [_link_list_item(link) for link in links]


@router.delete(
    "/{document_id}/share-links/{link_id}/",
    status_code=204,
)
async def revoke_document_share_link(
    document_id: uuid.UUID,
    link_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    _perm: None = Depends(RequirePermission("documents.update")),
    service: DocumentService = Depends(_get_service),
) -> None:
    """Soft-revoke a share link by id.

    Owner-only. After revocation the token returns 404 (same as unknown
    / expired) so attackers cannot distinguish the three states.
    """
    from app.modules.documents.file_links import KIND
    from app.modules.documents.share_service import revoke_share_link
    from app.modules.file_links.service import revoke as revoke_signed_links

    existing = await service.get_document(document_id)
    await verify_project_access(existing.project_id, user_id, session)
    await _assert_org_visible(session, existing, user_id)
    await _require_folder_access(session, existing, user_id, write=True)
    await revoke_share_link(session, link_id=link_id, document_id=document_id)
    # Signed links already handed out through this share link die with it.
    await revoke_signed_links(session, (KIND, document_id), actor_id=user_id)


@router.post(
    "/{document_id}/signed-link/",
    response_model=SignedLinkResponse,
    dependencies=[Depends(RequirePermission("documents.read"))],
)
async def create_document_signed_link(
    document_id: uuid.UUID,
    body: SignedLinkCreate,
    user_id: CurrentUserId,
    session: SessionDep,
    service: DocumentService = Depends(_get_service),
) -> SignedLinkResponse:
    """Mint an expiring signed download link for a document the caller can read."""
    from app.modules.documents.file_links import KIND
    from app.modules.file_links.service import signed_url

    doc = await service.get_document(document_id)
    await verify_project_access(doc.project_id, user_id, session)
    await _assert_org_visible(session, doc, user_id)
    await _require_folder_access(session, doc, user_id)
    try:
        signed = await signed_url(
            session,
            (KIND, doc.id),
            expires_in=body.expires_in,
            disposition=body.disposition,
            audience="internal",
            one_time=body.one_time,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    return SignedLinkResponse(url=signed.url, expires_at=signed.expires_at, one_time=signed.one_time)


# ── Vector / semantic memory endpoints ───────────────────────────────────
#
# ``/vector/status/`` and ``/vector/reindex/`` are wired via the shared
# factory in ``app.core.vector_routes`` (see bottom of file for the
# ``include_router`` call).  The ``/{id}/similar/`` endpoint remains
# module-specific and is defined below.


@router.get(
    "/{document_id}/similar/",
    dependencies=[Depends(RequirePermission("documents.read"))],
)
async def documents_similar(
    document_id: uuid.UUID,
    session: SessionDep,
    _user_id: CurrentUserId,
    limit: int = Query(default=10, ge=1, le=100),
    cross_project: bool = Query(default=False),
) -> dict:
    """Return documents semantically similar to the given one.

    By default the search is **scoped to the same project**.  Pass
    ``cross_project=true`` to expand the search across all projects the
    caller has access to (useful for finding how similar drawings/specs
    were handled on past projects).

    Returns a list of :class:`VectorHit` dicts plus the original row id
    so the frontend can highlight the source.
    """
    from sqlalchemy import select

    from app.core.vector_index import find_similar
    from app.dependencies import allowed_project_ids_for_similar
    from app.modules.documents.models import Document
    from app.modules.documents.vector_adapter import document_vector_adapter

    stmt = select(Document).where(Document.id == document_id)
    row = (await session.execute(stmt)).scalar_one_or_none()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=translate("errors.document_not_found", locale=get_locale())
        )

    # Cross-tenant IDOR gate - mirror ``get_document`` so a caller with no
    # access to the document's project gets a 404 (not a 200 leaking a
    # populated vector index). Was previously missing here while every
    # sibling /{id}/* endpoint enforces it.
    if row.project_id is not None:
        await _verify_project_membership_or_404(row.project_id, _user_id, session)
    await _assert_org_visible(session, row, _user_id)

    project_id = str(row.project_id) if row.project_id is not None else None
    # Restrict cross-project hits to projects the caller may access so the
    # opt-in cross_project search can never leak documents from inaccessible
    # projects (None == admin/unrestricted, mirroring verify_project_access).
    allowed = await allowed_project_ids_for_similar(session, str(_user_id), project_id, cross_project)
    hits = await find_similar(
        document_vector_adapter,
        row,
        project_id=project_id,
        cross_project=cross_project,
        limit=limit,
        allowed_project_ids=allowed,
    )
    from app.modules.cde.organisations import hidden_document_ids

    by_project: dict[uuid.UUID, list[str]] = {}
    for h in hits:
        try:
            by_project.setdefault(uuid.UUID(str(h.project_id or project_id)), []).append(str(h.id))
        except ValueError:
            continue
    visible: set[str] = set()
    for pid, ids in by_project.items():
        hidden = await hidden_document_ids(session, pid, _user_id, ids)
        visible |= {i for i in ids if i not in hidden}
    hits = [h for h in hits if str(h.id) in visible]
    return {
        "source_id": str(document_id),
        "limit": limit,
        "cross_project": cross_project,
        "hits": [h.to_dict() for h in hits],
    }


# ── Mount vector status + reindex via the shared factory ────────────────
from app.core.vector_index import COLLECTION_DOCUMENTS  # noqa: E402
from app.core.vector_routes import create_vector_routes  # noqa: E402
from app.modules.documents.models import Document as _DocumentModel  # noqa: E402
from app.modules.documents.vector_adapter import (  # noqa: E402
    document_vector_adapter as _document_vector_adapter,
)

router.include_router(
    create_vector_routes(
        collection=COLLECTION_DOCUMENTS,
        adapter=_document_vector_adapter,
        model=_DocumentModel,
        read_permission="documents.read",
        write_permission="documents.update",
        project_id_attr="project_id",
    )
)
