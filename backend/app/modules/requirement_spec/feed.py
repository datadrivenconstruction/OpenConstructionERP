# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
"""Cursor-based change feed of released specifications and verifications (#603).

External PDM/ERP/BI systems poll it to learn what changed since their last call. Read-only and
content-light: an entry names the record and its hash, the full snapshot stays behind the release route.
The cursor is the (timestamp, id) of the last entry returned, so rows sharing a timestamp are neither
skipped nor repeated.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.requirement_spec.models import Article, Release, Verification

MAX_LIMIT = 500
KINDS = ("release", "verification")


class BadCursor(ValueError):
    pass


def encode_cursor(at: datetime, row_id: uuid.UUID) -> str:
    return f"{at.astimezone(UTC).isoformat()}|{row_id}"


def decode_cursor(cursor: str | None) -> tuple[datetime, uuid.UUID] | None:
    if not cursor:
        return None
    try:
        raw_at, raw_id = cursor.split("|", 1)
        at = datetime.fromisoformat(raw_at)
        return (at if at.tzinfo else at.replace(tzinfo=UTC)), uuid.UUID(raw_id)
    except ValueError as exc:
        raise BadCursor(cursor) from exc


def _after(col_at: Any, col_id: Any, pos: tuple[datetime, uuid.UUID] | None) -> Any:
    if pos is None:
        return None
    at, rid = pos
    return or_(col_at > at, and_(col_at == at, col_id > rid))


async def change_feed(
    session: AsyncSession,
    project_id: uuid.UUID,
    cursor: str | None = None,
    limit: int = 100,
    kinds: tuple[str, ...] = KINDS,
) -> dict[str, Any]:
    """Entries after ``cursor`` in time order; ``next_cursor`` is the one to send next, ``has_more`` says whether to."""
    pos = decode_cursor(cursor)
    limit = max(1, min(limit, MAX_LIMIT))
    entries: list[tuple[datetime, uuid.UUID, dict[str, Any]]] = []
    if "release" in kinds:
        stmt = (
            select(Release, Article.code)
            .join(Article, Article.id == Release.article_id)
            .where(Release.project_id == project_id)
            .order_by(Release.released_at, Release.id)
            .limit(limit + 1)
        )
        cond = _after(Release.released_at, Release.id, pos)
        if cond is not None:
            stmt = stmt.where(cond)
        for rel, code in (await session.execute(stmt)).all():
            entries.append(
                (
                    rel.released_at,
                    rel.id,
                    {
                        "kind": "release",
                        "id": str(rel.id),
                        "at": rel.released_at.isoformat(),
                        "article_id": str(rel.article_id),
                        "article_code": code,
                        "version_no": rel.version_no,
                        "status": rel.status,
                        "snapshot_hash": rel.snapshot_hash,
                    },
                )
            )
    if "verification" in kinds:
        stmt = (
            select(Verification, Article.code)
            .join(Article, Article.id == Verification.article_id)
            .where(Verification.project_id == project_id)
            .order_by(Verification.verified_at, Verification.id)
            .limit(limit + 1)
        )
        cond = _after(Verification.verified_at, Verification.id, pos)
        if cond is not None:
            stmt = stmt.where(cond)
        for ver, code in (await session.execute(stmt)).all():
            entries.append(
                (
                    ver.verified_at,
                    ver.id,
                    {
                        "kind": "verification",
                        "id": str(ver.id),
                        "at": ver.verified_at.isoformat(),
                        "article_id": str(ver.article_id),
                        "article_code": code,
                        "requirement_id": str(ver.requirement_id),
                        "release_id": str(ver.release_id) if ver.release_id else None,
                        "outcome": ver.outcome,
                    },
                )
            )
    entries.sort(key=lambda e: (e[0], e[1]))
    page = entries[:limit]
    last = page[-1] if page else None
    return {
        "items": [e[2] for e in page],
        "next_cursor": encode_cursor(last[0], last[1]) if last else cursor,
        "has_more": len(entries) > limit,
    }
