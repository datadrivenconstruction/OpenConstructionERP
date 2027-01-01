"""Service charges: associations, keys, budgets, demands, reconciliations and the charge of every unit."""

import json
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D
from typing import Any

from kit import UNKNOWN, Case, World, changed_rules

TABLES = [
    "oe_service_charges_reconciliation",
    "oe_service_charges_demand",
    "oe_service_charges_budget_line",
    "oe_service_charges_budget",
    "oe_service_charges_key_line",
    "oe_service_charges_key",
    "oe_service_charges_association",
]
API = "/api/v1/service-charges/"
OF_SHARED = API + "?project_id={shared}"
PATHS = [
    "keys/{key_id}",
    "budgets/{budget_id}",
    "budgets/{budget_id}/units",
    "budgets/{budget_id}/demands",
    "budgets/{budget_id}/reconciliation",
    "{association_id}",
    "{association_id}/budgets",
    "{association_id}/keys",
    "{association_id}/validate",
]
#: The routes of one record take the roles and the rest of the standard cases from the list.
BASE = {f"GET {API}{path}": OF_SHARED for path in PATHS}
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)


def at(minutes: int, microsecond: int = 0) -> datetime:
    return START + timedelta(minutes=minutes, microseconds=microsecond)


async def association(world: World, project: str, name: str, **values) -> str:
    row = {"currency": "EUR", "registration": "{}", "fiscal_year_start_month": 1, "created_at": at(0)}
    return await world.add("oe_service_charges_association", project_id=project, name=name, **{**row, **values})


async def key(world: World, assoc: str, project: str, name: str, method: str, shares: list) -> str:
    made = await world.add("oe_service_charges_key", association_id=assoc, project_id=project, name=name, method=method)
    for unit, share, payer in shares:
        await world.add(
            "oe_service_charges_key_line",
            key_id=made,
            unit_ref=unit,
            unit_label=f"Wohnung {unit}",
            share=D(share),
            payer_contact_id=payer,
        )
    return made


async def budget(world: World, assoc: str, project: str, year: int, frequency: str, lines: list, **values) -> str:
    made = await world.add(
        "oe_service_charges_budget",
        association_id=assoc,
        project_id=project,
        year=year,
        status=values.pop("status", "draft"),
        demand_frequency=frequency,
        **values,
    )
    for category, amount, by in lines:
        await world.add(
            "oe_service_charges_budget_line",
            budget_id=made,
            category=category,
            description="",
            amount=D(amount),
            key_id=by,
        )
    return made


async def seed(world: World) -> None:
    project, ann = world.projects["shared"], world.people["ann"]
    main = await association(
        world,
        project,
        "WEG Gartenstraße",
        registration=json.dumps({"register": "Grundbuch", "nummer": 12, "teile": ["A", "Ü"]}),
        fiscal_year_start_month=4,
        notes="Verwalterin: Frau Süß",
        legal_entity_id=str(uuid.uuid4()),
        created_by=ann,
    )
    bare = await association(world, project, "Annex", currency="CHF", created_at=at(5, 120000))
    payer = str(uuid.uuid4())
    # Three equal thirds behind 100, 0 and 201 whole cents rank by the digits Python keeps.
    permille = await key(
        world,
        main,
        project,
        "MEA",
        "permille",
        [("W01", "333.5", payer), ("W02", "333.25", None), ("W03", "333.25", None)],
    )
    custom = await key(
        world, main, project, "Custom", "custom", [("W01", "301", None), ("W02", "1", None), ("W04", "604", None)]
    )
    equal = await key(
        world, main, project, "Aufzug", "equal", [("W02", "0", None), ("W03", "7.123456", None), ("W10", "0", None)]
    )
    zero = await key(world, main, project, "Zero", "area", [("W01", "0", None), ("W02", "0", None)])
    tiny = await key(
        world, main, project, "Area", "area", [("W01", "0.000001", None), ("W02", "999999999.999999", None)]
    )
    full = await budget(
        world,
        main,
        project,
        2026,
        "monthly",
        [
            ("Heizung", "10000.00", permille),
            ("Aufzug", "100.00", equal),
            ("Cent", "3.02", custom),
            ("Leer", "55.55", zero),
        ],
        status="approved",
        approved_at=at(10, 5),
        approved_by=ann,
        default_key_id=permille,
        notes="Wirtschaftsplan",
    )
    world.objects["sc_area"] = await budget(
        world, main, project, 2025, "semiannual", [("Area", "1234567.89", tiny), ("Null", "0.00", equal)]
    )
    await budget(world, main, project, 2024, "annual", [])
    world.objects["sc_cent"] = await budget(world, main, project, 2023, "quarterly", [("Aufzug", "0.01", equal)])
    for period, unit, amount, invoice in (
        (2, "W01", "12.30", None),
        (1, "W02", "0.00", None),
        (1, "W01", "845.10", payer),
    ):
        await world.add(
            "oe_service_charges_demand",
            budget_id=full,
            project_id=project,
            unit_ref=unit,
            period=period,
            issue_date=date(2026, period, 15),
            amount=D(amount),
            currency="EUR",
            invoice_id=invoice,
            payer_contact_id=invoice,
        )
    await world.fill(
        "oe_service_charges_reconciliation",
        budget_id=full,
        project_id=project,
        status="posted",
        actual_by_category=json.dumps({"Heizung": "9800.00", "Gärtner": "0.00"}),
        unit_balances=json.dumps([{"unit_ref": "W01", "demanded": "857.40", "balance": "-3.10", "n": 1}]),
        unallocated=json.dumps({"Gärtner": "0.00"}),
        sources=json.dumps([{"kind": "invoice", "id": payer, "amount": "9800.00", "note": None}]),
        total_actual=D("9800.00"),
        total_demanded=D("857.40"),
        posted_invoice_ids=json.dumps([payer]),
        posted_credit_ids="[]",
        posted_at=at(20),
        posted_by=ann,
    )
    nothing = await budget(world, bare, project, 2026, "quarterly", [])
    # An area key without shares, an owner company of another currency and a clean association.
    company = await world.fill(
        "oe_legal_entities_entity", code="sc-hu", name="sc-hu", country_code="HU", functional_currency="HUF",
        is_active=False,
    )  # fmt: skip
    clean = await association(world, project, "Clean", legal_entity_id=None)
    await key(world, clean, project, "MEA", "permille", [("W01", "999.999999", None), ("W02", "0.000001", None)])
    foreign = await association(world, project, "Foreign", legal_entity_id=company)
    await key(world, foreign, project, "Leer", "area", [])
    await key(world, foreign, project, "Minus", "custom", [("W01", "-1", None), ("W02", "101", None)])
    world.objects.update(sc_clean=clean, sc_foreign=foreign)
    world.objects.update(sc_assoc=main, sc_bare=bare, sc_full=full, sc_nothing=nothing, sc_key=permille)


def case(name: str, path: str, expect: int = 200, **how) -> Case:
    return Case(name, API + path, expect=expect, **how)


def of_record(path: str, record: str, unknown: str) -> list[Case]:
    good = path.replace(unknown, record)
    return [
        case(good, good),
        case(f"{good}, administrator", good, who="admin"),
        case(f"{good}, someone else", good, 404, who="stranger"),
        case(f"{path}, unknown", path.replace(unknown, UNKNOWN), 404, by="python"),
        case(f"{path}, no token", good, 401, who=None),
        case(f"{path}, no id", path.replace(unknown, "nothing"), 0, by="python"),
    ]


EMPTY = [Case("nothing on file", API + "?project_id={mine}")]
CASES = [
    Case("associations", OF_SHARED),
    Case("associations, none", API + "?project_id={mine}"),
    *of_record("keys/{key_id}", "{sc_key}", "{key_id}"),
    *of_record("budgets/{budget_id}", "{sc_full}", "{budget_id}"),
    *of_record("budgets/{budget_id}/units", "{sc_full}", "{budget_id}"),
    *of_record("budgets/{budget_id}/demands", "{sc_full}", "{budget_id}"),
    *of_record("budgets/{budget_id}/reconciliation", "{sc_full}", "{budget_id}"),
    *of_record("{association_id}", "{sc_assoc}", "{association_id}"),
    *of_record("{association_id}/budgets", "{sc_assoc}", "{association_id}"),
    *of_record("{association_id}/keys", "{sc_assoc}", "{association_id}"),
    case("units of an area key", "budgets/{sc_area}/units"),
    case("units of one cent", "budgets/{sc_cent}/units"),
    case("budget without lines", "budgets/{sc_nothing}"),
    case("units of no lines", "budgets/{sc_nothing}/units"),
    case("no demands", "budgets/{sc_nothing}/demands"),
    case("no reconciliation", "budgets/{sc_nothing}/reconciliation"),
    case("no keys", "{sc_bare}/keys"),
    case("association without notes", "{sc_bare}"),
    *of_record("{association_id}/validate", "{sc_assoc}", "{association_id}"),
    case("findings of the main association", "{sc_assoc}/validate", check=lambda body: body["status"] == "errors"),
    case(
        "nothing to find", "{sc_clean}/validate", check=lambda body: (body["status"], body["checked"]) == ("passed", 3)
    ),
    case("findings and the currency", "{sc_foreign}/validate", check=lambda body: len(body["results"]) == 3),
    case("validation without keys", "{sc_bare}/validate", check=lambda body: body["checked"] == 2),
]


# The writes. Their records are made when the comparison reaches this module and taken away when it
# leaves, so that no list of another case counts them.

APART = "5c000000-0000-4000-8000-000000000800"
RECORD_PROJECTS = ("shared", "own", "company", "foreign", "archived")
NAMES = ("association_id", "key_id", "used_key_id", "budget_id", "line_id")
ASSOCIATION, KEY, BUDGET, LINE = (
    "oe_service_charges_association",
    "oe_service_charges_key",
    "oe_service_charges_budget",
    "oe_service_charges_budget_line",
)
FORWARDS_MISSING = True
MISSING = {f"{method} /api/v1/service-charges/budget-lines/{{line_id}}": "rust" for method in ("PATCH", "DELETE")}


def made(number: int) -> str:
    return f"5c000000-0000-4000-8000-{number:012d}"


async def arrive(world: World) -> None:
    await world.project_apart(APART)
    world.objects.pop("shared")
    for number, project in enumerate(RECORD_PROJECTS):
        of = APART if project == "shared" else world.projects[project]
        ids = {name: made(810 + number * 10 + at) for at, name in enumerate(NAMES)}
        await world.add(
            ASSOCIATION,
            id=ids["association_id"],
            project_id=of,
            name="W association",
            currency="EUR",
            registration="{}",
            fiscal_year_start_month=1,
        )
        for name, title in (("key_id", "W spare"), ("used_key_id", "W used")):
            await world.add(
                KEY,
                id=ids[name],
                association_id=ids["association_id"],
                project_id=of,
                name=title,
                method="equal",
            )
        await world.add(
            BUDGET,
            id=ids["budget_id"],
            association_id=ids["association_id"],
            project_id=of,
            year=2030,
            status="draft",
            demand_frequency="quarterly",
            default_key_id=ids["used_key_id"],
        )
        await world.add(
            LINE,
            id=ids["line_id"],
            budget_id=ids["budget_id"],
            category="W heat",
            description="",
            amount=D("100.00"),
            key_id=ids["used_key_id"],
        )
        # A key with a unit, so that the budget passes the rules and can be approved.
        await world.add(
            "oe_service_charges_key_line",
            id=made(818 + number * 10),
            key_id=ids["used_key_id"],
            unit_ref="W 1",
            unit_label="",
            share=D("1"),
        )
        for name, ident in ids.items():
            world.objects[f"{name}_{project}"] = ident
    # A budget that is approved, in an association of its own.
    held = made(900)
    await world.add(
        ASSOCIATION,
        id=held,
        project_id=APART,
        name="W approved",
        currency="EUR",
        registration="{}",
        fiscal_year_start_month=1,
    )
    await world.add(KEY, id=made(901), association_id=held, project_id=APART, name="W approved", method="equal")
    await world.add(
        BUDGET,
        id=made(902),
        association_id=held,
        project_id=APART,
        year=2029,
        status="approved",
        demand_frequency="annual",
    )
    await world.add(
        LINE, id=made(903), budget_id=made(902), category="W", description="", amount=D("1.00"), key_id=made(901)
    )
    world.objects.update(w_held=held, w_held_budget=made(902), w_held_line=made(903), w_held_key=made(901))
    await settling(world)


#: One association a number: a draft without lines, one to reconcile and one already posted.
SETTLED = {"w_bare": 910, "w_year": 920, "w_posted": 930}


async def settling(world: World) -> None:
    for name, base in SETTLED.items():
        await world.add(
            ASSOCIATION,
            id=made(base),
            project_id=APART,
            name=name,
            currency="EUR",
            registration="{}",
            fiscal_year_start_month=4,
        )
        await world.add(KEY, id=made(base + 1), association_id=made(base), project_id=APART, name="W", method="equal")
        for unit in (1, 2, 3):
            await world.add(
                "oe_service_charges_key_line",
                id=made(base + 1 + unit),
                key_id=made(base + 1),
                unit_ref=f"W {unit}",
                unit_label="",
                share=D("1"),
            )
        await world.add(
            BUDGET,
            id=made(base + 5),
            association_id=made(base),
            project_id=APART,
            year=2025,
            status="draft" if name == "w_bare" else "approved",
            demand_frequency="annual",
            default_key_id=made(base + 1) if name == "w_year" else None,
        )
        if name != "w_bare":
            await world.add(
                LINE,
                id=made(base + 6),
                budget_id=made(base + 5),
                category="W heat",
                description="",
                amount=D("100.00"),
                key_id=made(base + 1),
            )
        world.objects[name] = made(base + 5)
    await world.add(
        "oe_service_charges_demand",
        id=made(940),
        budget_id=made(925),
        project_id=APART,
        unit_ref="W 9",
        period=1,
        issue_date=date(2025, 4, 1),
        amount=D("100.00"),
        currency="EUR",
    )
    # Inside the year, on its last day, after it, a draft and one the module raised itself.
    for at, (day, status, amount, meta) in enumerate(
        (
            ("2025-04-01", "approved", "10.00", {"cost_category": "W heat"}),
            ("2026-03-31", "paid", "0.05", {}),
            ("2026-04-01", "paid", "99.00", {}),
            ("2025-05-01", "draft", "99.00", {}),
            ("2025-05-01", "paid", "99.00", {"source": "service_charges"}),
        )
    ):
        await world.fill(
            "oe_finance_invoice",
            id=made(950 + at),
            project_id=APART,
            invoice_direction="payable",
            invoice_number=f"W-{at}",
            invoice_date=day,
            status=status,
            currency_code="EUR",
            amount_subtotal=D(amount),
            amount_total=D(amount),
            metadata=json.dumps(meta),
        )
    # An approved year in every project, to reconcile in the general cases.
    for number, project in enumerate(RECORD_PROJECTS):
        of = APART if project == "shared" else world.projects[project]
        held, key, budget, unit = (made(970 + number * 5 + at) for at in range(4))
        row = {"name": "W reckoned", "currency": "EUR", "registration": "{}", "fiscal_year_start_month": 1}
        await world.add(ASSOCIATION, id=held, project_id=of, **row)
        await world.add(KEY, id=key, association_id=held, project_id=of, name="W", method="equal")
        row = {"unit_ref": "W 1", "unit_label": "", "share": D("1")}
        await world.add("oe_service_charges_key_line", id=unit, key_id=key, **row)
        row = {"year": 2028, "status": "approved", "demand_frequency": "annual", "default_key_id": key}
        await world.add(BUDGET, id=budget, association_id=held, project_id=of, **row)
        row = {"category": "W heat", "description": "", "amount": D("100.00"), "key_id": key}
        await world.add(LINE, id=made(974 + number * 5), budget_id=budget, **row)
        world.objects[f"reckoned_{project}"] = budget
        # A year without any cost is refused.
        await world.fill(
            "oe_finance_invoice",
            id=made(995 + number),
            project_id=of,
            invoice_direction="payable",
            invoice_number=f"W-R{number}",
            invoice_date="2028-05-01",
            status="approved",
            currency_code="EUR",
            amount_subtotal=D("10.00"),
            amount_total=D("10.00"),
            metadata=json.dumps({"cost_category": "W heat"}),
        )
    await world.fill(
        "oe_service_charges_reconciliation",
        id=made(960),
        budget_id=made(935),
        project_id=APART,
        status="posted",
    )


async def leave(world: World) -> None:
    await world.db.execute("DELETE FROM oe_finance_invoice WHERE id::text LIKE '5c000000-%'")
    for name in SETTLED:
        world.objects.pop(name, None)
    for table, column in ((BUDGET, "association_id"), (ASSOCIATION, "id")):
        await world.db.execute(f"DELETE FROM {table} WHERE {column}::text LIKE '5c000000-%'")
    for project in RECORD_PROJECTS:
        for name in NAMES:
            world.objects.pop(f"{name}_{project}", None)
        world.objects.pop(f"reckoned_{project}", None)
    for name in ("w_held", "w_held_budget", "w_held_line", "w_held_key"):
        world.objects.pop(name, None)
    await world.clear_apart(APART)


ONE_KEY = API + "keys/{key_id}"
ONE_BUDGET = API + "budgets/{budget_id}"
NEW_LINE = ONE_BUDGET + "/lines"
ONE_LINE = API + "budget-lines/{line_id}"
ONE_ASSOCIATION = API + "{association_id}"
NEW_BUDGET = ONE_ASSOCIATION + "/budgets"
APPROVE = ONE_BUDGET + "/approve"
COMPUTE = ONE_BUDGET + "/reconciliation/compute"
RECORDS = {
    f"DELETE {ONE_KEY}": True,
    f"PATCH {ONE_BUDGET}": True,
    f"DELETE {ONE_BUDGET}": True,
    f"POST {NEW_LINE}": True,
    f"PATCH {ONE_LINE}": True,
    f"DELETE {ONE_LINE}": True,
    f"DELETE {ONE_ASSOCIATION}": True,
    f"POST {NEW_BUDGET}": True,
    f"POST {APPROVE}": True,
    f"POST {COMPUTE}": "reckoned",
}
BODY = {
    f"PATCH {ONE_BUDGET}": {"notes": "W note"},
    f"POST {NEW_LINE}": {"category": "W water", "amount": "10.50", "key_id": "{key_id}"},
    f"PATCH {ONE_LINE}": {"description": "W said"},
    f"POST {NEW_BUDGET}": {"year": 2031},
}


def of(path: str) -> str:
    """The record of the project apart."""
    for name in NAMES:
        path = path.replace("{" + name + "}", "{" + name + "_shared}")
    return path


def send(title: str, method: str, path: str, expect: int = 200, **how: Any) -> Case:
    how.setdefault("who", "manager")
    if expect >= 400:
        how.setdefault("leaves", {})
    return Case(title, path, method=method, expect=expect, **how)


def line(title: str, expect: int = 201, **values: Any) -> Case:
    keys = ("by", "who", "leaves", "again", "together", "headers", "check", "statuses")
    how = {key: values.pop(key) for key in keys if key in values}
    body = {"category": "W water", "amount": "10.50", "key_id": "{key_id_shared}"} | values
    return send(title, "POST", of(NEW_LINE), expect, body=body, **how)


def line_change(title: str, body: dict, expect: int = 200, **how: Any) -> Case:
    return send(title, "PATCH", of(ONE_LINE), expect, body=body, **how)


def budget_change(title: str, body: dict, expect: int = 200, **how: Any) -> Case:
    return send(title, "PATCH", of(ONE_BUDGET), expect, body=body, **how)


def new_budget(title: str, expect: int = 201, **values: Any) -> Case:
    keys = ("by", "who", "leaves", "again", "together", "headers", "check", "statuses")
    how = {key: values.pop(key) for key in keys if key in values}
    return send(title, "POST", of(NEW_BUDGET), expect, body={"year": 2031} | values, **how)


def removal(title: str, path: str, held: str, unknown: str, by: str = "python") -> list[Case]:
    good = of(path)
    at_once = send(f"remove {title} four times at once", "DELETE", good, 0, together=4, statuses=(204, 404))
    if path == ONE_LINE:
        # Python takes the line out of the budget as it reads it then, and ends in a 500 when it is gone by now.
        at_once = send(
            at_once.name,
            "DELETE",
            good,
            0,
            body=[],
            together=4,
            alone=(204, 404, 404, 404),
            check=lambda b: b["detail"] == "Budget line not found",
            leaves={f"DELETE {LINE}": 1},
        )
    return [
        send(f"remove {title}", "DELETE", good, 204),
        send(f"remove {title} twice", "DELETE", good, 204, again=404),
        at_once,
        send(f"remove {title}, unknown", "DELETE", path.replace(unknown, APART), 404, by=by),
        send(
            f"remove {title} of somebody else",
            "DELETE",
            path.replace(unknown, unknown[:-1] + "_foreign}"),
            404,
            who="stranger",
        ),
        send(f"remove {title} without the right", "DELETE", good, 403, who="viewer"),
        send(f"remove {title} that is held", "DELETE", path.replace(unknown, held), 409),
        send(
            f"remove {title} that is held, German",
            "DELETE",
            path.replace(unknown, held),
            409,
            headers={"Accept-Language": "de"},
        ),
    ]


TWO_LINES = [
    {"category": " W heat ", "amount": "100.5", "key_id": "{key_id_shared}", "description": " d "},
    {"category": "W air", "amount": 2.25, "key_id": "{used_key_id_shared}"},
]

WRITES = [
    *removal("a key", ONE_KEY, "{w_held_key}", "{key_id}"),
    *removal("a budget", ONE_BUDGET, "{w_held_budget}", "{budget_id}"),
    *removal("a line", ONE_LINE, "{w_held_line}", "{line_id}", by="rust"),
    *removal("an association", ONE_ASSOCIATION, "{w_held}", "{association_id}"),
    line("add a line", description="  pipes  ", check=lambda b: b["amount"] == "10.50" and b["description"] == "pipes"),
    line("add a line with a float", amount=10.5, check=lambda b: b["amount"] == "10.5"),
    line("add a line of a category that is there", 409, category=" W heat "),
    line("add a line with a key of another association", 422, key_id="{w_held_key}"),
    line("add a line with three decimals", 422, amount="1.005", by="python"),
    line("add a line below nothing", 422, amount="-1", by="python"),
    send(
        "add a line to an approved budget",
        "POST",
        API + "budgets/{w_held_budget}/lines",
        409,
        body={"category": "W x", "amount": "1", "key_id": "{w_held_key}"},
    ),
    send(
        "add a line to an unknown budget",
        "POST",
        API + "budgets/{nowhere}/lines",
        404,
        by="python",
        body={"category": "W x", "amount": "1", "key_id": "{key_id_shared}"},
    ),
    line("add a line without the right", 403, who="viewer"),
    line("add a line twice", again=409),
    line("add a line four at once", 0, together=4, statuses=(201, 409)),
    line_change(
        "change every field of a line",
        {"category": " W new ", "description": "x", "amount": "7.25", "key_id": "{key_id_shared}"},
        check=lambda b: b["amount"] == "7.25",
    ),
    line_change(
        "change a line to the same",
        {"category": "W heat", "amount": "100"},
        leaves={},
        check=lambda b: b["amount"] == "100",
    ),
    line_change("change nothing of a line", {}, leaves={}, check=lambda b: b["amount"] == "100.00"),
    line_change("an amount with three decimals", {"amount": "1.005"}, 422, by="python"),
    line_change("a null amount", {"amount": None}, 0, by="python"),
    line_change("a line with a foreign key", {"key_id": "{w_held_key}"}, 422),
    line_change("change a line twice", {"description": "x"}, again=200),
    line_change("change a line four at once", {"description": "x"}, together=4),
    send("change an approved line", "PATCH", API + "budget-lines/{w_held_line}", 409, body={}),
    send("change an unknown line", "PATCH", API + "budget-lines/{nowhere}", 404, body={}),
    send("change a line without the right", "PATCH", of(ONE_LINE), 403, who="viewer", body={}),
    budget_change(
        "change every field of a budget",
        {"demand_frequency": "monthly", "default_key_id": "{key_id_shared}", "notes": " n "},
        check=lambda b: b["notes"] == " n " and b["total"] == "100.00",
    ),
    budget_change("clear the key and the notes", {"default_key_id": None, "notes": None}),
    budget_change("change nothing of a budget", {}, leaves={}),
    budget_change("a null frequency", {"demand_frequency": None}, 0, by="python"),
    budget_change("a budget with a foreign key", {"default_key_id": "{w_held_key}"}, 422),
    budget_change("change a budget twice", {"notes": "x"}, again=200),
    budget_change("change a budget four at once", {"notes": "x"}, together=4),
    send("change an approved budget", "PATCH", API + "budgets/{w_held_budget}", 409, body={}),
    send("change an unknown budget", "PATCH", API + "budgets/{nowhere}", 404, body={}, by="python"),
    send("change a budget without the right", "PATCH", of(ONE_BUDGET), 403, who="viewer", body={}),
    new_budget(
        "plan a year with lines",
        demand_frequency="annual",
        default_key_id="{key_id_shared}",
        notes=" n ",
        lines=TWO_LINES,
        check=lambda b: b["total"] == "102.75" and b["lines"][0]["category"] == "W heat",
    ),
    new_budget("plan an empty year", check=lambda b: b["total"] == "0" and b["demand_frequency"] == "quarterly"),
    new_budget("plan a year that is there", 409, year=2030),
    new_budget("plan with a foreign key", 422, default_key_id="{w_held_key}"),
    new_budget(
        "plan with a line of a foreign key", 422, lines=[{"category": "W", "amount": "1", "key_id": "{w_held_key}"}]
    ),
    new_budget("plan a category twice", 0, by="python", lines=[TWO_LINES[0], TWO_LINES[0]]),
    new_budget("plan a year out of range", 422, year=1899, by="python"),
    new_budget("plan without the right", 403, who="viewer"),
    new_budget("plan twice", again=409),
    new_budget("plan four at once", 0, together=4, statuses=(201, 409)),
    send("plan for an unknown association", "POST", API + "{nowhere}/budgets", 404, body={"year": 2031}, by="python"),
]


def of_budget(path: str, budget: str) -> str:
    return path.replace("{budget_id}", "{" + budget + "}")


GERMAN = {"Accept-Language": "de"}
WRITES += [
    send("approve a budget", "POST", of(APPROVE), check=lambda b: b["status"] == "approved"),
    send("approve a budget twice", "POST", of(APPROVE), again=409),
    send("approve a budget four at once", "POST", of(APPROVE), 0, together=4, statuses=(200, 409)),
    send("approve an approved budget", "POST", of_budget(APPROVE, "w_held_budget"), 409),
    send("approve an approved budget, German", "POST", of_budget(APPROVE, "w_held_budget"), 409, headers=GERMAN),
    send("approve a budget without lines", "POST", of_budget(APPROVE, "w_bare"), 422),
    send("approve an unknown budget", "POST", of_budget(APPROVE, "nowhere"), 404, by="python"),
    send("approve without the right", "POST", of(APPROVE), 403, who="viewer"),
    send(
        "reconcile a year",
        "POST",
        of_budget(COMPUTE, "w_year"),
        check=lambda b: b["total_actual"] == "10.05" and b["total_demanded"] == "100.00",
    ),
    send("reconcile a year twice", "POST", of_budget(COMPUTE, "w_year"), again=200),
    send("reconcile a year four at once", "POST", of_budget(COMPUTE, "w_year"), 0, together=4, statuses=(200, 409)),
    send("reconcile a year without costs", "POST", of_budget(COMPUTE, "w_held_budget"), 422, by="python"),
    send("reconcile a draft", "POST", of(COMPUTE), 409),
    send("reconcile a draft, German", "POST", of(COMPUTE), 409, headers=GERMAN),
    send("reconcile a posted year", "POST", of_budget(COMPUTE, "w_posted"), 409),
    send("reconcile an unknown budget", "POST", of_budget(COMPUTE, "nowhere"), 404, by="python"),
    send("reconcile without the right", "POST", of_budget(COMPUTE, "w_year"), 403, who="viewer"),
]

CASES += WRITES

CASES += changed_rules("service_charges", API + "{sc_clean}/validate")
