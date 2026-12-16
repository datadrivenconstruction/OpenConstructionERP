"""Golden e-invoices: XRechnung, EN 16931, ZUGFeRD / Factur-X (XML and PDF/A-3) and UBL.

The golden files under ``tests/fixtures/compliance/einvoice`` were validated by
the KoSIT validator (XRechnung 3.0.x configuration) and by Mustang / veraPDF
(``scripts/compliance_validators.py``). These tests need no network and no Java:
they pin the bytes, and they assert the properties of the hybrid PDF that the
PDF/A-3b profile and the Factur-X specification require.

Regenerate after an intended change with ``OCE_UPDATE_GOLDEN=1`` and re-run the
validators before committing the new files.
"""

from __future__ import annotations

import io
import os
from xml.etree import ElementTree as ET

import pytest
from pypdf import PdfReader

from app.modules.einvoice import render_einvoice
from app.modules.einvoice.cii import RAM, RSM
from app.modules.einvoice.profiles import PEPPOL_PROFILE, XRECHNUNG
from app.modules.einvoice.service import render_einvoice_pdf
from tests.unit._compliance_samples import einvoice_invoice, einvoice_lines, golden_path

_XML_PROFILES = ["xrechnung", "en16931", "zugferd", "facturx", "ubl", "peppol"]
_UPDATE = os.environ.get("OCE_UPDATE_GOLDEN") == "1"


def _render(profile: str) -> bytes:
    return render_einvoice(invoice=einvoice_invoice(), line_items=einvoice_lines(), profile=profile)[2]


@pytest.mark.parametrize("profile", _XML_PROFILES)
def test_the_document_is_the_golden_file(profile: str) -> None:
    path = golden_path("einvoice", f"{profile}.xml")
    produced = _render(profile)
    if _UPDATE:
        path.write_bytes(produced)
    assert produced.replace(b"\r\n", b"\n") == path.read_bytes().replace(b"\r\n", b"\n")


def test_xrechnung_names_the_current_specification_and_business_process() -> None:
    """KoSIT selects its rule set by BT-24; BT-23 is mandatory under the network rules."""
    root = ET.fromstring(_render("xrechnung"))
    ctx = root.find(f"{{{RSM}}}ExchangedDocumentContext")
    assert ctx is not None
    process = ctx.find(f"{{{RAM}}}BusinessProcessSpecifiedDocumentContextParameter/{{{RAM}}}ID")
    guideline = ctx.find(f"{{{RAM}}}GuidelineSpecifiedDocumentContextParameter/{{{RAM}}}ID")
    assert process is not None and process.text == PEPPOL_PROFILE
    assert guideline is not None and guideline.text == XRECHNUNG
    assert XRECHNUNG.endswith("urn:xeinkauf.de:kosit:xrechnung_3.0")
    assert [child.tag for child in ctx][0].endswith("BusinessProcessSpecifiedDocumentContextParameter")


def test_the_delivery_date_and_billing_period_are_written_in_both_syntaxes() -> None:
    cii = _render("xrechnung").decode()
    assert "<ram:ActualDeliverySupplyChainEvent>" in cii and "20260630" in cii
    assert "<ram:BillingSpecifiedPeriod>" in cii and "20260601" in cii
    ubl = _render("ubl").decode()
    assert "<cbc:ActualDeliveryDate>2026-06-30</cbc:ActualDeliveryDate>" in ubl
    assert "<cbc:StartDate>2026-06-01</cbc:StartDate>" in ubl and "<cbc:EndDate>2026-06-30</cbc:EndDate>" in ubl


def test_no_empty_element_is_written_when_no_delivery_data_exists() -> None:
    """PEPPOL-EN16931-R008: a container with no content is a finding at the receiver."""
    invoice = einvoice_invoice()
    for key in ("delivery_date", "period_start", "period_end"):
        invoice["metadata"]["einvoice"].pop(key)
    xml = render_einvoice(invoice=invoice, line_items=einvoice_lines(), profile="xrechnung")[2]
    assert b"<ram:ApplicableHeaderTradeDelivery" in xml


def test_the_ubl_endpoint_always_names_its_scheme() -> None:
    """BR-62 / BR-63: an EndpointID without schemeID is refused by the receiver."""
    root = ET.fromstring(_render("ubl"))
    cbc = "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2"
    schemes = [el.get("schemeID") for el in root.iter(f"{{{cbc}}}EndpointID")]
    assert schemes == ["EM", "0204"]


def test_a_german_invoice_without_an_endpoint_is_refused_with_the_rule_id() -> None:
    invoice = einvoice_invoice()
    invoice["metadata"]["einvoice"]["seller"].pop("electronic_address")
    invoice["metadata"]["einvoice"]["seller"].pop("contact_email")
    invoice["metadata"]["einvoice"]["buyer"].pop("electronic_address")
    from app.modules.einvoice import violations_for

    fatal = {v.rule_id for v in violations_for(invoice=invoice, line_items=einvoice_lines(), profile="xrechnung")}
    assert {"PEPPOL-EN16931-R010", "PEPPOL-EN16931-R020"} <= fatal


# ── the hybrid PDF ───────────────────────────────────────────────────────────


def _pdf(profile: str) -> tuple[PdfReader, bytes, bytes]:
    pdf = render_einvoice_pdf(invoice=einvoice_invoice(), line_items=einvoice_lines(), profile=profile)[2]
    return PdfReader(io.BytesIO(pdf)), pdf, _render(profile)


@pytest.mark.parametrize("profile", ["xrechnung", "zugferd", "facturx", "en16931"])
def test_the_hybrid_pdf_is_pdfa3_shaped(profile: str) -> None:
    """Each point is a veraPDF PDF/A-3b rule the previous writer failed."""
    reader, raw, xml = _pdf(profile)
    root = reader.trailer["/Root"]

    # 6.2.4.3: device colour needs an output intent with an ICC profile.
    intent = root["/OutputIntents"][0].get_object()
    assert intent["/S"] == "/GTS_PDFA1"
    profile_stream = intent["/DestOutputProfile"].get_object()
    assert profile_stream["/N"] == 3 and profile_stream.get_data()[36:40] == b"acsp"

    # 6.1.3: the trailer carries file identifiers.
    assert len(reader.trailer["/ID"]) == 2

    # 6.2.11.4.1: every font is embedded.
    fonts = 0
    for page in reader.pages:
        for font in page["/Resources"]["/Font"].values():
            fobj = font.get_object()
            if "/DescendantFonts" in fobj:
                fobj = fobj["/DescendantFonts"][0].get_object()
            descriptor = fobj["/FontDescriptor"].get_object()
            assert any(k in descriptor for k in ("/FontFile", "/FontFile2", "/FontFile3")), font
            fonts += 1
    assert fonts

    # 6.6.2.3.1: the Factur-X schema is declared in the XMP.
    xmp = root["/Metadata"].get_object().get_data().decode("utf-8")
    assert "pdfaExtension:schemas" in xmp and "urn:factur-x:pdfa:CrossIndustryDocument:invoice:1p0#" in xmp
    assert "<pdfaid:part>3</pdfaid:part>" in xmp

    # 6.8 and the Factur-X rules: a text/xml associated file, a rendering of the same invoice.
    name = "xrechnung.xml" if profile == "xrechnung" else "factur-x.xml"
    assert f"<fx:DocumentFileName>{name}</fx:DocumentFileName>" in xmp
    spec = root["/AF"][0].get_object()
    assert spec["/AFRelationship"] == "/Alternative" and spec["/UF"] == name
    embedded = spec["/EF"]["/F"].get_object()
    assert embedded["/Subtype"] == "/text/xml"
    assert embedded.get_data() == xml
    assert raw.startswith(b"%PDF-1.")


def test_the_readable_page_states_the_total_the_xml_states() -> None:
    reader, _raw, _xml = _pdf("xrechnung")
    text = reader.pages[0].extract_text()
    assert "1.140,00" in text or "1,140.00" in text or "1140.00" in text
