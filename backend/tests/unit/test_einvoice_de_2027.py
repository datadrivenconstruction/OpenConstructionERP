"""The German e-invoice obligation of 1 January 2027, as worked examples.

Every figure here is synthetic. The cases are the five a German contractor
issues: an ordinary invoice, a partial construction invoice (Abschlag), a final
invoice that deducts the earlier ones, a credit note, and a reverse-charged
subcontract under section 13b UStG.

When ``XRECHNUNG_VALIDATOR_DIR`` points at the official validator configuration
and ``saxonche`` is installed, each document is also run through the XSD and the
EN 16931 and XRechnung schematron, the rules a receiver's validator applies.
"""

from __future__ import annotations

import copy
import os
import sys
import xml.etree.ElementTree as ET
from decimal import Decimal
from pathlib import Path

import pytest

from app.modules.einvoice import FATAL, render_einvoice, violations_for
from app.modules.einvoice.cii import RAM, RSM
from app.modules.einvoice.ubl import CAC, CBC

SELLER = {
    "name": "Muster Bau GmbH",
    "vat_id": "DE123456789",
    "country_code": "DE",
    "line1": "Baustrasse 1",
    "postcode": "10115",
    "city": "Berlin",
    "contact_name": "Erika Muster",
    "contact_phone": "+49301234567",
    "contact_email": "rechnung@muster-bau.example",
}
BUYER = {
    "name": "Stadt Beispielburg",
    "country_code": "DE",
    "line1": "Rathausplatz 1",
    "postcode": "80331",
    "city": "Muenchen",
    "electronic_address": "vergabe@beispielburg.example",
}
META = {
    "buyer_reference": "04011000-12345-67",
    "payee_iban": "DE89370400440532013000",
    "payee_bic": "COBADEFFXXX",
    "payment_terms": "Zahlbar innerhalb von 30 Tagen netto",
    "delivery_date": "2027-01-14",
    "period_start": "2026-12-01",
    "period_end": "2027-01-14",
}


def _invoice(number: str, meta: dict | None = None, **over: object) -> dict:
    base = {
        "invoice_number": number,
        "invoice_direction": "receivable",
        "invoice_date": "2027-01-15",
        "due_date": "2027-02-14",
        "currency_code": "EUR",
        "amount_subtotal": Decimal("1000.00"),
        "tax_amount": Decimal("190.00"),
        "retention_amount": Decimal("0"),
        "notes": None,
        "metadata": {"einvoice": {**META, **(meta or {})}},
    }
    base.update(over)
    return base


def _line(description: str, quantity: str, rate: str, **extra: str) -> dict:
    return {
        "description": description,
        "quantity": quantity,
        "unit": "m2",
        "unit_rate": rate,
        "amount": Decimal(quantity) * Decimal(rate),
        **extra,
    }


STANDARD = {"vat_rate": "19", "vat_category": "S"}
CASES = {
    "normal": (
        _invoice("RE-2027-001"),
        [_line("Putzarbeiten", "100", "6.00", **STANDARD), _line("Anstrich", "100", "4.00", **STANDARD)],
    ),
    "partial": (
        _invoice("AR-2027-002", {"type_code": "875"}),
        [_line("Abschlag 1 Rohbau", "1", "1000.00", **STANDARD)],
    ),
    "final": (
        _invoice(
            "SR-2027-003",
            {
                "type_code": "876",
                "preceding_invoices": [
                    {"number": "AR-2027-001", "date": "2027-01-10", "deducted_amount": "595.00"},
                    {"number": "AR-2027-002", "date": "2027-01-15", "deducted_amount": "357.00"},
                ],
            },
            amount_subtotal=Decimal("2000.00"),
            tax_amount=Decimal("380.00"),
        ),
        [_line("Gesamtleistung Rohbau", "1", "2000.00", **STANDARD)],
    ),
    "credit": (
        _invoice(
            "GS-2027-004",
            {"type_code": "381", "preceding_invoices": [{"number": "RE-2027-001", "date": "2027-01-15"}]},
        ),
        [_line("Gutschrift Putz", "100", "10.00", **STANDARD)],
    ),
    "reverse_charge": (
        _invoice(
            "RE-2027-005",
            {
                "vat_exemption_reason": "Steuerschuldnerschaft des Leistungsempfaengers (par. 13b UStG)",
                "vat_exemption_reason_code": "vatex-eu-ae",
                "buyer": {**BUYER, "vat_id": "DE987654321"},
            },
            tax_amount=Decimal("0"),
        ),
        [_line("Trockenbau", "100", "10.00", vat_rate="0", vat_category="AE")],
    ),
}
PROFILES = ("xrechnung", "xrechnung_ubl", "zugferd")


def _render(case: str, profile: str, *, seller: dict | None = None, buyer: dict | None = None) -> bytes:
    invoice, lines = CASES[case]
    parties = {"seller": SELLER if seller is None else seller}
    parties["buyer"] = invoice["metadata"]["einvoice"].get("buyer") or BUYER if buyer is None else buyer
    return render_einvoice(invoice=copy.deepcopy(invoice), line_items=lines, profile=profile, **parties)[2]


def _cii(case: str, profile: str = "xrechnung") -> ET.Element:
    return ET.fromstring(_render(case, profile))


def _text(root: ET.Element, path: str, ns: dict[str, str]) -> str | None:
    el = root.find(path, ns)
    return el.text if el is not None else None


CII_NS = {"rsm": RSM, "ram": RAM}
UBL_NS = {"cbc": CBC, "cac": CAC}


# --- worked examples --------------------------------------------------------


def test_a_normal_invoice_adds_up_and_is_a_380() -> None:
    root = _cii("normal")
    summ = "rsm:SupplyChainTradeTransaction/ram:ApplicableHeaderTradeSettlement/ram:SpecifiedTradeSettlementHeaderMonetarySummation"
    assert _text(root, "rsm:ExchangedDocument/ram:TypeCode", CII_NS) == "380"
    assert _text(root, f"{summ}/ram:LineTotalAmount", CII_NS) == "1000.00"
    assert _text(root, f"{summ}/ram:GrandTotalAmount", CII_NS) == "1190.00"
    assert _text(root, f"{summ}/ram:DuePayableAmount", CII_NS) == "1190.00"
    assert root.find(f"{summ}/ram:TotalPrepaidAmount", CII_NS) is None


def test_a_partial_construction_invoice_carries_code_875() -> None:
    assert _text(_cii("partial"), "rsm:ExchangedDocument/ram:TypeCode", CII_NS) == "875"


def test_a_326_partial_invoice_is_accepted_without_a_warning() -> None:
    invoice, lines = copy.deepcopy(CASES["partial"])
    invoice["metadata"]["einvoice"]["type_code"] = "326"
    found = violations_for(invoice=invoice, line_items=lines, profile="xrechnung", seller=SELLER, buyer=BUYER)
    assert not [v for v in found if v.rule_id == "BR-DE-17"]
    assert not [v for v in found if v.severity == FATAL]


def test_a_final_invoice_deducts_what_the_partial_invoices_billed() -> None:
    """2000.00 net + 380.00 VAT = 2380.00, less 595.00 + 357.00 already billed = 1428.00 due."""
    root = _cii("final")
    settlement = "rsm:SupplyChainTradeTransaction/ram:ApplicableHeaderTradeSettlement"
    summ = f"{settlement}/ram:SpecifiedTradeSettlementHeaderMonetarySummation"
    assert _text(root, "rsm:ExchangedDocument/ram:TypeCode", CII_NS) == "876"
    assert _text(root, f"{summ}/ram:GrandTotalAmount", CII_NS) == "2380.00"
    assert _text(root, f"{summ}/ram:TotalPrepaidAmount", CII_NS) == "952.00"
    assert _text(root, f"{summ}/ram:DuePayableAmount", CII_NS) == "1428.00"
    # The CII binding holds one BG-3; the most recent is written and the list is in the note.
    assert _text(root, f"{settlement}/ram:InvoiceReferencedDocument/ram:IssuerAssignedID", CII_NS) == "AR-2027-002"
    notes = [n.text or "" for n in root.findall("rsm:ExchangedDocument/ram:IncludedNote/ram:Content", CII_NS)]
    assert any("AR-2027-001" in n and "AR-2027-002" in n for n in notes)


def test_a_final_invoice_in_ubl_references_every_partial_invoice() -> None:
    root = ET.fromstring(_render("final", "xrechnung_ubl"))
    refs = [e.text for e in root.findall("cac:BillingReference/cac:InvoiceDocumentReference/cbc:ID", UBL_NS)]
    assert refs == ["AR-2027-001", "AR-2027-002"]
    assert _text(root, "cac:LegalMonetaryTotal/cbc:PrepaidAmount", UBL_NS) == "952.00"
    assert _text(root, "cac:LegalMonetaryTotal/cbc:PayableAmount", UBL_NS) == "1428.00"


def test_a_credit_note_is_a_381_and_names_the_invoice_it_credits() -> None:
    root = _cii("credit")
    assert _text(root, "rsm:ExchangedDocument/ram:TypeCode", CII_NS) == "381"
    ref = "rsm:SupplyChainTradeTransaction/ram:ApplicableHeaderTradeSettlement/ram:InvoiceReferencedDocument"
    assert _text(root, f"{ref}/ram:IssuerAssignedID", CII_NS) == "RE-2027-001"


def test_a_reverse_charged_subcontract_is_category_ae_with_the_section_13b_reason() -> None:
    root = _cii("reverse_charge")
    tax = "rsm:SupplyChainTradeTransaction/ram:ApplicableHeaderTradeSettlement/ram:ApplicableTradeTax"
    assert _text(root, f"{tax}/ram:CategoryCode", CII_NS) == "AE"
    assert _text(root, f"{tax}/ram:CalculatedAmount", CII_NS) == "0.00"
    assert "13b" in (_text(root, f"{tax}/ram:ExemptionReason", CII_NS) or "")
    buyer_vat = "rsm:SupplyChainTradeTransaction/ram:ApplicableHeaderTradeAgreement/ram:BuyerTradeParty/ram:SpecifiedTaxRegistration/ram:ID"
    assert _text(root, buyer_vat, CII_NS) == "DE987654321"


# --- the shape the official schemas and rules demand ----------------------------


def test_xrechnung_cii_names_the_business_process_before_the_guideline() -> None:
    ctx = _cii("normal").find("rsm:ExchangedDocumentContext", CII_NS)
    assert ctx is not None
    tags = [child.tag.split("}")[1] for child in ctx]
    assert tags == ["BusinessProcessSpecifiedDocumentContextParameter", "GuidelineSpecifiedDocumentContextParameter"]
    guideline = _text(ctx, "ram:GuidelineSpecifiedDocumentContextParameter/ram:ID", CII_NS)
    assert guideline == "urn:cen.eu:en16931:2017#compliant#urn:xeinkauf.de:kosit:xrechnung_3.0"


def test_zugferd_keeps_the_plain_en16931_guideline_and_no_business_process() -> None:
    ctx = _cii("normal", "zugferd").find("rsm:ExchangedDocumentContext", CII_NS)
    assert ctx is not None
    assert [c.tag.split("}")[1] for c in ctx] == ["GuidelineSpecifiedDocumentContextParameter"]
    assert _text(ctx, "ram:GuidelineSpecifiedDocumentContextParameter/ram:ID", CII_NS) == "urn:cen.eu:en16931:2017"


def test_the_payment_account_uses_the_d16b_element_name() -> None:
    root = _cii("normal")
    acct = (
        "rsm:SupplyChainTradeTransaction/ram:ApplicableHeaderTradeSettlement/ram:SpecifiedTradeSettlementPaymentMeans"
    )
    assert _text(root, f"{acct}/ram:PayeePartyCreditorFinancialAccount/ram:IBANID", CII_NS) == "DE89370400440532013000"


def test_the_performance_period_and_delivery_date_are_written() -> None:
    root = _cii("normal")
    trade = "rsm:SupplyChainTradeTransaction"
    period = f"{trade}/ram:ApplicableHeaderTradeSettlement/ram:BillingSpecifiedPeriod"
    assert (
        _text(
            root,
            f"{period}/ram:StartDateTime/udt:DateTimeString",
            {**CII_NS, "udt": "urn:un:unece:uncefact:data:standard:UnqualifiedDataType:100"},
        )
        == "20261201"
    )
    delivery = f"{trade}/ram:ApplicableHeaderTradeDelivery/ram:ActualDeliverySupplyChainEvent/ram:OccurrenceDateTime"
    assert root.find(delivery, CII_NS) is not None


def test_xrechnung_ubl_carries_profile_endpoints_and_period() -> None:
    root = ET.fromstring(_render("normal", "xrechnung_ubl"))
    assert (
        _text(root, "cbc:CustomizationID", UBL_NS)
        == "urn:cen.eu:en16931:2017#compliant#urn:xeinkauf.de:kosit:xrechnung_3.0"
    )
    assert _text(root, "cbc:ProfileID", UBL_NS) == "urn:fdc:peppol.eu:2017:poacc:billing:01:1.0"
    seller_ep = root.find("cac:AccountingSupplierParty/cac:Party/cbc:EndpointID", UBL_NS)
    buyer_ep = root.find("cac:AccountingCustomerParty/cac:Party/cbc:EndpointID", UBL_NS)
    assert seller_ep is not None and seller_ep.get("schemeID") == "EM"
    assert buyer_ep is not None and buyer_ep.get("schemeID") == "EM"
    assert _text(root, "cac:InvoicePeriod/cbc:StartDate", UBL_NS) == "2026-12-01"
    assert _text(root, "cac:Delivery/cbc:ActualDeliveryDate", UBL_NS) == "2027-01-14"


def test_a_credit_note_in_ubl_is_a_credit_note_document() -> None:
    root = ET.fromstring(_render("credit", "xrechnung_ubl"))
    assert root.tag.endswith("}CreditNote")
    assert _text(root, "cbc:CreditNoteTypeCode", UBL_NS) == "381"


# --- what a user is warned about before issuing -----------------------------


def _findings(**changes: object) -> dict[str, str]:
    invoice, lines = copy.deepcopy(CASES["normal"])
    seller = dict(SELLER)
    buyer = dict(BUYER)
    for key in changes.get("drop", ()):  # type: ignore[attr-defined]
        for party in (seller, buyer, invoice["metadata"]["einvoice"]):
            party.pop(key, None)
    found = violations_for(invoice=invoice, line_items=lines, profile="xrechnung", seller=seller, buyer=buyer)
    return {v.rule_id: v.severity for v in found}


def test_a_complete_invoice_has_no_finding_at_all() -> None:
    assert _findings() == {}


@pytest.mark.parametrize(
    ("dropped", "rule"),
    [
        (("buyer_reference",), "BR-DE-15"),
        (("vat_id",), "BR-DE-16"),
        (("contact_name", "contact_phone", "contact_email"), "BR-DE-2"),
    ],
)
def test_a_missing_mandatory_field_is_fatal_under_the_rule_a_receiver_quotes(dropped: tuple, rule: str) -> None:
    assert _findings(drop=dropped).get(rule) == FATAL


def test_a_missing_buyer_address_is_fatal_as_peppol_r010() -> None:
    assert _findings(drop=("electronic_address",)).get("PEPPOL-EN16931-R010") == FATAL


def test_a_missing_seller_email_is_fatal_as_peppol_r020() -> None:
    invoice, lines = copy.deepcopy(CASES["normal"])
    seller = {k: v for k, v in SELLER.items() if k != "contact_email"}
    found = violations_for(invoice=invoice, line_items=lines, profile="xrechnung", seller=seller, buyer=BUYER)
    assert "PEPPOL-EN16931-R020" in {v.rule_id for v in found if v.severity == FATAL}


def test_the_seller_contact_email_serves_as_the_seller_endpoint() -> None:
    root = _cii("normal")
    uri = root.find(
        "rsm:SupplyChainTradeTransaction/ram:ApplicableHeaderTradeAgreement/ram:SellerTradeParty/ram:URIUniversalCommunication/ram:URIID",
        CII_NS,
    )
    assert uri is not None
    assert uri.text == "rechnung@muster-bau.example"
    assert uri.get("schemeID") == "EM"


def test_a_missing_performance_date_warns_but_does_not_block() -> None:
    invoice, lines = copy.deepcopy(CASES["normal"])
    for key in ("delivery_date", "period_start", "period_end"):
        invoice["metadata"]["einvoice"].pop(key)
    found = violations_for(invoice=invoice, line_items=lines, profile="xrechnung", seller=SELLER, buyer=BUYER)
    assert {v.rule_id: v.severity for v in found} == {"BR-DE-TMP-32": "warning"}


def test_a_corrected_invoice_must_name_the_one_it_corrects() -> None:
    invoice, lines = copy.deepcopy(CASES["normal"])
    invoice["metadata"]["einvoice"]["type_code"] = "384"
    found = violations_for(invoice=invoice, line_items=lines, profile="xrechnung", seller=SELLER, buyer=BUYER)
    assert "BR-DE-26" in {v.rule_id for v in found if v.severity == FATAL}


def test_zugferd_is_not_held_to_the_xrechnung_only_rules() -> None:
    invoice, lines = copy.deepcopy(CASES["normal"])
    invoice["metadata"]["einvoice"].pop("buyer_reference")
    found = violations_for(invoice=invoice, line_items=lines, profile="zugferd", seller=SELLER, buyer=BUYER)
    assert not [v for v in found if v.severity == FATAL]


def test_a_mistyped_iban_warns_under_br_de_19_and_a_valid_one_does_not() -> None:
    invoice, lines = copy.deepcopy(CASES["normal"])
    invoice["metadata"]["einvoice"]["payee_iban"] = "DE89370400440532013001"
    found = violations_for(invoice=invoice, line_items=lines, profile="xrechnung", seller=SELLER, buyer=BUYER)
    assert {v.rule_id: v.severity for v in found} == {"BR-DE-19": "warning"}
    invoice["metadata"]["einvoice"]["payee_iban"] = "DE89 3704 0044 0532 0130 00"
    found = violations_for(invoice=invoice, line_items=lines, profile="xrechnung", seller=SELLER, buyer=BUYER)
    assert found == []


# --- the validation rule that warns before issuing ------------------------------


def _readiness(drop: tuple[str, ...] = ()) -> list:
    import asyncio

    from app.modules.finance.validators import evaluate_outgoing_invoice, register_finance_rules

    register_finance_rules()
    invoice, lines = copy.deepcopy(CASES["normal"])
    seller, buyer = dict(SELLER), dict(BUYER)
    for key in drop:
        for party in (seller, buyer, invoice["metadata"]["einvoice"]):
            party.pop(key, None)
    invoice["metadata"]["einvoice"].update({"seller": seller, "buyer": buyer})
    return asyncio.run(evaluate_outgoing_invoice({"invoice": invoice, "line_items": lines}))


def test_a_ready_invoice_raises_nothing_before_issuing() -> None:
    assert _readiness() == []


def test_missing_einvoice_fields_are_raised_before_issuing_with_the_rule_a_receiver_quotes() -> None:
    results = _readiness(drop=("buyer_reference", "electronic_address", "delivery_date", "period_start", "period_end"))
    blocking = {r.details["rule"] for r in results if r.details["blocking"]}
    assert blocking == {"BR-DE-15", "PEPPOL-EN16931-R010"}
    assert {r.details["rule"] for r in results} >= {"BR-DE-TMP-32"}
    assert all(r.rule_id == "finance.outgoing_invoice_einvoice_ready" for r in results)


# --- receiving -------------------------------------------------------------------


@pytest.mark.parametrize("profile", ["xrechnung", "xrechnung_ubl", "zugferd"])
def test_an_issued_invoice_is_read_back_by_the_inbox(profile: str) -> None:
    from app.modules.einvoice.inbound import parse_inbound

    parsed = parse_inbound(_render("final", profile))
    assert parsed.invoice_number == "SR-2027-003"
    assert parsed.supplier_name == "Muster Bau GmbH"
    assert parsed.supplier_tax_id == "DE123456789"
    assert (parsed.amount_net, parsed.amount_tax, parsed.amount_gross) == (
        Decimal("2000.00"),
        Decimal("380.00"),
        Decimal("2380.00"),
    )
    assert parsed.findings == []


def test_a_credit_note_is_flagged_as_one_by_the_inbox() -> None:
    from app.modules.einvoice.inbound import parse_inbound

    assert parse_inbound(_render("credit", "xrechnung")).is_credit_note
    assert parse_inbound(_render("credit", "xrechnung_ubl")).is_credit_note


def test_the_inbox_reads_the_xml_inside_a_zugferd_hybrid_pdf() -> None:
    from app.modules.einvoice import render_einvoice_pdf
    from app.modules.einvoice.inbound import extract_embedded_einvoice, parse_inbound

    invoice, lines = copy.deepcopy(CASES["normal"])
    _, _, pdf = render_einvoice_pdf(invoice=invoice, line_items=lines, profile="zugferd", seller=SELLER, buyer=BUYER)
    xml = extract_embedded_einvoice(pdf)
    assert xml is not None
    assert parse_inbound(xml).invoice_number == "RE-2027-001"


def test_a_plain_pdf_has_no_embedded_invoice() -> None:
    from app.modules.einvoice.inbound import extract_embedded_einvoice

    assert extract_embedded_einvoice(b"%PDF-1.4 not really a pdf") is None


# --- the official rules, when the validator bundle is available ----------------

_BUNDLE = os.environ.get("XRECHNUNG_VALIDATOR_DIR")


@pytest.mark.skipif(not _BUNDLE, reason="XRECHNUNG_VALIDATOR_DIR is not set")
@pytest.mark.parametrize("profile", PROFILES)
@pytest.mark.parametrize("case", list(CASES))
def test_the_document_passes_the_official_validation_rules(case: str, profile: str, tmp_path: Path) -> None:
    pytest.importorskip("saxonche")
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts"))
    from kosit_validate import validate

    path = tmp_path / f"{case}_{profile}.xml"
    path.write_bytes(_render(case, profile))
    fatal = [f for f in validate(path, Path(_BUNDLE or "")) if f[1] in ("fatal", "error")]
    assert fatal == []
