# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Both validation paths hand the markup rules the same rows."""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.modules.boq.final_price import RATE_CARD_KEY
from app.modules.boq.markup_rule_inputs import markup_rule_rows
from app.modules.boq.models import BOQMarkup
from app.modules.validation.service import ValidationModuleService


def _bond() -> BOQMarkup:
    return BOQMarkup(
        id=uuid.uuid4(),
        name="Bond",
        markup_type="percentage",
        category="bond",
        percentage="1.0",
        apply_to="final_price",
        sort_order=1,
        is_active=True,
        overrides_id=uuid.uuid4(),
        metadata_={RATE_CARD_KEY: {"id": "card"}, "note": "not a price"},
    )


def test_a_row_carries_the_pricing_and_the_overridden_line() -> None:
    bond = _bond()
    (row,) = markup_rule_rows([bond])
    assert row["pricing"] == {RATE_CARD_KEY: {"id": "card"}}
    assert row["overrides_id"] == str(bond.overrides_id)


@pytest.mark.asyncio
async def test_the_validation_report_reads_the_same_rows() -> None:
    bond = _bond()
    session = SimpleNamespace(execute=AsyncMock(return_value=MagicMock()))
    session.execute.return_value.scalars.return_value.all.return_value = [bond]
    service = ValidationModuleService.__new__(ValidationModuleService)
    service.session = session
    assert await service._load_boq_markups(uuid.uuid4()) == markup_rule_rows([bond])
