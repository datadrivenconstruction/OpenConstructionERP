# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Boot-path data repairs owned by the documents module.

Imported by :func:`app.core.data_repairs.discover_data_repairs`, which is what
makes the registration below take effect.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import text

from app.core.data_repairs import DataRepair, register_data_repair

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


async def _run_share_link_project(session: AsyncSession) -> int:
    """Stamp each legacy document link with its document's project; idempotent (only NULL rows)."""
    result = await session.execute(
        text(
            "UPDATE oe_documents_share_link SET project_id = ("
            "SELECT d.project_id FROM oe_documents_document d WHERE d.id = oe_documents_share_link.document_id) "
            "WHERE project_id IS NULL AND document_id IS NOT NULL AND EXISTS ("
            "SELECT 1 FROM oe_documents_document d WHERE d.id = oe_documents_share_link.document_id "
            "AND d.project_id IS NOT NULL)"
        )
    )
    return int(result.rowcount or 0)


#: Nature ``always_wrong``: a link to a document always belonged to that document's
#: project; the NULL only means the column arrived after the row, so filling it changes no history.
DOCUMENTS_SHARE_LINK_PROJECT = register_data_repair(
    DataRepair(
        repair_id="documents_share_link_project",
        revision="cde_n4_issues_register",
        summary="Record the project on document share links created before links carried one",
        run=_run_share_link_project,
        nature="always_wrong",
    )
)
