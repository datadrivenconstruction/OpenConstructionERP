"""#669: AI estimate failed with "no valid work items" on ~10k-char responses."""

import json

from app.modules.ai.ai_client import extract_json
from app.modules.ai.service import _validate_items


def _item(i: int, qty="12.5", rate="85.0") -> dict:
    return {
        "description": f"Reinforced concrete slab section {i} including formwork, rebar and curing",
        "unit": "m3",
        "quantity": qty,
        "unit_rate": rate,
        "category": "Concrete",
    }


def _payload(n: int = 50) -> str:
    return json.dumps([_item(i, 12.5 + i, 85.0) for i in range(n)], indent=2)


def test_realistic_size_fenced_and_prose():
    body = _payload()
    assert len(body) > 9000
    for text in (f"```json\n{body}\n```", f"Here is the estimate:\n\n{body}\n\nHope it helps."):
        assert len(_validate_items(extract_json(text))) == 50


def test_truncated_mid_item_salvages_complete_items():
    body = _payload()
    cut = body[: body.index("section 20") + 20]  # mid-item, unclosed array
    items = _validate_items(extract_json("```json\n" + cut))
    assert 15 <= len(items) < 50


def test_truncated_inside_wrapper_object():
    text = '{"items": ' + _payload()[:9000]
    assert len(_validate_items(extract_json(text))) > 10


def test_wrapper_object_and_trailing_comma():
    text = json.dumps({"work_items": [_item(1), _item(2)]}).replace("}]}", "},]}")
    assert len(_validate_items(extract_json(text))) == 2


def test_portuguese_decimal_strings():
    items = _validate_items(extract_json(json.dumps([_item(1, "12,5", "1.234,56")])))
    assert items and items[0]["quantity"] == 12.5 and items[0]["unit_rate"] == 1234.56


def test_nothing_salvageable_returns_none():
    assert extract_json('[{"description": "Concrete sla') is None
