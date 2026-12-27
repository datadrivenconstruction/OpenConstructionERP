# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Which RFQ or tender package already asks for a BOQ resource.

An RFQ line made from a resource carries its key; one made from a whole bill
line asks for every resource of that line. A tender package asks for a
resource when it holds a line using it and its scope covers that component, so
a package raised over whole sections marks their resources as well.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.rfq_bidding.boq_resources import FALLBACK_UNIT, resource_key
from app.modules.tendering.package_contents import line_components, read_scope, scope_to_metadata


def _key_of(component: Any) -> str:
    return resource_key(component.kind, component.code, component.name, component.unit or FALLBACK_UNIT)


def package_scope_for(positions: Iterable[Any], keys: set[str]) -> tuple[list[uuid.UUID], dict[str, Any] | None, set]:
    """The positions using the picked resources and the scope that leaves everything else out.

    Returns:
        ``(position ids, stored scope, keys found)``.
    """
    picked: list[uuid.UUID] = []
    kinds: set[str] = set()
    found: set[str] = set()
    excluded: dict[str, list[str]] = {}
    for position in positions:
        components = line_components(position, None)
        wanted = [c for c in components if _key_of(c) in keys]
        if not wanted:
            continue
        picked.append(position.id)
        kinds.update(c.kind for c in wanted)
        found.update(_key_of(c) for c in wanted)
        excluded[str(position.id)] = [c.key for c in components if _key_of(c) not in keys]
    return picked, scope_to_metadata(kinds, excluded), found


async def load_usage(session: AsyncSession, boq_id: uuid.UUID) -> dict[str, list[dict[str, str]]]:
    """Resource key -> the RFQs and tender packages asking for it; cancelled ones do not count."""
    from app.modules.boq.models import Position
    from app.modules.rfq_bidding.models import RFQ, RFQLine
    from app.modules.tendering.models import TenderPackage
    from app.modules.tendering.service import requested_positions

    usage: dict[str, dict[tuple[str, str], dict[str, str]]] = {}

    def mark(key: str, kind: str, record_id: uuid.UUID, title: str, state: str) -> None:
        entry = {"kind": kind, "id": str(record_id), "title": title, "status": state}
        usage.setdefault(key, {})[(kind, str(record_id))] = entry

    rows = await session.execute(
        select(RFQLine.metadata_, RFQ.id, RFQ.rfq_number, RFQ.title, RFQ.status)
        .join(RFQ, RFQ.id == RFQLine.rfq_id)
        .where(RFQLine.metadata_["boq_id"].as_string() == str(boq_id), RFQ.status != "cancelled")
    )
    whole_lines: list[tuple[set[str], uuid.UUID, str, str]] = []
    for meta, rfq_id, number, title, state in rows.all():
        key = (meta or {}).get("resource_key")
        if key:
            mark(str(key), "rfq", rfq_id, f"{number} {title}", state)
        elif isinstance((meta or {}).get("portions"), dict):
            whole_lines.append((set(meta["portions"]), rfq_id, f"{number} {title}", state))

    packages = (await session.execute(select(TenderPackage).where(TenderPackage.boq_id == boq_id))).scalars().all()
    packages = [p for p in packages if not (p.metadata_ or {}).get("cancelled_at")]
    if packages or whole_lines:
        positions = list(
            (await session.execute(select(Position).where(Position.boq_id == boq_id).order_by(Position.sort_order)))
            .scalars()
            .all()
        )
        by_id = {str(position.id): position for position in positions}
        for position_ids, rfq_id, title, state in whole_lines:
            for position_id in position_ids & by_id.keys():
                for component in line_components(by_id[position_id], None):
                    mark(_key_of(component), "rfq", rfq_id, title, state)
        for package in packages:
            scope = read_scope(package.metadata_)
            for position in requested_positions(positions, dict(package.metadata_ or {})):
                for component in line_components(position, scope):
                    if component.included:
                        mark(_key_of(component), "tender_package", package.id, package.name, package.status)
    return {key: list(entries.values()) for key, entries in usage.items()}
