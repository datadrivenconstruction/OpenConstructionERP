"""Guarantees: the register, summary and exposure, the portfolio, credit lines and the payment gate."""

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from kit import Case, World

TABLES = [
    "oe_guarantees_event",
    "oe_guarantees_document",
    "oe_guarantees_guarantee",
    "oe_guarantees_facility",
    "oe_contracts_security",
    "oe_contracts_contract",
]
API = "/api/v1/guarantees/"
ID = "7c2e0000-0000-4000-8014-{:012d}"
UNKNOWN = ID.format(999)
SUBCONTRACTOR = ID.format(500)
LINE, SPENT, EMPTY_LINE = (ID.format(i) for i in range(601, 604))
BARE_GATE, NEEDS, HELD, LEGACY, FOREIGN_CONTRACT = (ID.format(i) for i in range(701, 706))
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
TODAY = datetime.now(UTC).date()


PLACES: dict[str, str] = {}
BEFORE: dict[str, str | None] = {}


async def arrive(world: World) -> None:
    """Other modules have records under the same names, so these are named while these cases run."""
    BEFORE.update({name: world.objects.get(name) for name in PLACES})
    world.objects.update(PLACES)


async def leave(world: World) -> None:
    for name, before in BEFORE.items():
        world.objects.pop(name, None)
        if before:
            world.objects[name] = before


def money(text: str | None) -> Decimal | None:
    return None if text is None else Decimal(text)


async def own_project(world: World) -> None:
    """A project of these cases, open to the same people as "shared"."""
    ident = str(uuid.uuid5(uuid.NAMESPACE_URL, "guarantees_case"))
    await world.db.execute(
        "INSERT INTO oe_projects_project SELECT (json_populate_record(p, json_build_object('id', $1::text, "
        "'name', 'guarantees_case'))).* FROM oe_projects_project p WHERE p.id = $2",
        ident,
        world.projects["shared"],
    )
    world.projects["guarantees_case"] = ident
    team = await world.add("oe_teams_team", project_id=ident, name="compare", metadata="{}")
    for who, user in world.people.items():
        if who not in ("lead", "clerk", "stranger"):
            await world.add("oe_teams_membership", team_id=team, user_id=user, role="member")


async def seed(world: World) -> None:
    await own_project(world)

    async def add(table: str, ident: str, at: int, **values: Any) -> None:
        moment = START + timedelta(minutes=at, microseconds=at * 7)
        await world.add(table, id=ident, created_at=moment, updated_at=START, **values)

    for ident, name, bank, currency, limit, expiry in (
        (LINE, "bond line", "Alpha Bank", "EUR", "100000", date(2027, 1, 31)),
        (SPENT, "usd line", "Alpha Bank", "USD", "3000", None),
        (EMPTY_LINE, "unused", "Zed Bank", "EUR", "0", None),
    ):
        await add(
            "oe_guarantees_facility",
            ident,
            1,
            name=name,
            bank_name=bank,
            currency=currency,
            limit_amount=money(limit),
            expiry_date=expiry,
        )

    async def contract(ident: str, code: str, project: str, terms: str) -> None:
        await add(
            "oe_contracts_contract",
            ident,
            1,
            code=code,
            title=code,
            contract_type="lump_sum",
            counterparty_type="client",
            project_id=world.projects[project],
            total_value=money("1000"),
            currency="EUR",
            retention_percent=money("5"),
            retention_release_event="substantial_completion",
            status="active",
            terms=terms,
            metadata="{}",
        )

    await contract(BARE_GATE, "G-1", "guarantees_case", "{}")
    await contract(NEEDS, "G-2", "guarantees_case", '{"performance_security_required": true}')
    await contract(HELD, "G-3", "guarantees_case", '{"performance_security_required": false}')
    await contract(LEGACY, "G-4", "guarantees_case", "{}")
    await contract(FOREIGN_CONTRACT, "G-5", "foreign", "{}")
    await add(
        "oe_contracts_security",
        ID.format(801),
        1,
        contract_id=LEGACY,
        security_type="performance_bond",
        provider_name="bank",
        amount=money("10"),
        currency="EUR",
        status="active",
        metadata="{}",
    )

    async def bond(n: int, project: str, kind: str, status: str, value: str, days: int | None, **more: Any) -> None:
        row = {
            "project_id": world.projects[project],
            "reference": f"GR-{n:03d}",
            "guarantee_type": kind,
            "direction": "given",
            "status": status,
            "issuer_bank": "Alpha Bank",
            "beneficiary": "client",
            "applicant": "we",
            "amount": money(value),
            "original_amount": money(value),
            "currency": "EUR",
            "expiry_date": None if days is None else TODAY + timedelta(days=days),
            "auto_extend": False,
            "advance_recovered": money("0"),
            "replaces_cash_retention": False,
            "metadata": "{}",
        }
        await add("oe_guarantees_guarantee", ID.format(n), n, **{**row, **more})

    await bond(
        1,
        "shared",
        "performance_bond",
        "issued",
        "12500.5",
        45,
        bank_reference="AB/77 Δ",
        percent_of_contract=money("10"),
        contract_value=money("125005"),
        issue_date=date(2026, 3, 1),
        claim_period_days=28,
        defects_period_months=12,
        commission_rate_pct=money("1.25"),
        form_code="F-1",
        facility_id=LINE,
        notes="first\nbond",
        metadata='{"source": "bank", "n": [1, 2]}',
    )
    await bond(
        2,
        "shared",
        "advance_payment",
        "extended",
        "4000",
        25,
        advance_amount=money("4000"),
        advance_recovered=money("1500.25"),
        advance_recovery_pct=money("25"),
        facility_id=LINE,
    )
    await bond(
        3,
        "shared",
        "advance_payment",
        "reduced",
        "100",
        5,
        currency="USD",
        facility_id=SPENT,
        advance_amount=money("100"),
        advance_recovered=money("250"),
    )
    await bond(4, "shared", "advance_payment", "draft", "0", 200, advance_amount=money("0"), issuer_bank="")
    await bond(5, "shared", "warranty_bond", "expired", "70", -3, extension_months=6, auto_extend=True)
    await bond(
        6,
        "shared",
        "retention_bond",
        "issued",
        "900",
        None,
        direction="received",
        subcontractor_id=SUBCONTRACTOR,
        replaces_cash_retention=True,
    )
    await bond(7, "foreign", "payment_bond", "issued", "555", 10, subcontractor_id=SUBCONTRACTOR)
    await bond(8, "own", "bid_bond", "issued", "33.3333", 0, tender_id=UNKNOWN, bid_id=UNKNOWN)
    await bond(9, "guarantees_case", "performance_bond", "issued", "10", 90, contract_id=HELD)
    await add(
        "oe_guarantees_document",
        ID.format(900),
        1,
        guarantee_id=ID.format(1),
        document_id=UNKNOWN,
        kind="original",
        title="bond.pdf",
    )
    # One draft of each project with a document and a contract security, for the removals.
    for i, project in enumerate(("shared", "own", "company", "foreign", "archived")):
        draft, linked, security = (ID.format(1000 + 10 * i + n) for n in range(3))
        await add(
            "oe_contracts_security",
            security,
            2,
            contract_id=FOREIGN_CONTRACT,
            security_type="bid_bond",
            provider_name="bank",
            amount=money("1"),
            currency="EUR",
            status="required",
            metadata="{}",
        )
        await bond(1000 + 10 * i, project, "bid_bond", "draft", "1", None, contract_security_id=security)
        await add(
            "oe_guarantees_document",
            linked,
            2,
            guarantee_id=draft,
            document_id=linked,
            kind="original",
            title="draft.pdf",
        )
        PLACES[f"guarantee_id_{project}"], PLACES[f"document_id_{project}"] = draft, linked


def of(project: str, tail: str) -> str:
    return f"{API}projects/{{{project}}}/{tail}"


def gate(contract: str) -> str:
    return f"{API}contracts/{contract}/payment-gate"


SUB = f"{API}subcontractors/{SUBCONTRACTOR}/guarantees"

DEFAULTS = API + "defaults"


def of_country(code: str | None) -> object:
    return lambda body: body["country"] == code and "performance_bond" in body["types"]


CASES = [
    Case("defaults", DEFAULTS, check=of_country(None)),
    Case("defaults of Germany", DEFAULTS + "?country=DE", check=of_country("DE")),
    Case("defaults, small letters", DEFAULTS + "?country=%20us%20", check=of_country("US")),
    Case("defaults of a country no pack knows", DEFAULTS + "?country=zz", check=of_country("ZZ")),
    Case("defaults, a country that is none", DEFAULTS + "?country=%C3%9F%22x", check=of_country('SS"X')),
    Case("defaults, blank country", DEFAULTS + "?country=%20", check=of_country(None)),
    Case("defaults, German", DEFAULTS + "?country=GB", who="viewer", headers={"Accept-Language": "de"}),
    Case("defaults, a role without the permission", DEFAULTS, who="nobody", expect=403),
    Case("register", of("shared", "guarantees")),
    Case("register page", of("shared", "guarantees?offset=1&limit=2")),
    Case("register by type", of("shared", "guarantees?guarantee_type=advance_payment&status=reduced")),
    Case("register received", of("shared", "guarantees?direction=received")),
    Case("register of a contract", of("guarantees_case", f"guarantees?contract_id={HELD}")),
    Case("register on a day", of("shared", "guarantees?as_of=2030-01-01")),
    Case("register viewer", of("guarantees_case", "guarantees"), who="viewer"),
    Case("register stranger", of("shared", "guarantees"), who="stranger", expect=404),
    Case("register field worker", of("shared", "guarantees"), who="field_worker", expect=403),
    Case("register bad status", of("shared", "guarantees?status=lost"), expect=422, by="python"),
    Case("exposure of a project", of("shared", "exposure")),
    Case("exposure on a day", of("shared", "exposure?as_of=2030-01-01")),
    Case("exposure of nothing", of("mine", "exposure"), who="admin"),
    Case("exposure stranger", of("shared", "exposure"), who="stranger", expect=404),
    Case("summary", of("shared", "summary")),
    Case("summary of mine", of("guarantees_case", "summary")),
    Case("summary stranger", of("shared", "summary"), who="stranger", expect=404),
    Case("company exposure", API + "exposure"),
    Case("company exposure admin", API + "exposure", who="admin"),
    Case("company exposure stranger", API + "exposure", who="stranger"),
    Case("company exposure field worker", API + "exposure", who="field_worker", expect=403),
    Case("portfolio", API + "portfolio"),
    Case("portfolio admin page", API + "portfolio?offset=1&limit=2", who="admin"),
    Case("portfolio stranger", API + "portfolio", who="stranger"),
    Case("subcontractor", SUB),
    Case("subcontractor admin", SUB, who="admin"),
    Case("subcontractor none", f"{API}subcontractors/{UNKNOWN}/guarantees"),
    Case("facilities", API + "facilities"),
    Case("facilities page", API + "facilities?offset=1&limit=1", who="viewer"),
    Case("gate without a bond asked", gate(BARE_GATE)),
    Case("gate missing bond", gate(NEEDS)),
    Case("gate with a bond", gate(HELD)),
    Case("gate with an earlier security", gate(LEGACY)),
    Case("gate stranger", gate(HELD), who="stranger", expect=404),
    Case("gate unknown contract", gate(UNKNOWN), expect=404),
]
EMPTY = [Case("no credit lines", API + "facilities", check=lambda body: body["total"] == 0)]
LARGE = [API + "projects/{guarantees_case}/guarantees"]

# Removals. The other writes stay in Python.

BONDS = of("shared", "guarantees/")
DRAFT, ISSUED = BONDS + "{guarantee_id_shared}", BONDS + ID.format(1)
PAPER = DRAFT + "/documents/"
FACILITY = API + "facilities/"
GERMAN = {"Accept-Language": "de"}
BOND = {
    "DELETE oe_guarantees_guarantee": 1,
    "DELETE oe_guarantees_document": 1,
    "DELETE oe_contracts_security": 1,
}


def delete(name: str, path: str, expect: int = 204, **how: Any) -> Case:
    leaves = {} if expect != 204 else None
    return Case(f"{name} is removed", path, method="DELETE", expect=expect, **{"leaves": leaves, **how})


CASES += [
    delete(
        "a credit line in use",
        FACILITY + LINE,
        leaves={"DELETE oe_guarantees_facility": 1, "UPDATE oe_guarantees_guarantee": 2},
    ),
    delete(
        "an unused credit line, twice,", FACILITY + EMPTY_LINE, again=404, leaves={"DELETE oe_guarantees_facility": 1}
    ),
    delete("a credit line, at once,", FACILITY + EMPTY_LINE, together=3, statuses=(204, 404)),
    delete("an unknown credit line", FACILITY + UNKNOWN, 404),
    delete("an unknown credit line, German,", FACILITY + UNKNOWN, 404, headers=GERMAN),
    delete("a credit line, by a viewer,", FACILITY + LINE, 403, who="viewer"),
    delete("a draft with its papers, twice,", DRAFT, again=404, leaves=BOND),
    delete("a draft, at once,", DRAFT, together=3, statuses=(204, 404)),
    delete("a draft without papers", BONDS + ID.format(4), leaves={"DELETE oe_guarantees_guarantee": 1}),
    delete("an issued guarantee", ISSUED, 409),
    delete("an issued guarantee, German,", ISSUED, 409, headers=GERMAN),
    delete("an unknown guarantee", BONDS + UNKNOWN, 404),
    delete("an unknown guarantee, German,", BONDS + UNKNOWN, 404, headers=GERMAN),
    delete("a guarantee of another project", of("own", "guarantees/{guarantee_id_shared}"), 404, who="lead"),
    delete("a guarantee, by a viewer,", DRAFT, 403, who="viewer"),
    delete("a guarantee, by a stranger,", DRAFT, 404, who="stranger"),
    delete(
        "a linked document",
        PAPER + "{document_id_shared}",
        again=404,
        leaves={"DELETE oe_guarantees_document": 1, "INSERT oe_guarantees_event": 1},
    ),
    delete("a document, at once,", PAPER + "{document_id_shared}", together=3, statuses=(204, 404)),
    delete("a document that is not linked", ISSUED + "/documents/{document_id_shared}", 404),
    delete("a document that is not linked, German,", PAPER + LINE, 404, headers=GERMAN),
    delete("a document of an unknown guarantee", BONDS + UNKNOWN + "/documents/" + UNKNOWN, 404),
    delete("a document, by a viewer,", PAPER + "{document_id_shared}", 403, who="viewer"),
]
