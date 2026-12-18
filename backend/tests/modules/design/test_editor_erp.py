"""Editor chat ERP topics: estimate lines in the bridge shape, only the ERP's own figures, within the bridge limits."""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

from app.modules.design import editor_erp as ee


def _line(rule, qty, rate, total, keys=(), pid=None, flags=()):
    return {
        "rule": rule,
        "unit": "m2",
        "quantity": qty,
        "unit_rate": rate,
        "total": total,
        "position_id": pid,
        "description": rule.title(),
        "element_keys": list(keys),
        "flags": list(flags),
    }


def test_a_priced_wall_an_unpriced_slab_and_a_formula_line():
    lines = [
        _line("wall_ext", "25.5", "80", "2040.0000", keys=["w1", "w2"], pid="p1"),
        _line("slab", "12.5", "0", None, pid="p2", flags=["rate_missing"]),
        _line("roof", None, "60", None, flags=["formula_not_in_draft"]),
    ]
    rows, total = ee.draft_rows(lines, {"p1": "01.001"})
    assert total == Decimal("2040")
    assert [r["code"] for r in rows] == ["01.001", "slab"]  # the formula line has no draft quantity: left out
    wall, slab = rows
    assert wall == {
        "name": "Wall_Ext",
        "amount": 2040.0,
        "code": "01.001",
        "unit": "m2",
        "qty": 25.5,
        "rate": 80.0,
        "elements": ["w1", "w2"],
    }
    assert slab["rate"] is None and slab["amount"] == 0.0 and slab["qty"] == 12.5  # unpriced, never 0 per unit


def test_limits_of_the_bridge():
    keys = [f"e{i}" for i in range(50)]
    row = ee.position(code="x" * 300, name="", unit=None, qty=None, rate="0", amount="0", keys=keys)
    assert len(row["elements"]) == ee.MAX_KEYS and len(row["code"]) == ee.TEXT and row["name"] == "x" * ee.TEXT
    assert "qty" not in row and "unit" not in row and row["rate"] is None
    rows = [row] * (ee.MAX_POSITIONS + 1)
    doc = ee.estimate_doc(rows, Decimal("1.23456"), "EUR", None)
    assert doc["truncated"] is True and len(doc["positions"]) == ee.MAX_POSITIONS
    assert doc["total"] == 1.2346 and doc["currency"] == "EUR" and "draft_revision_id" not in doc
    small = ee.estimate_doc([], Decimal(0), None, "0b0b0b0b-0000-4000-8000-000000000001")
    assert small == {"total": 0.0, "positions": [], "draft_revision_id": "0b0b0b0b-0000-4000-8000-000000000001"}


def test_revision_state_of_the_tip():
    assert ee.revision_doc(SimpleNamespace(number=3, status="shared")) == {
        "number": 3,
        "status": "shared",
        "approval": "awaiting_acceptance",
    }
    assert ee.revision_doc(SimpleNamespace(number=2, status="published"))["approval"] == "accepted"
