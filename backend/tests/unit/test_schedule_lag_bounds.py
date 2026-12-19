"""A relationship lag must stay inside the range the CPM pass can turn into dates.

The schemas accepted any int32 lag, but a lag of a few million days pushes the
forward pass past year 9999 and the CPM run fails with an OverflowError.
"""

from __future__ import annotations

import uuid

import pytest
from pydantic import ValidationError

from app.core.cpm import calculate_cpm
from app.modules.schedule.schemas import ActivityDependency, RelationshipCreate, RelationshipUpdate

_HUGE = 3_000_000


@pytest.mark.asyncio
async def test_cpm_cannot_date_a_multi_million_day_lag() -> None:
    with pytest.raises(OverflowError):
        await calculate_cpm(
            [{"id": "A", "duration": 1}, {"id": "B", "duration": 1}],
            [{"predecessor_id": "A", "successor_id": "B", "type": "FS", "lag": _HUGE}],
            project_start_date="2026-01-01",
        )


@pytest.mark.parametrize("lag", [_HUGE, -_HUGE])
def test_relationship_create_rejects_out_of_range_lag(lag: int) -> None:
    with pytest.raises(ValidationError):
        RelationshipCreate(predecessor_id=uuid.uuid4(), successor_id=uuid.uuid4(), lag_days=lag)


@pytest.mark.parametrize("lag", [_HUGE, -_HUGE])
def test_relationship_update_rejects_out_of_range_lag(lag: int) -> None:
    with pytest.raises(ValidationError):
        RelationshipUpdate(lag_days=lag)


def test_activity_dependency_rejects_out_of_range_lag() -> None:
    with pytest.raises(ValidationError):
        ActivityDependency(activity_id=str(uuid.uuid4()), lag_days=_HUGE)


def test_realistic_lead_and_lag_are_accepted() -> None:
    assert RelationshipCreate(predecessor_id=uuid.uuid4(), successor_id=uuid.uuid4(), lag_days=-30).lag_days == -30
    assert RelationshipUpdate(lag_days=3650).lag_days == 3650
