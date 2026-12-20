# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Provider-neutral Peppol Access Point interface.

The platform builds Peppol BIS Billing 3.0 / XRechnung documents itself; it
does not run a certified Access Point. Sending and receiving goes through a
contracted provider. Every provider adapter implements :class:`AccessPoint`,
so the rest of the code never depends on one vendor's API:

* ``lookup``  - SMP lookup: can the receiver take this document type, and where.
* ``send``    - hand a document to the network; returns a tracking receipt.
* ``status``  - delivery state of a sent message.
* ``receive`` - inbound documents not yet acknowledged.
* ``acknowledge`` - mark an inbound document as taken over.

:class:`InMemoryAccessPoint` is the reference implementation used by tests,
demos and local development. It enforces the same contract a real adapter must
(unknown receiver, unsupported document type, unparseable payload).
"""

from __future__ import annotations

import enum
import hashlib
import itertools
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

# Peppol document type identifiers (busdox-docid-qns scheme). Check them against
# the current Peppol code list when the first provider adapter is wired.
_BIS3 = "urn:cen.eu:en16931:2017#compliant#urn:fdc:peppol.eu:2017:poacc:billing:3.0::2.1"
DOCTYPE_INVOICE = f"urn:oasis:names:specification:ubl:schema:xsd:Invoice-2::Invoice##{_BIS3}"
DOCTYPE_CREDIT_NOTE = f"urn:oasis:names:specification:ubl:schema:xsd:CreditNote-2::CreditNote##{_BIS3}"
_XR = "urn:cen.eu:en16931:2017#compliant#urn:xeinkauf.de:kosit:xrechnung_3.0::2.1"
DOCTYPE_XRECHNUNG_UBL = f"urn:oasis:names:specification:ubl:schema:xsd:Invoice-2::Invoice##{_XR}"
DOCTYPE_XRECHNUNG_CII = (
    "urn:un:unece:uncefact:data:standard:CrossIndustryInvoice:100::CrossIndustryInvoice"
    "##urn:cen.eu:en16931:2017#compliant#urn:xeinkauf.de:kosit:xrechnung_3.0::D16B"
)
PROCESS_BILLING = "urn:fdc:peppol.eu:2017:poacc:billing:01:1.0"

_SCHEME = re.compile(r"^\d{4}$")


class AccessPointError(Exception):
    """Base error of every Access Point adapter."""


class ParticipantNotFound(AccessPointError):
    """The receiver is not registered in the SMP/SML."""


class DocumentTypeNotSupported(AccessPointError):
    """The receiver is registered but does not accept this document type."""


class PayloadRejected(AccessPointError):
    """The provider refused the payload (schema, business rules, size)."""


@dataclass(frozen=True)
class ParticipantId:
    """Peppol participant identifier: ISO 6523 ICD scheme + value (e.g. 0204 + Leitweg-ID)."""

    scheme: str
    value: str

    def __post_init__(self) -> None:
        if not _SCHEME.match(self.scheme):
            raise ValueError(f"participant scheme must be a 4-digit ISO 6523 ICD code, got {self.scheme!r}")
        if not self.value.strip():
            raise ValueError("participant value is empty")

    @classmethod
    def parse(cls, text: str) -> ParticipantId:
        """Parse ``"0204:04011000-1234512345-06"`` (optionally prefixed with ``iso6523-actorid-upis::``)."""
        raw = text.strip().removeprefix("iso6523-actorid-upis::")
        scheme, sep, value = raw.partition(":")
        if not sep:
            raise ValueError(f"participant id needs 'scheme:value', got {text!r}")
        return cls(scheme, value.strip())

    def __str__(self) -> str:
        # Peppol identifiers compare case-insensitively; the canonical form is lower case.
        return f"{self.scheme}:{self.value.lower()}"


class MessageStatus(enum.StrEnum):
    QUEUED = "queued"
    SENT = "sent"  # accepted by the receiving Access Point (AS4 receipt)
    DELIVERED = "delivered"  # receiver confirmed (e.g. Peppol MLR / invoice response)
    FAILED = "failed"  # transport failure after retries
    REJECTED = "rejected"  # receiver or provider refused the document


@dataclass(frozen=True)
class SmpEndpoint:
    participant: ParticipantId
    document_types: frozenset[str]
    access_point_url: str | None = None


@dataclass(frozen=True)
class SendReceipt:
    message_id: str
    status: MessageStatus
    sender: ParticipantId
    receiver: ParticipantId
    document_type: str
    sha256: str


@dataclass(frozen=True)
class InboundDocument:
    message_id: str
    sender: ParticipantId
    receiver: ParticipantId
    document_type: str
    payload: bytes


@runtime_checkable
class AccessPoint(Protocol):
    """What every provider adapter implements."""

    name: str

    def lookup(self, participant: ParticipantId, document_type: str | None = None) -> SmpEndpoint | None: ...

    def send(
        self, *, sender: ParticipantId, receiver: ParticipantId, document_type: str, payload: bytes
    ) -> SendReceipt: ...

    def status(self, message_id: str) -> MessageStatus: ...

    def receive(self, participant: ParticipantId) -> list[InboundDocument]: ...

    def acknowledge(self, participant: ParticipantId, message_id: str) -> None: ...


@dataclass
class InMemoryAccessPoint:
    """Reference adapter: an in-process network of registered participants."""

    name: str = "in-memory"
    _smp: dict[str, SmpEndpoint] = field(default_factory=dict)
    _inbox: dict[str, list[InboundDocument]] = field(default_factory=dict)
    _status: dict[str, MessageStatus] = field(default_factory=dict)
    _ids: itertools.count = field(default_factory=lambda: itertools.count(1))

    def register(
        self, participant: ParticipantId, document_types: Iterable[str] = (DOCTYPE_INVOICE, DOCTYPE_CREDIT_NOTE)
    ) -> None:
        self._smp[str(participant)] = SmpEndpoint(participant, frozenset(document_types), "memory://ap")
        self._inbox.setdefault(str(participant), [])

    def lookup(self, participant: ParticipantId, document_type: str | None = None) -> SmpEndpoint | None:
        ep = self._smp.get(str(participant))
        if ep is None or (document_type and document_type not in ep.document_types):
            return None
        return ep

    def send(
        self, *, sender: ParticipantId, receiver: ParticipantId, document_type: str, payload: bytes
    ) -> SendReceipt:
        ep = self._smp.get(str(receiver))
        if ep is None:
            raise ParticipantNotFound(str(receiver))
        if document_type not in ep.document_types:
            raise DocumentTypeNotSupported(f"{receiver} does not accept {document_type}")
        _check_payload(payload)
        message_id = f"mem-{next(self._ids):06d}"
        self._inbox[str(receiver)].append(InboundDocument(message_id, sender, receiver, document_type, payload))
        self._status[message_id] = MessageStatus.SENT
        return SendReceipt(
            message_id, MessageStatus.SENT, sender, receiver, document_type, hashlib.sha256(payload).hexdigest()
        )

    def status(self, message_id: str) -> MessageStatus:
        try:
            return self._status[message_id]
        except KeyError:
            raise AccessPointError(f"unknown message {message_id}") from None

    def receive(self, participant: ParticipantId) -> list[InboundDocument]:
        return list(self._inbox.get(str(participant), []))

    def acknowledge(self, participant: ParticipantId, message_id: str) -> None:
        box = self._inbox.get(str(participant), [])
        if not any(doc.message_id == message_id for doc in box):
            raise AccessPointError(f"no inbound message {message_id} for {participant}")
        self._inbox[str(participant)] = [doc for doc in box if doc.message_id != message_id]
        self._status[message_id] = MessageStatus.DELIVERED


def _check_payload(payload: bytes) -> None:
    """Refuse what no real Access Point would forward: a payload that is not an EN 16931 invoice."""
    from app.modules.einvoice.inbound import InboundParseError, parse_inbound

    try:
        parse_inbound(payload)
    except InboundParseError as exc:
        raise PayloadRejected(str(exc)) from exc


def document_type_for(profile: str, *, credit_note: bool = False) -> str:
    """Peppol document type identifier for an einvoice profile name."""
    if profile == "xrechnung":
        return DOCTYPE_XRECHNUNG_CII
    if profile == "xrechnung_ubl":
        return DOCTYPE_XRECHNUNG_UBL
    if profile == "peppol":
        return DOCTYPE_CREDIT_NOTE if credit_note else DOCTYPE_INVOICE
    raise ValueError(f"profile {profile!r} is not sent over Peppol")
