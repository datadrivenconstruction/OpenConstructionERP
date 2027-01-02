"""Economics: the business case, the financing plan and the registers of securities, insurance, tax and processes."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from kit import Case, World

PLAN = "oe_economics_plan"
LINE = "oe_economics_flow_line"
FRAME = "oe_economics_frame_line"
SOURCE = "oe_economics_funding_source"
TRANCHE = "oe_economics_tranche"
SECURITY = "oe_economics_security"
INSURANCE = "oe_economics_insurance"
TAX = "oe_economics_tax"
PROCESS = "oe_economics_process"
TABLES = [TRANCHE, SOURCE, LINE, FRAME, SECURITY, INSURANCE, TAX, PROCESS, PLAN]

ROOT = "/api/v1/economics/projects/{project_id}"
SHARED = "/api/v1/economics/projects/{shared}"
MINE = "/api/v1/economics/projects/{mine}"
START = datetime(2026, 3, 4, 5, 6, 7, 890, tzinfo=UTC)
#: Applications of the funding module, which are there only while these cases run.
GRANT = "ec000000-0000-4000-8000-000000000001"
ASKED = "ec000000-0000-4000-8000-000000000002"
ELSEWHERE = "ec000000-0000-4000-8000-000000000003"
PROGRAMME = "ec000000-0000-4000-8000-00000000000f"
GONE = "ec000000-0000-4000-8000-0000000000ff"
UNKNOWN = "00000000-0000-4000-8000-000000000000"
GERMAN = {"Accept-Language": "de"}


async def seed(world: World) -> None:
    count = 0

    async def add(table: str, project: str, **values: Any) -> str:
        nonlocal count
        count += 1
        made = START + timedelta(minutes=count)
        return await world.add(table, project_id=world.projects[project], created_at=made, updated_at=made, **values)

    async def line(project: str, kind: str, mode: str, amount: str, years: tuple[int, int], **values: Any) -> str:
        row = {"label": "", "source": "manual", "escalation_pct": Decimal("0"), "sort_order": 10, "notes": ""}
        first, last = years
        return await add(
            LINE,
            project,
            **row
            | {"kind": kind, "mode": mode, "amount": Decimal(amount), "year_from": first, "year_to": last}
            | values,
        )

    async def source(project: str, kind: str, amount: str, **values: Any) -> str:
        row = {"kind": kind, "name": "", "amount": Decimal(amount), "sort_order": 10, "notes": ""}
        return await add(SOURCE, project, **row | values)

    async def tranche(project: str, of: str, due_on: str, amount: str, **values: Any) -> str:
        row = {"source_id": of, "due_on": due_on, "amount": Decimal(amount), "status": "planned", "condition": ""}
        return await add(TRANCHE, project, **row | values)

    async def security(project: str, **values: Any) -> str:
        row = {
            "kind": "performance",
            "description": "",
            "amount": Decimal("50000"),
            "issuer": "Bank",
            "beneficiary": "Owner",
            "reference": "",
            "status": "in_place",
            "sort_order": 10,
            "notes": "",
        }
        return await add(SECURITY, project, **row | values)

    async def insurance(project: str, **values: Any) -> str:
        row = {
            "kind": "liability",
            "insurer": "Insurer",
            "policy_number": "",
            "sum_insured": Decimal("5000000"),
            "deductible": Decimal("2500.5"),
            "status": "in_place",
            "sort_order": 10,
            "notes": "",
        }
        return await add(INSURANCE, project, **row | values)

    for project in ("shared", "own", "company", "foreign", "archived", "mine"):
        rich = project in ("shared", "mine")
        await add(
            PLAN,
            project,
            status="draft",
            currency="EUR" if rich else "",
            classification_standard="din276",
            discount_rate_pct=Decimal("5.5") if rich else None,
            horizon_years=20 if rich else 3,
            markup_allowance=Decimal("1000.5") if rich else Decimal("0"),
            version=1,
        )
        # By these names the general cases ask for a record of each project.
        record = world.objects
        record[f"line_id_{project}"] = await line(
            project, "investment", "total", "1000000", (0, 2), label="Neubau ä", notes="Stufe 1"
        )
        record[f"source_id_{project}"] = await source(project, "bank_loan", "600000", interest_rate_pct=Decimal("3.25"))
        record[f"tranche_id_{project}"] = await tranche(
            project, record[f"source_id_{project}"], "2026-09-01", "200000.25", condition="Rohbau fertig"
        )
        record[f"security_id_{project}"] = await security(project, valid_from="2026-01-01", valid_until="2099-12-31")
        record[f"insurance_id_{project}"] = await insurance(project, policy_number="P-1", period_to="2099-12-31")
        record[f"area_{project}"] = "receivables"
    record["area_unknown"] = "receivables"

    for project in ("shared", "mine"):
        await line(project, "revenue", "per_year", "150000", (2, 20), escalation_pct=Decimal("2.5"), sort_order=20)
        record[f"cost_{project}"] = await line(
            project, "operating_cost", "per_year", "31234.5678", (2, 20), escalation_pct=Decimal("3.125"), sort_order=20
        )
        await line(project, "residual", "total", "400000", (20, 20), sort_order=30)
        await line(project, "investment", "total", "7", (1, 1), source="cost_frame", sort_order=40)
        await line(project, "revenue", "total", "99", (9, 3), label="ends before it starts", sort_order=50)
        for at, (code, amount) in enumerate((("300", "250000.1234"), ("400", "99999.5"))):
            await add(FRAME, project, code=code, title="", amount=Decimal(amount), basis="", sort_order=at)
        drawn = await source(project, "equity", "300000.3333", name="Eigenkapital", sort_order=20)
        record[f"drawn_source_{project}"] = drawn
        record[f"drawn_{project}"] = await tranche(
            project, drawn, "2026-02-01", "100000", status="drawn", drawn_on="2026-02-03"
        )
        await tranche(project, drawn, "2026-03-01", "50000", status="cancelled")
        record[f"expired_{project}"] = await security(project, description="Anzahlung", status="expired", sort_order=20)
        await security(project, kind="bid", status="in_place", valid_until="2020-01-01", sort_order=30)
        await security(project, kind="warranty", status="requested", valid_from="2098-01-01", sort_order=40)
        await insurance(project, insurer="Old insurer", period_to="2020-01-01", sort_order=20)
        await insurance(project, insurer="", status="expired", sort_order=30)
        await add(
            PROCESS,
            project,
            area="payables",
            description="Prüfung",
            owner="Kaufmann",
            status="set_up",
            set_up_on="2026-01-15",
            notes="",
        )
    await add(
        TAX,
        "mine",
        vat_treatment="reverse_charge",
        input_tax_deduction=True,
        notes="§ 13b",
        confirmed_by=world.people["ben"],
        confirmed_at=START,
    )
    await source("mine", "grant", "100000", funding_application_id=GRANT, sort_order=30)
    await source("mine", "subsidy", "5", funding_application_id=ASKED, sort_order=40)
    await source("mine", "subsidy", "0", funding_application_id=ELSEWHERE, sort_order=50)
    await source("mine", "other", "0.0001", funding_application_id=GONE, sort_order=60)


async def arrive(world: World) -> None:
    await world.fill("oe_funding_programme", id=PROGRAMME, code="ECO-1", country="ZZ", name="Programme")
    for ident, project, status in (
        (GRANT, "mine", "approved"),
        (ASKED, "mine", "submitted"),
        (ELSEWHERE, "own", "draft"),
    ):
        await world.fill(
            "oe_funding_application",
            id=ident,
            project_id=world.projects[project],
            programme_id=PROGRAMME,
            code=f"E-{status}",
            title="Förderung",
            status=status,
            requested_amount=Decimal("120000"),
            approved_amount=Decimal("99999.99"),
        )


async def leave(world: World) -> None:
    await world.db.execute("DELETE FROM oe_funding_application WHERE programme_id = $1", PROGRAMME)
    await world.db.execute("DELETE FROM oe_funding_programme WHERE id = $1", PROGRAMME)


def planned(status: str) -> Any:
    """The state the plan of "mine" is in when the case is asked. No general case asks for that project."""

    async def before(world: World) -> None:
        await world.db.execute(f"UPDATE {PLAN} SET status = $1 WHERE project_id = $2", status, world.projects["mine"])

    return before


APPROVED = {"before": planned("approved")}
REOPENED = {"before": planned("reopened")}

#: Two kinds of record share the name `row_id`.
RECORDS = {
    f"{method} {ROOT}/registers/{kind}/{{row_id}}": f"{ROOT}/registers/{kind}/{{{name}}}"
    for kind, name in (("securities", "security_id"), ("insurances", "insurance_id"))
    for method in ("PATCH", "DELETE")
}
BODY = {
    f"POST {ROOT}/business-case/lines": {"kind": "revenue", "amount": "1200.50", "year_from": 1},
    f"PATCH {ROOT}/business-case/lines/{{line_id}}": {"amount": "900000", "label": "Umbau"},
    f"POST {ROOT}/financing/sources": {"kind": "equity", "amount": "5000"},
    f"PATCH {ROOT}/financing/sources/{{source_id}}": {"name": "Hausbank"},
    f"POST {ROOT}/financing/sources/{{source_id}}/tranches": {"due_on": "2026-12-01", "amount": "10"},
    f"PATCH {ROOT}/financing/tranches/{{tranche_id}}": {"amount": "20"},
    f"POST {ROOT}/registers/securities": {"kind": "warranty", "amount": "100"},
    f"PATCH {ROOT}/registers/securities/{{row_id}}": {"issuer": "Other bank"},
    f"POST {ROOT}/registers/insurances": {"kind": "other"},
    f"PATCH {ROOT}/registers/insurances/{{row_id}}": {"insurer": "Other insurer"},
    f"PUT {ROOT}/registers/tax": {"vat_treatment": "mixed"},
    f"PUT {ROOT}/registers/process/{{area}}": {"status": "open", "owner": "Ann"},
}


#: The row is made with its defaults and then changed.
IN_STEPS = {f"PUT {ROOT}/registers/tax"}


def write(method: str, name: str, path: str, expect: int, body: object = None, **how: Any) -> Case:
    how.setdefault("leaves", {})
    if expect < 300:
        # Each change that is accepted is noted, also one that changes nothing.
        how["leaves"] = how["leaves"] | {"INSERT oe_activity_log": 1 + (how.get("again", 404) < 300)}
    return Case(f"{method} {name}", path, method=method, expect=expect, body=body, **how)


def python(method: str, name: str, path: str, body: object, expect: int = 422) -> Case:
    """What the schema refuses, in the words of Python."""
    return write(method, name, path, expect, body, by="python")


def one(what: str, path: str, table: str, good: str, body: dict[str, object] | None, **how: Any) -> list[Case]:
    """What the change (with a body) or the removal of every record is asked."""
    method = "DELETE" if body is None else "PATCH"
    kind = "DELETE" if body is None else "UPDATE"
    of = f"{SHARED}/{path}"
    left = how.pop("leaves", {f"{kind} {table}": 1})
    own = good.replace("_shared", "_own")
    return [
        write(method, what, f"{of}/{{{good}}}", 200, body, leaves=left, **how),
        write(
            method,
            f"{what}, twice",
            f"{of}/{{{good}}}",
            200,
            body,
            leaves=left,
            again=404 if body is None else 200,
        ),
        write(method, f"{what}, unknown", f"{of}/{UNKNOWN}", 404, body),
        write(method, f"{what}, unknown, German", f"{of}/{UNKNOWN}", 404, body, headers=GERMAN),
        write(method, f"{what} of another project", f"{of}/{{{own}}}", 404, body),
        write(
            method, f"{what}, a foreign project", f"/api/v1/economics/projects/{{foreign}}/{path}/{UNKNOWN}", 404, body
        ),
        write(method, f"{what}, a viewer", f"{of}/{{{good}}}", 403, body, who="viewer"),
        write(method, f"{what}, no sign-in", f"{of}/{{{good}}}", 401, body, who=None),
    ]


def figure(name: str, value: object) -> Any:
    return lambda body: body["key_figures"][name] == value


LINES = f"{SHARED}/business-case/lines"
ONE_LINE = f"{LINES}/{{line_id_shared}}"
NEW_LINE = {"leaves": {f"INSERT {LINE}": 1}}
CHANGED_LINE = {"leaves": {f"UPDATE {LINE}": 1}}
BUSINESS = [
    Case(
        "business case",
        f"{SHARED}/business-case",
        check=lambda body: len(body["lines"]) == 6 and body["lines"][4]["amount"] == "351000.1234",
    ),
    Case("business case, its figures", f"{MINE}/business-case", check=figure("payback_year", 12)),
    Case("business case, a viewer", f"{SHARED}/business-case", who="viewer"),
    Case(
        "business case without a rate",
        f"{SHARED.replace('shared', 'own')}/business-case",
        who="lead",
        check=figure("npv", None),
    ),
    Case("business case of a foreign project", f"{SHARED.replace('shared', 'foreign')}/business-case", expect=404),
    write(
        "POST",
        "line",
        LINES,
        201,
        {
            "kind": "revenue",
            "label": " Miete ",
            "mode": "total",
            "source": "manual",
            "amount": "1000.0001",
            "year_from": 3,
            "year_to": 9,
            "escalation_pct": "-2.5",
            "notes": "x",
        },
        **NEW_LINE,
    ),
    write("POST", "line, the least", LINES, 201, {"kind": "investment"}, **NEW_LINE),
    write(
        "POST",
        "line, each year to the horizon",
        LINES,
        201,
        {"kind": "operating_cost", "amount": 12, "year_from": 4},
        **NEW_LINE,
    ),
    write(
        "POST",
        "line, each year of an investment",
        LINES,
        201,
        {"kind": "investment", "mode": "per_year", "amount": "3"},
        **NEW_LINE,
    ),
    write("POST", "line, from the cost frame", LINES, 201, {"kind": "investment", "source": "cost_frame"}, **NEW_LINE),
    write(
        "POST", "line, twice", LINES, 201, {"kind": "residual", "amount": "1"}, again=201, leaves={f"INSERT {LINE}": 2}
    ),
    write(
        "POST", "line, reopened plan", f"{MINE}/business-case/lines", 201, {"kind": "revenue"}, **NEW_LINE, **REOPENED
    ),
    write("POST", "line, approved plan", f"{MINE}/business-case/lines", 409, {"kind": "revenue"}, **APPROVED),
    write(
        "POST",
        "line, approved plan, German",
        f"{MINE}/business-case/lines",
        409,
        {"kind": "revenue"},
        headers=GERMAN,
        **APPROVED,
    ),
    write("POST", "line, a viewer", LINES, 403, {"kind": "revenue"}, who="viewer"),
    python("POST", "line, income from the cost frame", LINES, {"kind": "revenue", "source": "cost_frame"}),
    python("POST", "line, five decimals", LINES, {"kind": "revenue", "amount": "1.00001"}),
    python("POST", "line, a fraction", LINES, {"kind": "revenue", "amount": 1.5}),
    python("POST", "line, below zero", LINES, {"kind": "revenue", "amount": "-1"}),
    python("POST", "line, year 101", LINES, {"kind": "revenue", "year_to": 101}),
    python("POST", "line, unknown field", LINES, {"kind": "revenue", "sort_order": 1}),
    *one(
        "line", "business-case/lines", LINE, "line_id_shared", {"amount": "900000.5", "year_to": 3, "label": " Umbau "}
    ),
    write("PATCH", "line, nothing", ONE_LINE, 200, {}),
    write("PATCH", "line, nulls", ONE_LINE, 200, {"label": None, "amount": None, "year_to": None}),
    write("PATCH", "line, the same", ONE_LINE, 200, {"amount": "1000000.00", "mode": "total", "escalation_pct": 0}),
    write(
        "PATCH",
        "line, every field",
        ONE_LINE,
        200,
        {
            "label": "a",
            "mode": "per_year",
            "source": "cost_frame",
            "amount": "1",
            "year_from": 1,
            "year_to": 2,
            "escalation_pct": "1000",
            "notes": "b",
        },
        **CHANGED_LINE,
    ),
    write("PATCH", "cost from the cost frame", f"{LINES}/{{cost_shared}}", 422, {"source": "cost_frame"}),
    write(
        "PATCH", "line, approved plan", f"{MINE}/business-case/lines/{{line_id_mine}}", 409, {"label": "x"}, **APPROVED
    ),
    write(
        "PATCH",
        "line, unknown, approved plan",
        f"{MINE}/business-case/lines/{UNKNOWN}",
        409,
        {"label": "x"},
        **APPROVED,
    ),
    python("PATCH", "line, a kind", ONE_LINE, {"kind": "revenue"}),
    python("PATCH", "line, rate too low", ONE_LINE, {"escalation_pct": "-100.5"}),
    *one("line", "business-case/lines", LINE, "line_id_shared", None),
    write("DELETE", "line, approved plan", f"{MINE}/business-case/lines/{{line_id_mine}}", 409, **APPROVED),
]

SOURCES = f"{SHARED}/financing/sources"
ONE_SOURCE = f"{SOURCES}/{{source_id_shared}}"
ONE_TRANCHE = f"{SHARED}/financing/tranches/{{tranche_id_shared}}"
DRAWN = f"{MINE}/financing/tranches/{{tranche_id_mine}}"
NEW_SOURCE = {"leaves": {f"INSERT {SOURCE}": 1}}
CHANGED_SOURCE = {"leaves": {f"UPDATE {SOURCE}": 1}}
CHANGED_TRANCHE = {"leaves": {f"UPDATE {TRANCHE}": 1}}
FINANCING = [
    Case("financing", f"{SHARED}/financing", check=lambda body: body["requirement"] == "1351000.1234" and len(body["sources"]) == 2),
    Case("financing with applications", f"{MINE}/financing", check=lambda body: [
        (source["award"] or {}).get("basis") for source in body["sources"]
    ] == [None, None, "approved", "requested", None, None]),
    Case("financing, a viewer", f"{SHARED}/financing", who="viewer"),
    Case("financing of a foreign project", f"{SHARED.replace('shared', 'foreign')}/financing", expect=404),
    write("POST", "source", SOURCES, 201, {
        "kind": "bond", "name": " Anleihe ", "amount": "12.3456", "interest_rate_pct": "-0.5", "notes": "n",
    }, **NEW_SOURCE),
    write("POST", "source, the least", SOURCES, 201, {"kind": "other"}, **NEW_SOURCE),
    write("POST", "source with an application", f"{MINE}/financing/sources", 201, {"kind": "grant", "funding_application_id": GRANT}, **NEW_SOURCE, before=planned("draft")),
    write("POST", "source, application of another project", f"{MINE}/financing/sources", 404, {"kind": "grant", "funding_application_id": ELSEWHERE}, before=planned("draft")),
    write("POST", "source, unknown application, German", SOURCES, 404, {"kind": "grant", "funding_application_id": UNKNOWN}, headers=GERMAN),
    write("POST", "source, approved plan", f"{MINE}/financing/sources", 409, {"kind": "grant"}, **APPROVED),
    write("POST", "source, a viewer", SOURCES, 403, {"kind": "grant"}, who="viewer"),
    python("POST", "source, unknown kind", SOURCES, {"kind": "gift"}),
    python("POST", "source, no kind", SOURCES, {"amount": "1"}),
    *one("source", "financing/sources", SOURCE, "source_id_shared", {"kind": "bond", "amount": "1.5", "interest_rate_pct": 4}),
    write("PATCH", "source, nothing", ONE_SOURCE, 200, {"name": None, "clear_funding_application": True}),
    write("PATCH", "source, the same", ONE_SOURCE, 200, {"interest_rate_pct": "3.25", "amount": "600000"}),
    write("PATCH", "source, with an application", f"{MINE}/financing/sources/{{source_id_mine}}", 200, {"funding_application_id": ASKED}, **CHANGED_SOURCE, before=planned("draft")),
    write("PATCH", "source, another application", f"{MINE}/financing/sources/{{source_id_mine}}", 404, {"funding_application_id": ELSEWHERE}, before=planned("draft")),
    write("PATCH", "source, cleared and set", f"{MINE}/financing/sources/{{source_id_mine}}", 200, {"clear_funding_application": True, "funding_application_id": GRANT}, **CHANGED_SOURCE, **REOPENED),
    write("PATCH", "source, approved plan", f"{MINE}/financing/sources/{{source_id_mine}}", 409, {"name": "x"}, **APPROVED),
    python("PATCH", "source, a null flag", ONE_SOURCE, {"clear_funding_application": None}),
    *one("source", "financing/sources", SOURCE, "source_id_shared", None, leaves={f"DELETE {SOURCE}": 1, f"DELETE {TRANCHE}": 1}),
    write("DELETE", "source with drawn money", f"{SOURCES}/{{drawn_source_shared}}", 409),
    write("DELETE", "source, approved plan", f"{MINE}/financing/sources/{{source_id_mine}}", 409, **APPROVED),
    write("POST", "tranche", f"{ONE_SOURCE}/tranches", 201, {"due_on": "2026-08-01", "amount": "7.0001", "condition": " a "}, leaves={f"INSERT {TRANCHE}": 1}),
    write("POST", "tranche, a day that is none", f"{ONE_SOURCE}/tranches", 201, {"due_on": "2026-02-31", "amount": 0}, leaves={f"INSERT {TRANCHE}": 1}),
    write("POST", "tranche, unknown source", f"{SOURCES}/{UNKNOWN}/tranches", 404, {"due_on": "2026-08-01", "amount": "1"}),
    write("POST", "tranche, source of another project", f"{SOURCES}/{{source_id_own}}/tranches", 404, {"due_on": "2026-08-01", "amount": "1"}),
    write("POST", "tranche, approved plan", f"{MINE}/financing/sources/{{source_id_mine}}/tranches", 409, {"due_on": "2026-08-01", "amount": "1"}, **APPROVED),
    write("POST", "tranche, a viewer", f"{ONE_SOURCE}/tranches", 403, {"due_on": "2026-08-01", "amount": "1"}, who="viewer"),
    python("POST", "tranche, another form of day", f"{ONE_SOURCE}/tranches", {"due_on": "01.08.2026", "amount": "1"}),
    python("POST", "tranche, no amount", f"{ONE_SOURCE}/tranches", {"due_on": "2026-08-01"}),
    *one("tranche", "financing/tranches", TRANCHE, "tranche_id_shared", {"due_on": "2026-10-01", "amount": "3", "condition": ""}),
    write("PATCH", "tranche, drawn today", ONE_TRANCHE, 200, {"status": "drawn"}, **CHANGED_TRANCHE),
    write("PATCH", "tranche, drawn on a day", ONE_TRANCHE, 200, {"status": "drawn", "drawn_on": "2026-09-02"}, **CHANGED_TRANCHE),
    write("PATCH", "tranche, drawn before", f"{SHARED}/financing/tranches/{{drawn_shared}}", 200, {"status": "drawn"}),
    write("PATCH", "tranche, nothing", ONE_TRANCHE, 200, {"amount": None}),
    write("PATCH", "tranche drawn, approved plan", DRAWN, 200, {"status": "drawn", "condition": "ok"}, **CHANGED_TRANCHE, **APPROVED),
    write("PATCH", "tranche moved, approved plan", DRAWN, 409, {"status": "drawn", "due_on": "2027-01-01"}, **APPROVED),
    write("PATCH", "tranche with a null amount, approved plan", DRAWN, 409, {"amount": None}, headers=GERMAN, **APPROVED),
    write("PATCH", "tranche, unknown, approved plan", f"{MINE}/financing/tranches/{UNKNOWN}", 404, {"amount": "1"}, **APPROVED),
    python("PATCH", "tranche, unknown status", ONE_TRANCHE, {"status": "paid"}),
    *one("tranche", "financing/tranches", TRANCHE, "tranche_id_shared", None),
    write("DELETE", "drawn tranche", f"{SHARED}/financing/tranches/{{drawn_shared}}", 409),
    write("DELETE", "tranche, approved plan", DRAWN, 409, **APPROVED),
]  # fmt: skip

REGISTERS = f"{SHARED}/registers"
SECURITIES = f"{REGISTERS}/securities"
INSURANCES = f"{REGISTERS}/insurances"
ONE_SECURITY = f"{SECURITIES}/{{security_id_shared}}"
ONE_INSURANCE = f"{INSURANCES}/{{insurance_id_shared}}"
NEW_SECURITY = {"leaves": {f"INSERT {SECURITY}": 1}}
NEW_INSURANCE = {"leaves": {f"INSERT {INSURANCE}": 1}}
AREA = f"{REGISTERS}/process"
REGISTER = [
    Case("registers", REGISTERS, check=lambda body: len(body["findings"]) == 7 and not any(body["state"].values())),
    Case("registers, tax confirmed", f"{MINE}/registers", check=lambda body: body["state"]["tax"] and bool(body["tax"]["confirmed_by_name"])),
    Case("registers in order", f"{SHARED.replace('shared', 'own')}/registers", who="lead", check=lambda body: body["state"]["securities"] and body["state"]["insurance"]),
    Case("registers, approved plan", f"{MINE}/registers", **APPROVED),
    Case("registers of a foreign project", f"{SHARED.replace('shared', 'foreign')}/registers", expect=404),
    write("POST", "security", SECURITIES, 201, {
        "kind": "advance_payment", "description": " Anzahlung ", "amount": "1.2345", "issuer": "a", "beneficiary": "b",
        "reference": "c", "valid_from": "2026-01-01", "valid_until": "2026-01-01", "status": "released", "notes": "d",
    }, **NEW_SECURITY),
    write("POST", "security, the least", SECURITIES, 201, {"kind": "bid", "valid_from": None}, **NEW_SECURITY),
    write("POST", "security, approved plan", f"{MINE}/registers/securities", 201, {"kind": "bid"}, **NEW_SECURITY, **APPROVED),
    write("POST", "security, ends before it starts", SECURITIES, 409, {"kind": "bid", "valid_from": "2026-02-01", "valid_until": "2026-01-01"}),
    write("POST", "security, a viewer", SECURITIES, 403, {"kind": "bid"}, who="viewer"),
    python("POST", "security, a null text", SECURITIES, {"kind": "bid", "issuer": None}),
    python("POST", "security, unknown kind", SECURITIES, {"kind": "promise"}),
    *one("security", "registers/securities", SECURITY, "security_id_shared", {"kind": "other", "amount": 7, "valid_until": "2026-01-01", "status": "released"}),
    write("PATCH", "security, nothing", ONE_SECURITY, 200, {"issuer": None, "amount": "50000.0"}),
    write("PATCH", "security, ends before it starts", ONE_SECURITY, 409, {"valid_until": "2025-12-31"}),
    write("PATCH", "security, ends before it starts, German", ONE_SECURITY, 409, {"valid_until": "2025-12-31"}, headers=GERMAN),
    python("PATCH", "security, too long", ONE_SECURITY, {"reference": "x" * 121}),
    *one("security", "registers/securities", SECURITY, "security_id_shared", None),
    write("DELETE", "expired security, approved plan", f"{MINE}/registers/securities/{{expired_mine}}", 200, leaves={f"DELETE {SECURITY}": 1}, **APPROVED),
    write("POST", "insurance", INSURANCES, 201, {
        "kind": "builders_all_risk", "insurer": " a ", "policy_number": "b", "sum_insured": "1000000.5", "deductible": "1",
        "period_from": "2026-01-01", "period_to": "2027-01-01", "status": "in_place", "notes": "c",
    }, **NEW_INSURANCE),
    write("POST", "insurance, the least", INSURANCES, 201, {"kind": "other"}, **NEW_INSURANCE),
    write("POST", "insurance, ends before it starts", INSURANCES, 409, {"kind": "other", "period_from": "2026-02-01", "period_to": "2026-01-01"}),
    write("POST", "insurance, a viewer", INSURANCES, 403, {"kind": "other"}, who="viewer"),
    python("POST", "insurance, released", INSURANCES, {"kind": "other", "status": "released"}),
    *one("insurance", "registers/insurances", INSURANCE, "insurance_id_shared", {"kind": "other", "deductible": "0", "period_from": "2026-05-05", "notes": "x"}),
    write("PATCH", "insurance, nothing", ONE_INSURANCE, 200, {"policy_number": "P-1"}),
    write("PATCH", "insurance, ends before it starts", ONE_INSURANCE, 409, {"period_from": "2026-02-01", "period_to": "2026-01-01"}),
    python("PATCH", "insurance, unknown field", ONE_INSURANCE, {"amount": "1"}),
    *one("insurance", "registers/insurances", INSURANCE, "insurance_id_shared", None),
    write("PUT", "first tax treatment", f"{REGISTERS}/tax", 200, {"vat_treatment": "exempt", "notes": " a "}, leaves={f"INSERT {TAX}": 1}),
    write("PUT", "first tax treatment, confirmed", f"{REGISTERS}/tax", 200, {"input_tax_deduction": False, "confirm": True}, leaves={f"INSERT {TAX}": 1}),
    write("PUT", "tax treatment, twice", f"{REGISTERS}/tax", 200, {}, again=200, leaves={f"INSERT {TAX}": 1}),
    write("PUT", "tax treatment no longer confirmed", f"{MINE}/registers/tax", 200, {"vat_treatment": "reverse_charge", "input_tax_deduction": True, "notes": "§ 13b"}, leaves={f"UPDATE {TAX}": 1}),
    write("PUT", "tax treatment confirmed again", f"{MINE}/registers/tax", 200, {"confirm": True}, leaves={f"UPDATE {TAX}": 1}, **APPROVED),
    write("PUT", "tax treatment, a viewer", f"{REGISTERS}/tax", 403, {}, who="viewer"),
    python("PUT", "tax treatment, unknown", f"{REGISTERS}/tax", {"vat_treatment": "none"}),
    write("PUT", "first process", f"{AREA}/administration", 200, {"description": " a ", "status": "set_up"}, leaves={f"INSERT {PROCESS}": 1}),
    write("PUT", "first process, on a day", f"{AREA}/receivables", 200, {"status": "set_up", "set_up_on": "2026-04-01"}, leaves={f"INSERT {PROCESS}": 1}),
    write("PUT", "process opened again", f"{AREA}/payables", 200, {"set_up_on": "2026-04-01"}, leaves={f"UPDATE {PROCESS}": 1}),
    write("PUT", "process, the same", f"{AREA}/payables", 200, {"description": "Prüfung", "owner": "Kaufmann", "status": "set_up", "set_up_on": "2026-01-15"}),
    write("PUT", "process, a viewer", f"{AREA}/payables", 403, {}, who="viewer"),
    python("PUT", "process, unknown area", f"{AREA}/kitchen", {}, 400),
    python("PUT", "process, unknown status", f"{AREA}/payables", {"status": "done"}),
]  # fmt: skip

CASES = [*BUSINESS, *FINANCING, *REGISTER]
EMPTY = [
    Case(f"{name}, no plan", f"{SHARED}/{name}", expect=404) for name in ("business-case", "financing", "registers")
]
