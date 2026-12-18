# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Each comparison row names the bill section it sits in.

Worked example: a landscape bill with "Hardscape" (01) holding pavers, edging
and base, and "Softscape" (02) holding a sub-heading "Planting" (02.1) with
trees. The price comparison filters and subtotals by top-level section, so
every line carries the id, number and title of its top-level heading:

* a line nested two headings deep belongs to the top heading, not the sub one;
* a bill imported flat (headings as rows, no parent links) groups each line
  under the last heading above it;
* a line above any heading has no section (empty id), never a made-up one.
"""

from __future__ import annotations

import pytest

from app.modules.tendering.service import line_sections
from tests.modules.tendering.test_the_tender_path_from_bill_to_award import _pos, _priced_package, _service


def test_a_nested_line_belongs_to_its_top_level_heading() -> None:
    bill = [
        _pos("s1", "01", "Hardscape", "section", "0", "0"),
        _pos("p1", "01.01", "Concrete pavers", "ft2", "1200", "12", "s1"),
        _pos("s2", "02", "Softscape", "section", "0", "0"),
        _pos("s21", "02.1", "Planting", "section", "0", "0", "s2"),
        _pos("p9", "02.1.01", "Trees", "pcs", "12", "300", "s21"),
    ]

    sections = line_sections(bill)

    assert sections["p1"] == ("s1", "01", "Hardscape")
    assert sections["p9"] == ("s2", "02", "Softscape")


def test_a_flat_bill_groups_lines_under_the_heading_above_them() -> None:
    bill = [
        _pos("p0", "00.01", "Site setup", "ls", "1", "500"),
        _pos("s1", "01", "Hardscape", "section", "0", "0"),
        _pos("p1", "01.01", "Concrete pavers", "ft2", "1200", "12"),
        _pos("s2", "02", "Softscape", "", "0", "0"),
        _pos("p9", "02.01", "Trees", "pcs", "12", "300"),
    ]

    sections = line_sections(bill)

    assert sections["p0"] == ("", "", "")
    assert sections["p1"] == ("s1", "01", "Hardscape")
    assert sections["p9"] == ("s2", "02", "Softscape")


@pytest.mark.asyncio
async def test_the_comparison_rows_carry_their_section(monkeypatch) -> None:
    svc = _service(monkeypatch)
    package = await _priced_package(svc)

    comparison = await svc.compare_bids(package.id)

    assert {(r.section_id, r.section_ordinal, r.section_title) for r in comparison.rows} == {("s1", "01", "Hardscape")}
