# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠Contacts API routes.

Endpoints:
    GET    /                - List contacts with filters
    POST   /                - Create contact (auth required)
    GET    /search          - Text search across name, company, email
    POST   /import/file     - Import contacts from Excel/CSV file (auth required)
    GET    /export          - Export contacts as Excel file
    GET    /template        - Download import template Excel file
    GET    /{contact_id}    - Get single contact
    PATCH  /{contact_id}    - Update contact (auth required)
    DELETE /{contact_id}    - Soft-delete contact (auth required)

Module-bridge endpoints (see app.modules.contacts.bridge):
    POST   /{contact_id}/convert-to-lead   - Create a PropDev Lead linked
    POST   /{contact_id}/convert-to-buyer  - Create a PropDev Buyer linked
    GET    /{contact_id}/module-rows       - List all module rows linked
"""

import asyncio
import base64
import binascii
import csv
import io
import json
import logging
import re
import uuid
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.upload_guards import reject_if_xlsx_bomb
from app.core.upload_streaming import read_upload_bounded
from app.dependencies import CurrentUserId, RequirePermission, SessionDep, verify_project_access
from app.modules.contacts.models import Contact
from app.modules.contacts.schemas import (
    CONTACT_TYPES,
    ContactCreate,
    ContactListResponse,
    ContactResponse,
    ContactStatsResponse,
    ContactUpdate,
    PickableContact,
    PickableContactsResponse,
)
from app.modules.contacts.service import ContactService

# Largest upload read into memory; the global body limit is far too high for this.
_MAX_CONTACTS_IMPORT_BYTES = 50 * 1024 * 1024

router = APIRouter(tags=["contacts"])
# Included first: ``/parties/...`` must be matched before the ``/{contact_id}/...`` routes.
from app.modules.contacts.parties_router import router as _parties_router  # noqa: E402

router.include_router(_parties_router)
logger = logging.getLogger(__name__)


def _get_service(session: SessionDep) -> ContactService:
    return ContactService(session)


# ── IDOR protection helpers ─────────────────────────────────────────────────
#
# Tenancy gate: v2.3.1 promotes the ``tenant_id`` column to the primary
# access filter. ``created_by`` remains as an audit field and as a
# fallback for rows inserted before the backfill migration ran.


async def _is_admin(session: AsyncSession, user_id: str | None) -> bool:
    """Return True if the given user has the ``admin`` role."""
    if user_id is None:
        return False
    try:
        from app.modules.users.repository import UserRepository

        user_repo = UserRepository(session)
        try:
            user_uuid = uuid.UUID(str(user_id))
        except (ValueError, TypeError):
            return False
        user = await user_repo.get_by_id(user_uuid)
        return user is not None and getattr(user, "role", "") == "admin"
    except Exception:  # noqa: BLE001 - best-effort admin check
        return False


async def _require_contact_access(
    session: AsyncSession,
    contact_id: uuid.UUID,
    user_id: str | None,
) -> Contact:
    """Load a contact and verify the caller owns it or is an admin.

    Access is granted when the contact's ``tenant_id`` matches the caller,
    with a fallback to ``created_by`` for rows inserted before the v2.3.1
    migration backfilled tenant_id. Legacy rows with neither field set
    are treated as admin-only.
    """
    if user_id is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
        )

    contact = await session.get(Contact, contact_id)
    if contact is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Contact {contact_id} not found",
        )

    if await _is_admin(session, user_id):
        return contact

    caller = str(user_id)
    tenant = getattr(contact, "tenant_id", None)
    created_by = getattr(contact, "created_by", None)
    if (tenant is not None and str(tenant) == caller) or (
        tenant is None and created_by is not None and str(created_by) == caller
    ):
        return contact

    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Access denied: you do not own this contact",
    )


# ── List ──────────────────────────────────────────────────────────────────────


def _encode_cursor(sort_key: str, contact_id: uuid.UUID) -> str:
    raw = json.dumps([sort_key, str(contact_id)], separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _decode_cursor(cursor: str) -> tuple[str, uuid.UUID] | None:
    """Decode an opaque cursor; empty means first page, malformed -> 422."""
    if cursor == "":
        return None
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
        key, cid = json.loads(raw)
        if not isinstance(key, str) or not isinstance(cid, str):
            raise ValueError
        return key, uuid.UUID(cid)
    except (ValueError, TypeError, binascii.Error) as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Invalid cursor") from exc


@router.get(
    "/",
    response_model=ContactListResponse,
    summary="List contacts",
    description="Retrieve a paginated list of contacts with optional filters by type, "
    "country, and active status. Returns total count for pagination.",
)
async def list_contacts(
    session: SessionDep,
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    contact_type: str | None = Query(default=None),
    country_code: str | None = Query(default=None),
    is_active: bool = Query(default=True),
    tag: list[str] | None = Query(
        default=None,
        description="Filter by metadata.tags entries. Repeat to AND-combine "
        "(e.g. ?tag=paid&tag=de). Each tag is a substring match against the "
        "JSON-serialised metadata column.",
    ),
    project_id: uuid.UUID | None = Query(
        default=None,
        description="Only contacts recorded against this project (metadata.project_id).",
    ),
    offset: int = Query(default=0, ge=0),
    # Raised cap from 100 → 500 so the shared ``ContactSearchInput``
    # "Select from contacts" browse dropdown (which requests
    # ``?limit=200``) doesn't 422 and render an empty list. Mirrors the
    # identical cap raise on ``/projects/`` for the Header switcher.
    limit: int = Query(default=50, ge=1, le=500),
    sort_by: str | None = Query(default=None, description="Sort field: name, email, created_at"),
    sort_order: str = Query(default="desc", pattern="^(asc|desc)$"),
    cursor: str | None = Query(
        default=None,
        description="Opaque keyset cursor. Send an empty value (?cursor=) for the first page, "
        "then the previous response's next_cursor. Keyset mode orders by display name then id "
        "(ascending), ignores offset/sort_by/sort_order, and skips the total count (total=-1).",
    ),
    _perm: None = Depends(RequirePermission("contacts.read")),
    service: ContactService = Depends(_get_service),
) -> ContactListResponse:
    """List contacts with optional filters.

    Results are scoped to the caller's tenant (``tenant_id`` column,
    with a ``created_by`` fallback for pre-v2.3.1 rows). Admins
    bypass the scope and see every contact in the database.
    """
    # Map friendly sort field names to model column names
    _sort_aliases = {"name": "company_name", "email": "primary_email"}
    resolved_sort = _sort_aliases.get(sort_by, sort_by) if sort_by else None

    if project_id is not None:
        await verify_project_access(project_id, str(user_id), session)
    owner_filter: str | None = None if await _is_admin(session, user_id) else user_id
    if cursor is not None:
        after = _decode_cursor(cursor)
        page, nxt = await service.list_contacts_keyset(
            contact_type=contact_type,
            country_code=country_code,
            is_active=is_active,
            owner_id=owner_filter,
            tags=tag,
            project_id=str(project_id) if project_id else None,
            limit=limit,
            after=after,
        )
        return ContactListResponse(
            items=[ContactResponse.model_validate(c) for c in page],
            total=-1,
            offset=0,
            limit=limit,
            next_cursor=_encode_cursor(*nxt) if nxt else None,
        )
    items, total = await service.list_contacts(
        contact_type=contact_type,
        country_code=country_code,
        is_active=is_active,
        owner_id=owner_filter,
        tags=tag,
        project_id=str(project_id) if project_id else None,
        offset=offset,
        limit=limit,
        sort_by=resolved_sort,
        sort_order=sort_order,
    )
    return ContactListResponse(
        items=[ContactResponse.model_validate(c) for c in items],
        total=total,
        offset=offset,
        limit=limit,
    )


# ── Search ────────────────────────────────────────────────────────────────────


@router.get(
    "/search/",
    response_model=ContactListResponse,
    summary="Search contacts",
    description="Full-text search across contact name, company, and email fields. "
    "Supports optional type filter and pagination.",
)
async def search_contacts(
    session: SessionDep,
    q: str = Query(..., min_length=1, max_length=200),
    contact_type: str | None = Query(default=None),
    is_active: bool = Query(default=True),
    companies_only: bool = Query(default=False, description="Only contacts that are a company, not a person"),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    _perm: None = Depends(RequirePermission("contacts.read")),
    service: ContactService = Depends(_get_service),
) -> ContactListResponse:
    """Search contacts across name, company, email.

    Scoped to the caller's own contacts; admins see everything.
    """
    owner_filter: str | None = None if await _is_admin(session, user_id) else user_id
    items, total = await service.list_contacts(
        search=q,
        contact_type=contact_type,
        is_active=is_active,
        owner_id=owner_filter,
        companies_only=companies_only,
        offset=offset,
        limit=limit,
    )
    return ContactListResponse(
        items=[ContactResponse.model_validate(c) for c in items],
        total=total,
        offset=offset,
        limit=limit,
    )


@router.get(
    "/pickable/",
    response_model=PickableContactsResponse,
    summary="Contacts for a picker",
    description="Contacts for choosing an assignee: the caller's own plus those on the roster of any "
    "project the caller can access (admins: all). With project_id that project's team comes first "
    "in a separate group. Read-only: editing and deleting stay with the author or an admin.",
)
async def pickable_contacts(
    session: SessionDep,
    q: str | None = Query(default=None, max_length=200),
    project_id: uuid.UUID | None = Query(default=None),
    limit: int = Query(default=200, ge=1, le=500),
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    _perm: None = Depends(RequirePermission("contacts.read")),
    service: ContactService = Depends(_get_service),
) -> PickableContactsResponse:
    """List contacts for an assignee picker, project team first."""
    team_ids: list[uuid.UUID] = []
    if project_id is not None:
        await verify_project_access(project_id, str(user_id), session)
        try:
            from app.modules.teams.models import RosterMember
        except ImportError:  # teams module not installed: no team group
            RosterMember = None  # noqa: N806
        if RosterMember is not None:
            rows = await session.execute(
                select(RosterMember.contact_id).where(
                    RosterMember.project_id == project_id,
                    RosterMember.is_active.is_(True),
                    RosterMember.contact_id.is_not(None),
                )
            )
            team_ids = list({r[0] for r in rows.all()})
    from app.dependencies import accessible_project_ids

    admin = await _is_admin(session, user_id)
    team, company = await service.repo.list_pickable(
        search=q.strip() if q and q.strip() else None,
        team_contact_ids=team_ids,
        limit=limit,
        owner_id=None if admin else user_id,
        roster_project_ids=None if admin else await accessible_project_ids(session, user_id, live_only=True),
    )
    return PickableContactsResponse(
        team=[PickableContact.model_validate(c) for c in team],
        company=[PickableContact.model_validate(c) for c in company],
    )


# ── Stats ────────────────────────────────────────────────────────────────────


@router.get(
    "/stats/",
    response_model=ContactStatsResponse,
    summary="Get contact statistics",
    description="Aggregate statistics: total contacts, breakdown by type and country (top 10), "
    "and count of contacts with expiring prequalification.",
)
async def contact_stats(
    session: SessionDep,
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    project_id: uuid.UUID | None = Query(default=None, description="Only contacts recorded against this project."),
    _perm: None = Depends(RequirePermission("contacts.read")),
    service: ContactService = Depends(_get_service),
) -> ContactStatsResponse:
    """Aggregate contact statistics.

    Returns total, breakdown by type and country (top 10), and count of
    contacts with approved prequalification that have qualified_until set.
    Stats are scoped to the caller's own contacts; admins see global
    aggregates.
    """
    if project_id is not None:
        await verify_project_access(project_id, str(user_id), session)
    owner_filter: str | None = None if await _is_admin(session, user_id) else user_id
    raw = await service.get_stats(owner_id=owner_filter, project_id=str(project_id) if project_id else None)
    return ContactStatsResponse(
        total=raw["total"],
        by_type=raw["by_type"],
        by_country_top10=raw["by_country_top10"],
        with_expiring_prequalification=raw["with_expiring_prequalification"],
    )


# ── Tag facets ───────────────────────────────────────────────────────────────


@router.get(
    "/tags/",
    summary="List tag facets",
    description="Aggregate counts of metadata.tags entries across the caller's "
    "active contacts. Used to drive the contacts list filter chip strip.",
)
async def contact_tag_facets(
    session: SessionDep,
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    limit: int = Query(default=60, ge=1, le=200),
    _perm: None = Depends(RequirePermission("contacts.read")),
    service: ContactService = Depends(_get_service),
) -> dict[str, Any]:
    """Return ``[{tag, count}, ...]`` sorted by count desc."""
    owner_filter: str | None = None if await _is_admin(session, user_id) else user_id
    facets = await service.tag_facets(owner_id=owner_filter, limit=limit)
    return {"items": [{"tag": t, "count": c} for t, c in facets]}


# ── By Company ───────────────────────────────────────────────────────────────


@router.get(
    "/by-company/",
    response_model=ContactListResponse,
    summary="List contacts by company",
    description="Find all contacts belonging to the same company (case-insensitive match).",
)
async def contacts_by_company(
    session: SessionDep,
    company_name: str = Query(..., min_length=1, max_length=255),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    _perm: None = Depends(RequirePermission("contacts.read")),
    service: ContactService = Depends(_get_service),
) -> ContactListResponse:
    """List all contacts at the same company (case-insensitive match).

    Scoped to the caller's own contacts; admins see everything.
    """
    owner_filter: str | None = None if await _is_admin(session, user_id) else user_id
    items, total = await service.list_by_company(
        company_name,
        owner_id=owner_filter,
        offset=offset,
        limit=limit,
    )
    return ContactListResponse(
        items=[ContactResponse.model_validate(c) for c in items],
        total=total,
        offset=offset,
        limit=limit,
    )


# ── File import (CSV / Excel) ─────────────────────────────────────────────

_CONTACT_COLUMN_ALIASES: dict[str, list[str]] = {
    "company_name": [
        "company_name",
        "company",
        "company name",
        "firma",
        "unternehmen",
    ],
    "first_name": [
        "first_name",
        "first name",
        "vorname",
        "given name",
    ],
    "last_name": [
        "last_name",
        "last name",
        "nachname",
        "family name",
        "surname",
    ],
    "contact_type": [
        "contact_type",
        "type",
        "typ",
        "category",
    ],
    "primary_email": [
        "primary_email",
        "email",
        "e-mail",
        "mail",
    ],
    "primary_phone": [
        "primary_phone",
        "phone",
        "telefon",
        "tel",
    ],
    "country_code": [
        "country_code",
        "country",
        "land",
        "country code",
    ],
    "vat_number": [
        "vat_number",
        "vat",
        "vat number",
        "ust-id",
        "ust",
    ],
    "prequalification_status": [
        "prequalification_status",
        "prequalification",
        "prequal",
    ],
    "payment_terms_days": [
        "payment_terms_days",
        "payment terms",
        "payment_terms",
        "zahlungsziel",
    ],
    "notes": [
        "notes",
        "note",
        "bemerkung",
        "anmerkung",
    ],
}

# Same list the create and update schemas validate against. An import that
# accepted a role the API then refused, or refused one the API accepts, would
# be a difference nobody could see from either side.
_ALLOWED_CONTACT_TYPES = set(CONTACT_TYPES)
_ALLOWED_PREQUAL = {"pending", "approved", "rejected", "expired"}
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _resolve_contact_type(raw: object) -> tuple[str | None, str | None]:
    """Read an imported contact_type cell as a role, or as an error to report.

    An empty cell is the ordinary case for a file exported from an address
    book, and supplier is a fair reading of saying nothing, so it keeps
    defaulting. A value we do not recognise is not silence: the file is
    asserting what this party is, and filing it as a supplier anyway stores a
    different fact than the one supplied. Someone importing a list of main
    contractors got back a register of suppliers and a success response.

    The asymmetry inside the row loop is what gives it away. A malformed email
    rejects the row and reports it; a country code that is not two characters
    rejects the row and reports it; a role we do not have was the one case that
    changed the data and told nobody.

    Returns the role to store, or ``None`` and the message to report.
    """
    value = str(raw or "").strip().lower()
    if not value:
        return "supplier", None
    if value not in _ALLOWED_CONTACT_TYPES:
        return None, f"Unknown contact type: {value}. Expected one of: {', '.join(CONTACT_TYPES)}"
    return value, None


# Magic-byte signatures for the formats we actually accept on
# ``POST /import/file/``. Trusting ``filename.endswith()`` alone lets a
# caller upload an arbitrary binary renamed to ``payload.xlsx`` and have
# us hand the bytes straight to ``openpyxl`` / ``csv.reader``. The
# downstream parsers then either crash (best case) or accidentally honour
# embedded macros / external entities in some future libxml-backed
# branch. Reject anything whose first bytes don't match the declared
# extension up front.
_XLSX_MAGIC = b"PK\x03\x04"  # .xlsx is a zip
_XLS_MAGIC = b"\xd0\xcf\x11\xe0"  # legacy OLE compound document
_CSV_BANNED_PREFIXES = (b"MZ", b"\x7fELF", b"\xca\xfe\xba\xbe", b"PK\x03\x04")


def _sniff_upload_content(filename: str, content: bytes) -> str:
    """Return the canonical content kind (``xlsx`` / ``xls`` / ``csv``).

    Raises ``HTTPException(400)`` when the declared extension does not
    line up with the file's magic bytes. CSV has no canonical signature
    so we use a denylist of known-binary prefixes instead.
    """
    head = content[:8]
    if filename.endswith(".xlsx"):
        if not head.startswith(_XLSX_MAGIC):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="File does not look like a valid .xlsx (missing ZIP signature).",
            )
        return "xlsx"
    if filename.endswith(".xls"):
        if not head.startswith(_XLS_MAGIC):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="File does not look like a valid .xls (missing OLE signature).",
            )
        return "xls"
    # CSV: reject obvious binaries up front.
    for sig in _CSV_BANNED_PREFIXES:
        if head.startswith(sig):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="File does not look like CSV (binary signature detected).",
            )
    return "csv"


def _redact_row_for_log(row: dict[str, Any]) -> dict[str, str]:
    """Drop e-mail / phone / personal-name fields from a row before logging.

    Errors during bulk import need enough context for the operator to
    locate the offending row (its index + which fields were present)
    without spraying PII into the log pipeline.
    """
    safe_keys = {"company_name", "country_code", "contact_type", "vat_number"}
    return {k: str(row.get(k, ""))[:80] for k in safe_keys if row.get(k)}


def _match_contact_column(header: str) -> str | None:
    """Match a header string to a canonical column name using the alias map."""
    normalised = header.strip().lower()
    for canonical, aliases in _CONTACT_COLUMN_ALIASES.items():
        if normalised in aliases:
            return canonical
    return None


def _parse_contact_rows_from_csv(content_bytes: bytes) -> list[tuple[int, dict[str, Any]]]:
    """Parse a CSV file for contact import into ``(row number, row)`` pairs.

    The number is the row a spreadsheet shows for the record, blank rows
    counted, so an import error points at the right line.
    """
    for encoding in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            text = content_bytes.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise ValueError("Unable to decode CSV file -- unsupported encoding")

    sniffer = csv.Sniffer()
    try:
        dialect = sniffer.sniff(text[:4096], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel  # type: ignore[assignment]

    reader = csv.reader(io.StringIO(text), dialect)
    raw_headers = next(reader, None)
    if not raw_headers:
        raise ValueError("CSV file is empty or has no header row")

    column_map: dict[int, str] = {}
    for idx, hdr in enumerate(raw_headers):
        canonical = _match_contact_column(hdr)
        if canonical:
            column_map[idx] = canonical

    rows: list[tuple[int, dict[str, Any]]] = []
    for row_number, raw_row in enumerate(reader, start=2):
        row: dict[str, Any] = {}
        for idx, val in enumerate(raw_row):
            canonical = column_map.get(idx)
            if canonical:
                row[canonical] = val.strip() if isinstance(val, str) else val
        if row:
            rows.append((row_number, row))

    return rows


def _parse_contact_rows_from_excel(content_bytes: bytes) -> list[tuple[int, dict[str, Any]]]:
    """Parse an Excel (.xlsx) file for contact import into ``(row number, row)`` pairs.

    The header is row 1, or the table's header under a company letterhead
    when the file is one of our own exports (see ``app.core.sheet_header``).
    The number is the sheet's own row number, so an import error points at
    the right row either way.
    """
    from openpyxl import load_workbook

    from app.core.sheet_header import find_header_row

    wb = load_workbook(io.BytesIO(content_bytes), read_only=True, data_only=True)
    ws = wb.active
    if ws is None:
        raise ValueError("Excel file has no worksheets")

    header = find_header_row(ws.iter_rows(values_only=True), _match_contact_column)
    raw_headers = header.values
    if not raw_headers:
        raise ValueError("Excel file is empty or has no header row")

    column_map: dict[int, str] = {}
    for idx, hdr in enumerate(raw_headers):
        if hdr is not None:
            canonical = _match_contact_column(str(hdr))
            if canonical:
                column_map[idx] = canonical

    rows: list[tuple[int, dict[str, Any]]] = []
    for row_number, raw_row in enumerate(header.rows, start=header.number + 1):
        row: dict[str, Any] = {}
        for idx, val in enumerate(raw_row):
            canonical = column_map.get(idx)
            if canonical and val is not None:
                row[canonical] = val
        if row:
            rows.append((row_number, row))

    wb.close()
    return rows


@router.post(
    "/import/file/",
    summary="Import contacts from file",
    description="Upload an Excel (.xlsx) or CSV (.csv) file to bulk-import contacts. "
    "Column headers are auto-detected using flexible aliases (EN/DE). "
    "Returns a summary with imported, skipped, and error counts per row.",
)
async def import_contacts_file(
    _user_id: CurrentUserId,
    file: UploadFile = File(..., description="Excel (.xlsx) or CSV (.csv) file"),
    _perm: None = Depends(RequirePermission("contacts.create")),
    service: ContactService = Depends(_get_service),
) -> dict[str, Any]:
    """Import contacts from an Excel or CSV file upload.

    Accepts a multipart file upload. The file must be .xlsx or .csv.

    Expected columns (flexible auto-detection):
    - **Company / Firma** -- company name
    - **First Name / Vorname** -- first name
    - **Last Name / Nachname** -- last name
    - **Type / Typ** -- contact type (client, subcontractor, supplier, consultant, internal)
    - **Email / E-Mail** -- primary email
    - **Phone / Telefon** -- phone number
    - **Country / Land** -- 2-char country code
    - **VAT / USt-ID** -- VAT number

    Returns:
        Summary with counts of imported, skipped, and error details per row.
    """
    # Validate file type
    filename = (file.filename or "").lower()
    if not filename.endswith((".xlsx", ".csv", ".xls")):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Unsupported file type. Please upload an Excel (.xlsx) or CSV (.csv) file.",
        )

    # Read file content
    content = await read_upload_bounded(file, _MAX_CONTACTS_IMPORT_BYTES, what="File")
    if not content:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded file is empty.",
        )

    # Magic-byte sniff - the extension is hostile-supplied, so verify the
    # declared format before we hand the bytes to openpyxl / csv.reader.
    kind = _sniff_upload_content(filename, content)

    # Zip-bomb guard: reject .xlsx whose uncompressed sheets exceed 50 MB.
    reject_if_xlsx_bomb(content)

    # Parse rows based on the sniffed format (not the extension alone).
    try:
        if kind in ("xlsx", "xls"):
            rows = _parse_contact_rows_from_excel(content)
        else:
            rows = _parse_contact_rows_from_csv(content)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Failed to parse file: {exc}",
        )
    except Exception:
        # Don't echo the original exception text - it can include cell
        # contents (including PII) from openpyxl / csv parser errors.
        logger.exception("Unexpected error parsing contact import file")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Failed to parse file. Please check the format and try again.",
        )

    if not rows:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No data rows found in file. Check that the header row names the columns.",
        )

    # Convert rows to ContactCreate objects and import
    imported_count = 0
    skipped = 0
    errors: list[dict[str, Any]] = []

    for row_idx, row in rows:
        try:
            company_name = str(row.get("company_name", "")).strip()
            first_name = str(row.get("first_name", "")).strip() or None
            last_name = str(row.get("last_name", "")).strip() or None

            # Skip rows without any identifying data
            if not company_name and not first_name and not last_name:
                skipped += 1
                continue

            # Parse contact_type
            contact_type, contact_type_error = _resolve_contact_type(row.get("contact_type", ""))
            if contact_type_error:
                errors.append(
                    {
                        "row": row_idx,
                        "error": contact_type_error,
                        "data": _redact_row_for_log(row),
                    }
                )
                continue

            # Validate email
            primary_email = str(row.get("primary_email", "")).strip() or None
            if primary_email and not _EMAIL_RE.match(primary_email):
                # Caller already knows the email they uploaded - echoing
                # it back to *their own* error response is fine. Don't
                # widen ``data`` to the full row though: that broadcasts
                # phone / notes / other PII alongside.
                errors.append(
                    {
                        "row": row_idx,
                        "error": f"Invalid email format: {primary_email}",
                        "data": _redact_row_for_log(row),
                    }
                )
                continue

            # Validate country_code
            country_code = str(row.get("country_code", "")).strip().upper() or None
            if country_code and len(country_code) != 2:
                errors.append(
                    {
                        "row": row_idx,
                        "error": f"Country code must be 2 characters, got: {country_code}",
                        "data": _redact_row_for_log(row),
                    }
                )
                continue

            primary_phone = str(row.get("primary_phone", "")).strip() or None
            vat_number = str(row.get("vat_number", "")).strip() or None

            # Parse prequalification
            prequal = str(row.get("prequalification_status", "")).strip().lower() or None
            if prequal and prequal not in _ALLOWED_PREQUAL:
                prequal = None

            payment_terms = str(row.get("payment_terms_days", "")).strip() or None
            notes = str(row.get("notes", "")).strip() or None

            data = ContactCreate(
                contact_type=contact_type,
                company_name=company_name or None,
                first_name=first_name,
                last_name=last_name,
                primary_email=primary_email,
                primary_phone=primary_phone,
                country_code=country_code,
                vat_number=vat_number,
                prequalification_status=prequal,
                payment_terms_days=payment_terms,
                notes=notes,
            )
            await service.create_contact(data, user_id=_user_id)
            imported_count += 1

        except Exception as exc:
            # ``str(exc)`` on Pydantic ValidationError embeds the *input*
            # value - for primary_email / primary_phone rows that means
            # PII lands in both the JSON response and the log line.
            # Replace the message with the exception class name and log a
            # PII-stripped row dict instead.
            err_kind = type(exc).__name__
            errors.append(
                {
                    "row": row_idx,
                    "error": f"Row rejected ({err_kind})",
                    "data": _redact_row_for_log(row),
                }
            )
            logger.warning(
                "Contact import error at row %d: %s (fields=%s)",
                row_idx,
                err_kind,
                sorted(_redact_row_for_log(row).keys()),
            )

    logger.info(
        "Contact file import complete: imported=%d, skipped=%d, errors=%d",
        imported_count,
        skipped,
        len(errors),
    )

    return {
        "imported": imported_count,
        "skipped": skipped,
        "errors": errors,
        "total_rows": len(rows),
    }


# ── Export contacts as Excel ─────────────────────────────────────────────────


def _render_contacts_xlsx(rows: list[tuple[Any, ...]]) -> io.BytesIO:
    """Write the contacts export from rows already read from the database.

    Pure: it touches no session, so the route runs it in a worker thread.
    """
    from openpyxl import Workbook
    from openpyxl.styles import Font

    wb = Workbook()
    ws = wb.active
    ws.title = "Contacts"

    headers = [
        "Company",
        "First Name",
        "Last Name",
        "Type",
        "Email",
        "Phone",
        "Country",
        "VAT",
        "Prequalification",
        "Payment Terms",
    ]
    for i, h in enumerate(headers, 1):
        cell = ws.cell(row=1, column=i, value=h)
        cell.font = Font(bold=True)

    for row_idx, row in enumerate(rows, 2):
        for col_idx, value in enumerate(row, 1):
            ws.cell(row=row_idx, column=col_idx, value=value)

    # Company letterhead above the table; a no-op without a company profile.
    # The importer finds the header under it, so the file re-imports as is.
    from app.core.xlsx_branding import apply_company_header
    from app.core.xlsx_text import store_strings_as_text

    store_strings_as_text(ws)
    apply_company_header(ws, title=ws.title)

    output = io.BytesIO()
    wb.save(output)
    output.seek(0)
    return output


@router.get(
    "/export/",
    summary="Export contacts as Excel",
    description="Download all active contacts as an Excel (.xlsx) file.",
    response_description="Excel file stream (application/vnd.openxmlformats-officedocument.spreadsheetml.sheet)",
)
async def export_contacts(
    session: SessionDep,
    user_id: CurrentUserId,
    _perm: None = Depends(RequirePermission("contacts.read")),
) -> StreamingResponse:
    """Export the caller's active contacts as an Excel file.

    Mirrors the tenant-scope filter used by ``list_contacts`` /
    ``search_contacts`` / ``get_stats`` - admins see every row, everyone
    else only sees contacts whose ``tenant_id`` matches their user id (with
    a ``created_by`` fallback for pre-v2.3.1 rows). The earlier
    implementation ran a plain ``select(Contact).where(is_active)`` with no
    owner filter and exported every tenant's data to anyone with the
    ``contacts.read`` permission.
    """
    stmt = select(Contact).where(Contact.is_active.is_(True))
    if not await _is_admin(session, user_id):
        caller = str(user_id)
        stmt = stmt.where(
            or_(
                Contact.tenant_id == caller,
                and_(
                    Contact.tenant_id.is_(None),
                    Contact.created_by == caller,
                ),
            )
        )
    result = await session.execute(stmt.limit(50000))
    rows = [
        (
            item.company_name,
            item.first_name,
            item.last_name,
            item.contact_type,
            item.primary_email,
            item.primary_phone,
            item.country_code,
            item.vat_number,
            item.prequalification_status,
            item.payment_terms_days,
        )
        for item in result.scalars().all()
    ]

    # Up to 50 000 contacts written cell by cell is pure CPU, so the workbook
    # is built in a worker thread rather than on the event loop.
    output = await asyncio.to_thread(_render_contacts_xlsx, rows)

    return StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="contacts_export.xlsx"'},
    )


# ── Download import template ─────────────────────────────────────────────────


@router.get(
    "/template/",
    summary="Download import template",
    description="Download an empty Excel template with correct column headers and "
    "two example rows. Includes a Notes sheet explaining each column.",
    response_description="Excel file stream with template headers and example data",
)
async def download_contacts_template(
    _user_id: CurrentUserId = None,  # type: ignore[assignment]
    _perm: None = Depends(RequirePermission("contacts.read")),
) -> StreamingResponse:
    """Download an empty Excel template with headers and example rows."""
    from openpyxl import Workbook
    from openpyxl.styles import Font

    wb = Workbook()
    ws = wb.active
    ws.title = "Contacts Import"

    headers = [
        "Company",
        "First Name",
        "Last Name",
        "Type",
        "Email",
        "Phone",
        "Country",
        "VAT",
        "Prequalification",
        "Payment Terms",
        "Notes",
    ]
    for i, h in enumerate(headers, 1):
        cell = ws.cell(row=1, column=i, value=h)
        cell.font = Font(bold=True)

    # Example row 1
    example1 = [
        "Acme Construction GmbH",
        "Max",
        "Mustermann",
        "subcontractor",
        "max@acme.de",
        "+49 170 1234567",
        "DE",
        "DE123456789",
        "approved",
        "30",
        "Preferred subcontractor for structural work",
    ]
    for i, val in enumerate(example1, 1):
        ws.cell(row=2, column=i, value=val)

    # Example row 2
    example2 = [
        "Smith & Partners Ltd",
        "Jane",
        "Smith",
        "consultant",
        "jane@smithpartners.co.uk",
        "+44 20 7946 0958",
        "GB",
        "GB987654321",
        "pending",
        "45",
        "Engineering consultants",
    ]
    for i, val in enumerate(example2, 1):
        ws.cell(row=3, column=i, value=val)

    # Notes sheet
    notes_ws = wb.create_sheet("Notes")
    note_headers = ["Column", "Description", "Required", "Example Values"]
    for i, h in enumerate(note_headers, 1):
        cell = notes_ws.cell(row=1, column=i, value=h)
        cell.font = Font(bold=True)

    notes_data = [
        ("Company", "Company or organization name", "Recommended", "Acme Construction GmbH"),
        ("First Name", "Contact person first name", "No", "Max"),
        ("Last Name", "Contact person last name", "No", "Mustermann"),
        (
            "Type",
            "Contact category",
            "No (defaults to supplier)",
            "client, subcontractor, supplier, consultant, internal",
        ),
        ("Email", "Primary email address", "No", "name@company.com"),
        ("Phone", "Phone number with country code", "No", "+49 170 1234567"),
        ("Country", "ISO 3166-1 alpha-2 country code", "No", "DE, US, GB, FR"),
        ("VAT", "VAT / tax identification number", "No", "DE123456789"),
        (
            "Prequalification",
            "Prequalification status",
            "No",
            "pending, approved, rejected, expired",
        ),
        ("Payment Terms", "Payment terms in days", "No", "30, 45, 60"),
        ("Notes", "Additional notes or remarks", "No", "Free text"),
    ]
    for row_idx, (col, desc, req, example) in enumerate(notes_data, 2):
        notes_ws.cell(row=row_idx, column=1, value=col)
        notes_ws.cell(row=row_idx, column=2, value=desc)
        notes_ws.cell(row=row_idx, column=3, value=req)
        notes_ws.cell(row=row_idx, column=4, value=example)

    # Auto-width for notes sheet
    for col_idx in range(1, 5):
        notes_ws.column_dimensions[chr(64 + col_idx)].width = 35
    notes_ws.column_dimensions["A"].width = 20
    notes_ws.column_dimensions["C"].width = 25

    output = io.BytesIO()
    wb.save(output)
    output.seek(0)

    return StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="contacts_import_template.xlsx"'},
    )


# ── Create ────────────────────────────────────────────────────────────────────


@router.post(
    "/",
    response_model=ContactResponse,
    status_code=201,
    summary="Create contact",
    description="Create a new contact in the directory. Validates email format "
    "and enforces allowed contact types (client, subcontractor, supplier, consultant, internal).",
)
async def create_contact(
    data: ContactCreate,
    user_id: CurrentUserId,
    _perm: None = Depends(RequirePermission("contacts.create")),
    service: ContactService = Depends(_get_service),
) -> ContactResponse:
    """Create a new contact."""
    contact = await service.create_contact(data, user_id=user_id)
    return ContactResponse.model_validate(contact)


# ── Get ───────────────────────────────────────────────────────────────────────


@router.get(
    "/{contact_id}",
    response_model=ContactResponse,
    summary="Get contact",
    description="Retrieve a single contact by its UUID.",
)
async def get_contact(
    contact_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    _perm: None = Depends(RequirePermission("contacts.read")),
    service: ContactService = Depends(_get_service),
) -> ContactResponse:
    """Get a single contact by ID."""
    await _require_contact_access(session, contact_id, user_id)
    contact = await service.get_contact(contact_id)
    return ContactResponse.model_validate(contact)


# ── Update ────────────────────────────────────────────────────────────────────


@router.patch(
    "/{contact_id}",
    response_model=ContactResponse,
    summary="Update contact",
    description="Partially update a contact. Only provided fields are modified.",
)
async def update_contact(
    contact_id: uuid.UUID,
    data: ContactUpdate,
    user_id: CurrentUserId,
    session: SessionDep,
    _perm: None = Depends(RequirePermission("contacts.update")),
    service: ContactService = Depends(_get_service),
) -> ContactResponse:
    """Update a contact."""
    await _require_contact_access(session, contact_id, user_id)
    contact = await service.update_contact(contact_id, data, user_id=user_id)
    return ContactResponse.model_validate(contact)


# ── Delete (soft) ─────────────────────────────────────────────────────────────


@router.delete(
    "/{contact_id}",
    status_code=204,
    summary="Delete contact",
    description="Soft-delete a contact by setting is_active=False. "
    "The record is retained for audit purposes but excluded from default queries.",
)
async def delete_contact(
    contact_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    _perm: None = Depends(RequirePermission("contacts.delete")),
    service: ContactService = Depends(_get_service),
) -> None:
    """Soft-delete a contact (set is_active=False)."""
    await _require_contact_access(session, contact_id, user_id)
    await service.deactivate_contact(contact_id, user_id=user_id)


# ── Module bridge endpoints ──────────────────────────────────────────────────
#
# These wire the Contacts directory together with module-specific entities
# (PropDev Lead / Buyer, eventually Broker / Vendor / Subcontractor) so a
# contact is the canonical person record and each module references it via
# its own ``contact_id`` FK. See ``app.modules.contacts.bridge`` for the full
# rationale and helper functions.


class _ConvertToLeadRequest(BaseModel):
    """Payload for ``POST /{contact_id}/convert-to-lead``."""

    model_config = ConfigDict(str_strip_whitespace=True)

    development_id: uuid.UUID | None = None
    source: str = Field(
        default="other",
        pattern=r"^(web_form|walk_in|broker|referral|portal|other)$",
    )
    lead_score: Decimal = Field(default=Decimal("0"), ge=0, le=100)
    notes: str | None = Field(default=None, max_length=5000)


class _ConvertToBuyerRequest(BaseModel):
    """Payload for ``POST /{contact_id}/convert-to-buyer``."""

    model_config = ConfigDict(str_strip_whitespace=True)

    development_id: uuid.UUID
    plot_id: uuid.UUID | None = None
    notes: str | None = Field(default=None, max_length=5000)


@router.post(
    "/{contact_id}/convert-to-lead",
    summary="Convert contact to a PropDev Lead",
    description=(
        "Create a property_dev Lead row that references this Contact. "
        "The Contact picks up the ``property_dev_lead`` module tag if not "
        "already present. Returns the newly created Lead payload."
    ),
)
async def convert_contact_to_lead(
    contact_id: uuid.UUID,
    payload: _ConvertToLeadRequest,
    session: SessionDep,
    user_id: CurrentUserId,
    _perm: None = Depends(RequirePermission("contacts.update")),
) -> dict[str, Any]:
    """Materialise a PropDev Lead linked to this contact.

    Cross-module call. We import the property_dev service inline so the
    contacts module stays loadable in installs without property_dev.
    """
    contact = await _require_contact_access(session, contact_id, user_id)

    # Lazy import: property_dev is an optional module dependency from
    # the contacts module's perspective. If the install doesn't have it
    # we return 422 with a clear message rather than 500.
    try:
        from app.modules.contacts import bridge as _contacts_bridge
        from app.modules.property_dev.models import Development, Lead
    except ImportError as exc:  # pragma: no cover - install guard
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Property Development module not installed.",
        ) from exc

    # development_id is optional on a Lead, but when supplied PostgreSQL
    # enforces the FK - validate it exists rather than letting the INSERT
    # fail with an uncaught IntegrityError (500). SQLite silently accepted
    # the dangling ref; this guard makes both dialects return a 404.
    if payload.development_id is not None:
        development = await session.get(Development, payload.development_id)
        if development is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Development {payload.development_id} not found",
            )
        # IDOR guard: Development carries no tenant_id of its own - it is scoped
        # by its project's owner. contacts.update is a global role, so verify the
        # caller may access the development's project before linking a Lead into
        # it; otherwise this is a cross-tenant write and a 404-vs-201 existence
        # oracle. verify_project_access returns 404 on denial, collapsing both.
        await verify_project_access(development.project_id, str(user_id), session)

    full_name = (
        " ".join(p for p in (contact.first_name or "", contact.last_name or "") if p).strip()
        or contact.company_name
        or ""
    )

    lead = Lead(
        development_id=payload.development_id,
        tenant_id=None,  # tenant scoping is via contact_id link + RBAC
        source=payload.source,
        lead_score=payload.lead_score,
        status="new",
        full_name=full_name,
        email=(contact.primary_email or ""),
        phone=contact.primary_phone,
        language="en",
        currency="",
        notes=payload.notes,
        contact_id=contact.id,
        metadata_={},
    )
    session.add(lead)
    await session.flush()

    # Idempotently tag the contact as a property_dev_lead.
    if _contacts_bridge.PROPERTY_DEV_LEAD_TAG not in (contact.module_tags or []):
        contact.module_tags = list(contact.module_tags or []) + [_contacts_bridge.PROPERTY_DEV_LEAD_TAG]
        await session.flush()

    await session.commit()
    logger.info(
        "Contact %s converted to PropDev Lead %s by user %s",
        contact_id,
        lead.id,
        user_id,
    )
    return {
        "id": str(lead.id),
        "contact_id": str(contact.id),
        "development_id": (str(lead.development_id) if lead.development_id else None),
        "source": lead.source,
        "lead_score": float(lead.lead_score or 0),
        "status": lead.status,
        "full_name": lead.full_name,
        "email": lead.email,
    }


@router.post(
    "/{contact_id}/convert-to-buyer",
    summary="Convert contact to a PropDev Buyer",
    description=(
        "Create a property_dev Buyer row that references this Contact. "
        "The Contact picks up the ``property_dev_buyer`` module tag if "
        "not already present. Returns the newly created Buyer payload."
    ),
)
async def convert_contact_to_buyer(
    contact_id: uuid.UUID,
    payload: _ConvertToBuyerRequest,
    session: SessionDep,
    user_id: CurrentUserId,
    _perm: None = Depends(RequirePermission("contacts.update")),
) -> dict[str, Any]:
    """Materialise a PropDev Buyer linked to this contact."""
    contact = await _require_contact_access(session, contact_id, user_id)

    try:
        from app.modules.contacts import bridge as _contacts_bridge
        from app.modules.property_dev.models import Buyer, Development, Plot
    except ImportError as exc:  # pragma: no cover
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Property Development module not installed.",
        ) from exc

    # Validate FK parents up front. PostgreSQL enforces these FKs, so a
    # dangling development_id / plot_id raises an uncaught IntegrityError
    # (500). SQLite has FK enforcement off and silently accepted the
    # dangling ref. Guard here so both dialects return a clear 404.
    development = await session.get(Development, payload.development_id)
    if development is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Development {payload.development_id} not found",
        )
    # IDOR guard: gate on the development's owning project (contacts.update is a
    # global role; Development is project-scoped). Cross-tenant write + UUID
    # oracle otherwise; verify_project_access returns 404 on denial.
    await verify_project_access(development.project_id, str(user_id), session)
    if payload.plot_id is not None:
        plot = await session.get(Plot, payload.plot_id)
        if plot is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Plot {payload.plot_id} not found",
            )
        # A plot is owned via its parent development's project - verify that too
        # (covers a plot under a different development than the one supplied).
        plot_dev = await session.get(Development, plot.development_id)
        if plot_dev is not None:
            await verify_project_access(plot_dev.project_id, str(user_id), session)

    full_name = (
        " ".join(p for p in (contact.first_name or "", contact.last_name or "") if p).strip()
        or contact.company_name
        or ""
    )

    buyer = Buyer(
        development_id=payload.development_id,
        plot_id=payload.plot_id,
        full_name=full_name,
        email=(contact.primary_email or ""),
        phone=contact.primary_phone,
        language="en",
        status="lead",
        currency="",
        contact_id=contact.id,
        metadata_={"notes": payload.notes} if payload.notes else {},
    )
    session.add(buyer)
    await session.flush()

    if _contacts_bridge.PROPERTY_DEV_BUYER_TAG not in (contact.module_tags or []):
        contact.module_tags = list(contact.module_tags or []) + [_contacts_bridge.PROPERTY_DEV_BUYER_TAG]
        await session.flush()

    await session.commit()
    logger.info(
        "Contact %s converted to PropDev Buyer %s by user %s",
        contact_id,
        buyer.id,
        user_id,
    )
    return {
        "id": str(buyer.id),
        "contact_id": str(contact.id),
        "development_id": str(buyer.development_id),
        "plot_id": str(buyer.plot_id) if buyer.plot_id else None,
        "status": buyer.status,
        "full_name": buyer.full_name,
        "email": buyer.email,
    }


@router.get(
    "/{contact_id}/module-rows",
    summary="List all module rows linked to a contact",
    description=(
        "Returns every Lead / Buyer / (eventually) Broker / Vendor / "
        "Subcontractor row that references this contact. The shape is a "
        "dict keyed by module-tag name so the frontend can render each "
        "section independently."
    ),
)
async def list_contact_module_rows(
    contact_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    _perm: None = Depends(RequirePermission("contacts.read")),
) -> dict[str, Any]:
    """Return all module rows linked to a contact."""
    await _require_contact_access(session, contact_id, user_id)
    try:
        from app.modules.contacts import bridge as _contacts_bridge

        rows = await _contacts_bridge.list_module_rows_for_contact(session, contact_id)
    except ImportError:
        # PropDev not installed - return empty buckets.
        rows = {"property_dev_leads": [], "property_dev_buyers": []}
    return rows
