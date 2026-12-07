# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Where a number came from: the origin record stamped on agent proposals and the records they produce.

An origin is ``{actor, method, confidence, evidence[], reviewed}``:

* ``actor`` says who made it (an agent behind a named token, a person, the system);
* ``method`` how (a vision read of a sheet, a BIM quantity, a price match, ...);
* ``evidence`` the sources it rests on, each a reference a person can open: a region of a
  sheet, a quoted line of sheet text, a bill position, a measurement, a cost item, a model
  element, a document;
* ``reviewed`` stays empty until a person approves or rejects it.

Evidence is checked against the project when the proposal is made (:func:`verify_evidence`).
A reference to something that does not exist in the project is refused; a quote that is not
in the sheet's extracted text is accepted but marked ``unverified`` so the reviewer sees it.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.erp_chat.actions.review_stamp import stamp_reviewed

ActorKind = Literal["human", "agent", "system"]
Method = Literal[
    "manual_draw",
    "vector_snap",
    "plan_read",
    "text_extract",
    "bim_quantity",
    "price_match",
    "rule_inference",
    "import",
    "agent_estimate",
]
EvidenceKind = Literal[
    "sheet_region", "sheet_text", "measurement", "boq_position", "cost_item", "bim_element", "document"
]
METHODS: tuple[str, ...] = (
    "manual_draw",
    "vector_snap",
    "plan_read",
    "text_extract",
    "bim_quantity",
    "price_match",
    "rule_inference",
    "import",
    "agent_estimate",
)
EVIDENCE_KINDS: tuple[str, ...] = (
    "sheet_region",
    "sheet_text",
    "measurement",
    "boq_position",
    "cost_item",
    "bim_element",
    "document",
)
DEFAULT_METHOD = "agent_estimate"
MAX_EVIDENCE = 12


class EvidenceRef(BaseModel):
    """One source a proposal rests on. ``id`` is a record id; sheet kinds also carry a page."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    kind: EvidenceKind
    id: str = Field(min_length=1, max_length=64, description="Record id (sheet kinds: the takeoff document id).")
    page: int | None = Field(default=None, ge=1, description="1-based sheet page.")
    bbox: list[float] | None = Field(
        default=None, min_length=4, max_length=4, description="x0, y0, x1, y1 on the page."
    )
    quote: str | None = Field(default=None, max_length=300, description="The exact words or figure read.")
    value: str | None = Field(default=None, max_length=40, description="The number this source gives, as written.")
    unit: str | None = Field(default=None, max_length=20)

    @field_validator("value", mode="before")
    @classmethod
    def _stringify_value(cls, v: Any) -> Any:
        return None if v is None else str(v)


class Actor(BaseModel):
    """Who made the change."""

    kind: ActorKind
    user_id: str | None = None
    token_id: str | None = None
    token_prefix: str | None = None
    role: str | None = None
    client: str | None = None


class Reviewed(BaseModel):
    """A person's decision, set when the proposal is applied or rejected."""

    by: str
    at: str
    decision: Literal["approved", "rejected"]
    note: str | None = None


class Origin(BaseModel):
    """The whole record."""

    actor: Actor
    method: str = DEFAULT_METHOD
    confidence: float | None = Field(default=None, ge=0, le=1)
    evidence: list[dict[str, Any]] = Field(default_factory=list, max_length=MAX_EVIDENCE)
    reviewed: Reviewed | None = None
    grounding: dict[str, Any] | None = None

    def dump(self) -> dict[str, Any]:
        """JSON-ready dict, ``None`` members dropped."""
        return self.model_dump(mode="json", exclude_none=True)


def payload_hash(tool_name: str, args: dict[str, Any]) -> str:
    """Stable fingerprint of a proposal's arguments, for the idempotency check (key order irrelevant)."""
    body = {k: v for k, v in args.items() if k != "idempotency_key"}
    raw = json.dumps([tool_name, body], sort_keys=True, ensure_ascii=False, default=str, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


@dataclass
class EvidenceCheck:
    """The outcome of resolving one reference."""

    ref: EvidenceRef
    status: Literal["verified", "unverified", "missing"]
    label: str | None = None
    url: str | None = None
    number: Decimal | None = None
    detail: str | None = None

    def public(self) -> dict[str, Any]:
        """What a reviewer sees next to the proposal."""
        out: dict[str, Any] = {
            **self.ref.model_dump(mode="json", exclude_none=True),
            "status": self.status,
        }
        if self.label:
            out["label"] = self.label
        if self.url:
            out["url"] = self.url
        if self.detail:
            out["detail"] = self.detail
        return out


def sheet_url(document_id: str, page: int | None, measurement_id: str | None = None) -> str:
    """Deep link the takeoff viewer opens at the right sheet and page."""
    url = f"/takeoff?tab=measurements&doc={document_id}&page={page or 1}"
    return f"{url}&measurementId={measurement_id}" if measurement_id else url


def _num(value: Any) -> Decimal | None:
    try:
        return Decimal(str(value).replace(",", ".").strip())
    except (InvalidOperation, ValueError, AttributeError):
        return None


def _normal_text(text: str) -> str:
    return " ".join(text.split()).casefold()


async def verify_evidence(session: AsyncSession, project_id: uuid.UUID, refs: list[EvidenceRef]) -> list[EvidenceCheck]:
    """Resolve each reference inside ``project_id``. Never raises for a missing record: it reports ``missing``."""
    return [await _verify_one(session, project_id, ref) for ref in refs]


def _uuid_or_none(raw: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(raw)
    except (ValueError, AttributeError, TypeError):
        return None


async def _verify_one(session: AsyncSession, project_id: uuid.UUID, ref: EvidenceRef) -> EvidenceCheck:
    rid = _uuid_or_none(ref.id)
    if rid is None:
        return EvidenceCheck(ref, "missing", detail="not a record id")
    if ref.kind in ("sheet_region", "sheet_text"):
        return await _verify_sheet(session, project_id, rid, ref)
    if ref.kind == "measurement":
        from app.modules.takeoff.models import TakeoffMeasurement

        row = await session.get(TakeoffMeasurement, rid)
        if row is None or row.project_id != project_id:
            return EvidenceCheck(ref, "missing", detail="measurement not in this project")
        label = f"{row.group_name} - {row.type} p.{row.page}"
        return EvidenceCheck(
            ref,
            "verified",
            label=label,
            url=sheet_url(str(row.document_id), row.page, str(row.id)) if row.document_id else None,
            number=_num(row.measurement_value),
        )
    if ref.kind == "boq_position":
        from app.modules.boq.models import BOQ, Position

        pos = await session.get(Position, rid)
        boq = await session.get(BOQ, pos.boq_id) if pos is not None else None
        if pos is None or boq is None or boq.project_id != project_id:
            return EvidenceCheck(ref, "missing", detail="position not in this project")
        return EvidenceCheck(
            ref,
            "verified",
            label=f"{pos.ordinal} {pos.description[:60]}".strip(),
            url=f"/boq/{boq.id}?highlight={pos.id}",
            number=_num(pos.quantity),
        )
    if ref.kind == "cost_item":
        from app.modules.costs.models import CostItem

        item = await session.get(CostItem, rid)
        if item is None:
            return EvidenceCheck(ref, "missing", detail="cost item not found")
        return EvidenceCheck(
            ref,
            "verified",
            label=f"{item.code} {item.description[:60]}".strip(),
            url=f"/costs?item={item.id}",
            number=_num(item.rate),
        )
    if ref.kind == "bim_element":
        from app.modules.bim_hub.models import BIMElement, BIMModel

        el = await session.get(BIMElement, rid)
        model = await session.get(BIMModel, el.model_id) if el is not None else None
        if el is None or model is None or model.project_id != project_id:
            return EvidenceCheck(ref, "missing", detail="element not in this project")
        return EvidenceCheck(
            ref,
            "verified",
            label=f"{el.element_type or 'element'} {el.name or el.stable_id}"[:80],
            url=f"/bim/{model.id}?element={el.id}",
        )
    if ref.kind == "document":
        from app.modules.documents.models import Document

        doc = await session.get(Document, rid)
        if doc is None or doc.project_id != project_id:
            return EvidenceCheck(ref, "missing", detail="document not in this project")
        return EvidenceCheck(
            ref, "verified", label=str(getattr(doc, "name", "") or ref.id), url=f"/documents?doc={doc.id}"
        )
    return EvidenceCheck(ref, "missing", detail="unknown kind")


async def _verify_sheet(
    session: AsyncSession, project_id: uuid.UUID, rid: uuid.UUID, ref: EvidenceRef
) -> EvidenceCheck:
    from app.modules.takeoff.models import TakeoffDocument

    doc = await session.get(TakeoffDocument, rid)
    if doc is None or doc.project_id != project_id:
        return EvidenceCheck(ref, "missing", detail="sheet not in this project")
    page = ref.page or 1
    pages = int(doc.pages or 0)
    if pages and page > pages:
        return EvidenceCheck(ref, "missing", detail=f"page {page} is beyond the sheet's {pages} pages")
    label = f"{doc.filename} p.{page}"
    url = sheet_url(str(doc.id), page)
    if ref.kind == "sheet_text" and ref.quote:
        haystack = _normal_text(doc.extracted_text or "")
        if _normal_text(ref.quote) in haystack:
            return EvidenceCheck(ref, "verified", label=label, url=url, number=_num(ref.value))
        return EvidenceCheck(
            ref, "unverified", label=label, url=url, number=_num(ref.value), detail="quote not found in the sheet text"
        )
    return EvidenceCheck(ref, "verified", label=label, url=url, number=_num(ref.value))


__all__ = ["stamp_reviewed"]
