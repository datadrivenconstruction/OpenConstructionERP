# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""GAEB import keeps an item's price components and unmapped elements as data."""

from __future__ import annotations

import asyncio

from app.modules.boq.importers.gaeb_xml import GAEBXMLImporter

X84 = """<?xml version="1.0" encoding="UTF-8"?>
<GAEB xmlns="http://www.gaeb.de/GAEB_DA_XML/DA84/3.3">
  <GAEBInfo><Version>3.3</Version></GAEBInfo>
  <Award><DP>84</DP><AwardInfo><Cur>EUR</Cur></AwardInfo>
    <BoQ ID="b1"><BoQInfo><Name>LV</Name></BoQInfo><BoQBody>
      <BoQCtgy ID="c1" RNoPart="01"><LblTx><p><span>Rohbau</span></p></LblTx><BoQBody><Itemlist>
        <Item ID="i1" RNoPart="0010">
          <Qty>10.000</Qty><QU>m3</QU><UP>100.000</UP><IT>1000.00</IT>
          <UPComp1>60.000</UPComp1>
          <UPBkdn><UPBkdn1>40.000</UPBkdn1><UPBkdn2 Label="Stoff">60.000</UPBkdn2></UPBkdn>
          <QtyDeterm><QtyTFrom>2.5*4</QtyTFrom></QtyDeterm>
          <Description><CompleteText><OutlineText><OutlTxt><TextOutlTxt><p><span>Beton</span></p></TextOutlTxt></OutlTxt></OutlineText></CompleteText></Description>
        </Item>
      </Itemlist></BoQBody></BoQCtgy>
    </BoQBody></BoQ></Award></GAEB>"""


def test_price_components_and_unmapped_elements_are_kept() -> None:
    parsed = asyncio.run(GAEBXMLImporter.parse(X84.encode("utf-8")))
    item = next(p for p in parsed.positions if not p.is_section)
    comps = item.metadata["gaeb_price_components"]
    assert [c["tag"] for c in comps] == ["UPComp1", "UPBkdn"]
    assert comps[0]["text"] == "60.000"
    assert comps[1]["children"][1] == {"tag": "UPBkdn2", "attrs": {"Label": "Stoff"}, "text": "60.000"}
    other = item.metadata["gaeb_unmapped_elements"]
    assert other[0]["tag"] == "QtyDeterm"
    assert other[0]["children"][0]["text"] == "2.5*4"
