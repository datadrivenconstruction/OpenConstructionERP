"""BOQ-drafter proposal money stays decimal.

Worked examples:

* 3 m at 0.835 EUR/m: the line is 2.51 EUR (2.505 rounded half up), as the BOQ
  will compute it on apply; binary float rounding gave 2.50;
* a catalogue rate of 12.34567 is carried unchanged into the proposal instead
  of being cut to four decimals.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.modules.ai_agents.agents.boq_drafter import _tool_create_position
from app.modules.ai_agents.proposals import extract_proposals


@pytest.mark.asyncio
async def test_proposal_total_is_decimal_half_up() -> None:
    prop = await _tool_create_position(description="Kerb", unit="m", qty=3, unit_rate=0.835, currency="eur")
    assert prop["total"] == "2.51"
    assert prop["unit_rate"] == "0.835"
    assert prop["currency"] == "EUR"


@pytest.mark.asyncio
async def test_catalogue_rate_is_not_truncated() -> None:
    prop = await _tool_create_position(description="Pump", unit="h", qty=2, unit_rate="12.34567", currency="EUR")
    assert prop["unit_rate"] == "12.34567"
    assert prop["total"] == "24.69"


@pytest.mark.asyncio
async def test_garbage_numbers_become_zero_not_an_error() -> None:
    prop = await _tool_create_position(description="X", unit="m", qty="lots", unit_rate="NaN", currency="EUR")
    assert prop["total"] == "0.00"
    assert prop["unit_rate"] == "0"


@pytest.mark.asyncio
async def test_decimal_proposal_survives_extraction() -> None:
    class _Step:
        role = "observation"

        def __init__(self, content: dict) -> None:
            self.content = content

    prop = await _tool_create_position(description="Kerb", unit="m", qty=3, unit_rate="0.835", currency="EUR")
    [extracted] = extract_proposals([_Step(prop)], None)
    assert extracted.unit_rate == Decimal("0.835")
    assert extracted.total == Decimal("2.51")
