"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠Unit tests for the Factur-X / ZUGFeRD hybrid PDF builder."""

import io
import xml.etree.ElementTree as ET
from decimal import Decimal

import pytest
from pypdf import PdfReader

from app.modules.einvoice import build_einvoice
from app.modules.einvoice.cii import EInvoiceError, build_cii_xml
from app.modules.einvoice.pdf_embed import build_facturx_pdf


def _invoice() -> dict:
    return {
        "invoice_number": "RE-2026-0100",
        "invoice_direction": "receivable",
        "invoice_date": "2026-07-05",
        "due_date": "2026-08-04",
        "currency_code": "EUR",
        "amount_subtotal": Decimal("1000.00"),
        "tax_amount": Decimal("190.00"),
        "retention_amount": Decimal("0"),
        "amount_total": Decimal("1190.00"),
        "notes": None,
        "metadata": {
            "einvoice": {
                "seller": {
                    "name": "Bau GmbH",
                    "vat_id": "DE123456789",
                    "city": "Berlin",
                    "postcode": "10115",
                    "country_code": "DE",
                },
                "buyer": {"name": "Stadt Beispiel", "city": "Cork", "country_code": "DE"},
            }
        },
    }


def _lines() -> list[dict]:
    return [
        {
            "description": "Concrete C30/37",
            "unit": "m3",
            "quantity": Decimal("40"),
            "unit_rate": Decimal("20"),
            "amount": Decimal("800.00"),
        },
        {
            "description": "Formwork",
            "unit": "m2",
            "quantity": Decimal("100"),
            "unit_rate": Decimal("2"),
            "amount": Decimal("200.00"),
        },
    ]


def test_hybrid_pdf_embeds_the_cii_xml():
    ei = build_einvoice(invoice=_invoice(), line_items=_lines(), profile="zugferd")
    pdf = build_facturx_pdf(ei)

    # A real PDF.
    assert pdf[:5] == b"%PDF-"

    reader = PdfReader(io.BytesIO(pdf))
    # The CII XML is embedded under the Factur-X attachment name.
    assert "factur-x.xml" in reader.attachments
    embedded = reader.attachments["factur-x.xml"][0]
    assert embedded == build_cii_xml(ei)
    # It parses and carries the invoice number.
    assert b"RE-2026-0100" in embedded

    # Associated-file relationship at the catalog level.
    root = reader.trailer["/Root"]
    assert "/AF" in root
    # XMP metadata declares the Factur-X conformance.
    meta = root["/Metadata"].get_data()
    assert b"ConformanceLevel" in meta
    assert b"factur-x.xml" in meta


def test_the_attachment_is_related_as_an_alternative_rendering():
    """The one property a lenient reader will not notice is missing.

    Factur-X 1.08 and ZUGFeRD 2.4 require /AFRelationship /Alternative, because
    the XML is the same invoice in another form. Under /Data a receiver that
    picks its attachment by relationship finds no invoice at all, while the
    file still opens, still holds a correctly named factur-x.xml and still
    passes every check that looks only at the name or the bytes.
    """
    ei = build_einvoice(invoice=_invoice(), line_items=_lines(), profile="zugferd")
    reader = PdfReader(io.BytesIO(build_facturx_pdf(ei)))

    associated = reader.trailer["/Root"]["/AF"]
    assert len(associated) == 1
    spec = associated[0].get_object()
    assert spec["/AFRelationship"] == "/Alternative"
    assert spec["/F"] == "factur-x.xml"
    assert spec["/UF"] == "factur-x.xml"


def test_the_embedded_invoice_reads_back_as_the_invoice_that_was_sent():
    """Read the hybrid the way a receiver does: open the PDF, parse the XML.

    Comparing the attachment against ``build_cii_xml`` only proves the same
    function ran twice. Parsing it and reading the business terms out proves
    the document a receiver opens carries the figures the sender approved.
    """
    ei = build_einvoice(invoice=_invoice(), line_items=_lines(), profile="zugferd")
    reader = PdfReader(io.BytesIO(build_facturx_pdf(ei)))
    root = ET.fromstring(reader.attachments["factur-x.xml"][0])

    ram = "{urn:un:unece:uncefact:data:standard:ReusableAggregateBusinessInformationEntity:100}"
    rsm = "{urn:un:unece:uncefact:data:standard:CrossIndustryInvoice:100}"

    # Anchored on ExchangedDocument, because ExchangedDocumentContext carries a
    # ram:ID of its own holding the specification URN, and a loose .//ram:ID
    # would read that one and still look like it found the invoice number.
    number = root.find(f"{rsm}ExchangedDocument/{ram}ID")
    payable = root.find(f".//{ram}SpecifiedTradeSettlementHeaderMonetarySummation/{ram}GrandTotalAmount")

    assert number is not None and number.text == "RE-2026-0100"
    assert payable is not None and Decimal(payable.text or "0") == ei.grand_total


def test_hybrid_pdf_rejects_ubl_profiles():
    ei = build_einvoice(invoice=_invoice(), line_items=_lines(), profile="peppol")
    with pytest.raises(EInvoiceError):
        build_facturx_pdf(ei)


def test_a_long_invoice_prints_every_line_and_the_totals_on_later_pages():
    """The page used to stop at the first page's bottom and drop the rest."""
    lines = [
        {
            "description": f"Position {n:02d}",
            "unit": "m2",
            "quantity": Decimal("1"),
            "unit_rate": Decimal("10"),
            "amount": Decimal("10.00"),
        }
        for n in range(1, 81)
    ]
    inv = _invoice()
    inv["amount_subtotal"] = Decimal("800.00")
    inv["tax_amount"] = Decimal("152.00")
    ei = build_einvoice(invoice=inv, line_items=lines, profile="zugferd")
    reader = PdfReader(io.BytesIO(build_facturx_pdf(ei)))
    assert len(reader.pages) >= 2
    text = "\n".join(page.extract_text() for page in reader.pages)
    assert all(f"Position {n:02d}" in text for n in range(1, 81))
    last = reader.pages[-1].extract_text()
    assert "Amount due" in last
    assert "952.00 EUR" in last


def test_a_credit_note_page_is_titled_as_one():
    inv = _invoice()
    inv["metadata"]["einvoice"]["credit_note"] = True
    ei = build_einvoice(invoice=inv, line_items=_lines(), profile="zugferd")
    assert ei.type_code == "381"
    page = PdfReader(io.BytesIO(build_facturx_pdf(ei))).pages[0].extract_text()
    assert "CREDIT NOTE" in page
    assert "INVOICE" not in page.replace("e-invoice", "")


def test_the_page_states_each_vat_group_and_the_exemption_reason():
    """Reverse charge beside standard-rated works: the XML's BG-23 and BT-120 reach the reader."""
    lines = _lines()
    lines[0]["vat_rate"] = Decimal("19")
    lines[0]["vat_category"] = "S"
    lines[1]["vat_rate"] = Decimal("0")
    lines[1]["vat_category"] = "AE"
    inv = _invoice()
    inv["tax_amount"] = Decimal("152.00")
    inv["metadata"]["einvoice"]["vat_exemption_reason"] = "Reverse charge"
    ei = build_einvoice(invoice=inv, line_items=lines, profile="zugferd")
    page = PdfReader(io.BytesIO(build_facturx_pdf(ei))).pages[0].extract_text()
    assert "VAT S 19% on 800.00 EUR" in page
    assert "VAT AE 0% on 200.00 EUR" in page
    assert "152.00 EUR" in page
    assert "VAT exemption reason: Reverse charge" in page


def test_the_page_prints_the_unit_price_the_xml_carries():
    lines = _lines()
    lines[0]["unit_rate"] = Decimal("12.3456")
    ei = build_einvoice(invoice=_invoice(), line_items=lines, profile="zugferd")
    assert b"<ram:ChargeAmount>12.3456</ram:ChargeAmount>" in build_cii_xml(ei)
    page = PdfReader(io.BytesIO(build_facturx_pdf(ei))).pages[0].extract_text()
    assert "12.3456" in page
    # A price at the currency's own precision still prints as money.
    assert "2.00" in page
