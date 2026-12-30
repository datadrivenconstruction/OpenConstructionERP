"""Work in progress: closed periods, with money as exact text."""

from datetime import date
from decimal import Decimal

from kit import Case, World

TABLES = ["oe_wip_report_period"]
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


#: Nothing here can be asked before there are rows to name.
EMPTY: list[Case] = []

CASES = [
    Case("newest first", PERIODS, check=lambda body: body["total"] == 3 and body["items"][0]["period"] == "2026-03"),
    Case("one page", PERIODS + "?limit=1&offset=1", check=lambda body: len(body["items"]) == 1),
    Case("behind the end", PERIODS + "?offset=10", check=lambda body: body["items"] == [] and body["total"] == 3),
    Case("too large a page", PERIODS + "?limit=101", expect=422, by="python"),
    Case(
        "no periods",
        "/api/v1/wip-report/projects/{own}/periods",
        who="lead",
        check=lambda body: body["total"] == 0,
    ),
]
