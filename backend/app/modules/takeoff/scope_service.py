# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The scope list of a project's takeoff: what must be measured, by whom, and what is still open."""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Iterable
from decimal import Decimal, InvalidOperation
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import noload

from app.modules.boq.budget_basis import is_priced_leaf, is_section_row
from app.modules.boq.models import BOQ, Position
from app.modules.delivery_model.models import ContractPackage
from app.modules.takeoff import scope_math
from app.modules.takeoff.models import TakeoffMeasurement, TakeoffScopeItem
from app.modules.takeoff.schemas import ScopeItemCreate, ScopeItemUpdate

MAX_LINES = 50


def _refuse(code: str, message: str, http_status: int = status.HTTP_422_UNPROCESSABLE_CONTENT) -> HTTPException:
    return HTTPException(status_code=http_status, detail={"code": code, "message": message})


def _uuid(value: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


def _number(value: Any) -> Decimal:
    try:
        return Decimal(str(value or 0))
    except InvalidOperation:
        return Decimal(0)


def _is_priced(position: Position) -> bool:
    """Whether the line puts money into the bill."""
    if not is_priced_leaf(position):
        return False
    return any(_number(v) for v in (position.total, position.unit_rate))


class ScopeService:
    """Read and edit the scope list; states and quantities are derived on every read."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def view(self, project_id: uuid.UUID) -> dict[str, Any]:
        """The list with state, quantity and BOQ lines per item, the progress and the findings."""
        items = (
            (
                await self.session.execute(
                    select(TakeoffScopeItem)
                    .where(TakeoffScopeItem.project_id == project_id)
                    .order_by(TakeoffScopeItem.trade, TakeoffScopeItem.created_at, TakeoffScopeItem.id)
                )
            )
            .scalars()
            .all()
        )
        measurements = (
            (await self.session.execute(select(TakeoffMeasurement).where(TakeoffMeasurement.project_id == project_id)))
            .scalars()
            .all()
        )
        groups: dict[str, list[TakeoffMeasurement]] = defaultdict(list)
        for m in measurements:
            if scope_math.counts(m):
                groups[scope_math.group_key(m.group_name)].append(m)

        shared = self._groups_priced_by_us(items)
        wanted: dict[uuid.UUID, set[uuid.UUID]] = {}
        for item in items:
            key = scope_math.group_key(item.measurement_group)
            if item.boq_position_id is not None:
                wanted[item.id] = {item.boq_position_id}
            elif item.responsibility in (scope_math.OTHERS, scope_math.EXCLUDED) and key in shared:
                # Labour and material of one pipe share its measurements; the line they feed is ours, not theirs.
                wanted[item.id] = set()
            else:
                wanted[item.id] = {p for m in groups.get(key, []) if (p := _uuid(m.linked_boq_position_id))}
        lines = await self._lines(project_id, set().union(*wanted.values()) if wanted else set())

        rows = []
        for item in items:
            derived = scope_math.derive(
                item.responsibility, item.unit, groups.get(scope_math.group_key(item.measurement_group), [])
            )
            found = [lines[p] for p in wanted[item.id] if p in lines]
            rows.append(
                {
                    "id": item.id,
                    "trade": item.trade,
                    "zone": item.zone,
                    "title": item.title,
                    "unit": item.unit,
                    "responsibility": item.responsibility,
                    "reason": item.reason,
                    "package_id": item.package_id,
                    "measurement_group": item.measurement_group,
                    "boq_position_id": item.boq_position_id,
                    **derived,
                    "boq_lines": sorted(found, key=lambda x: x["ordinal"]),
                }
            )
        packages = await self.session.execute(
            select(ContractPackage.id, ContractPackage.code, ContractPackage.title)
            .where(ContractPackage.project_id == project_id)
            .order_by(ContractPackage.sort_order, ContractPackage.code)
        )
        return {
            "items": rows,
            "progress": scope_math.progress([r["status"] for r in rows]),
            "findings": scope_math.findings(rows),
            "groups": sorted({" ".join(g[0].group_name.split()) for key, g in groups.items() if key}),
            "packages": [{"id": p.id, "code": p.code, "title": p.title} for p in packages],
            "basis": await self._basis_state(project_id),
        }

    @staticmethod
    def _groups_priced_by_us(items: Iterable[TakeoffScopeItem]) -> set[str]:
        return {
            scope_math.group_key(i.measurement_group)
            for i in items
            if i.responsibility in (scope_math.OWN, scope_math.SUBCONTRACT)
            and scope_math.group_key(i.measurement_group)
        }

    async def _lines(self, project_id: uuid.UUID, ids: set[uuid.UUID]) -> dict[uuid.UUID, dict[str, Any]]:
        """The BOQ lines of the project among ``ids``: code, wording and whether they carry a price, no amounts."""
        if not ids:
            return {}
        found = await self.session.execute(
            select(Position)
            .join(BOQ, Position.boq_id == BOQ.id)
            .where(BOQ.project_id == project_id, Position.id.in_(ids))
            .options(noload(Position.children), noload(Position.parent))
        )
        return {
            p.id: {
                "position_id": p.id,
                "ordinal": p.ordinal or "",
                "description": p.description or "",
                "priced": _is_priced(p),
            }
            for p in found.scalars()
        }

    async def search_lines(self, project_id: uuid.UUID, query: str) -> dict[str, Any]:
        """BOQ lines of the project whose code or wording contains ``query``, sections left out."""
        stmt = (
            select(Position)
            .join(BOQ, Position.boq_id == BOQ.id)
            .where(BOQ.project_id == project_id)
            .order_by(BOQ.created_at, Position.sort_order, Position.ordinal)
            .limit(MAX_LINES * 4)
            .options(noload(Position.children), noload(Position.parent))
        )
        if text := query.strip():
            stmt = stmt.where(
                or_(
                    Position.ordinal.icontains(text, autoescape=True),
                    Position.description.icontains(text, autoescape=True),
                )
            )
        rows = [p for p in (await self.session.execute(stmt)).scalars() if not is_section_row(p)]
        return {
            "items": [
                {"position_id": p.id, "ordinal": p.ordinal or "", "description": p.description or ""}
                for p in rows[:MAX_LINES]
            ],
            "truncated": len(rows) > MAX_LINES,
        }

    async def get(self, item_id: uuid.UUID) -> TakeoffScopeItem | None:
        """One item, or None."""
        return await self.session.get(TakeoffScopeItem, item_id)

    async def create(self, data: ScopeItemCreate, user_id: str) -> TakeoffScopeItem:
        """Put one item on the list."""
        item = TakeoffScopeItem(**data.model_dump(), created_by=user_id)
        await self._check(item, {"package_id", "boq_position_id"})
        self.session.add(item)
        await self.session.flush()
        return item

    async def update(self, item: TakeoffScopeItem, data: ScopeItemUpdate) -> TakeoffScopeItem:
        """Change the fields that were sent, and only those."""
        changes = data.model_dump(exclude_unset=True)
        links = {"package_id", "boq_position_id"}
        # A package or line deleted since must not block an edit of something else.
        changed = {f for f in links & changes.keys() if changes[f] != getattr(item, f)}
        for field, value in changes.items():
            if value is None and field not in links:
                continue
            setattr(item, field, value)
        # A refused change must not reach the database with a later flush.
        with self.session.no_autoflush:
            try:
                await self._check(item, changed)
            except HTTPException:
                self.session.expire(item)
                raise
        await self.session.flush()
        return item

    async def _check(self, item: TakeoffScopeItem, links: set[str]) -> None:
        """Refuse an exclusion without a reason, and those of ``links`` that point outside the project."""
        if item.responsibility == scope_math.EXCLUDED and not (item.reason or "").strip():
            raise _refuse("excluded_needs_reason", "An excluded item needs a reason.")
        if "package_id" in links and item.package_id is not None:
            package = select(ContractPackage.id).where(
                ContractPackage.id == item.package_id, ContractPackage.project_id == item.project_id
            )
            if (await self.session.execute(package)).scalar_one_or_none() is None:
                raise _refuse("package_not_found", "Package not found in this project.", status.HTTP_404_NOT_FOUND)
        if (
            "boq_position_id" in links
            and item.boq_position_id is not None
            and not await self._lines(item.project_id, {item.boq_position_id})
        ):
            raise _refuse("boq_line_not_found", "BOQ line not found in this project.", status.HTTP_404_NOT_FOUND)

    async def delete(self, item: TakeoffScopeItem) -> None:
        """Take an item off the list; its measurements stay."""
        await self.session.delete(item)
        await self.session.flush()

    # ── Exclusions of the basis of estimate ──────────────────────────────

    async def _basis(self, project_id: uuid.UUID, *, lock: bool = False) -> Any:
        from app.modules.estimate_basis.models import EstimateBasis

        stmt = (
            select(EstimateBasis)
            .where(EstimateBasis.project_id == project_id)
            .order_by(EstimateBasis.created_at.desc())
            .limit(1)
        )
        return (await self.session.execute(stmt.with_for_update() if lock else stmt)).scalar_one_or_none()

    async def _basis_state(self, project_id: uuid.UUID) -> str:
        """``none``, ``final`` or ``draft``: whether the newest basis of estimate can take the exclusions."""
        doc = await self._basis(project_id)
        return "none" if doc is None else "final" if doc.status == "final" else "draft"

    async def copy_exclusions(self, project_id: uuid.UUID) -> dict[str, int]:
        """Copy the excluded items to the exclusions of the newest basis of estimate, each one once.

        The line carries the id of its scope item, so a second click adds nothing and leaves an edited wording
        alone. A signed-off basis is not touched.
        """
        doc = await self._basis(project_id, lock=True)
        if doc is None:
            raise _refuse("no_estimate_basis", "This project has no basis of estimate yet.", status.HTTP_409_CONFLICT)
        if doc.status == "final":
            raise _refuse("estimate_basis_final", "The basis of estimate is final.", status.HTTP_409_CONFLICT)
        items = await self.session.execute(
            select(TakeoffScopeItem)
            .where(TakeoffScopeItem.project_id == project_id, TakeoffScopeItem.responsibility == scope_math.EXCLUDED)
            .order_by(TakeoffScopeItem.trade, TakeoffScopeItem.created_at, TakeoffScopeItem.id)
        )
        existing = list(doc.exclusions or [])
        known = {x.get("id") for x in existing}
        new = [
            {
                "id": f"scope-{item.id}",
                "category": "exclusion",
                "text": self._exclusion_text(item),
                "trade_code": None,
                "trade_label": item.trade or None,
                "basis": "takeoff_scope",
                "source": "manual",
                "enabled": True,
                "linked_task_id": None,
            }
            for item in items.scalars()
            if f"scope-{item.id}" not in known
        ]
        if new:
            doc.exclusions = [*existing, *new]
            await self.session.flush()
        return {"copied": len(new)}

    @staticmethod
    def _exclusion_text(item: TakeoffScopeItem) -> str:
        what = f"{item.title} ({item.zone})" if item.zone else item.title
        return f"{what}: {item.reason.strip()}"[:2000]
