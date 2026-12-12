# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Symbol search endpoint: pick one example, get every occurrence as reviewable candidates."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, model_validator

from app.core.i18n import get_locale
from app.core.validation.messages import translate
from app.dependencies import CurrentUserId, RequirePermission, SessionDep
from app.modules.takeoff import vector_service
from app.modules.takeoff.router import _get_service, _verify_takeoff_doc_access
from app.modules.takeoff.service import TakeoffService, _find_existing_takeoff_pdf, validate_page_for_document
from app.modules.takeoff.vector.symbols import SearchParams

router = APIRouter(tags=["takeoff"])


class SymbolSearchRequest(BaseModel):
    """One example, either a drawn box or a click, in PDF points (top-left page space)."""

    page: int = Field(1, ge=1)
    box: list[float] | None = Field(None, min_length=4, max_length=4)
    click: list[float] | None = Field(None, min_length=2, max_length=2)
    scale_mode: Literal["fixed", "any"] = "fixed"
    allow_mirror: bool = True
    allow_rotation: bool = True
    tolerance: float = Field(1.0, ge=0.5, le=3.0)

    @model_validator(mode="after")
    def _one_seed(self) -> SymbolSearchRequest:
        if (self.box is None) == (self.click is None):
            raise ValueError("give exactly one of box or click")
        return self


class SymbolHitOut(BaseModel):
    x: float
    y: float
    bbox_x0: float
    bbox_y0: float
    bbox_x1: float
    bbox_y1: float
    quad: list[list[float]]
    rotation_deg: float
    mirrored: bool
    scale: float
    confidence: float
    forward: float
    backward: float
    fill: float
    is_seed: bool
    group: Literal["exact", "probable", "review"]


class SymbolGroupOut(BaseModel):
    id: Literal["exact", "probable", "review"]
    count: int
    min_confidence: float
    hits: list[int]
    mirrored: int
    scaled: int


class SymbolSearchResponse(BaseModel):
    """``note`` is ``no_vector_layer`` (scan), ``no_symbol_at_point`` (empty seed) or ``None``."""

    page: int
    hits: list[SymbolHitOut] = Field(default_factory=list)
    groups: list[SymbolGroupOut] = Field(default_factory=list)
    seed_found: bool = False
    seed_bbox: list[float] | None = None
    note: str | None = None
    stats: dict = Field(default_factory=dict)


@router.post(
    "/documents/{doc_id}/symbol-search/",
    response_model=SymbolSearchResponse,
    dependencies=[Depends(RequirePermission("takeoff.read"))],
)
async def symbol_search(
    doc_id: str,
    body: SymbolSearchRequest,
    user_id: CurrentUserId,
    session: SessionDep,
    service: TakeoffService = Depends(_get_service),
) -> SymbolSearchResponse:
    """Find every occurrence of one example symbol on a vector page.

    Deterministic geometric matching, tolerant of rotation, mirroring and (when
    asked) size. Nothing is stored: the hits come back in confidence tiers for
    the review panel, and accepted ones are saved as an ordinary count.
    """
    doc = await service.get_document(doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail=translate("errors.document_not_found", locale=get_locale()))
    await _verify_takeoff_doc_access(doc, str(user_id) if user_id else "", session)
    validate_page_for_document(doc, body.page)
    path = _find_existing_takeoff_pdf(doc_id)
    if path is None and getattr(doc, "file_path", None):
        cand = Path(doc.file_path)
        path = cand if cand.exists() else None
    if path is None:
        raise HTTPException(
            status_code=404, detail="The stored PDF for this document is no longer on disk. Re-upload it to search."
        )
    params = SearchParams(
        scale_mode=body.scale_mode,
        allow_mirror=body.allow_mirror,
        allow_rotation=body.allow_rotation,
        tolerance=body.tolerance,
    )
    out = await vector_service.search_symbols(path, body.page, box=body.box, click=body.click, params=params)
    return SymbolSearchResponse(**out)
