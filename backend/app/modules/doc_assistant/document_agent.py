# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Document agent: one contract, specification or RFI read closely, every statement cited.

Three things, all on top of :mod:`units` and enforced by :mod:`citations`:

* **analyze** - clause extraction and risk flags (no language model needed);
* **ask** - a question about one document, answered only with sentences that cite page and
  paragraph (or table cell); with a language model configured its claims must name a unit and
  carry a verbatim quote that is found there, otherwise the extractive answer is used;
* a refusal (``status="refused"``) when nothing citable answers the question.

Access follows the project assistant: the caller's project access is checked by the router,
documents need ``documents.read`` and respect confidentiality, RFIs need ``rfi.read``.
"""

from __future__ import annotations

import logging
import re
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.doc_assistant.citations import UnitIndex, enforce
from app.modules.doc_assistant.clauses import THRESHOLDS, extract_clauses, not_found, risk_flags
from app.modules.doc_assistant.core import BM25Index, confidence_of, supports_answer, tokenize
from app.modules.doc_assistant.sources import _CATEGORY_KIND, can_read, can_read_classified, document_link
from app.modules.doc_assistant.units import Unit, as_passages, document_units, record_units

logger = logging.getLogger(__name__)

ASK_K = 6
ASK_MIN_CONFIDENCE = 0.5
MAX_LIST = 300
_AGENT_SYSTEM = (
    "You answer a question about ONE construction document using ONLY the numbered units provided. Each unit "
    "has a locator. Return JSON: "
    '{"claims": [{"text": "...", "unit": 3, "quote": "..."}]}. '
    "Each claim is one factual sentence in the language given as LOCALE; unit is the number of the unit that "
    "states it; quote is copied verbatim from that unit, in its original language. A claim without a unit and "
    'a verbatim quote is discarded. If the units do not answer the question, return {"claims": []}.'
)


class DocumentAgentError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


class DocumentAgent:
    def __init__(self, session: AsyncSession, llm: Any = None) -> None:
        self.session = session
        self._llm = llm

    # ── sources ────────────────────────────────────────────────────────────

    async def list_sources(self, project_id: uuid.UUID, user_id: uuid.UUID, role: str) -> list[dict[str, Any]]:
        """Documents with extracted text and RFIs the caller may read."""
        out: list[dict[str, Any]] = []
        if can_read(role, "documents.read"):
            from app.modules.documents.models import Document
            from app.modules.file_search.models import FileSearchIndex

            rows = (
                (
                    await self.session.execute(
                        select(FileSearchIndex.file_id).where(
                            FileSearchIndex.project_id == project_id, FileSearchIndex.file_kind == "document"
                        )
                    )
                )
                .scalars()
                .all()
            )
            ids = []
            for raw in rows:
                try:
                    ids.append(uuid.UUID(str(raw)))
                except (TypeError, ValueError):
                    continue
            if ids:
                docs = (
                    (await self.session.execute(select(Document).where(Document.id.in_(ids[:MAX_LIST]))))
                    .scalars()
                    .all()
                )
                for d in docs:
                    if d.project_id != project_id or not can_read_classified(
                        role, d.security_classification, d.uploaded_by or "", str(user_id)
                    ):
                        continue
                    out.append(
                        {
                            "kind": "document",
                            "id": str(d.id),
                            "title": d.name,
                            "category": _CATEGORY_KIND.get((d.category or "").lower(), "document"),
                            "revision": d.revision_code or (f"v{d.version}" if d.version else None),
                        }
                    )
        if can_read(role, "rfi.read"):
            from app.modules.rfi.models import RFI

            for r in (
                await self.session.execute(select(RFI).where(RFI.project_id == project_id).limit(MAX_LIST))
            ).scalars():
                out.append(
                    {
                        "kind": "rfi",
                        "id": str(r.id),
                        "title": f"{r.rfi_number} {r.subject}",
                        "category": "rfi",
                        "revision": None,
                    }
                )
        order = {"contract": 0, "specification": 1, "document": 2, "drawing": 3, "rfi": 4}
        out.sort(key=lambda s: (order.get(s["category"], 5), s["title"].lower()))
        return out

    async def load(
        self, project_id: uuid.UUID, user_id: uuid.UUID, role: str, kind: str, source_id: uuid.UUID
    ) -> tuple[dict[str, Any], list[Unit]]:
        """The source descriptor and its units, after the read checks."""
        if kind == "document":
            if not can_read(role, "documents.read"):
                raise DocumentAgentError(403, "forbidden", "You cannot read documents.")
            from app.modules.documents.models import Document
            from app.modules.file_search.models import FileSearchIndex

            doc = await self.session.get(Document, source_id)
            # Missing, foreign and confidential-to-someone-else all read as not found.
            if (
                doc is None
                or doc.project_id != project_id
                or not can_read_classified(role, doc.security_classification, doc.uploaded_by or "", str(user_id))
            ):
                raise DocumentAgentError(404, "not_found", "Document not found.")
            index = (
                (await self.session.execute(select(FileSearchIndex).where(FileSearchIndex.file_id == str(doc.id))))
                .scalars()
                .first()
            )
            text = (index.content_text if index else "") or ""
            source = {
                "source_kind": "document",
                "source_id": str(doc.id),
                "title": doc.name,
                "revision": doc.revision_code or (f"v{doc.version}" if doc.version else None),
                "link": document_link(str(doc.id), None),
            }
            return source, document_units(text)
        if kind == "rfi":
            if not can_read(role, "rfi.read"):
                raise DocumentAgentError(403, "forbidden", "You cannot read RFIs.")
            from app.modules.rfi.models import RFI

            rfi = await self.session.get(RFI, source_id)
            if rfi is None or rfi.project_id != project_id:
                raise DocumentAgentError(404, "not_found", "RFI not found.")
            source = {
                "source_kind": "rfi",
                "source_id": str(rfi.id),
                "title": f"{rfi.rfi_number} {rfi.subject}",
                "revision": None,
                "link": f"/rfi/{rfi.id}",
            }
            return source, record_units([("question", rfi.question or ""), ("response", rfi.official_response or "")])
        raise DocumentAgentError(422, "unknown_kind", "kind must be 'document' or 'rfi'.")

    # ── analyze ────────────────────────────────────────────────────────────

    async def analyze(
        self, project_id: uuid.UUID, user_id: uuid.UUID, role: str, kind: str, source_id: uuid.UUID
    ) -> dict[str, Any]:
        source, units = await self.load(project_id, user_id, role, kind, source_id)
        if not units:
            return {
                "source": source,
                "status": "no_text",
                "units": 0,
                "clauses": [],
                "flags": [],
                "not_found": [],
                "dropped": 0,
            }
        index = UnitIndex(units)
        cite_src = {"source_kind": source["source_kind"], "source_id": source["source_id"]}
        clauses, dropped_c = enforce(extract_clauses(units), index, source=cite_src)
        flags, dropped_f = enforce(risk_flags(clauses), index, source=cite_src)
        return {
            "source": source,
            "status": "ok",
            "units": len(units),
            "pages": len({u.page for u in units if u.page is not None}),
            "clauses": clauses,
            "flags": flags,
            "not_found": not_found(clauses),
            "thresholds": THRESHOLDS,
            "dropped": len(dropped_c) + len(dropped_f),
        }

    # ── ask ────────────────────────────────────────────────────────────────

    async def ask(
        self,
        project_id: uuid.UUID,
        user_id: uuid.UUID,
        role: str,
        kind: str,
        source_id: uuid.UUID,
        question: str,
        *,
        locale: str = "en",
        use_ai: bool = True,
    ) -> dict[str, Any]:
        source, units = await self.load(project_id, user_id, role, kind, source_id)
        question = (question or "").strip()
        base = {"source": source, "question": question, "claims": [], "dropped": [], "mode": "none", "confidence": 0.0}
        if not units:
            return {**base, "status": "refused", "reason": "no_text"}
        passages = as_passages(
            units,
            source_kind=source["source_kind"],
            source_id=source["source_id"],
            title=source["title"],
            link=source["link"],
        )
        hits = BM25Index(passages).search(question, k=ASK_K)
        confidence = confidence_of(hits)
        base["confidence"] = confidence
        if not hits or confidence < ASK_MIN_CONFIDENCE:
            return {**base, "status": "refused", "reason": "not_in_document"}
        index = UnitIndex(units)
        cite_src = {"source_kind": source["source_kind"], "source_id": source["source_id"]}
        raw: list[dict[str, Any]] = []
        mode = "extractive"
        llm = None
        if use_ai:
            from app.modules.doc_assistant.service import resolve_llm

            llm = self._llm or await resolve_llm(self.session, user_id)
        if llm is not None:
            try:
                raw = await self._llm_claims(llm, question, hits, locale)
                mode = "generated"
            except Exception:  # noqa: BLE001 - fall back to extractive
                logger.info("Document agent generation failed; using extractive answer", exc_info=True)
                raw = []
        kept, dropped = enforce(raw, index, source=cite_src) if raw else ([], [])
        if not kept:
            mode = "extractive"
            kept, dropped2 = enforce(_extractive(question, hits), index, source=cite_src)
            dropped += dropped2
        if not kept:
            return {**base, "status": "refused", "reason": "no_citation", "dropped": dropped}
        return {**base, "status": "answered", "mode": mode, "claims": kept, "dropped": dropped}

    async def _llm_claims(self, llm: Any, question: str, hits: list[Any], locale: str) -> list[dict[str, Any]]:
        from app.modules.doc_assistant.service import _json

        lines = [f"LOCALE: {locale}", f"QUESTION: {question}", ""]
        for i, h in enumerate(hits, start=1):
            unit: Unit = h.passage.meta["unit"]
            lines.append(f"[{i}] ({unit.label}) {h.passage.text[:1500]}")
        text, _ = await llm(_AGENT_SYSTEM, "\n".join(lines))
        data = _json(text)
        out = []
        for c in (data or {}).get("claims", []) if isinstance(data, dict) else []:
            if not isinstance(c, dict):
                continue
            try:
                n = int(str(c.get("unit")).strip("[] "))
            except (TypeError, ValueError):
                n = 0
            unit = hits[n - 1].passage.meta["unit"] if 1 <= n <= len(hits) else None
            citations = [{**unit.locator, "quote": str(c.get("quote") or "")}] if unit is not None else []
            out.append({"text": str(c.get("text") or "").strip(), "citations": citations})
        return [c for c in out if c["text"]]


def _sentences(text: str) -> list[str]:
    return [p.strip() for p in re.split(r"(?<=[.!?;])\s+", text) if len(p.strip()) > 8]


def _extractive(question: str, hits: list[Any], max_claims: int = 3) -> list[dict[str, Any]]:
    """The best sentence of each strong unit, quoted verbatim with its locator."""
    terms = set(tokenize(question))
    claims = []
    for hit in hits:
        if len(claims) >= max_claims or not supports_answer(hit, hits[0]):
            continue
        unit: Unit = hit.passage.meta["unit"]
        best = max(_sentences(unit.text) or [unit.text[:400]], key=lambda s: (len(terms & set(tokenize(s))), -len(s)))
        if not terms & set(tokenize(best)):
            continue
        claims.append({"text": best, "citations": [{**unit.locator, "quote": best}]})
    return claims
