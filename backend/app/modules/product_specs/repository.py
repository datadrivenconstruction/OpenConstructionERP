# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Data access for product specs and the cross-module reads they need."""

from __future__ import annotations

import uuid
from decimal import Decimal

from sqlalchemy import String, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.allowances.models import Allowance
from app.modules.assemblies.models import Assembly, Component
from app.modules.bim_hub.models import BIMElement, BIMModel, BOQElementLink
from app.modules.boq.models import BOQ, Position
from app.modules.estimate_basis.models import EstimateBasis
from app.modules.product_specs.models import (
    ProductSpec,
    ProductSpecCandidate,
    ProductSpecEvent,
    ProductSpecPositionLink,
)
from app.modules.supplier_catalogs.models import CatalogEntry, CatalogItem, CatalogItemAttachment, PriceList


class ProductSpecRepository:
    """Queries for the product-spec tables and the rows they reference."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list_for_project(self, project_id: uuid.UUID, status: str | None = None) -> list[ProductSpec]:
        stmt = select(ProductSpec).where(ProductSpec.project_id == project_id)
        if status:
            stmt = stmt.where(ProductSpec.status == status)
        return list((await self.session.execute(stmt.order_by(ProductSpec.code))).scalars().all())

    async def get(self, spec_id: uuid.UUID) -> ProductSpec | None:
        return await self.session.get(ProductSpec, spec_id)

    async def get_by_code(self, project_id: uuid.UUID, code: str) -> ProductSpec | None:
        stmt = select(ProductSpec).where(ProductSpec.project_id == project_id, ProductSpec.code == code)
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_candidate(self, candidate_id: uuid.UUID) -> ProductSpecCandidate | None:
        return await self.session.get(ProductSpecCandidate, candidate_id)

    async def list_events(self, spec_id: uuid.UUID) -> list[ProductSpecEvent]:
        stmt = (
            select(ProductSpecEvent)
            .where(ProductSpecEvent.spec_id == spec_id)
            .order_by(ProductSpecEvent.created_at.desc())
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def swap_events(self, spec_ids: list[uuid.UUID]) -> list[ProductSpecEvent]:
        """Supplier substitutions and rate changes recorded for the given specs."""
        if not spec_ids:
            return []
        stmt = select(ProductSpecEvent).where(
            ProductSpecEvent.spec_id.in_(spec_ids), ProductSpecEvent.action.in_(("supplier_changed", "rate_changed"))
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def get_catalog_item(self, item_id: uuid.UUID) -> CatalogItem | None:
        return await self.session.get(CatalogItem, item_id)

    async def best_catalog_price(self, item_id: uuid.UUID) -> tuple[Decimal, str] | None:
        """Lowest listed unit price for an item with its price-list currency."""
        stmt = (
            select(CatalogEntry.unit_price, PriceList.currency)
            .join(PriceList, PriceList.id == CatalogEntry.price_list_id)
            .where(CatalogEntry.catalog_item_id == item_id)
            .order_by(CatalogEntry.unit_price.asc())
            .limit(1)
        )
        row = (await self.session.execute(stmt)).first()
        return (Decimal(str(row[0])), row[1] or "") if row else None

    async def positions_in_project(self, project_id: uuid.UUID, position_ids: list[uuid.UUID]) -> list[Position]:
        """Positions with the given ids whose bill belongs to ``project_id``."""
        if not position_ids:
            return []
        stmt = (
            select(Position)
            .join(BOQ, BOQ.id == Position.boq_id)
            .where(BOQ.project_id == project_id, Position.id.in_(position_ids))
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def positions_by_ids(self, position_ids: list[uuid.UUID]) -> list[Position]:
        if not position_ids:
            return []
        stmt = select(Position).where(Position.id.in_(position_ids))
        return list((await self.session.execute(stmt)).scalars().all())

    async def add_links(self, spec: ProductSpec, position_ids: list[uuid.UUID]) -> None:
        have = {link.boq_position_id for link in spec.position_links}
        for pid in position_ids:
            if pid not in have:
                spec.position_links.append(ProductSpecPositionLink(spec_id=spec.id, boq_position_id=pid))
                have.add(pid)

    async def specs_for_positions(self, position_ids: list[uuid.UUID]) -> dict[uuid.UUID, list[str]]:
        if not position_ids:
            return {}
        stmt = (
            select(ProductSpecPositionLink.boq_position_id, ProductSpec.code)
            .join(ProductSpec, ProductSpec.id == ProductSpecPositionLink.spec_id)
            .where(ProductSpecPositionLink.boq_position_id.in_(position_ids))
        )
        out: dict[uuid.UUID, list[str]] = {}
        for pid, code in (await self.session.execute(stmt)).all():
            out.setdefault(pid, []).append(code)
        return out

    # ── BIM element <-> position <-> assembly component ─────────────────────

    async def element_project(self, element_id: uuid.UUID) -> uuid.UUID | None:
        stmt = (
            select(BIMModel.project_id)
            .join(BIMElement, BIMElement.model_id == BIMModel.id)
            .where(BIMElement.id == element_id)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def positions_for_element(self, element_id: uuid.UUID) -> list[Position]:
        stmt = (
            select(Position)
            .join(BOQElementLink, BOQElementLink.boq_position_id == Position.id)
            .where(BOQElementLink.bim_element_id == element_id)
            .order_by(Position.ordinal)
        )
        return list((await self.session.execute(stmt)).scalars().unique().all())

    async def components_for_assemblies(self, assembly_ids: list[uuid.UUID]) -> dict[uuid.UUID, list[Component]]:
        if not assembly_ids:
            return {}
        stmt = (
            select(Component)
            .where(Component.assembly_id.in_(assembly_ids))
            .order_by(Component.assembly_id, Component.sort_order)
        )
        out: dict[uuid.UUID, list[Component]] = {}
        for comp in (await self.session.execute(stmt)).scalars().all():
            out.setdefault(comp.assembly_id, []).append(comp)
        return out

    async def get_component(self, component_id: uuid.UUID) -> Component | None:
        return await self.session.get(Component, component_id)

    async def get_assembly(self, assembly_id: uuid.UUID) -> Assembly | None:
        return await self.session.get(Assembly, assembly_id)

    async def get_attachment(self, attachment_id: uuid.UUID) -> CatalogItemAttachment | None:
        return await self.session.get(CatalogItemAttachment, attachment_id)

    async def allowances_by_ids(self, ids: list[uuid.UUID]) -> list[Allowance]:
        if not ids:
            return []
        return list((await self.session.execute(select(Allowance).where(Allowance.id.in_(ids)))).scalars().all())

    async def latest_estimate_basis(self, project_id: uuid.UUID) -> EstimateBasis | None:
        stmt = (
            select(EstimateBasis)
            .where(EstimateBasis.project_id == project_id)
            .order_by(EstimateBasis.created_at.desc())
            .limit(1)
        )
        return (await self.session.execute(stmt)).scalars().first()

    async def project_positions_for_assembly(self, project_id: uuid.UUID, assembly_id: uuid.UUID) -> list[Position]:
        """Positions in a project created from ``assembly_id`` (``metadata['assembly_id']``)."""
        key = str(assembly_id)
        # Text prefilter keeps the scan in the database; the exact match is checked below.
        stmt = (
            select(Position)
            .join(BOQ, BOQ.id == Position.boq_id)
            .where(BOQ.project_id == project_id, Position.metadata_.cast(String).ilike(f"%{key}%"))
        )
        rows = (await self.session.execute(stmt)).scalars().all()
        return [p for p in rows if str((p.metadata_ or {}).get("assembly_id") or "") == key]

    async def elements_for_positions(self, position_ids: list[uuid.UUID]) -> list[tuple[uuid.UUID, str]]:
        if not position_ids:
            return []
        stmt = (
            select(BIMElement.id, BIMElement.stable_id)
            .join(BOQElementLink, BOQElementLink.bim_element_id == BIMElement.id)
            .where(BOQElementLink.boq_position_id.in_(position_ids))
            .distinct()
        )
        return [(row[0], row[1]) for row in (await self.session.execute(stmt)).all()]

    async def position_project(self, position_id: uuid.UUID) -> uuid.UUID | None:
        stmt = select(BOQ.project_id).join(Position, Position.boq_id == BOQ.id).where(Position.id == position_id)
        return (await self.session.execute(stmt)).scalar_one_or_none()
