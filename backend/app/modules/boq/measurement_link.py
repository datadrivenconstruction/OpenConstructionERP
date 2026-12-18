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

import contextlib
import logging
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from fastapi import HTTPException, status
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
#: A quantity written straight from a group of drawing entities; no sum may replace it unasked.
SOURCE_GROUP = "drawing_group"

# Outcomes of a sync of one position.
CHANGED = "changed"
UNCHANGED = "unchanged"
SKIPPED_LOCKED = "skipped_locked"
SKIPPED_NO_VALUE = "skipped_no_value"
SKIPPED_UNIT = "skipped_unit"
SKIPPED_MISSING = "skipped_missing"
SKIPPED_OVERRIDDEN = "skipped_overridden"
#: The linked measurement belongs to another project than the position.
SKIPPED_FOREIGN = "skipped_foreign"
#: No measurement feeds the position (any more): its quantity stays as it is.
SKIPPED_UNLINKED = "skipped_unlinked"

#: Outcomes the estimator has to act on: a linked position does not follow its drawing.
BLOCKED = (SKIPPED_NO_VALUE, SKIPPED_UNIT, SKIPPED_FOREIGN)

#: History note of a line in factor mode: the net quantity the takeoff wrote, next to the priced figures.
_NET_NOTE = "net_quantity="


@dataclass(frozen=True)
class DrawingMark:
    """A DWG annotation as a shape that feeds a position: its real quantity, next to the PDF measurements."""

    id: uuid.UUID | None
    project_id: uuid.UUID
    value: Decimal | None
    unit: str
    is_deduction: bool = False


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

    if isinstance(measurement, DrawingMark):
        return measurement.value, measurement.unit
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
    #: Measurement that keeps the position from following, when one does.
    blocked_by: str = ""


def _id(measurement: Any) -> str:
    return str(getattr(measurement, "id", "") or "")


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
        return QuantityChange(SKIPPED_NO_VALUE, blocked_by=_id(measurement))
    try:
        linked = resolve_link_quantity(value, m_unit, position_unit)
    except LinkUnitMismatchError:
        return QuantityChange(SKIPPED_UNIT, unit=position_unit, blocked_by=_id(measurement))
    return _decide(position_quantity, linked.quantity, linked.unit)


def plan_change_many(position_quantity: object, position_unit: str, measurements: list[Any]) -> QuantityChange:
    """Decide the quantity of a position fed by several shapes: the sum, each restated in the position unit.

    An opening (deduction) is no bill quantity and is left out. A shape without a
    value, or one that cannot be stated in the position unit, leaves the whole
    position alone: a partial sum would look like a complete one.
    """
    shapes = [m for m in measurements if not getattr(m, "is_deduction", False)]
    if not shapes:
        return QuantityChange(SKIPPED_UNLINKED, unit=position_unit)
    total = Decimal("0")
    unit = position_unit
    for measurement in shapes:
        part = plan_change("0", unit, measurement)
        if part.outcome in BLOCKED:
            return part
        unit = (unit or "").strip() or part.unit
        total += Decimal(part.new_quantity)
    return _decide(position_quantity, total, unit)


def _net_note(position: Position) -> str:
    return "" if position.net_quantity is None else f"{_NET_NOTE}{position.net_quantity}"


class MeasurementLinkService:
    """Writes the quantity of linked positions and their history."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def linked_shapes(self, position_ids: list[uuid.UUID]) -> dict[str, list[Any]]:
        """PDF measurements and DWG marks that feed each position, keyed by position id.

        A rejected proposal does not count, and neither does a measurement carried
        to a new revision that nobody confirmed: its original still feeds the line.
        Rows of another project are returned too; :meth:`own_shapes` drops them.
        """
        from app.modules.dwg_takeoff.service import DwgTakeoffService
        from app.modules.takeoff.carry_over import is_carried_pending
        from app.modules.takeoff.models import TakeoffMeasurement

        out: dict[str, list[Any]] = {}
        ids = [str(p) for p in position_ids]
        for start in range(0, len(ids), 500):
            stmt = (
                select(TakeoffMeasurement)
                .where(
                    TakeoffMeasurement.linked_boq_position_id.in_(ids[start : start + 500]),
                    TakeoffMeasurement.review_status != "rejected",
                )
                .order_by(TakeoffMeasurement.created_at, TakeoffMeasurement.id)
            )
            for row in (await self.session.execute(stmt)).scalars():
                if not is_carried_pending(row):
                    out.setdefault(str(row.linked_boq_position_id), []).append(row)
        for position_id, marks in (await DwgTakeoffService(self.session).linked_marks(ids)).items():
            out.setdefault(position_id, []).extend(marks)
        return out

    @staticmethod
    def own_shapes(shapes: list[Any], project_id: Any) -> list[Any]:
        """The shapes of the position's own project. A stored link across projects never writes."""
        own = [m for m in shapes if str(m.project_id) == str(project_id)]
        if len(own) != len(shapes):
            logger.warning("Ignored %d measurement link(s) from another project", len(shapes) - len(own))
        return own

    async def plan_with(self, position: Position, measurement: Any) -> QuantityChange:
        """The net quantity of a position once ``measurement`` feeds it next to the shapes already linked."""
        linked = (await self.linked_shapes([position.id])).get(str(position.id), [])
        others = [m for m in self.own_shapes(linked, measurement.project_id) if m.id != measurement.id]
        return plan_change_many(position.quantity, position.unit, [*others, measurement])

    async def plan_total(self, position: Position, shape: Any, own: LinkedQuantity) -> LinkedQuantity:
        """What a push writes: ``own`` (the shape in the position unit) plus everything already linked.

        Raises:
            HTTPException: 422 when another linked shape keeps the sum from being complete.
        """
        change = await self.plan_with(position, shape)
        if change.outcome in BLOCKED:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=(
                    f"Position {position.ordinal}: another linked measurement has no quantity in its unit. "
                    "Correct or unlink it first."
                ),
            )
        return LinkedQuantity(Decimal(change.new_quantity), own.unit)

    async def resync(self, position_ids: Iterable[object], *, only_followed: bool = False) -> None:
        """Bring positions back to the sum of the shapes still linked to them."""
        for raw in {str(p) for p in position_ids if p}:
            with contextlib.suppress(ValueError):
                await self.sync_position(uuid.UUID(raw), only_followed=only_followed)

    async def sync_position(
        self,
        position_id: uuid.UUID,
        *,
        shapes: list[Any] | None = None,
        user_id: str | None = None,
        source: str = SOURCE_SYNC,
        force: bool = False,
        only_followed: bool = False,
    ) -> QuantityChange:
        """Write the sum of the linked measurements into one position and record the change.

        ``shapes`` are the rows of :meth:`linked_shapes` when the caller has them.
        ``only_followed`` leaves a position alone that no takeoff ever wrote, for a
        link that arrives with a new measurement. ``force`` is the estimator's explicit "Update from
        takeoff": it overwrites a hand-typed figure, and the history row it writes
        becomes the new baseline, so the position follows the drawing again.

        The measured figure is a net quantity: a line in factor mode stores it as
        such and is priced at net x factor, exactly as a fresh link writes it. The
        returned old and new quantities are the priced ones.
        """
        position = await self.session.get(Position, position_id)
        if position is None:
            return QuantityChange(SKIPPED_MISSING)
        locked, project_id = (
            await self.session.execute(select(BOQ.is_locked, BOQ.project_id).where(BOQ.id == position.boq_id))
        ).one()
        linked_rows = shapes
        if linked_rows is None:
            linked_rows = (await self.linked_shapes([position_id])).get(str(position_id), [])
        shapes = self.own_shapes(linked_rows, project_id)
        if linked_rows and not shapes:
            return QuantityChange(SKIPPED_FOREIGN, unit=position.unit, blocked_by=_id(linked_rows[0]))
        shapes = [m for m in shapes if not m.is_deduction]
        if not shapes:
            return QuantityChange(SKIPPED_UNLINKED, unit=position.unit)
        if locked:
            return QuantityChange(SKIPPED_LOCKED, old_quantity=str(position.quantity))
        if only_followed and await self._last_written(position) is None:
            return QuantityChange(SKIPPED_OVERRIDDEN, old_quantity=str(position.quantity), unit=position.unit)
        if await is_header(self.session, position):
            return QuantityChange(SKIPPED_UNIT, unit=position.unit)
        plan = plan_change_many(position.quantity, position.unit, shapes)
        if plan.outcome not in (CHANGED, UNCHANGED):
            logger.warning("Position %s not synced: %s (measurement %s)", position_id, plan.outcome, plan.blocked_by)
            return plan
        linked = LinkedQuantity(Decimal(plan.new_quantity), plan.unit)
        change = _decide(position.quantity, await factored_quantity(self.session, position, linked), plan.unit)
        if change.outcome != CHANGED:
            return change
        if not force and await self._is_overridden(position, shapes):
            # The estimator typed their own figure after the last takeoff write:
            # keep it, the takeoff panel shows the difference with an update action.
            return QuantityChange(SKIPPED_OVERRIDDEN, change.old_quantity, change.new_quantity, change.unit)
        source_ref = _id(shapes[-1])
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

    async def _is_overridden(self, position: Position, shapes: list[Any]) -> bool:
        """True when the position quantity no longer equals the last figure the takeoff wrote.

        No takeoff history at all means a legacy link: a measurement link follows, as
        before, while a drawing mark never wrote unasked and may sit beside a figure
        typed by hand, so it waits for the explicit update. On a
        line in factor mode the net figures are compared, so a new factor is not
        mistaken for a quantity typed by hand.
        """
        last = await self._last_written(position)
        if last is None:
            return any(isinstance(shape, DrawingMark) for shape in shapes)
        if last.source == SOURCE_GROUP:
            return True
        if position.net_quantity is not None and last.note.startswith(_NET_NOTE):
            written = _decimal(last.note.removeprefix(_NET_NOTE))
            current = _decimal(position.net_quantity)
        else:
            written = _decimal(last.new_quantity)
            current = _decimal(position.quantity)
        if written is None or current is None:
            return False
        return abs(written - current) > _QUANT

    async def _last_written(self, position: Position) -> Any:
        """Quantity and note of the last figure the takeoff wrote, or ``None``."""
        stmt = (
            select(BOQQuantityHistory.new_quantity, BOQQuantityHistory.note, BOQQuantityHistory.source)
            .where(
                BOQQuantityHistory.position_id == position.id,
                BOQQuantityHistory.source.in_((SOURCE_SYNC, SOURCE_LINK, SOURCE_GROUP)),
            )
            .order_by(BOQQuantityHistory.created_at.desc())
            .limit(1)
        )
        return (await self.session.execute(stmt)).first()

    async def record_link(
        self,
        position_id: uuid.UUID,
        measurement: Any,
        *,
        old_quantity: object,
        user_id: str | None = None,
        source: str = SOURCE_LINK,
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
                source=source,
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
        return await self.sync_position(position_id, user_id=user_id)

    async def _boq_shapes(self, boq_id: uuid.UUID) -> dict[str, list[Any]]:
        ids = (await self.session.execute(select(Position.id).where(Position.boq_id == boq_id))).scalars()
        return await self.linked_shapes(list(ids))

    async def sync_boq(self, boq_id: uuid.UUID, *, user_id: str | None = None) -> dict[str, Any]:
        """Sync every linked position of a bill: outcome counts, the changed rows and the ones left out."""
        counts: dict[str, int] = {}
        changed: list[dict[str, str]] = []
        skipped: list[dict[str, str]] = []
        for position_id, shapes in (await self._boq_shapes(boq_id)).items():
            result = await self.sync_position(uuid.UUID(position_id), shapes=shapes, user_id=user_id)
            counts[result.outcome] = counts.get(result.outcome, 0) + 1
            if result.outcome == CHANGED:
                changed.append(
                    {
                        "position_id": position_id,
                        "old_quantity": result.old_quantity,
                        "new_quantity": result.new_quantity,
                    }
                )
            elif result.outcome in BLOCKED:
                position = await self.session.get(Position, uuid.UUID(position_id))
                skipped.append(
                    {
                        "position_id": position_id,
                        "ordinal": position.ordinal if position else "",
                        "outcome": result.outcome,
                        "unit": result.unit,
                        "measurement_id": result.blocked_by,
                    }
                )
        return {"counts": counts, "changed": changed, "skipped": skipped}

    async def boq_links(self, boq_id: uuid.UUID) -> list[dict[str, str | None]]:
        """Every measurement that feeds a line of the bill, its net quantity stated in the line's unit.

        ``quantity`` is ``None`` for a shape that cannot be summed; ``outcome`` says why.
        """
        project_id = (await self.session.execute(select(BOQ.project_id).where(BOQ.id == boq_id))).scalar_one()
        out: list[dict[str, str | None]] = []
        for position_id, shapes in (await self._boq_shapes(boq_id)).items():
            position = await self.session.get(Position, uuid.UUID(position_id))
            for shape in self.own_shapes(shapes, project_id):
                if position is None or shape.is_deduction:
                    continue
                part = plan_change("0", position.unit, shape)
                blocked = part.outcome in BLOCKED
                out.append(
                    {
                        "position_id": position_id,
                        "measurement_id": _id(shape),
                        "quantity": None if blocked else part.new_quantity,
                        "outcome": part.outcome if blocked else "ok",
                    }
                )
        return out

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
