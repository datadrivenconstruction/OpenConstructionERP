"""Work in progress: closed periods, with money as exact text."""

import uuid
from datetime import date
from decimal import Decimal
from typing import Any

from kit import Case, World

TABLES = [
    "oe_wip_report_period",
    "oe_wip_report_forecast",
    "oe_contracts_progress_claim",
    "oe_contracts_contract",
    "oe_changeorders_order",
    "oe_cvr_line",
    "oe_cvr_report",
    "oe_finance_invoice",
]
LIVE = "/api/v1/wip-report/projects/{shared}/live"
FORECAST = "/api/v1/wip-report/projects/{shared}/forecast"
PORTFOLIO = "/api/v1/wip-report/portfolio"
PERIODS = "/api/v1/wip-report/projects/{shared}/periods"
AMOUNTS = [
    "original_contract_value",
    "approved_changes",
    "contract_value",
    "estimated_cost",
    "cost_to_date",
    "percent_complete",
    "earned_revenue",
    "billed_to_date",
    "over_billing",
    "under_billing",
    "projected_gross_profit",
    "backlog",
]


async def seed(world: World) -> None:
    for month, value in enumerate([Decimal("0"), Decimal("1234567.89"), Decimal("-0.01")], start=1):
        await world.add(
            "oe_wip_report_period",
            project_id=world.projects["shared"],
            period=f"2026-{month:02}",
            as_of=date(2026, month, 28),
            currency="CHF",
            **dict.fromkeys(AMOUNTS, value) | {"percent_complete": Decimal("45.5") if month == 2 else Decimal("0")},
            previous_gross_profit=None if month == 1 else value,
            fade=value if month == 3 else None,
            loss_job=month == 3,
            flags='["loss_job"]' if month == 3 else "[]",
            notes="Abschluss März" if month == 3 else None,
        )
    await contracts(world)
    await costs(world)


async def contract(world: World, project: str, value: str, **values: Any) -> str:
    row = {
        "code": f"C-{uuid.uuid4().hex[:8]}",
        "title": "Rohbau",
        "contract_type": "lump_sum",
        "counterparty_type": "client",
        "currency": "CHF",
        "status": "active",
        "retention_percent": Decimal("0"),
        "retention_release_event": "completion",
        "pay_when_paid": False,
        "terms": "{}",
        "metadata": "{}",
        **values,
    }
    return await world.add(
        "oe_contracts_contract", project_id=world.projects[project], total_value=Decimal(value), **row
    )


async def contracts(world: World) -> None:
    main = await contract(world, "shared", "1000000.00")
    await contract(world, "shared", "333333.33")
    await contract(world, "shared", "999.00", status="draft")
    await contract(world, "shared", "888.00", status="terminated")
    await contract(world, "shared", "777.00", counterparty_type="subcontractor")
    await contract(world, "shared", "666.00", parent_contract_id=main)
    await contract(world, "company", "100.00", currency="EUR")
    claims = [("250000.00", "approved", 3), ("11.00", "rejected", 3), ("500.00", "submitted", 7), ("7.00", "paid", 0)]
    for i, (gross, status, month) in enumerate(claims):
        await world.add(
            "oe_contracts_progress_claim",
            contract_id=main,
            claim_number=f"PC-{i}",
            gross_amount=Decimal(gross),
            retention_amount=Decimal("0"),
            prior_claims_total=Decimal("0"),
            net_due=Decimal(gross),
            status=status,
            currency="CHF",
            period_to=date(2026, month, 28) if month else None,
            metadata="{}",
        )
    changes = [
        ("approved", "50000.50", "1.00", "2026-02-10T08:00:00"),
        ("executed", None, "-1000.25", None),
        ("approved", "20.00", "20.00", "2026-08-01"),
        ("draft", "5.00", "5.00", None),
    ]
    for i, (status, agreed, impact, when) in enumerate(changes):
        await world.add(
            "oe_changeorders_order",
            project_id=world.projects["shared"],
            code=f"CO-{i}",
            title="Nachtrag",
            description="",
            reason_category="client_request",
            status=status,
            cost_impact=Decimal(impact),
            approved_amount=None if agreed is None else Decimal(agreed),
            approved_at=when,
            schedule_impact_days=0,
            currency="CHF",
            metadata="{}",
        )


async def costs(world: World) -> None:
    reports = [("shared", "2026-02", "400000.00", "5000.50", "900000.00"), ("shared", "2026-06", "1", "0", "3")]
    reports += [("own", "2026-02", "500.00", "0", "0"), ("company", "2026-02", "200.00", "0", "180.00")]
    for project, period, spent, accrued, forecast in reports:
        report = await world.add(
            "oe_cvr_report",
            project_id=world.projects[project],
            period=period,
            status="draft",
            currency="CHF",
            metadata="{}",
        )
        for i in range(2):
            await world.add(
                "oe_cvr_line",
                report_id=report,
                cost_code=f"{i}",
                description="Beton",
                cost_to_date=Decimal(spent if i == 0 else "0"),
                value_to_date=Decimal("0"),
                accruals=Decimal(accrued if i == 0 else "0"),
                forecast_cost=Decimal(forecast if i == 0 else "0"),
                forecast_value=Decimal("0"),
                sort_order=i,
                metadata="{}",
            )
    await world.add(
        "oe_wip_report_forecast",
        project_id=world.projects["company"],
        estimated_cost=Decimal("150"),
        note="Schätzung der Bauleitung",
    )
    invoices = [("receivable", "approved", "1234.56"), ("receivable", "draft", "9.00"), ("payable", "paid", "8.00")]
    for i, (direction, status, subtotal) in enumerate(invoices):
        await world.add(
            "oe_finance_invoice",
            project_id=world.projects["shared"],
            invoice_direction=direction,
            invoice_number=f"AR-{i}",
            invoice_date="2026-03-01",
            currency_code="CHF",
            amount_subtotal=Decimal(subtotal),
            tax_amount=Decimal("0"),
            retention_amount=Decimal("0"),
            amount_total=Decimal(subtotal),
            status=status,
            tax_components="[]",
            document_ids="[]",
            metadata="{}",
        )


OF_OWN = "/api/v1/wip-report/projects/{own}/periods"
EMPTY = [Case("no periods", OF_OWN, who="lead", check=lambda body: body["total"] == 0)]

CASES = [
    Case("newest first", PERIODS, check=lambda body: body["total"] == 3 and body["items"][0]["period"] == "2026-03"),
    Case("one page", PERIODS + "?limit=1&offset=1", check=lambda body: len(body["items"]) == 1),
    Case("behind the end", PERIODS + "?offset=10", check=lambda body: body["items"] == [] and body["total"] == 3),
    Case("too large a page", PERIODS + "?limit=101", expect=422, by="python"),
    Case(
        "live at the end of March",
        LIVE + "?as_of=2026-03-31",
        check=lambda body: (body["contract_value"], body["billed_to_date"]) == ("1382333.58", "251241.56"),
    ),
    Case("live today", LIVE),
    Case(
        "live at the end of the year", LIVE + "?as_of=2026-12-31", check=lambda body: body["estimated_cost"] == "3.00"
    ),
    Case("live before anything", LIVE + "?as_of=2025-01-01", check=lambda body: body["cost_to_date"] == "0.00"),
    Case(
        "cost without contract or forecast",
        "/api/v1/wip-report/projects/{own}/live?as_of=2026-03-31",
        who="lead",
        check=lambda body: body["flags"] == ["no_estimate", "no_contract"],
    ),
    Case(
        "a losing job with a forecast of its own",
        "/api/v1/wip-report/projects/{company}/live?as_of=2026-03-31",
        who="admin",
        check=lambda body: body["loss_job"] and body["estimated_cost"] == "150.00",
    ),
    Case("live, German", LIVE + "?as_of=2026-03-31", headers={"Accept-Language": "de"}),
    Case("live as of a word", LIVE + "?as_of=today", expect=422, by="python"),
    Case("no forecast", FORECAST, check=lambda body: body == {"estimated_cost": None, "note": None}),
    Case("a forecast", "/api/v1/wip-report/projects/{company}/forecast", who="admin"),
    Case("the projects of a person", PORTFOLIO + "?as_of=2026-03-31", check=lambda body: len(body["rows"]) >= 1),
    Case("every project", PORTFOLIO + "?as_of=2026-03-31", who="admin", check=lambda body: len(body["rows"]) >= 2),
    Case("the projects today", PORTFOLIO, who="ben"),
    Case("nothing of one's own", PORTFOLIO, who="stranger"),
    Case("the projects, German", PORTFOLIO, headers={"Accept-Language": "de"}),
    Case("projects as of a word", PORTFOLIO + "?as_of=x", expect=422, by="python"),
]


# -- set_forecast, reopen_period -----------------------------------------------------------------

FORECAST, PERIOD = "oe_wip_report_forecast", "oe_wip_report_period"
API_PROJECTS = "/api/v1/wip-report/projects/"
_read_seed = seed


async def seed(world: World) -> None:  # noqa: F811
    await _read_seed(world)
    await world.fill(FORECAST, project_id=world.projects["mine"], estimated_cost=Decimal("100.5"), note="n")
    for period in ("2026-01", "2026-02"):
        await world.fill(PERIOD, project_id=world.projects["mine"], period=period)
    # Only the latest month of a project can be reopened.
    world.objects["period_shared"] = "2026-03"
    for place in ("own", "company", "foreign", "archived"):
        world.objects[f"period_{place}"] = "2026-12"
        await world.fill(PERIOD, project_id=world.projects[place], period="2026-12")


SET = API_PROJECTS + "{project_id}/forecast"
REOPEN = API_PROJECTS + "{project_id}/periods/{period}"
BASE = {"DELETE " + REOPEN: API_PROJECTS + "{mine}/periods/2026-02"}
BODY = {"PUT " + SET: {"estimated_cost": "250.00"}}


def forecast(name: str, body: dict, project: str = "mine", expect: int = 200, **how: Any) -> Case:
    if expect != 200:
        how.setdefault("leaves", {})
    path = API_PROJECTS + "{" + project + "}/forecast"
    return Case(name, path, method="PUT", body=body, expect=expect, **how)


def reopen(name: str, period: str, expect: int = 204, project: str = "mine", **how: Any) -> Case:
    if expect not in (204, 0):
        how.setdefault("leaves", {})
    path = API_PROJECTS + "{" + project + "}/periods/" + period
    return Case(name, path, method="DELETE", expect=expect, **how)


CHANGED = {f"UPDATE {FORECAST}": 1}
CASES = [
    *CASES,
    forecast("a new figure", {"estimated_cost": "250.1234", "note": "Ü"}, leaves=CHANGED),
    forecast("a whole number", {"estimated_cost": 7}, leaves=CHANGED),
    forecast("cleared", {"estimated_cost": None}, leaves={f"DELETE {FORECAST}": 1}),
    forecast("below zero", {"estimated_cost": -1}, expect=422, by="python"),
    forecast("a foreign project", {"estimated_cost": 1}, "foreign", 404),
    forecast("set twice", {"estimated_cost": 5}, again=200),
    forecast("set at once", {"estimated_cost": 5}, together=4),
    reopen("the latest month", "2026-02", leaves={f"DELETE {PERIOD}": 1}),
    reopen("an earlier month", "2026-01", 409, by="python"),
    reopen("no such month", "2030-01", 409, by="python"),
    reopen("a foreign project's month", "2026-02", 404, "foreign"),
    reopen("reopened twice", "2026-02", again=409),
    reopen("reopened at once", "2026-02", 0, together=4, statuses=(204, 409), leaves={f"DELETE {PERIOD}": 1}),
]
