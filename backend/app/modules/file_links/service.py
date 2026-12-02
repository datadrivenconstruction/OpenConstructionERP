# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Signed file links: mint, redeem, revoke.

``signed_url`` is the one way any module hands out a download link for a file, on the
local backend and on S3 alike. Every link points at ``/api/v1/file-links/d/<token>``;
that endpoint checks the token, the file's nonce and one-time use, writes an audit row
and then streams the local file or redirects to a 60 second S3 presigned URL. Raw S3
URLs are never handed out, so every download stays revocable and audited.
"""

from __future__ import annotations

import logging
import mimetypes
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import audit_log
from app.core.events import publish_after_commit
from app.core.signed_urls import (
    FileRef,
    InvalidLink,
    LinkClaims,
    ResolvedFile,
    get_file_resolver,
    register_file_resolver,
    sign_token,
    verify_token,
)
from app.modules.file_links.models import FileLinkNonce, FileLinkUse

logger = logging.getLogger(__name__)

DOWNLOAD_PATH = "/api/v1/file-links/d/"
S3_REDIRECT_TTL_SECONDS = 60
# Share-link grants are only good on the share link's own route, which re-checks the link is live.
REDEEM_REFUSED_AUDIENCES = frozenset({"share_link"})


@dataclass(frozen=True)
class SignedLink:
    """A minted link: a same-origin ``url`` (absolute when asked) and its expiry."""

    url: str
    token: str
    expires_at: datetime
    one_time: bool


class LinkRefused(Exception):
    """Redeeming failed; ``reason`` goes to the audit log, never to the caller."""

    def __init__(self, reason: str, status: int = 404) -> None:
        super().__init__(reason)
        self.reason = reason
        self.status = status


async def _storage_resolver(_session: Any, key: str) -> ResolvedFile | None:
    """``storage`` kind: the id is a key in the configured storage backend."""
    from app.core.storage import get_storage_backend

    if not key or ".." in key.split("/"):
        return None
    if not await get_storage_backend().exists(key):
        return None
    name = key.rsplit("/", 1)[-1]
    return ResolvedFile(
        filename=name,
        media_type=mimetypes.guess_type(name)[0] or "application/octet-stream",
        storage_key=key,
    )


register_file_resolver("storage", _storage_resolver)


def _as_ref(file: FileRef | tuple[str, Any]) -> FileRef:
    return file if isinstance(file, FileRef) else FileRef(kind=str(file[0]), id=str(file[1]))


async def current_nonce(session: AsyncSession, file: FileRef) -> str:
    """The file's revocation nonce ("" until the first revoke)."""
    row = await session.execute(
        select(FileLinkNonce.nonce).where(FileLinkNonce.file_kind == file.kind, FileLinkNonce.file_id == file.id)
    )
    return row.scalar_one_or_none() or ""


async def signed_url(
    session: AsyncSession,
    file: FileRef | tuple[str, Any],
    *,
    expires_in: int | None = None,
    disposition: str = "attachment",
    audience: str = "internal",
    one_time: bool = False,
    absolute: bool = False,
) -> SignedLink:
    """Mint a signed, expiring link for ``file``.

    The caller has already decided that the requester may read the file; this only
    packages that decision. ``absolute`` prefixes the public frontend URL (emails).
    """
    ref = _as_ref(file)
    if get_file_resolver(ref.kind) is None:
        raise ValueError(f"No file resolver registered for kind {ref.kind!r}")
    await _validate_mint(audience=audience, disposition=disposition, expires_in=expires_in, one_time=one_time)
    token, claims = sign_token(
        ref,
        nonce=await current_nonce(session, ref),
        expires_in=expires_in,
        disposition=disposition,
        audience=audience,
        one_time=one_time,
    )
    url = f"{DOWNLOAD_PATH}{token}"
    if absolute:
        from app.config import get_settings

        url = f"{get_settings().resolved_frontend_url}{url}"
    return SignedLink(
        url=url, token=token, expires_at=datetime.fromtimestamp(claims.expires_at, UTC), one_time=one_time
    )


async def _validate_mint(**snapshot: Any) -> None:
    """Run the ``file_links`` rule set; an ERROR refuses the mint, a WARNING is logged."""
    from app.core.validation.engine import Severity, validation_engine
    from app.modules.file_links.validators import RULE_SET, register_file_links_rules

    register_file_links_rules()
    report = await validation_engine.validate(data=snapshot, rule_sets=[RULE_SET], target_type="file_link")
    for r in report.results:
        if r.passed:
            continue
        if r.severity == Severity.ERROR:
            raise ValueError(r.message)
        logger.info("file link validation warning %s: %s", r.rule_id, r.message)


async def revoke(session: AsyncSession, file: FileRef | tuple[str, Any], *, actor_id: str | None) -> None:
    """Rotate the file's nonce: every link minted before stops working."""
    ref = _as_ref(file)
    nonce = secrets.token_urlsafe(12)
    stmt = pg_insert(FileLinkNonce).values(file_kind=ref.kind, file_id=ref.id, nonce=nonce, rotated_by=actor_id)
    stmt = stmt.on_conflict_do_update(
        constraint="uq_file_links_nonce_file", set_={"nonce": nonce, "rotated_by": actor_id}
    )
    await session.execute(stmt)
    await audit_log(
        session,
        action="file_link.revoke",
        entity_type=ref.kind,
        entity_id=ref.id,
        user_id=actor_id,
        details={"source": "file_links"},
    )
    publish_after_commit(
        session,
        "file_links.link.revoked",
        {"file_kind": ref.kind, "file_id": ref.id, "actor_id": actor_id},
        source_module="oe_file_links",
    )


async def redeem(
    session: AsyncSession, token: str, *, ip_address: str | None = None
) -> tuple[LinkClaims, ResolvedFile]:
    """Validate ``token`` and return what to serve; every refusal is audited and raises ``LinkRefused``."""
    try:
        claims = verify_token(token)
    except InvalidLink as exc:
        status = 410 if str(exc) == "expired" else 404
        await _audit_refusal(session, None, str(exc), ip_address)
        raise LinkRefused(str(exc), status) from exc
    if claims.audience in REDEEM_REFUSED_AUDIENCES:
        await _audit_refusal(session, claims, "wrong_audience", ip_address)
        raise LinkRefused("wrong_audience", 404)
    ref = FileRef(claims.kind, claims.id)
    if claims.nonce != await current_nonce(session, ref):
        await _audit_refusal(session, claims, "revoked", ip_address)
        raise LinkRefused("revoked", 410)
    resolver = get_file_resolver(claims.kind)
    resolved = await resolver(session, claims.id) if resolver else None
    if resolved is None:
        await _audit_refusal(session, claims, "file_missing", ip_address)
        raise LinkRefused("file_missing", 404)
    if claims.jti:
        stmt = (
            pg_insert(FileLinkUse)
            .values(
                jti=claims.jti,
                file_kind=claims.kind,
                file_id=claims.id,
                audience=claims.audience,
                expires_at=datetime.fromtimestamp(claims.expires_at, UTC),
            )
            .on_conflict_do_nothing(index_elements=["jti"])
            .returning(FileLinkUse.id)
        )
        if (await session.execute(stmt)).scalar_one_or_none() is None:
            await _audit_refusal(session, claims, "already_used", ip_address)
            raise LinkRefused("already_used", 410)
    await audit_log(
        session,
        action="file_link.download",
        entity_type=claims.kind,
        entity_id=claims.id,
        ip_address=ip_address,
        details={"audience": claims.audience, "one_time": bool(claims.jti), "kid": claims.kid},
    )
    return claims, resolved


async def _audit_refusal(session: AsyncSession, claims: LinkClaims | None, reason: str, ip: str | None) -> None:
    await audit_log(
        session,
        action="file_link.refused",
        entity_type=claims.kind if claims else "file_link",
        entity_id=claims.id if claims else None,
        ip_address=ip,
        details={"reason": reason, "audience": claims.audience if claims else None},
    )
