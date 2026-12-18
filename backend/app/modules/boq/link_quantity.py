# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""One unit rule for every takeoff quantity written into an existing bill position.

Shared by the PDF takeoff link, the DWG annotation link and the DWG group link;
``frontend/src/features/takeoff/lib/link-units.ts`` is the browser twin.

* Same dimension: the quantity is restated in the position's own unit, so the
  unit rate keeps its meaning.
* Another dimension, a lump sum or a unit nobody can convert: refused.
* A line without a unit takes the measured unit. A section header takes nothing.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import TYPE_CHECKING, Any

from fastapi import HTTPException, status
from sqlalchemy import select

from app.core.unit_conversion import convert_between, unit_dimension

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

_QUANT = Decimal("0.0001")

#: Spellings of a lump sum, compared without dots, spaces and hyphens.
LUMP_SUM_UNITS = frozenset({"lsum", "ls", "lump", "lumpsum", "job", "psch", "pausch", "pauschal"})

DIMENSION = "dimension"
LUMP_SUM = "lump_sum"
UNKNOWN_UNIT = "unknown_unit"

_HINT = "Choose another position or create a new one."


class LinkUnitMismatchError(ValueError):
    """The measured quantity cannot be stated in the position's unit."""

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason


@dataclass(frozen=True)
class LinkedQuantity:
    """A measured quantity as the position will hold it."""

    quantity: Decimal
    unit: str


def _to_storage(value: Decimal) -> Decimal:
    """Round to the 4 decimals a position stores; a shorter figure keeps its own spelling."""
    rounded = value.quantize(_QUANT, rounding=ROUND_HALF_UP)
    return value if rounded == value else rounded


def _is_lump_sum(unit: str) -> bool:
    return unit.lower().replace(".", "").replace(" ", "").replace("-", "") in LUMP_SUM_UNITS


def resolve_link_quantity(value: Any, measured_unit: str | None, position_unit: str | None) -> LinkedQuantity:
    """State ``value`` in the position's unit.

    Raises:
        LinkUnitMismatchError: When the units measure different things, the
            position is a lump sum, or either unit has no known conversion.
    """
    amount = Decimal(str(value))
    measured = (measured_unit or "").strip()
    target = (position_unit or "").strip()
    if not target:
        if not measured:
            raise LinkUnitMismatchError(UNKNOWN_UNIT, f"The measurement has no unit. {_HINT}")
        return LinkedQuantity(_to_storage(amount), measured)
    if _is_lump_sum(target):
        raise LinkUnitMismatchError(
            LUMP_SUM, f"The position is a lump sum ({target}) and cannot take a measured quantity. {_HINT}"
        )
    measured_dim = unit_dimension(measured)
    target_dim = unit_dimension(target)
    if measured_dim and target_dim and measured_dim != target_dim:
        raise LinkUnitMismatchError(
            DIMENSION,
            f"A measured {measured_dim} in {measured} cannot fill a position measured in {target} "
            f"({target_dim}). {_HINT}",
        )
    converted = convert_between(amount, measured, target) if measured else None
    if converted is None:
        raise LinkUnitMismatchError(
            UNKNOWN_UNIT, f"A quantity in {measured or 'an unknown unit'} cannot be converted to {target}. {_HINT}"
        )
    return LinkedQuantity(_to_storage(converted), target)


async def position_in_project(session: AsyncSession, position_id: Any, project_id: Any) -> Any:
    """The position, or a 404 when it is missing or belongs to another project."""
    from app.modules.boq.models import BOQ, Position

    try:
        wanted = uuid.UUID(str(position_id))
    except ValueError:
        wanted = None
    row = None
    if wanted is not None:
        stmt = select(Position).join(BOQ, BOQ.id == Position.boq_id)
        stmt = stmt.where(Position.id == wanted, BOQ.project_id == uuid.UUID(str(project_id)))
        row = (await session.execute(stmt)).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="BOQ position not found")
    return row


async def is_header(session: AsyncSession, position: Any) -> bool:
    """True for a section header. A row without a unit is one only when it has rows below it.

    An empty line somebody just added reads the same otherwise, and it may take a quantity.
    """
    from app.modules.boq.models import Position
    from app.modules.boq.service import _is_section

    if not _is_section(position):
        return False
    if (position.unit or "").strip():
        return True
    child = await session.execute(select(Position.id).where(Position.parent_id == position.id).limit(1))
    return child.first() is not None


async def plan_linked_quantity(
    session: AsyncSession, position: Any, value: Any, measured_unit: str | None
) -> LinkedQuantity:
    """:func:`resolve_link_quantity` for a stored position, as a 422 the caller can show.

    Call it before the link row is written, so a refused link leaves nothing half done.
    """
    if await is_header(session, position):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Position {position.ordinal} is a section header and takes no quantity. {_HINT}",
        )
    try:
        return resolve_link_quantity(value, measured_unit, position.unit)
    except LinkUnitMismatchError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=f"Position {position.ordinal}: {exc}"
        ) from exc


async def factored_quantity(session: AsyncSession, position: Any, linked: LinkedQuantity) -> Decimal:
    """The priced quantity: the measured (net) one, times the factor when the line is in factor mode."""
    from app.modules.boq.quantity_factor import priced_quantity
    from app.modules.boq.service import BOQService

    if position.net_quantity is None:
        return linked.quantity
    factor = await BOQService(session)._effective_quantity_factor(  # noqa: SLF001 - the BOQ factor rule
        position.boq_id, position.parent_id, position.quantity_factor
    )
    return Decimal(priced_quantity(linked.quantity, factor))


async def write_linked_quantity(session: AsyncSession, position: Any, linked: LinkedQuantity) -> None:
    """Store a planned quantity and recompute the total.

    A measured quantity is a net quantity: on a line in factor mode it goes into
    ``net_quantity`` and the priced quantity is net x factor.
    """
    from app.modules.boq.service import BOQService

    service = BOQService(session)
    fields: dict[str, Any] = {"quantity": str(await factored_quantity(session, position, linked))}
    if position.net_quantity is not None:
        fields["net_quantity"] = str(linked.quantity)
    if not (position.unit or "").strip():
        fields["unit"] = linked.unit
    await service.position_repo.update_fields(position.id, **fields)
    await session.refresh(position)
    await service._recompute_position_total(position)  # noqa: SLF001 - the canonical recompute path
