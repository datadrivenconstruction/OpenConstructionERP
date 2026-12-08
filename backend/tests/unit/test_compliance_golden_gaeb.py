"""Golden GAEB DA XML 3.3 documents (X83, X84, X86) and the import -> export -> import round trip.

The golden files were validated against the schemas GAEB publishes (3.3, 2021-05);
the same validation runs in CI through ``OCE_GAEB_FETCH_XSD`` in
``test_gaeb_export_xsd.py``. These tests need no network.
Regenerate with ``OCE_UPDATE_GOLDEN=1`` and re-validate before committing.
"""

from __future__ import annotations

import asyncio
import os
import re
import uuid
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.modules.boq.importers.gaeb_xml import GAEBXMLImporter
from app.modules.boq.router import build_gaeb_xml
from tests.unit._compliance_samples import gaeb_bill, golden_path, normalize_gaeb

_UPDATE = os.environ.get("OCE_UPDATE_GOLDEN") == "1"
_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "gaeb"


@pytest.mark.parametrize("fmt", ["x83", "x84", "x86"])
def test_the_export_is_the_golden_file(fmt: str) -> None:
    xml = build_gaeb_xml(gaeb_bill(), project_name="Demo", project_currency="EUR", gaeb_format=fmt)
    produced = normalize_gaeb(xml).encode("utf-8")
    path = golden_path("gaeb", f"demo.{fmt}")
    if _UPDATE:
        path.write_bytes(produced)
    assert produced.replace(b"\r\n", b"\n") == path.read_bytes().replace(b"\r\n", b"\n")


def test_x84_carries_only_what_the_bid_schema_allows() -> None:
    """The published X84 item is Qty, UP, IT, VAT and texts: no QU, Provis or OutlineText."""
    xml = build_gaeb_xml(gaeb_bill(), project_name="Demo", project_currency="EUR", gaeb_format="x84")
    assert "<QU>" not in xml and "<Provis>" not in xml and "<OutlineText>" not in xml


def test_x86_names_owner_before_contractor_and_labels_the_markup_category() -> None:
    xml = build_gaeb_xml(gaeb_bill(), project_name="Demo", project_currency="EUR", gaeb_format="x86")
    assert xml.index("<OWN>") < xml.index("<CTR>")
    assert "<MarkupType>IdentAsMark</MarkupType>" in xml


def _key(ordinal: str) -> str:
    return re.sub(r"[^0-9A-Za-z]", "", ordinal)


def _bill_from_import(result) -> SimpleNamespace:
    positions = []
    for p in result.positions:
        if p.is_section:
            continue
        q, r = Decimal(str(p.quantity)), Decimal(str(p.unit_rate))
        positions.append(
            SimpleNamespace(
                id=uuid.uuid4(),
                ordinal=p.ordinal,
                description=p.description,
                unit=p.unit,
                quantity=q,
                unit_rate=r,
                total=(q * r).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
                classification=p.classification,
                metadata=dict(p.metadata),
                metadata_=dict(p.metadata),
            )
        )
    direct = sum((p.total for p in positions), Decimal(0))
    return SimpleNamespace(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        name="RT",
        sections=[],
        positions=positions,
        markups=[],
        direct_cost=direct,
        net_total=direct,
        grand_total=direct,
        metadata=dict(result.metadata),
    )


def _semantics(result) -> dict[str, tuple[str, Decimal, Decimal, str]]:
    return {
        _key(p.ordinal): (p.unit, Decimal(str(p.quantity)), Decimal(str(p.unit_rate)), " ".join(p.description.split()))
        for p in result.positions
        if not p.is_section
    }


@pytest.mark.parametrize(
    "fixture",
    ["frankfurt_rohbau_x83.x83", "oce_conformance_x83.x83", "synthetic_drywall_provis_x83.x83"],
)
def test_import_export_import_keeps_every_position_unit_quantity_and_text(fixture: str) -> None:
    first = asyncio.run(GAEBXMLImporter.parse((_FIXTURES / fixture).read_bytes()))
    xml = build_gaeb_xml(_bill_from_import(first), project_name="P", project_currency="EUR", gaeb_format="x83")
    second = asyncio.run(GAEBXMLImporter.parse(xml.encode("utf-8")))
    assert first.errors == [] and second.errors == []
    assert _semantics(first) == _semantics(second)
    assert len(_semantics(first)) > 0


def test_a_priced_bid_round_trips_its_prices() -> None:
    first = asyncio.run(GAEBXMLImporter.parse((_FIXTURES / "oce_conformance_x84.x84").read_bytes()))
    xml = build_gaeb_xml(_bill_from_import(first), project_name="P", project_currency="EUR", gaeb_format="x84")
    second = asyncio.run(GAEBXMLImporter.parse(xml.encode("utf-8")))
    # The bid phase states no unit, so only ordinal, quantity and price are compared.
    a = {k: v[1:3] for k, v in _semantics(first).items()}
    b = {k: v[1:3] for k, v in _semantics(second).items()}
    assert a == b and a
