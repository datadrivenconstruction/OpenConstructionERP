"""Guarantees: the register, summary and exposure, the portfolio, credit lines and the payment gate."""

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from kit import Case, World, changed_rules

TABLES = [
    "oe_guarantees_event",
    "oe_guarantees_document",
    "oe_guarantees_guarantee",
    "oe_guarantees_facility",
    "oe_contracts_security",
    "oe_contracts_progress_claim",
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
#: A document of each project that is not linked yet. Only there while these cases run.
LOOSE_PAPERS: dict[str, str] = {}


async def arrive(world: World) -> None:
    """Other modules have records under the same names, so these are named while these cases run."""
    BEFORE.update({name: world.objects.get(name) for name in PLACES})
    await put_off(world, -36500)
    world.objects.update(PLACES)
    for project, ident in LOOSE_PAPERS.items():
        await world.fill("oe_documents_document", id=ident, project_id=world.projects[project], name="Bürgschaft.pdf")


async def leave(world: World) -> None:
    await put_off(world)
    await world.db.execute("DELETE FROM oe_documents_document WHERE id = ANY($1)", list(LOOSE_PAPERS.values()))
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


async def put_off(world: World, days: int = 36500) -> None:
    """Python tells once of every guarantee that ends soon, at a moment of its own, so none does but in these cases."""
    sql = "UPDATE oe_guarantees_guarantee SET expiry_date = expiry_date + $1::int WHERE id::text LIKE $2"
    await world.db.execute(sql, days, ID[:24] + "%")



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

    await contract(BARE_GATE, "GUA-1", "guarantees_case", "{}")
    await contract(NEEDS, "GUA-2", "guarantees_case", '{"performance_security_required": true}')
    await contract(HELD, "GUA-3", "guarantees_case", '{"performance_security_required": false}')
    await contract(LEGACY, "GUA-4", "guarantees_case", "{}")
    await contract(FOREIGN_CONTRACT, "GUA-5", "foreign", "{}")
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
        # And one that is in force, for what a draft cannot do.
        live = 1100 + 10 * i
        await bond(live, project, "advance_payment", "issued", "1000", 300, advance_amount=money("1000"))
        PLACES[f"live_id_{project}"] = ID.format(live)
        PLACES[f"paper_id_{project}"] = LOOSE_PAPERS[project] = ID.format(1200 + 10 * i)
    await put_off(world)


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
LIFE = API + "projects/{project_id}/guarantees/{guarantee_id}/"
RECORDS = {
    f"POST {LIFE}{tail}": f"{API}projects/{{project_id}}/guarantees/{{live_id}}/{tail}"
    for tail in ("transition", "advance-recovery")
}
BODY = {f"POST {LIFE}documents": {"document_id": "{paper_id}"}}
BODY |= {f"POST {LIFE}transition": {"status": "released"}, f"POST {LIFE}advance-recovery": {"recovered_amount": "1"}}
EMPTY = [Case("no credit lines", API + "facilities", check=lambda body: body["total"] == 0)]
LARGE = [API + "projects/{guarantees_case}/guarantees"]

# Removals.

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
    delete(
        "a document, at once,",
        PAPER + "{document_id_shared}",
        together=3,
        statuses=(204, 404),
        python_repeats=True,
        leaves={"DELETE oe_guarantees_document": 1, "INSERT oe_guarantees_event": 1},
    ),
    delete("a document that is not linked", ISSUED + "/documents/{document_id_shared}", 404),
    delete("a document that is not linked, German,", PAPER + LINE, 404, headers=GERMAN),
    delete("a document of an unknown guarantee", BONDS + UNKNOWN + "/documents/" + UNKNOWN, 404),
    delete("a document, by a viewer,", PAPER + "{document_id_shared}", 403, who="viewer"),
]

PAPERS = ISSUED + "/documents"
LOOSE = {"document_id": "{paper_id_shared}"}
KEPT = {"INSERT oe_guarantees_document": 1, "INSERT oe_guarantees_event": 1}


def link(name: str, sent: dict[str, Any], expect: int = 201, path: str = PAPERS, **how: Any) -> Case:
    how = {"leaves": KEPT if expect == 201 else {}, **how}
    return Case(f"a document is linked, {name}", path, method="POST", body=sent, expect=expect, **how)


CASES += [
    link("under its own name", LOOSE, check=lambda body: body["title"] == "Bürgschaft.pdf"),
    link(
        "with a kind and a title",
        {**LOOSE, "kind": "release", "title": " Rückgabe "},
        check=lambda body: (body["kind"], body["title"]) == ("release", " Rückgabe "),
    ),
    link("twice", LOOSE, again=409),
    link("of another project", {"document_id": "{paper_id_own}"}, 404),
    link("that is none", {"document_id": UNKNOWN}, 404),
    link("to no guarantee", LOOSE, 404, BONDS + UNKNOWN + "/documents"),
    link("of no known kind", {**LOOSE, "kind": "draft"}, 422, by="python"),
    link("without an id", {}, 422, by="python"),
    link("with a long title", {**LOOSE, "title": "x" * 256}, 422, by="python"),
    link("by a viewer", LOOSE, 403, who="viewer"),
    link("by a stranger", LOOSE, 404, who="stranger"),
]

# The register and its life.

REGISTER = of("shared", "guarantees")
FIRST, ADVANCE, HELD_BOND = BONDS + ID.format(1), BONDS + ID.format(2), BONDS + ID.format(6)


def made(name: str, body: dict[str, Any], expect: int = 201, **how: Any) -> Case:
    path = how.pop("path", REGISTER)
    return Case(f"a new {name}", path, method="POST", body=body, expect=expect, **how)


def patched(name: str, body: dict[str, Any], expect: int = 200, path: str = FIRST, **how: Any) -> Case:
    return Case(f"changed {name}", path, method="PATCH", body=body, expect=expect, **how)


def acted(name: str, path: str, tail: str, body: dict[str, Any], expect: int = 200, **how: Any) -> Case:
    return Case(name, f"{path}/{tail}", method="POST", body=body, expect=expect, **how)


NEW = {"guarantee_type": "performance_bond", "amount": "1234.567"}
BACKED = {
    "guarantee_type": "performance_bond",
    "status": "issued",
    "contract_id": HELD,
    "percent_of_contract": "10",
    "expiry_date": "2027-06-30",
    "advance_recovery_pct": 5.5,
    "metadata": {"a": [1, "Δ"]},
}
MINE_REGISTER = of("guarantees_case", "guarantees")
CASES += [
    made("bond", NEW),
    made("bond in yen", NEW | {"currency": "jpy"}),
    made("bond of a contract", BACKED, path=MINE_REGISTER),
    made("bond with a reference", NEW | {"reference": " Ü-1 ", "amount": 7}),
    made("bond with a taken reference", NEW | {"reference": "GR-001"}, 409),
    made("bond on a credit line", NEW | {"facility_id": LINE, "currency": "EUR"}),
    made("bond on a line in another currency", NEW | {"facility_id": SPENT, "currency": "EUR"}, 422),
    made("bond on an unknown line", NEW | {"facility_id": UNKNOWN}, 404),
    made("bond of a contract of another project", NEW | {"contract_id": FOREIGN_CONTRACT}, 404),
    made("bond that expires before it is issued", NEW | {"issue_date": "2026-02-02", "expiry_date": "2026-01-01"}, 422),
    made("bond given by a subcontractor", NEW | {"subcontractor_id": SUBCONTRACTOR}, 422),
    made("bond of no type", {"amount": "1"}, 422, by="python"),
    made("bond with a negative amount", NEW | {"amount": "-1"}, 422, by="python"),
    made("bond, by a viewer", NEW, 403, who="viewer"),
    made("bond, by a stranger", NEW, 404, who="stranger"),
    made("bond, sent twice", NEW, again=201),
    patched("amount and bank", {"amount": "13000.009", "issuer_bank": " Beta Bank "}),
    patched("nothing", {"issuer_bank": "Alpha Bank"}, leaves={}),
    patched("notes only", {"metadata": {"k": 1}}),
    patched("dates and terms", {"expiry_date": "2027-01-31", "claim_period_days": None, "auto_extend": True}),
    patched("currency to yen", {"currency": "JPY", "facility_id": None}),
    patched("currency against the line", {"currency": "USD"}, 422),
    patched("contract", {"contract_id": HELD}, path=of("guarantees_case", "guarantees/") + ID.format(9)),
    patched("contract of another project", {"contract_id": FOREIGN_CONTRACT}, 404),
    patched("to a taken reference", {"reference": "GR-002"}, 409),
    patched("bank to nothing", {"issuer_bank": None}, 422),
    patched("direction of a held one", {"subcontractor_id": UNKNOWN}, 422),
    patched("an expired one", {"notes": "n"}, 409, path=BONDS + ID.format(5)),
    patched("an unknown one", {"notes": "n"}, 404, path=BONDS + UNKNOWN),
    patched("one of another project", {"notes": "n"}, 404, path=of("own", "guarantees/" + ID.format(1)), who="lead"),
    patched("by a viewer", {"notes": "n"}, 403, who="viewer"),
    patched("by a stranger", {"notes": "n"}, 404, who="stranger"),
    patched("four at once", {"issuer_bank": "Together"}, together=4, python_repeats=True),
    acted("extended", FIRST, "transition", {"status": "extended", "new_expiry_date": "2028-01-01", "note": "n"}),
    acted(
        "extended to an earlier day", FIRST, "transition", {"status": "extended", "new_expiry_date": "2020-01-01"}, 422
    ),
    acted("reduced", FIRST, "transition", {"status": "reduced", "new_amount": "100.005"}),
    acted("reduced to more", FIRST, "transition", {"status": "reduced", "new_amount": "99999"}, 422),
    acted("released", FIRST, "transition", {"status": "released"}),
    acted("issued from a draft", DRAFT, "transition", {"status": "issued"}),
    acted("back to draft", FIRST, "transition", {"status": "draft"}, 409),
    acted("released twice", FIRST, "transition", {"status": "released"}, again=409),
    acted(
        "released four at once",
        FIRST,
        "transition",
        {"status": "released"},
        together=4,
        statuses=(200, 409),
        python_repeats=True,
    ),
    acted("released by a viewer", FIRST, "transition", {"status": "released"}, 403, who="viewer"),
    acted("released by a stranger", FIRST, "transition", {"status": "released"}, 404, who="stranger"),
    acted("released, unknown", BONDS + UNKNOWN, "transition", {"status": "released"}, 404),
    acted("recovered", ADVANCE, "advance-recovery", {"recovered_amount": "99.995", "source_id": "c-1"}),
    acted("recovered in full", ADVANCE, "advance-recovery", {"recovered_amount": "100000"}),
    acted("recovered on a bond", FIRST, "advance-recovery", {"recovered_amount": "1"}, 422),
    acted("recovered nothing", ADVANCE, "advance-recovery", {"recovered_amount": "0"}, 422, by="python"),
    acted("recovered what rounds away", ADVANCE, "advance-recovery", {"recovered_amount": "0.001"}, leaves={}),
    acted("recovered by a viewer", ADVANCE, "advance-recovery", {"recovered_amount": "1"}, 403, who="viewer"),
    acted("recovered twice", ADVANCE, "advance-recovery", {"recovered_amount": "1"}, again=200),
]


async def short(world: World) -> None:
    """Securities that no longer cover what they are meant to, and a claim on a contract without a bond."""
    bond = "UPDATE oe_guarantees_guarantee SET "
    await world.db.execute(bond + "percent_of_contract = 20 WHERE id = $1", ID.format(1))
    await world.db.execute(bond + "amount = 1234.5 WHERE id = $1", ID.format(2))
    await world.db.execute(
        "UPDATE oe_contracts_contract SET end_date = $2, terms = $3::json WHERE id = $1",
        HELD,
        (TODAY + timedelta(days=30)).isoformat(),
        '{"dlp_months": 12}',
    )
    await world.fill("oe_contracts_progress_claim", contract_id=NEEDS, status="submitted")


FINDINGS = of("shared", "validation")
CASES += [
    Case("no findings", FINDINGS),
    Case("findings", FINDINGS, before=short, check=lambda body: len(body["findings"]) == 2),
    Case(
        "findings of a project with contracts",
        of("guarantees_case", "validation"),
        check=lambda body: len(body["findings"]) == 2,
    ),
    Case("findings, viewer", of("guarantees_case", "validation"), who="viewer"),
    Case("findings, stranger", FINDINGS, who="stranger", expect=404),
    Case("findings, a role without the permission", FINDINGS, who="field_worker", expect=403),
]

CASES += changed_rules("guarantees", FINDINGS)


async def history(world: World) -> None:
    """Two events on every guarantee, so the history is shown in the order it happened."""
    await world.db.execute(
        "INSERT INTO oe_guarantees_event (id, created_at, updated_at, guarantee_id, action, from_status, "
        "to_status, amount_before, amount_after, changes, source, note) "
        "SELECT gen_random_uuid()::text, t.at, t.at, g.id, t.action, NULL, g.status, NULL, g.amount, "
        '\'{"z": 1, "aa": {"from": null}}\'::json, t.source, \'n\' FROM oe_guarantees_guarantee g, '
        "(VALUES (timestamptz '2026-01-02 03:04:05+00', 'created', NULL), "
        "(timestamptz '2026-02-02 03:04:05.000007+00', 'amended', 'manual')) t(at, action, source)"
    )


ONE = of("shared", "guarantees/{guarantee_id_shared}")
CASES += [
    Case("one guarantee", ONE, before=history, check=lambda body: len(body["events"]) >= 2),
    Case("one guarantee with its findings", ONE, before=short),
    Case("one guarantee, unknown", of("shared", f"guarantees/{UNKNOWN}"), expect=404, by="python"),
    Case("one guarantee, stranger", ONE, who="stranger", expect=404),
    Case("one guarantee, a role without the permission", ONE, who="field_worker", expect=403),
]

DAILY = API + "alerts/run"


async def extends(world: World) -> None:
    """Three that end soon: one renews itself, one has been told of, one stands behind a contract."""
    for n, values in (
        (1, "auto_extend = true, extension_months = 1, last_alert_band = 60"),
        (2, "last_alert_band = 30"),
        (9, f"expiry_date = DATE '{TODAY + timedelta(days=3)}', auto_extend = true"),
    ):
        await world.db.execute(f"UPDATE oe_guarantees_guarantee SET {values} WHERE id = $1", ID.format(n))  # noqa: S608


def daily(name: str, days: int | None = None, expect: int = 200, **how: Any) -> Case:
    day = "" if days is None else f"?as_of={TODAY + timedelta(days=days)}"
    return Case(f"daily job {name}", DAILY + day, method="POST", expect=expect, **how)


def counted(alerts: int, extended: int, expired: int) -> Any:
    return lambda body: body == {"alerts": alerts, "extended": extended, "expired": expired}


CASES += [
    daily("today", check=lambda body: body["alerts"] >= 4 and body["expired"] == 0),
    daily("today, of which one is told already", before=extends, check=lambda body: body["alerts"] >= 4),
    daily("in fifty days", 50, check=lambda body: body["expired"] >= 4),
    daily("in a hundred days, one renews itself", 100, before=extends, check=lambda body: body["extended"] == 1),
    daily("long ago", -4000, leaves={}, check=counted(0, 0, 0)),
    daily("on no day", expect=403, who="viewer", leaves={}),
    daily("without sign-in", expect=401, who=None, leaves={}),
    Case("daily job on a day that is none", DAILY + "?as_of=x", method="POST", expect=422, by="python", leaves={}),
]
