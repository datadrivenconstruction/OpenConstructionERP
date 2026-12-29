# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠Punch List API routes.

Endpoints:
    POST   /items                        - Create punch item
    GET    /items?project_id=X           - List with filters
    GET    /items/{id}                   - Get single
    PATCH  /items/{id}                   - Update
    DELETE /items/{id}                   - Delete
    POST   /items/{id}/transition        - Status transition with validation
    GET    /summary?project_id=X         - Aggregated stats
    POST   /items/{id}/photos            - Upload photo
    DELETE /items/{id}/photos/{index}    - Remove photo
"""

import logging
import re
import uuid
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Query, UploadFile, status
from fastapi.responses import Response

from app.core.file_signature import (
    ALLOWED_PHOTO_TYPES,
    SIGNATURE_BYTES_REQUIRED,
    FileSignatureMismatch,
    mime_for_signature,
)
from app.core.file_signature import (
    require as require_signature,
)
from app.core.offline_merge import (
    MergeAuditListResponse,
    MergeSpec,
    OfflineMergeRequest,
    OfflineMergeResponse,
    apply_merge,
    find_by_client_op_id,
    merge_audit_page,
    stamp_client_op_id,
)
from app.core.optimistic_lock import bump, check_version, lock_current_row, resolve_expected_version
from app.core.photo_evidence import (
    build_evidence_record,
    parse_device_capture,
    prepare_stored_photo,
    read_photo_upload,
)
from app.core.storage import module_uploads_dir
from app.dependencies import CurrentUserId, CurrentUserPayload, RequirePermission, SessionDep, verify_project_access
from app.modules.punchlist.models import PunchItem
from app.modules.punchlist.schemas import (
    PinToSheetRequest,
    PunchBulkCloseRequest,
    PunchBulkCloseResponse,
    PunchItemCreate,
    PunchItemListResponse,
    PunchItemResponse,
    PunchItemUpdate,
    PunchListSummary,
    PunchStatusTransition,
)
from app.modules.punchlist.service import PHOTO_EVIDENCE_KEY, PunchListService

router = APIRouter(tags=["punchlist"])
logger = logging.getLogger(__name__)

# Directory for storing uploaded punch list photos. Anchored on the platform
# data dir so the photos land in the same place whatever directory the process
# was started in - a bare relative literal put them beside the working
# directory, which on a per-machine Windows install is an unwritable folder
# under Program Files.
PHOTOS_DIR = module_uploads_dir("punchlist", "photos")

#: Upper bound for an uploaded BCF archive (photos travel inside as snapshots).
_MAX_BCF_IMPORT_BYTES = 200 * 1024 * 1024


def _get_service(session: SessionDep) -> PunchListService:
    return PunchListService(session)


_PUNCH_MERGE = MergeSpec(
    entity_type="punchlist_item",
    module="punchlist",
    fields={
        "title": "str255",
        "description": "text",
        "resolution_notes": "text",
        "category": "str100",
        "trade": "str100",
        "photos": "list",
    },
    long_text_fields=frozenset({"description", "resolution_notes"}),
    list_fields=frozenset({"photos"}),
)


_UPLOADED_PHOTO = re.compile(r"punchlist/photos/[A-Za-z0-9][A-Za-z0-9._-]*")


def _check_merged_photos(photos: object, current: list) -> None:
    """A merge may keep, drop or reorder uploaded photos, never name another file."""
    if not isinstance(photos, list):
        return  # absent, or refused by the merge itself
    if all(p in current or (isinstance(p, str) and _UPLOADED_PHOTO.fullmatch(p)) for p in photos):
        return
    raise HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        detail={
            "code": "invalid_merge_field",
            "message": "The value for 'photos' is not valid.",
            "field": "photos",
        },
    )


def _photo_evidence(item: object) -> list[dict | None]:
    """Evidence records aligned with ``photos`` (``None`` for a photo without one)."""
    meta = getattr(item, "metadata_", None) or {}
    records = meta.get(PHOTO_EVIDENCE_KEY) if isinstance(meta, dict) else None
    if not isinstance(records, dict):
        records = {}
    return [
        records.get(path) if isinstance(records.get(path), dict) else None
        for path in (getattr(item, "photos", None) or [])
    ]


def _item_to_response(item: object, names: Mapping[str, str] | None = None) -> PunchItemResponse:
    """Build a PunchItemResponse from a PunchItem ORM object.

    Args:
        item: The ORM row.
        names: Contact ids resolved to names, as ``resolve_party_names``
            returns them. Anything absent leaves the ``*_name`` field null,
            which is what the screen reads as "print the raw value".
    """
    resolved = names or {}
    return PunchItemResponse(
        id=item.id,  # type: ignore[attr-defined]
        project_id=item.project_id,  # type: ignore[attr-defined]
        contract_id=getattr(item, "contract_id", None),
        title=item.title,  # type: ignore[attr-defined]
        description=item.description,  # type: ignore[attr-defined]
        document_id=item.document_id,  # type: ignore[attr-defined]
        file_version_id=getattr(item, "file_version_id", None),
        page=item.page,  # type: ignore[attr-defined]
        location_x=item.location_x,  # type: ignore[attr-defined]
        location_y=item.location_y,  # type: ignore[attr-defined]
        location_id=getattr(item, "location_id", None),
        location_anchor=getattr(item, "location_anchor", None),
        priority=item.priority,  # type: ignore[attr-defined]
        status=item.status,  # type: ignore[attr-defined]
        assigned_to=item.assigned_to,  # type: ignore[attr-defined]
        assigned_to_name=resolved.get(item.assigned_to or ""),  # type: ignore[attr-defined]
        due_date=item.due_date,  # type: ignore[attr-defined]
        category=item.category,  # type: ignore[attr-defined]
        trade=item.trade,  # type: ignore[attr-defined]
        area=getattr(item, "area", None),
        asset_kind=getattr(item, "asset_kind", None),
        asset_ref=getattr(item, "asset_ref", None),
        asset_label=getattr(item, "asset_label", None),
        photos=item.photos or [],  # type: ignore[attr-defined]
        photo_evidence=_photo_evidence(item),
        geo_lat=getattr(item, "geo_lat", None),
        geo_lon=getattr(item, "geo_lon", None),
        rework_cost=getattr(item, "rework_cost", None),
        rework_cost_currency=getattr(item, "rework_cost_currency", None) or "USD",
        resolution_notes=item.resolution_notes,  # type: ignore[attr-defined]
        resolved_at=item.resolved_at,  # type: ignore[attr-defined]
        verified_at=item.verified_at,  # type: ignore[attr-defined]
        verified_by=item.verified_by,  # type: ignore[attr-defined]
        verified_by_name=resolved.get(item.verified_by or ""),  # type: ignore[attr-defined]
        created_by=item.created_by,  # type: ignore[attr-defined]
        metadata=getattr(item, "metadata_", {}),  # type: ignore[attr-defined]
        reopen_history=getattr(item, "reopen_history", None) or [],  # type: ignore[attr-defined]
        version=getattr(item, "version", None) or 1,
        created_at=item.created_at,  # type: ignore[attr-defined]
        updated_at=item.updated_at,  # type: ignore[attr-defined]
    )


async def _item_response(service: PunchListService, item: object) -> PunchItemResponse:
    """One item, with its assignee resolved."""
    names = await service.resolve_party_names([getattr(item, "assigned_to", None), getattr(item, "verified_by", None)])
    return _item_to_response(item, names)


async def _item_responses(service: PunchListService, items: Sequence[object]) -> list[PunchItemResponse]:
    """A page of items, with every assignee on it resolved in one query."""
    names = await service.resolve_party_names(
        [value for item in items for value in (getattr(item, "assigned_to", None), getattr(item, "verified_by", None))]
    )
    return [_item_to_response(item, names) for item in items]


# ── Summary ──────────────────────────────────────────────────────────────────


@router.get("/summary/", response_model=PunchListSummary)
async def get_summary(
    session: SessionDep,
    project_id: uuid.UUID = Query(...),
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    _perm: None = Depends(RequirePermission("punchlist.read")),
    service: PunchListService = Depends(_get_service),
) -> PunchListSummary:
    """Aggregated punch list stats for a project."""
    await verify_project_access(project_id, user_id, session)
    data = await service.get_summary(project_id)
    return PunchListSummary(**data)


# ── Create ───────────────────────────────────────────────────────────────────


@router.post("/items/", response_model=PunchItemResponse, status_code=201)
async def create_item(
    data: PunchItemCreate,
    user_id: CurrentUserId,
    session: SessionDep,
    response: Response,
    _perm: None = Depends(RequirePermission("punchlist.create")),
    service: PunchListService = Depends(_get_service),
) -> PunchItemResponse:
    """Create a new punch list item."""
    await verify_project_access(data.project_id, user_id, session)
    try:
        earlier = await find_by_client_op_id(
            session, PunchItem, data.client_op_id, PunchItem.project_id == data.project_id
        )
        if earlier is not None:
            response.status_code = status.HTTP_200_OK
            return await _item_response(service, earlier)
        item = await service.create_item(data, user_id=user_id)
        await stamp_client_op_id(session, item, data.client_op_id)
        return await _item_response(service, item)
    except HTTPException:
        raise
    except Exception:
        logger.exception("Unable to create punch item")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to create punch item - operation aborted",
        )


# ── List ─────────────────────────────────────────────────────────────────────


@router.get("/items/", response_model=PunchItemListResponse)
async def list_items(
    session: SessionDep,
    project_id: uuid.UUID = Query(...),
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
    status_filter: str | None = Query(default=None, alias="status"),
    priority: str | None = Query(default=None),
    assigned_to: str | None = Query(default=None),
    category: str | None = Query(default=None),
    trade: str | None = Query(default=None),
    area: str | None = Query(default=None, max_length=255),
    asset_ref: str | None = Query(default=None, max_length=100),
    location_id: uuid.UUID | None = Query(default=None),
    _perm: None = Depends(RequirePermission("punchlist.read")),
    service: PunchListService = Depends(_get_service),
) -> PunchItemListResponse:
    """List punch items for a project with optional filters.

    Returns the ``{items, total, offset, limit}`` envelope. ``total`` counts
    every row matching the filters, not the ones on this page, so a caller
    can tell that it is holding a slice. The repository has always computed
    it; this handler used to discard it, which left the register with no way
    to know it was cut off at the default limit.
    """
    await verify_project_access(project_id, user_id, session)
    items, total = await service.list_items(
        project_id,
        offset=offset,
        limit=limit,
        status_filter=status_filter,
        priority_filter=priority,
        assigned_to=assigned_to,
        category_filter=category,
        trade_filter=trade,
        area=area,
        asset_ref=asset_ref,
        location_id=location_id,
    )
    return PunchItemListResponse(
        items=await _item_responses(service, items),
        total=total,
        offset=offset,
        limit=limit,
    )


# ── Root aliases ─────────────────────────────────────────────────────────────
#
# Sibling modules (changeorders, tasks, meetings, fieldreports, …) expose the
# canonical collection at ``/`` - punchlist historically only exposed it at
# ``/items/`` which trips both REST clients and the QA crawler. We keep the
# old paths working and add ``GET /`` + ``POST /`` aliases so the module
# follows the same shape as everything else.


@router.get("/", response_model=PunchItemListResponse)
async def list_items_root_alias(
    session: SessionDep,
    project_id: uuid.UUID = Query(...),
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
    status_filter: str | None = Query(default=None, alias="status"),
    priority: str | None = Query(default=None),
    assigned_to: str | None = Query(default=None),
    category: str | None = Query(default=None),
    trade: str | None = Query(default=None),
    area: str | None = Query(default=None, max_length=255),
    asset_ref: str | None = Query(default=None, max_length=100),
    location_id: uuid.UUID | None = Query(default=None),
    _perm: None = Depends(RequirePermission("punchlist.read")),
    service: PunchListService = Depends(_get_service),
) -> PunchItemListResponse:
    """Alias for ``GET /items/`` - see that handler for full semantics."""
    return await list_items(
        session=session,
        project_id=project_id,
        user_id=user_id,
        offset=offset,
        limit=limit,
        status_filter=status_filter,
        priority=priority,
        assigned_to=assigned_to,
        category=category,
        trade=trade,
        area=area,
        asset_ref=asset_ref,
        location_id=location_id,
        service=service,
    )


@router.post("/", response_model=PunchItemResponse, status_code=201)
async def create_item_root_alias(
    data: PunchItemCreate,
    user_id: CurrentUserId,
    session: SessionDep,
    response: Response,
    _perm: None = Depends(RequirePermission("punchlist.create")),
    service: PunchListService = Depends(_get_service),
) -> PunchItemResponse:
    """Alias for ``POST /items/`` - see that handler for full semantics."""
    await verify_project_access(data.project_id, user_id, session)
    try:
        earlier = await find_by_client_op_id(
            session, PunchItem, data.client_op_id, PunchItem.project_id == data.project_id
        )
        if earlier is not None:
            response.status_code = status.HTTP_200_OK
            return await _item_response(service, earlier)
        item = await service.create_item(data, user_id=user_id)
        await stamp_client_op_id(session, item, data.client_op_id)
        return await _item_response(service, item)
    except HTTPException:
        raise
    except Exception:
        logger.exception("Unable to create punch item")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to create punch item - operation aborted",
        )


# ── Get ──────────────────────────────────────────────────────────────────────


@router.get("/items/{item_id}", response_model=PunchItemResponse)
async def get_item(
    item_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    _perm: None = Depends(RequirePermission("punchlist.read")),
    service: PunchListService = Depends(_get_service),
) -> PunchItemResponse:
    """Get a single punch item."""
    item = await service.get_item(item_id)
    await verify_project_access(item.project_id, str(user_id), session)
    return await _item_response(service, item)


# ── Update ───────────────────────────────────────────────────────────────────


@router.patch("/items/{item_id}", response_model=PunchItemResponse)
async def update_item(
    item_id: uuid.UUID,
    data: PunchItemUpdate,
    session: SessionDep,
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    if_match: Annotated[str | None, Header()] = None,
    _perm: None = Depends(RequirePermission("punchlist.update")),
    service: PunchListService = Depends(_get_service),
) -> PunchItemResponse:
    """Update a punch item. A stale ``If-Match`` (or body ``version``) answers 409 with the current row."""
    existing = await service.get_item(item_id)
    await verify_project_access(existing.project_id, str(user_id), session)
    await lock_current_row(session, existing)
    check_version(
        existing.version,
        resolve_expected_version(if_match, data.version),
        (await _item_response(service, existing)).model_dump(mode="json"),
    )
    item = await service.update_item(item_id, data)
    bump(item)
    await session.flush()
    return await _item_response(service, item)


@router.post("/items/{item_id}/merge/", response_model=OfflineMergeResponse)
async def merge_item(
    item_id: uuid.UUID,
    data: OfflineMergeRequest,
    session: SessionDep,
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    _perm: None = Depends(RequirePermission("punchlist.update")),
    service: PunchListService = Depends(_get_service),
) -> OfflineMergeResponse:
    """Apply a conflict resolution made on a device against the current version."""
    item = await service.get_item(item_id)
    await verify_project_access(item.project_id, str(user_id), session)
    await lock_current_row(session, item)
    _check_merged_photos(data.fields.get("photos"), item.photos or [])
    version, merged = await apply_merge(
        session,
        item,
        _PUNCH_MERGE,
        data,
        actor_id=str(user_id) if user_id else None,
        project_id=item.project_id,
        current_payload=(await _item_response(service, item)).model_dump(mode="json"),
    )
    return OfflineMergeResponse(
        version=version,
        merged=merged,
        item=(await _item_response(service, item)).model_dump(mode="json"),
    )


@router.get("/items/{item_id}/merge-audit/", response_model=MergeAuditListResponse)
async def item_merge_audit(
    item_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    _perm: None = Depends(RequirePermission("punchlist.read")),
    service: PunchListService = Depends(_get_service),
    offset: int = Query(0, ge=0),
    limit: int = Query(1000, ge=1, le=1000),
) -> MergeAuditListResponse:
    """What offline merges changed on this punch item, field by field."""
    item = await service.get_item(item_id)
    await verify_project_access(item.project_id, str(user_id), session)
    return await merge_audit_page(session, _PUNCH_MERGE.entity_type, item_id, offset=offset, limit=limit)


# ── Delete ───────────────────────────────────────────────────────────────────


@router.delete("/items/{item_id}", status_code=204)
async def delete_item(
    item_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    _perm: None = Depends(RequirePermission("punchlist.delete")),
    service: PunchListService = Depends(_get_service),
) -> None:
    """Delete a punch item."""
    existing = await service.get_item(item_id)
    await verify_project_access(existing.project_id, str(user_id), session)
    await service.delete_item(item_id)


# ── Status transition ────────────────────────────────────────────────────────


@router.post("/items/{item_id}/transition/", response_model=PunchItemResponse)
async def transition_status(
    item_id: uuid.UUID,
    data: PunchStatusTransition,
    user_id: CurrentUserId,
    session: SessionDep,
    payload: CurrentUserPayload,
    _perm: None = Depends(RequirePermission("punchlist.update")),
    service: PunchListService = Depends(_get_service),
) -> PunchItemResponse:
    """Transition a punch item status with validation.

    Special rules:
    - resolved -> verified requires punchlist.verify permission and a different user
    - verified -> closed requires punchlist.verify permission
    """
    existing = await service.get_item(item_id)
    await verify_project_access(existing.project_id, str(user_id), session)
    # For verify and close transitions, require the punchlist.verify permission
    # in addition to punchlist.update which is already checked by the decorator.
    if data.new_status in ("verified", "closed"):
        await RequirePermission("punchlist.verify")(payload)

    item = await service.transition_status(item_id, data, user_id)
    bump(item)
    await session.flush()
    return await _item_response(service, item)


# ── Pin to sheet ─────────────────────────────────────────────────────────────


@router.post("/items/{item_id}/pin-to-sheet/", response_model=PunchItemResponse)
async def pin_to_sheet(
    item_id: uuid.UUID,
    data: PinToSheetRequest,
    session: SessionDep,
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    _perm: None = Depends(RequirePermission("punchlist.update")),
    service: PunchListService = Depends(_get_service),
) -> PunchItemResponse:
    """Pin a punch item to a specific location on a document sheet.

    Updates the punch item's document_id, page, location_x, and location_y
    fields so the item is visually anchored on a drawing sheet.
    """
    existing = await service.get_item(item_id)
    await verify_project_access(existing.project_id, str(user_id), session)
    if data.sheet_id is None and data.document_id is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Either sheet_id or document_id must be provided",
        )

    item = await service.pin_to_sheet(
        item_id,
        sheet_id=data.sheet_id,
        document_id=data.document_id,
        page=data.page,
        location_x=data.location_x,
        location_y=data.location_y,
    )
    return await _item_response(service, item)


# ── Photos ───────────────────────────────────────────────────────────────────


@router.post("/items/{item_id}/photos/", response_model=PunchItemResponse)
async def upload_photo(
    item_id: uuid.UUID,
    session: SessionDep,
    file: UploadFile = File(...),
    capture_lat: float | None = Form(default=None),
    capture_lon: float | None = Form(default=None),
    capture_accuracy_m: float | None = Form(default=None),
    capture_altitude_m: float | None = Form(default=None),
    captured_at: str | None = Form(default=None),
    capture_heading_deg: float | None = Form(default=None),
    capture_pitch_deg: float | None = Form(default=None),
    capture_roll_deg: float | None = Form(default=None),
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    _perm: None = Depends(RequirePermission("punchlist.update")),
    service: PunchListService = Depends(_get_service),
) -> PunchItemResponse:
    """Upload a photo for a punch item, with its capture evidence.

    Content-type headers are attacker-controlled, so we validate the raw
    magic bytes against :data:`ALLOWED_PHOTO_TYPES` (jpeg, png, gif, webp,
    heic, heif, tiff). SVG and any other format are rejected with 415.

    The optional ``capture_*`` form fields carry what the browser measured
    when the photo was taken (geolocation with accuracy, clock, orientation).
    EXIF is read from the file; both land in an evidence record with the
    SHA-256 of the stored file.
    """
    existing = await service.get_item(item_id)
    await verify_project_access(existing.project_id, str(user_id), session)
    try:
        content = await read_photo_upload(file)
    except HTTPException:
        raise
    except Exception:
        logger.exception("Unable to read photo upload for punch item %s", item_id)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to read uploaded photo",
        )

    # Magic-byte gate: read enough bytes to identify the signature and
    # reject anything outside the photo allow-list. Storing an attacker-
    # controlled MIME on the cross-linked Document would let later
    # consumers serve it as HTML/SVG/etc., so we derive the stored MIME
    # from the detected signature instead of trusting ``file.content_type``.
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
        )
    safe_mime = mime_for_signature(detected)

    # Read EXIF first, then apply the platform GPS privacy default to the file.
    original_size = len(content)
    content, exif_tags, original_sha256 = prepare_stored_photo(content)
    device = parse_device_capture(
        lat=capture_lat,
        lon=capture_lon,
        accuracy_m=capture_accuracy_m,
        altitude_m=capture_altitude_m,
        captured_at=captured_at,
        heading_deg=capture_heading_deg,
        pitch_deg=capture_pitch_deg,
        roll_deg=capture_roll_deg,
    )

    # Now that we've accepted the body, prepare the destination.
    ext = Path(file.filename or "photo.jpg").suffix or ".jpg"
    filename = f"{item_id}_{uuid.uuid4().hex[:8]}{ext}"
    filepath = PHOTOS_DIR / filename

    # Creating the directory sits inside the try because it is the call that
    # raises when the storage root is not writable. Outside it, the failure
    # never reached this handler and the upload answered a bare 500.
    try:
        PHOTOS_DIR.mkdir(parents=True, exist_ok=True)
        filepath.write_bytes(content)
    except Exception:
        logger.exception("Unable to save photo for punch item %s", item_id)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to save photo - storage error",
        )

    # Store relative path in the database
    photo_path = f"punchlist/photos/{filename}"
    evidence = build_evidence_record(
        content,
        path=photo_path,
        device=device,
        exif=exif_tags,
        uploaded_by=str(user_id) if user_id else None,
        original_sha256=original_sha256,
    )
    evidence["original_size_bytes"] = original_size
    item = await service.add_photo(item_id, photo_path, evidence)

    # Cross-link: create Document record so punch photos appear in
    # Documents hub.  Uses the ORM model directly (NOT raw SQL) so
    # timestamps + defaults are filled by SQLAlchemy / Base mixin and
    # the row stays in sync with the rest of the documents module if
    # its schema evolves.  Best-effort: a failure here MUST NOT break
    # the upload - the photo itself is already persisted.
    try:
        from app.modules.documents.models import Document

        punch_project_id = item.project_id  # type: ignore[attr-defined]
        doc = Document(
            project_id=punch_project_id,
            name=filename,
            description=f"Punch list photo for item {item_id}",
            category="photo",
            file_size=len(content),
            mime_type=safe_mime,
            file_path=str(filepath),
            version=1,
            uploaded_by=user_id or "",
            tags=["punchlist", "photo"],
        )
        service.session.add(doc)
        await service.session.flush()
        logger.info("Cross-linked punch photo -> document %s", doc.id)
    except Exception:
        logger.exception("Failed to cross-link punch photo to Documents hub")

    return await _item_response(service, item)


@router.delete("/items/{item_id}/photos/{index}", status_code=204)
async def remove_photo(
    item_id: uuid.UUID,
    index: int,
    session: SessionDep,
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    _perm: None = Depends(RequirePermission("punchlist.update")),
    service: PunchListService = Depends(_get_service),
) -> None:
    """Remove a photo by index from a punch item."""
    existing = await service.get_item(item_id)
    await verify_project_access(existing.project_id, str(user_id), session)
    await service.remove_photo(item_id, index)


# ── Bulk close ───────────────────────────────────────────────────────────────


@router.post("/bulk-close/", response_model=PunchBulkCloseResponse)
async def bulk_close(
    data: PunchBulkCloseRequest,
    user_id: CurrentUserId,
    session: SessionDep,
    payload: CurrentUserPayload,
    _perm: None = Depends(RequirePermission("punchlist.update")),
    service: PunchListService = Depends(_get_service),
) -> PunchBulkCloseResponse:
    """Close many punch items at once.

    Per-id outcomes are summarised: ``closed`` (now closed), ``skipped``
    (already closed) and ``errors`` (not found, project mismatch, critical
    items still blocked by open peers, etc.). Successful closes emit the
    standard ``punchlist.item.status_changed`` event.
    """
    await verify_project_access(data.project_id, user_id, session)
    # Bulk-close drives items straight to ``closed``; mirror the elevated
    # permission that ``transition_status`` requires for verify/close moves
    # so the bulk path cannot bypass the punchlist.verify gate.
    await RequirePermission("punchlist.verify")(payload)
    summary = await service.bulk_close(
        data.project_id,
        list(data.ids),
        user_id=str(user_id) if user_id else "",
        comment=data.comment,
    )
    return PunchBulkCloseResponse(**summary)


# ── PDF Export ───────────────────────────────────────────────────────────────


@router.get("/export/pdf/")
async def export_pdf(
    session: SessionDep,
    project_id: uuid.UUID = Query(...),
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    _perm: None = Depends(RequirePermission("punchlist.read")),
    service: PunchListService = Depends(_get_service),
) -> Response:
    """Export punch list as a PDF report."""
    await verify_project_access(project_id, user_id, session)
    pdf_bytes = await service.export_pdf(project_id)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f"attachment; filename=punchlist_{project_id}.pdf",
            # The column headings and status words come from English literals in
            # the service and no locale reaches either of its two renderers, so
            # the route declares English rather than leaving the Accept-Language
            # middleware to name a language for bytes it never saw.
            "Content-Language": "en",
        },
    )


@router.get("/export/excel/")
async def export_excel(
    session: SessionDep,
    project_id: uuid.UUID = Query(...),
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    _perm: None = Depends(RequirePermission("punchlist.read")),
    service: PunchListService = Depends(_get_service),
) -> Response:
    """Export punch list as an Excel spreadsheet."""
    await verify_project_access(project_id, user_id, session)
    excel_bytes = await service.export_excel(project_id)
    # Determine media type: openpyxl produces xlsx, fallback produces CSV
    is_xlsx = excel_bytes[:4] == b"PK\x03\x04"
    if is_xlsx:
        media_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        ext = "xlsx"
    else:
        media_type = "text/csv"
        ext = "csv"
    return Response(
        content=excel_bytes,
        media_type=media_type,
        headers={"Content-Disposition": f"attachment; filename=punchlist_{project_id}.{ext}"},
    )


# ── BCF round-trip ───────────────────────────────────────────────────────────


@router.get("/export/bcf/")
async def export_bcf(
    session: SessionDep,
    project_id: uuid.UUID = Query(...),
    item_ids: list[uuid.UUID] | None = Query(default=None),
    version: str = Query(default="2.1", pattern=r"^(2\.1|3\.0)$"),
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    _perm: None = Depends(RequirePermission("punchlist.read")),
) -> Response:
    """Export punch items as BCF topics (topic GUID = punch item id)."""
    await verify_project_access(project_id, user_id, session)
    try:
        from app.modules.punchlist.bcf_bridge import export_punch_bcf

        archive, count = await export_punch_bcf(
            session, project_id, item_ids=item_ids, version=version, author=str(user_id or "")
        )
    except ImportError as exc:
        raise HTTPException(status_code=status.HTTP_501_NOT_IMPLEMENTED, detail="BCF module is not installed") from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return Response(
        content=archive,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": f"attachment; filename=punchlist_{project_id}.bcfzip",
            "X-Topic-Count": str(count),
        },
    )


@router.post("/import/bcf/")
async def import_bcf(
    session: SessionDep,
    project_id: uuid.UUID = Query(...),
    only_labelled: bool = Query(default=False),
    file: UploadFile = File(...),
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    _perm: None = Depends(RequirePermission("punchlist.update")),
) -> dict:
    """Create or update punch items from a ``.bcfzip`` (matched by topic GUID)."""
    await verify_project_access(project_id, user_id, session)
    data = await file.read(_MAX_BCF_IMPORT_BYTES + 1)
    if len(data) > _MAX_BCF_IMPORT_BYTES:
        raise HTTPException(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail="BCF archive too large")
    try:
        from app.modules.punchlist.bcf_bridge import import_punch_bcf
    except ImportError as exc:
        raise HTTPException(status_code=status.HTTP_501_NOT_IMPLEMENTED, detail="BCF module is not installed") from exc
    report = await import_punch_bcf(
        session, project_id, data, user_id=str(user_id) if user_id else None, only_labelled=only_labelled
    )
    return report.to_dict()


# ── Validation ───────────────────────────────────────────────────────────────


@router.get("/validate/")
async def validate_punchlist(
    session: SessionDep,
    project_id: uuid.UUID = Query(...),
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    _perm: None = Depends(RequirePermission("punchlist.read")),
    service: PunchListService = Depends(_get_service),
) -> dict:
    """Run the punch list rule set (closure photos, photo evidence) for a project."""
    from app.core.i18n import get_locale
    from app.core.validation.engine import validation_engine

    await verify_project_access(project_id, user_id, session)
    items = await service.repo.all_for_project(project_id)
    data = {
        "items": [
            {
                "id": str(it.id),
                "title": it.title,
                "status": it.status,
                "photos": list(it.photos or []),
                "photo_evidence": _photo_evidence(it),
            }
            for it in items
        ]
    }
    report = await validation_engine.validate(
        data=data,
        rule_sets=["punchlist"],
        target_type="punchlist",
        target_id=str(project_id),
        project_id=str(project_id),
        metadata={"locale": get_locale()},
    )
    failed = [r for r in report.results if not r.passed]
    return {
        "status": "errors" if report.errors else "warnings" if report.warnings else "passed",
        "checked": len(report.results),
        "results": [
            {
                "rule_id": r.rule_id,
                "severity": str(r.severity),
                "message": r.message,
                "element_ref": r.element_ref,
                "suggestion": r.suggestion,
            }
            for r in failed
        ],
    }
