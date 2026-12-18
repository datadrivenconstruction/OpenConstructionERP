# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Routes of the estimate builder: trade templates, drag-to-move, live measurement links,
pricing mode per position, the client view and company layouts.

Included into the BOQ ``router`` so the routes mount under ``/api/v1/boq``:

    GET    /boqs/trade-templates/                        - wizard templates visible in a market
    POST   /boqs/trade-templates/{id}/create/            - new estimate from a template
    POST   /boqs/{boq_id}/positions/move/                - move a section or position with its subtree
    GET    /boqs/{boq_id}/measurement-links/             - measurements that feed each line
    POST   /boqs/{boq_id}/measurement-links/sync/        - pull linked measurements into quantities
    POST   /positions/{position_id}/measurement-link/sync/ - same for one position (?force=true: Update from takeoff)
    GET    /positions/{position_id}/quantity-history/    - why a quantity moved
    POST   /positions/{position_id}/pricing-mode/        - switch unit price / resource build-up
    GET    /boqs/{boq_id}/client-view/                   - the bill without hours or build-ups
    GET    /boq-layouts/                                 - named column layouts
    POST   /boq-layouts/                                 - save the columns of a bill as a layout
    POST   /boq-layouts/{layout_id}/apply/               - put a layout on a bill
    DELETE /boq-layouts/{layout_id}/                     - delete a layout
"""

from __future__ import annotations

import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.core.i18n import t
from app.dependencies import CurrentUserId, RequirePermission, SessionDep, verify_project_access
from app.modules.boq.change_review_router import _verify_boq_access
from app.modules.boq.layouts import LayoutService
from app.modules.boq.measurement_link import MeasurementLinkService
from app.modules.boq.models import BOQ, Position
from app.modules.boq.pricing_mode import MODES, PricingModeService, client_view_row, hours_by_type, pricing_mode_of
from app.modules.boq.section_move import move_position
from app.modules.boq.trade_templates import get_trade_template, list_trade_templates
from app.modules.boq.trade_wizard import create_boq_from_trade_template

estimate_tools_router = APIRouter(tags=["boq"])


class TradeSectionInfo(BaseModel):
    """One section of a trade template with its subsections."""

    ordinal: str
    description: str
    subsections: list[dict[str, str]] = Field(default_factory=list)


class TradeTemplateInfo(BaseModel):
    """Summary of a wizard template."""

    id: str
    name: str
    description: str
    standard: str = ""
    icon: str = "FileText"
    country: str | None = None
    section_count: int
    subsection_count: int
    sections: list[TradeSectionInfo] = Field(default_factory=list)


class TradeTemplatePage(BaseModel):
    """One page of wizard templates."""

    items: list[TradeTemplateInfo]
    total: int
    offset: int
    limit: int


class MeasurementLinkPage(BaseModel):
    """One page of the measurements that feed a bill's lines."""

    items: list[dict[str, str | None]]
    total: int
    offset: int
    limit: int


class QuantityHistoryPage(BaseModel):
    """One page of a position's quantity changes, newest first."""

    items: list[dict[str, Any]]
    total: int
    offset: int
    limit: int


class LayoutPage(BaseModel):
    """One page of the layouts the caller can see."""

    items: list[dict[str, Any]]
    total: int
    offset: int
    limit: int


class TradeTemplateCreate(BaseModel):
    """Body of ``POST /boqs/trade-templates/{id}/create/``."""

    model_config = ConfigDict(str_strip_whitespace=True)

    project_id: uuid.UUID
    boq_name: str | None = Field(default=None, min_length=1, max_length=255)
    country: str | None = Field(default=None, max_length=2)


class MoveRequest(BaseModel):
    """Body of ``POST /boqs/{boq_id}/positions/move/``."""

    position_id: uuid.UUID
    parent_id: uuid.UUID | None = None
    index: int = Field(default=0, ge=0)


class PricingModeRequest(BaseModel):
    """Body of ``POST /positions/{position_id}/pricing-mode/``."""

    model_config = ConfigDict(extra="forbid")

    mode: Literal["unit_price", "resource_buildup"]
    unit_rate: str | None = Field(default=None, max_length=50)
    source: dict[str, Any] | None = None


class LayoutSave(BaseModel):
    """Body of ``POST /boq-layouts/``."""

    model_config = ConfigDict(str_strip_whitespace=True)

    name: str = Field(..., min_length=1, max_length=120)
    boq_id: uuid.UUID
    description: str = Field(default="", max_length=2000)
    shared: bool = False


class LayoutApply(BaseModel):
    """Body of ``POST /boq-layouts/{id}/apply/``."""

    boq_id: uuid.UUID
    replace: bool = False


def _layout_json(row: Any) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "name": row.name,
        "description": row.description,
        "shared": bool(row.shared),
        "owner_id": row.owner_id,
        "columns": list(row.columns or []),
    }


async def _boq_of_position(session: SessionDep, position_id: uuid.UUID) -> uuid.UUID:
    boq_id = (await session.execute(select(Position.boq_id).where(Position.id == position_id))).scalar_one_or_none()
    if boq_id is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=t("api_errors.position_not_found"))
    return boq_id


# ── Trade templates ──────────────────────────────────────────────────────────


@estimate_tools_router.get(
    "/boqs/trade-templates/",
    response_model=TradeTemplatePage,
    summary="List trade templates of the wizard",
    dependencies=[Depends(RequirePermission("boq.read"))],
)
async def list_trade_template_infos(
    _user_id: CurrentUserId,
    country: str | None = Query(default=None, max_length=2, description="ISO 3166-1 alpha-2 of the market"),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=500),
) -> TradeTemplatePage:
    """Neutral templates plus the ones the named country contributes."""
    infos = [
        TradeTemplateInfo(
            id=t.id,
            name=t.name,
            description=t.description,
            standard=t.standard,
            icon=t.icon,
            country=t.country,
            section_count=t.section_count,
            subsection_count=t.subsection_count,
            sections=[
                TradeSectionInfo(
                    ordinal=s.ordinal,
                    description=s.description,
                    subsections=[{"ordinal": x.ordinal, "description": x.description} for x in s.subsections],
                )
                for s in t.sections
            ],
        )
        for t in list_trade_templates(country)
    ]
    return TradeTemplatePage(items=infos[offset : offset + limit], total=len(infos), offset=offset, limit=limit)


@estimate_tools_router.post(
    "/boqs/trade-templates/{template_id}/create/",
    status_code=status.HTTP_201_CREATED,
    summary="Create an estimate from a trade template",
    dependencies=[Depends(RequirePermission("boq.create"))],
)
async def create_from_trade_template(
    template_id: str,
    data: TradeTemplateCreate,
    user_id: CurrentUserId,
    session: SessionDep,
) -> dict[str, Any]:
    """Make a draft bill with the template's sections and subsections."""
    await verify_project_access(data.project_id, user_id, session)
    template = get_trade_template(template_id, data.country)
    if template is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=t("api_errors.trade_template_unknown"))
    boq = await create_boq_from_trade_template(session, data.project_id, template, data.boq_name)
    await session.commit()
    return {"boq_id": str(boq.id), "name": boq.name, "section_count": template.section_count}


# ── Drag to reorder ──────────────────────────────────────────────────────────


@estimate_tools_router.post(
    "/boqs/{boq_id}/positions/move/",
    summary="Move a section or position with its subtree",
    dependencies=[Depends(RequirePermission("boq.update"))],
)
async def move_boq_position(
    boq_id: uuid.UUID, data: MoveRequest, user_id: CurrentUserId, session: SessionDep
) -> dict[str, Any]:
    """Put the row under ``parent_id`` (null = top level) at ``index`` among its siblings."""
    await _verify_boq_access(session, boq_id, user_id)
    order = await move_position(session, boq_id, data.position_id, data.parent_id, data.index)
    await session.commit()
    return {"ok": True, "order": [str(p) for p in order]}


# ── Measurement links ────────────────────────────────────────────────────────


@estimate_tools_router.get(
    "/boqs/{boq_id}/measurement-links/",
    response_model=MeasurementLinkPage,
    summary="Measurements that feed the lines of a bill",
    dependencies=[Depends(RequirePermission("boq.read"))],
)
async def list_measurement_links(
    boq_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=1000, ge=1, le=1000),
) -> MeasurementLinkPage:
    """One row per linked measurement with its net quantity in the unit of the line.

    A line takes the sum of its rows, so a caller that adds them up reads every page.
    """
    await _verify_boq_access(session, boq_id, user_id)
    rows = await MeasurementLinkService(session).boq_links(boq_id)
    rows.sort(key=lambda row: (str(row["position_id"]), str(row["measurement_id"])))
    return MeasurementLinkPage(items=rows[offset : offset + limit], total=len(rows), offset=offset, limit=limit)


@estimate_tools_router.post(
    "/boqs/{boq_id}/measurement-links/sync/",
    summary="Pull linked measurements into position quantities",
    dependencies=[Depends(RequirePermission("boq.update"))],
)
async def sync_measurement_links(boq_id: uuid.UUID, user_id: CurrentUserId, session: SessionDep) -> dict[str, Any]:
    """Every position linked to a measurement takes the measurement's current quantity; changes are logged."""
    await _verify_boq_access(session, boq_id, user_id)
    result = await MeasurementLinkService(session).sync_boq(boq_id, user_id=user_id)
    await session.commit()
    return result


@estimate_tools_router.post(
    "/positions/{position_id}/measurement-link/sync/",
    summary="Pull the linked measurement into one position",
    dependencies=[Depends(RequirePermission("boq.update"))],
)
async def sync_position_measurement(
    position_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    force: bool = Query(default=False, description="Overwrite a hand-typed quantity (Update from takeoff)."),
) -> dict[str, Any]:
    """One position follows its measurement(s); the answer says what happened and why.

    Several shapes linked to one position feed it their sum. ``force`` is the
    explicit "Update from takeoff": a hand edit is overwritten and the position
    follows the drawing again.
    """
    await _verify_boq_access(session, await _boq_of_position(session, position_id), user_id)
    links = MeasurementLinkService(session)
    shapes = (await links.linked_shapes([position_id])).get(str(position_id), [])
    measurements = [m for m in shapes if not m.is_deduction]
    if not measurements:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="no_linked_measurement")
    latest, count = str(measurements[-1].id), len(measurements)
    change = await links.sync_position(position_id, shapes=shapes, user_id=user_id, force=force)
    await session.commit()
    return {
        "outcome": change.outcome,
        "old_quantity": change.old_quantity,
        "new_quantity": change.new_quantity,
        "unit": change.unit,
        "measurement_id": change.blocked_by or latest,
        "measurement_count": count,
    }


@estimate_tools_router.get(
    "/positions/{position_id}/quantity-history/",
    response_model=QuantityHistoryPage,
    summary="Quantity history of a position",
    dependencies=[Depends(RequirePermission("boq.read"))],
)
async def quantity_history(
    position_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=500),
) -> QuantityHistoryPage:
    """Changes of the quantity that came from a measurement, newest first."""
    await _verify_boq_access(session, await _boq_of_position(session, position_id), user_id)
    service = MeasurementLinkService(session)
    rows = await service.history(position_id, limit=limit, offset=offset)
    items = [
        {
            "id": str(r.id),
            "old_quantity": r.old_quantity,
            "new_quantity": r.new_quantity,
            "unit": r.unit,
            "source": r.source,
            "source_ref": r.source_ref,
            "changed_by": r.changed_by,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in rows
    ]
    return QuantityHistoryPage(items=items, total=await service.history_count(position_id), offset=offset, limit=limit)


# ── Pricing mode and client view ─────────────────────────────────────────────


@estimate_tools_router.post(
    "/positions/{position_id}/pricing-mode/",
    summary="Switch a position between unit price and resource build-up",
    dependencies=[Depends(RequirePermission("boq.update"))],
)
async def set_pricing_mode(
    position_id: uuid.UUID, data: PricingModeRequest, user_id: CurrentUserId, session: SessionDep
) -> dict[str, Any]:
    """Unit price keeps the build-up parked; build-up re-derives the rate from the resource rows."""
    await _verify_boq_access(session, await _boq_of_position(session, position_id), user_id)
    position = await PricingModeService(session).switch(
        position_id, data.mode, unit_rate=data.unit_rate, source=data.source
    )
    await session.commit()
    meta = position.metadata_ if isinstance(position.metadata_, dict) else {}
    hours = hours_by_type(meta)
    return {
        "id": str(position.id),
        "pricing_mode": pricing_mode_of(meta),
        "modes": list(MODES),
        "unit_rate": str(position.unit_rate),
        "total": str(position.total),
        "hours": {k: format(v, "f") for k, v in hours.items()},
    }


@estimate_tools_router.get(
    "/boqs/{boq_id}/client-view/",
    summary="The bill as a client sees it",
    dependencies=[Depends(RequirePermission("boq.read"))],
)
async def client_view(boq_id: uuid.UUID, user_id: CurrentUserId, session: SessionDep) -> dict[str, Any]:
    """Description, unit, quantity, rate and total per row; no hours, no resource rows, no cost split."""
    await _verify_boq_access(session, boq_id, user_id)
    boq = await session.get(BOQ, boq_id)
    rows = (
        (
            await session.execute(
                select(Position).where(Position.boq_id == boq_id).order_by(Position.sort_order, Position.ordinal)
            )
        )
        .scalars()
        .all()
    )
    return {"boq_id": str(boq_id), "name": boq.name if boq else "", "positions": [client_view_row(p) for p in rows]}


# ── Company layouts ──────────────────────────────────────────────────────────


@estimate_tools_router.get(
    "/boq-layouts/",
    response_model=LayoutPage,
    summary="List named column layouts",
    dependencies=[Depends(RequirePermission("boq.read"))],
)
async def list_layouts(
    user_id: CurrentUserId,
    session: SessionDep,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=500),
) -> LayoutPage:
    """Own layouts and the shared ones."""
    rows = await LayoutService(session).list_visible(str(user_id))
    return LayoutPage(
        items=[_layout_json(r) for r in rows[offset : offset + limit]], total=len(rows), offset=offset, limit=limit
    )


@estimate_tools_router.post(
    "/boq-layouts/",
    status_code=status.HTTP_201_CREATED,
    summary="Save the custom columns of a bill as a named layout",
    dependencies=[Depends(RequirePermission("boq.update"))],
)
async def save_layout(data: LayoutSave, user_id: CurrentUserId, session: SessionDep) -> dict[str, Any]:
    """A name already used by the caller is replaced."""
    await _verify_boq_access(session, data.boq_id, user_id)
    row = await LayoutService(session).save_from_boq(
        str(user_id), data.boq_id, data.name, description=data.description, shared=data.shared
    )
    await session.commit()
    return _layout_json(row)


@estimate_tools_router.post(
    "/boq-layouts/{layout_id}/apply/",
    summary="Put a layout on a bill",
    dependencies=[Depends(RequirePermission("boq.update"))],
)
async def apply_layout(
    layout_id: uuid.UUID, data: LayoutApply, user_id: CurrentUserId, session: SessionDep
) -> dict[str, Any]:
    """Merge adds the missing columns and keeps the bill's own; replace takes the layout as is."""
    await _verify_boq_access(session, data.boq_id, user_id)
    result = await LayoutService(session).apply(str(user_id), layout_id, data.boq_id, replace=data.replace)
    await session.commit()
    return result


@estimate_tools_router.delete(
    "/boq-layouts/{layout_id}/",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a layout",
    dependencies=[Depends(RequirePermission("boq.update"))],
)
async def delete_layout(layout_id: uuid.UUID, user_id: CurrentUserId, session: SessionDep) -> None:
    """Only the owner may delete."""
    await LayoutService(session).delete(layout_id, str(user_id))
    await session.commit()
