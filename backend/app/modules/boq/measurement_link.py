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

from app.modules.boq.link_quantity import (
    LinkedQuantity,
    LinkUnitMismatchError,
    factored_quantity,
    is_header,
    resolve_link_quantity,
    write_linked_quantity,
)
from app.modules.boq.models import BOQ, Position
from app.modules.boq.quantity_history_models import BOQQuantityHistory

logger = logging.getLogger(__name__)

_QUANT = Decimal("0.0001")

#: Position unit a measurement type reads in when the bill has no unit yet.
TYPE_UNIT = {"area": "m2", "volume": "m3", "count": "pcs", "distance": "m", "polyline": "m"}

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

#: History note of a line in factor mode: the net quantity the takeoff wrote, next to the priced figures.
_NET_NOTE = "net_quantity="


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
    return quantity, str(unit or "") or TYPE_UNIT.get(mtype, "")


def reported_quantity(measurement: Any) -> tuple[Decimal | None, str]:
    """The reported quantity and its unit, unrounded where the report is only a rounding of the raw value.

    The report is rounded to 4 decimals; converting the unrounded figure keeps
    586 sq ft from coming back as 585.9996.
    """
    from app.modules.takeoff.service import _pick_takeoff_value, quantity_basis

    reported, unit = _effective(measurement)
    if reported is None or quantity_basis(measurement) is not None:
        return reported, unit
    raw = _decimal(_pick_takeoff_value(measurement))
    if raw is not None and raw.quantize(_QUANT, rounding=ROUND_HALF_UP) == reported:
        return raw, unit
    return reported, unit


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


def _text(value: Decimal) -> str:
    return format(value.normalize(), "f") if value else "0"


def _decide(position_quantity: object, new: Decimal, unit: str) -> QuantityChange:
    old = _decimal(position_quantity) or Decimal("0")
    outcome = UNCHANGED if old.quantize(_QUANT) == new.quantize(_QUANT) else CHANGED
    return QuantityChange(outcome, _text(old), _text(new), unit)


def plan_change(position_quantity: object, position_unit: str, measurement: Any) -> QuantityChange:
    """Decide the measured (net) quantity of a position from its measurement, without writing.

    The same unit rule as a first link (:mod:`app.modules.boq.link_quantity`);
    where that refuses, the position is left alone and the outcome says so.
    """
    value, m_unit = reported_quantity(measurement)
    if value is None:
        return QuantityChange(SKIPPED_NO_VALUE)
    try:
        linked = resolve_link_quantity(value, m_unit, position_unit)
    except LinkUnitMismatchError:
        return QuantityChange(SKIPPED_UNIT, unit=position_unit)
    return _decide(position_quantity, linked.quantity, linked.unit)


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
        part = plan_change("0", unit, measurement)
        if part.outcome == SKIPPED_NO_VALUE:
            continue
        if part.outcome == SKIPPED_UNIT:
            return part
        unit = unit or part.unit
        total += Decimal(part.new_quantity)
        counted += 1
    if counted == 0:
        return QuantityChange(SKIPPED_NO_VALUE)
    return _decide(position_quantity, total, unit)


def _net_note(position: Position) -> str:
    return "" if position.net_quantity is None else f"{_NET_NOTE}{position.net_quantity}"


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

        The measured figure is a net quantity: a line in factor mode stores it as
        such and is priced at net x factor, exactly as a fresh link writes it. The
        returned old and new quantities are the priced ones.
        """
        position = await self.session.get(Position, position_id)
        if position is None:
            return QuantityChange(SKIPPED_MISSING)
        locked = (
            await self.session.execute(select(BOQ.is_locked).where(BOQ.id == position.boq_id))
        ).scalar_one_or_none()
        if locked:
            return QuantityChange(SKIPPED_LOCKED, old_quantity=str(position.quantity))
        shapes = list(measurement) if isinstance(measurement, list | tuple) else [measurement]
        if await is_header(self.session, position):
            return QuantityChange(SKIPPED_UNIT, unit=position.unit)
        plan = plan_change_many(position.quantity, position.unit, shapes)
        if plan.outcome not in (CHANGED, UNCHANGED):
            return plan
        linked = LinkedQuantity(Decimal(plan.new_quantity), plan.unit)
        change = _decide(position.quantity, await factored_quantity(self.session, position, linked), plan.unit)
        if change.outcome != CHANGED:
            return change
        if not force and await self._is_overridden(position):
            # The estimator typed their own figure after the last takeoff write:
            # keep it, the takeoff panel shows the difference with an update action.
            return QuantityChange(SKIPPED_OVERRIDDEN, change.old_quantity, change.new_quantity, change.unit)
        source_ref = str(getattr(shapes[0], "id", "") or "")
        await write_linked_quantity(self.session, position, linked)
        self.session.add(
            BOQQuantityHistory(
                position_id=position.id,
                boq_id=position.boq_id,
                old_quantity=change.old_quantity,
                new_quantity=change.new_quantity,
                unit=position.unit,
                source=source,
                source_ref=source_ref,
                note=_net_note(position),
                changed_by=str(user_id) if user_id else None,
            )
        )
        await self.session.flush()
        return change

    async def _is_overridden(self, position: Position) -> bool:
        """True when the position quantity no longer equals the last figure the takeoff wrote.

        No takeoff history at all means a legacy link: it follows, as before. On a
        line in factor mode the net figures are compared, so a new factor is not
        mistaken for a quantity typed by hand.
        """
        stmt = (
            select(BOQQuantityHistory.new_quantity, BOQQuantityHistory.note)
            .where(
                BOQQuantityHistory.position_id == position.id,
                BOQQuantityHistory.source.in_((SOURCE_SYNC, SOURCE_LINK)),
            )
            .order_by(BOQQuantityHistory.created_at.desc())
            .limit(1)
        )
        last = (await self.session.execute(stmt)).first()
        if last is None:
            return False
        if position.net_quantity is not None and last.note.startswith(_NET_NOTE):
            written = _decimal(last.note.removeprefix(_NET_NOTE))
            current = _decimal(position.net_quantity)
        else:
            written = _decimal(last.new_quantity)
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
                note=_net_note(position),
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
