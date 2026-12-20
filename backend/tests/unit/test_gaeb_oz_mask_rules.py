"""An OZ mask that breaks a GAEB DA XML 3.3 rule is not written, and the export report says why.

The rules (Fachdokumentation 3.3, BoQBkdn / BoQInfo): all parts of the OZ
together at most 14 characters, an index exactly 1 character.
"""

from __future__ import annotations

import asyncio
import uuid
import xml.etree.ElementTree as ET
from decimal import Decimal
from types import SimpleNamespace as NS
from typing import Any

from app.modules.boq.exchange_fidelity import analyze_gaeb_export
from app.modules.boq.importers.gaeb_xml import GAEBXMLImporter
from app.modules.boq.router import build_gaeb_xml


def _pos(ordinal: str, **meta: Any) -> NS:
    return NS(
        id=uuid.uuid4(),
        ordinal=ordinal,
        description=f"Line {ordinal}",
        unit="m2",
        quantity=Decimal("2"),
        unit_rate=Decimal("10"),
        total=Decimal("20.0000"),
        classification={},
        metadata=dict(meta),
        image_document_id=None,
    )


def _bill(section: str, lines: list[NS]) -> NS:
    direct = sum((p.total for p in lines), Decimal("0"))
    return NS(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        name="Mask",
        sections=[NS(id=uuid.uuid4(), ordinal=section, description="S", positions=lines, metadata={})],
        positions=[],
        markups=[],
        direct_cost=direct,
        net_total=direct,
        grand_total=direct,
        metadata={},
    )


def _export(bill: NS) -> tuple[ET.Element, list[tuple[str, str, str, dict[str, Any]]]]:
    trace: list[dict[str, Any]] = []
    xml = build_gaeb_xml(bill, project_name="P", project_currency="EUR", gaeb_format="x83", trace=trace)
    report = analyze_gaeb_export(bill, trace, variant="x83", project_name="P")
    items = [(i.severity, i.kind, i.field, i.params) for i in report.items if i.field == "oz_mask"]
    return ET.fromstring(xml), items


def _mask_lengths(root: ET.Element) -> list[str]:
    return [
        el.findtext(f"{el.tag[: el.tag.index('}') + 1]}Length") or ""
        for el in root.iter()
        if el.tag.endswith("BoQBkdn")
    ]


def test_a_mask_longer_than_14_characters_is_refused_and_reported() -> None:
    # 7 + 8 = 15 characters of OZ.
    root, items = _export(_bill("1234567", [_pos("1234567.12345678"), _pos("1234567.12345679")]))
    assert items == [("error", "value_out_of_range", "oz_mask", {"rule": "total_length", "limit": "14"})]
    assert sum(int(n) for n in _mask_lengths(root)) <= 14


def test_an_index_of_two_characters_is_refused_and_reported() -> None:
    lines = [_pos("01.0010.AB", gaeb_rno_index="AB"), _pos("01.0020")]
    root, items = _export(_bill("01", lines))
    assert items == [("error", "value_out_of_range", "oz_mask", {"rule": "index_length", "limit": "1"})]
    assert not [el for el in root.iter() if el.get("RNoIndex")]


def test_a_mask_within_the_rules_is_written_and_reads_back() -> None:
    bill = _bill("01", [_pos("01.0010.A", gaeb_rno_index="A"), _pos("01.0020")])
    root, items = _export(bill)
    assert items == []
    assert _mask_lengths(root) == ["2", "4", "1"]
    xml = ET.tostring(root, encoding="unicode").encode()
    imported = asyncio.run(GAEBXMLImporter.parse(xml))
    assert [p.ordinal for p in imported.positions if not p.is_section] == ["01.0010.A", "01.0020"]
