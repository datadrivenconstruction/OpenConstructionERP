"""E-invoice clearance: registrations, filed documents and their history."""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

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
    await seed_terms(world)


#: Countries whose mandate knows deadlines, a hash chain, a network or a document for a whole month.
ABROAD: tuple[tuple[int, str, str, str, dict[str, Any]], ...] = (
    (4, "IN", "other", "sandbox", {"annual_turnover": "200000000"}),
    (5, "MY", "other", "live", {"annual_turnover": 6000000}),
    (6, "PL", "other", "export", {}),
    (7, "SA", "other", "sandbox", {}),
    (8, "DE", "other", "live", {}),
    (9, "XX", "other", "", {}),
    (10, "MY", "second", "", {"annual_turnover": 4000000.5}),
)
RECEIPTS = [
    {"number": "A-1", "date": "2026-02-28", "net": "9500", "tax": "500.00"},
    {"number": "A-2", "date": "2026-02-01T08:00:00", "net": "9500.10", "tax": 500},
    {"number": 3, "date": "2026-03-01", "net": "1"},
]


async def seed_terms(world: World) -> None:
    """Documents of ann's own project, each at another point of its life."""
    now = datetime.now(UTC).replace(microsecond=0)
    for number, country, company, mode, settings in ABROAD:
        await world.fill(
            "oe_einvoice_clearance_profile",
            id=ID.format(number),
            company_key=company,
            country=country,
            regime="clearance",
            tax_registration_id="" if country == "SA" else "T-1",
            network_participant_id=" " if country == "DE" else "",
            mode=mode,
            is_active=True,
            settings=json.dumps(settings),
        )

    def ago(days: int) -> str:
        return (datetime.now(UTC).date() - timedelta(days=days)).isoformat()

    async def filed(number: int, profile: int, project: str = "mine", **values: Any) -> None:
        values["country_fields"] = json.dumps(values.pop("fields", {}))
        row = {
            "country": next(entry[1] for entry in ABROAD if entry[0] == profile),
            "invoice_number": f"R-{number}",
            "invoice_date": "2026-06-01",
            "currency_code": "EUR",
            "total_amount": Decimal("10.50"),
            "status": "draft",
            "document_kind": "standard",
            "created_at": START + timedelta(days=number),
        }
        await world.fill(
            "oe_einvoice_clearance_document",
            id=ID.format(number),
            project_id=world.projects[project],
            profile_id=ID.format(profile),
            **row | values,
        )

    await filed(31, 4, invoice_date=ago(40), fields={"buyer_name": "Käufer & Söhne"})
    await filed(32, 4, invoice_date=ago(25), status="queued")
    await filed(33, 4, status="cleared", submitted_at=now - timedelta(hours=30), cleared_at=now - timedelta(hours=2))
    await filed(34, 7, document_kind="simplified", fields={"issued_at": (now - timedelta(hours=20)).isoformat()})
    local = (now + timedelta(hours=2)).replace(tzinfo=None).isoformat()
    await filed(35, 7, document_kind="simplified", previous_hash="abc", fields={"issued_at": f"{local}+03:00"})
    await filed(
        36, 5, document_kind="consolidated", period="2026-02", status="validated", fields={"receipts": RECEIPTS}
    )
    await filed(
        37, 10, document_kind="consolidated", period="2026-02", status="cleared", fields={"receipts": RECEIPTS},
        cleared_at=now - timedelta(hours=60, microseconds=-250),
    )  # fmt: skip
    await filed(38, 6, status="submitted", submitted_at=now)
    await filed(39, 6, status="cleared", authority_identifier="K-1", cleared_at=now)
    await filed(40, 8, status="validated")
    await filed(41, 9)
    await filed(43, 5, status="reported", submitted_at=now - timedelta(hours=100))
    await filed(44, 4, invoice_date="2024-01-31", status="rejected")
    await filed(42, 4, "foreign", invoice_date="2024-01-31")


async def dated_soon(world: World) -> None:
    await world.db.execute(
        "UPDATE oe_einvoice_clearance_document SET invoice_date = 'soon' WHERE id = $1", ID.format(42)
    )


async def on_the_second(world: World) -> None:
    """Both sides count whole seconds, so the two requests start with a new one."""
    await asyncio.sleep(1.02 - datetime.now(UTC).microsecond / 1_000_000)


def ids(*numbers: int):  # noqa: ANN201
    return lambda body: [item["id"] for item in body] == [ID.format(n) for n in numbers]


FILED = DOCUMENTS + "?project_id={shared}"
ONE = DOCUMENTS + "{}"
EVENTS = ONE + "/events"
SET_UP = ["DE", "IN", "IT", "MX", "MY", "PL", "SA"]
OVERVIEW, SETUP, TERMS = DOCUMENTS + "overview", ROOT + "setup/", ONE + "/lifecycle"


def terms(number: int, name: str, check: Any) -> Case:
    return Case(f"terms, {name}", TERMS.format(ID.format(number)), before=on_the_second, check=check)


def rules(*wanted: str):  # noqa: ANN201
    return lambda body: [found["rule_id"] for found in body["findings"]] == list(wanted)


def state(body: Any) -> list[str]:
    return [deadline["state"] for deadline in body["deadlines"]]


EMPTY = [
    Case("no registrations", PROFILES, check=lambda body: body == []),
    Case("nothing set up", SETUP, check=lambda body: body == []),
    Case("overview, no documents", OVERVIEW + "?project_id={shared}", check=lambda body: body == []),
    Case("no documents", FILED, check=lambda body: body == []),
]
CASES = [
    Case("registrations by country and company", PROFILES, check=ids(8, 4, 2, 1, 3, 5, 10, 6, 7, 9)),
    Case("registrations, German", PROFILES, headers={"Accept-Language": "de"}),
    Case("registrations of one country", PROFILES + "?country=it", check=ids(2, 1)),
    Case("registrations of one company", PROFILES + "?company_key=%20main%20", check=ids(1, 3)),
    Case("active registrations", PROFILES + "?active_only=true", check=ids(8, 4, 1, 3, 5, 10, 6, 7, 9)),
    Case("an empty country", PROFILES + "?country=", check=ids(8, 4, 2, 1, 3, 5, 10, 6, 7, 9)),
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
    Case("overview", OVERVIEW + "?project_id={shared}", check=lambda body: len(body) == 2),
    Case(
        "overview, nearest deadline first",
        OVERVIEW + "?project_id={mine}",
        before=on_the_second,
        check=lambda body: len(body) == 12 and body[0]["id"] == ID.format(31) and body[-1]["deadline"] is None,
    ),
    Case("overview of somebody else", OVERVIEW + "?project_id={mine}", who="stranger", expect=404),
    Case(
        "overview, a date that is none", OVERVIEW + "?project_id={foreign}", who="ben", by="python", before=dated_soon
    ),
    Case("overview without a project", OVERVIEW, expect=422, by="python"),
    Case("what is set up", SETUP, check=lambda body: [row["country"] for row in body] == SET_UP),
    Case("what is set up, German", SETUP, who="viewer", headers={"Accept-Language": "de"}),
    Case("terms", TERMS.format(ID.format(11)), check=lambda body: body["allowed_actions"] == ["validate", "download"]),
    terms(31, "too late", lambda body: rules("EINV-IN-001")(body) and state(body) == ["overdue"]),
    terms(32, "soon, without a warning", lambda body: rules()(body) and state(body) == ["warning"]),
    terms(33, "may be cancelled", lambda body: state(body) == ["ok"] and "cancel" in body["allowed_actions"]),
    terms(34, "soon", rules("EINV-CORE-003", "EINV-SA-001")),
    terms(35, "in another time zone", lambda body: body["deadlines"][0]["starts_at"].endswith("+03:00")),
    terms(36, "a whole month", rules("EINV-MY-002", "EINV-CORE-007", "EINV-MY-001")),
    terms(37, "a whole month, relieved", rules("EINV-CORE-007")),
    terms(38, "no number yet", rules("EINV-PL-001", "EINV-CORE-006")),
    terms(39, "to be corrected", lambda body: body["allowed_actions"] == ["correct", "download"]),
    terms(40, "over a network", lambda body: body["allowed_actions"] == ["send", "download"]),
    terms(43, "no longer to be cancelled", lambda body: state(body) == ["overdue"]),
    terms(44, "before there was a term", lambda body: body["deadlines"] == []),
    Case("terms of an unknown country", TERMS.format(ID.format(41)), expect=0, by="python"),
    Case("terms, a date that is none", TERMS.format(ID.format(42)), who="ben", by="python"),
    Case("terms of a foreign document", TERMS.format(ID.format(31)), who="stranger", expect=404),
    Case("terms of an unknown document", TERMS.format(UNKNOWN), expect=404, by="python"),
]


PROFILE = "oe_einvoice_clearance_profile"
BASE = {"DELETE " + PROFILES + "{profile_id}": PROFILES + ID.format(2)}


def remove(name: str, number: int, expect: int = 204, **how: Any) -> Case:
    how.setdefault("leaves", {f"DELETE {PROFILE}": 1} if expect == 204 else {})
    return Case(name, PROFILES + ID.format(number), method="DELETE", expect=expect, **how)


CASES += [
    remove("remove an unused registration", 2),
    remove("remove one with two documents", 1, 409),
    remove("remove one with a document, German", 3, 409, headers={"Accept-Language": "de"}),
    remove("remove an unknown registration", 999, 404),
    remove("removed twice", 2, again=404),
    remove("removed at once", 2, 0, together=4, statuses=(204, 404), leaves={f"DELETE {PROFILE}": 1}),
]
