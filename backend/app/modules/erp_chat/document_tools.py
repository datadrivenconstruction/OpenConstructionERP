# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Read tools of the document chat: grounded answers with citations, bid gaps, quantity explanations.

None of these writes. They return results in the chat's renderer shape; a result
that carries sources puts them in ``data["citations"]`` (see ``schemas.Citation``),
which the stream forwards as a ``citations`` event so the viewer can highlight the
cited page, element or cell. When nothing supports an answer the result says so
plainly and tells the model to say it does not know.
"""

from __future__ import annotations

import logging
import re
import uuid
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.erp_chat.schemas import Citation

logger = logging.getLogger(__name__)

NO_SOURCE_HINT = (
    "No source in the project's documents supports an answer. Tell the user you do not know and say what "
    "was searched; do not answer from memory."
)

_AREA_TO_SQM = Decimal("0.09290304")  # one square foot in square metres


def citation(**kwargs: Any) -> dict[str, Any]:
    """A validated citation as a plain dict (``None`` fields dropped)."""
    return Citation(**kwargs).model_dump(exclude_none=True)


def _uuid(raw: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(raw))
    except (ValueError, TypeError):
        return None


def _dec(raw: Any) -> Decimal | None:
    try:
        value = Decimal(str(raw).replace(",", "").strip())
    except (InvalidOperation, ValueError):
        return None
    return value if value.is_finite() else None


def _denied() -> dict[str, Any]:
    from app.modules.erp_chat.tools import _auth_error

    return _auth_error("Project not found or not accessible")


# ── ask_documents ───────────────────────────────────────────────────────────

_KIND_TO_CITATION = {"drawing": "page", "specification": "page", "document": "page"}


def _passage_citation(c: dict[str, Any]) -> dict[str, Any]:
    ref = c.get("document_id") or c.get("source_id") or ""
    page = c.get("page")
    return citation(
        kind=_KIND_TO_CITATION.get(str(c.get("source_kind")), "page") if page else "cell",
        ref=f"{c.get('source_kind') or 'document'}:{ref}",
        page=int(page) if page else None,
        cell=str(c.get("section") or c.get("passage_id") or "") if not page else None,
        quote=str(c.get("snippet") or "")[:400],
        title=c.get("title"),
        deep_link=c.get("deep_link") or None,
    )


async def handle_ask_documents(session: AsyncSession, args: dict[str, Any], user_id: str) -> dict[str, Any]:
    """Answer a question from the project's documents, with page citations or an honest "not found"."""
    from app.modules.doc_assistant.service import DocAssistantService
    from app.modules.erp_chat.actions.base import ActionContext
    from app.modules.erp_chat.tools import ToolAuthError, _auth_error, _parse_str, _parse_uuid, _require_project_access

    try:
        pid = _parse_uuid(args.get("project_id"), "project_id")
        question = _parse_str(args.get("question"), "question", required=True, max_length=1000) or ""
        await _require_project_access(session, pid, user_id)
    except ToolAuthError as exc:
        return _auth_error(str(exc))
    kinds = args.get("kinds")
    wanted = {str(k) for k in kinds} if isinstance(kinds, list) and kinds else None
    ctx = await ActionContext.load(session, user_id)
    try:
        # Extractive and verified: the answer is built from the retrieved passages themselves,
        # so a citation always names text that exists.
        result = await DocAssistantService(session).ask(
            project_id=pid,
            user_id=ctx.user_id,
            role=ctx.role,
            question=question,
            kinds=wanted,
            use_ai=False,
        )
    except Exception:
        logger.exception("ask_documents failed")
        return {"renderer": "error", "data": {"error": "ask_documents failed"}, "summary": "Document search failed."}
    cites = [_passage_citation(c) for c in result.get("citations", [])]
    if result.get("status") != "answered" or not cites:
        nearest = [_passage_citation(c) for c in result.get("nearest", [])]
        return {
            "renderer": "document_answer",
            "data": {
                "status": "not_found",
                "searched_passages": result.get("searched_passages", 0),
                "nearest": nearest,
                "citations": [],
            },
            "summary": f"{NO_SOURCE_HINT} Searched {result.get('searched_passages', 0)} passages.",
        }
    return {
        "renderer": "document_answer",
        "data": {
            "status": "answered",
            "answer": result.get("answer", ""),
            "confidence": result.get("confidence"),
            "citations": cites,
        },
        "summary": (
            f"{result.get('answer', '')}\nSources: "
            + "; ".join(f"[{i}] {c.get('title') or c['ref']} p.{c.get('page', '-')}" for i, c in enumerate(cites, 1))
            + ". Cite them; confidence is "
            + str(result.get("confidence"))
            + "."
        ),
    }


# ── bid_find_gaps ───────────────────────────────────────────────────────────

_GAP_STATUSES = {"excluded", "clarification_needed"}


async def handle_bid_find_gaps(session: AsyncSession, args: dict[str, Any], user_id: str) -> dict[str, Any]:
    """Which bidder left out which line of a bid package, optionally narrowed to a scope word."""
    from app.modules.bid_management.models import (
        Bidder,
        BidInvitation,
        BidPackage,
        BidPackageLineItem,
        BidSubmission,
        BidSubmissionLine,
    )
    from app.modules.erp_chat.tools import ToolAuthError, _auth_error, _require_project_access

    package_id = _uuid(args.get("package_id"))
    package = await session.get(BidPackage, package_id) if package_id else None
    if package is None:
        return _denied()
    try:
        await _require_project_access(session, package.project_id, user_id)
    except ToolAuthError as exc:
        return _auth_error(str(exc))
    query = str(args.get("query") or "").strip().casefold()

    lines = (
        (await session.execute(select(BidPackageLineItem).where(BidPackageLineItem.package_id == package.id)))
        .scalars()
        .all()
    )
    if query:
        lines = [ln for ln in lines if query in f"{ln.code} {ln.description}".casefold()]
    received = (
        await session.execute(
            select(BidSubmission, Bidder)
            .join(BidInvitation, BidInvitation.id == BidSubmission.invitation_id)
            .join(Bidder, Bidder.id == BidSubmission.bidder_id)
            .where(BidInvitation.package_id == package.id)
        )
    ).all()
    # The bid analytics rule: a withdrawn or invalid bid is out of the comparison.
    submissions = [(s, b) for s, b in received if s.is_valid]
    excluded = len(received) - len(submissions)
    left_out = f" {excluded} withdrawn or invalid bid(s) are left out." if excluded else ""
    if not submissions:
        return {
            "renderer": "bid_gaps",
            "data": {
                "status": "no_valid_submissions" if received else "no_submissions",
                "gaps": [],
                "citations": [],
                "excluded_submissions": excluded,
            },
            "summary": "No valid bid is in for this package, so there is nothing to compare." + left_out,
        }
    gaps: list[dict[str, Any]] = []
    cites: list[dict[str, Any]] = []
    for submission, bidder in submissions:
        priced = {
            row.line_item_id: row
            for row in (
                await session.execute(select(BidSubmissionLine).where(BidSubmissionLine.submission_id == submission.id))
            )
            .scalars()
            .all()
        }
        for line in lines:
            row = priced.get(line.id)
            amount = _dec(row.total_price) if row is not None else None
            if row is None:
                reason = "no_price_line"
            elif row.inclusion_status in _GAP_STATUSES:
                reason = row.inclusion_status
            elif line.is_mandatory and (amount is None or amount == 0) and not (_dec(row.unit_price) or 0):
                reason = "zero_or_empty_price"
            else:
                continue
            gaps.append(
                {
                    "bidder": bidder.company_name,
                    "submission_id": str(submission.id),
                    "line_item_id": str(line.id),
                    "line_code": line.code,
                    "description": (line.description or "")[:200],
                    "reason": reason,
                    "mandatory": bool(line.is_mandatory),
                }
            )
            cites.append(
                citation(
                    kind="cell",
                    ref=f"bid_package:{package.id}",
                    cell=f"{bidder.company_name}!{line.code or line.id}",
                    quote=(line.description or "")[:200],
                    title=package.title or package.code,
                )
            )
    by_bidder: dict[str, int] = {}
    for gap in gaps:
        by_bidder[gap["bidder"]] = by_bidder.get(gap["bidder"], 0) + 1
    summary = (
        "No gaps found" + (f" for '{query}'" if query else "") + f" across {len(submissions)} submissions."
        if not gaps
        else f"{len(gaps)} gaps across {len(by_bidder)} bidders: "
        + ", ".join(f"{name} ({n})" for name, n in sorted(by_bidder.items(), key=lambda kv: -kv[1]))
        + ". Each gap is cited; offer to raise a clarification, nothing was changed."
    ) + left_out
    return {
        "renderer": "bid_gaps",
        "data": {
            "status": "ok",
            "gaps": gaps[:200],
            "total_gaps": len(gaps),
            "by_bidder": by_bidder,
            "submissions_compared": len(submissions),
            "excluded_submissions": excluded,
            "citations": cites[:200],
        },
        "summary": summary,
    }


# ── takeoff_explain_quantity ────────────────────────────────────────────────

_NUMBER_WITH_UNIT = re.compile(
    r"(?P<num>\d{1,3}(?:[ ,]\d{3})*(?:\.\d+)?|\d+(?:\.\d+)?)\s*(?P<unit>sq\.?\s*ft|sf|ft2|ft²|m2|m²|sqm|sq\.?\s*m)\b",
    re.IGNORECASE,
)


def _page_text(doc: Any, page: int) -> str:
    for entry in doc.page_data or []:
        if isinstance(entry, dict) and int(entry.get("page", 0) or 0) == page:
            return str(entry.get("text") or "")
    return ""


def explain_difference(measured: Decimal, expected: Decimal, unit: str) -> list[dict[str, Any]]:
    """Hypotheses that would turn ``measured`` into ``expected``, each with its factor, best first.

    Pure arithmetic over the two numbers: a wrong scale shows up as a linear factor (its square root
    for an area), a unit slip as the ft2/m2 factor, a missed or extra deduction as the plain difference.
    """
    if measured <= 0 or expected <= 0:
        return []
    ratio = expected / measured
    out: list[dict[str, Any]] = []
    area = unit.lower() in {"m2", "sqm", "sf", "sqft", "ft2"}
    linear = ratio.sqrt() if area else ratio
    out.append(
        {
            "cause": "scale",
            "factor": float(linear),
            "detail": "A drawing scale off by this linear factor would give the stated value.",
            "fits": abs(linear - 1) <= Decimal("0.02") or abs(linear - Decimal("2")) <= Decimal("0.02"),
        }
    )
    if area:
        for name, factor in (("ft2_to_m2", _AREA_TO_SQM), ("m2_to_ft2", 1 / _AREA_TO_SQM)):
            out.append(
                {
                    "cause": "unit",
                    "factor": float(factor),
                    "detail": name,
                    "fits": abs(ratio / factor - 1) <= Decimal("0.02"),
                }
            )
    out.append(
        {
            "cause": "deduction_or_missing_area",
            "difference": float(expected - measured),
            "detail": "A void or an uncounted area of this size would explain the gap.",
            "fits": False,
        }
    )
    out.sort(key=lambda h: (not h.get("fits"), abs(h.get("factor", 1.0) - 1.0) if "factor" in h else 9))
    return out


async def handle_takeoff_explain_quantity(session: AsyncSession, args: dict[str, Any], user_id: str) -> dict[str, Any]:
    """Compare a measured quantity with the number the drawing states, re-check the scale, and explain."""
    from app.modules.erp_chat.tools import ToolAuthError, _auth_error, _require_project_access
    from app.modules.takeoff.models import TakeoffDocument, TakeoffMeasurement

    doc_id = _uuid(args.get("document_id"))
    doc = await session.get(TakeoffDocument, doc_id) if doc_id else None
    if doc is None or not doc.project_id:
        return _denied()
    try:
        await _require_project_access(session, doc.project_id, user_id)
    except ToolAuthError as exc:
        return _auth_error(str(exc))
    page = int(args.get("page") or 1)
    expected = _dec(args.get("expected_value"))
    measurement = None
    mid = _uuid(args.get("measurement_id"))
    if mid is not None:
        measurement = await session.get(TakeoffMeasurement, mid)
        if measurement is not None and str(measurement.document_id) != str(doc.id):
            measurement = None
    else:
        label = str(args.get("label") or "").strip().casefold()
        rows = (
            (
                await session.execute(
                    select(TakeoffMeasurement).where(
                        TakeoffMeasurement.document_id == str(doc.id),
                        TakeoffMeasurement.page == page,
                        TakeoffMeasurement.type == "area",
                    )
                )
            )
            .scalars()
            .all()
        )
        named = [m for m in rows if label and label in f"{m.annotation or ''} {m.group_name or ''}".casefold()]
        pool = named or rows
        if pool and expected is not None:
            # The shape whose value is closest to the stated number is the one being asked about.
            pool.sort(key=lambda m: abs((_dec(m.measurement_value) or Decimal(0)) - expected))
        measurement = pool[0] if pool else None
    if measurement is None or measurement.measurement_value is None:
        return {
            "renderer": "quantity_explanation",
            "data": {"status": "no_measurement", "citations": []},
            "summary": "There is no matching measurement on this page, so there is nothing to compare. Say so.",
        }
    measured = _dec(measurement.measurement_value) or Decimal(0)
    unit = measurement.measurement_unit or str(args.get("unit") or "")

    text = _page_text(doc, page)
    annotations = [
        {"value": float(v), "unit": m.group("unit"), "quote": text[max(0, m.start() - 40) : m.end() + 40].strip()}
        for m in _NUMBER_WITH_UNIT.finditer(text)
        if (v := _dec(re.sub(r"[ ,]", "", m.group("num")))) is not None
    ][:20]
    stated = expected
    if stated is None and annotations:
        stated = min((Decimal(str(a["value"])) for a in annotations), key=lambda v: abs(v - measured))
    cites = [
        citation(kind="page", ref=f"pdf:{doc.id}", page=page, quote=a["quote"], title=doc.filename)
        for a in annotations
        if stated is not None and abs(Decimal(str(a["value"])) - stated) <= Decimal("0.5")
    ][:3]
    cites.append(
        citation(
            kind="shape",
            ref=f"pdf:{doc.id}",
            page=page,
            element_id=str(measurement.id),
            quote=measurement.annotation or "",
        )
    )

    from app.modules.erp_chat.context_providers import page_scale_of

    page_scale = page_scale_of(doc, page)
    scale_note = {
        "measurement_scale_px_per_unit": measurement.scale_pixels_per_unit,
        "scale_source": measurement.scale_source,
        "page_scale": page_scale,
    }
    scale_mismatch = (
        isinstance(page_scale, dict)
        and measurement.scale_pixels_per_unit
        and page_scale.get("pixelsPerUnit")
        and abs(float(page_scale["pixelsPerUnit"]) / float(measurement.scale_pixels_per_unit) - 1) > 0.01
    )
    hypotheses = explain_difference(measured, stated, unit) if stated is not None else []
    diff_pct = float((measured - stated) / stated * 100) if stated else None
    summary = (
        f"Measured {measured} {unit} on page {page}"
        + (
            f"; the drawing states {stated} ({diff_pct:+.1f} %)"
            if stated is not None and diff_pct is not None
            else "; no stated value found on the page"
        )
        + ("; the shape was measured at a different scale than the page's current scale" if scale_mismatch else "")
        + ". Best fitting causes: "
        + (", ".join(h["cause"] for h in hypotheses if h.get("fits")) or "none fits within 2 %")
        + ". Nothing was changed."
    )
    return {
        "renderer": "quantity_explanation",
        "data": {
            "status": "ok",
            "measurement_id": str(measurement.id),
            "measured": float(measured),
            "unit": unit,
            "stated": float(stated) if stated is not None else None,
            "difference_percent": diff_pct,
            "annotations_on_page": annotations,
            "scale": scale_note,
            "scale_mismatch": bool(scale_mismatch),
            "hypotheses": hypotheses,
            "citations": cites,
        },
        "summary": summary,
    }


# ── registry ────────────────────────────────────────────────────────────────

DOCUMENT_TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "name": "ask_documents",
        "description": (
            "Answer a question from the project's documents (specifications, drawings, contracts, RFIs, "
            "minutes) with page citations. Use it for any question about what a document says. When it "
            "returns status not_found, tell the user you do not know."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string", "description": "UUID of the project"},
                "question": {"type": "string", "description": "The question, in the words of the document if known."},
                "kinds": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional source kinds: specification, drawing, contract, document, rfi, submittal, "
                    "correspondence, minutes, project_rule.",
                },
            },
            "required": ["project_id", "question"],
        },
    },
    {
        "name": "bid_find_gaps",
        "description": (
            "Find lines a bidder left out or did not price in a bid package, optionally only lines whose "
            "code or description contains a word (e.g. 'irrigation'). Withdrawn and invalid bids are left out "
            "and counted. Read only; the gaps are cited."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "package_id": {"type": "string", "description": "UUID of the bid package"},
                "query": {"type": "string", "description": "Optional scope word to narrow the lines."},
            },
            "required": ["package_id"],
        },
    },
    {
        "name": "takeoff_explain_quantity",
        "description": (
            "Explain why a measured area differs from the number the drawing states (e.g. 'should be 375 sf, "
            "why 300?'): compares the shape with the annotation text on the page, re-checks the scale and "
            "unit, and lists the causes that fit. Read only."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "document_id": {"type": "string", "description": "UUID of the takeoff PDF"},
                "page": {"type": "integer", "minimum": 1},
                "expected_value": {"type": "number", "description": "The value the user says is right."},
                "label": {"type": "string", "description": "Name of the area, e.g. 'driveway'."},
                "measurement_id": {"type": "string", "description": "UUID of the shape, when known."},
                "unit": {"type": "string"},
            },
            "required": ["document_id"],
        },
    },
]

DOCUMENT_TOOL_HANDLERS: dict[str, Any] = {
    "ask_documents": handle_ask_documents,
    "bid_find_gaps": handle_bid_find_gaps,
    "takeoff_explain_quantity": handle_takeoff_explain_quantity,
}

DOCUMENT_TOOL_PERMISSIONS: dict[str, str] = dict.fromkeys(DOCUMENT_TOOL_HANDLERS, "read")
