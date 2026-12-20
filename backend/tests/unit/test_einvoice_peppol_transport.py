"""Contract of the provider-neutral Peppol Access Point interface.

Every adapter (in-memory now, a contracted provider later) must behave like
this: SMP lookup by participant and document type, send with a receipt,
status tracking, inbox with acknowledge, and refusal of unknown receivers,
unsupported document types and non-invoice payloads.
"""

from copy import deepcopy
from decimal import Decimal

import pytest

from app.modules.einvoice import render_einvoice
from app.modules.einvoice.peppol_transport import (
    DOCTYPE_CREDIT_NOTE,
    DOCTYPE_INVOICE,
    DOCTYPE_XRECHNUNG_CII,
    AccessPoint,
    DocumentTypeNotSupported,
    InMemoryAccessPoint,
    MessageStatus,
    ParticipantId,
    ParticipantNotFound,
    PayloadRejected,
    document_type_for,
)

SELLER = ParticipantId("0088", "4000000000001")
BUYER = ParticipantId.parse("iso6523-actorid-upis::0204:04011000-1234512345-06")


def _xml(profile: str = "peppol") -> bytes:
    party = {
        "line1": "Baustrasse 1",
        "postcode": "10115",
        "city": "Berlin",
        "country_code": "DE",
        "contact_name": "Rechnungsstelle",
        "contact_phone": "+49 30 1",
        "contact_email": "r@bau.example",
    }
    invoice = {
        "invoice_number": "RE-1",
        "invoice_direction": "receivable",
        "invoice_date": "2027-01-15",
        "due_date": "2027-02-14",
        "currency_code": "EUR",
        "amount_subtotal": Decimal("100.00"),
        "tax_amount": Decimal("19.00"),
        "amount_total": Decimal("119.00"),
        "metadata": {
            "einvoice": {
                "seller": {
                    **party,
                    "name": "Bau GmbH",
                    "vat_id": "DE123456789",
                    "electronic_address": "4000000000001",
                    "electronic_address_scheme": "0088",
                },
                "buyer": {
                    **party,
                    "name": "Stadt Beispiel",
                    "electronic_address": "04011000-1234512345-06",
                    "electronic_address_scheme": "0204",
                },
                "buyer_reference": "04011000-1234512345-06",
                "payee_iban": "DE02120300000000202051",
            }
        },
    }
    lines = [
        {
            "description": "Beton",
            "unit": "m3",
            "quantity": Decimal("5"),
            "unit_rate": Decimal("20"),
            "amount": Decimal("100.00"),
        }
    ]
    return render_einvoice(invoice=deepcopy(invoice), line_items=lines, profile=profile)[2]


@pytest.fixture
def ap() -> InMemoryAccessPoint:
    net = InMemoryAccessPoint()
    net.register(SELLER)
    net.register(BUYER)
    return net


def test_in_memory_adapter_satisfies_the_protocol(ap):
    assert isinstance(ap, AccessPoint)


def test_participant_id_is_canonical_and_validated():
    assert str(ParticipantId("0204", "AbC")) == "0204:abc"
    assert ParticipantId.parse("0204:abc") == ParticipantId("0204", "abc")
    with pytest.raises(ValueError):
        ParticipantId("DE", "x")
    with pytest.raises(ValueError):
        ParticipantId.parse("no-scheme")


def test_smp_lookup_filters_by_document_type(ap):
    assert ap.lookup(BUYER, DOCTYPE_INVOICE).participant == BUYER
    assert ap.lookup(BUYER, DOCTYPE_XRECHNUNG_CII) is None
    assert ap.lookup(ParticipantId("0204", "unknown")) is None


def test_send_delivers_to_the_receivers_inbox_and_tracks_status(ap):
    payload = _xml()
    receipt = ap.send(sender=SELLER, receiver=BUYER, document_type=DOCTYPE_INVOICE, payload=payload)
    assert receipt.status is MessageStatus.SENT
    assert ap.status(receipt.message_id) is MessageStatus.SENT
    inbox = ap.receive(BUYER)
    assert [d.message_id for d in inbox] == [receipt.message_id]
    assert inbox[0].payload == payload
    ap.acknowledge(BUYER, receipt.message_id)
    assert ap.receive(BUYER) == []
    assert ap.status(receipt.message_id) is MessageStatus.DELIVERED


def test_send_refuses_unknown_receiver_unsupported_type_and_garbage(ap):
    with pytest.raises(ParticipantNotFound):
        ap.send(sender=SELLER, receiver=ParticipantId("0204", "nobody"), document_type=DOCTYPE_INVOICE, payload=_xml())
    with pytest.raises(DocumentTypeNotSupported):
        ap.send(sender=SELLER, receiver=BUYER, document_type=DOCTYPE_XRECHNUNG_CII, payload=_xml("xrechnung"))
    with pytest.raises(PayloadRejected):
        ap.send(sender=SELLER, receiver=BUYER, document_type=DOCTYPE_INVOICE, payload=b"<not-an-invoice/>")
    assert ap.receive(BUYER) == []


def test_document_type_for_profiles():
    assert document_type_for("peppol") == DOCTYPE_INVOICE
    assert document_type_for("peppol", credit_note=True) == DOCTYPE_CREDIT_NOTE
    assert document_type_for("xrechnung") == DOCTYPE_XRECHNUNG_CII
    with pytest.raises(ValueError):
        document_type_for("zugferd")
