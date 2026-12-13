# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""ÖNORM A 2063 (ONLV) reader: hierarchy, texts, units and quantities of a synthetic file.

The fixture is written for this test, with the element names of the public
sample the reader was built from (see ``importers/onlv.py``).
"""

from __future__ import annotations

import asyncio

import pytest

from app.modules.boq import importers as boq_importers
from app.modules.boq.importers import ImporterParseError
from app.modules.boq.importers.onlv import OnlvImporter

NS = "http://www.oenorm.at/schema/A2063/2021-03-01"
ONLV = f"""<?xml version="1.0" encoding="utf-8" ?>
<onlv xmlns="{NS}">
  <metaden/>
  <entwurfs-lv>
    <kenndaten><lvcode>T-1</lvcode><vorhaben>Wohnhaus</vorhaben><lvbezeichnung>Rohbau</lvbezeichnung><wkz>EUR</wkz></kenndaten>
    <gliederung-lg><lg-liste>
      <lg nr="01"><lg-eigenschaften><ueberschrift>Erdarbeiten</ueberschrift></lg-eigenschaften>
        <ulg-liste>
          <ulg nr="A1"><ulg-eigenschaften><ueberschrift>Aushub</ueberschrift></ulg-eigenschaften>
            <positionen>
              <grundtextnr nr="01"><grundtext><langtext><p>Baugrubenaushub maschinell.</p>
                <ul><li>Klasse 3-5</li></ul></langtext></grundtext>
                <folgeposition ftnr="A" mfv=""><pos-eigenschaften>
                  <stichwort>Aushub bis 2 m</stichwort>
                  <langtext><p>Tiefe bis 2 m.</p></langtext>
                  <einheit>m3</einheit><pzzv><normalposition/></pzzv><lvmenge>1.250,500</lvmenge>
                  <preis-fantasie>1</preis-fantasie>
                </pos-eigenschaften></folgeposition>
                <folgeposition ftnr="B" mfv=""><pos-eigenschaften>
                  <stichwort>Aushub bis 4 m</stichwort><einheit>m3</einheit><pzzv><normalposition/></pzzv>
                </pos-eigenschaften></folgeposition>
              </grundtextnr>
            </positionen>
          </ulg>
        </ulg-liste>
      </lg>
    </lg-liste></gliederung-lg>
  </entwurfs-lv>
</onlv>""".replace("<metaden/>", "<metadaten><programmsystem>X</programmsystem></metadaten>")


@pytest.fixture(scope="module")
def parsed():
    return asyncio.run(OnlvImporter.parse(ONLV.encode("utf-8")))


def test_hierarchy_ordinals_and_nesting_keys(parsed) -> None:
    rows = [(p.ordinal, p.is_section) for p in parsed.positions]
    assert rows == [("01", True), ("01.A1", True), ("01.A1.01.A", False), ("01.A1.01.B", False)]
    item = parsed.positions[2]
    assert item.metadata["import_section"] == "01.A1"
    assert (item.metadata["onlv_lg"], item.metadata["onlv_ulg"], item.metadata["onlv_grundtextnr"]) == (
        "01",
        "A1",
        "01",
    )
    assert parsed.document_order and parsed.currency == "EUR"


def test_texts_units_and_quantity(parsed) -> None:
    a, b = parsed.positions[2], parsed.positions[3]
    assert a.description == "Aushub bis 2 m" and a.unit == "m3" and a.quantity == 1250.5
    assert a.metadata["description_full"] == "Baugrubenaushub maschinell.\n- Klasse 3-5\nTiefe bis 2 m."
    assert b.quantity == 0.0 and b.metadata["onlv_quantity_missing"] is True
    assert [p.description for p in parsed.positions[:2]] == ["Erdarbeiten", "Aushub"]


def test_unknown_position_element_is_kept_and_reported(parsed) -> None:
    kept = parsed.positions[2].metadata["onlv_unmapped_elements"]
    assert kept == [{"tag": "preis-fantasie", "text": "1"}]
    assert any(f["field"] == "preis-fantasie" and f["severity"] == "warning" for f in parsed.fidelity)
    assert any(f["field"] == "lvmenge" for f in parsed.fidelity)


def test_detection_and_registry() -> None:
    assert OnlvImporter.detect(b"<x/>", "lv.onlv")
    assert OnlvImporter.detect(f'<onlv xmlns="{NS}">'.encode(), "lv.xml")
    assert not OnlvImporter.detect(b"<GAEB/>", "lv.xml")
    assert OnlvImporter in boq_importers.REGISTERED_IMPORTERS


def test_not_an_onlv_file_is_refused() -> None:
    with pytest.raises(ImporterParseError):
        asyncio.run(OnlvImporter.parse(b'<root xmlns="x"/>'))
