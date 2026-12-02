# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Document share-link service - business logic for password-protected
public share URLs.

Stateless service layer mirroring the pattern in
:mod:`app.modules.documents.service`.

Public surface:
    * :func:`create_share_link` - mint a token for a document
    * :func:`get_share_link_public` - what an unauthenticated
      recipient sees (filename + flags only - no owner / count leak)
    * :func:`access_share_link` - verify password, bump count,
      return the authenticated download URL
    * :func:`list_share_links_for_document` - owner-only inventory
    * :func:`revoke_share_link` - owner-only soft delete

All read paths treat ``revoked=True`` and ``now > expires_at`` the
same as "unknown token": 404. This keeps enumeration symmetric
(attacker cannot distinguish "wrong token" from "expired token" from
"revoked token").
"""

from __future__ import annotations

import hashlib
import logging
import secrets
import uuid
from datetime import UTC, datetime, timedelta

import bcrypt
from fastapi import HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.i18n import get_locale
from app.core.validation.messages import translate
from app.modules.documents.models import Document, DocumentFolder
from app.modules.documents.share_models import DocumentShareLink, DocumentShareLinkEvent

logger = logging.getLogger(__name__)

# Length of the URL-safe token. ``secrets.token_urlsafe(24)`` yields a
# ~32-char base64url string; long enough that brute-force enumeration of
# the search space is computationally infeasible.
_TOKEN_BYTES = 24

# bcrypt cost - matches the existing user-password rounds in
# ``app.modules.users.service.hash_password``.
_BCRYPT_ROUNDS = 12

# R7 audit: server-side fallback when the caller omits ``expires_in_days``.
# Previously a missing value meant "never expires" - a leaked URL would
# live forever absent a manual revoke call. Defaulting to 30 days caps
# the blast radius of an unrevoked leak to a single month while still
# leaving plenty of breathing room for the common "share with the GC for
# this stage of the project" use case. Callers that genuinely need
# longer can opt in explicitly (capped at 365 days by the schema).
_DEFAULT_EXPIRES_IN_DAYS = 30

SHARE_SCOPES: tuple[str, ...] = ("document", "folder", "issue_set")
#: view: read only; comment: may add a remark; respond: may answer on the record's behalf.
SHARE_PERMISSIONS: tuple[str, ...] = ("view", "comment", "respond")


def _hash_password(password: str) -> str:
    """Bcrypt-hash a share-link password."""
    salt = bcrypt.gensalt(rounds=_BCRYPT_ROUNDS)
    return bcrypt.hashpw(password.encode("utf-8"), salt).decode("utf-8")


def _verify_password(plain: str, hashed: str) -> bool:
    """Verify a recipient-supplied password against the stored hash."""
    try:
        return bcrypt.checkpw(plain.encode("utf-8"), hashed.encode("utf-8"))
    except (ValueError, TypeError):
        # Malformed hash (legacy / hand-edited row) → treat as no match
        # rather than crash the request.
        return False


def _now() -> datetime:
    """Timezone-aware "now" - used for expiry comparisons."""
    return datetime.now(tz=UTC)


def _is_expired(link: DocumentShareLink, *, at: datetime | None = None) -> bool:
    """Return True when the link has an expiry that has already passed."""
    if link.expires_at is None:
        return False
    at = at or _now()
    expires_at = link.expires_at
    # PostgreSQL stores tz-aware; SQLite returns naive UTC. Normalize both
    # sides so the comparison is safe regardless of backend.
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=UTC)
    if at.tzinfo is None:
        at = at.replace(tzinfo=UTC)
    return at >= expires_at


def _build_public_url(token: str) -> str:
    """Construct the relative public share URL recipients open.

    Returned as a path (no host) so the frontend can prepend its own
    origin. The route is mounted under ``/share/{token}`` in the SPA.
    """
    return f"/share/{token}"


async def _load_document(
    session: AsyncSession,
    document_id: uuid.UUID,
) -> Document:
    """Fetch a :class:`Document` or raise 404."""
    stmt = select(Document).where(Document.id == document_id)
    doc = (await session.execute(stmt)).scalar_one_or_none()
    if doc is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=translate("errors.document_not_found", locale=get_locale()),
        )
    return doc


async def _load_link_by_token(
    session: AsyncSession,
    token: str,
) -> DocumentShareLink | None:
    """Fetch an active share link by token, or ``None``.

    Returns ``None`` (not raising) so callers can decide whether to
    map missing/revoked/expired to 404 themselves.
    """
    stmt = select(DocumentShareLink).where(DocumentShareLink.token == token)
    return (await session.execute(stmt)).scalar_one_or_none()


async def create_share_link(
    session: AsyncSession,
    *,
    document_id: uuid.UUID | None = None,
    created_by: uuid.UUID,
    password: str | None,
    expires_in_days: int | None,
    scope: str = "document",
    permission: str = "view",
    project_id: uuid.UUID | None = None,
    folder_id: uuid.UUID | None = None,
    saved_view_id: uuid.UUID | None = None,
    filter_spec: dict | None = None,
    label: str | None = None,
) -> DocumentShareLink:
    """Mint a new share link for ``document_id``.

    The caller MUST have already verified that ``created_by`` owns
    the document's project (use
    :func:`app.dependencies.verify_project_access` in the router).

    The session is flushed but NOT committed - the surrounding
    request transaction owns the commit, matching the existing
    documents-module pattern.
    """
    if scope not in SHARE_SCOPES or permission not in SHARE_PERMISSIONS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Unknown share scope or permission"
        )
    if scope == "document":
        if document_id is None:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="document_id is required")
        # Also surfaces a clean 404 if the document was deleted after the access check.
        project_id = (await _load_document(session, document_id)).project_id
    elif scope == "folder":
        if folder_id is None:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="folder_id is required")
        project_id = (await _load_folder(session, folder_id)).project_id
    elif project_id is None:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="project_id is required")

    token = secrets.token_urlsafe(_TOKEN_BYTES)
    pw_hash: str | None = None
    if password:
        pw_hash = _hash_password(password)

    # R7 audit: never mint a never-expires link. Apply the 30-day
    # default when the caller omits ``expires_in_days`` so a leaked URL
    # is naturally bounded.
    effective_days = expires_in_days if expires_in_days is not None else _DEFAULT_EXPIRES_IN_DAYS
    expires_at: datetime = _now() + timedelta(days=effective_days)

    row = DocumentShareLink(
        document_id=document_id if scope == "document" else None,
        project_id=project_id,
        scope=scope,
        permission=permission,
        folder_id=folder_id if scope == "folder" else None,
        saved_view_id=saved_view_id,
        filter_spec=filter_spec or {},
        label=label,
        token=token,
        password_hash=pw_hash,
        expires_at=expires_at,
        created_by=created_by,
        download_count=0,
        revoked=False,
    )
    session.add(row)
    await session.flush()
    logger.info(
        "Minted %s share link (%s) for project=%s by user=%s (password=%s, expires=%s)",
        scope,
        permission,
        project_id,
        created_by,
        bool(pw_hash),
        expires_at,
    )
    return row


async def get_share_link_public(
    session: AsyncSession,
    token: str,
) -> tuple[DocumentShareLink, Document]:
    """Return the link + its document, or raise 404.

    Used by the public ``GET /share-links/{token}/`` probe. Revoked
    links 404 - expired links return normally (the caller surfaces
    ``expired=True``) so the recipient sees a useful message rather
    than a bare not-found page.
    """
    link = await _load_link_by_token(session, token)
    if link is None or link.revoked:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Share link not found",
        )
    if link.scope != "document" or link.document_id is None:
        # A folder or issue-set link has its own public routes.
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Share link not found")
    doc = await _load_document(session, link.document_id)
    return link, doc


async def access_share_link(
    session: AsyncSession,
    *,
    token: str,
    password: str | None,
    request: Request | None = None,
) -> tuple[DocumentShareLink, Document]:
    """Verify password and bump ``download_count``.

    Raises:
        HTTPException 404: link missing, revoked, or expired
        HTTPException 401: password required but absent/wrong
    """
    link = await open_link(session, token=token, password=password, scope="document", request=request)
    # Python-side increment so the returned row carries the new count.
    link.download_count = (link.download_count or 0) + 1
    session.add(link)
    await session.flush()

    doc = await _load_document(session, link.document_id)
    return link, doc


async def open_signed_share(session: AsyncSession, *, token: str, sig: str) -> tuple[DocumentShareLink, Document]:
    """The active document link behind ``token`` plus its file, when ``sig`` is a live share grant for that file.

    The unlock already counted this access, so the count is not bumped again.
    """
    link = await _load_link_by_token(session, token)
    if link is None or link.revoked or _is_expired(link) or link.scope != "document":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Share link not found")
    if not await _share_grant_ok(session, sig, link.document_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Share link not found")
    link.last_accessed_at = _now()
    return link, await _load_document(session, link.document_id)


async def open_link(
    session: AsyncSession,
    *,
    token: str,
    password: str | None,
    scope: str,
    request: Request | None = None,
) -> DocumentShareLink:
    """An active link of ``scope`` whose password matches, or 404 / 401.

    Unknown, revoked, expired and wrong-scope tokens all 404 alike. A wrong
    password is written to the link's audit log (``denied``) and committed
    before the 401 is raised, so the attempt survives the request rollback.
    """
    link = await _load_link_by_token(session, token)
    if link is None or link.revoked or _is_expired(link) or link.scope != scope:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Share link not found")
    if link.password_hash and (not password or not _verify_password(password, link.password_hash)):
        await record_event(session, link, "denied", request=request)
        await session.commit()
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid password")
    link.last_accessed_at = _now()
    return link


def _ip_hash(request: Request | None) -> str | None:
    if request is None:
        return None
    from app.core.rate_limiter import client_identifier

    return hashlib.sha256(client_identifier(request).encode("utf-8")).hexdigest()[:32]


async def record_event(
    session: AsyncSession,
    link: DocumentShareLink,
    action: str,
    *,
    request: Request | None = None,
    target_kind: str | None = None,
    target_id: str | None = None,
    guest_name: str | None = None,
    guest_email: str | None = None,
    detail: str | None = None,
) -> DocumentShareLinkEvent:
    """Append one row to a link's audit log. The client address is kept only as a hash."""
    ua = request.headers.get("user-agent") if request is not None else None
    row = DocumentShareLinkEvent(
        link_id=link.id,
        action=action,
        target_kind=target_kind,
        target_id=target_id,
        guest_name=guest_name,
        guest_email=guest_email,
        ip_hash=_ip_hash(request),
        user_agent=(ua or "")[:255] or None,
        detail=detail,
    )
    session.add(row)
    await session.flush()
    return row


async def list_link_events(
    session: AsyncSession, link_id: uuid.UUID, *, limit: int = 500
) -> list[DocumentShareLinkEvent]:
    """A link's audit log, newest first."""
    stmt = (
        select(DocumentShareLinkEvent)
        .where(DocumentShareLinkEvent.link_id == link_id)
        .order_by(DocumentShareLinkEvent.created_at.desc())
        .limit(limit)
    )
    return list((await session.execute(stmt)).scalars().all())


async def _load_folder(session: AsyncSession, folder_id: uuid.UUID) -> DocumentFolder:
    folder = await session.get(DocumentFolder, folder_id)
    if folder is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Folder not found")
    return folder


async def folder_subtree_ids(session: AsyncSession, folder_id: uuid.UUID) -> set[uuid.UUID]:
    """The folder and every folder below it, read at request time so a moved folder follows."""
    root = await _load_folder(session, folder_id)
    rows = (
        await session.execute(
            select(DocumentFolder.id, DocumentFolder.parent_id).where(DocumentFolder.project_id == root.project_id)
        )
    ).all()
    children: dict[uuid.UUID, list[uuid.UUID]] = {}
    for fid, parent in rows:
        if parent is not None:
            children.setdefault(parent, []).append(fid)
    seen = {root.id}
    stack = [root.id]
    while stack:
        for child in children.get(stack.pop(), []):
            if child not in seen:
                seen.add(child)
                stack.append(child)
    return seen


async def _subtree_documents(session: AsyncSession, project_id: uuid.UUID, folder_id: uuid.UUID) -> list[Document]:
    ids = await folder_subtree_ids(session, folder_id)
    stmt = (
        select(Document).where(Document.project_id == project_id, Document.folder_id.in_(ids)).order_by(Document.name)
    )
    docs = list((await session.execute(stmt)).scalars().all())
    return [d for d in docs if getattr(d, "is_current_revision", True) is not False]


async def readable_for(
    session: AsyncSession, project_id: uuid.UUID, user_id: object, docs: list[Document], *, org_wip: bool = True
) -> list[Document]:
    """The documents ``user_id`` may read: folder-permission grants and, with ``org_wip``, CDE org WIP."""
    from app.modules.documents.folder_permissions_service import folder_access_for, kind_and_path_for_document

    if not docs or user_id is None:
        return []
    uid = uuid.UUID(str(user_id))
    roles: dict[tuple[str, str | None], str | None] = {}
    out: list[Document] = []
    for d in docs:
        key = kind_and_path_for_document(d.category)
        if key not in roles:
            roles[key] = await folder_access_for(
                session, project_id=project_id, user_id=uid, scope_kind=key[0], scope_path=key[1]
            )
        if roles[key] is not None:
            out.append(d)
    if org_wip and out:
        from app.modules.cde.organisations import hidden_document_ids

        hidden = await hidden_document_ids(session, project_id, uid, [str(d.id) for d in out])
        out = [d for d in out if str(d.id) not in hidden]
    return out


async def assert_folder_shareable(session: AsyncSession, folder: DocumentFolder, user_id: object) -> None:
    """404 when the subtree holds a document in a restricted folder scope the sharer cannot read."""
    docs = await _subtree_documents(session, folder.project_id, folder.id)
    if len(await readable_for(session, folder.project_id, user_id, docs, org_wip=False)) < len(docs):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Folder not found")


async def folder_documents(session: AsyncSession, link: DocumentShareLink) -> list[Document]:
    """Current documents in a folder link's subtree the link's creator may still read, by name."""
    if link.folder_id is None or link.project_id is None:
        return []
    docs = await _subtree_documents(session, link.project_id, link.folder_id)
    return await readable_for(session, link.project_id, link.created_by, docs)


async def folder_document(session: AsyncSession, link: DocumentShareLink, document_id: uuid.UUID) -> Document:
    """One document a folder link covers, or 404 (also outside the subtree or beyond the creator's rights)."""
    doc = await session.get(Document, document_id)
    if (
        doc is None
        or link.folder_id is None
        or doc.project_id != link.project_id
        or doc.folder_id not in await folder_subtree_ids(session, link.folder_id)
        or not await readable_for(session, doc.project_id, link.created_by, [doc])
    ):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="File not found")
    return doc


async def open_signed_folder_file(
    session: AsyncSession, *, token: str, document_id: uuid.UUID, sig: str
) -> tuple[DocumentShareLink, Document]:
    """The active folder link behind ``token`` and one of its files, when ``sig`` is a live grant for that file."""
    link = await _load_link_by_token(session, token)
    if link is None or link.revoked or _is_expired(link) or link.scope != "folder":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Share link not found")
    if not await _share_grant_ok(session, sig, document_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Share link not found")
    link.last_accessed_at = _now()
    return link, await folder_document(session, link, document_id)


async def _share_grant_ok(session: AsyncSession, sig: str, document_id: object) -> bool:
    from app.core.signed_urls import FileRef, InvalidLink, verify_token
    from app.modules.documents.file_links import KIND
    from app.modules.file_links.service import current_nonce

    try:
        claims = verify_token(sig)
    except InvalidLink:
        return False
    return (
        claims.audience == "share_link"
        and claims.kind == KIND
        and str(claims.id) == str(document_id)
        and claims.nonce == await current_nonce(session, FileRef(claims.kind, claims.id))
    )


async def list_links_for_project(
    session: AsyncSession, project_id: uuid.UUID, *, scope: str | None = None
) -> list[DocumentShareLink]:
    """Every non-revoked link of a project, optionally of one scope, newest first."""
    stmt = select(DocumentShareLink).where(
        DocumentShareLink.project_id == project_id, DocumentShareLink.revoked.is_(False)
    )
    if scope:
        stmt = stmt.where(DocumentShareLink.scope == scope)
    return list((await session.execute(stmt.order_by(DocumentShareLink.created_at.desc()))).scalars().all())


async def revoke_link(session: AsyncSession, link: DocumentShareLink, *, request: Request | None = None) -> None:
    """Revoke a link the caller already proved access to, and log it."""
    link.revoked = True
    link.revoked_at = _now()
    session.add(link)
    await record_event(session, link, "revoked", request=request)


async def list_share_links_for_document(
    session: AsyncSession,
    document_id: uuid.UUID,
) -> list[DocumentShareLink]:
    """Return all non-revoked links for a document, newest-first.

    Owner-only - the router enforces project access before calling.
    """
    stmt = (
        select(DocumentShareLink)
        .where(
            DocumentShareLink.document_id == document_id,
            DocumentShareLink.revoked.is_(False),
        )
        .order_by(DocumentShareLink.created_at.desc())
    )
    return list((await session.execute(stmt)).scalars().all())


async def revoke_share_link(
    session: AsyncSession,
    *,
    link_id: uuid.UUID,
    document_id: uuid.UUID,
) -> None:
    """Soft-delete a link by id.

    ``document_id`` is supplied by the router (taken from the URL
    path) so we can refuse to revoke a link that does not belong to
    the document the caller already proved access to - prevents
    cross-document IDOR via a stale link id.
    """
    stmt = select(DocumentShareLink).where(DocumentShareLink.id == link_id)
    link = (await session.execute(stmt)).scalar_one_or_none()
    if link is None or link.document_id != document_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Share link not found",
        )
    await revoke_link(session, link)
    logger.info("Revoked share link %s for document=%s", link_id, document_id)
