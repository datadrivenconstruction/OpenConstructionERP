# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Stable integration points for other modules. Import from here, not from the service.

``cite(session, clause_id) -> str``
    The citation of one clause in its country's convention, e.g.
    ``EN 1992-1-1:2004, clause 4.4`` or ``СП 63.13330.2018, п. 10.3``.

``search_norms(session, project_id, query, k=10) -> list[dict]``
    Ranked clauses among the norms applicable to the project. Each item has
    ``clause_id, document_id, number, title, citation, deep_link, highlight,
    document_status, rank``.

``link_clause(session, clause_id, target_kind, target_id, project_id=None, user_id=None)``
    Record that a record cites a clause (NCR, inspection, instruction,
    requirement, compliance rule, ...). Idempotent.

``clause_links(session, target_kind, target_id) -> list[dict]``
    The clauses a record cites, with citations and deep links.

Known ``target_kind`` values: ``ncr``, ``inspection``, ``instruction``,
``requirement``, ``requirement_set``, ``compliance_rule``, ``rfi``,
``submittal``, ``task``, ``document``. Any lowercase kind is accepted, so a
later module needs no change here.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.norms_registry.schemas import LinkIn
from app.modules.norms_registry.service import NormsRegistryService


async def cite(session: AsyncSession, clause_id: uuid.UUID, *, tenant_id: str | None = None) -> str:
    """Citation string of a clause."""
    return await NormsRegistryService(session, tenant_id).cite(clause_id)


async def search_norms(
    session: AsyncSession, project_id: uuid.UUID, query: str, k: int = 10, *, tenant_id: str | None = None
) -> list[dict[str, Any]]:
    """Ranked clauses from the project's applicable norms."""
    result = await NormsRegistryService(session, tenant_id).search_norms(project_id, query, k)
    return [hit.model_dump(mode="json") for hit in result.items]


async def link_clause(
    session: AsyncSession,
    clause_id: uuid.UUID,
    target_kind: str,
    target_id: uuid.UUID,
    *,
    project_id: uuid.UUID | None = None,
    user_id: str | None = None,
    tenant_id: str | None = None,
) -> dict[str, Any]:
    """Link a clause to a record; returns the link with its citation."""
    link = await NormsRegistryService(session, tenant_id).create_link(
        LinkIn(clause_id=clause_id, target_kind=target_kind, target_id=target_id, project_id=project_id),
        user_id or "",
    )
    return link.model_dump(mode="json")


async def clause_links(
    session: AsyncSession, target_kind: str, target_id: uuid.UUID, *, tenant_id: str | None = None
) -> list[dict[str, Any]]:
    """Clauses a record cites."""
    links = await NormsRegistryService(session, tenant_id).list_links(target_kind=target_kind, target_id=target_id)
    return [link.model_dump(mode="json") for link in links]


__all__ = ["cite", "clause_links", "link_clause", "search_norms"]
