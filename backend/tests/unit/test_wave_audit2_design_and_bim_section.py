"""004/0004 are one expected sheet on import; a section never receives a model quantity."""

from __future__ import annotations

import uuid
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.modules.bim_hub.service import BIMHubService
from app.modules.design_management import completeness as cp


def _codes(result):
    return [r["code"] for r in result.rows]


def _dup_rows(result):
    return [e["row"] for e in result.errors if e["code"] == "import_code_duplicate"]


@pytest.mark.parametrize("a,b", [("004", "0004"), ("4", "004"), ("004", " 04 "), ("A-1", "a-1"), ("A 1", "A1")])
def test_import_treats_equivalent_codes_as_duplicates(a, b):
    r = cp.rows_from_table([["code"], [a], [b]])
    assert _codes(r) == [a]
    assert _dup_rows(r) == [3]


def test_import_keeps_distinct_codes_and_numeric_cells():
    r = cp.rows_from_table([["code"], [4.0], ["005"], ["0A4"], ["A4"], [""]])
    assert _codes(r) == ["4", "005", "0A4", "A4"]
    assert r.errors == []


def test_import_zero_codes_collapse():
    r = cp.rows_from_table([["code"], ["0"], ["000"]])
    assert _codes(r) == ["0"]
    assert _dup_rows(r) == [3]


def test_seq_key_edges():
    assert cp.seq_key(None) == ""
    assert cp.seq_key("") == ""
    assert cp.seq_key("000") == "0"
    assert cp.seq_key("0A4") == "0A4"


class _NoQuerySession:
    """Only ``get`` is allowed: any query means the sync ran past the section guard."""

    def __init__(self, pos):
        self.pos = pos

    async def get(self, _model, _id):
        return self.pos

    async def execute(self, *_a, **_k):
        raise AssertionError("quantity sync ran for a section")

    async def flush(self):
        raise AssertionError("section was modified")


def _pos(unit, qty, rate):
    return SimpleNamespace(unit=unit, quantity=qty, unit_rate=rate, metadata_={}, cad_element_ids=[])


@pytest.mark.parametrize("unit", ["", "section", " Section "])
async def test_section_is_left_untouched(unit):
    pos = _pos(unit, "0", "0")
    svc = BIMHubService(_NoQuerySession(pos))
    await svc._sync_boq_quantity_from_links(uuid.uuid4())
    assert (pos.unit, pos.quantity, pos.unit_rate) == (unit, "0", "0")


@pytest.mark.parametrize("pos", [_pos("m3", "0", "0"), _pos("", "5", "0"), _pos("", "0", Decimal("3"))])
async def test_priced_or_unit_line_is_not_a_section(pos):
    svc = BIMHubService(_NoQuerySession(pos))
    with pytest.raises(AssertionError, match="quantity sync ran"):
        await svc._sync_boq_quantity_from_links(uuid.uuid4())
