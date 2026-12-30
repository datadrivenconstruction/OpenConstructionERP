# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Norms registry business logic: documents, clauses, import, search, applicability, links."""

from __future__ import annotations

import csv
import io
import json
import logging
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Select, String, cast, delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.events import publish_after_commit
from app.modules.norms_registry.citation import PRESETS_DIR, deep_link, format_citation
from app.modules.norms_registry.extract import extract_pages
from app.modules.norms_registry.models import (
    NormClause,
    NormClauseLink,
    NormDocument,
    NormImportDraft,
    ProjectNormSelection,
)
from app.modules.norms_registry.numbering import (
    depth_of,
    normalize_number,
    overall_confidence,
    parent_number,
    sort_key,
    split_text,
)
from app.modules.norms_registry.schemas import (
    ApplicabilityIn,
    ApplicabilityOut,
    ClauseIn,
    ClauseNode,
    ClauseOut,
    DocumentIn,
    DocumentOut,
    DocumentUpdate,
    DraftReview,
    Finding,
    ImportResult,
    LinkIn,
    LinkOut,
    PackIn,
    PresetOut,
    SearchHit,
    SearchResponse,
    SelectionOut,
    StatsOut,
    ValidationOut,
)
from app.modules.norms_registry.search import Filters, headlines, search_clause_ids, trgm_available

logger = logging.getLogger(__name__)

SOURCE = "norms_registry"
INACTIVE_PROJECT_STATUSES = frozenset({"completed", "closed", "archived", "cancelled", "canceled"})
NOT_CURRENT = ("superseded", "withdrawn")


class NormsError(Exception):
    """A domain error with an HTTP status and a stable code."""

    def __init__(self, code: str, status: int = 400) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


def _uuid(value: Any) -> uuid.UUID | None:
    if value in (None, ""):
        return None
    return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))


def _licensed(doc_licence: str, clause: ClauseIn) -> tuple[str | None, str | None]:
    """Text and summary a licence allows storing: reference keeps neither."""
    if doc_licence == "full_text":
        return clause.text, clause.summary
    if doc_licence == "summary":
        return None, clause.summary
    return None, None


def eu_members() -> set[str]:
    """Member states of the EU market from country data (for the EU norm set)."""
    path = PRESETS_DIR.parent / "supranational_markets.json"
    try:
        return set(json.loads(path.read_text(encoding="utf-8"))["markets"].get("EU", []))
    except (OSError, KeyError, ValueError):
        return set()


class NormsRegistryService:
    """Stateless service bound to one session and the caller's tenant."""

    def __init__(self, session: AsyncSession, tenant_id: str | None = None, *, is_admin: bool = False) -> None:
        self.session = session
        self.tenant_id = tenant_id
        self.is_admin = is_admin

    # ── visibility ──────────────────────────────────────────────────────────

    @property
    def visible(self):  # type: ignore[no-untyped-def]
        """Shared presets plus the caller's tenant rows."""
        if self.tenant_id is None:
            return NormDocument.tenant_id.is_(None)
        return or_(NormDocument.tenant_id.is_(None), NormDocument.tenant_id == self.tenant_id)

    async def get_document(self, document_id: uuid.UUID) -> NormDocument:
        doc = (
            await self.session.execute(select(NormDocument).where(NormDocument.id == document_id, self.visible))
        ).scalar_one_or_none()
        if doc is None:
            raise NormsError("document_not_found", 404)
        return doc

    def can_write(self, doc: NormDocument) -> bool:
        """A tenant writes its own rows; shared rows (no tenant) only a platform admin, or a single-tenant install."""
        return self.is_admin or self.tenant_id is None or doc.tenant_id == self.tenant_id

    async def get_writable_document(self, document_id: uuid.UUID) -> NormDocument:
        doc = await self.get_document(document_id)
        if not self.can_write(doc):
            raise NormsError("document_read_only", 403)
        return doc

    async def get_clause(self, clause_id: uuid.UUID) -> tuple[NormClause, NormDocument]:
        row = (
            await self.session.execute(
                select(NormClause, NormDocument)
                .join(NormDocument, NormDocument.id == NormClause.document_id)
                .where(NormClause.id == clause_id, self.visible)
            )
        ).first()
        if row is None:
            raise NormsError("clause_not_found", 404)
        return row[0], row[1]

    # ── output shaping ──────────────────────────────────────────────────────

    async def document_out(self, doc: NormDocument, clause_count: int | None = None) -> DocumentOut:
        if clause_count is None:
            clause_count = int(
                (
                    await self.session.execute(
                        select(func.count()).select_from(NormClause).where(NormClause.document_id == doc.id)
                    )
                ).scalar_one()
            )
        out = DocumentOut.model_validate(doc)
        out.is_shared = doc.tenant_id is None
        out.clause_count = clause_count
        return out

    @staticmethod
    def citation(clause: NormClause, doc: NormDocument) -> str:
        return format_citation(
            country=doc.country, code=doc.code, edition=doc.edition, number=clause.number, title=clause.title
        )

    def clause_out(self, clause: NormClause, doc: NormDocument) -> ClauseOut:
        return ClauseOut(
            id=clause.id,
            document_id=doc.id,
            parent_id=clause.parent_id,
            number=clause.number,
            title=clause.title,
            text=clause.body,
            summary=clause.summary,
            discipline=clause.discipline,
            tags=list(clause.tags or []),
            tables_refs=list(clause.tables_refs or []),
            figures_refs=list(clause.figures_refs or []),
            citation=self.citation(clause, doc),
            deep_link=deep_link(doc.id, clause.id),
            document_code=doc.code,
            document_title=doc.title,
            document_status=doc.status,
            country=doc.country,
        )

    # ── documents ───────────────────────────────────────────────────────────

    async def list_documents(
        self,
        *,
        country: str | None = None,
        status: str | None = None,
        discipline: str | None = None,
        q: str | None = None,
        limit: int = 200,
        offset: int = 0,
    ) -> tuple[list[DocumentOut], int]:
        counts = select(NormClause.document_id, func.count().label("n")).group_by(NormClause.document_id).subquery()
        stmt: Select = (
            select(NormDocument, func.coalesce(counts.c.n, 0))
            .outerjoin(counts, counts.c.document_id == NormDocument.id)
            .where(self.visible)
        )
        if country:
            stmt = stmt.where(NormDocument.country.in_([c.strip().upper() for c in country.split(",") if c.strip()]))
        if status:
            stmt = stmt.where(NormDocument.status == status)
        if discipline:
            stmt = stmt.where(cast(NormDocument.disciplines, String).like(f'%"{discipline}"%'))
        if q:
            pattern = f"%{q.strip().lower()}%"
            stmt = stmt.where(
                or_(
                    func.lower(NormDocument.code).like(pattern),
                    func.lower(NormDocument.title).like(pattern),
                    NormDocument.code.like(f"%{q.strip()}%"),
                    NormDocument.title.like(f"%{q.strip()}%"),
                )
            )
        total = int((await self.session.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one())
        rows = (
            await self.session.execute(
                stmt.order_by(NormDocument.country, NormDocument.code, NormDocument.edition).limit(limit).offset(offset)
            )
        ).all()
        return [await self.document_out(doc, int(n)) for doc, n in rows], total

    async def _create_document(
        self, data: DocumentIn, user_id: str | None, preset_key: str | None, shared: bool
    ) -> tuple[NormDocument, int]:
        doc = NormDocument(
            tenant_id=None if shared else self.tenant_id,
            country=data.country,
            jurisdiction=data.jurisdiction,
            issuing_body=data.issuing_body,
            code=data.code.strip(),
            title=data.title.strip(),
            edition=data.edition.strip(),
            effective_from=data.effective_from,
            effective_to=data.effective_to,
            status=data.status,
            language=data.language,
            licence_mode=data.licence_mode,
            licence_note=data.licence_note,
            source_url=data.source_url,
            disciplines=list(data.disciplines),
            preset_key=preset_key,
            verification=data.verification if data.verification in ("verified", "to_verify") else "verified",
            created_by=_uuid(user_id),
        )
        self.session.add(doc)
        await self.session.flush()
        created = await self._add_clauses(doc, data.clauses)
        return doc, created

    async def _add_clauses(self, doc: NormDocument, clauses: list[ClauseIn]) -> int:
        by_number: dict[str, NormClause] = {
            c.number: c
            for c in (await self.session.execute(select(NormClause).where(NormClause.document_id == doc.id))).scalars()
        }
        created = 0
        for item in sorted(clauses, key=lambda c: (depth_of(c.number), sort_key(c.number))):
            number = normalize_number(item.number)
            if not number or number in by_number:
                continue
            body, summary = _licensed(doc.licence_mode, item)
            parent = by_number.get(parent_number(number) or "")
            clause = NormClause(
                document_id=doc.id,
                parent_id=parent.id if parent else None,
                number=number,
                sort_key=sort_key(number),
                depth=depth_of(number),
                title=item.title.strip(),
                body=body,
                summary=summary,
                language=doc.language,
                tables_refs=list(item.tables_refs),
                figures_refs=list(item.figures_refs),
                tags=list(item.tags),
                discipline=item.discipline,
            )
            self.session.add(clause)
            await self.session.flush()
            by_number[number] = clause
            created += 1
        return created

    async def create_document(self, data: DocumentIn, user_id: str) -> NormDocument:
        if await self._find_document(data.code, data.edition) is not None:
            raise NormsError("document_exists", 409)
        doc, _ = await self._create_document(data, user_id, None, shared=False)
        publish_after_commit(
            self.session,
            "norms_registry.document.created",
            {"document_id": str(doc.id), "code": doc.code, "country": doc.country},
            source_module=SOURCE,
        )
        return doc

    async def _find_document(self, code: str, edition: str) -> NormDocument | None:
        return (
            await self.session.execute(
                select(NormDocument).where(
                    NormDocument.code == code.strip(), NormDocument.edition == edition.strip(), self.visible
                )
            )
        ).scalar_one_or_none()

    async def update_document(self, document_id: uuid.UUID, data: DocumentUpdate, user_id: str) -> NormDocument:
        doc = await self.get_writable_document(document_id)
        before = doc.status
        changes = data.model_dump(exclude_unset=True)
        if "superseded_by_id" in changes and changes["superseded_by_id"] is not None:
            successor = await self.get_document(changes["superseded_by_id"])
            if successor.id == doc.id:
                raise NormsError("cannot_supersede_itself")
        for key, value in changes.items():
            setattr(doc, key, value)
        if "licence_mode" in changes and doc.licence_mode != "full_text":
            await self._strip_unlicensed(doc)
        await self.session.flush()
        if doc.status != before:
            publish_after_commit(
                self.session,
                f"norms_registry.document.{doc.status}",
                {
                    "document_id": str(doc.id),
                    "code": doc.code,
                    "previous_status": before,
                    "superseded_by_id": str(doc.superseded_by_id) if doc.superseded_by_id else None,
                    "changed_by": user_id,
                },
                source_module=SOURCE,
            )
        return doc

    async def _strip_unlicensed(self, doc: NormDocument) -> None:
        for clause in (
            await self.session.execute(select(NormClause).where(NormClause.document_id == doc.id))
        ).scalars():
            clause.body = None
            if doc.licence_mode == "reference":
                clause.summary = None

    async def delete_document(self, document_id: uuid.UUID) -> None:
        doc = await self.get_writable_document(document_id)
        await self.session.delete(doc)
        await self.session.flush()

    async def clause_tree(self, document_id: uuid.UUID) -> list[ClauseNode]:
        await self.get_document(document_id)
        rows = (
            await self.session.execute(
                select(
                    NormClause.id,
                    NormClause.parent_id,
                    NormClause.number,
                    NormClause.title,
                    NormClause.depth,
                    NormClause.discipline,
                    NormClause.body.is_not(None),
                )
                .where(NormClause.document_id == document_id)
                .order_by(NormClause.sort_key)
            )
        ).all()
        return [
            ClauseNode(
                id=r[0], parent_id=r[1], number=r[2], title=r[3], depth=r[4], discipline=r[5], has_text=bool(r[6])
            )
            for r in rows
        ]

    async def add_clause(self, document_id: uuid.UUID, data: ClauseIn) -> NormClause:
        doc = await self.get_writable_document(document_id)
        number = normalize_number(data.number)
        exists = (
            await self.session.execute(
                select(NormClause.id).where(NormClause.document_id == doc.id, NormClause.number == number)
            )
        ).first()
        if exists:
            raise NormsError("clause_exists", 409)
        await self._add_clauses(doc, [data])
        return (
            await self.session.execute(
                select(NormClause).where(NormClause.document_id == doc.id, NormClause.number == number)
            )
        ).scalar_one()

    async def cite(self, clause_id: uuid.UUID) -> str:
        clause, doc = await self.get_clause(clause_id)
        return self.citation(clause, doc)

    # ── import ──────────────────────────────────────────────────────────────

    async def import_pack(
        self, pack: PackIn, user_id: str | None, *, preset_key: str | None = None, shared: bool = False
    ) -> ImportResult:
        """Create every document of a pack that is not there yet; link successors by code."""
        created_ids: list[uuid.UUID] = []
        skipped = clauses = 0
        by_code: dict[str, NormDocument] = {}
        for data in pack.documents:
            existing = await self._find_document(data.code, data.edition)
            if existing is not None:
                skipped += 1
                by_code[data.code] = existing
                if self.can_write(existing):
                    clauses += await self._add_clauses(existing, data.clauses)
                continue
            doc, n = await self._create_document(data, user_id, preset_key, shared)
            by_code[data.code] = doc
            created_ids.append(doc.id)
            clauses += n
        for data in pack.documents:
            if data.superseded_by and data.superseded_by in by_code and self.can_write(by_code[data.code]):
                by_code[data.code].superseded_by_id = by_code[data.superseded_by].id
        await self.session.flush()
        if created_ids:
            publish_after_commit(
                self.session,
                "norms_registry.pack.imported",
                {"document_ids": [str(i) for i in created_ids], "preset": preset_key, "clauses": clauses},
                source_module=SOURCE,
            )
        return ImportResult(
            documents_created=len(created_ids),
            documents_skipped=skipped,
            clauses_created=clauses,
            document_ids=created_ids,
        )

    @staticmethod
    def pack_from_csv(content: bytes, document: DocumentIn) -> PackIn:
        """One document from CSV rows ``number,title,summary,text,discipline,tags``."""
        reader = csv.DictReader(io.StringIO(content.decode("utf-8-sig", errors="replace")))
        rows = [
            ClauseIn(
                number=(row.get("number") or "").strip(),
                title=(row.get("title") or "").strip(),
                summary=(row.get("summary") or "").strip() or None,
                text=(row.get("text") or "").strip() or None,
                discipline=(row.get("discipline") or "").strip(),
                tags=[t.strip() for t in (row.get("tags") or "").split(";") if t.strip()],
            )
            for row in reader
            if (row.get("number") or "").strip()
        ]
        return PackIn(documents=[document.model_copy(update={"clauses": rows})])

    async def create_draft_from_file(
        self, payload: bytes, filename: str, document: DocumentIn, user_id: str
    ) -> NormImportDraft:
        """Split an uploaded PDF/DOCX into a reviewable draft; nothing becomes a norm yet."""
        pages = extract_pages(payload, filename)
        split = split_text(pages)
        if document.licence_mode != "full_text":
            for clause in split:
                clause.body = ""
        draft = NormImportDraft(
            tenant_id=self.tenant_id,
            source_filename=filename[:500],
            payload={
                "document": document.model_dump(mode="json", exclude={"clauses"}),
                "clauses": [c.as_dict() for c in split],
                "page_count": len(pages),
            },
            confidence=overall_confidence(split),
            engine="heuristic",
            created_by=_uuid(user_id),
        )
        self.session.add(draft)
        await self.session.flush()
        publish_after_commit(
            self.session,
            "norms_registry.import_draft.created",
            {"draft_id": str(draft.id), "clauses": len(split), "confidence": draft.confidence},
            source_module=SOURCE,
        )
        return draft

    def _draft_visible(self):  # type: ignore[no-untyped-def]
        if self.tenant_id is None:
            return NormImportDraft.tenant_id.is_(None)
        return NormImportDraft.tenant_id == self.tenant_id

    async def list_drafts(
        self, status: str | None = None, *, offset: int = 0, limit: int = 200
    ) -> tuple[list[NormImportDraft], int]:
        stmt = select(NormImportDraft).where(self._draft_visible())
        if status:
            stmt = stmt.where(NormImportDraft.status == status)
        total = (await self.session.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
        page = stmt.order_by(NormImportDraft.created_at.desc(), NormImportDraft.id).offset(offset).limit(limit)
        return list((await self.session.execute(page)).scalars()), total

    async def get_draft(self, draft_id: uuid.UUID) -> NormImportDraft:
        draft = (
            await self.session.execute(
                select(NormImportDraft).where(NormImportDraft.id == draft_id, self._draft_visible())
            )
        ).scalar_one_or_none()
        if draft is None:
            raise NormsError("draft_not_found", 404)
        return draft

    async def review_draft(self, draft_id: uuid.UUID, review: DraftReview, user_id: str) -> NormImportDraft:
        """A person accepts (with the confirmed split) or rejects the proposal."""
        draft = await self.get_draft(draft_id)
        if draft.status != "pending":
            raise NormsError("already_reviewed", 409)
        if review.decision == "accepted":
            if review.document is None:
                raw = dict(draft.payload.get("document") or {})
                raw["clauses"] = [
                    {"number": c["number"], "title": c.get("title", ""), "text": c.get("text") or None}
                    for c in draft.payload.get("clauses") or []
                ]
                document = DocumentIn.model_validate(raw)
            else:
                document = review.document
            if await self._find_document(document.code, document.edition) is not None:
                raise NormsError("document_exists", 409)
            doc, _ = await self._create_document(document, user_id, None, shared=False)
            draft.applied_record_id = str(doc.id)
        draft.status = review.decision
        draft.reviewed_by = _uuid(user_id)
        draft.reviewed_at = datetime.now(UTC).isoformat()
        draft.review_note = review.note
        await self.session.flush()
        publish_after_commit(
            self.session,
            "norms_registry.import_draft.reviewed",
            {"draft_id": str(draft.id), "decision": draft.status, "document_id": draft.applied_record_id},
            source_module=SOURCE,
        )
        return draft

    # ── presets ─────────────────────────────────────────────────────────────

    @staticmethod
    def _preset_files() -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for path in sorted(PRESETS_DIR.glob("*.json")):
            data = json.loads(path.read_text(encoding="utf-8"))
            out[str(data.get("preset") or path.stem)] = data
        return out

    async def list_presets(self) -> list[PresetOut]:
        installed = set(
            (
                await self.session.execute(
                    select(NormDocument.preset_key).where(NormDocument.preset_key.is_not(None)).distinct()
                )
            ).scalars()
        )
        return [
            PresetOut(
                key=key,
                label=str(data.get("label") or key),
                countries=list(data.get("countries") or []),
                document_count=len(data.get("documents") or []),
                clause_count=sum(len(d.get("clauses") or []) for d in data.get("documents") or []),
                licence_note=str(data.get("licence_note") or ""),
                installed=key in installed,
            )
            for key, data in self._preset_files().items()
        ]

    async def install_preset(self, key: str, user_id: str | None) -> ImportResult:
        data = self._preset_files().get(key)
        if data is None:
            raise NormsError("preset_not_found", 404)
        return await self.import_pack(PackIn.model_validate(data), user_id, preset_key=key, shared=True)

    # ── search ──────────────────────────────────────────────────────────────

    async def _languages(self) -> list[str]:
        return list(
            (await self.session.execute(select(NormDocument.language).where(self.visible).distinct())).scalars()
        )

    async def search(
        self,
        query: str,
        *,
        country: str | None = None,
        discipline: str | None = None,
        current_only: bool = False,
        language: str | None = None,
        document_ids: set[uuid.UUID] | None = None,
        k: int = 20,
    ) -> SearchResponse:
        query = (query or "").strip()
        if not query:
            return SearchResponse(query=query, items=[], total=0)
        languages = [language.lower()] if language else await self._languages()
        filters = Filters(
            visible=self.visible,
            countries=[c.strip().upper() for c in country.split(",") if c.strip()] if country else None,
            discipline=discipline or None,
            current_only=current_only,
            document_ids=document_ids,
        )
        hits = await search_clause_ids(self.session, query, languages=languages, filters=filters, k=k)
        ids = [h.clause_id for h in hits]
        marks = await headlines(self.session, ids, query, languages)
        rows = {
            c.id: (c, d)
            for c, d in (
                await self.session.execute(
                    select(NormClause, NormDocument)
                    .join(NormDocument, NormDocument.id == NormClause.document_id)
                    .where(NormClause.id.in_(ids or [uuid.UUID(int=0)]))
                )
            ).all()
        }
        items = []
        for hit in hits:
            clause, doc = rows[hit.clause_id]
            items.append(
                SearchHit(
                    clause_id=clause.id,
                    document_id=doc.id,
                    number=clause.number,
                    title=clause.title,
                    highlight=marks.get(clause.id, ""),
                    rank=round(hit.rank, 4),
                    citation=self.citation(clause, doc),
                    deep_link=deep_link(doc.id, clause.id),
                    document_code=doc.code,
                    document_title=doc.title,
                    document_status=doc.status,
                    country=doc.country,
                    discipline=clause.discipline,
                    match=hit.match,
                )
            )
        return SearchResponse(query=query, items=items, total=len(items), trigram=await trgm_available(self.session))

    async def search_norms(self, project_id: uuid.UUID, query: str, k: int = 10) -> SearchResponse:
        """Search only the norms applicable to a project (current editions first)."""
        ids = await self.applicable_document_ids(project_id)
        return await self.search(query, document_ids=ids, k=k)

    # ── applicability ───────────────────────────────────────────────────────

    async def _selections(self, project_id: uuid.UUID) -> list[ProjectNormSelection]:
        return list(
            (
                await self.session.execute(
                    select(ProjectNormSelection)
                    .where(ProjectNormSelection.project_id == project_id)
                    .order_by(ProjectNormSelection.kind, ProjectNormSelection.country)
                )
            ).scalars()
        )

    async def applicable_document_ids(self, project_id: uuid.UUID) -> set[uuid.UUID]:
        """Current documents of the selected countries/regions, plus added, minus excluded documents."""
        selections = await self._selections(project_id)
        conditions = []
        for sel in selections:
            if sel.kind == "country" and sel.country:
                cond = (NormDocument.country == sel.country) & (NormDocument.status == "current")
                if sel.jurisdiction:
                    cond = cond & or_(NormDocument.jurisdiction == "", NormDocument.jurisdiction == sel.jurisdiction)
                conditions.append(cond)
        included = {s.document_id for s in selections if s.kind == "document" and s.mode == "include" and s.document_id}
        excluded = {s.document_id for s in selections if s.kind == "document" and s.mode == "exclude" and s.document_id}
        if included:
            conditions.append(NormDocument.id.in_(included))
        if not conditions:
            return set()
        ids = set((await self.session.execute(select(NormDocument.id).where(self.visible, or_(*conditions)))).scalars())
        return ids - excluded

    async def _project(self, project_id: uuid.UUID) -> Any:
        from app.modules.projects.models import Project

        project = await self.session.get(Project, project_id)
        if project is None:
            raise NormsError("project_not_found", 404)
        return project

    async def get_applicability(self, project_id: uuid.UUID) -> ApplicabilityOut:
        project = await self._project(project_id)
        selections = await self._selections(project_id)
        ids = await self.applicable_document_ids(project_id)
        docs = []
        if ids:
            rows = (
                await self.session.execute(
                    select(NormDocument)
                    .where(NormDocument.id.in_(ids))
                    .order_by(NormDocument.country, NormDocument.code)
                )
            ).scalars()
            docs = [await self.document_out(d) for d in rows]
        country = (getattr(project, "country_code", None) or "").upper() or None
        suggested: list[str] = []
        if country:
            suggested = [country, *(["EU"] if country in eu_members() else []), "INT"]
        return ApplicabilityOut(
            project_id=project_id,
            project_country=country,
            selections=[
                SelectionOut(
                    id=s.id,
                    kind=s.kind,
                    country=s.country,
                    jurisdiction=s.jurisdiction,
                    document_id=s.document_id,
                    mode=s.mode,
                )
                for s in selections
            ],
            documents=docs,
            suggested_countries=suggested,
        )

    async def set_applicability(self, project_id: uuid.UUID, data: ApplicabilityIn, user_id: str) -> ApplicabilityOut:
        await self._project(project_id)
        for sel in data.selections:
            if sel.kind == "document":
                if sel.document_id is None:
                    raise NormsError("document_id_required")
                await self.get_document(sel.document_id)
            elif not sel.country:
                raise NormsError("country_required")
        await self.session.execute(delete(ProjectNormSelection).where(ProjectNormSelection.project_id == project_id))
        for sel in data.selections:
            self.session.add(
                ProjectNormSelection(
                    project_id=project_id,
                    kind=sel.kind,
                    country=sel.country.upper(),
                    jurisdiction=sel.jurisdiction,
                    document_id=sel.document_id,
                    mode=sel.mode if sel.kind == "document" else "include",
                    created_by=_uuid(user_id),
                )
            )
        await self.session.flush()
        publish_after_commit(
            self.session,
            "norms_registry.applicability.updated",
            {"project_id": str(project_id), "selections": len(data.selections)},
            source_module=SOURCE,
        )
        return await self.get_applicability(project_id)

    # ── links ───────────────────────────────────────────────────────────────

    async def create_link(self, data: LinkIn, user_id: str) -> LinkOut:
        clause, doc = await self.get_clause(data.clause_id)
        existing = (
            await self.session.execute(
                select(NormClauseLink).where(
                    NormClauseLink.clause_id == data.clause_id,
                    NormClauseLink.target_kind == data.target_kind,
                    NormClauseLink.target_id == data.target_id,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            return self.link_out(existing, clause, doc)
        link = NormClauseLink(
            clause_id=clause.id,
            project_id=data.project_id,
            target_kind=data.target_kind,
            target_id=data.target_id,
            relation=data.relation,
            note=data.note,
            created_by=_uuid(user_id),
        )
        self.session.add(link)
        await self.session.flush()
        publish_after_commit(
            self.session,
            "norms_registry.clause_link.created",
            {
                "link_id": str(link.id),
                "clause_id": str(clause.id),
                "citation": self.citation(clause, doc),
                "target_kind": link.target_kind,
                "target_id": str(link.target_id),
                "project_id": str(link.project_id) if link.project_id else None,
                "document_status": doc.status,
            },
            source_module=SOURCE,
        )
        return self.link_out(link, clause, doc)

    def link_out(self, link: NormClauseLink, clause: NormClause, doc: NormDocument) -> LinkOut:
        return LinkOut(
            id=link.id,
            clause_id=link.clause_id,
            target_kind=link.target_kind,
            target_id=link.target_id,
            project_id=link.project_id,
            relation=link.relation,
            note=link.note,
            clause=self.clause_out(clause, doc),
        )

    async def list_links(
        self,
        *,
        target_kind: str | None = None,
        target_id: uuid.UUID | None = None,
        project_id: uuid.UUID | None = None,
        clause_id: uuid.UUID | None = None,
        project_ids: set[uuid.UUID] | None = None,
    ) -> list[LinkOut]:
        stmt = (
            select(NormClauseLink, NormClause, NormDocument)
            .join(NormClause, NormClause.id == NormClauseLink.clause_id)
            .join(NormDocument, NormDocument.id == NormClause.document_id)
            .where(self.visible)
        )
        if target_kind:
            stmt = stmt.where(NormClauseLink.target_kind == target_kind)
        if target_id:
            stmt = stmt.where(NormClauseLink.target_id == target_id)
        if project_id:
            stmt = stmt.where(NormClauseLink.project_id == project_id)
        if clause_id:
            stmt = stmt.where(NormClauseLink.clause_id == clause_id)
        if project_ids is not None:
            stmt = stmt.where(or_(NormClauseLink.project_id.is_(None), NormClauseLink.project_id.in_(project_ids)))
        rows = (await self.session.execute(stmt.order_by(NormClauseLink.created_at).limit(1000))).all()
        return [self.link_out(link, clause, doc) for link, clause, doc in rows]

    async def get_link(self, link_id: uuid.UUID) -> NormClauseLink:
        link = await self.session.get(NormClauseLink, link_id)
        if link is None:
            raise NormsError("link_not_found", 404)
        return link

    async def delete_link(self, link_id: uuid.UUID, user_id: str) -> None:
        link = await self.get_link(link_id)
        payload = {
            "link_id": str(link.id),
            "clause_id": str(link.clause_id),
            "target_kind": link.target_kind,
            "target_id": str(link.target_id),
            "deleted_by": user_id,
        }
        await self.session.delete(link)
        await self.session.flush()
        publish_after_commit(self.session, "norms_registry.clause_link.deleted", payload, source_module=SOURCE)

    # ── validation, KPI, stats ──────────────────────────────────────────────

    async def validation_payload(self, project_id: uuid.UUID) -> dict[str, Any]:
        project = await self._project(project_id)
        selections = await self._selections(project_id)
        chosen = [s.document_id for s in selections if s.kind == "document" and s.mode == "include" and s.document_id]
        docs = (
            list((await self.session.execute(select(NormDocument).where(NormDocument.id.in_(chosen)))).scalars())
            if chosen
            else []
        )
        successors = await self._successor_labels({d.superseded_by_id for d in docs if d.superseded_by_id})
        links = await self.list_links(project_id=project_id)
        link_docs = {
            d.id: d
            for d in (
                await self.session.execute(
                    select(NormDocument).where(
                        NormDocument.id.in_({lk.clause.document_id for lk in links} or {uuid.UUID(int=0)})
                    )
                )
            ).scalars()
        }
        successors.update(
            await self._successor_labels({d.superseded_by_id for d in link_docs.values() if d.superseded_by_id})
        )
        return {
            "project": {
                "name": getattr(project, "name", ""),
                "active": (getattr(project, "status", "") or "").lower() not in INACTIVE_PROJECT_STATUSES,
            },
            "selected_documents": [
                {
                    "code": d.code,
                    "edition": d.edition,
                    "status": d.status,
                    "successor": successors.get(d.superseded_by_id) if d.superseded_by_id else None,
                }
                for d in docs
            ],
            "links": [
                {
                    "citation": lk.clause.citation,
                    "status": lk.clause.document_status,
                    "target_kind": lk.target_kind,
                    "target_id": str(lk.target_id),
                    "verification": link_docs[lk.clause.document_id].verification,
                    "successor": successors.get(link_docs[lk.clause.document_id].superseded_by_id),
                }
                for lk in links
            ],
            "documents": [
                {
                    "code": d.code,
                    "edition": d.edition,
                    "effective_from": d.effective_from,
                    "effective_to": d.effective_to,
                }
                for d in [*docs, *link_docs.values()]
            ],
        }

    async def validate_project(self, project_id: uuid.UUID) -> ValidationOut:
        """Run the ``norms_registry`` rule set over a project's selections and citations."""
        from app.core.i18n import get_locale
        from app.core.validation.engine import validation_engine

        report = await validation_engine.validate(
            data=await self.validation_payload(project_id),
            rule_sets=["norms_registry"],
            target_type="project",
            target_id=str(project_id),
            metadata={"locale": get_locale()},
        )
        findings = [
            Finding(
                rule_id=r.rule_id,
                severity=r.severity.value,
                message=r.message,
                suggestion=r.suggestion,
                element_ref=r.element_ref,
            )
            for r in report.results
            if not r.passed and not r.is_engine_error
        ]
        severities = {f.severity for f in findings}
        status = "errors" if "error" in severities else "warnings" if "warning" in severities else "passed"
        return ValidationOut(project_id=project_id, status=status, findings=findings)

    async def _successor_labels(self, ids: set[uuid.UUID | None]) -> dict[uuid.UUID, str]:
        ids = {i for i in ids if i}
        if not ids:
            return {}
        rows = (await self.session.execute(select(NormDocument).where(NormDocument.id.in_(ids)))).scalars()
        return {d.id: (f"{d.code}:{d.edition}" if d.edition and d.edition not in d.code else d.code) for d in rows}

    async def stats(self) -> StatsOut:
        docs = select(NormDocument.id).where(self.visible).subquery()

        async def scalar(stmt: Any) -> int:
            return int((await self.session.execute(stmt)).scalar_one() or 0)

        return StatsOut(
            documents=await scalar(select(func.count()).select_from(docs)),
            clauses=await scalar(
                select(func.count()).select_from(NormClause).where(NormClause.document_id.in_(select(docs.c.id)))
            ),
            countries=await scalar(select(func.count(func.distinct(NormDocument.country))).where(self.visible)),
            superseded=await scalar(
                select(func.count()).select_from(NormDocument).where(self.visible, NormDocument.status.in_(NOT_CURRENT))
            ),
            links=await scalar(select(func.count()).select_from(NormClauseLink)),
            pending_drafts=await scalar(
                select(func.count())
                .select_from(NormImportDraft)
                .where(self._draft_visible(), NormImportDraft.status == "pending")
            ),
        )


async def superseded_reference_count(
    session: AsyncSession,
    project_id: uuid.UUID | None = None,
    allowed_project_ids: set[uuid.UUID] | None = None,
) -> tuple[int, dict[str, int]]:
    """Clause links plus explicit selections that point at a superseded or withdrawn norm.

    Shared by the ``norm_superseded_references`` KPI; ``allowed_project_ids``
    ``None`` means unrestricted (admin), an empty set means nothing visible.
    """

    def scoped(stmt: Any, column: Any) -> Any:
        if project_id is not None:
            stmt = stmt.where(column == project_id)
        if allowed_project_ids is not None:
            stmt = stmt.where(column.in_(allowed_project_ids or {uuid.UUID(int=0)}))
        return stmt

    links = scoped(
        select(func.count())
        .select_from(NormClauseLink)
        .join(NormClause, NormClause.id == NormClauseLink.clause_id)
        .join(NormDocument, NormDocument.id == NormClause.document_id)
        .where(NormDocument.status.in_(NOT_CURRENT), NormClauseLink.project_id.is_not(None)),
        NormClauseLink.project_id,
    )
    selections = scoped(
        select(func.count())
        .select_from(ProjectNormSelection)
        .join(NormDocument, NormDocument.id == ProjectNormSelection.document_id)
        .where(
            NormDocument.status.in_(NOT_CURRENT),
            ProjectNormSelection.kind == "document",
            ProjectNormSelection.mode == "include",
        ),
        ProjectNormSelection.project_id,
    )
    n_links = int((await session.execute(links)).scalar_one() or 0)
    n_sel = int((await session.execute(selections)).scalar_one() or 0)
    return n_links + n_sel, {"clause_links": n_links, "applicable_documents": n_sel}


__all__ = ["NormsError", "NormsRegistryService", "eu_members", "superseded_reference_count"]
