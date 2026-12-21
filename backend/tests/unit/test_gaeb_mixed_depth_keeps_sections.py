"""A bill whose OZ do not all share one depth keeps its nested sections in GAEB.

GAEB fixes one depth per file. The lines the mask can hold keep their OZ and
their nested BoQCtgy; the rest (an ungrouped 9010 beside 01.01.0010, an OZ with
punctuation) go into one extra category at the same depth, and the exchange
fidelity report names every OZ written differently.
"""

from __future__ import annotations

import asyncio
import uuid
import xml.etree.ElementTree as ET
from decimal import Decimal
from types import SimpleNamespace as NS
from typing import Any

import pytest

from app.modules.boq.exchange_fidelity import analyze_gaeb_export
from app.modules.boq.importers.gaeb_xml import GAEBXMLImporter
from app.modules.boq.router import build_gaeb_xml


def _pos(ordinal: str, qty: str = "2", rate: str = "10") -> NS:
    q, r = Decimal(qty), Decimal(rate)
    return NS(
        id=uuid.uuid4(),
        ordinal=ordinal,
        description=f"Line {ordinal}",
        unit="m2",
        quantity=q,
        unit_rate=r,
        total=(q * r).quantize(Decimal("0.0001")),
        classification={},
        metadata={},
        image_document_id=None,
    )


def _bill() -> NS:
    sections = [
        NS(id=uuid.uuid4(), ordinal="01", description="Rohbau", positions=[], metadata={}),
        NS(
            id=uuid.uuid4(),
            ordinal="01.01",
            description="Beton",
            positions=[_pos("01.01.0010"), _pos("01.01.0020")],
            metadata={},
        ),
        NS(id=uuid.uuid4(), ordinal="02", description="Ausbau", positions=[], metadata={}),
        NS(id=uuid.uuid4(), ordinal="02.01", description="Putz", positions=[_pos("02.01.0010")], metadata={}),
    ]
    ungrouped = [_pos("9010", "3", "5"), _pos("A-7", "1", "100")]
    direct = sum((p.total for s in sections for p in s.positions), Decimal("0")) + sum(
        (p.total for p in ungrouped), Decimal("0")
    )
    return NS(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        name="Mixed",
        sections=sections,
        positions=ungrouped,
        markups=[],
        direct_cost=direct,
        net_total=direct,
        grand_total=direct,
        metadata={},
    )


def _export(bill: NS, variant: str) -> tuple[str, list[dict[str, Any]]]:
    trace: list[dict[str, Any]] = []
    xml = build_gaeb_xml(bill, project_name="P", project_currency="EUR", gaeb_format=variant, trace=trace)
    return xml, trace


@pytest.mark.parametrize("variant", ["x83", "x84"])
def test_nested_sections_survive_and_the_rest_gets_one_category(variant: str) -> None:
    bill = _bill()
    xml, _trace = _export(bill, variant)
    imported = asyncio.run(GAEBXMLImporter.parse(xml.encode()))

    sections = [p.ordinal for p in imported.positions if p.is_section]
    lines = [p.ordinal for p in imported.positions if not p.is_section]
    assert sections == ["01", "01.01", "02", "02.01", "03", "03.01"]
    # 9010 keeps its number as the leaf; A-7 cannot be a numeric leaf and is numbered.
    assert lines == ["01.01.0010", "01.01.0020", "02.01.0010", "03.01.9010", "03.01.0002"]
    # The mask keeps one depth for the whole file.
    root = ET.fromstring(xml)
    kinds = [el.findtext(f"{el.tag[: el.tag.index('}') + 1]}Type") for el in root.iter() if el.tag.endswith("BoQBkdn")]
    assert kinds == ["BoQLevel", "BoQLevel", "Item"]


def test_the_category_totals_still_add_up_in_the_bid() -> None:
    xml, _ = _export(_bill(), "x84")
    root = ET.fromstring(xml)
    ns = root.tag[: root.tag.index("}") + 1]
    top = root.findall(f"{ns}Award/{ns}BoQ/{ns}BoQBody/{ns}BoQCtgy")
    totals = {c.get("RNoPart"): c.findtext(f"{ns}Totals/{ns}Total") for c in top}
    # 01: 2 x 10 + 2 x 10; 02: 20; 03 (the rest): 3 x 5 + 1 x 100.
    assert (totals["01"], totals["02"], totals["03"]) == ("40.00", "20.00", "115.00")
    assert root.findtext(f".//{ns}BoQInfo/{ns}Totals/{ns}Total") == "175.00"


def test_the_fidelity_report_names_every_rewritten_oz() -> None:
    bill = _bill()
    _xml, trace = _export(bill, "x83")
    report = analyze_gaeb_export(bill, trace, variant="x83", project_name="P")
    changed = {(i.original, i.written) for i in report.items if i.kind == "changed_identifier"}
    assert changed == {("9010", "03.01.9010"), ("A-7", "03.01.0002")}
