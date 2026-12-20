"""A GAEB bid states the rate the estimator priced; its totals add up to the lines it writes.

The unit price governs a German bid (VOB/A 16c), so a quantity measured to more
decimals than GAEB's 3 moves the line total, never the rate. Worked example:
1.2345 t of rebar at 1,850.50 EUR/t is written Qty 1.235, UP 1850.500,
IT 2285.37 (1.235 x 1850.50 = 2285.3675), not UP 1849.751 to keep 2284.44.
"""

from __future__ import annotations

import asyncio
import xml.etree.ElementTree as ET
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace as NS
from typing import Any

import pytest

from app.modules.boq.importers.gaeb_xml import GAEBXMLImporter
from app.modules.boq.router import build_gaeb_xml

_NS = "{http://www.gaeb.de/GAEB_DA_XML/DA84/3.3}"


def _pos(ordinal: str, qty: str, rate: str, **meta: Any) -> NS:
    q, r = Decimal(qty), Decimal(rate)
    return NS(
        id=ordinal,
        ordinal=ordinal,
        description=f"Line {ordinal}",
        unit="m3",
        quantity=q,
        unit_rate=r,
        total=(q * r).quantize(Decimal("0.0001")),
        metadata=dict(meta),
        image_document_id=None,
    )


def _bill(sections: list[NS], ungrouped: list[NS]) -> NS:
    leaves = [p for s in sections for p in s.positions] + ungrouped
    direct = sum((p.total for p in leaves if p.metadata.get("gaeb_provis") != "WithoutTotal"), Decimal("0"))
    return NS(
        name="Bid",
        sections=sections,
        positions=ungrouped,
        markups=[],
        direct_cost=direct,
        net_total=direct,
        grand_total=direct,
        metadata={},
    )


def _x84(bill: NS) -> ET.Element:
    return ET.fromstring(build_gaeb_xml(bill, project_name="P", project_currency="EUR", gaeb_format="x84"))


def _items(root: ET.Element) -> dict[str, tuple[str, str, str]]:
    return {
        item.get("RNoPart") or "": (
            item.findtext(f"{_NS}Qty") or "",
            item.findtext(f"{_NS}UP") or "",
            item.findtext(f"{_NS}IT") or "",
        )
        for item in root.iter(f"{_NS}Item")
    }


def _ctgy_totals(root: ET.Element) -> dict[str, str]:
    return {c.get("RNoPart") or "": c.findtext(f"{_NS}Totals/{_NS}Total") or "" for c in root.iter(f"{_NS}BoQCtgy")}


def test_a_quantity_beyond_three_decimals_keeps_the_rate_and_moves_the_total() -> None:
    bill = _bill([NS(ordinal="01", description="Shell", positions=[_pos("01.0010", "1.2345", "1850.50")])], [])
    assert _items(_x84(bill))["0010"] == ("1.235", "1850.500", "2285.37")


def test_a_rate_whose_line_total_was_rounded_is_written_as_priced() -> None:
    # 3 x 0.335 = 1.005, stored 1.0050; the rate must not become 0.337.
    bill = _bill([NS(ordinal="01", description="Shell", positions=[_pos("01.0010", "3", "0.335")])], [])
    assert _items(_x84(bill))["0010"] == ("3.000", "0.335", "1.01")


def test_category_and_bill_totals_add_up_to_the_written_lines() -> None:
    lines = [_pos("01.0010", "12.3456", "185.50"), _pos("01.0020", "1.2345", "1850.50")]
    optional = _pos("02.0030", "10", "20", gaeb_provis="WithoutTotal")
    extra = [_pos("9010", "2.0005", "10.00"), _pos("9020", "5", "3", gaeb_provis="WithoutTotal")]
    bill = _bill(
        [
            NS(ordinal="01", description="Shell", positions=lines),
            NS(ordinal="02", description="Options", positions=[optional]),
        ],
        extra,
    )
    root = _x84(bill)

    # 12.346 x 185.50 = 2290.183 -> 2290.18; 1.235 x 1850.50 = 2285.3675 -> 2285.37
    assert _items(root)["0010"][2] == "2290.18"
    assert _ctgy_totals(root)["01"] == "4575.55"
    # A Bedarfsposition ohne Gesamtbetrag is priced but never summed, ungrouped or not.
    assert _ctgy_totals(root)["02"] == "0.00"
    assert _ctgy_totals(root)["03"] == "20.01"  # the ungrouped lines: 2.001 x 10.00
    assert root.findtext(f".//{_NS}BoQInfo/{_NS}Totals/{_NS}Total") == "4595.56"
    assert root.findtext(f".//{_NS}BoQInfo/{_NS}Totals/{_NS}TotalNet") == "4595.56"


def test_a_nested_bill_sums_its_categories_from_the_written_lines() -> None:
    lines = [_pos("01.01.0010", "12.3456", "185.50"), _pos("01.01.0020", "1.2345", "1850.50")]
    bill = _bill(
        [
            NS(ordinal="01", description="Shell", positions=[], metadata={}),
            NS(ordinal="01.01", description="Concrete", positions=lines, metadata={}),
        ],
        [],
    )
    totals = _ctgy_totals(_x84(bill))
    assert set(totals.values()) == {"4575.55"}


def test_the_returned_bid_imports_with_the_priced_rate() -> None:
    bill = _bill([NS(ordinal="01", description="Shell", positions=[_pos("01.0010", "1.2345", "1850.50")])], [])
    xml = build_gaeb_xml(bill, project_name="P", project_currency="EUR", gaeb_format="x84").encode()
    imported = asyncio.run(GAEBXMLImporter.parse(xml))
    line = next(p for p in imported.positions if not p.is_section)
    assert (line.ordinal, line.quantity, line.unit_rate) == ("01.0010", Decimal("1.235"), Decimal("1850.500"))


def _bid_without_qty(up: str, it: str) -> Any:
    xml = (
        '<?xml version="1.0"?><GAEB xmlns="http://www.gaeb.de/GAEB_DA_XML/DA84/3.3"><Award><DP>84</DP>'
        f'<BoQ ID="b"><BoQBody><Itemlist><Item ID="i1" RNoPart="1"><UP>{up}</UP><IT>{it}</IT></Item>'
        "</Itemlist></BoQBody></BoQ></Award></GAEB>"
    )
    imported = asyncio.run(GAEBXMLImporter.parse(xml.encode()))
    return imported, imported.positions[0]


def test_a_bid_line_without_quantity_gets_a_three_decimal_quantity() -> None:
    # 100.00 / 33.333 = 3.00003...; 3.000 x 33.333 = 99.999 -> 100.00, so the quantity is 3.
    _, line = _bid_without_qty("33.333", "100.00")
    assert (line.quantity, line.unit_rate) == (Decimal("3.000"), Decimal("33.333"))


def test_a_bid_line_whose_total_no_three_decimal_quantity_reaches_stays_a_lump_sum() -> None:
    # 0.05 / 100.000 = 0.0005 -> 0.001 at 3 dp, and 0.001 x 100.000 = 0.10, not 0.05: kept as 1 x 0.05.
    imported, line = _bid_without_qty("100.000", "0.05")
    assert (line.quantity, line.unit_rate) == (Decimal("1"), Decimal("0.05"))
    assert imported.warnings


def _indexed_bill() -> NS:
    lines = [
        _pos("01.0010.A", "125.5", "4.20", gaeb_rno_index="A", gaeb_rno_parts=["01", "0010"]),
        _pos("01.0010.B", "1", "850", gaeb_rno_index="B", gaeb_rno_parts=["01", "0010"]),
        _pos("01.0020", "3", "10"),
    ]
    return _bill([NS(ordinal="01", description="Erdarbeiten", positions=lines, metadata={})], [])


@pytest.mark.parametrize("gaeb_format", ["x83", "x84", "x86"])
def test_an_indexposition_goes_out_with_its_rnoindex_and_comes_back_with_its_oz(gaeb_format: str) -> None:
    xml = build_gaeb_xml(_indexed_bill(), project_name="P", project_currency="EUR", gaeb_format=gaeb_format)
    root = ET.fromstring(xml)
    items = [(i.get("RNoPart"), i.get("RNoIndex")) for i in root.iter() if i.tag.endswith("}Item")]
    assert items == [("0010", "A"), ("0010", "B"), ("0020", None)]
    masks = [b.findtext(f"{b.tag[: b.tag.index('}') + 1]}Type") for b in root.iter() if b.tag.endswith("}BoQBkdn")]
    assert masks == ["BoQLevel", "Item", "Index"]

    imported = asyncio.run(GAEBXMLImporter.parse(xml.encode()))
    assert [p.ordinal for p in imported.positions if not p.is_section] == ["01.0010.A", "01.0010.B", "01.0020"]


@pytest.mark.parametrize("dp", ["83", "84"])
def test_an_indexed_bill_validates_against_the_profile(dp: str) -> None:
    etree = pytest.importorskip("lxml.etree")
    profile = Path(__file__).resolve().parents[2] / "app" / "modules" / "boq" / "gaeb_profile"
    schema = etree.XMLSchema(etree.parse(str(profile / f"oce-gaeb-3.3-x{dp}.xsd")))
    xml = build_gaeb_xml(_indexed_bill(), project_name="P", project_currency="EUR", gaeb_format=f"x{dp}")
    assert schema.validate(etree.fromstring(xml.encode())), "; ".join(e.message for e in schema.error_log[:5])


def test_a_bid_line_keeps_digits_a_float_would_lose() -> None:
    # float(Decimal("12345678.123456789")) is 12345678.12345679: the importer hands on the Decimal instead.
    _, line = _bid_without_qty("12345678.123456789", "12345678.12")
    assert (line.quantity, line.unit_rate) == (Decimal("1.000"), Decimal("12345678.123456789"))
