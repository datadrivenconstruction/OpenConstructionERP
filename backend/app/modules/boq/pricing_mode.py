# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Two ways to price one position, switchable per position, and the client view.

``unit_price``: the rate is one figure, typed or taken from a subcontractor
quote. The resource rows, if any, stay on the position as a parked build-up and
no edit re-derives the rate from them.

``resource_buildup``: the rate is ``sum(quantity * unit_rate)`` of the resource
rows (labour hours, equipment hours, material), as the position editor already
does for a position that has resources.

A position with no ``pricing_mode`` keeps today's behaviour: priced by its
resources when it has contributing ones, a typed rate otherwise. The mode is a
fact on the position (``metadata.pricing_mode``), so a copy of the bill keeps it.

The client view of a bill shows description, unit, quantity, rate and total and
nothing that reveals how the rate was built: no hours, no resource rows, no
cost split.
"""

from __future__ import annotations

import logging
import uuid
from decimal import Decimal, InvalidOperation
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.i18n import t
from app.modules.boq.budget_basis import is_section_row
from app.modules.boq.models import Position

logger = logging.getLogger(__name__)

MODE_UNIT_PRICE = "unit_price"
MODE_BUILDUP = "resource_buildup"
MODES: tuple[str, ...] = (MODE_UNIT_PRICE, MODE_BUILDUP)

MODE_KEY = "pricing_mode"
PARKED_RATE_KEY = "pricing_mode_parked_unit_rate"
PRICE_SOURCE_KEY = "unit_price_source"

#: Metadata keys that describe how a rate was built; a client never sees them.
INTERNAL_METADATA_KEYS: tuple[str, ...] = (
    "resources",
    "resource_breakdown",
    "resource_basis",
    PARKED_RATE_KEY,
    PRICE_SOURCE_KEY,
    "boq_quality_warnings",
)

RULE_BUILDUP_WITHOUT_RESOURCES = "boq.pricing_mode.buildup_has_resources"
RULE_UNIT_PRICE_HAS_RATE = "boq.pricing_mode.unit_price_has_rate"
RULE_MODE_KNOWN = "boq.pricing_mode.mode_known"
RULE_PARKED_BUILDUP_DIVERGES = "boq.pricing_mode.parked_buildup_diverges"


def pricing_mode_of(metadata: Any) -> str | None:
    """The declared mode of a position, or ``None`` when nobody chose one."""
    if not isinstance(metadata, dict):
        return None
    mode = metadata.get(MODE_KEY)
    return mode if mode in MODES else None


def _rows(metadata: Any) -> list[dict[str, Any]]:
    resources = metadata.get("resources") if isinstance(metadata, dict) else None
    return [r for r in resources if isinstance(r, dict)] if isinstance(resources, list) else []


def buildup_rate(metadata: Any) -> Decimal | None:
    """``sum(quantity * unit_rate)`` of the contributing rows, ``None`` when no row prices the line."""
    total = Decimal("0")
    contributing = False
    for row in _rows(metadata):
        try:
            qty = Decimal(str(row.get("quantity") or 0))
            rate = Decimal(str(row.get("unit_rate") or 0))
        except (InvalidOperation, ValueError):
            continue
        if qty.is_finite() and qty != 0:
            contributing = True
            total += qty * rate
    return total if contributing else None


def hours_by_type(metadata: Any) -> dict[str, Decimal]:
    """Hours of labour and equipment rows, for the estimator's own view."""
    out: dict[str, Decimal] = {}
    for row in _rows(metadata):
        kind = str(row.get("type") or "").lower()
        unit = str(row.get("unit") or "").strip().lower()
        if kind in ("labor", "labour", "equipment") and unit in ("h", "hr", "hrs", "hour", "hours"):
            try:
                out[kind] = out.get(kind, Decimal("0")) + Decimal(str(row.get("quantity") or 0))
            except (InvalidOperation, ValueError):
                continue
    return out


def client_view_row(position: Any) -> dict[str, Any]:
    """One position as a client sees it: text, unit, quantity, rate, total, nothing about the build-up."""
    meta = getattr(position, "metadata_", None)
    clean = (
        {k: v for k, v in meta.items() if k not in INTERNAL_METADATA_KEYS and k != MODE_KEY}
        if isinstance(meta, dict)
        else {}
    )
    return {
        "id": str(position.id),
        "parent_id": str(position.parent_id) if getattr(position, "parent_id", None) else None,
        "ordinal": position.ordinal,
        "description": position.description,
        "unit": position.unit,
        "quantity": str(position.quantity),
        "unit_rate": str(position.unit_rate),
        "total": str(position.total),
        "is_section": is_section_row(position),
        "metadata": {k: v for k, v in clean.items() if k in ("custom_fields", "alternate", "note")},
    }


def check_position(position: Any) -> list[dict[str, str]]:
    """Findings for one position's pricing mode; empty when it is sound."""
    meta = getattr(position, "metadata_", None)
    findings: list[dict[str, str]] = []
    raw = meta.get(MODE_KEY) if isinstance(meta, dict) else None
    if raw is not None and raw not in MODES:
        findings.append({"rule_id": RULE_MODE_KNOWN, "position_id": str(position.id)})
        return findings
    mode = pricing_mode_of(meta)
    rate = _decimal(getattr(position, "unit_rate", None))
    if mode == MODE_BUILDUP and buildup_rate(meta) is None:
        findings.append({"rule_id": RULE_BUILDUP_WITHOUT_RESOURCES, "position_id": str(position.id)})
    if mode == MODE_UNIT_PRICE and (rate is None or rate <= 0):
        findings.append({"rule_id": RULE_UNIT_PRICE_HAS_RATE, "position_id": str(position.id)})
    if mode == MODE_UNIT_PRICE:
        parked = buildup_rate(meta)
        if parked is not None and rate is not None and rate > 0 and parked != rate:
            findings.append({"rule_id": RULE_PARKED_BUILDUP_DIVERGES, "position_id": str(position.id)})
    return findings


def _decimal(value: object) -> Decimal | None:
    try:
        out = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return out if out.is_finite() else None


class PricingModeService:
    """Switches the pricing mode of a position and keeps the two rates apart."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def switch(
        self,
        position_id: uuid.UUID,
        mode: str,
        *,
        unit_rate: str | None = None,
        source: dict[str, Any] | None = None,
    ) -> Position:
        """Set the mode of a position and bring its rate in line.

        Args:
            position_id: The position.
            mode: ``unit_price`` or ``resource_buildup``.
            unit_rate: The quoted rate when switching to ``unit_price``. Omitted,
                the rate parked from an earlier switch, or the current one, stays.
            source: Where a quoted rate came from (``{"kind": "subcontractor_quote", ...}``).

        Raises:
            HTTPException 404: no such position. 409: the bill is locked.
            HTTPException 422: unknown mode, a bad rate, or ``resource_buildup``
                on a position no resource row prices.
        """
        from app.modules.boq.service import (
            BOQService,
            _compute_total,
            _derived_unit_rate_str,
            _quantize_money_str,
            _stamp_resource_breakdown,
        )

        if mode not in MODES:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="unknown_pricing_mode")
        service = BOQService(self.session)
        position = await service.position_repo.get_by_id(position_id)
        if position is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail=t("api_errors.position_not_found"))
        await service._ensure_boq_writable(position.boq_id)  # noqa: SLF001 - the BOQ lock guard
        meta: dict[str, Any] = dict(position.metadata_) if isinstance(position.metadata_, dict) else {}
        current = pricing_mode_of(meta)
        new_rate = str(position.unit_rate)

        if mode == MODE_BUILDUP:
            if buildup_rate(meta) is None:
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="no_resources_to_build_up")
            if current != MODE_BUILDUP:
                meta[PARKED_RATE_KEY] = str(position.unit_rate)
            base_ccy, fx_map = await service._resolve_project_fx(position.boq_id)  # noqa: SLF001
            new_rate = _derived_unit_rate_str(meta["resources"], meta, position.quantity, fx_map, base_ccy or "")
            meta.pop(PRICE_SOURCE_KEY, None)
            _stamp_resource_breakdown(meta)
        else:
            if unit_rate is not None:
                rate = _decimal(unit_rate)
                if rate is None or rate < 0:
                    raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="invalid_unit_rate")
                new_rate = _quantize_money_str(rate)
            elif current == MODE_BUILDUP and _decimal(meta.get(PARKED_RATE_KEY)) is not None:
                new_rate = str(meta[PARKED_RATE_KEY])
            meta.pop(PARKED_RATE_KEY, None)
            if source:
                meta[PRICE_SOURCE_KEY] = {str(k): v for k, v in source.items()}
        meta[MODE_KEY] = mode

        await service.position_repo.update_fields(
            position.id,
            metadata_=meta,
            unit_rate=new_rate,
            total=_compute_total(position.quantity, new_rate),
        )
        updated = await service.position_repo.get_by_id(position_id)
        logger.info("Position %s pricing mode %s -> %s", position_id, current, mode)
        return updated if updated is not None else position
