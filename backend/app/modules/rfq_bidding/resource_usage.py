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
    """Resource key -> the RFQs and tender packages asking for it; cancelled ones do not count.

    Read from the ledger of the request workspace, so both count the same
    requests: those of every formal revision of the bill.
    """
    from app.modules.rfq_bidding.workspace_service import RequestWorkspaceService

    bill, ledger = await RequestWorkspaceService(session).load_ledger(boq_id)
    usage: dict[str, dict[Any, None]] = {}
    for line in bill.lines.values():
        whole = ledger.whole.get(line.id)
        for key in line.components:
            part = ledger.parts.get((line.id, key))
            for request in [*(whole.by if whole else []), *(part.by if part else [])]:
                usage.setdefault(key, {})[request] = None
    return {
        key: [{"kind": r.kind, "id": r.id, "title": r.title, "status": r.status} for r in requests]
        for key, requests in usage.items()
    }
