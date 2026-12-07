# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Who approved or rejected a proposal, written into its provenance record."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any


def stamp_reviewed(
    origin: dict[str, Any] | None, *, user_id: uuid.UUID | str, decision: str, note: str | None = None
) -> dict[str, Any]:
    """A copy of ``origin`` with ``reviewed`` filled in with the person, the time and the decision."""
    out = dict(origin or {})
    out["reviewed"] = {
        "by": str(user_id),
        "at": datetime.now(UTC).isoformat(),
        "decision": decision,
        **({"note": note} if note else {}),
    }
    return out
