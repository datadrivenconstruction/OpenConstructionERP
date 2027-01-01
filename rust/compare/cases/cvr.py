"""Cost-value reconciliation: reports and lines, the cashflow, the payment applications and the writes."""

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D

from kit import UNKNOWN, Case, World

TABLES = ["oe_cvr_line", "oe_cvr_report", "oe_cvr_cashflow_point", "oe_cvr_payment_application"]
API = "/api/v1/cvr/"
REPORTS = API + "reports/?project_id={shared}"
BY_RECORD = (
    "reports/{report_id}",
    "reports/{report_id}/summary/",
    "reports/{report_id}/lines/",
    "lines/{line_id}",
    "cashflow/{point_id}",
    "payment-applications/{app_id}",
)
BASE = {API + path: REPORTS for path in BY_RECORD}
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)


def at(minutes: int, microsecond: int = 0) -> datetime:
    return START + timedelta(minutes=minutes, microseconds=microsecond)


async def report(world: World, period: str, **values) -> str:
    return await world.add(
        "oe_cvr_report",
        project_id=world.projects["shared"],
        period=period,
        created_at=at(1),
        updated_at=at(2, 500),
        **{"status": "draft", "currency": "", **values},
    )


async def line(world: World, of: str, order: int, figures: str, **values) -> str:
    names = ("cost_to_date", "value_to_date", "accruals", "forecast_cost", "forecast_value")
    money = dict(zip(names, (D(figure) for figure in figures.split()), strict=True))
    return await world.add(
        "oe_cvr_line",
        report_id=of,
        sort_order=order,
        created_at=at(order),
        **money,
        **{"cost_code": "", "description": "", **values},
    )


async def seed(world: World) -> None:
    full = await report(
        world,
        "2026-05",
        title="Mai – Rohbau",
        status="final",
        currency="EUR",
        notes="geprüft",
        created_by=world.people["ann"],
        metadata=json.dumps({"source": "spine", "n": 3}),
    )
    bare = await report(world, "2026-04")
    zero = await report(world, "2026-03", currency="CHF")
    first = await line(
        world,
        full,
        2,
        "100.105 150.5 1.0050 90 200.015",
        cost_code="3.3.1",
        description="Beton C30/37",
        budget_cost=D("120.5"),
        committed_cost=D("0.005"),
        wbs_id=UNKNOWN,
        metadata=json.dumps({"positions": 2}),
    )
    await line(world, full, 1, "0.001 0 0 0 0")
    await line(world, full, 3, "50 40.005 0 49.999 10", cost_code="4.1")
    await line(world, zero, 1, "10 0 0 10 -5")
    points = []
    for period, paid_in, paid_out, currency in (
        ("2026-02", "0", "1000.005", ""),
        ("2026-01", "500.0050", "0.0001", "EUR"),
        ("2026-03", "99999999999999.9999", "3", "CHF"),
    ):
        points.append(
            await world.add(
                "oe_cvr_cashflow_point",
                project_id=world.projects["shared"],
                period=period,
                cash_in=D(paid_in),
                cash_out=D(paid_out),
                currency=currency,
                label="Abschlag" if currency else None,
            )
        )
    apps = []
    for minute, period, status, number in ((1, "2026-04", "draft", "AR-1"), (2, "2026-05", "submitted", None)):
        apps.append(
            await world.add(
                "oe_cvr_payment_application",
                project_id=world.projects["shared"],
                period=period,
                application_number=number,
                gross_value=D("1000.5"),
                retention=D("50.025"),
                net_value=D("950.475"),
                currency="EUR",
                status=status,
                progress_claim_id=UNKNOWN if number else None,
                created_at=at(minute),
            )
        )
    contract = await world.add(
        "oe_contracts_contract",
        project_id=world.projects["mine"],
        code="CVR-V1",
        title="Rohbau",
        contract_type="lump_sum",
        counterparty_type="client",
        total_value=D("5000"),
        currency="EUR",
        retention_percent=D("5"),
        retention_release_event="completion",
        status="draft",
    )
    for minute, values in enumerate(
        (
            {"period_to": date(2026, 3, 31), "period_end": "2026-01-31"},
            {"period_end": " 2026-02-28 "},
            {"period_end": "Februar", "claim_date": "2026-13-01"},
            {"claim_date": "2026-07-01T00:00:00"},
        )
    ):
        world.objects["cvr_claim"] = await world.add(
            "oe_contracts_progress_claim",
            contract_id=contract,
            claim_number=f"AZ-{minute}",
            gross_amount=D("1234.5650"),
            retention_amount=D("61.7282"),
            net_due=D("1172.8368"),
            currency="EUR",
            prior_claims_total=D("0"),
            status="draft",
            created_at=at(minute),
            **values,
        )
    drafted = await report(world, "2025-12", currency="EUR")
    world.objects["cvr_open_line"] = await line(world, drafted, 1, "1 2 3 4 5", cost_code="1")
    world.objects["cvr_draft"] = drafted
    spine = await line(
        world,
        zero,
        2,
        "10 20 0 30 40",
        cost_code="SP",
        metadata=json.dumps({"source": "cost_spine", "overrides": ["value_to_date"], "n": 1}),
    )
    linked = await world.add(
        "oe_cvr_payment_application",
        project_id=world.projects["mine"],
        period="2026-03",
        gross_value=D("10"),
        retention=D("1"),
        net_value=D("9"),
        currency="EUR",
        status="draft",
    )
    world.objects.update(cvr_spine=spine, cvr_linked=linked)
    world.objects.update(
        cvr_full=full, cvr_bare=bare, cvr_zero=zero, cvr_line=first, cvr_point=points[1], cvr_app=apps[0]
    )


def case(name: str, path: str, expect: int = 200, **how) -> Case:
    return Case(name, API + path, expect=expect, **how)


def of_project(path: str, *queries: str) -> list[Case]:
    def one(label: str, query: str, expect: int = 200, **how) -> Case:
        return case(f"{path}, {label}", f"{path}?project_id={query}", expect, **how)

    return [
        one("normal", "{shared}"),
        one("none", "{mine}"),
        one("unknown project", UNKNOWN, 404),
        case(f"{path}, no project", path, 422, by="python"),
        *[one(query, "{shared}" + query) for query in queries],
    ]


def of_record(path: str, record: str, unknown: str) -> list[Case]:
    good = path.replace(unknown, record)
    return [
        case(good, good),
        case(f"{good}, administrator", good, who="admin"),
        case(f"{good}, someone else", good, 404, who="stranger"),
        case(f"{path}, unknown", path.replace(unknown, UNKNOWN), 404, by="python"),
        case(f"{path}, no id", path.replace(unknown, "nothing"), 0, by="python"),
    ]


EMPTY = [case("no reports", "reports/?project_id={mine}"), case("no cashflow", "cashflow/series/?project_id={mine}")]
CASES = [
    *of_project("reports", "&limit=1&offset=1", "&status=final", "&status=nothing", "&offset=90"),
    *of_project("reports/", "&status="),
    *of_project("cashflow"),
    *of_project("cashflow/"),
    *of_project("cashflow/series/"),
    *of_project("payment-applications", "&limit=1", "&status=submitted", "&status="),
    *of_project("payment-applications/"),
    *of_project("progress-claims/"),
    case("claims of a contract", "progress-claims/?project_id={mine}"),
    case("reports, limit too large", "reports/?project_id={shared}&limit=101", 422, by="python"),
    *of_record("reports/{report_id}", "{cvr_full}", "{report_id}"),
    case("report without lines", "reports/{cvr_bare}"),
    *of_record("reports/{report_id}/summary/", "{cvr_full}", "{report_id}"),
    case("summary without lines", "reports/{cvr_bare}/summary/"),
    case("summary without value", "reports/{cvr_zero}/summary/"),
    *of_record("reports/{report_id}/lines/", "{cvr_full}", "{report_id}"),
    case("lines, none", "reports/{cvr_bare}/lines/"),
    case("lines of a negative forecast", "reports/{cvr_zero}/lines/"),
    *of_record("lines/{line_id}", "{cvr_line}", "{line_id}"),
    *of_record("cashflow/{point_id}", "{cvr_point}", "{point_id}"),
    *of_record("payment-applications/{app_id}", "{cvr_app}", "{app_id}"),
]

# The writes.

ONE_REPORT = API + "reports/{report_id}"
ONE_LINE = API + "lines/{line_id}"
ONE_POINT = API + "cashflow/{point_id}"
ONE_APP = API + "payment-applications/{app_id}"
NEW_LINES = API + "reports/{report_id}/lines/"
BODY = {
    f"POST {API}reports/": {"project_id": "{project_id}", "period": "2027-01"},
    f"POST {API}cashflow/": {"project_id": "{project_id}", "period": "2027-01"},
    f"POST {NEW_LINES}": {},
    f"PATCH {ONE_POINT}": {"label": "neu"},
}
BASE |= {
    f"POST {API}reports/": API + "reports/",
    f"POST {API}cashflow/": API + "cashflow/",
    f"DELETE {ONE_REPORT}": API + "reports/{cvr_bare}",
    f"POST {NEW_LINES}": API + "reports/{cvr_draft}/lines/",
    f"DELETE {ONE_LINE}": API + "lines/{cvr_open_line}",
    f"PATCH {ONE_POINT}": API + "cashflow/{cvr_point}",
    f"DELETE {ONE_POINT}": API + "cashflow/{cvr_point}",
    f"DELETE {ONE_APP}": API + "payment-applications/{cvr_app}",
}
GERMAN = {"Accept-Language": "de"}
REPORT_TABLE, LINE_TABLE, POINT_TABLE, APP_TABLE = TABLES[1], TABLES[0], TABLES[2], TABLES[3]
_FIGURES = {
    "cost_to_date": "100.005",
    "value_to_date": 150.5,
    "accruals": 1,
    "forecast_cost": "90",
    "forecast_value": "200.0149",
    "budget_cost": "0.004",
    "committed_cost": 12.345,
}


def write(method: str, name: str, path: str, expect: int, body: dict | None = None, **how) -> Case:  # noqa: ANN003
    if expect >= 300 or expect == 0:
        how.setdefault("leaves", {})
    return Case(name, API + path, method=method, body=body, expect=expect, **how)


def new_report(name: str, body: dict, expect: int = 201, **how) -> Case:  # noqa: ANN003
    # A report that is made is heard: delivery and timeline rows are compared without a count.
    how.setdefault("leaves", None if expect == 201 else {})
    return write("POST", name, "reports/", expect, {"project_id": "{shared}", "period": "2027-01", **body}, **how)


def new_line(name: str, body: dict, expect: int = 201, of: str = "{cvr_draft}", **how) -> Case:  # noqa: ANN003
    how.setdefault("leaves", {f"INSERT {LINE_TABLE}": 1} if expect == 201 else {})
    return write("POST", name, f"reports/{of}/lines/", expect, body, **how)


def new_point(name: str, body: dict, expect: int = 201, **how) -> Case:  # noqa: ANN003
    how.setdefault("leaves", {f"INSERT {POINT_TABLE}": 1} if expect == 201 else {})
    return write("POST", name, "cashflow/", expect, {"project_id": "{shared}", "period": "2027-01", **body}, **how)


def patch_point(name: str, body: dict, expect: int = 200, of: str = "{cvr_point}", **how) -> Case:  # noqa: ANN003
    how.setdefault("leaves", {f"UPDATE {POINT_TABLE}": 1} if expect == 200 else {})
    return write("PATCH", name, f"cashflow/{of}", expect, body, **how)


def drop(name: str, path: str, table: str, expect: int = 204, **how) -> Case:  # noqa: ANN003
    how.setdefault("leaves", {f"DELETE {table}": 1} if expect == 204 else {})
    return write("DELETE", name, path, expect, **how)


def removals(path: str, record: str, table: str, leaves: dict | None = None) -> list[Case]:
    good = f"{path}/{record}"
    changed = leaves or {f"DELETE {table}": 1}
    return [
        drop(f"delete {path}", good, table, leaves=changed),
        drop(f"delete {path}, twice", good, table, again=404, leaves=changed),
        drop(f"delete {path}, at once", good, table, together=3, statuses=(204, 404), leaves=changed),
        drop(f"delete {path}, unknown", f"{path}/{UNKNOWN}", table, 404, by="python"),
        drop(f"delete {path}, by someone outside", good, table, 404, who="stranger"),
    ]


CASES += [
    new_report(
        "report: every field",
        {"title": " Juni ", "status": "final", "currency": "eur", "notes": " n ", "metadata": {"b": 1, "a": [2]}},
    ),
    # Rust leaves a stored fraction to Python.
    new_report("report: a fraction in the metadata", {"metadata": {"a": [2.5]}}, by="python"),
    new_report("report: defaults", {}),
    new_report("report: a taken period", {"period": "2026-05"}, 409),
    new_report("report: a taken period, German", {"period": "2026-05"}, 409, headers=GERMAN),
    new_report("report: twice", {}, again=409, leaves=None),
    new_report("report: at once", {}, together=3, statuses=(201, 409), leaves=None),
    new_report("report: no month", {"period": "2026-13"}, 422, by="python"),
    new_report("report: an unknown state", {"status": "open"}, 422, by="python"),
    new_report("report: by someone outside", {}, 404, who="stranger"),
    new_line("line: every figure", {**_FIGURES, "cost_code": " 3.1 ", "description": "Beton", "sort_order": 4}),
    new_line("line: defaults", {}),
    new_line("line: a WBS element that is dropped", {"wbs_id": UNKNOWN}),
    new_line("line: the currency of the report", {"currency": " eur ", "metadata": {"z": 1, "a": None}}),
    new_line("line: another currency", {"currency": "usd"}, 400),
    new_line("line: another currency, German", {"currency": "usd"}, 400, headers=GERMAN),
    new_line("line: of a report without currency", {"currency": "usd"}, of="{cvr_bare}"),
    new_line("line: on a final report", {}, 400, of="{cvr_full}"),
    new_line("line: a negative figure", {"accruals": -1}, 422, by="python"),
    new_line("line: twice", {}, again=201, leaves={f"INSERT {LINE_TABLE}": 2}),
    new_line("line: at once", {}, together=3, leaves={f"INSERT {LINE_TABLE}": 3}),
    new_line("line: of no report", {}, 404, of=UNKNOWN, by="python"),
    new_line("line: by someone outside", {}, 404, who="stranger"),
    new_point(
        "point: every field",
        {"cash_in": "10.005", "cash_out": 3, "currency": "chf", "label": " A ", "metadata": {"b": 1}},
    ),
    new_point("point: defaults", {}),
    new_point("point: a taken period", {"period": "2026-01"}, 409),
    new_point("point: twice", {}, again=409, leaves={f"INSERT {POINT_TABLE}": 1}),
    new_point("point: at once", {}, together=3, statuses=(201, 409), leaves={f"INSERT {POINT_TABLE}": 1}),
    new_point("point: a negative sum", {"cash_in": "-1"}, 422, by="python"),
    new_point("point: by someone outside", {}, 404, who="stranger"),
    patch_point(
        "point change: every field",
        {"cash_in": "1.005", "cash_out": 0, "currency": " usd ", "label": "x", "metadata": {"n": 2}},
    ),
    patch_point("point change: one sum", {"cash_out": 2.5}),
    patch_point("point change: no label", {"label": None}),
    patch_point("point change: nothing sent", {}, leaves={}),
    patch_point("point change: twice", {"label": "x"}, again=200, leaves={f"UPDATE {POINT_TABLE}": 2}),
    patch_point("point change: at once", {"cash_in": "7"}, together=3),
    patch_point("point change: no sum", {"cash_in": None}, 0, by="python", leaves=None),
    patch_point("point change: unknown", {}, 404, of=UNKNOWN, by="python"),
    patch_point("point change: by someone outside", {}, 404, who="stranger"),
    drop(
        "delete a report with its lines",
        "reports/{cvr_draft}",
        REPORT_TABLE,
        leaves={f"DELETE {REPORT_TABLE}": 1, f"DELETE {LINE_TABLE}": 1},
    ),
    drop("delete a final report", "reports/{cvr_full}", REPORT_TABLE, 400),
    drop("delete a final report, German", "reports/{cvr_full}", REPORT_TABLE, 400, headers=GERMAN),
    *removals("reports", "{cvr_bare}", REPORT_TABLE),
    *removals("lines", "{cvr_open_line}", LINE_TABLE),
    drop("delete a line of a final report", "lines/{cvr_line}", LINE_TABLE, 400),
    drop("delete a line of a final report, German", "lines/{cvr_line}", LINE_TABLE, 400, headers=GERMAN),
    *removals("cashflow", "{cvr_point}", POINT_TABLE),
    *removals("payment-applications", "{cvr_app}", APP_TABLE),
]


# Changing lines and payment applications, and raising one by hand.
APPS = API + "payment-applications/"


def edit(name: str, path: str, table: str, body: dict, expect: int = 200, **how) -> Case:  # noqa: ANN003
    method, kind = ("POST", "INSERT") if path == APPS else ("PATCH", "UPDATE")
    rows = {f"{kind} {table}": 1} if expect < 300 else {}
    how = {"leaves": rows} | ({} if expect < 300 else {"by": "python"}) | how
    return Case(name, path, method=method, body=body, expect=expect, **how)


def on_line(name: str, body: dict, expect: int = 200, of: str = "{cvr_spine}", **how) -> Case:  # noqa: ANN003
    return edit(name, API + "lines/" + of, LINE_TABLE, body, expect, **how)


def on_app(name: str, body: dict, expect: int = 200, of: str = "{cvr_app}", **how) -> Case:  # noqa: ANN003
    return edit(name, APPS + of, APP_TABLE, body, expect, **how)


RAISED = {"project_id": "{shared}", "period": "2026-06"}


def raised(name: str, body: dict, expect: int = 201, **how) -> Case:  # noqa: ANN003
    return edit(name, APPS, APP_TABLE, RAISED | body, expect, **how)


CASES += [
    on_line("change a line", {"description": "  Stahl «Ü»  ", "cost_to_date": "12.345", "sort_order": 9}),
    on_line(
        "change every figure of a line",
        {"value_to_date": 1, "accruals": "0.005", "forecast_cost": "0", "forecast_value": "7.5", "budget_cost": 3},
    ),
    on_line("change what the cost spine filled in", {"committed_cost": "8", "metadata": {"note": "x"}}),
    on_line("change the text of a spine line", {"cost_code": "SP-2", "wbs_id": UNKNOWN, "currency": "chf"}),
    on_line("change a line, metadata only", {"metadata": {"positions": 3}}, of="{cvr_spine}"),
    on_line("change a line, nothing", {}, leaves={}),
    on_line("change a line to another currency", {"currency": "USD"}, 400),
    on_line("change a line of a final report", {"description": "x"}, 400, of="{cvr_line}"),
    on_line("change a line, negative", {"accruals": "-1"}, 422),
    on_line("change a line, someone else", {"description": "x"}, 404, who="stranger", by="rust"),
    on_line("change a line, viewer", {"description": "x"}, 403, who="viewer"),
    on_line("change an unknown line", {"description": "x"}, 404, of=UNKNOWN),
    on_app("change an application", {"status": "certified", "notes": "geprüft", "metadata": {"a": 1}}),
    on_app("change the sums of an application", {"gross_value": "200.005", "currency": "chf"}),
    on_app("retain more than the gross", {"retention": "5000"}),
    on_app("clear the number of an application", {"application_number": None, "progress_claim_id": None}),
    on_app("link a claim", {"progress_claim_id": "{cvr_claim}"}, of="{cvr_linked}"),
    on_app("link a claim of another project", {"progress_claim_id": "{cvr_claim}"}, 400),
    on_app("change an application, nothing", {}, leaves={}),
    on_app("change an application, bad status", {"status": "void"}, 422),
    on_app("change an application, someone else", {"status": "paid"}, 404, who="stranger", by="rust"),
    on_app("change an unknown application", {"status": "paid"}, 404, of=UNKNOWN),
    raised("raise an application", {}),
    raised(
        "raise an application, every field",
        {
            "application_number": "AR-9",
            "gross_value": "100.005",
            "retention": 5,
            "currency": "eur",
            "status": "submitted",
            "notes": " n ",
            "metadata": {"a": "Ü"},
        },
    ),
    raised("raise an application, bad period", {"period": "2026-13"}, 422),
    raised("raise an application, negative", {"gross_value": -1}, 422),
    raised("raise an application, viewer", {}, 403, who="viewer"),
    raised("raise an application for a foreign project", {"project_id": "{foreign}"}, 404, who="stranger", by="rust"),
]


# Changing and finalising a report. A final one is announced to the WIP report.
FINALIZE = ONE_REPORT + "/finalize/"
BODY |= {
    f"PATCH {ONE_REPORT}": {"title": "neu"},
    f"PATCH {ONE_LINE}": {"description": "neu"},
    f"PATCH {ONE_APP}": {"notes": "neu"},
}
BASE |= {
    f"PATCH {ONE_REPORT}": API + "reports/{cvr_bare}",
    f"POST {FINALIZE}": API + "reports/{cvr_draft}/finalize/",
    f"PATCH {ONE_LINE}": API + "lines/{cvr_spine}",
    f"PATCH {ONE_APP}": API + "payment-applications/{cvr_app}",
}
_REPORT_UPDATE = {f"UPDATE {REPORT_TABLE}": 1}
# The step to final is also heard by the webhook, the timeline and the WIP report, whose rows the
# comparison holds equal without a count here.
_ANNOUNCED = None


def patch_report(name: str, body: dict, expect: int = 200, of: str = "{cvr_bare}", **how) -> Case:  # noqa: ANN003
    how.setdefault("leaves", _REPORT_UPDATE if expect == 200 else {})
    return write("PATCH", name, f"reports/{of}", expect, body, **how)


def finalize(name: str, of: str, expect: int = 200, **how) -> Case:  # noqa: ANN003
    how.setdefault("leaves", _ANNOUNCED if expect == 200 else {})
    return write("POST", name, f"reports/{of}/finalize/", expect, **how)


CASES += [
    patch_report("report change: every field", {"title": " T ", "currency": "chf", "notes": " n "}),
    patch_report("report change: nulls", {"title": None, "notes": None}),
    patch_report("report change: nothing", {}, leaves={}),
    patch_report("report change: a merged record", {"metadata": {"zz": 1, "a": 2}}),
    patch_report("report change: to final", {"status": "final"}, leaves=_ANNOUNCED),
    patch_report("report change: final stays final", {"status": "final"}, of="{cvr_full}"),
    patch_report("report change: back to draft", {"status": "draft"}, of="{cvr_full}"),
    patch_report("report change: an unknown state", {"status": "open"}, 422, by="python"),
    patch_report("report change: unknown", {"title": "x"}, 404, of=UNKNOWN, by="python"),
    patch_report("report change: by someone outside", {"title": "x"}, 404, who="stranger"),
    patch_report("report change: by a viewer", {"title": "x"}, 403, who="viewer", by="python"),
    patch_report("report change: at once", {"title": "y"}, together=3),
    finalize("finalize", "{cvr_draft}"),
    finalize("finalize: twice", "{cvr_draft}", again=400, leaves=_ANNOUNCED),
    finalize("finalize: at once", "{cvr_draft}", together=3, statuses=(200, 400), python_repeats=True),
    finalize("finalize: a final one, German", "{cvr_full}", 400, who="manager", headers=GERMAN),
    finalize("finalize: unknown", UNKNOWN, 404, by="python"),
    finalize("finalize: by someone outside", "{cvr_draft}", 404, who="stranger"),
]
