"""FF, SF and SS links in the plain CPM pass measure the successor's duration in working days.

Durations are working days while offsets are calendar days. Subtracting a
working-day duration from a calendar offset pushed FF and SF successors late
and gave SS predecessors negative float on any calendar with weekends.

2024-01-01 is a Monday; the default calendar is Monday to Friday.
"""

from __future__ import annotations

import pytest

from app.core.cpm import calculate_cpm


async def _run(activities: list[dict], relationships: list[dict]) -> dict[str, dict]:
    rows = await calculate_cpm(activities, relationships, project_start_date="2024-01-01")
    return {r["id"]: r for r in rows}


@pytest.mark.asyncio
async def test_finish_to_finish_successor_finishes_with_predecessor() -> None:
    res = await _run(
        [{"id": "A", "duration": 10}, {"id": "B", "duration": 10}],
        [{"predecessor_id": "A", "successor_id": "B", "type": "FF", "lag": 0}],
    )
    assert res["A"]["early_finish"] == 14
    assert res["B"]["early_start"] == 0
    assert res["B"]["early_finish"] == 14


@pytest.mark.asyncio
async def test_start_to_finish_successor_finishes_on_the_link_date() -> None:
    res = await _run(
        [{"id": "A", "duration": 5}, {"id": "B", "duration": 5}],
        [{"predecessor_id": "A", "successor_id": "B", "type": "SF", "lag": 10}],
    )
    assert res["B"]["early_finish"] == 10
    assert res["B"]["early_start"] == 3


@pytest.mark.asyncio
async def test_start_to_start_predecessor_has_no_negative_float() -> None:
    res = await _run(
        [{"id": "A", "duration": 10}, {"id": "B", "duration": 20}],
        [{"predecessor_id": "A", "successor_id": "B", "type": "SS", "lag": 0}],
    )
    assert res["A"]["total_float"] == 0
    assert res["A"]["late_finish"] == res["A"]["early_finish"]
    assert res["B"]["total_float"] == 0


@pytest.mark.asyncio
async def test_start_to_finish_predecessor_has_no_negative_float() -> None:
    res = await _run(
        [{"id": "A", "duration": 5}, {"id": "B", "duration": 5}, {"id": "C", "duration": 3}],
        [
            {"predecessor_id": "A", "successor_id": "B", "type": "SF", "lag": 10},
            {"predecessor_id": "B", "successor_id": "C", "type": "FS", "lag": 0},
        ],
    )
    assert min(r["total_float"] for r in res.values()) >= 0
