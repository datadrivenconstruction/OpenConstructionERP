"""Cost-value reconciliation: reports and lines, the cashflow and the payment applications."""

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
        await world.add(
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
