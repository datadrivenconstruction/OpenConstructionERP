"""Service charges: associations, keys, budgets, demands, reconciliations and the charge of every unit."""

import json
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D

from kit import UNKNOWN, Case, World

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
BASE = {API + path: OF_SHARED for path in PATHS}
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
    await world.add(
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
