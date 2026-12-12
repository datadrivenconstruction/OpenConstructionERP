# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""GAEB export writes price components, quantity determination and item flags back out.

The source is a synthetic X86 carrying every element the reader keeps as data.
Each test exports it again and reads the file back: what the file said has to
come out of the exporter unchanged, and what no longer fits the bill has to be
reported, never written with a stale number.
"""

from __future__ import annotations

import asyncio
import os
import xml.etree.ElementTree as ET
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from app.modules.boq.importers.gaeb_xml import GAEBXMLImporter
from app.modules.boq.router import build_gaeb_xml

_PROFILE = Path(__file__).resolve().parents[2] / "app" / "modules" / "boq" / "gaeb_profile"
_NS86 = "http://www.gaeb.de/GAEB_DA_XML/DA86/3.3"
_ROW1 = " " * 11 + "Wand A  2.500 * 4.000".ljust(69)
_ROW2 = " " * 11 + "Wand B  3.000 * 0.000".ljust(69)
assert len(_ROW1) == len(_ROW2) == 80


def _desc(short: str, long: str) -> str:
    return (
        "<Description><CompleteText>"
        f"<DetailTxt><Text><p><span>{long}</span></p></Text></DetailTxt>"
        f"<OutlineText><OutlTxt><TextOutlTxt><p><span>{short}</span></p></TextOutlTxt></OutlTxt></OutlineText>"
        "</CompleteText></Description>"
    )


SOURCE_X86 = f"""<?xml version="1.0" encoding="UTF-8"?>
<GAEB xmlns="{_NS86}">
  <GAEBInfo><Version>3.3</Version></GAEBInfo>
  <PrjInfo><NamePrj>P-1</NamePrj><LblPrj>Haus</LblPrj></PrjInfo>
  <Award><DP>86</DP><AwardInfo><Cur>EUR</Cur></AwardInfo>
    <OWN><Address><Name1>Bauherr</Name1><Street>Weg 1</Street><PCode>10115</PCode><City>Berlin</City></Address></OWN>
    <CTR><Address><Name1>Firma</Name1><Street>Str 2</Street><PCode>80331</PCode><City>Muenchen</City></Address></CTR>
    <BoQ ID="b1"><BoQInfo><Name>LV</Name><LblBoQ>Haus</LblBoQ><OutlCompl>AllTxt</OutlCompl>
      <BoQBkdn><Type>BoQLevel</Type><Length>2</Length><Num>Yes</Num></BoQBkdn>
      <BoQBkdn><Type>Item</Type><Length>4</Length><Num>Yes</Num></BoQBkdn>
      <NoUPComps>3</NoUPComps>
      <LblUPComp1 Type="Wages">Lohn</LblUPComp1><LblUPComp2 Type="Materials">Stoff</LblUPComp2>
      <LblUPComp3 Type="Plant">Geraet</LblUPComp3>
    </BoQInfo><BoQBody>
      <BoQCtgy ID="c1" RNoPart="01"><LblTx><p><span>Rohbau</span></p></LblTx><BoQBody><Itemlist>
        <Item ID="i1" RNoPart="0010">
          <ALNGroupNo>123</ALNGroupNo><ALNSerNo>1</ALNSerNo>
          <Provis>WithoutTotal</Provis><UPBkdn>Yes</UPBkdn>
          <Qty>10.000</Qty><QtySplit><Qty>4.000</Qty></QtySplit><QtySplit><Qty>6.000</Qty></QtySplit>
          <QU>m3</QU><UP>100.000</UP>
          <UPComp1>30.000</UPComp1><UPComp2>60.000</UPComp2><UPComp3>10.000</UPComp3>
          <IT>1000.00</IT>
          {_desc("Beton", "Beton C25/30 liefern und einbauen")}
          <QtyDeterm><Qty>10.000</Qty>
            <QDetermItem><QTakeoff Row="{_ROW1}"/></QDetermItem>
            <QDetermItem><QTakeoff Row="{_ROW2}"/></QDetermItem>
          </QtyDeterm>
        </Item>
        <Item ID="i2" RNoPart="0020">
          <LumpSumItem>Yes</LumpSumItem>
          <Qty>1.000</Qty><QU>psch</QU><UP>500.000</UP><IT>500.00</IT>
          {_desc("Baustelle", "Baustelle einrichten")}
        </Item>
        <Item ID="i3" RNoPart="0030">
          <QtyTBD>Yes</QtyTBD><QU>m2</QU><UP>20.000</UP><IT>0.00</IT>
          {_desc("Putz", "Putz nach Bedarf")}
        </Item>
      </Itemlist></BoQBody></BoQCtgy>
    </BoQBody></BoQ></Award></GAEB>"""


def _parse(content: bytes) -> Any:
    return asyncio.run(GAEBXMLImporter.parse(content))


def _items(result: Any) -> dict[str, Any]:
    return {p.ordinal: p for p in result.positions if not p.is_section}


@pytest.fixture(scope="module")
def source() -> Any:
    return _parse(SOURCE_X86.encode("utf-8"))


def _bill(result: Any) -> SimpleNamespace:
    section = SimpleNamespace(ordinal="01", description="Rohbau", positions=[], metadata={})
    direct = Decimal(0)
    for row in _items(result).values():
        qty = Decimal(str(row.quantity))
        total = Decimal(str(row.metadata["gaeb_it"]))
        section.positions.append(
            SimpleNamespace(
                id=f"p{row.ordinal}",
                ordinal=row.ordinal,
                description=row.description,
                unit=row.unit,
                quantity=qty,
                unit_rate=Decimal(str(row.unit_rate)),
                total=total,
                metadata=row.metadata,
            )
        )
        direct += total
    return SimpleNamespace(
        name="LV",
        sections=[section],
        positions=[],
        markups=[],
        direct_cost=direct,
        net_total=direct,
        grand_total=direct,
        metadata={"gaeb_header": result.metadata["gaeb_header"]},
    )


def _export(result: Any, fmt: str, trace: list[dict[str, Any]] | None = None, bill: Any = None) -> str:
    return build_gaeb_xml(
        bill or _bill(result), project_name="Haus", project_currency="EUR", gaeb_format=fmt, trace=trace
    )


def _local(tag: str) -> str:
    return tag.split("}", 1)[-1]


def _item(xml: str, rno: str) -> dict[str, list[ET.Element]]:
    """Children of one exported Item by tag, in document order within each tag."""
    root = ET.fromstring(xml.split("-->", 1)[-1])
    for el in root.iter():
        if _local(el.tag) == "Item" and el.get("RNoPart") == rno:
            out: dict[str, list[ET.Element]] = {}
            for child in el:
                out.setdefault(_local(child.tag), []).append(child)
            return out
    raise AssertionError(f"item {rno} not exported")


def _order(xml: str, rno: str) -> list[str]:
    root = ET.fromstring(xml.split("-->", 1)[-1])
    for el in root.iter():
        if _local(el.tag) == "Item" and el.get("RNoPart") == rno:
            return [_local(c.tag) for c in el]
    raise AssertionError(rno)


def test_x86_roundtrip_keeps_price_components_flags_and_quantity_determination(source: Any) -> None:
    again = _parse(_export(source, "x86").encode("utf-8"))
    first, second = _items(source), _items(again)
    assert sorted(second) == sorted(first)
    for ordinal, pos in first.items():
        other = second[ordinal]
        assert other.quantity == pos.quantity, ordinal
        assert other.unit_rate == pos.unit_rate, ordinal
        assert other.metadata["gaeb_it"] == pos.metadata["gaeb_it"], ordinal
        assert other.description == pos.description, ordinal
        assert other.metadata.get("gaeb_long_text") == pos.metadata.get("gaeb_long_text"), ordinal
        assert other.metadata.get("gaeb_price_components") == pos.metadata.get("gaeb_price_components"), ordinal
        assert other.metadata.get("gaeb_unmapped_elements") == pos.metadata.get("gaeb_unmapped_elements"), ordinal
        assert other.metadata.get("gaeb_provis") == pos.metadata.get("gaeb_provis"), ordinal
    assert again.metadata["gaeb_header"]["up_comps"] == source.metadata["gaeb_header"]["up_comps"]


def test_x86_item_children_are_in_schema_order(source: Any) -> None:
    assert _order(_export(source, "x86"), "0010") == [
        "ALNGroupNo",
        "ALNSerNo",
        "Provis",
        "UPBkdn",
        "Qty",
        "QtySplit",
        "QtySplit",
        "QU",
        "UP",
        "UPComp1",
        "UPComp2",
        "UPComp3",
        "IT",
        "Description",
        "QtyDeterm",
    ]


def test_lump_sum_and_open_quantity_flags_are_written(source: Any) -> None:
    xml = _export(source, "x86")
    assert _item(xml, "0020")["LumpSumItem"][0].text == "Yes"
    tbd = _item(xml, "0030")
    assert tbd["QtyTBD"][0].text == "Yes"
    assert _order(xml, "0030")[:2] == ["QtyTBD", "Qty"]


def test_x83_call_for_bids_keeps_flags_split_and_breakdown_declaration_but_no_prices(source: Any) -> None:
    xml = _export(source, "x83")
    first = _item(xml, "0010")
    assert {"ALNGroupNo", "UPBkdn", "QtySplit", "QtyDeterm", "Provis"} <= set(first)
    assert not {"UP", "IT", "UPComp1"} & set(first)
    # In the call for bids an open quantity has no Qty at all (the schema forbids it).
    assert "Qty" not in _item(xml, "0030")
    root = ET.fromstring(xml.split("-->", 1)[-1])
    info = next(e for e in root.iter() if _local(e.tag) == "BoQInfo")
    assert [_local(c.tag) for c in info if _local(c.tag).startswith(("NoUP", "LblUP"))] == [
        "NoUPComps",
        "LblUPComp1",
        "LblUPComp2",
        "LblUPComp3",
    ]
    assert next(c for c in info if _local(c.tag) == "LblUPComp2").get("Type") == "Materials"


def test_x84_bid_keeps_price_components_and_quantity_determination(source: Any) -> None:
    xml = _export(source, "x84")
    item = _item(xml, "0010")
    assert [e.text for k in ("UPComp1", "UPComp2", "UPComp3") for e in item[k]] == ["30.000", "60.000", "10.000"]
    assert item["QtyDeterm"][0].find("{*}QDetermItem/{*}QTakeoff").get("Row") == _ROW1
    # The published bid schema has neither flags, splits nor a component declaration.
    assert not {"ALNGroupNo", "UPBkdn", "QtySplit", "LumpSumItem"} & set(item)
    assert "NoUPComps" not in xml


def test_a_price_edited_after_import_drops_the_components_and_says_so(source: Any) -> None:
    bill = _bill(source)
    pos = bill.sections[0].positions[0]
    pos.unit_rate, pos.total = Decimal("110"), Decimal("1100.00")
    trace: list[dict[str, Any]] = []
    xml = _export(source, "x86", trace, bill)
    assert not [k for k in _item(xml, "0010") if k.startswith("UPComp")]
    record = next(r for r in trace if r.get("type") == "item" and r["oz"].endswith("0010"))
    assert ("UPComp1", "unit_price_changed") in [tuple(d) for d in record["extras_dropped"]]


def test_a_quantity_edited_after_import_drops_split_and_determination(source: Any) -> None:
    bill = _bill(source)
    pos = bill.sections[0].positions[0]
    pos.quantity, pos.total = Decimal("12"), Decimal("1200.00")
    trace: list[dict[str, Any]] = []
    xml = _export(source, "x86", trace, bill)
    kinds = set(_item(xml, "0010"))
    assert "QtySplit" not in kinds and "QtyDeterm" not in kinds
    record = next(r for r in trace if r.get("type") == "item" and r["oz"].endswith("0010"))
    dropped = {tuple(d) for d in record["extras_dropped"]}
    assert {("QtySplit", "quantity_changed"), ("QtyDeterm", "quantity_changed")} <= dropped


def test_elements_no_phase_of_the_target_allows_are_reported_not_lost_silently(source: Any) -> None:
    trace: list[dict[str, Any]] = []
    _export(source, "x84", trace)
    record = next(r for r in trace if r.get("type") == "item" and r["oz"].endswith("0010"))
    dropped = {tuple(d) for d in record["extras_dropped"]}
    assert {("ALNGroupNo", "not_in_phase"), ("UPBkdn", "not_in_phase"), ("QtySplit", "not_in_phase")} <= dropped


def test_fidelity_report_lists_what_the_export_could_not_write(source: Any) -> None:
    from app.modules.boq.exchange_fidelity import analyze_gaeb_export

    bill = _bill(source)
    trace: list[dict[str, Any]] = []
    _export(source, "x84", trace, bill)
    report = analyze_gaeb_export(bill, trace, variant="x84")
    fields = {i.field for i in report.items if i.kind == "dropped_attribute"}
    assert {"ALNGroupNo", "UPBkdn", "QtySplit"} <= fields


@pytest.mark.parametrize("fmt", ["x83", "x84"])
def test_export_validates_against_the_profile(source: Any, fmt: str) -> None:
    etree = pytest.importorskip("lxml.etree")
    schema = etree.XMLSchema(etree.parse(str(_PROFILE / f"oce-gaeb-3.3-x{fmt[1:]}.xsd")))
    doc = etree.fromstring(_export(source, fmt).encode("utf-8"))
    assert schema.validate(doc), "; ".join(f"{e.line}:{e.message}" for e in schema.error_log[:6])


def _official(fmt: str) -> Any:
    etree = pytest.importorskip("lxml.etree")
    folder = os.environ.get("GAEB_XSD_DIR")
    path = Path(folder or "") / f"GAEB_DA_XML_{fmt[1:]}_3.3_2021-05.xsd"
    if not folder or not path.exists():
        pytest.skip("set GAEB_XSD_DIR to the unpacked GAEB 3.3 schema set")
    return etree, etree.XMLSchema(etree.parse(str(path)))


@pytest.mark.parametrize("fmt", ["x83", "x86"])
def test_export_validates_against_the_published_schema(source: Any, fmt: str) -> None:
    etree, schema = _official(fmt)
    doc = etree.fromstring(_export(source, fmt).encode("utf-8"))
    assert schema.validate(doc), "; ".join(f"{e.line}:{e.message}" for e in schema.error_log[:6])


# ── Wave 2: markup type, discount, X81 / X82 / X85 ───────────────────────────

_DISCOUNT_X86 = SOURCE_X86.replace(
    "<UPComp3>10.000</UPComp3>\n          <IT>1000.00</IT>",
    "<UPComp3>10.000</UPComp3><DiscountPcnt>5.000000</DiscountPcnt>\n          <IT>1000.00</IT>",
)


def _with_markup(bill: SimpleNamespace) -> SimpleNamespace:
    amount = (bill.direct_cost * Decimal("0.10")).quantize(Decimal("0.01"))
    bill.markups = [
        SimpleNamespace(
            id="m1",
            name="Gemeinkosten",
            markup_type="percentage",
            category="overhead",
            percentage=10.0,
            amount=amount,
            is_active=True,
            apply_to="direct_cost",
        )
    ]
    bill.net_total = bill.direct_cost + amount
    bill.grand_total = bill.net_total
    return bill


@pytest.mark.parametrize("fmt", ["x81", "x82", "x83", "x85", "x86"])
def test_every_phase_validates_against_the_published_schema(source: Any, fmt: str) -> None:
    etree, schema = _official(fmt)
    bill = _with_markup(_bill(source)) if fmt not in ("x81", "x83") else _bill(source)
    doc = etree.fromstring(_export(source, fmt, bill=bill).encode("utf-8"))
    assert schema.validate(doc), "; ".join(f"{e.line}:{e.message}" for e in schema.error_log[:6])


def test_x86_markup_item_names_its_type_and_base(source: Any) -> None:
    xml = _export(source, "x86", bill=_with_markup(_bill(source)))
    root = ET.fromstring(xml.split("-->", 1)[-1])
    mk = next(e for e in root.iter() if _local(e.tag) == "MarkupItem")
    assert [_local(c.tag) for c in mk][:3] == ["MarkupType", "ITMarkup", "Markup"]
    assert mk.find("{*}MarkupType").text == "AllInCat"


def test_x81_is_unpriced_and_x82_x85_x86_are_priced(source: Any) -> None:
    for fmt, priced in (("x81", False), ("x82", True), ("x85", True), ("x86", True)):
        item = _item(_export(source, fmt), "0010")
        assert ("UP" in item) is priced, fmt
        assert ("UPComp1" in item) is priced, fmt
        assert "QtyDeterm" in item and "ALNGroupNo" in item, fmt


def test_x85_has_no_open_quantity_flag_and_says_so(source: Any) -> None:
    trace: list[dict[str, Any]] = []
    xml = _export(source, "x85", trace)
    assert "QtyTBD" not in _item(xml, "0030")
    record = next(r for r in trace if r.get("type") == "item" and r["oz"].endswith("0030"))
    assert ("QtyTBD", "not_in_phase") in [tuple(d) for d in record["extras_dropped"]]


@pytest.mark.parametrize("fmt", ["x81", "x82", "x85"])
def test_new_phases_roundtrip_through_the_reader(source: Any, fmt: str) -> None:
    again = _parse(_export(source, fmt).encode("utf-8"))
    assert again.metadata["da_kind"] == fmt
    first, second = _items(source), _items(again)
    assert sorted(second) == sorted(first)
    for ordinal, pos in first.items():
        assert second[ordinal].description == pos.description
        assert second[ordinal].metadata.get("gaeb_long_text") == pos.metadata.get("gaeb_long_text")
        if fmt != "x81":
            assert second[ordinal].quantity == pos.quantity
            assert second[ordinal].metadata["gaeb_it"] == pos.metadata["gaeb_it"]


def test_discount_percent_roundtrips_while_the_prices_are_the_files_own() -> None:
    src = _parse(_DISCOUNT_X86.encode("utf-8"))
    xml = _export(src, "x86")
    assert _item(xml, "0010")["DiscountPcnt"][0].text == "5.000000"
    assert (
        _order(xml, "0010").index("UPComp3")
        < _order(xml, "0010").index("DiscountPcnt")
        < _order(xml, "0010").index("IT")
    )
    meta = next(p for o, p in _items(_parse(xml.encode("utf-8"))).items() if o.endswith("0010")).metadata
    kept = meta["gaeb_price_components"] + meta.get("gaeb_unmapped_elements", [])
    assert any(n["tag"] == "DiscountPcnt" and n["text"] == "5.000000" for n in kept)


def test_discount_percent_is_dropped_and_reported_when_the_price_changed() -> None:
    src = _parse(_DISCOUNT_X86.encode("utf-8"))
    bill = _bill(src)
    bill.sections[0].positions[0].unit_rate = Decimal("90")
    bill.sections[0].positions[0].total = Decimal("900.00")
    trace: list[dict[str, Any]] = []
    xml = _export(src, "x86", trace, bill)
    assert "DiscountPcnt" not in _item(xml, "0010")
    record = next(r for r in trace if r.get("type") == "item" and r["oz"].endswith("0010"))
    assert ("DiscountPcnt", "price_changed") in [tuple(d) for d in record["extras_dropped"]]


def test_fidelity_counts_x86_as_priced() -> None:
    from app.modules.boq.exchange_fidelity import PRICED_GAEB_VARIANTS, analyze_gaeb_export

    assert {"x82", "x84", "x85", "x86"} == set(PRICED_GAEB_VARIANTS)
    src = _parse(SOURCE_X86.encode("utf-8"))
    bill = _bill(src)
    trace: list[dict[str, Any]] = []
    _export(src, "x86", trace, bill)
    report = analyze_gaeb_export(bill, trace, variant="x86")
    assert not [i for i in report.items if i.field == "unit_rate" and (i.params or {}).get("by_design")]


def test_x84_export_follows_the_published_schema_and_records_what_it_leaves_out(source: Any) -> None:
    etree, schema = _official("x84")
    trace: list[dict[str, Any]] = []
    xml = _export(source, "x84", trace, _with_markup(_bill(source)))
    doc = etree.fromstring(xml.encode("utf-8"))
    assert schema.validate(doc), "; ".join(f"{e.line}:{e.message}" for e in schema.error_log[:6])
    item = _item(xml, "0010")
    assert not {"QU", "Provis"} & set(item)
    assert "OutlineText" not in xml
    record = next(r for r in trace if r.get("type") == "item" and r["oz"].endswith("0010"))
    dropped = {tuple(d) for d in record["extras_dropped"]}
    assert {("QU", "not_in_phase"), ("OutlineText", "not_in_phase"), ("Provis", "not_in_phase")} <= dropped


def test_x84_dropped_unit_and_kurztext_reach_the_fidelity_report(source: Any) -> None:
    from app.modules.boq.exchange_fidelity import analyze_gaeb_export

    bill = _bill(source)
    trace: list[dict[str, Any]] = []
    _export(source, "x84", trace, bill)
    fields = {i.field for i in analyze_gaeb_export(bill, trace, variant="x84").items}
    assert {"QU", "OutlineText", "Provis"} <= fields
