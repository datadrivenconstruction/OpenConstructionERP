# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Drawing excerpts of a tender package: which drawing page explains which lines.

A package is sent out with project documents. An excerpt narrows one of them
to a page and names the lines of the package it explains, so a bidder opening
"Hardscape" finds the paving plan, not forty sheets. Excerpts live in the
package metadata (``drawing_excerpts``); the document stays in Documents and
is attached to the package by the same call.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.tendering.models import TenderPackage
from app.modules.tendering.schemas import PackageExcerpt

META_KEY = "drawing_excerpts"

RULE_EXCERPT_LINES_IN_SCOPE = "tendering.excerpt.lines_in_scope"
RULE_EXCERPT_DOCUMENT_PRESENT = "tendering.excerpt.document_present"


def normalise(items: Iterable[PackageExcerpt]) -> list[dict[str, Any]]:
    """Stored form: ids as text, one entry per (document, page, label), line ids de-duplicated."""
    out: dict[tuple[str, int | None, str], dict[str, Any]] = {}
    for item in items:
        key = (str(item.document_id), item.page, item.label)
        entry = out.setdefault(
            key,
            {"document_id": key[0], "page": item.page, "label": item.label, "position_ids": []},
        )
        for pid in item.position_ids:
            if str(pid) not in entry["position_ids"]:
                entry["position_ids"].append(str(pid))
    return list(out.values())


def documents_missing(entries: list[dict[str, Any]], known_ids: set[str]) -> list[dict[str, str]]:
    """Findings for excerpts that name a document the project does not hold."""
    return [
        {"rule_id": RULE_EXCERPT_DOCUMENT_PRESENT, "document_id": e["document_id"]}
        for e in entries
        if e["document_id"] not in known_ids
    ]


def lines_outside_scope(entries: list[dict[str, Any]], scope_ids: set[str]) -> list[dict[str, str]]:
    """Findings for excerpt lines that are not lines of the package; an empty scope is the whole bill."""
    if not scope_ids:
        return []
    return [
        {"rule_id": RULE_EXCERPT_LINES_IN_SCOPE, "document_id": e["document_id"], "position_id": pid}
        for e in entries
        for pid in e["position_ids"]
        if pid not in scope_ids
    ]


def read_excerpts(metadata: Any) -> list[dict[str, Any]]:
    """The stored excerpts of a package, tolerant of a missing or damaged entry."""
    raw = metadata.get(META_KEY) if isinstance(metadata, dict) else None
    return [e for e in raw if isinstance(e, dict) and e.get("document_id")] if isinstance(raw, list) else []


class ExcerptService:
    """Reads and replaces the excerpts of a package."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def set_excerpts(
        self, package: TenderPackage, items: Iterable[PackageExcerpt], actor_id: str | None
    ) -> list[dict[str, Any]]:
        """Replace the package's excerpts; each document is attached to the package when it is not yet.

        Raises:
            HTTPException 404: a document that is not one of the package's project.
            HTTPException 422: an excerpt names a line the package does not hold.
        """
        from app.modules.tendering.award_exchange import AwardExchangeService
        from app.modules.tendering.repository import TenderingRepository
        from app.modules.tendering.service import _scope_position_ids

        entries = normalise(items)
        meta = dict(package.metadata_ or {})
        from app.modules.tendering.validators import excerpt_findings

        problems = await excerpt_findings(entries, set(_scope_position_ids(meta)))
        if problems:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail={"code": "excerpt_lines_out_of_scope", "findings": problems[:20]},
            )
        doc_ids = list(dict.fromkeys(uuid.UUID(e["document_id"]) for e in entries))
        if doc_ids:
            await AwardExchangeService(self.session).attach_documents(package, doc_ids, actor_id)
        meta[META_KEY] = entries
        await TenderingRepository(self.session).update_package_fields(package.id, metadata_=meta)
        package.metadata_ = meta
        return entries
