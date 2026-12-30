"""E-invoice clearance: registrations, filed documents and their history."""

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import shipped
from kit import Case, World

TABLES = ["oe_einvoice_clearance_event", "oe_einvoice_clearance_document", "oe_einvoice_clearance_profile"]
ROOT = "/api/v1/einvoice-clearance/"
PROFILES, DOCUMENTS = ROOT + "profiles/", ROOT + "documents/"
START = datetime(2026, 6, 2, 10, 0, 0, 560000, tzinfo=UTC)
ID = "e1c00000-0000-4000-8000-{:012d}"
UNKNOWN = ID.format(999)


async def seed(world: World) -> None:
    shared, foreign = world.projects["shared"], world.projects["foreign"]
    for number, company, country, active in (
        (1, "main", "IT", True),
        (2, "branch", "IT", False),
        (3, "main", "MX", True),
    ):
        await world.add(
            "oe_einvoice_clearance_profile",
            id=ID.format(number),
            company_key=company,
            country=country,
            regime="clearance",
            platform="Platform «Ü»",
            tax_registration_id=f"TAX-{number}",
            network_participant_id="",
            certificate_reference="",
            adapter_key="",
            sandbox=number != 3,
            mode="test" if number == 1 else "",
            is_active=active,
            settings=json.dumps({"b": 1, "a": {"z": None, "share": 0.5}} if number == 1 else {}),
            notes="Zeile\n" if number == 1 else "",
        )
    for number, project, profile, status, amount, days in (
        (11, shared, 1, "draft", "1234.50", 1),
        (12, shared, 3, "cleared", "0", 2),
        (13, foreign, 1, "draft", "1", 3),
    ):
        done = status == "cleared"
        await world.add(
            "oe_einvoice_clearance_document",
            id=ID.format(number),
            project_id=project,
            invoice_id=ID.format(500) if number == 11 else None,
            profile_id=ID.format(profile),
            country="IT" if profile == 1 else "MX",
            regime="clearance",
            document_format="xml",
            invoice_number=f"R-{number}",
            invoice_date="2026-06-01",
            currency_code="EUR",
            total_amount=Decimal(amount),
            payload="<x/>",
            payload_hash="abc",
            payload_media_type="application/xml",
            payload_size=4,
            country_fields=json.dumps({"code": "A"} if number == 11 else {}),
            status=status,
            authority_identifier="ID-1" if done else "",
            submitted_at=START if done else None,
            cleared_at=START + timedelta(hours=1) if done else None,
            cancelled_at=None,
            rejection_code="",
            rejection_message="",
            retry_count=0,
            cancellation_reason="",
            adapter_key="",
            document_kind="standard",
            previous_hash="",
            period="2026-06" if done else "",
            created_at=START + timedelta(days=days),
        )
    for number, sequence in ((21, 2), (22, 1)):
        await world.add(
            "oe_einvoice_clearance_event",
            id=ID.format(number),
            document_id=ID.format(12),
            sequence=sequence,
            event_type="submitted",
            from_status="draft",
            to_status="cleared",
            message="Gesendet «Ü»",
            authority_code="",
            raw_response=json.dumps({"ok": True, "n": 1} if number == 21 else {}),
            actor_id=world.people["ann"] if number == 21 else None,
        )


def ids(*numbers: int):  # noqa: ANN201
    return lambda body: [item["id"] for item in body] == [ID.format(n) for n in numbers]


FILED = DOCUMENTS + "?project_id={shared}"
ONE = DOCUMENTS + "{}"
EVENTS = ONE + "/events"

EMPTY = [
    Case("no registrations", PROFILES, check=lambda body: body == []),
    Case("no documents", FILED, check=lambda body: body == []),
]
CASES = [
    Case("registrations by country and company", PROFILES, check=ids(2, 1, 3)),
    Case("registrations, German", PROFILES, headers={"Accept-Language": "de"}),
    Case("registrations of one country", PROFILES + "?country=it", check=ids(2, 1)),
    Case("registrations of one company", PROFILES + "?company_key=%20main%20", check=ids(1, 3)),
    Case("active registrations", PROFILES + "?active_only=true", check=ids(1, 3)),
    Case("an empty country", PROFILES + "?country=", check=ids(2, 1, 3)),
    Case("a country too long", PROFILES + "?country=ITA", expect=422, by="python"),
    Case("one registration", PROFILES + ID.format(1)),
    Case("unknown registration", PROFILES + UNKNOWN, expect=404, by="python"),
    Case("registration id that is none", PROFILES + "nothing", expect=0, by="python"),
    Case("documents newest first", FILED, check=ids(12, 11)),
    Case("documents by status", FILED + "&status=DRAFT", check=ids(11)),
    Case("documents by country and regime", FILED + "&country=mx&regime=clearance", check=ids(12)),
    Case("documents of an invoice", FILED + "&invoice_id=" + ID.format(500), check=ids(11)),
    Case("documents of no such status", FILED + "&status=nothing", check=ids()),
    Case("documents of a foreign project", DOCUMENTS + "?project_id={foreign}", who="stranger", expect=404),
    Case("documents without a project", DOCUMENTS, expect=422, by="python"),
    Case("one document", ONE.format(ID.format(11))),
    Case("one cleared document", ONE.format(ID.format(12))),
    Case("a foreign document", ONE.format(ID.format(13)), who="stranger", expect=404),
    Case("unknown document", ONE.format(UNKNOWN), expect=404, by="python"),
    Case("document id that is none", ONE.format("nothing"), expect=0, by="python"),
    Case("events in sequence", EVENTS.format(ID.format(12)), check=ids(22, 21)),
    Case("no events", EVENTS.format(ID.format(11)), check=ids()),
    Case("events of a foreign document", EVENTS.format(ID.format(13)), who="stranger", expect=404),
    Case("events of an unknown document", EVENTS.format(UNKNOWN), expect=404, by="python"),
]
CASES += shipped.cases("/api/v1/einvoice-clearance/meta")
