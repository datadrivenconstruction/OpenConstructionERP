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
SNAPSHOTS, SETTINGS = f"{PROJECT}5d/snapshots/", f"{PROJECT}cost-control/settings/"
FORECASTS = f"{PROJECT}cost-control/snapshots/"
ID = "c0570000-0000-4000-8000-{:012}"
APART = ID.format(9000)
POSITION, OTHER_LINE = ID.format(700), ID.format(299)
#: Rows that only the removals touch.
OWN_BUDGET, FAR_BUDGET, BOUND_BUDGET, OWN_SNAP, FAR_SNAP = (ID.format(i) for i in range(800, 805))
DRAFT_SNAP, FROZEN_SNAP, FAR_FORECAST, FREE_ACCOUNT, FREE_LINE, BUSY_LINE = (ID.format(i) for i in range(805, 811))
BUSY_ACCOUNT = ID.format(100)
MONTH_SNAP = ID.format(811)
START = datetime(2026, 3, 1, tzinfo=UTC)

TABLES = [
    "oe_costmodel_company_account", "oe_costmodel_cash_flow", "oe_costmodel_snapshot",
    "oe_costmodel_control_account", "oe_costmodel_cost_line", "oe_costmodel_forecast_override",
    "oe_costmodel_forecast_method", "oe_costmodel_code_list", "oe_costmodel_forecast_snapshot",
    "oe_costmodel_cost_control_settings",
    "oe_costmodel_forecast_method", "oe_costmodel_code_list", "oe_costmodel_budget_line",
    "oe_costmodel_forecast_snapshot",
]  # fmt: skip


def of(path: str, project: str = "shared") -> str:
    return path.replace("{project_id}", f"{{{project}}}")


async def seed(world: World) -> None:
    for at, (code, title, active) in enumerate(
        (
            ("300", "Bauwerk", True),
            ("1000", "", True),
            ("200", "retired", False),
            ("a10", "Außenanlagen", True),
        )
    ):
        await world.add(
            "oe_costmodel_company_account",
            id=ID.format(1 + at),
            code=code,
            title=title,
            is_active=active,
        )


async def snapshot(world: World, **values: Any) -> None:
    """A snapshot with a number in every figure: the list and a change answer nothing for an empty one."""
    figures = (
        "planned_cost",
        "earned_value",
        "actual_cost",
        "forecast_eac",
        "spi",
        "cpi",
    )
    await world.fill("oe_costmodel_snapshot", **dict.fromkeys(figures, "0") | values)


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
            ("2026-02", "10.625", "9.999", "9.5"), ("2026-01", "5", "4", "0.005"),
        ):  # fmt: skip
            named = {"id": MONTH_SNAP} if (project, period) == (APART, "2026-02") else {}
            await snapshot(world, project_id=project, period=period, planned_cost=planned, earned_value=earned,
                actual_cost=actual, **named,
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
        "oe_costmodel_control_account",
        id=ID.format(199),
        project_id=foreign,
        code="1",
        name="fremd",
        status="open",
    )
    for at, (code, text, account, position, state, amounts) in enumerate(
        (
            (
                "B_1",
                "Beton 100% C30",
                100,
                POSITION,
                "active",
                ("12.50", "99.999", "1249.99"),
            ),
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
    await world.fill(
        "oe_costmodel_cost_line",
        id=OTHER_LINE,
        project_id=foreign,
        code="F",
        description="Beton",
    )
    for project, line in ((APART, ID.format(200)), (foreign, OTHER_LINE)):
        for closed in (START, None):
            await world.fill(
                "oe_costmodel_forecast_override", project_id=project, cost_line_id=line, amount=Decimal("10"),
                reason="Nachtrag", closed_at=closed,
            )  # fmt: skip
        await world.fill(
            "oe_costmodel_forecast_method",
            project_id=project,
            cost_line_id=line,
            method="manual",
        )
        for key in ("eigen", "din276"):
            await world.fill("oe_costmodel_code_list", project_id=project, key=key, name=key)
    await stored(world, foreign)
    await in_every_project(world)


async def in_every_project(world: World) -> None:
    """A cost line with its choices, an account, a snapshot and a code list for every project of the general cases."""
    names = ("line_id", "control_account", "snapshot_id", "key")
    held = {
        "shared": (ID.format(200), ID.format(100), MONTH_SNAP, "eigen"),
        "foreign": (OTHER_LINE, ID.format(199), FAR_SNAP, "eigen"),
    }
    for at, name in enumerate(("own", "company", "archived")):
        project = world.projects[name]
        line, account, month, choice, method, code_list = (ID.format(820 + at * 10 + i) for i in range(6))
        held[name] = (line, account, month, "eigen")
        await world.fill(
            "oe_costmodel_cost_line",
            id=line,
            project_id=project,
            code="K",
            description="Kosten",
        )
        await world.fill(
            "oe_costmodel_control_account",
            id=account,
            project_id=project,
            code="K",
            name="Konto",
            status="open",
        )
        await snapshot(world, id=month, project_id=project, period="2025-11")
        await world.fill(
            "oe_costmodel_forecast_override", id=choice, project_id=project, cost_line_id=line, amount=Decimal("10"),
            reason="Nachtrag", closed_at=None,
        )  # fmt: skip
        await world.fill(
            "oe_costmodel_forecast_method",
            id=method,
            project_id=project,
            cost_line_id=line,
            method="manual",
        )
        await world.fill(
            "oe_costmodel_code_list",
            id=code_list,
            project_id=project,
            key="eigen",
            name="eigen",
        )
    await planned_rows(world)
    for name, values in held.items():
        world.objects.update({f"{key}_{name}": value for key, value in zip(names, values, strict=True)})
        world.objects[f"account_id_{name}"] = ID.format(1)
    for at, (period, planned, earned, actual) in enumerate(
        (("2026-02", "10.625", "9.999", "n/a"), ("2026-01", "5", "", "0.005"))
    ):
        await snapshot(world, id=ID.format(850 + at), project_id=world.projects["mine"], period=period,
            planned_cost=planned, earned_value=earned, actual_cost=actual,
        )  # fmt: skip


async def stored(world: World, project: str) -> None:
    for period, planned, eac in (
        ("2027-01", "1234.50", "0"),
        ("2027-02", "-7", "100.25"),
        ("2027-03", "1e3", "3"),
    ):
        await snapshot(world, project_id=project, period=period, planned_cost=planned, earned_value="0.001",
            actual_cost="12", forecast_eac=eac, spi="0.95", cpi="1", notes="Stand März",
            metadata=json.dumps({"by": "seed", "n": 2}), created_at=START,
        )  # fmt: skip
    await world.fill(
        "oe_costmodel_cost_control_settings", project_id=project, forecast_method="maximum",
        evidence_threshold_amount=Decimal("500"), evidence_threshold_pct=None, updated_by=ID.format(1),
    )  # fmt: skip
    kept = (
        ("2026-01-31", "draft", {}, {}),
        ("2026-02-28", "frozen", {"budget": "1000.00", "eac": "1e3"}, {"forecast_method": "evm_cpi"}),
        (
            "2026-03-31", "approved", {"budget": "0"},
            {"forecast_method": "gone", "threshold_amount": "250.50", "threshold_pct": ""},
        ),
    )  # fmt: skip
    for at, (taken, status, totals, meta) in enumerate(kept):
        await world.fill(
            "oe_costmodel_forecast_snapshot", project_id=project, taken_on=taken, stage="forecast", status=status,
            totals=json.dumps(totals), meta=json.dumps(meta), label=f"Stand {at}", created_at=START,
            frozen_at=None if status == "draft" else START, frozen_by=None if status == "draft" else ID.format(1),
        )  # fmt: skip

    await removal_rows(world)


async def removal_rows(world: World) -> None:
    own, far = world.projects["shared"], world.projects["foreign"]
    for key, project in ((FREE_LINE, own), (BUSY_LINE, own)):
        await world.fill(
            "oe_costmodel_cost_line",
            id=key,
            project_id=project,
            code=key[-3:],
            description="frei",
        )
    await world.fill(
        "oe_costmodel_control_account",
        id=FREE_ACCOUNT,
        project_id=own,
        code="frei",
        name="frei",
        status="open",
    )
    for key, project, line in (
        (OWN_BUDGET, own, None),
        (FAR_BUDGET, far, None),
        (BOUND_BUDGET, own, BUSY_LINE),
    ):
        await world.fill(
            "oe_costmodel_budget_line", id=key, project_id=project, category="material", cost_line_id=line,
            **dict.fromkeys(("planned_amount", "committed_amount", "actual_amount", "forecast_amount"), "0"),
        )  # fmt: skip
    for key, project in ((OWN_SNAP, own), (FAR_SNAP, far)):
        await snapshot(world, id=key, project_id=project, period="2025-12")
    for key, project, state in (
        (DRAFT_SNAP, own, "draft"),
        (FROZEN_SNAP, own, "frozen"),
        (FAR_FORECAST, far, "draft"),
    ):
        taken = "2026-12-31" if project == far else "2026-01-31"
        await world.fill(
            "oe_costmodel_forecast_snapshot",
            id=key,
            project_id=project,
            taken_on=taken,
            status=state,
        )


async def leave(world: World) -> None:
    # The tables of other modules are cleared row by row, not by project.
    tables = [table for table in TABLES[1:] if table.startswith("oe_costmodel_")]
    for table in reversed(tables):
        await world.db.execute(f"DELETE FROM {table} WHERE project_id = $1", world.projects["foreign"])  # noqa: S608
        await world.db.execute(
            f"DELETE FROM {table} WHERE id = ANY($1)",
            [ID.format(i) for i in range(800, 860)],
        )
    await world.clear_apart(APART, *reversed(tables))


def codes(*wanted: str) -> Callable[[Any], bool]:
    return lambda body: [row["code"] for row in body] == list(wanted)


EMPTY = [
    Case(
        "no company account",
        COMPANY,
        check=lambda body: body == {"items": [], "total": 0},
    ),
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
    Case(
        "every company account",
        f"{COMPANY}?include_inactive=true",
        check=lambda body: body["total"] == 4,
    ),
    Case("company accounts for somebody without projects", COMPANY, who="stranger"),
    Case(
        "the cash flow",
        of(FLOW),
        check=lambda body: [row["inflow"] for row in body["periods"]] == [7, -0.38, 100.12],
    ),
    Case(
        "the curve",
        of(CURVE),
        check=lambda body: [row["planned"] for row in body["periods"]] == [5, 10.62],
    ),
    Case(
        "the curve with amounts that are no numbers",
        of(CURVE, "mine"),
        check=lambda body: [row["planned"] for row in body["periods"]] == [5, 10.62],
    ),
    Case(
        "accounts as a tree",
        of(ACCOUNTS),
        check=codes("9", "2.9", "2.9.A2", "2.9.a10", "x", "01", "2.9.B", "2.10", "6", "7"),
    ),
    Case(
        "cost lines",
        of(LINES),
        check=lambda body: {row["code"] for row in body} == {"A", "B_1", "BX1"},
    ),
    *[
        Case(
            f"cost lines {query}",
            of(LINES) + query,
            check=lambda body, wanted=wanted: found(body, wanted),
        )
        for query, wanted in FOUND.items()
    ],
    Case(
        "a page of cost lines",
        f"{of(LINES)}?offset=1&limit=1",
        check=lambda body: len(body) == 1,
    ),
    *[
        Case(f"cost lines {query}", of(LINES) + query, expect=422, by="python")
        for query in (
            "?search=",
            "?limit=201",
            "?offset=-1",
            "?boq_position_id=x",
            "?linked_to_position=perhaps",
        )
    ],
    *[
        Case(
            f"{path} of a project {who} may not open",
            of(path, project),
            who=who,
            expect=404,
        )
        for path in (FLOW, CURVE, ACCOUNTS, LINES)
        for who, project in (("ann", "foreign"), ("stranger", "shared"))
    ],
    Case("the owner's own cost lines", of(LINES, "foreign"), who="ben", check=codes("F")),
    Case(
        "snapshots of a range",
        f"{of(SNAPSHOTS, 'foreign')}?period_from=2027-01",
        who="ben",
    ),
    Case(
        "a page of snapshots",
        f"{of(SNAPSHOTS, 'foreign')}?period_from=2027&period_to=2027-12&offset=1&limit=1",
        who="ben",
        check=lambda body: [row["period"] for row in body] == ["2027-02"],
    ),
    Case("snapshots, too many", f"{of(SNAPSHOTS)}?limit=101", expect=422, by="python"),
    Case("snapshots of someone else", of(SNAPSHOTS, "foreign"), expect=404),
    Case("settings never stored", of(SETTINGS), check=lambda body: body["is_default"]),
    Case(
        "stored settings",
        of(SETTINGS, "foreign"),
        who="ben",
        check=lambda body: not body["is_default"],
    ),
    Case("settings of someone else", of(SETTINGS, "foreign"), expect=404),
    Case(
        "saved forecasts",
        of(FORECASTS, "foreign"),
        who="ben",
        check=lambda body: body["total"] == 4,
    ),
    Case(
        "a page of saved forecasts",
        f"{of(FORECASTS, 'foreign')}?offset=1&limit=1",
        who="ben",
        check=lambda body: body["items"][0]["taken_on"] == "2026-02-28",
    ),
    Case("saved forecasts, none", of(FORECASTS)),
    Case(
        "saved forecasts, too many",
        f"{of(FORECASTS)}?limit=1001",
        expect=422,
        by="python",
    ),
    Case("saved forecasts of someone else", of(FORECASTS, "foreign"), expect=404),
]


def found(body: Any, wanted: tuple[str, ...]) -> bool:
    return {row["code"] for row in body} == set(wanted)


LINE = "/api/v1/costmodel/spine/lines/"
ACCOUNT = "/api/v1/costmodel/spine/accounts/"
CONTROL = "/api/v1/costmodel/cost-control/lines/"
LISTS = f"{PROJECT}code-lists/"
ONE_LINE, ONE_ACCOUNT = f"{LINE}{ID.format(200)}", f"{ACCOUNT}{ID.format(100)}"
RECORDS = {
    f"PATCH {LINE}{{line_id}}": True,
    f"PATCH {ACCOUNT}{{account_id}}": "control_account",
    f"DELETE {CONTROL}{{line_id}}/forecast/": True,
    f"DELETE {CONTROL}{{line_id}}/method/": True,
    f"PUT {CONTROL}{{line_id}}/method/": True,
    f"PUT {CONTROL}{{line_id}}/forecast/": True,
    "PATCH /api/v1/costmodel/5d/snapshots/{snapshot_id}": True,
}
BASE = {
    f"PATCH {LINE}{{line_id}}": ONE_LINE,
    f"PATCH {ACCOUNT}{{account_id}}": ONE_ACCOUNT,
    f"DELETE {CONTROL}{{line_id}}/forecast/": f"{CONTROL}{ID.format(200)}/forecast/",
    f"DELETE {CONTROL}{{line_id}}/method/": f"{CONTROL}{ID.format(200)}/method/",
    f"DELETE {LISTS}{{key}}/": of(LISTS) + "eigen/",
    f"PATCH {COMPANY}{{account_id}}": f"{COMPANY}{ID.format(1)}",
    f"PUT {SETTINGS}": of(SETTINGS),
    f"PUT {CONTROL}{{line_id}}/method/": f"{CONTROL}{ID.format(200)}/method/",
    f"PUT {CONTROL}{{line_id}}/forecast/": f"{CONTROL}{ID.format(200)}/forecast/",
    "PATCH /api/v1/costmodel/5d/snapshots/{snapshot_id}": f"{API}5d/snapshots/{OWN_SNAP}",
}
BODY = {
    f"PATCH {LINE}{{line_id}}": {"code": "N"},
    f"PATCH {ACCOUNT}{{account_id}}": {"name": "neu"},
}
BODY |= {
    f"POST {COMPANY}": {"code": "700", "title": "Neu"},
    f"PATCH {COMPANY}{{account_id}}": {"title": "neu"},
    f"PUT {SETTINGS}": {"forecast_method": "manual"},
    f"PUT {CONTROL}{{line_id}}/method/": {"method": "maximum"},
    f"PUT {CONTROL}{{line_id}}/forecast/": {"amount": "12.50", "reason": "Nachtrag"},
    "PATCH /api/v1/costmodel/5d/snapshots/{snapshot_id}": {"notes": "neu"},
}
GERMAN = {"Accept-Language": "de"}


def line(name: str, body: dict[str, Any], expect: int = 200, path: str = ONE_LINE, **how: Any) -> Case:
    how.setdefault("leaves", {"UPDATE oe_costmodel_cost_line": 1} if expect == 200 else {})
    return Case(f"line: {name}", path, method="PATCH", body=body, expect=expect, **how)


def account(name: str, body: dict[str, Any], expect: int = 200, rows: int = 1, **how: Any) -> Case:
    path = how.pop("path", ONE_ACCOUNT)
    how.setdefault("leaves", {"UPDATE oe_costmodel_control_account": rows} if expect == 200 else {})
    return Case(f"account: {name}", path, method="PATCH", body=body, expect=expect, **how)


def drop(
    name: str,
    path: str,
    table: str,
    expect: int = 204,
    kind: str = "DELETE",
    **how: Any,
) -> Case:
    how.setdefault("leaves", {f"{kind} oe_costmodel_{table}": 1} if expect == 204 else {})
    return Case(f"remove: {name}", path, method="DELETE", expect=expect, **how)


_EVERY_LINE = {
    "code": " N-1 ",
    "description": "Wand Ü",
    "unit": None,
    "source": "manual",
    "boq_position_id": None,
    "boq_id": ID.format(701),
    "control_account_id": ID.format(101),
    "estimate_quantity": "1.50",
    "estimate_unit_rate": 0.1,
    "estimate_amount": "123456789012.1234567",
    "currency": "CHF",
    "status": "closed",
    "metadata": {"z": 1, "k": None},
}

CASES += [
    line("every field", _EVERY_LINE),
    line("its own code", {"code": "B_1"}),
    line("nothing sent", {}, leaves={}),
    line("no account", {"control_account_id": None}),
    line("a taken code", {"code": "A"}, 409),
    line("a taken code, German", {"code": "A"}, 409, headers=GERMAN),
    line("an account of another project", {"control_account_id": ID.format(199)}, 400),
    line("an unknown account", {"control_account_id": ID.format(555)}, 400),
    line("a code that is null", {"code": None}, 0, by="python", leaves={}),
    line("an amount that is null", {"estimate_amount": None}, 0, by="python", leaves={}),
    line("an amount too large", {"estimate_amount": "1" + "0" * 22}, 422, by="python"),
    line("no number", {"estimate_quantity": "n/a"}, 422, by="python"),
    line(
        "changed twice",
        {"status": "x"},
        again=200,
        leaves={"UPDATE oe_costmodel_cost_line": 2},
    ),
    line("unknown", {}, 404, f"{LINE}{ID.format(555)}"),
    line("of a project of someone else", {}, 404, f"{LINE}{OTHER_LINE}"),
    line("by a viewer", {"status": "x"}, 403, who="viewer", by="python"),
    account(
        "every field",
        {
            "code": " 2.11 ",
            "name": "Neu",
            "title": " Nord ",
            "status": "closed",
            "classification_standard": "nrm",
            "sort_order": -3,
            "own_amount": "7.5",
            "is_leaf_postable": False,
            "metadata": {"c": 1},
        },
    ),  # fmt: skip
    account(
        "a whole amount",
        {"own_amount": 5},
        check=lambda body: body["own_amount"] == "5",
    ),
    account(
        "nulls that are dropped",
        {"own_amount": None, "is_leaf_postable": None},
        leaves={},
    ),
    account("nothing sent", {}, leaves={}),
    account("under another", {"parent_id": ID.format(101)}, rows=2),
    account("to the top", {"parent_id": None}, path=f"{ACCOUNT}{ID.format(103)}", rows=2),
    account(
        "the same parent",
        {"parent_id": ID.format(101)},
        path=f"{ACCOUNT}{ID.format(103)}",
    ),
    account("its own parent", {"parent_id": ID.format(100)}, 400),
    account(
        "a parent below it",
        {"parent_id": ID.format(106)},
        400,
        path=f"{ACCOUNT}{ID.format(101)}",
    ),
    account("a parent of another project", {"parent_id": ID.format(199)}, 400),
    account("a taken code", {"code": "9"}, 409),
    account("three places", {"own_amount": "1.005"}, 422, by="python"),
    account("too large", {"own_amount": "10000000000000000"}, 422, by="python"),
    account("a name that is null", {"name": None}, 0, by="python", leaves={}),
    account(
        "changed twice",
        {"name": "x"},
        again=200,
        leaves={"UPDATE oe_costmodel_control_account": 2},
    ),
    account("unknown", {}, 404, path=f"{ACCOUNT}{ID.format(555)}"),
    account("of a project of someone else", {}, 404, path=f"{ACCOUNT}{ID.format(199)}"),
    account("by a viewer", {}, 403, who="viewer", by="python"),
    drop("a code list", of(LISTS) + "eigen/", "code_list", who="manager"),
    drop("a list in use", of(LISTS) + "din276/", "code_list", 409, who="manager"),
    drop("an unknown list", of(LISTS) + "nothing/", "code_list", 404, who="manager"),
    drop(
        "a list of a project of someone else",
        of(LISTS, "foreign") + "eigen/",
        "code_list",
        404,
        who="manager",
    ),
    drop(
        "a list by a viewer",
        of(LISTS) + "eigen/",
        "code_list",
        403,
        who="viewer",
        by="python",
    ),
    drop("a list twice", of(LISTS) + "eigen/", "code_list", who="manager", again=404),
    *(
        case
        for tail, table, kind in (
            ("forecast", "forecast_override", "UPDATE"),
            ("method", "forecast_method", "DELETE"),
        )
        for by in ("rust" if tail == "forecast" else "python",)
        for case in (
            drop(f"a {tail}", f"{CONTROL}{ID.format(200)}/{tail}/", table, kind=kind),
            drop(
                f"a {tail} twice",
                f"{CONTROL}{ID.format(200)}/{tail}/",
                table,
                kind=kind,
                again=404,
            ),
            drop(f"no {tail}", f"{CONTROL}{ID.format(201)}/{tail}/", table, 404, by=by),
            drop(
                f"a {tail} of an unknown line",
                f"{CONTROL}{ID.format(555)}/{tail}/",
                table,
                404,
            ),
            drop(
                f"a {tail} of someone else",
                f"{CONTROL}{OTHER_LINE}/{tail}/",
                table,
                404,
            ),
            drop(
                f"a {tail} by a viewer",
                f"{CONTROL}{ID.format(200)}/{tail}/",
                table,
                403,
                who="viewer",
                by="python",
            ),
        )
    ),
]


async def priced(world: World) -> None:
    """Bills with rows, made late and outside the project other modules count."""
    if "priced_boq" in world.objects:
        return
    of = world.projects["company"]
    bills = (
        ("priced_boq", "draft"),
        ("priced_more", "final"),
        ("priced_old", "archived"),
    )
    for name, status in bills:
        world.objects[name] = await world.fill("oe_boq_boq", project_id=of, name=name, status=status)
        rows = (
            ("m3", "3.3", "0.1", "0.33", "{}"),
            ("m", "1234567.89", "0.07", "86419.76", "{}"),
            ("", "0", "0", "500", "{}"),
            ("pcs", "2", "9.99", "19.98", json.dumps({"gaeb_provis": "WithoutTotal"})),
            ("h", "", "tbd", "12.005", "{}"),
        )
        for at, (unit, quantity, rate, total, metadata) in enumerate(rows):
            await world.fill(
                "oe_boq_position", boq_id=world.objects[name], ordinal=str(at), unit=unit, quantity=quantity,
                unit_rate=rate, total=total, sort_order=at, metadata=metadata,
            )  # fmt: skip


VARIANCE = f"{API}variance/?project_id="
CASES += [
    Case(
        "variance of no bill",
        VARIANCE + "{shared}",
        check=lambda body: body["budget"] == "0",
    ),
    Case(
        "variance of two bills",
        VARIANCE + "{company}",
        who="admin",
        before=priced,
        check=lambda body: body["current"] > body["variance_pct"],
    ),
    Case("variance of a project of someone else", VARIANCE + "{foreign}", expect=404),
    Case("variance without a project", f"{API}variance/", expect=422, by="python"),
]


def deliveries(events: int) -> dict[str, int]:
    """What the webhook of every event leaves. Rows the dashboard counts are followed by an event of its own."""
    return {f"{kind} oe_integrations_delivery": events for kind in ("INSERT", "UPDATE")} if events else {}


def removal(name: str, path: str, expect: int = 204, table: str = "", heard: int = 1, **how: Any) -> Case:
    how.setdefault("by", "rust" if expect == 204 else "python")
    how.setdefault(
        "leaves",
        {f"DELETE oe_costmodel_{table}": 1} | deliveries(heard) if table else {},
    )
    return Case(name, f"/api/v1/costmodel/{path}", method="DELETE", expect=expect, **how)


CASES += [
    # The removal and the figures of the dashboard it asks for.
    removal(
        "delete a budget line",
        f"5d/budget-lines/{OWN_BUDGET}",
        table="budget_line",
        heard=2,
        again=404,
    ),
    removal(
        "delete a budget line at once",
        f"5d/budget-lines/{OWN_BUDGET}",
        together=3,
        statuses=(204, 404),
        python_repeats=True,
        leaves={
            "DELETE oe_costmodel_budget_line": 1,
            "INSERT oe_integrations_delivery": 2,
        },
    ),  # fmt: skip
    removal("delete a foreign budget line", f"5d/budget-lines/{FAR_BUDGET}", 404, by="rust"),
    removal(
        "delete a budget line by a viewer",
        f"5d/budget-lines/{OWN_BUDGET}",
        403,
        who="viewer",
    ),
    removal(
        "delete a snapshot",
        f"projects/{{shared}}/5d/snapshots/{MONTH_SNAP}",
        table="snapshot",
        heard=2,
        again=404,
    ),
    removal(
        "delete a snapshot of another project",
        f"projects/{{shared}}/5d/snapshots/{FAR_SNAP}",
        404,
        by="rust",
    ),
    removal(
        "delete an unknown snapshot",
        f"projects/{{shared}}/5d/snapshots/{ID.format(999)}",
        404,
        by="rust",
    ),
    removal(
        "delete a free account",
        f"spine/accounts/{FREE_ACCOUNT}",
        table="control_account",
        again=404,
    ),
    removal("delete an account with lines", f"spine/accounts/{BUSY_ACCOUNT}", 409, by="rust"),
    removal(
        "delete an account with lines, German",
        f"spine/accounts/{BUSY_ACCOUNT}",
        409,
        who="manager",
        by="rust",
        headers=GERMAN,
    ),
    removal("delete a foreign account", f"spine/accounts/{ID.format(199)}", 404, by="rust"),
    removal(
        "delete a free cost line",
        f"spine/lines/{FREE_LINE}",
        table="cost_line",
        again=404,
    ),
    removal("delete a linked cost line", f"spine/lines/{BUSY_LINE}", 409),
    removal(
        "delete a forecast draft",
        f"cost-control/snapshots/{DRAFT_SNAP}/",
        table="forecast_snapshot",
        heard=0,
        again=404,
    ),
    removal("delete a frozen forecast", f"cost-control/snapshots/{FROZEN_SNAP}/", 409),
    removal(
        "delete a frozen forecast, German",
        f"cost-control/snapshots/{FROZEN_SNAP}/",
        409,
        headers=GERMAN,
    ),
    removal(
        "delete a foreign forecast",
        f"cost-control/snapshots/{FAR_FORECAST}/",
        404,
        by="rust",
    ),
]


# ── budget lines ──

HAND_BUDGET, DOC_BUDGET, FOREIGN_BUDGET = (ID.format(i) for i in range(880, 883))
BUDGET_AT = "/api/v1/costmodel/5d/budget-lines/"
NEW_BUDGET = "/api/v1/costmodel/projects/{shared}/5d/budget-lines/"
_EVERY = {
    "category": " Labour ",
    "description": "Los 1",
    "planned_amount": "1500.50",
    "committed_amount": 200,
    "actual_amount": "0",
    "forecast_amount": 1600.25,
    "period_start": "2026-03-01",
    "period_end": "2026-04-30",
    "currency": "EUR",
    "metadata": {"z": 1, "a": 2},
}


async def planned_rows(world: World) -> None:
    """A dated budget line in every project, for the cash flow made from it."""
    projects = [
        APART,
        *(world.projects[name] for name in ("own", "company", "foreign", "archived")),
    ]
    for at, project in enumerate(projects):
        await world.fill(
            "oe_costmodel_budget_line", id=ID.format(840 + at), project_id=project, category="labour",
            planned_amount="100", committed_amount="0", actual_amount="0", forecast_amount="0",
            period_start="2026-01-10", period_end="2026-03-20",
        )  # fmt: skip


async def budget_rows(world: World) -> None:
    for key, project, cost_line in (
        (HAND_BUDGET, "shared", None),
        (DOC_BUDGET, "shared", BUSY_LINE),
        (FOREIGN_BUDGET, "foreign", None),
    ):
        await world.add(
            "oe_costmodel_budget_line",
            id=key,
            project_id=world.projects[project],
            cost_line_id=cost_line,
            category="material",
            description="alt",
            planned_amount="100",
            committed_amount="10.5",
            actual_amount="0",
            forecast_amount="120",
            currency="",
            overrun_alert_threshold_pct="0",
            metadata='{"keep": 1, "b": 2}',
        )


_seed_before_budgets = seed


async def seed(world: World) -> None:  # noqa: F811
    await _seed_before_budgets(world)
    await budget_rows(world)


def budget(name: str, method: str, path: str, body: Any, expect: int = 200, **how: Any) -> Case:
    rows = {"POST": "INSERT", "PATCH": "UPDATE"}[method]
    how.setdefault(
        "leaves",
        {f"{rows} oe_costmodel_budget_line": 1} | deliveries(2) if expect < 300 else {},
    )
    return Case(name, path, method=method, body=body, expect=expect, **how)


_HAND = BUDGET_AT + HAND_BUDGET
_ARM = _HAND + "/overrun-alert-threshold"

CASES += [
    budget("a budget line, every field", "POST", NEW_BUDGET, _EVERY, 201),
    budget("a budget line, defaults", "POST", NEW_BUDGET, {"category": "steel"}, 201),
    budget(
        "a budget line, no category",
        "POST",
        NEW_BUDGET,
        {"description": "x"},
        422,
        by="python",
    ),
    budget(
        "a budget line, an amount that is null",
        "POST",
        NEW_BUDGET,
        {"category": "a", "planned_amount": None},
        422,
        by="python",
    ),
    budget(
        "a budget line in a foreign project",
        "POST",
        NEW_BUDGET.replace("shared", "foreign"),
        {"category": "a"},
        404,
    ),
    budget(
        "a budget line by a viewer",
        "POST",
        NEW_BUDGET,
        {"category": "a"},
        403,
        who="viewer",
    ),
    budget(
        "a budget line twice",
        "POST",
        NEW_BUDGET,
        {"category": "a"},
        201,
        again=201,
        leaves={"INSERT oe_costmodel_budget_line": 2} | deliveries(4),
    ),
    budget("change a budget line", "PATCH", _HAND, _EVERY),
    budget("change to nothing", "PATCH", _HAND, {}, leaves={}),
    budget(
        "clear the period",
        "PATCH",
        _HAND,
        {"period_start": None, "boq_position_id": None},
    ),
    budget(
        "committed on a cost line",
        "PATCH",
        BUDGET_AT + DOC_BUDGET,
        {"committed_amount": "5"},
        0,
        by="python",
        leaves=None,
    ),
    budget(
        "description on a cost line",
        "PATCH",
        BUDGET_AT + DOC_BUDGET,
        {"description": "neu"},
    ),
    budget(
        "an amount of null",
        "PATCH",
        _HAND,
        {"actual_amount": None},
        0,
        by="python",
        leaves=None,
    ),
    budget(
        "change a foreign budget line",
        "PATCH",
        BUDGET_AT + FOREIGN_BUDGET,
        {"description": "x"},
        404,
    ),
    budget(
        "change an unknown budget line",
        "PATCH",
        BUDGET_AT + ID.format(999),
        {"description": "x"},
        404,
    ),
    budget(
        "change a budget line by a viewer",
        "PATCH",
        _HAND,
        {"description": "x"},
        403,
        who="viewer",
    ),
    budget(
        "change a budget line at once",
        "PATCH",
        _HAND,
        {"description": "x"},
        together=3,
        leaves={
            "UPDATE oe_costmodel_budget_line": 1,
            "INSERT oe_integrations_delivery": 6,
        },
    ),
    budget("arm the alert", "PATCH", _ARM + "?threshold=12.50", None),
    budget("disarm the alert", "PATCH", _ARM + "?threshold=0", None),
    budget(
        "an alert over a hundred",
        "PATCH",
        _ARM + "?threshold=101",
        None,
        422,
        by="python",
    ),
    budget("an alert without a threshold", "PATCH", _ARM, None, 422, by="python"),
    budget(
        "an alert on a foreign line",
        "PATCH",
        BUDGET_AT + FOREIGN_BUDGET + "/overrun-alert-threshold?threshold=5",
        None,
        404,
    ),
    budget("an alert by a viewer", "PATCH", _ARM + "?threshold=5", None, 403, who="viewer"),
]

BODY |= {
    "POST /api/v1/costmodel/projects/{project_id}/5d/budget-lines/": {"category": "material"},
    "PATCH /api/v1/costmodel/5d/budget-lines/{line_id}": {"description": "neu"},
}
BASE |= {
    "PATCH /api/v1/costmodel/5d/budget-lines/{line_id}": _HAND,
    "PATCH /api/v1/costmodel/5d/budget-lines/{line_id}/overrun-alert-threshold": _ARM + "?threshold=5",
}


_P = "/api/v1/costmodel/projects/{shared}/"
_FOREIGN_P = "/api/v1/costmodel/projects/{foreign}/"
_SNAP, _FLOW = "5d/snapshots/", "5d/generate-cash-flow/"
_SPINE_A, _SPINE_L = "spine/accounts/", "spine/lines/"
_USE = _SPINE_A + "from-company/" + ID.format(1) + "/"


def made(name: str, path: str, body: Any, table: str = "", expect: int = 201, **how: Any) -> Case:
    if table:
        heard = 2 if table == "snapshot" else 1
        how.setdefault(
            "leaves",
            {f"INSERT oe_costmodel_{table}": 1} | deliveries(heard) if expect < 300 else {},
        )
    return Case(name, _P + path, method="POST", body=body, expect=expect, **how)


_MONTH = {
    "period": "2031-01", "planned_cost": "1000.50", "earned_value": "333.3", "actual_cost": "700",
    "forecast_eac": 1100.5, "spi": 0.95, "cpi": 1.05, "notes": " n ", "metadata": {"z": 1, "a": 2},
}  # fmt: skip
CASES += [
    made("a snapshot, every field", _SNAP, _MONTH, "snapshot"),
    made("a snapshot, indices worked out", _SNAP, {"period": "2031-02", "planned_cost": 3, "earned_value": 1, "actual_cost": 7}, "snapshot"),
    made("a snapshot, defaults", _SNAP, {"period": "2031-03"}, "snapshot"),
    made("a snapshot of a period that is taken", _SNAP, {"period": "2031-04"}, "snapshot", again=409),
    made("a snapshot with a period of words", _SNAP, {"period": "January"}, "snapshot", 422, by="python"),
    Case(
        "a snapshot in a foreign project", _FOREIGN_P + _SNAP, method="POST", body={"period": "2031-01"}, expect=404, leaves={}
    ),
    made("a snapshot by a viewer", _SNAP, {"period": "2031-01"}, "snapshot", 403, who="viewer"),
    made("cash flow from the budget", _FLOW, None),
    made("cash flow by a viewer", _FLOW, None, expect=403, who="viewer", leaves={}),
    Case("cash flow without a budget", "/api/v1/costmodel/projects/{mine}/" + _FLOW, method="POST", expect=404, leaves={}),
    Case("cash flow of a foreign project", _FOREIGN_P + _FLOW, method="POST", expect=404, leaves={}),
    made("a control account, every field", _SPINE_A, {
        "code": " Z-9 ", "title": "Rohbau", "classification_standard": "din276", "status": "closed",
        "sort_order": 4, "own_amount": "12.5", "is_leaf_postable": False, "metadata": {"z": 1, "a": 2},
    }, "control_account"),
    made("a control account, the code as name", _SPINE_A, {"code": "Z-10"}, "control_account"),
    made("a control account twice", _SPINE_A, {"code": "Z-11"}, "control_account", again=409),
    made("a control account under an unknown one", _SPINE_A, {"code": "Z-12", "parent_id": ID.format(999)}, "control_account", 400, by="rust"),
    made("a control account with three places", _SPINE_A, {"code": "Z-13", "own_amount": "1.005"}, "control_account", 422, by="python"),
    made("a control account by a viewer", _SPINE_A, {"code": "Z-14"}, "control_account", 403, who="viewer"),
    made("a cost line, every field", _SPINE_L, {
        "code": "L-9", "description": " d ", "unit": "m2", "source": "boq", "estimate_quantity": "2.50",
        "estimate_unit_rate": "10", "estimate_amount": "25.000", "currency": "CHF", "status": "closed",
        "metadata": {"z": 1, "a": 2},
    }, "cost_line"),
    made("a cost line, the currency of the project", _SPINE_L, {"code": "L-10"}, "cost_line"),
    made("a cost line twice", _SPINE_L, {"code": "L-11"}, "cost_line", again=409),
    made("a cost line on an unknown account", _SPINE_L, {"code": "L-12", "control_account_id": ID.format(999)}, "cost_line", 400, by="rust"),
    made("a cost line by a viewer", _SPINE_L, {"code": "L-13"}, "cost_line", 403, who="viewer"),
    Case("a company account taken into a project", _P + _USE, method="POST", again=200,
         leaves={f"{verb} oe_costmodel_control_account": 1 for verb in ("INSERT", "UPDATE")} | deliveries(1)),
    Case("a company account that is retired", _P + _USE.replace(ID.format(1), ID.format(3)), method="POST", expect=409, by="python", leaves={}),
    Case("an unknown company account", _P + _USE.replace(ID.format(1), ID.format(999)), method="POST", expect=404, by="python", leaves={}),
    Case("a company account by a viewer", _P + _USE, method="POST", expect=403, who="viewer", leaves={}),
]  # fmt: skip

BODY |= {
    "POST /api/v1/costmodel/projects/{project_id}/5d/snapshots/": {"period": "2031-09"},
    "POST /api/v1/costmodel/projects/{project_id}/spine/accounts/": {"code": "Z-1"},
    "POST /api/v1/costmodel/projects/{project_id}/spine/lines/": {"code": "L-1"},
}
BASE |= {"POST /api/v1/costmodel/projects/{project_id}/spine/accounts/from-company/{account_id}/": _P + _USE}


def company(name: str, body: dict[str, Any], expect: int = 201, key: int = 0, **how: Any) -> Case:
    path = f"{COMPANY}{ID.format(key)}" if key else COMPANY
    verb = "UPDATE" if key else "INSERT"
    how.setdefault(
        "leaves",
        {f"{verb} oe_costmodel_company_account": 1} if expect in (200, 201) else {},
    )
    return Case(
        f"company account: {name}",
        path,
        method="PATCH" if key else "POST",
        body=body,
        expect=expect,
        **how,
    )


def put(name: str, path: str, body: dict[str, Any], expect: int = 200, **how: Any) -> Case:
    how.setdefault("leaves", {})
    return Case(name, path, method="PUT", body=body, expect=expect, **how)


def figures(name: str, body: dict[str, Any], expect: int = 200, key: str = OWN_SNAP, **how: Any) -> Case:
    how.setdefault("leaves", {"UPDATE oe_costmodel_snapshot": 1} if expect == 200 else {})
    path = f"{API}5d/snapshots/{key}"
    return Case(f"snapshot: {name}", path, method="PATCH", body=body, expect=expect, **how)


_SETTINGS, _FAR_SETTINGS = of(SETTINGS), of(SETTINGS, "foreign")
_NEW_SETTINGS = {"INSERT oe_costmodel_cost_control_settings": 1}
_EDIT_SETTINGS = {"UPDATE oe_costmodel_cost_control_settings": 1}
_METHOD, _FORECAST = (
    f"{CONTROL}{ID.format(200)}/method/",
    f"{CONTROL}{ID.format(200)}/forecast/",
)
_REPLACED = {
    "UPDATE oe_costmodel_forecast_override": 1,
    "UPDATE oe_costmodel_forecast_method": 1,
}
_FORECAST_SET = {
    "UPDATE oe_costmodel_forecast_override": 1, "INSERT oe_costmodel_forecast_override": 1,
    "DELETE oe_costmodel_forecast_method": 1,
}  # fmt: skip
_AMOUNT = {
    "amount": "1234.5",
    "reason": "  Angebot liegt vor  ",
    "document_ref": " A-7 ",
    "document_id": None,
}

CASES += [
    company("every field", {"code": " 700 ", "title": " Ausbau "}),
    company("only a code", {"code": "701"}),
    company("a code in use", {"code": "300"}, 409, by="python"),
    company(
        "a code in use, German",
        {"code": "300"},
        409,
        by="python",
        headers=GERMAN,
        who="manager",
    ),
    company("a blank code", {"code": "  "}, 422, by="python"),
    company("a title of null", {"code": "702", "title": None}, 422, by="python"),
    company("twice", {"code": "703"}, again=409),
    company("renamed at once", {"title": "x"}, 200, key=1, together=3),
    company("renamed and retired", {"title": " Neu ", "is_active": False}, 200, key=1),
    company("nothing sent", {}, 200, key=1, leaves={}),
    company("nulls", {"title": None, "is_active": None}, 200, key=1, leaves={}),
    company(
        "the same values",
        {"title": "Bauwerk", "is_active": True},
        200,
        key=1,
        leaves={},
    ),
    company("edit an unknown one", {"title": "x"}, 404, key=999, by="python"),
    company("no flag", {"is_active": "perhaps"}, 422, key=1, by="python"),
    put(
        "settings: first stored",
        _SETTINGS,
        {
            "forecast_method": "evm_cpi",
            "evidence_threshold_amount": "250.5",
            "evidence_threshold_pct": "7.25",
        },
        leaves=_NEW_SETTINGS,
    ),  # fmt: skip
    put("settings: defaults", _SETTINGS, {}, leaves=_NEW_SETTINGS),
    put(
        "settings: no percentage",
        _SETTINGS,
        {"evidence_threshold_pct": None},
        leaves=_NEW_SETTINGS,
    ),
    put(
        "settings: changed",
        _FAR_SETTINGS,
        {"forecast_method": "manual"},
        who="admin",
        leaves=_EDIT_SETTINGS,
    ),
    put(
        "settings: an unknown method",
        _SETTINGS,
        {"forecast_method": "gone"},
        422,
        by="python",
    ),
    put(
        "settings: three places",
        _SETTINGS,
        {"evidence_threshold_amount": "1.005"},
        422,
        by="python",
    ),
    put(
        "settings: below zero",
        _SETTINGS,
        {"evidence_threshold_amount": "-1"},
        422,
        by="python",
    ),
    put(
        "settings: over a thousand percent",
        _SETTINGS,
        {"evidence_threshold_pct": "1000.01"},
        422,
        by="python",
    ),
    put("settings: of someone else", _FAR_SETTINGS, {}, 404),
    put(
        "method: replaced",
        _METHOD,
        {"method": "evm_cpi", "comment": "  Stand  "},
        leaves=_REPLACED,
    ),
    put(
        "method: first choice",
        f"{CONTROL}{FREE_LINE}/method/",
        {"method": "maximum"},
        leaves={"INSERT oe_costmodel_forecast_method": 1},
    ),  # fmt: skip
    put("method: manual is not one", _METHOD, {"method": "manual"}, 422, by="python"),
    put("method: none sent", _METHOD, {}, 422, by="python"),
    put(
        "method: unknown line",
        f"{CONTROL}{ID.format(555)}/method/",
        {"method": "maximum"},
        404,
    ),
    put(
        "method: line of someone else",
        f"{CONTROL}{OTHER_LINE}/method/",
        {"method": "maximum"},
        404,
    ),
    put("forecast: every field", _FORECAST, _AMOUNT, leaves=_FORECAST_SET),
    put(
        "forecast: first one, below zero",
        f"{CONTROL}{FREE_LINE}/forecast/",
        {"amount": -5, "reason": "Gutschrift"},
        leaves={"INSERT oe_costmodel_forecast_override": 1},
    ),  # fmt: skip
    put(
        "forecast: an unknown document",
        _FORECAST,
        {**_AMOUNT, "document_id": ID.format(999)},
        409,
        by="python",
    ),
    put(
        "forecast: a reason too short",
        _FORECAST,
        {"amount": "1", "reason": "  a  "},
        422,
        by="python",
    ),
    put(
        "forecast: three places",
        _FORECAST,
        {"amount": "1.005", "reason": "Nachtrag"},
        422,
        by="python",
    ),
    put("forecast: no amount", _FORECAST, {"reason": "Nachtrag"}, 422, by="python"),
    put("forecast: unknown line", f"{CONTROL}{ID.format(555)}/forecast/", _AMOUNT, 404),
    put(
        "forecast: line of someone else",
        f"{CONTROL}{OTHER_LINE}/forecast/",
        _AMOUNT,
        404,
    ),
    figures(
        "every field",
        {
            "planned_cost": "1000.50",
            "earned_value": "1000",
            "actual_cost": 12,
            "forecast_eac": 99.5,
            "spi": 0.95,
            "cpi": "1",
            "notes": "  neu  ",
            "metadata": {"zz": 1, "a": [2]},
        },
    ),  # fmt: skip
    figures("a figure with an exponent", {"earned_value": "1e3"}, by="python"),
    figures("nothing sent", {}, leaves={}),
    figures(
        "changed twice",
        {"notes": "x"},
        again=200,
        leaves={"UPDATE oe_costmodel_snapshot": 2},
    ),
    figures("a figure of null", {"planned_cost": None}, 0, by="python", leaves={}),
    figures("a ratio too long", {"spi": 0.123456789012}, 0, by="python", leaves={}),
    figures("unknown", {"notes": "x"}, 404, ID.format(999)),
    figures("of a project of someone else", {"notes": "x"}, 404, FAR_SNAP),
]


# ── budget ledger ──

LEG_A, LEG_B = ID.format(900), ID.format(901)
DRAFT_T, SENT_T, DONE_T, FOREIGN_T = (ID.format(i) for i in range(902, 906))
DRAFT_M, SENT_M, DONE_M, FOREIGN_M = (ID.format(i) for i in range(906, 910))
TABLES += [
    "oe_costmodel_budget_transfer", "oe_costmodel_budget_modification", "oe_costmodel_budget_ledger_audit",
]  # fmt: skip


async def ledger_rows(world: World) -> None:
    """Two priced lines with entries in each state, in the company's project."""
    project = world.projects["company"]
    for at, (line, planned) in enumerate(((LEG_A, "1000"), (LEG_B, "500.5"))):
        await world.fill(
            "oe_costmodel_cost_line",
            id=line,
            project_id=project,
            code=f"L{'AB'[at]}",
            description="Los",
        )
        await world.fill(
            "oe_costmodel_budget_line", id=ID.format(910 + at), project_id=project, cost_line_id=line,
            category="material", planned_amount=planned, committed_amount="0", actual_amount="0",
            forecast_amount="0",
        )  # fmt: skip
    entries = (
        (DRAFT_T, DRAFT_M, "001", "draft", project),
        (SENT_T, SENT_M, "002", "submitted", project),
        (DONE_T, DONE_M, "003", "approved", project),
        (FOREIGN_T, FOREIGN_M, "001", "draft", world.projects["foreign"]),
    )
    for at, (transfer, change, number, status, owner) in enumerate(entries):
        when = START + timedelta(hours=at)
        await world.add(
            "oe_costmodel_budget_transfer", id=transfer, project_id=owner, code=f"BT-{number}", status=status,
            reason="Umbuchung", requested_by=world.people["ann"], decision_note="", created_at=when,
        )  # fmt: skip
        if owner == project:
            for side, (line, amount) in enumerate(((LEG_A, "-100"), (LEG_B, "100"))):
                await world.add(
                    "oe_costmodel_budget_transfer_leg", id=ID.format(920 + at * 2 + side), transfer_id=transfer,
                    cost_line_id=line, amount=Decimal(amount), created_at=when + timedelta(seconds=side),
                )  # fmt: skip
        await world.add(
            "oe_costmodel_budget_modification", id=change, project_id=owner, code=f"BM-{number}", status=status,
            cost_line_id=LEG_A if owner == project else OTHER_LINE, amount=Decimal("25.50"), reason="Nachtrag",
            approval_ref="P-1", requested_by=world.people["ann"], decision_note="", created_at=when,
        )  # fmt: skip
        await world.add(
            "oe_costmodel_budget_ledger_audit", id=ID.format(940 + at), project_id=owner, entity_kind="transfer",
            entity_id=transfer, action="create", from_status="", to_status="draft", actor=world.people["ann"],
            note="", created_at=when,
        )  # fmt: skip
    for at, name in enumerate(("own", "company", "foreign", "archived", "shared")):
        await ledger_entries(world, at, name)
    # An unknown project has nothing of its own: any id that names no row.
    for name in ("ledger_a", "ledger_b", "transfer_entry", "transfer_sent", "modification_entry", "modification_sent"):
        world.objects[f"{name}_unknown"] = ID.format(999)


async def ledger_entries(world: World, at: int, name: str) -> None:
    """A draft and a submitted entry of each kind in one project, on lines with budget to move."""
    project = world.projects[name]
    if name == "company":
        lines = [LEG_A, LEG_B]
    else:
        lines = [ID.format(950 + at * 2 + side) for side in (0, 1)]
        for side, line in enumerate(lines):
            await world.fill("oe_costmodel_cost_line", id=line, project_id=project, code=f"LX{side}", description="Los")
            await world.fill(
                "oe_costmodel_budget_line", id=ID.format(960 + at * 2 + side), project_id=project,
                cost_line_id=line, category="material", planned_amount="1000", committed_amount="0",
                actual_amount="0", forecast_amount="0",
            )  # fmt: skip
    world.objects[f"ledger_a_{name}"], world.objects[f"ledger_b_{name}"] = lines
    for kind, prefix in (("transfer", "BT"), ("modification", "BM")):
        for step, status, number in (("entry", "draft", "008"), ("sent", "submitted", "009")):
            if name == "company":
                sent = (DRAFT_T, DRAFT_M) if step == "entry" else (SENT_T, SENT_M)
                world.objects[f"{kind}_{step}_{name}"] = sent[kind == "modification"]
                continue
            values = (
                {"cost_line_id": lines[0], "amount": Decimal("5"), "approval_ref": ""} if kind != "transfer" else {}
            )
            row = await world.add(
                f"oe_costmodel_budget_{kind}", project_id=project, code=f"{prefix}-{number}", status=status,
                reason="x", decision_note="", requested_by=world.people["ann"], **values,
            )  # fmt: skip
            world.objects[f"{kind}_{step}_{name}"] = row
            if kind == "transfer":
                for line, amount in zip(lines, ("-10", "10"), strict=True):
                    await world.add(
                        "oe_costmodel_budget_transfer_leg", transfer_id=row, cost_line_id=line,
                        amount=Decimal(amount),
                    )  # fmt: skip


_arrive_before_ledger = arrive


async def arrive(world: World) -> None:  # noqa: F811
    await _arrive_before_ledger(world)
    await ledger_rows(world)


_LEDGER = "/api/v1/costmodel/projects/{company}/budget-ledger/"
_ROUTE = "/api/v1/costmodel/projects/{project_id}/budget-ledger/"
_MOVE = {
    "reason": " Los 2 ",
    "legs": [
        {"cost_line_id": LEG_A, "amount": "-10.005"},
        {"cost_line_id": LEG_B, "amount": 10},
    ],
}
_CHANGE = {
    "cost_line_id": LEG_A,
    "amount": "-12.5",
    "reason": "Auftrag",
    "approval_ref": " P-7 ",
}


def rows(**counted: int) -> dict[str, int]:
    names = {"transfer": "budget_transfer", "leg": "budget_transfer_leg", "change": "budget_modification",
             "audit": "budget_ledger_audit"}  # fmt: skip
    verbs = {"new": "INSERT", "set": "UPDATE", "gone": "DELETE"}
    return {f"{verbs[key.split('_')[0]]} oe_costmodel_{names[key.split('_')[1]]}": n for key, n in counted.items()}


def entry(
    name: str,
    tail: str,
    body: Any = None,
    expect: int = 200,
    method: str = "POST",
    **how: Any,
) -> Case:
    how.setdefault("who", "admin")
    how.setdefault("leaves", {})
    return Case(
        f"ledger: {name}",
        _LEDGER + tail,
        method=method,
        body=body,
        expect=expect,
        **how,
    )


CASES += [
    Case("ledger: read", _LEDGER, who="admin", check=lambda body: len(body["transfers"]) == 3 and body["lines"]),
    Case("ledger: nothing yet", "/api/v1/costmodel/projects/{mine}/budget-ledger/", check=lambda body: not body["lines"]),
    Case("ledger: of a project of someone else", "/api/v1/costmodel/projects/{foreign}/budget-ledger/", expect=404),
    entry("a transfer", "transfers/", _MOVE, 201, leaves=rows(new_transfer=1, new_leg=2, new_audit=1)),
    entry("a transfer that does not net to zero", "transfers/", _MOVE | {"legs": [
        {"cost_line_id": LEG_A, "amount": "-1"}, {"cost_line_id": LEG_B, "amount": "2"}]}, 422, by="python"),
    entry("a transfer on an unknown line", "transfers/", _MOVE | {"legs": [
        {"cost_line_id": LEG_A, "amount": "-5"}, {"cost_line_id": ID.format(999), "amount": "5"}]}, 404),
    entry("a transfer of one leg", "transfers/", _MOVE | {"legs": _MOVE["legs"][:1]}, 422, by="python"),
    entry("a transfer without a reason", "transfers/", {"legs": _MOVE["legs"]}, 422, by="python"),
    entry("a changed transfer", f"transfers/{DRAFT_T}/", _MOVE, method="PUT",
          leaves=rows(set_transfer=1, gone_leg=2, new_leg=2, new_audit=1)),
    entry("a change of a submitted transfer", f"transfers/{SENT_T}/", _MOVE, 409, method="PUT"),
    entry("a change of an approved transfer", f"transfers/{DONE_T}/", _MOVE, 422, method="PUT", by="python"),
    entry("a change of an unknown transfer", f"transfers/{ID.format(999)}/", _MOVE, 404, method="PUT"),
    entry("a change of another project's transfer", f"transfers/{FOREIGN_T}/", _MOVE, 404, method="PUT"),
    entry("a removed transfer", f"transfers/{DRAFT_T}/", expect=204, method="DELETE",
          leaves=rows(gone_transfer=1, gone_leg=2, new_audit=1)),
    entry("removal of a submitted transfer", f"transfers/{SENT_T}/", expect=409, method="DELETE"),
    entry("removal of another project's transfer", f"transfers/{FOREIGN_T}/", expect=404, method="DELETE"),
    entry("a submitted transfer", f"transfers/{DRAFT_T}/submit/", leaves=rows(set_transfer=1, new_audit=1)),
    entry("a transfer submitted twice", f"transfers/{SENT_T}/submit/", expect=409),
    entry("a submission of an unknown transfer", f"transfers/{ID.format(999)}/submit/", expect=404),
    entry("an approved transfer", f"transfers/{SENT_T}/approve/", {}, leaves=rows(set_transfer=1, new_audit=1)),
    entry("a rejected transfer", f"transfers/{SENT_T}/reject/", {"note": " zu viel "},
          leaves=rows(set_transfer=1, new_audit=1)),
    entry("a rejection without a reason", f"transfers/{SENT_T}/reject/", {"note": " "}, 422),
    entry("approval of a draft", f"transfers/{DRAFT_T}/approve/", {}, 409),
    entry("approval of an approved transfer", f"transfers/{DONE_T}/approve/", {}, 422, by="python"),
    entry("a decision unknown", f"transfers/{SENT_T}/perhaps/", {}, 422, by="python"),
    entry("a modification", "modifications/", _CHANGE, 201, leaves=rows(new_change=1, new_audit=1)),
    entry("a modification of nothing", "modifications/", _CHANGE | {"amount": "0.001"}, 422),
    entry("a modification below zero", "modifications/", _CHANGE | {"amount": "-100000"}, 201,
          leaves=rows(new_change=1, new_audit=1)),
    entry("a modification of an unknown line", "modifications/", _CHANGE | {"cost_line_id": ID.format(999)}, 404),
    entry("a modification without an amount", "modifications/", {"cost_line_id": LEG_A, "reason": "x"}, 422,
          by="python"),
    entry("a changed modification", f"modifications/{DRAFT_M}/", _CHANGE, method="PUT",
          leaves=rows(set_change=1, new_audit=1)),
    entry("a change of a submitted modification", f"modifications/{SENT_M}/", _CHANGE, 409, method="PUT"),
    entry("a change of another project's modification", f"modifications/{FOREIGN_M}/", _CHANGE, 404, method="PUT"),
    entry("a removed modification", f"modifications/{DRAFT_M}/", expect=204, method="DELETE",
          leaves=rows(gone_change=1, new_audit=1)),
    entry("removal of an unknown modification", f"modifications/{ID.format(999)}/", expect=404, method="DELETE"),
    entry("a submitted modification", f"modifications/{DRAFT_M}/submit/", leaves=rows(set_change=1, new_audit=1)),
    entry("a modification submitted twice", f"modifications/{SENT_M}/submit/", expect=409),
    entry("an approved modification", f"modifications/{SENT_M}/approve/", {}, leaves=rows(set_change=1, new_audit=1)),
    entry("a rejected modification", f"modifications/{SENT_M}/reject/", {"note": "nein"},
          leaves=rows(set_change=1, new_audit=1)),
    entry("approval of a draft modification", f"modifications/{DRAFT_M}/approve/", {}, 409),
    entry("a modification by a viewer", "modifications/", _CHANGE, 403, who="viewer", by="python"),
    entry("an approval by a viewer", f"modifications/{SENT_M}/approve/", {}, 403, who="viewer", by="python"),
]  # fmt: skip

_LINES = {LEG_A: "{ledger_a_shared}", LEG_B: "{ledger_b_shared}"}
for _kind, _draft, _sent, _body in (
    ("transfer", DRAFT_T, SENT_T, _MOVE),
    ("modification", DRAFT_M, SENT_M, _CHANGE),
):
    _tail = f"{_ROUTE}{_kind}s/"
    # The general cases name the lines and the entry of whichever project they ask about.
    _text = json.dumps(_body)
    for _line, _name in _LINES.items():
        _text = _text.replace(_line, _name)
    BODY |= {f"POST {_tail}": json.loads(_text), f"PUT {_tail}{{entry_id}}/": json.loads(_text)}
    BODY |= {f"POST {_tail}{{entry_id}}/{{decision}}/": {"note": "ok"}}
    BASE |= {
        f"PUT {_tail}{{entry_id}}/": f"{_LEDGER}{_kind}s/{_draft}/",
        f"DELETE {_tail}{{entry_id}}/": f"{_LEDGER}{_kind}s/{_draft}/",
        f"POST {_tail}{{entry_id}}/submit/": f"{_LEDGER}{_kind}s/{_draft}/submit/",
        f"POST {_tail}{{entry_id}}/{{decision}}/": f"{_LEDGER}{_kind}s/{_sent}/approve/",
    }
    RECORDS |= {
        f"POST {_tail}": _tail,
        f"PUT {_tail}{{entry_id}}/": f"{_tail}{{{_kind}_entry}}/",
        f"DELETE {_tail}{{entry_id}}/": f"{_tail}{{{_kind}_entry}}/",
        f"POST {_tail}{{entry_id}}/submit/": f"{_tail}{{{_kind}_entry}}/submit/",
        f"POST {_tail}{{entry_id}}/{{decision}}/": f"{_tail}{{{_kind}_sent}}/approve/",
    }


# ── The spine rolled up ──────────────────────────────────────────────────────

ROLLED, BILL, SPOT, ORDER, DRAFT_ORDER, ITEM, DRAFT_ITEM = (ID.format(i) for i in range(960, 967))
AGREED, SCHEDULED, CLAIM_1, CLAIM_2, ASKED, PLANNED_1, PLANNED_2 = (ID.format(i) for i in range(967, 974))
CLAIMED_1, CLAIMED_2, FAR_ORDER, FAR_ITEM, SPLIT_SHARE = (ID.format(i) for i in range(974, 979))
#: In the order they can be removed.
_ROLLUP_ROWS = (
    ("oe_costmodel_line_allocation", (SPLIT_SHARE,)),
    ("oe_contracts_progress_claim_line", (CLAIMED_1, CLAIMED_2)),
    ("oe_contracts_progress_claim", (CLAIM_1, CLAIM_2)),
    ("oe_contracts_contract_line", (SCHEDULED,)),
    ("oe_contracts_contract", (AGREED,)),
    ("oe_procurement_po_item", (ITEM, DRAFT_ITEM, FAR_ITEM)),
    ("oe_procurement_po", (ORDER, DRAFT_ORDER, FAR_ORDER)),
    ("oe_rfq_rfq", (ASKED,)),
    ("oe_boq_position", (SPOT,)),
    ("oe_boq_boq", (BILL,)),
    ("oe_costmodel_budget_line", (PLANNED_1, PLANNED_2)),
    ("oe_costmodel_cost_line", (ROLLED,)),
)


async def unrolled(world: World) -> None:
    for table, ids in _ROLLUP_ROWS:
        await world.db.execute(f"DELETE FROM {table} WHERE id = ANY($1)", list(ids))  # noqa: S608


async def rolled(world: World, linked: bool = True) -> None:
    """A cost line with something of every kind that can point at it, or the same rows pointing nowhere."""
    await unrolled(world)
    to = ROLLED if linked else None
    await world.fill(
        "oe_costmodel_cost_line", id=ROLLED, project_id=APART, code="R-1", description="Rollup",
        estimate_amount="1000.50", currency="EUR",
    )  # fmt: skip
    for row, planned, currency in ((PLANNED_1, "400.10", "EUR"), (PLANNED_2, "99.9", "gbp ")):
        await world.fill(
            "oe_costmodel_budget_line", id=row, project_id=APART, cost_line_id=to, category="material",
            planned_amount=planned, committed_amount="12.345", actual_amount="", forecast_amount="0", currency=currency,
        )  # fmt: skip
    await world.fill("oe_boq_boq", id=BILL, project_id=APART, name="LV Rollup")
    await world.fill("oe_boq_position", id=SPOT, boq_id=BILL, ordinal="01", description="Beton", cost_line_id=to)
    foreign = world.projects["foreign"]
    for order, item, project, status, amount in (
        (ORDER, ITEM, APART, "issued", "250.25"),
        (DRAFT_ORDER, DRAFT_ITEM, APART, "draft", "77"),
        (FAR_ORDER, FAR_ITEM, foreign, "issued", "5"),
    ):
        await world.fill(
            "oe_procurement_po", id=order, project_id=project, po_number=f"R-{order[-3:]}", status=status,
            currency_code="EUR",
        )  # fmt: skip
        await world.fill("oe_procurement_po_item", id=item, po_id=order, cost_line_id=to, amount=amount)
    await world.fill("oe_contracts_contract", id=AGREED, project_id=APART, code="R-C", currency="EUR")
    await world.fill(
        "oe_contracts_contract_line", id=SCHEDULED, contract_id=AGREED, cost_line_id=to, total_value=Decimal("900")
    )
    for claim, row, total in ((CLAIM_1, CLAIMED_1, "100"), (CLAIM_2, CLAIMED_2, "300.5")):
        await world.fill(
            "oe_contracts_progress_claim", id=claim, contract_id=AGREED, claim_number=f"R-{claim[-3:]}", currency="EUR"
        )
        await world.fill(
            "oe_contracts_progress_claim_line", id=row, progress_claim_id=claim, contract_line_id=SCHEDULED,
            cumulative_completed_value=Decimal(total),
        )  # fmt: skip
    await world.fill("oe_rfq_rfq", id=ASKED, project_id=APART, cost_line_ids=json.dumps([ROLLED] if linked else []))


async def unlinked(world: World) -> None:
    await rolled(world, linked=False)


async def divided(world: World) -> None:
    await rolled(world)
    await world.fill(
        "oe_costmodel_line_allocation", id=SPLIT_SHARE, project_id=APART, source_type="po_item", source_id=ITEM,
        cost_line_id=ROLLED, share=Decimal("50"),
    )  # fmt: skip


_arrive_before_rollup = arrive
_leave_before_rollup = leave


async def arrive(world: World) -> None:  # noqa: F811
    await _arrive_before_rollup(world)
    # Something to link that shows nowhere else, one in every project of the general cases.
    for at, name in enumerate(("own", "company", "foreign", "archived", "shared")):
        target = ID.format(980 + at)
        await world.fill("oe_rfq_rfq", id=target, project_id=world.projects[name], cost_line_ids="[]")
        world.objects[f"link_target_{name}"] = target
    world.objects["link_target_unknown"] = ID.format(999)


async def leave(world: World) -> None:  # noqa: F811
    await unrolled(world)
    await world.db.execute("DELETE FROM oe_rfq_rfq WHERE id = ANY($1)", [ID.format(980 + at) for at in range(5)])
    await _leave_before_rollup(world)


SPINE = of(f"{PROJECT}spine/rollup/")
_ROLLUP, _LINK = f"{LINE}{ROLLED}/rollup/", f"{LINE}{ROLLED}/link/"
RECORDS |= {f"GET {LINE}{{line_id}}/rollup/": True, f"POST {LINE}{{line_id}}/link/": True}
BASE |= {f"GET {LINE}{{line_id}}/rollup/": f"{ONE_LINE}/rollup/", f"POST {LINE}{{line_id}}/link/": f"{ONE_LINE}/link/"}
BODY |= {f"POST {LINE}{{line_id}}/link/": {"target_type": "rfq", "target_id": "{link_target}"}}


def spine(name: str, path: str, **how: Any) -> Case:
    how.setdefault("before", rolled)
    return Case(f"rollup: {name}", path, **how)


def link(name: str, kind: str, target: str, table: str = "", expect: int = 200, **how: Any) -> Case:
    how.setdefault("before", unlinked)
    how.setdefault("leaves", {f"UPDATE {table}": 1} if table else {})
    return spine(
        f"link {name}", _LINK, method="POST", body={"target_type": kind, "target_id": target}, expect=expect, **how
    )


CASES += [
    spine(
        "of a project",
        SPINE,
        check=lambda b: any(len(row["links"]["po_item_ids"]) == 2 and row["po_committed"] for row in b["lines"]),
    ),
    spine("of a project with nothing", "/api/v1/costmodel/projects/{mine}/spine/rollup/", before=unrolled),
    spine("of a project of someone else", SPINE, who="stranger", expect=404),
    spine("of a line", _ROLLUP, check=lambda b: b["links"]["rfq_ids"] == [ASKED] and b["claimed_to_date"] == "300.5"),
    spine("of a line of someone else", _ROLLUP, who="stranger", expect=404),
    spine("of a line that is not there", f"{LINE}{ID.format(555)}/rollup/", expect=404, by="python"),
    spine("of a line with a divided order", _ROLLUP, before=divided, by="python"),
    link("a budget line", " Budget_Line ", PLANNED_1, "oe_costmodel_budget_line"),
    link("a position", "boq_position", SPOT, "oe_boq_position"),
    link("an ordered item", "po_item", ITEM, "oe_procurement_po_item"),
    link("a schedule line", "contract_line", SCHEDULED, "oe_contracts_contract_line"),
    link("a request for quotes", "rfq", ASKED, "oe_rfq_rfq"),
    link("an item of another project", "po_item", FAR_ITEM, expect=404),
    link("a target that is not there", "rfq", ID.format(555), expect=404),
    link("an unknown kind", "invoice", ASKED, expect=422, by="python"),
    link("as someone else", "rfq", ASKED, who="stranger", expect=404),
]

TABLES += [table for table, _ in _ROLLUP_ROWS if table not in TABLES]
