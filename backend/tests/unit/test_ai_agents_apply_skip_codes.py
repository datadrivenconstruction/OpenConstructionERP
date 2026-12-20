"""Skipped proposal lines carry a code the client translates, not only English prose.

Worked example: a EUR project receives three proposed lines, one in EUR, one
priced in USD and one with no currency. The EUR line is added; the other two
come back as ``currency_mismatch`` (USD vs EUR) and ``no_currency`` with their
description, so a German or Russian estimator reads the reason in their own
language.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

import pytest

from app.modules.ai_agents.proposals import PositionProposal, apply_proposals_to_boq


class _PositionRepo:
    async def get_max_sort_order(self, _boq_id: uuid.UUID) -> int:
        return -1

    async def ordinal_exists(self, _boq_id: uuid.UUID, _ordinal: str) -> bool:
        return False


class _BOQService:
    added: list[Any] = []

    def __init__(self, _session: Any) -> None:
        self.position_repo = _PositionRepo()

    async def add_position(self, data: Any) -> None:
        _BOQService.added.append(data)


def _prop(description: str, currency: str) -> PositionProposal:
    return PositionProposal(
        description=description, unit="m3", qty=2.0, unit_rate=Decimal("100"), currency=currency, total=Decimal("200")
    )


@pytest.mark.asyncio
async def test_skips_carry_codes_and_values(monkeypatch: pytest.MonkeyPatch) -> None:
    _BOQService.added = []
    monkeypatch.setattr("app.modules.boq.service.BOQService", _BOQService)

    outcome = await apply_proposals_to_boq(
        session=object(),
        proposals=[_prop("Slab", "EUR"), _prop("Imported pump", "USD"), _prop("Kerb", "")],
        boq_id=uuid.uuid4(),
        run_id=uuid.uuid4(),
        project_currency="EUR",
    )

    assert outcome.created == 1
    assert outcome.skipped == 2
    assert outcome.skipped_items == [
        {"code": "currency_mismatch", "description": "Imported pump", "currency": "USD", "project_currency": "EUR"},
        {"code": "no_currency", "description": "Kerb"},
    ]
