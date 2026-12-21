"""GAEB DA XML 3.3 carries model links as catalogue assignments of type ``BIM``.

A position linked to IFC elements exports one ``CtlgAssign`` per GlobalId,
pointing at a ``Ctlg`` of ``CtlgType`` BIM declared in ``BoQInfo``; an import
turns those assignments back into the position's linked element ids.
"""

from __future__ import annotations

import asyncio
import uuid
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.modules.boq.gaeb_item_extras import ifc_global_ids
from app.modules.boq.importers.gaeb_xml import GAEBXMLImporter
from app.modules.boq.router import build_gaeb_xml

etree = pytest.importorskip("lxml.etree")

pytestmark = pytest.mark.allow_network

WALL = "2O2Fr$t4X7Zf8NOew3FLOH"
SLAB = "0K7w7JxS9B$Bq1tAoLhbXc"


def _bill(cad_ids: list[str]) -> SimpleNamespace:
    def pos(ordinal: str, ids: list[str]) -> SimpleNamespace:
        return SimpleNamespace(
            id=uuid.uuid4(),
            ordinal=ordinal,
            description=f"Position {ordinal}",
            unit="m2",
            quantity=Decimal("10"),
            unit_rate=Decimal("5"),
            total=Decimal("50.00"),
            classification={},
            metadata={},
            cad_element_ids=ids,
        )

    positions = [pos("01.0010", cad_ids), pos("01.0020", [])]
    return SimpleNamespace(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        name="LV",
        sections=[SimpleNamespace(id=uuid.uuid4(), ordinal="01", description="Rohbau", positions=positions)],
        positions=[],
        markups=[],
        direct_cost=Decimal("100.00"),
        net_total=Decimal("100.00"),
        grand_total=Decimal("100.00"),
        metadata={},
    )


def test_only_ifc_global_ids_leave_the_installation() -> None:
    db_id = str(uuid.uuid4())
    assert ifc_global_ids([WALL, db_id, "", WALL, "revit-12345", SLAB]) == [WALL, SLAB]


@pytest.mark.parametrize("gaeb_format", ["x81", "x83", "x86"])
def test_linked_guids_round_trip(gaeb_format: str) -> None:
    xml = build_gaeb_xml(
        _bill([WALL, str(uuid.uuid4()), SLAB]), project_name="P", project_currency="EUR", gaeb_format=gaeb_format
    )
    assert xml.count("<CtlgAssign>") == 2
    assert "<CtlgType>BIM</CtlgType>" in xml
    back = asyncio.run(GAEBXMLImporter.parse(xml.encode("utf-8")))
    items = {p.ordinal: p for p in back.positions if not p.is_section}
    linked = [p.cad_element_ids for p in items.values() if p.cad_element_ids]
    assert linked == [[WALL, SLAB]]


def test_a_bill_without_links_declares_no_catalogue() -> None:
    xml = build_gaeb_xml(_bill([]), project_name="P", project_currency="EUR", gaeb_format="x83")
    assert "Ctlg" not in xml


def test_the_bid_phase_carries_no_assignment() -> None:
    """The published X84 has no ``CtlgAssign`` on an item."""
    xml = build_gaeb_xml(_bill([WALL]), project_name="P", project_currency="EUR", gaeb_format="x84")
    assert "Ctlg" not in xml


@pytest.mark.parametrize("gaeb_format", ["x81", "x82", "x83", "x85", "x86"])
def test_published_schema_accepts_the_links(gaeb_format: str) -> None:
    from tests.unit.test_gaeb_export_xsd import _load_official_schema

    schema = _load_official_schema(gaeb_format[1:])
    xml = build_gaeb_xml(_bill([WALL, SLAB]), project_name="P", project_currency="EUR", gaeb_format=gaeb_format)
    assert schema.validate(etree.fromstring(xml.encode("utf-8"))), "; ".join(
        f"{e.line}:{e.message}" for e in schema.error_log[:8]
    )
