"""Write XRechnung samples (CII and UBL) built by the einvoice module.

The KoSIT validator job (.github/workflows/einvoice-kosit.yml) feeds every file
this writes to the official XRechnung 3.0.x scenarios. The scenarios are the
construction cases a German contractor issues: retention, advance, partial,
final with deductions, reverse charge (§13b UStG), credit note.

Usage: python scripts/einvoice_kosit_samples.py <xml_dir> [<pdf_dir>]
"""

from __future__ import annotations

import base64
import copy
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.modules.einvoice import build_einvoice, render_einvoice  # noqa: E402
from app.modules.einvoice.pdf_embed import build_facturx_pdf  # noqa: E402

SELLER = {
    "name": "Bau GmbH",
    "vat_id": "DE123456789",
    "line1": "Baustrasse 1",
    "postcode": "10115",
    "city": "Berlin",
    "country_code": "DE",
    "contact_name": "Rechnungsstelle",
    "contact_phone": "+49 30 1234560",
    "contact_email": "rechnung@bau.example",
    "electronic_address": "rechnung@bau.example",
}
BUYER = {
    "name": "Stadt Beispiel",
    "line1": "Rathausplatz 1",
    "postcode": "12345",
    "city": "Beispielstadt",
    "country_code": "DE",
    "electronic_address": "04011000-1234512345-06",
    "electronic_address_scheme": "0204",
}
LINES = [
    {
        "description": "Beton C30/37",
        "unit": "m3",
        "quantity": Decimal("40"),
        "unit_rate": Decimal("20"),
        "amount": Decimal("800.00"),
    },
    {
        "description": "Schalung",
        "unit": "m2",
        "quantity": Decimal("100"),
        "unit_rate": Decimal("2"),
        "amount": Decimal("200.00"),
    },
]
X31 = (
    b'<?xml version="1.0" encoding="UTF-8"?>\n'
    b'<GAEB xmlns="http://www.gaeb.de/GAEB_DA_XML/DA31/3.3"><GAEBInfo><Version>3.3</Version></GAEBInfo></GAEB>'
)
IBAN = {"payee_iban": "DE02120300000000202051", "payment_means_code": "58"}


def _invoice(number: str, **einvoice: Any) -> dict[str, Any]:
    ei = {"seller": dict(SELLER), "buyer": dict(BUYER), "buyer_reference": BUYER["electronic_address"], **IBAN}
    ei.update(einvoice)
    return {
        "invoice_number": number,
        "invoice_direction": "receivable",
        "invoice_date": "2027-01-15",
        "due_date": "2027-02-14",
        "currency_code": "EUR",
        "amount_subtotal": Decimal("1000.00"),
        "tax_amount": Decimal("190.00"),
        "amount_total": Decimal("1190.00"),
        "metadata": {"einvoice": ei},
    }


def scenarios() -> dict[str, tuple[dict[str, Any], list[dict[str, Any]]]]:
    retention = _invoice("RE-2027-0001")
    retention["retention_amount"] = Decimal("50.00")
    retention["amount_total"] = Decimal("1140.00")

    reverse = _invoice(
        "RE-2027-0005",
        vat_category="AE",
        vat_rate="0",
        vat_exemption_reason="Steuerschuldnerschaft des Leistungsempfängers (§13b UStG)",
        vat_exemption_reason_code="VATEX-EU-AE",
    )
    reverse["metadata"]["einvoice"]["buyer"]["vat_id"] = "DE987654321"
    reverse["tax_amount"] = Decimal("0.00")
    reverse["amount_total"] = Decimal("1000.00")

    return {
        "01-retention": (retention, LINES),
        "02-advance": (_invoice("RE-2027-0002", type_code="386"), LINES),
        "03-partial": (_invoice("RE-2027-0003", type_code="875"), LINES),
        "04-final-with-deductions": (
            _invoice(
                "RE-2027-0004",
                type_code="877",
                preceding_invoices=[{"number": "RE-2027-0003", "date": "2026-12-01", "deducted_amount": "595.00"}],
            ),
            LINES,
        ),
        "05-reverse-charge-13b": (reverse, LINES),
        "07-gaeb-x31-attached": (
            _invoice(
                "RE-2027-0007",
                type_code="875",
                supporting_documents=[
                    # X31 is XML: referenced in the invoice XML, embedded in the hybrid PDF.
                    {
                        "id": "Aufmass_RE-2027-0007.x31",
                        "description": "GAEB DA XML X31 Mengenermittlung",
                        "mime_code": "application/xml",
                        "filename": "Aufmass_RE-2027-0007.x31",
                        "content_base64": base64.b64encode(X31).decode(),
                    },
                    # A PDF take-off sheet is an allowed BT-125 mime code and is embedded.
                    {
                        "id": "Aufmassblatt-1",
                        "description": "Aufmaßblatt",
                        "mime_code": "application/pdf",
                        "filename": "Aufmassblatt-1.pdf",
                        "content_base64": base64.b64encode(b"%PDF-1.4\n%%EOF\n").decode(),
                    },
                ],
            ),
            LINES,
        ),
        "06-credit-note": (
            _invoice(
                "GS-2027-0001", type_code="381", preceding_invoices=[{"number": "RE-2027-0001", "date": "2027-01-15"}]
            ),
            LINES,
        ),
    }


# profile -> file suffix. ZUGFeRD, Factur-X and EN 16931 carry the plain EN 16931 guideline,
# so the KoSIT "EN16931 (CII)" scenario judges it. Peppol BIS has no KoSIT
# scenario (it needs the OpenPeppol rules), so it is not in this set.
XML_PROFILES = {
    "xrechnung": "cii",
    "xrechnung_ubl": "ubl",
    "zugferd": "zugferd",
    "facturx": "facturx",
    "en16931": "en16931",
}
PDF_PROFILES = ("zugferd", "xrechnung")


def write_samples(out: Path) -> list[Path]:
    out.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for name, (invoice, lines) in scenarios().items():
        for profile, suffix in XML_PROFILES.items():
            _, _, xml = render_einvoice(
                invoice=copy.deepcopy(invoice), line_items=copy.deepcopy(lines), profile=profile
            )
            path = out / f"{name}-{suffix}.xml"
            path.write_bytes(xml)
            written.append(path)
    return written


def write_hybrid_pdfs(out: Path) -> list[Path]:
    """Factur-X / ZUGFeRD hybrids; CI extracts and XSD-checks the embedded XML."""
    out.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for name, (invoice, lines) in scenarios().items():
        for profile in PDF_PROFILES:
            ei = build_einvoice(invoice=copy.deepcopy(invoice), line_items=copy.deepcopy(lines), profile=profile)
            path = out / f"{name}-{profile}.pdf"
            path.write_bytes(build_facturx_pdf(ei))
            written.append(path)
    return written


if __name__ == "__main__":
    target = Path(sys.argv[1] if len(sys.argv) > 1 else "kosit-samples")
    for p in write_samples(target):
        print(p)
    if len(sys.argv) > 2:
        for p in write_hybrid_pdfs(Path(sys.argv[2])):
            print(p)
