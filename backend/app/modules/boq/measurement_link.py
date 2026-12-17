# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""A position fed by a takeoff measurement keeps its quantity current, with history.

The takeoff side already stores ``linked_boq_position_id`` on a measurement and
can push a quantity once. What was missing is the live part: when the shape is
edited the linked position follows, and each change is written down with the
old and the new figure so the estimator can see why a quantity moved.

The pure part (``measurement_quantity``, ``plan_change``, ``short_description``)
reads a measurement and decides; ``MeasurementLinkService`` does the writes.
Quantities are ``Decimal`` and stored as strings, like everywhere in the bill.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.boq.models import BOQ, Position
from app.modules.boq.quantity_history_models import BOQQuantityHistory

logger = logging.getLogger(__name__)

_QUANT = Decimal("0.0001")

#: Position unit a measurement type reads in when the bill has no unit yet.
_TYPE_UNIT = {"area": "m2", "volume": "m3", "count": "pcs", "distance": "m", "polyline": "m"}

SOURCE_LINK = "measurement_link"
SOURCE_SYNC = "measurement"

# Outcomes of a sync of one position.
CHANGED = "changed"
UNCHANGED = "unchanged"
SKIPPED_LOCKED = "skipped_locked"
SKIPPED_NO_VALUE = "skipped_no_value"
SKIPPED_UNIT = "skipped_unit"
SKIPPED_MISSING = "skipped_missing"
SKIPPED_OVERRIDDEN = "skipped_overridden"


def _decimal(value: object) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        out = Decimal(str(value).strip().replace(",", "."))
    except (InvalidOperation, ValueError):
        return None
    return out if out.is_finite() else None


def _effective(measurement: Any) -> tuple[Decimal | None, str]:
    """What the takeoff reports for the measurement (wall height, openings, slope, wastage, multiplier folded in)."""
    from app.modules.takeoff.service import effective_takeoff_quantity

    value, unit = effective_takeoff_quantity(measurement)
    if value is None:
        return None, ""
    quantity = _decimal(value)
    if quantity is None or quantity < 0:
        return None, ""
    mtype = str(getattr(measurement, "type", "") or "").strip().lower()
    return quantity, str(unit or "") or _TYPE_UNIT.get(mtype, "")


def measurement_quantity(measurement: Any) -> Decimal | None:
    """The quantity a measurement stands for, or ``None`` when it has none.

    A deduction (an opening) is never a bill quantity on its own. A count of 0
    is a real count; an empty or unreadable column is no value, so a sync
    never zeroes a quantity from a measurement that carries no number.
    """
    return _effective(measurement)[0]


def measurement_unit(measurement: Any) -> str:
    """Unit the measured quantity is stated in (``m2`` for a wall with a height, say)."""
    return _effective(measurement)[1]


def short_description(measurement: Any) -> str:
    """A one-line description for a position made from a measurement.

    Label first (annotation, then group), then where it was drawn. Never
    empty, so the new row passes the description check.
    """
    label = (
        str(getattr(measurement, "annotation", "") or "").strip()
        or str(getattr(measurement, "group_name", "") or "").strip()
    )
    mtype = str(getattr(measurement, "type", "") or "").strip().capitalize()
    where: list[str] = []
    sheet = str(getattr(measurement, "drawing_number", "") or "").strip()
    if sheet:
        where.append(sheet)
    page = getattr(measurement, "page", None)
    if page and not sheet:
        where.append(f"p. {page}")
    base = label or mtype or "Measurement"
    text = f"{base} ({', '.join(where)})" if where else base
    return text[:500]


@dataclass(frozen=True)
class QuantityChange:
    """What a sync decided for one position."""

    outcome: str
    old_quantity: str = ""
    new_quantity: str = ""
    unit: str = ""


def plan_change(position_quantity: object, position_unit: str, measurement: Any) -> QuantityChange:
    """Decide the new quantity of a position from its measurement, without writing.

    The measured value is restated in the position's own unit through the
    platform's unit conversion; when the two cannot be reconciled the position
    is left alone and the outcome says so.
    """
    value, m_unit = _effective(measurement)
    if value is None:
        return QuantityChange(SKIPPED_NO_VALUE)
    from app.core.unit_conversion import convert_between

    converted = convert_between(value, m_unit, position_unit) if position_unit else value
    if converted is None:
        return QuantityChange(SKIPPED_UNIT, unit=position_unit)
    new = Decimal(str(converted)).quantize(_QUANT, rounding=ROUND_HALF_UP)
    old = _decimal(position_quantity) or Decimal("0")
    old_text = format(old.normalize(), "f") if old else "0"
    new_text = format(new.normalize(), "f") if new else "0"
    if old.quantize(_QUANT) == new:
        return QuantityChange(UNCHANGED, old_text, new_text, position_unit)
    return QuantityChange(CHANGED, old_text, new_text, position_unit)


def plan_change_many(position_quantity: object, position_unit: str, measurements: list[Any]) -> QuantityChange:
    """Decide the quantity of a position fed by several shapes: the sum, each restated in the position unit.

    A shape without a value does not count; one that cannot be restated in the
    position unit leaves the whole position alone, as a partial sum would be wrong.
    """
    if len(measurements) == 1:
        return plan_change(position_quantity, position_unit, measurements[0])
    total = Decimal("0")
    counted = 0
    unit = position_unit
    for measurement in measurements:
        part = plan_change("0", position_unit, measurement)
        if part.outcome == SKIPPED_NO_VALUE:
            continue
        if part.outcome == SKIPPED_UNIT:
            return part
        unit = unit or measurement_unit(measurement)
        total += Decimal(part.new_quantity)
        counted += 1
    if counted == 0:
        return QuantityChange(SKIPPED_NO_VALUE)
    new = total.quantize(_QUANT, rounding=ROUND_HALF_UP)
    old = _decimal(position_quantity) or Decimal("0")
    old_text = format(old.normalize(), "f") if old else "0"
    new_text = format(new.normalize(), "f") if new else "0"
    outcome = UNCHANGED if old.quantize(_QUANT) == new else CHANGED
    return QuantityChange(outcome, old_text, new_text, unit)


class MeasurementLinkService:
    """Writes the quantity of linked positions and their history."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def sync_position(
        self,
        position_id: uuid.UUID,
        measurement: Any,
        *,
        user_id: str | None = None,
        source: str = SOURCE_SYNC,
        force: bool = False,
    ) -> QuantityChange:
        """Pull the measurement's quantity into one position and record the change.

        ``measurement`` may be a list when several shapes feed the position (their
        sum is written). ``force`` is the estimator's explicit "Update from
        takeoff": it overwrites a hand-typed figure, and the history row it writes
        becomes the new baseline, so the position follows the drawing again.
        """
        from app.modules.boq.service import BOQService, _compute_total

        position = await self.session.get(Position, position_id)
        if position is None:
            return QuantityChange(SKIPPED_MISSING)
        locked = (
            await self.session.execute(select(BOQ.is_locked).where(BOQ.id == position.boq_id))
        ).scalar_one_or_none()
        if locked:
            return QuantityChange(SKIPPED_LOCKED, old_quantity=str(position.quantity))
        shapes = list(measurement) if isinstance(measurement, list | tuple) else [measurement]
        change = plan_change_many(position.quantity, position.unit, shapes)
        if change.outcome != CHANGED:
            return change
        if not force and await self._is_overridden(position):
            # The estimator typed their own figure after the last takeoff write:
            # keep it, the takeoff panel shows the difference with an update action.
            return QuantityChange(SKIPPED_OVERRIDDEN, change.old_quantity, change.new_quantity, change.unit)
        service = BOQService(self.session)
        await service.position_repo.update_fields(
            position.id,
            quantity=change.new_quantity,
            total=_compute_total(change.new_quantity, position.unit_rate),
        )
        self.session.add(
            BOQQuantityHistory(
                position_id=position.id,
                boq_id=position.boq_id,
                old_quantity=change.old_quantity,
                new_quantity=change.new_quantity,
                unit=position.unit,
                source=source,
                source_ref=str(getattr(shapes[0], "id", "") or ""),
                changed_by=str(user_id) if user_id else None,
            )
        )
        await self.session.flush()
        return change

    async def _is_overridden(self, position: Position) -> bool:
        """True when the position quantity no longer equals the last figure the takeoff wrote.

        No takeoff history at all means a legacy link: it follows, as before.
        """
        stmt = (
            select(BOQQuantityHistory.new_quantity)
            .where(
                BOQQuantityHistory.position_id == position.id,
                BOQQuantityHistory.source.in_((SOURCE_SYNC, SOURCE_LINK)),
            )
            .order_by(BOQQuantityHistory.created_at.desc())
            .limit(1)
        )
        last = (await self.session.execute(stmt)).scalar_one_or_none()
        if last is None:
            return False
        written = _decimal(last)
        current = _decimal(position.quantity)
        if written is None or current is None:
            return False
        return abs(written - current) > _QUANT

    async def record_link(
        self,
        position_id: uuid.UUID,
        measurement: Any,
        *,
        old_quantity: object,
        user_id: str | None = None,
    ) -> None:
        """Write the baseline the takeoff set on a position when it was linked or created.

        Later syncs compare against it to tell a hand edit from a takeoff figure.
        """
        position = await self.session.get(Position, position_id)
        if position is None:
            return
        await self.session.refresh(position)
        old = _decimal(old_quantity) or Decimal("0")
        new = _decimal(position.quantity) or Decimal("0")
        self.session.add(
            BOQQuantityHistory(
                position_id=position.id,
                boq_id=position.boq_id,
                old_quantity=format(old.normalize(), "f") if old else "0",
                new_quantity=format(new.normalize(), "f") if new else "0",
                unit=position.unit,
                source=SOURCE_LINK,
                source_ref=str(getattr(measurement, "id", "") or ""),
                changed_by=str(user_id) if user_id else None,
            )
        )
        await self.session.flush()

    async def sync_measurement(self, measurement: Any, *, user_id: str | None = None) -> QuantityChange | None:
        """Follow a measurement to the position it is linked to, if any."""
        raw = getattr(measurement, "linked_boq_position_id", None)
        try:
            position_id = uuid.UUID(str(raw)) if raw else None
        except ValueError:
            position_id = None
        if position_id is None:
            return None
        return await self.sync_position(position_id, measurement, user_id=user_id)

    async def sync_boq(self, boq_id: uuid.UUID, *, user_id: str | None = None) -> dict[str, Any]:
        """Sync every linked position of a bill; returns counts and the changed rows."""
        from app.modules.takeoff.models import TakeoffMeasurement

        ids = [
            str(pid)
            for pid in (await self.session.execute(select(Position.id).where(Position.boq_id == boq_id))).scalars()
        ]
        counts: dict[str, int] = {}
        changed: list[dict[str, str]] = []
        for start in range(0, len(ids), 500):
            rows = (
                (
                    await self.session.execute(
                        select(TakeoffMeasurement).where(
                            TakeoffMeasurement.linked_boq_position_id.in_(ids[start : start + 500]),
                            TakeoffMeasurement.review_status != "rejected",
                        )
                    )
                )
                .scalars()
                .all()
            )
            for measurement in rows:
                result = await self.sync_measurement(measurement, user_id=user_id)
                if result is None:
                    continue
                counts[result.outcome] = counts.get(result.outcome, 0) + 1
                if result.outcome == CHANGED:
                    changed.append(
                        {
                            "position_id": str(measurement.linked_boq_position_id),
                            "old_quantity": result.old_quantity,
                            "new_quantity": result.new_quantity,
                        }
                    )
        return {"counts": counts, "changed": changed}

    async def history(self, position_id: uuid.UUID, *, limit: int = 100, offset: int = 0) -> list[BOQQuantityHistory]:
        """Quantity changes of a position, newest first."""
        stmt = (
            select(BOQQuantityHistory)
            .where(BOQQuantityHistory.position_id == position_id)
            .order_by(BOQQuantityHistory.created_at.desc(), BOQQuantityHistory.id)
            .offset(offset)
            .limit(limit)
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def history_count(self, position_id: uuid.UUID) -> int:
        """How many quantity changes a position has, whatever page is read."""
        stmt = select(func.count()).select_from(BOQQuantityHistory).where(BOQQuantityHistory.position_id == position_id)
        return int((await self.session.execute(stmt)).scalar_one())
