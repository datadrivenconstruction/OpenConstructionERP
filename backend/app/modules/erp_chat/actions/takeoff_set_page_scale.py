# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""``takeoff.set_page_scale`` - the assistant proposes a drawing scale for a PDF page, a person applies it.

"Scale is 1/8 inch = 1 foot", ``1" = 20'`` or ``1:100``: the text is read by the takeoff module's own
scale parser (``scale_detect``), the same one that reads title blocks, so architectural, engineering
and metric notations behave exactly as in the viewer. A known length ("this wall is 15 ft") is not a
scale: it needs two clicked points, so the proposal is refused with a hint to use the Scale tool.

Applying stores the scale through ``TakeoffService.set_document_page_scales`` (the service behind
``PATCH /documents/{id}/page-scales/``), so stored measurements on the page are re-derived. Undo puts
back the previous scales while nobody recalibrated since.
"""

from __future__ import annotations

import copy
import math
import uuid
from typing import TYPE_CHECKING, Any, ClassVar

from app.modules.erp_chat.actions._common import resolve_project
from app.modules.erp_chat.actions.base import (
    ActionConflictError,
    ActionContext,
    ActionDraft,
    ActionNotFoundError,
    ActionSpec,
    ActionValidationError,
    AppliedResult,
    FieldErrors,
    coerce_uuid,
    make_field,
    make_note,
    parse_text,
    parse_whole,
)

if TYPE_CHECKING:
    from app.modules.erp_chat.models import ChatAction

# Curly quotes and primes typed on phones and in word processors, mapped to the marks the parser reads.
_QUOTES = str.maketrans({"\u201c": '"', "\u201d": '"', "\u2033": '"', "\u2018": "'", "\u2019": "'", "\u2032": "'"})
LOW_CONFIDENCE = 0.8


def parse_scale_text(text: str) -> dict[str, Any] | None:
    """Read a drawing scale from free text with the takeoff scale parser.

    Returns ``{ratio, label, confidence}`` (``ratio`` is N of a 1:N paper scale; ``label`` is the
    US preset notation when the ratio is one, else ``1:N``), or ``None`` when the text names no scale.
    """
    from app.modules.takeoff.scale_detect import detect_scales_in_text, rank_candidates
    from app.modules.takeoff.scale_math import PRESET_RATIOS

    cleaned = (text or "").translate(_QUOTES)
    ranked = rank_candidates(detect_scales_in_text(cleaned))
    if not ranked:
        return None
    best = ranked[0]
    label = f"1:{best.ratio}"
    if best.source == "imperial":
        label = next((k for k, v in PRESET_RATIOS.items() if not k.startswith("1:") and v == best.ratio), label)
    return {"ratio": best.ratio, "label": label, "confidence": float(best.confidence)}


def _empty_scales() -> dict[str, Any]:
    return {"defaultScale": {"pixelsPerUnit": 100, "unitLabel": "m"}, "byPage": {}}


def _label_of(entry: Any) -> str | None:
    """The 1:N reading of a stored ``{pixelsPerUnit}`` entry, or None when there is none."""
    from app.modules.takeoff.scale_math import ppu_from_ratio

    ppu = entry.get("pixelsPerUnit") if isinstance(entry, dict) else None
    if not isinstance(ppu, int | float) or isinstance(ppu, bool) or ppu <= 0:
        return None
    return f"1:{round(ppu_from_ratio(1) / ppu):g}"


class TakeoffSetPageScaleSpec(ActionSpec):
    """Propose the drawing scale of one page (or every page); nothing changes until the person applies."""

    action_type: ClassVar[str] = "takeoff.set_page_scale"
    tool_name: ClassVar[str] = "propose_page_scale"
    tool_description: ClassVar[str] = (
        "Set the drawing scale of a takeoff PDF page from a written scale, e.g. '1/8\" = 1'-0\"', "
        "'1\" = 20'', '1 in = 20 ft' or '1:100'. Pass the user's words in `scale_text`. Use `all_pages` "
        "only when the user says the scale holds for every sheet. A known length ('this wall is 15 ft') "
        "is not a scale: ask the user to click the two ends with the Scale tool instead, or offer the scale "
        "printed on the sheet. Nothing changes until the user applies."
    )
    input_properties: ClassVar[dict[str, Any]] = {
        "project_id": {"type": "string", "description": "Project UUID. Omit to use the project open in the app."},
        "document_id": {"type": "string", "description": "UUID of the takeoff PDF (the open document)."},
        "scale_text": {"type": "string", "maxLength": 80, "description": 'The scale as written, e.g. 1/4" = 1\'-0".'},
        "page": {"type": "integer", "minimum": 1, "description": "1-based page; default the page in view."},
        "all_pages": {"type": "boolean", "description": "Apply to every page of the document."},
    }
    required_args: ClassVar[tuple[str, ...]] = ("document_id", "scale_text")
    entity_type: ClassVar[str] = "takeoff_document"
    apply_permissions: ClassVar[tuple[str, ...]] = ("takeoff.update",)
    revert_permissions: ClassVar[tuple[str, ...]] = ("takeoff.update",)
    reversible: ClassVar[bool] = True
    modules: ClassVar[tuple[str, ...]] = ("oe_takeoff",)

    async def build(self, ctx: ActionContext, args: dict[str, Any], *, prior: ChatAction | None = None) -> ActionDraft:
        from app.modules.takeoff.models import TakeoffDocument
        from app.modules.takeoff.scale_math import ppu_from_ratio

        project = await resolve_project(ctx, args)
        doc_id = coerce_uuid(args.get("document_id"))
        doc = await ctx.session.get(TakeoffDocument, doc_id) if doc_id else None
        if doc is None or doc.project_id != project.id:
            raise ActionNotFoundError(code="document_not_found")
        errors = FieldErrors()
        text = parse_text(args, "scale_text", errors, max_length=80, required=True) or ""
        page = parse_whole(args, "page", errors) or 1
        errors.raise_if_any()
        all_pages = args.get("all_pages") is True
        pages = max(int(doc.pages or 0), 1)
        if page > pages:
            raise ActionValidationError(code="page_out_of_range")
        parsed = parse_scale_text(text)
        if parsed is None:
            raise ActionValidationError(code="scale_unclear")
        ppu = ppu_from_ratio(float(parsed["ratio"]))
        if not math.isfinite(ppu) or ppu <= 0:
            raise ActionValidationError(code="scale_unclear")

        previous = copy.deepcopy(doc.page_scales) if isinstance(doc.page_scales, dict) else None
        scales = copy.deepcopy(previous) if previous else _empty_scales()
        if not isinstance(scales.get("byPage"), dict):
            scales["byPage"] = {}
        entry = {"pixelsPerUnit": ppu, "unitLabel": "m"}
        targets = list(range(1, pages + 1)) if all_pages else [page]
        before_label = _label_of(scales["byPage"].get(str(page)))
        for p in targets:
            scales["byPage"][str(p)] = dict(entry)
        if all_pages:
            scales["defaultScale"] = dict(entry)

        payload = {
            "project_id": str(project.id),
            "document_id": str(doc.id),
            "scale_text": text,
            "page": page,
            "all_pages": all_pages,
            "ratio": parsed["ratio"],
            "page_scales": scales,
            "previous_page_scales": previous,
        }
        shown = parsed["label"]
        if not shown.startswith("1:"):
            shown = f"{shown} (1:{parsed['ratio']})"
        fields = [make_field("document", "ref", doc.filename)]
        if not all_pages:
            fields.append(make_field("page", "number", page))
        fields.append(make_field("scale", "text", shown, before=before_label))
        notes = []
        if parsed["confidence"] < LOW_CONFIDENCE:
            notes.append(make_note("scale_bare_ratio", params={"ratio": parsed["ratio"]}, tone="warning"))
        if all_pages:
            notes.append(make_note("scale_all_pages", params={"count": pages}))
        return ActionDraft(payload=payload, fields=fields, project_id=project.id, subtitle=doc.filename, notes=notes)

    async def check_apply_gates(self, ctx: ActionContext, payload: dict[str, Any]) -> None:
        ctx.require_permissions(self.apply_permissions)
        project_id = coerce_uuid(payload.get("project_id"))
        if project_id is None:
            raise ActionNotFoundError(code="project_not_found")
        await ctx.require_project_access(project_id)

    async def apply(self, ctx: ActionContext, action: ChatAction, draft: ActionDraft) -> AppliedResult:
        from app.modules.takeoff.service import TakeoffService

        payload = draft.payload
        updated = await TakeoffService(ctx.session).set_document_page_scales(
            payload["document_id"], payload["page_scales"]
        )
        if updated is None:
            raise ActionNotFoundError(code="document_not_found")
        page = "all" if payload.get("all_pages") else payload["page"]
        return AppliedResult(
            entity_type=self.entity_type,
            entity_id=payload["document_id"],
            label=f"Scale 1:{payload['ratio']}, page {page}",
            url=f"/takeoff?document={payload['document_id']}&page={payload['page']}",
            after_state={
                "document_id": payload["document_id"],
                "project_id": payload["project_id"],
                "page_scales": payload["page_scales"],
                "previous_page_scales": payload.get("previous_page_scales"),
            },
            before_state={"page_scales": payload.get("previous_page_scales")},
            audit_action="updated",
        )

    async def check_revert_gates(self, ctx: ActionContext, action: ChatAction) -> None:
        ctx.require_permissions(self.revert_permissions)
        project_id = coerce_uuid(((action.result or {}).get("after_state") or {}).get("project_id"))
        if project_id is None:
            raise ActionConflictError(code="target_missing")
        await ctx.require_project_access(project_id)

    async def revert(self, ctx: ActionContext, action: ChatAction) -> dict[str, Any] | None:
        from app.modules.takeoff import scale_math
        from app.modules.takeoff.service import TakeoffService

        applied = (action.result or {}).get("after_state") or {}
        service = TakeoffService(ctx.session)
        doc = await service.repo.get_by_id(uuid.UUID(applied["document_id"]))
        if doc is None:
            raise ActionConflictError(code="target_missing")
        if doc.page_scales != applied.get("page_scales"):
            raise ActionConflictError(code="changed_since_apply")
        previous = applied.get("previous_page_scales") or _empty_scales()
        await service.set_document_page_scales(str(doc.id), previous)
        # Pages the previous model never calibrated are not re-derived by the service; put their rows back.
        fallback = (previous.get("defaultScale") or {}).get("pixelsPerUnit")
        for key in (applied.get("page_scales") or {}).get("byPage") or {}:
            if scale_math.page_ppu(previous, int(key)) is None and isinstance(fallback, int | float) and fallback > 0:
                await service.rescale_page_measurements(str(doc.id), int(key), float(fallback))
        return {"page_scales": previous}
