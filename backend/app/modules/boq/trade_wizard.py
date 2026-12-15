# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Create an estimate from a trade template: its sections and subsections, no prices."""

from __future__ import annotations

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.boq.models import BOQ, Position
from app.modules.boq.service import BOQService
from app.modules.boq.trade_templates import TradeTemplate


async def create_boq_from_trade_template(
    session: AsyncSession,
    project_id: uuid.UUID,
    template: TradeTemplate,
    boq_name: str | None = None,
) -> BOQ:
    """A new draft bill holding the template's sections, with subsections nested under them.

    The rows are plain sections (unit ``section``), so the estimator adds positions
    under them, by hand, from the cost database, or from a takeoff.
    """
    service = BOQService(session)
    boq = await service.boq_repo.create(
        BOQ(
            project_id=project_id,
            name=boq_name or template.name,
            description=template.description,
            status="draft",
            metadata_={
                "trade_template_id": template.id,
                "display_columns": ["ordinal", "description", "unit", "quantity", "unit_rate", "total"],
            },
        )
    )
    order = 0

    async def _section(ordinal: str, description: str, parent_id: uuid.UUID | None) -> Position:
        nonlocal order
        row = await service.position_repo.create(
            Position(
                boq_id=boq.id,
                parent_id=parent_id,
                ordinal=ordinal,
                description=description,
                unit="section",
                quantity="0",
                unit_rate="0",
                total="0",
                classification={},
                source="template",
                confidence=None,
                cad_element_ids=[],
                metadata_={},
                sort_order=order,
            )
        )
        order += 1
        return row

    for section in template.sections:
        top = await _section(section.ordinal, section.description, None)
        for sub in section.subsections:
            await _section(sub.ordinal, sub.description, top.id)
    return boq
