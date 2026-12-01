# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Issue anchor data access.

This module owns no table: anchors live on the records of their owning modules.
Every read here reaches another module behind a lazy import and degrades to
"nothing found" when that module is not installed.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.issue_anchors.sources import AnchorSource

logger = logging.getLogger(__name__)


def _uuid(value: Any) -> uuid.UUID | None:  # noqa: ANN401 - any id spelling
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError):
        return None


class IssueAnchorRepository:
    """Cross-module reads for anchor resolution and overlays."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # -- Documents ---------------------------------------------------------

    async def document(self, document_id: Any) -> Any | None:  # noqa: ANN401
        """The Documents-hub row, or ``None``."""
        doc_uuid = _uuid(document_id)
        if doc_uuid is None:
            return None
        try:
            from app.modules.documents.models import Document
        except Exception:  # noqa: BLE001 - documents module optional
            return None
        return await self.session.get(Document, doc_uuid)

    async def chain_members(self, document: Any) -> list[Any]:  # noqa: ANN401
        """Every revision of the document's chain, oldest first (just the document when unknown)."""
        try:
            from app.modules.documents import revisions

            members = await revisions.chain_members(self.session, document)
        except Exception:  # noqa: BLE001 - fail soft
            logger.debug("issue_anchors: chain lookup failed", exc_info=True)
            members = []
        return members or [document]

    async def current_revision(self, document: Any) -> Any | None:  # noqa: ANN401
        """The current revision of the document's chain."""
        try:
            from app.modules.documents import revisions

            return await revisions.current_revision(self.session, document)
        except Exception:  # noqa: BLE001 - fail soft
            return None

    async def file_version_exists(self, version_id: Any, project_id: str) -> bool:  # noqa: ANN401
        """Whether the file version row still exists in the project."""
        vid = _uuid(version_id)
        if vid is None:
            return False
        try:
            from app.modules.file_versions.models import FileVersion
        except Exception:  # noqa: BLE001 - module optional: nothing to check against
            return True
        row = await self.session.get(FileVersion, vid)
        return row is not None and str(row.project_id) == str(project_id)

    async def current_file_version_id(self, project_id: Any, document_id: str) -> str | None:  # noqa: ANN401
        """Current file version of a document's version chain, or ``None``."""
        try:
            from app.modules.file_versions.repository import FileVersionRepository

            repo = FileVersionRepository(self.session)
            seeds = await repo.list_for_file_id(str(document_id), "document")
            if not seeds:
                return None
            chain = await repo.list_chain(
                project_id=seeds[0].project_id,
                file_kind=seeds[0].file_kind,
                canonical_name=seeds[0].canonical_name,
            )
            current = next((r for r in chain if r.is_current), None)
            return str(current.id) if current else None
        except Exception:  # noqa: BLE001 - best effort, NULL means "current"
            logger.debug("issue_anchors: file version lookup failed", exc_info=True)
            return None

    async def alignment(
        self,
        project_id: Any,  # noqa: ANN401
        old_document_id: str,
        new_document_id: str,
    ) -> tuple[list[float], float, float] | None:
        """Affine alignment ``(matrix, page_width, page_height)`` of the latest compare old -> new."""
        try:
            from app.modules.drawing_compare.models import DrawingComparison
        except Exception:  # noqa: BLE001 - drawing compare optional
            return None
        stmt = (
            select(DrawingComparison)
            .where(
                DrawingComparison.project_id == project_id,
                DrawingComparison.source_kind == "pdf",
                DrawingComparison.old_ref_id == old_document_id,
                DrawingComparison.new_ref_id == new_document_id,
            )
            .order_by(DrawingComparison.created_at.desc())
            .limit(1)
        )
        cmp = (await self.session.execute(stmt)).scalars().first()
        if cmp is None or not cmp.page_width or not cmp.page_height:
            return None
        matrix = (cmp.alignment or {}).get("matrix")
        if not isinstance(matrix, list) or len(matrix) != 6:
            return None
        try:
            values = [float(v) for v in matrix]
        except (TypeError, ValueError):
            return None
        return values, float(cmp.page_width), float(cmp.page_height)

    # -- Markups -----------------------------------------------------------

    async def markup(self, markup_id: Any) -> Any | None:  # noqa: ANN401
        """The markup row, or ``None``."""
        mid = _uuid(markup_id)
        if mid is None:
            return None
        try:
            from app.modules.markups.models import Markup
        except Exception:  # noqa: BLE001 - markups optional
            return None
        return await self.session.get(Markup, mid)

    # -- BIM ---------------------------------------------------------------

    async def bim_model(self, model_id: Any) -> Any | None:  # noqa: ANN401
        """The BIM model row, or ``None``."""
        mid = _uuid(model_id)
        if mid is None:
            return None
        try:
            from app.modules.bim_hub.models import BIMModel
        except Exception:  # noqa: BLE001 - bim hub optional
            return None
        return await self.session.get(BIMModel, mid)

    async def elements_by_stable_id(self, model_id: Any, stable_ids: list[str]) -> dict[str, Any]:  # noqa: ANN401
        """Elements of a model keyed by stable id (only those that exist)."""
        if not stable_ids:
            return {}
        try:
            from app.modules.bim_hub.models import BIMElement
        except Exception:  # noqa: BLE001
            return {}
        out: dict[str, Any] = {}
        for start in range(0, len(stable_ids), 500):
            chunk = stable_ids[start : start + 500]
            stmt = select(BIMElement).where(BIMElement.model_id == model_id, BIMElement.stable_id.in_(chunk))
            for el in (await self.session.execute(stmt)).scalars().all():
                out[str(el.stable_id)] = el
        return out

    async def first_viewpoints(self, topic_ids: list[Any]) -> dict[Any, Any]:
        """First viewpoint of each BCF topic."""
        try:
            from app.modules.bcf.models import BCFViewpoint
        except Exception:  # noqa: BLE001
            return {}
        stmt = (
            select(BCFViewpoint)
            .where(BCFViewpoint.topic_id.in_(topic_ids))
            .order_by(BCFViewpoint.topic_id, BCFViewpoint.vp_index)
        )
        out: dict[Any, Any] = {}
        for vp in (await self.session.execute(stmt)).scalars().all():
            out.setdefault(vp.topic_id, vp)
        return out

    # -- Anchored records --------------------------------------------------

    async def search_records(
        self,
        source: AnchorSource,
        project_id: Any,  # noqa: ANN401 - UUID column
        query: str | None,
        limit: int,
    ) -> list[Any]:
        """Records of ``source`` in a project whose title matches ``query``, newest first."""
        model = source.model()
        if model is None:
            return []
        stmt = select(model).where(model.project_id == project_id)
        if query:
            stmt = stmt.where(getattr(model, source.title_attr).ilike(f"%{query}%"))
        if hasattr(model, "created_at"):
            stmt = stmt.order_by(model.created_at.desc())
        try:
            return list((await self.session.execute(stmt.limit(limit))).scalars().all())
        except Exception:  # noqa: BLE001 - table absent on a partial install
            logger.debug("issue_anchors: %s search failed", source.kind, exc_info=True)
            return []

    async def rows_on_documents(self, source: AnchorSource, project_id: Any, document_ids: list[str]) -> list[Any]:  # noqa: ANN401
        """Records of ``source`` pinned to any of ``document_ids`` (indexed column)."""
        model = source.model()
        if model is None or not document_ids or source.document_column is None:
            return []
        column = getattr(model, source.document_column)
        stmt = select(model).where(model.project_id == project_id, column.in_(document_ids))
        try:
            return list((await self.session.execute(stmt)).scalars().all())
        except Exception:  # noqa: BLE001 - table absent on a partial install
            logger.debug("issue_anchors: %s sheet read failed", source.kind, exc_info=True)
            return []

    async def rows_with_model_anchor(self, source: AnchorSource, project_id: Any, model_id: str) -> list[Any]:  # noqa: ANN401
        """Records of ``source`` in the project that may carry a model anchor for ``model_id``.

        The JSON is filtered in Python by the caller: anchors are few per
        project, and JSON path predicates differ between dialects.
        """
        model = source.model()
        if model is None:
            return []
        stmt = select(model).where(model.project_id == project_id)
        if source.kind == "bcf":
            stmt = stmt.where(model.bim_model_id == model_id)
        else:
            stmt = stmt.where(getattr(model, source.anchor_store).is_not(None))
        try:
            return list((await self.session.execute(stmt)).scalars().all())
        except Exception:  # noqa: BLE001
            logger.debug("issue_anchors: %s model read failed", source.kind, exc_info=True)
            return []
