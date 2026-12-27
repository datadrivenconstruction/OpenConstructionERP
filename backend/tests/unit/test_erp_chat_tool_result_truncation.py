# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""A long tool result is trimmed, never emptied (issue #960)."""

from __future__ import annotations

import json
from typing import Any

import pytest

from app.modules.erp_chat.service import MAX_TOOL_RESULT_CHARS, _truncate_tool_result


def _schedule(count: int, name: str = "Dachabdichtung, Dämmung und Lichtkuppeln", extra: int = 90) -> dict[str, Any]:
    return {
        "renderer": "schedule_gantt",
        "summary": f"Schedule 'Main': {count} activities",
        "data": {
            "schedule_name": "Main",
            "activities": [
                {"id": i, "name": f"T{i} {name}", "end": "2027-01-16", "note": "x" * extra} for i in range(count)
            ],
            "summary": {"total_activities": count, "in_progress": 2},
        },
    }


def _size(result: Any) -> int:
    return len(json.dumps(result, default=str))


def test_a_list_inside_the_data_object_is_cut_and_the_rest_stays() -> None:
    big = _schedule(60)
    assert _size(big) > MAX_TOOL_RESULT_CHARS

    out = _truncate_tool_result(big)

    shown = len(out["data"]["activities"])
    assert 0 < shown < 60
    assert out["data"]["activities"] == big["data"]["activities"][:shown]
    assert out["data"]["schedule_name"] == "Main"
    assert out["data"]["summary"] == {"total_activities": 60, "in_progress": 2}
    assert out["_truncated"] == f"activities: showing the first {shown} of 60 entries"
    assert _size(out) <= MAX_TOOL_RESULT_CHARS
    # As much as fits: one more entry would not have.
    assert _size(out) + _size(big["data"]["activities"][shown]) + 2 > MAX_TOOL_RESULT_CHARS
    assert len(big["data"]["activities"]) == 60, "the stored result was changed"


def test_a_short_list_next_to_a_long_one_is_not_cut() -> None:
    big = _schedule(60)
    big["data"]["baselines"] = [{"id": 1}, {"id": 2}]
    out = _truncate_tool_result(big)
    assert out["data"]["baselines"] == [{"id": 1}, {"id": 2}]
    assert "baselines" not in out["_truncated"]


def test_a_result_that_fits_is_returned_as_it_is() -> None:
    small = _schedule(3)
    assert _truncate_tool_result(small) is small


def test_long_texts_are_cut_when_the_list_alone_cannot_shrink_enough() -> None:
    out = _truncate_tool_result(_schedule(20, extra=6000))
    assert len(out["data"]["activities"]) >= 5
    assert "of 20 entries" in out["_truncated"]
    assert "texts cut to" in out["_truncated"]
    assert _size(out) <= MAX_TOOL_RESULT_CHARS


def test_a_plain_list_keeps_its_cap_and_its_true_total() -> None:
    rows = {"renderer": "generic_table", "summary": "80", "data": [{"id": i} for i in range(80)]}
    out = _truncate_tool_result(rows)
    assert len(out["data"]) == 50
    assert out["_truncated"] == "data: showing the first 50 of 80 entries"


@pytest.mark.parametrize(
    "data",
    [
        [{"text": "я" * 900} for _ in range(70)],
        {"text": "€" * 50_000},
        {"items": [{"resources": [{"name": "r" * 80} for _ in range(40)]} for _ in range(30)]},
        {f"key_{i}": "v" for i in range(5000)},
        {},
    ],
)
def test_every_shape_stays_within_the_limit_and_is_valid_json(data: Any) -> None:
    out = _truncate_tool_result({"renderer": "generic_table", "summary": "😀" * 3000, "data": data})
    raw = json.dumps(out, default=str)
    assert len(raw) <= MAX_TOOL_RESULT_CHARS
    assert json.loads(raw)["_truncated"]
