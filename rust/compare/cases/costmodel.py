"""Cases for the cost model: company accounts, stored curves, the accounts of a project and its cost lines."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from kit import Case, World

API = "/api/v1/costmodel/"
COMPANY = f"{API}company-accounts/"
PROJECT = f"{API}projects/{{project_id}}/"
FLOW, CURVE = f"{PROJECT}5d/cash-flow/", f"{PROJECT}5d/s-curve/"
ACCOUNTS, LINES = f"{PROJECT}spine/accounts/", f"{PROJECT}spine/lines/"
ID = "c0570000-0000-4000-8000-{:012}"
APART = ID.format(9000)
POSITION, OTHER_LINE = ID.format(700), ID.format(299)
START = datetime(2026, 3, 1, tzinfo=UTC)

TABLES = [
    "oe_costmodel_company_account", "oe_costmodel_cash_flow", "oe_costmodel_snapshot",
    "oe_costmodel_control_account", "oe_costmodel_cost_line",
]  # fmt: skip


def of(path: str, project: str = "shared") -> str:
    return path.replace("{project_id}", f"{{{project}}}")


async def seed(world: World) -> None:
    for at, (code, title, active) in enumerate(
        (("300", "Bauwerk", True), ("1000", "", True), ("200", "retired", False), ("a10", "Außenanlagen", True))
    ):
        await world.add("oe_costmodel_company_account", id=ID.format(1 + at), code=code, title=title, is_active=active)


async def arrive(world: World) -> None:
    await world.project_apart(APART)
    foreign = world.projects["foreign"]
    # period, inflow planned and actual, outflow planned and actual, both sums
    flows = (
        ("2026-03", "100.125", "0", "50", "12.375", "1000.125", "1e3"),
        ("2026-01", "7", "", "2.675", "0.00", "1.005", "tbd"),
        ("2026-02", "-0.375", "0", "3", "-4.5", "123456789.987", ""),
    )
    for project in (APART, foreign):
        for period, due, paid, owed, spent, planned, actual in flows if project == APART else flows[:1]:
            await world.fill(
                "oe_costmodel_cash_flow", project_id=project, period=period, category="total", planned_inflow=due,
                actual_inflow=paid, planned_outflow=owed, actual_outflow=spent, cumulative_planned=planned,
                cumulative_actual=actual,
            )  # fmt: skip
        for period, planned, earned, actual in (
            ("2026-02", "10.625", "9.999", "n/a"), ("2026-01", "5", "", "0.005"),
        ):  # fmt: skip
            await world.fill(
                "oe_costmodel_snapshot", project_id=project, period=period, planned_cost=planned, earned_value=earned,
                actual_cost=actual,
            )  # fmt: skip
    # number, parent, code, order. The last two are each other's parent.
    accounts = (
        (100, None, "2.10", 0), (101, None, "2.9", 0), (102, 101, "2.9.B", 0), (103, 101, "2.9.a10", 0),
        (104, 101, "2.9.A2", 0), (105, None, "9", -1), (106, 103, "01", 5), (107, 103, "x", 1),
        (108, None, "7", 0), (109, 108, "6", 0),
    )  # fmt: skip
    for number, parent, code, order in accounts:
        await world.fill(
            "oe_costmodel_control_account", id=ID.format(number), project_id=APART,
            parent_id=None if parent is None else ID.format(parent), code=code, name=f"Konto {code}",
            company_account_id=ID.format(1) if number == 100 else None, title="Süd" if number == 101 else "",
            level=1 if parent is None else 2, own_amount=Decimal("1234.5") if number % 2 else Decimal(0),
            is_leaf_postable=number != 101, classification_standard="din276", status="open", sort_order=order,
            metadata=json.dumps({"b": 1, "a": None}) if number == 100 else "{}", created_at=START,
        )  # fmt: skip
    loop = "UPDATE oe_costmodel_control_account SET parent_id = $1 WHERE id = $2"
    await world.db.execute(loop, ID.format(109), ID.format(108))
    await world.fill(
        "oe_costmodel_control_account", id=ID.format(199), project_id=foreign, code="1", name="fremd", status="open"
    )
    for at, (code, text, account, position, state, amounts) in enumerate(
        (
            ("B_1", "Beton 100% C30", 100, POSITION, "active", ("12.50", "99.999", "1249.99")),
            ("BX1", "Schalung", 100, None, "active", ("0", "", "1e-7")),
            ("A", "Mängel", None, None, "closed", ("-1", "2", "-2.00")),
        )
    ):
        await world.fill(
            "oe_costmodel_cost_line", id=ID.format(200 + at), project_id=APART, code=code, description=text,
            control_account_id=None if account is None else ID.format(account), boq_position_id=position,
            unit="m3" if at == 0 else None, source="boq" if position else "manual", status=state, currency="EUR",
            estimate_quantity=amounts[0], estimate_unit_rate=amounts[1], estimate_amount=amounts[2],
            metadata=json.dumps({"k": [1.5]}), created_at=START + timedelta(minutes=at),
        )  # fmt: skip
    await world.fill("oe_costmodel_cost_line", id=OTHER_LINE, project_id=foreign, code="F", description="Beton")


async def leave(world: World) -> None:
    tables = TABLES[1:]
    for table in reversed(tables):
        await world.db.execute(f"DELETE FROM {table} WHERE project_id = $1", world.projects["foreign"])  # noqa: S608
    await world.clear_apart(APART, *reversed(tables))


def codes(*wanted: str) -> Callable[[Any], bool]:
    return lambda body: [row["code"] for row in body] == list(wanted)


EMPTY = [
    Case("no company account", COMPANY, check=lambda body: body == {"items": [], "total": 0}),
    *[Case(f"nothing in {path}", of(path)) for path in (FLOW, CURVE, ACCOUNTS, LINES)],
]

FOUND = {
    "?search=beton": ("B_1",),
    "?search=b_1": ("B_1",),
    "?search=100%25": ("B_1",),
    "?search=%20%20": ("A", "BX1", "B_1"),
    "?status=closed": ("A",),
    "?status=": (),
    "?linked_to_position=true": ("B_1",),
    "?linked_to_position=false": ("A", "BX1"),
    f"?boq_position_id={POSITION}": ("B_1",),
    f"?control_account_id={ID.format(100)}&status=active&search=schal": ("BX1",),
    f"?control_account_id={ID.format(199)}": (),
}

CASES = [
    Case("company accounts in use", COMPANY, check=lambda body: body["total"] == 3),
    Case("every company account", f"{COMPANY}?include_inactive=true", check=lambda body: body["total"] == 4),
    Case("company accounts for somebody without projects", COMPANY, who="stranger"),
    Case(
        "the cash flow", of(FLOW), check=lambda body: [row["inflow"] for row in body["periods"]] == [7, -0.38, 100.12]
    ),
    Case("the curve", of(CURVE), check=lambda body: [row["planned"] for row in body["periods"]] == [5, 10.62]),
    Case(
        "accounts as a tree",
        of(ACCOUNTS),
        check=codes("9", "2.9", "2.9.A2", "2.9.a10", "x", "01", "2.9.B", "2.10", "6", "7"),
    ),
    Case("cost lines", of(LINES), check=lambda body: {row["code"] for row in body} == {"A", "B_1", "BX1"}),
    *[
        Case(f"cost lines {query}", of(LINES) + query, check=lambda body, wanted=wanted: found(body, wanted))
        for query, wanted in FOUND.items()
    ],
    Case("a page of cost lines", f"{of(LINES)}?offset=1&limit=1", check=lambda body: len(body) == 1),
    *[
        Case(f"cost lines {query}", of(LINES) + query, expect=422, by="python")
        for query in ("?search=", "?limit=201", "?offset=-1", "?boq_position_id=x", "?linked_to_position=perhaps")
    ],
    *[
        Case(f"{path} of a project {who} may not open", of(path, project), who=who, expect=404)
        for path in (FLOW, CURVE, ACCOUNTS, LINES)
        for who, project in (("ann", "foreign"), ("stranger", "shared"))
    ],
    Case("the owner's own cost lines", of(LINES, "foreign"), who="ben", check=codes("F")),
]


def found(body: Any, wanted: tuple[str, ...]) -> bool:
    return {row["code"] for row in body} == set(wanted)
