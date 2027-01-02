"""Customers: the generated rows and cases, and enough deals to measure."""

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from generated.crm import CASES as WRITTEN
from generated.crm import ROWS
from kit import UNKNOWN, Case, World, put

TABLES = [
    "oe_core_audit_log",
    "oe_crm_forecast",
    "oe_crm_account_contact",
    "oe_contacts_contact",
    "oe_crm_opportunity_stage_history",
    "oe_crm_activity",
    "oe_crm_lead",
    "oe_crm_opportunity",
    "oe_crm_account",
    "oe_crm_pipeline_stage",
    "oe_crm_win_loss_reason",
]
LISTS = [f"/api/v1/crm/{name}/" for name in ("accounts", "activities", "opportunities", "win-loss-reasons")]


async def seed(world: World) -> None:
    await put(world, ROWS)
    # Two stages at one place would change places between two answers.
    await world.db.execute(
        "UPDATE oe_crm_pipeline_stage SET display_order = 1 WHERE id = $1", ROWS["oe_crm_pipeline_stage"][2]["id"]
    )
    await people_and_leads(world)
    await deals_and_touches(world)
    await to_change(world)
    await forecasts_and_a_full_deal(world)
    account, stage = ROWS["oe_crm_account"][0]["id"], ROWS["oe_crm_pipeline_stage"][0]["id"]
    for i in range(300):
        moment = datetime(2025, 1, 1, tzinfo=UTC) + timedelta(minutes=i)
        await world.add(
            "oe_crm_opportunity",
            account_id=account,
            stage_id=stage,
            title=f"Deal {i:03}",
            currency="EUR",
            created_at=moment,
        )
    for i in range(2):
        await world.add(
            "oe_crm_opportunity_stage_history",
            opportunity_id=ROWS["oe_crm_opportunity"][0]["id"],
            from_stage_id=stage if i else None,
            to_stage_id=stage,
            changed_at="2025-02-01T10:00:00" if i else None,
            duration_in_previous_seconds=3600 * i or None,
            created_at=datetime(2025, 2, 1 + i, tzinfo=UTC),
        )


async def deals_and_touches(world: World) -> None:
    """Open and closed deals in two currencies, older than the rest, and what was done for them."""
    account = ROWS["oe_crm_account"][0]["id"]
    stages = [row["id"] for row in ROWS["oe_crm_pipeline_stage"]]
    late, price = (row["code"] for row in ROWS["oe_crm_win_loss_reason"][:2])
    today = datetime.now(UTC).date()
    deals = (
        # status, value, weighted, currency, stage, owner, expected close, closed, reason
        ("open", "1000.10", "333.335", "USD", 1, "ann", "2027-01-31", None, None),
        ("open", "2000", "0.005", " EUR ", 3, "ben", "2027-01-05T10:00", None, None),
        ("open", "0", "10", "EUR", 1, None, "2027-13-01", None, None),
        ("won", "500.5", "500.5", "EUR", 1, "ann", None, str(today), price),
        ("won", "0", "0", "USD", 1, "ann", None, "2024-06-08", None),
        ("won", "7", "7", "USD", 1, "ann", None, "2024-02-31", None),
        ("won", "8", "8", "", 1, "ann", None, None, None),
        ("lost", "90", "0", "USD", 1, "ann", None, f"{today - timedelta(days=30)}T08:00:00", price),
        ("lost", "90.25", "0", "USD", 1, "ann", None, str(today - timedelta(days=31)), None),
        ("lost", "1", "0", "USD", 1, "ann", None, None, late),
        ("lost", "1", "0", "USD", 1, "ann", None, "2023-01-01", late),
        ("abandoned", "4", "0", "USD", 1, "ann", None, None, None),
    )
    for i, (status, value, weighted, currency, stage, owner, expected, closed, reason) in enumerate(deals):
        deal = await world.add(
            "oe_crm_opportunity",
            account_id=account,
            stage_id=stages[stage],
            title=f"Older {i}",
            status=status,
            estimated_value=Decimal(value),
            weighted_value=Decimal(weighted),
            probability_percent=40,
            currency=currency,
            owner_user_id=world.people[owner] if owner else None,
            expected_close_date=expected,
            won_at=closed if status == "won" else None,
            lost_at=closed if status == "lost" else None,
            lost_reason_code=reason,
            created_at=datetime(2024, 6, 1, 0, i, tzinfo=UTC),
        )
        if not i:
            world.objects["crm_deal"] = deal
        if i == 3:
            world.objects["crm_won"] = deal
        world.objects[f"deal_{i}"] = deal
    for i, (kind, owner, due, completed) in enumerate(
        (
            ("call", "ann", str(today), None),
            ("call", "ann", str(today + timedelta(days=7)), None),
            ("meeting", "ann", str(today + timedelta(days=8)), None),
            ("email", "ben", "2024-05-01T10:00:00+00:00", "2024-05-02"),
            ("site_visit", None, None, None),
            ("task", None, "", None),
        )
    ):
        await world.add(
            "oe_crm_activity",
            kind=kind,
            subject=f"Rückruf {i}",
            body="",
            opportunity_id=world.objects["crm_deal"],
            owner_user_id=world.people[owner] if owner else None,
            due_at=due,
            completed_at=completed,
            created_at=datetime(2024, 5, 1 + i, 23, 59, 59, 120 if i % 2 else 0, tzinfo=UTC),
        )
    for i in range(2):
        await world.add(
            "oe_crm_opportunity_stage_history",
            opportunity_id=world.objects["crm_deal"],
            from_stage_id=stages[0] if i else None,
            to_stage_id=stages[1],
            changed_at="2024-05-03T00:00:00" if i else None,
            duration_in_previous_seconds=90 if i else None,
            created_at=datetime(2024, 5, 10 + i, tzinfo=UTC),
        )


async def forecasts_and_a_full_deal(world: World) -> None:
    filed = (
        ("2025-Q1", None, [{"currency": "", "total": "7.00"}, {"currency": "EUR", "total": "1000.10"}], True),
        ("2025-Q2", None, None, None),
        ("2025-Q3", "ann", [], False),
        ("2025-Q4", None, [{"currency": "EUR", "total": "1E+3"}], False),
    )
    for period, owner, sums, mixed in filed:
        await world.add(
            "oe_crm_forecast",
            period=period,
            owner_user_id=world.people[owner] if owner else None,
            pipeline_value=Decimal("1007.10"),
            weighted_value=Decimal("0.5"),
            won_value=Decimal(0),
            committed_value=Decimal("12"),
            computed_at=None if sums is None else "2025-01-02T03:04:05+00:00",
            by_currency=None if sums is None else json.dumps(sums),
            mixed_currency=mixed,
        )
    world.objects["deal_full"] = await world.add(
        "oe_crm_opportunity",
        account_id=ROWS["oe_crm_account"][0]["id"],
        stage_id=ROWS["oe_crm_pipeline_stage"][0]["id"],
        title="Turm am Fluß",
        description="Zwei Häuser",
        estimated_value=Decimal("12000000.05"),
        weighted_value=Decimal(1),
        probability_percent=10,
        currency="CHF",
        owner_user_id=world.people["ben"],
        primary_contact_id=await world.db.fetchval(
            "SELECT id FROM oe_contacts_contact WHERE company_name = 'Bau GmbH'"
        ),
        project_id=world.projects["mine"],
        competitor_names='["A"]',
        created_at=datetime(2024, 5, 30, tzinfo=UTC),
    )
    for code, wins in (("won_by_price", True), ("lost_only", False)):
        await world.add(
            "oe_crm_win_loss_reason",
            code=code,
            label=code,
            category="price",
            is_win_reason=wins,
            is_loss_reason=not wins,
        )


async def add_samples(world: World) -> None:
    """Ten accounts as the seed writes them. Seven are in use, each in another way."""

    async def account(at: int, **changes: Any) -> str:
        name = f"Residential Contracting DE-{at:03}"
        row = {
            "name": name,
            "industry": "Residential",
            "size_category": "sme",
            "country": "DE",
            "website": f"https://example-{at:03}.test",
            "description": "residential client account, DE",
            "status": "active",
        }
        return await world.add("oe_crm_account", **(row | changes))

    async def deal(at: int, of: str, **changes: Any) -> str:
        scope = "Residential fit-out package"
        row = {
            "account_id": of,
            "stage_id": ROWS["oe_crm_pipeline_stage"][0]["id"],
            "title": f"{scope} 2026",
            "description": f"{scope} for Residential Contracting DE-{at:03} (DE).",
        }
        return await world.add("oe_crm_opportunity", **(row | changes))

    async def lead(at: int, **changes: Any) -> str:
        row = {
            "contact_name": f"Lead Contact {at:03}",
            "contact_email": f"lead{at:03}@example.test",
            "source": "web",
            "status": "new",
        }
        return await world.add("oe_crm_lead", **(row | changes))

    async def call(scope: str, **changes: Any) -> None:
        row = {"kind": "call", "subject": f"Follow-up call on {scope}", "body": f"Call logged against {scope}."}
        await world.add("oe_crm_activity", **(row | changes))

    free = await account(1)
    sold = await deal(1, free)
    await call("Residential fit-out package 2026", opportunity_id=sold, account_id=free)
    await call("framework renewal", lead_id=await lead(1, account_id=free))
    await account(2)
    await deal(3, await account(3), notes="Ours")
    grand = await account(4)
    parent = await account(5, parent_account_id=grand)
    await account(6, website="https://example.org", parent_account_id=parent)
    named = await account(7)
    contact = await world.db.fetchval("SELECT id FROM oe_contacts_contact WHERE company_name = 'Bau GmbH'")
    await world.add("oe_crm_account_contact", account_id=named, contact_id=contact, role="buyer", is_primary=False)
    await account(8, primary_contact_id=contact)
    await call("our own words", opportunity_id=await deal(9, await account(9)))
    turned = await deal(10, await account(10))
    await lead(10, converted_opportunity_id=turned)


async def add_odd_sample(world: World) -> None:
    await world.add("oe_crm_account", name="Retail Contracting DE-011\n", size_category="sme", status="active")


async def people_and_leads(world: World) -> None:
    """Contacts of the first account, a hierarchy under it and leads with something to hide."""
    account = ROWS["oe_crm_account"][0]["id"]
    contacts = (
        ("Anna", "Berg", None, "anna@example.org", "+49 30 1234567", False, 3),
        (None, None, "Bau GmbH", None, None, True, 2),
        (" ", None, None, "nur@example.org", "0301234", False, 1),
    )
    for i, (first, last, company, email, phone, primary, day) in enumerate(contacts):
        contact = await world.add(
            "oe_contacts_contact",
            contact_type="client",
            first_name=first,
            last_name=last,
            company_name=company,
            primary_email=email,
            primary_phone=phone,
            is_platform_user=False,
            is_active=True,
        )
        await world.add(
            "oe_crm_account_contact",
            account_id=account,
            contact_id=contact,
            role="buyer",
            is_primary=primary,
            created_at=datetime(2025, 3, day, tzinfo=UTC),
        )
        world.objects[f"contact_{i}"] = contact
    accounts = [row["id"] for row in ROWS["oe_crm_account"]]
    for below, above in zip(accounts[1:3], accounts, strict=False):
        await world.db.execute("UPDATE oe_crm_account SET parent_account_id = $1 WHERE id = $2", above, below)
    leads = (
        ("ann", "jo@example.org", "+49 171 2345678", "new"),
        ("lead", "@example.org", "0171-99", "qualifying"),
        (None, "no address", "12345", "new"),
    )
    for i, (owner, email, phone, status) in enumerate(leads):
        lead = await world.add(
            "oe_crm_lead",
            contact_name=f"Lead {i}",
            contact_email=email,
            contact_phone=phone,
            source="referral",
            status=status,
            assigned_to=world.people[owner] if owner else None,
            created_at=datetime(2025, 4, 1 + i, tzinfo=UTC),
        )
        world.objects[f"lead_{i}"] = lead
    for name, owner, of in (("lead_ready", "ann", account), ("lead_homeless", None, None)):
        world.objects[name] = await world.add(
            "oe_crm_lead",
            account_id=of,
            contact_name=name,
            source="event",
            status="qualified",
            assigned_to=world.people[owner] if owner else None,
            created_at=datetime(2025, 4, 9, tzinfo=UTC),
        )


async def to_change(world: World) -> None:
    """An account, a stage and a contact that nothing hangs on, for what needs a free one."""
    world.objects["crm_free"] = await world.add(
        "oe_crm_account",
        name="9 free",
        size_category="sme",
        description="",
        status="active",
        tags="[]",
        role="general_contractor",
    )
    world.objects["crm_stage"] = await world.add(
        "oe_crm_pipeline_stage",
        code="free",
        name="Frei",
        display_order=99,
        default_probability_percent=0,
        is_final=False,
        is_won=False,
        is_lost=False,
        color="",
    )
    world.objects["crm_contact"] = await world.add(
        "oe_contacts_contact",
        contact_type="client",
        first_name="Neu",
        is_platform_user=False,
        is_active=True,
    )


def one(table: str, plural: str, view: str = "") -> list[Case]:
    path = f"/api/v1/crm/{plural}/{ROWS[table][0]['id']}{view}"
    unknown = f"/api/v1/crm/{plural}/{{nowhere}}{view}"
    cases = [Case(f"one of {plural}{view}", path)]
    return cases if view else [*cases, Case(f"no such of {plural}", unknown, expect=404, by="python")]


EMPTY = [Case(f"nothing on file: {path}", path, check=lambda body: body == []) for path in LISTS]

CASES = [
    *WRITTEN,
    *one("oe_crm_activity", "activities"),
    *one("oe_crm_opportunity", "opportunities"),
    *one("oe_crm_opportunity", "opportunities", "/history"),
    Case("largest page of deals", LISTS[2] + "?limit=200", check=lambda body: len(body) == 200),
    Case("two filters at once", LISTS[2] + "?status=open&offset=3&limit=5", check=lambda body: len(body) == 5),
    Case("accounts in order", LISTS[0], check=lambda body: [row["name"][0] for row in body][:5] == list("01234")),
    Case("deals from the newest", LISTS[2], check=lambda body: body[0]["title"] == "4ü title shared"),
    Case("due by the end of the text order", LISTS[1] + "?due_before=~", check=lambda body: len(body) > 0),
]

ACCOUNT = f"/api/v1/crm/accounts/{ROWS['oe_crm_account'][0]['id']}"
LEADS = "/api/v1/crm/leads/"
CASES += [
    Case("contacts of an account", ACCOUNT + "/contacts"),
    Case("contacts from the second", ACCOUNT + "/contacts?offset=1&limit=1"),
    Case("account tree", "/api/v1/crm/accounts/tree"),
    Case("tree under an account", f"/api/v1/crm/accounts/tree?root_id={ROWS['oe_crm_account'][0]['id']}"),
    Case("leads", LEADS),
    Case("leads of the assignee", LEADS, who="lead"),
    Case("leads for an administrator", LEADS, who="admin"),
    Case("leads of a status", LEADS + "?status=new&source=referral&limit=1"),
    Case("own lead", LEADS + "{lead_0}"),
    Case("lead of another, short values", LEADS + "{lead_1}"),
    Case("lead of nobody", LEADS + "{lead_2}"),
]

VIEW = "/api/v1/crm/"
OWNER = "?owner_user_id={ann}"
CASES += [
    Case("stages", VIEW + "pipeline-stages/", check=lambda body: len(body) == 6),
    Case("board", VIEW + "pipeline/kanban", check=lambda body: len(body["columns"]) == 6),
    Case("board of an owner", VIEW + "pipeline/kanban" + OWNER),
    Case("pipeline", VIEW + "pipeline/metrics", check=lambda body: body["mixed_currency"]),
    Case("pipeline of a period", VIEW + "pipeline/metrics?period_start=2026-01-01&period_end=2026-12-31"),
    Case("stage forecast", VIEW + "pipeline/stage-forecast", check=lambda body: len(body["by_stage"]) > 2),
    Case("stage forecast of an owner", VIEW + "pipeline/stage-forecast" + OWNER),
    Case("wins and losses", VIEW + "analytics/win-loss", check=lambda body: body["won_count"] == 4),
    Case("wins and losses of a period", VIEW + "analytics/win-loss?period_start=2024-01-01&period_end=2024-12-31"),
    Case("wins and losses until a day", VIEW + "analytics/win-loss?period_end=2024-06-08"),
    Case("dashboard", VIEW + "dashboard", check=lambda body: body["activities_due_soon"] >= 2),
    Case("dashboard of an owner", VIEW + "dashboard" + OWNER),
    Case("dashboard of no id", VIEW + "dashboard?owner_user_id=ann", expect=422, by="python"),
    Case("months", VIEW + "opportunities/revenue-by-month", check=lambda body: body["rows"][-1]["month"] == ""),
    Case("months of an owner", VIEW + "opportunities/revenue-by-month" + OWNER),
    Case("feed", VIEW + "activities/timeline"),
    Case("feed of a deal", VIEW + "activities/timeline?opportunity_id={crm_deal}", check=lambda body: len(body) == 8),
    Case("short feed of a deal", VIEW + "activities/timeline?opportunity_id={crm_deal}&limit=3"),
    Case("feed of an account", f"{VIEW}activities/timeline?account_id={ROWS['oe_crm_account'][0]['id']}"),
    Case("feed too long", VIEW + "activities/timeline?limit=501", expect=422, by="python"),
    Case("touches", VIEW + "activities/summary", check=lambda body: len(body["rows"]) == 3),
    Case(
        "touches of a period",
        VIEW + "activities/summary?date_from=2024-05-02&date_to=2024-05-05",
        check=lambda body: sum(row["total"] for row in body["rows"]) == 4,
    ),
    Case(
        "touches of no period",
        VIEW + "activities/summary?date_from=2024-05-02&date_to=2024-05-01",
        expect=400,
        by="python",
    ),
]

# Writes.


def first(table: str, at: int = 0) -> str:
    return ROWS[table][at]["id"]


API = "/api/v1/crm/"
ACCOUNTS, LEAD_LIST, DEALS = API + "accounts/", API + "leads/", API + "opportunities/"
TOUCHES, STAGES, REASONS = API + "activities/", API + "pipeline-stages/", API + "win-loss-reasons/"
FREE = ACCOUNTS + "{crm_free}"
CONTACTS = ACCOUNT + "/contacts"
COMPUTE = API + "forecasts/compute"
GERMAN = {"Accept-Language": "de"}

NEW_ACCOUNT = {
    "name": "  Neubau AG  ",
    "industry": "Bau",
    "size_category": "enterprise",
    "country": "DE",
    "website": "https://example.org",
    "primary_contact_id": "{crm_contact}",
    "description": "Text",
    "status": "dormant",
    "owner_user_id": "{ann}",
    "tags": [" a ", "ü"],
    "account_type": "private_company",
    "market_segment": "data_centres",
}
NEW_LEAD = {
    "account_id": first("oe_crm_account"),
    "contact_name": "Jo Neu",
    "contact_email": "  New@Example.ORG ",
    "contact_phone": "+49 171 9999999",
    "source": "event",
    "status": "qualifying",
    "assigned_to": "{ben}",
    "qualification_notes": "notes",
}
NEW_DEAL = {
    "account_id": first("oe_crm_account"),
    "title": "Tower",
    "description": "d",
    "estimated_value": "1000.005",
    "currency": " eur ",
    "expected_close_date": "2027-02-01",
    "probability_percent": 33,
    "stage_id": first("oe_crm_pipeline_stage", 1),
    "source": "referral",
    "owner_user_id": "{ann}",
    "status": "open",
    "notes": "n",
    "primary_contact_id": "{crm_contact}",
    "project_id": "{shared}",
    "competitor_names": ["A", " B "],
}
NEW_TOUCH = {
    "account_id": first("oe_crm_account"),
    "opportunity_id": "{crm_deal}",
    "lead_id": "{lead_0}",
    "assigned_user_id": "{ben}",
    "owner_user_id": "{ben}",
    "kind": "call",
    "subject": "Call",
    "body": "Body",
    "due_at": "2027-01-10",
    "completed_at": "2027-01-11T10:00:00",
    "outcome": "positive",
    "external_calendar_event_id": "ev-1",
}
NEW_STAGE = {
    "code": "offer",
    "name": "Offer",
    "display_order": 3,
    "default_probability_percent": 50,
    "is_final": False,
    "is_won": False,
    "is_lost": False,
    "color": "#fff",
}
NEW_REASON = {"code": "late", "label": "Late", "category": "timing", "is_win_reason": True, "is_loss_reason": False}

# Python writes the state of a lead before the deal it became.
IN_STEPS = {"POST /api/v1/crm/leads/{lead_id}/convert"}
BODY = {
    f"POST {ACCOUNTS}": {"name": "Neu"},
    f"PATCH {ACCOUNTS}{{account_id}}": {"name": "Renamed"},
    f"POST {ACCOUNTS}bulk-delete/": {"ids": ["{crm_free}"]},
    f"PUT {ACCOUNTS}{{account_id}}/parent": {"parent_account_id": first("oe_crm_account")},
    f"POST {ACCOUNTS}{{account_id}}/contacts": {"contact_id": "{crm_contact}"},
    f"POST {LEAD_LIST}": {"contact_name": "Jo"},
    f"PATCH {LEAD_LIST}{{lead_id}}": {"qualification_notes": "seen"},
    f"POST {DEALS}": {
        "account_id": first("oe_crm_account"),
        "title": "T",
        "stage_id": first("oe_crm_pipeline_stage", 1),
    },
    f"PATCH {DEALS}{{opportunity_id}}": {"title": "Other"},
    f"POST {DEALS}{{opportunity_id}}/move-stage": {"to_stage_id": "{crm_stage}"},
    f"POST {DEALS}{{opportunity_id}}/lose": {"lost_reason_code": "lost_only"},
    f"POST {DEALS}{{opportunity_id}}/score": {"budget": 50},
    f"POST {LEAD_LIST}{{lead_id}}/convert": {"title": "T"},
    f"POST {TOUCHES}": {"subject": "x"},
    f"PATCH {TOUCHES}{{activity_id}}": {"subject": "y"},
    f"POST {STAGES}": {"code": "new-code", "name": "New"},
    f"PATCH {STAGES}{{stage_id}}": {"name": "Other"},
    f"POST {REASONS}": {"code": "new-reason", "label": "New"},
    f"PATCH {REASONS}{{reason_id}}": {"label": "Other"},
}


def adds(*tables: str, times: int = 1) -> dict[str, int]:
    return {f"INSERT {table}": times for table in tables}


def changes(*tables: str) -> dict[str, int]:
    return {f"UPDATE {table}": 1 for table in tables}


def drops(*tables: str) -> dict[str, int]:
    return {f"DELETE {table}": 1 for table in tables}


def send(name: str, method: str, path: str, body: Any = None, expect: int = 200, **how: Any) -> Case:
    return Case(name, path, method=method, body=body, expect=expect, **({"who": "manager"} | how))


def refused(name: str, method: str, path: str, expect: int, body: Any = None, **how: Any) -> list[Case]:
    """A refusal in two languages."""
    how = {"leaves": {}} | how
    return [
        send(name, method, path, body, expect, **how),
        send(f"{name}, German", method, path, body, expect, headers=GERMAN, **how),
    ]


def removed(name: str, path: str, leaves: dict[str, int] | None = None, **how: Any) -> list[Case]:
    return [
        send(name, "DELETE", path, expect=204, leaves=leaves, **how),
        send(f"{name}, twice", "DELETE", path, expect=204, again=404, leaves=leaves, **how),
        send(f"{name}, at once", "DELETE", path, expect=0, together=4, statuses=(204, 404), leaves=leaves, **how),
    ]


def account_writes() -> list[Case]:
    account, one_deal = "oe_crm_account", ACCOUNTS + first("oe_crm_account", 1)
    plain, new, four = {"name": "Neu"}, adds(account), adds(account, times=4)
    parent = lambda value: {"parent_account_id": value}  # noqa: E731
    linked = {**adds("oe_crm_account_contact"), **changes(account)}
    cases = [
        send("account with every field, audit none", "POST", ACCOUNTS, NEW_ACCOUNT, 201, leaves=new),
        send("account of defaults", "POST", ACCOUNTS, plain, 201, leaves=new),
        send(
            "account of nulls and blanks",
            "POST",
            ACCOUNTS,
            {**plain, "industry": None, "owner_user_id": None, "account_type": "  ", "market_segment": None},
            201,
            leaves=new,
        ),
        send("two accounts of one name", "POST", ACCOUNTS, plain, 201, again=201, leaves=adds(account, times=2)),
        send("accounts at once", "POST", ACCOUNTS, plain, 0, together=4, statuses=(201,), leaves=four),
        send("account of no kind", "POST", ACCOUNTS, {**plain, "account_type": "x"}, 422, by="python", leaves={}),
        send("account of no name", "POST", ACCOUNTS, {"name": " "}, 422, by="python", leaves={}),
        send("account of no owner", "POST", ACCOUNTS, {**plain, "owner_user_id": UNKNOWN}, 0, by="python"),
        send("account rewritten", "PATCH", FREE, NEW_ACCOUNT, leaves=changes(account)),
        send("account emptied", "PATCH", ACCOUNT, {"industry": None, "account_type": "", "tags": []}),
        send("account left alone", "PATCH", ACCOUNT, {}, leaves={}),
        send("account given what it has", "PATCH", FREE, {"name": "9 free"}, leaves=changes(account)),
        send("account renamed at once", "PATCH", FREE, plain, together=4, leaves=changes(account)),
        send("account name null", "PATCH", FREE, {"name": None}, 0, by="python"),
        *refused("unknown account rewritten", "PATCH", ACCOUNTS + UNKNOWN, 404, plain),
        *removed("free account removed", FREE, drops(account)),
        *refused("account with all that uses it", "DELETE", ACCOUNT, 409),
        *refused("account with one of each", "DELETE", one_deal, 409),
        *refused("unknown account removed", "DELETE", ACCOUNTS + UNKNOWN, 404),
        send(
            "free and used accounts removed together, unknown skipped",
            "POST",
            ACCOUNTS + "bulk-delete/",
            {"ids": ["{crm_free}", first(account), first(account, 1), UNKNOWN]},
            leaves=drops(account),
        ),
        send("only unknown accounts removed", "POST", ACCOUNTS + "bulk-delete/", {"ids": [UNKNOWN]}, leaves={}),
        send("accounts removed twice", "POST", ACCOUNTS + "bulk-delete/", {"ids": ["{crm_free}"]}, again=200),
        send("no accounts removed", "POST", ACCOUNTS + "bulk-delete/", {"ids": []}, 422, by="python", leaves={}),
        send("account put under another", "PUT", FREE + "/parent", parent(first(account)), leaves=changes(account)),
        send("account put under nothing", "PUT", ACCOUNTS + first(account, 1) + "/parent", parent(None)),
        send("account parent not named", "PUT", ACCOUNTS + first(account, 1) + "/parent", {}),
        *refused("account under itself", "PUT", FREE + "/parent", 400, parent("{crm_free}")),
        *refused("account under its own child", "PUT", ACCOUNT + "/parent", 400, parent(first(account, 2))),
        *refused("account under nothing on file", "PUT", FREE + "/parent", 404, parent(UNKNOWN)),
        *refused("unknown account put somewhere", "PUT", ACCOUNTS + UNKNOWN + "/parent", 404, parent(None)),
        send("parent that is no id", "PUT", FREE + "/parent", parent("x"), 400, by="python", leaves={}),
        send(
            "first contact becomes primary",
            "POST",
            FREE + "/contacts",
            {"contact_id": "{crm_contact}"},
            201,
            leaves=linked,
        ),
        send(
            "further contact",
            "POST",
            CONTACTS,
            {"contact_id": "{crm_contact}", "role": " buyer "},
            201,
            leaves=adds("oe_crm_account_contact"),
        ),
        send("further contact as primary", "POST", CONTACTS, {"contact_id": "{crm_contact}", "is_primary": True}, 201),
        send("linked contact made primary", "POST", CONTACTS, {"contact_id": "{contact_0}", "is_primary": True}, 201),
        *refused("contact linked twice", "POST", CONTACTS, 409, {"contact_id": "{contact_0}"}),
        *refused("primary made primary", "POST", CONTACTS, 409, {"contact_id": "{contact_1}", "is_primary": True}),
        *refused("unknown contact linked", "POST", CONTACTS, 404, {"contact_id": UNKNOWN}),
        *refused("contact of unknown account", "POST", ACCOUNTS + UNKNOWN + "/contacts", 404, {"contact_id": UNKNOWN}),
        *removed("plain contact unlinked", CONTACTS + "/{contact_0}", drops("oe_crm_account_contact")),
        send(
            "primary contact unlinked",
            "DELETE",
            CONTACTS + "/{contact_1}",
            expect=204,
            leaves={**drops("oe_crm_account_contact"), **changes(account)},
        ),
        *refused("unlinked contact unlinked", "DELETE", CONTACTS + "/{crm_contact}", 404),
    ]
    return cases


def lead_writes() -> list[Case]:
    lead, mine = "oe_crm_lead", LEAD_LIST + "{lead_0}"
    held = LEAD_LIST + first(lead)
    plain, new, moved = {"contact_name": "Jo"}, adds(lead), changes(lead)
    erased = {**changes(lead, "oe_crm_activity"), **adds("oe_core_audit_log", "oe_activity_log")}
    return [
        send("lead with every field", "POST", LEAD_LIST, NEW_LEAD, 201, leaves=new),
        send("lead of defaults", "POST", LEAD_LIST, plain, 201, who="ann", leaves=new),
        send("lead of an empty email", "POST", LEAD_LIST, {**plain, "contact_email": " "}, 201, leaves=new),
        send("leads at once", "POST", LEAD_LIST, plain, 0, together=4, statuses=(201,), leaves=adds(lead, times=4)),
        *refused("lead of a taken email", "POST", LEAD_LIST, 409, {**plain, "contact_email": "JO@example.org"}),
        *refused("lead of a taken short email", "POST", LEAD_LIST, 409, {**plain, "contact_email": "@example.org"}),
        send("lead of no name", "POST", LEAD_LIST, {"contact_name": ""}, 422, by="python", leaves={}),
        send("lead of no account", "POST", LEAD_LIST, {**plain, "account_id": UNKNOWN}, 0, by="python"),
        send("lead rewritten", "PATCH", mine, NEW_LEAD, leaves=moved),
        send(
            "lead of another rewritten, masked",
            "PATCH",
            LEAD_LIST + "{lead_1}",
            {"source": "web"},
            who="ann",
            leaves=moved,
        ),
        send("lead cleared", "PATCH", mine, {"contact_email": None, "contact_phone": None, "assigned_to": None}),
        send("lead keeps its email", "PATCH", mine, {"contact_email": "JO@example.org", "status": "new"}),
        send("lead left alone", "PATCH", mine, {}, leaves={}),
        send("lead rewritten at once", "PATCH", mine, plain, together=4, leaves=moved),
        send("lead status null", "PATCH", mine, {"status": None}, 0, by="python"),
        *refused("lead skips a status", "PATCH", mine, 400, {"status": "converted"}),
        *refused("lead takes a taken email", "PATCH", LEAD_LIST + "{lead_2}", 409, {"contact_email": "jo@example.org"}),
        *refused("unknown lead rewritten", "PATCH", LEAD_LIST + UNKNOWN, 404, plain),
        *removed("free lead removed", LEAD_LIST + "{lead_2}", drops(lead)),
        *refused("lead with a deal and a touch", "DELETE", held, 409),
        *refused("unknown lead removed", "DELETE", LEAD_LIST + UNKNOWN, 404),
        send("lead disqualified", "POST", mine + "/disqualify", leaves=moved),
        send("lead disqualified twice", "POST", mine + "/disqualify", again=400, leaves=moved),
        send("lead disqualified at once", "POST", mine + "/disqualify", expect=0, together=4, statuses=(200, 400)),
        *refused("disqualified from no status", "POST", LEAD_LIST + first(lead, 3) + "/disqualify", 400),
        *refused("unknown lead disqualified", "POST", LEAD_LIST + UNKNOWN + "/disqualify", 404),
        send(
            "lead erased with its touch, audit and activity row", "POST", held + "/forget", who="admin", leaves=erased
        ),
        send(
            "lead erased without touches, audit and activity row",
            "POST",
            mine + "/forget",
            who="admin",
            leaves={**moved, **adds("oe_core_audit_log", "oe_activity_log")},
        ),
        send("lead erased twice", "POST", held + "/forget", who="admin", again=200),
        send("lead erased by a manager", "POST", held + "/forget", expect=403, leaves={}),
        *refused("unknown lead erased", "POST", LEAD_LIST + UNKNOWN + "/forget", 404, who="admin"),
    ]


def deal_writes() -> list[Case]:
    deal, plain = "oe_crm_opportunity", BODY[f"POST {DEALS}"]
    new = adds(deal, "oe_crm_opportunity_stage_history")
    four = adds(deal, "oe_crm_opportunity_stage_history", times=4)
    closed = {**plain, "stage_id": first("oe_crm_pipeline_stage")}
    return [
        send("deal with every field and its history row", "POST", DEALS, NEW_DEAL, 201, leaves=new),
        send("deal of defaults and its history row", "POST", DEALS, plain, 201, leaves=new),
        send("deals at once", "POST", DEALS, plain, 0, together=4, statuses=(201,), leaves=four),
        send("deal born won", "POST", DEALS, {**plain, "status": "won"}, 400, by="python", leaves={}),
        send("deal born on a closing stage", "POST", DEALS, closed, 400, by="python", leaves={}),
        *refused("deal of no stage on file", "POST", DEALS, 400, {**plain, "stage_id": UNKNOWN}),
        *refused("deal of no account on file", "POST", DEALS, 400, {**plain, "account_id": UNKNOWN}),
        send("deal of less than nothing", "POST", DEALS, {**plain, "estimated_value": "-1"}, 422, by="python"),
        send("deal too large", "POST", DEALS, {**plain, "estimated_value": "1000000000000001"}, 422, by="python"),
        send("deal of no currency code", "POST", DEALS, {**plain, "currency": "eu"}, 422, by="python", leaves={}),
        *removed("open deal removed with what hangs on it", DEALS + "{crm_deal}"),
        *refused("won deal removed", "DELETE", DEALS + "{crm_won}", 409),
        *refused("unknown deal removed", "DELETE", DEALS + UNKNOWN, 404),
    ]


def touch_writes() -> list[Case]:
    touch, one_of_them = "oe_crm_activity", TOUCHES + first("oe_crm_activity")
    new = adds(touch)
    return [
        send("touch with every field, owned by the sender", "POST", TOUCHES, NEW_TOUCH, 201, leaves=new),
        send("touch of defaults", "POST", TOUCHES, {}, 201, leaves=new),
        send("touches at once", "POST", TOUCHES, {}, 0, together=4, statuses=(201,), leaves=adds(touch, times=4)),
        send("touch of no kind", "POST", TOUCHES, {"kind": "x"}, 422, by="python", leaves={}),
        send("touch of no deal on file", "POST", TOUCHES, {"opportunity_id": UNKNOWN}, 0, by="python"),
        send("touch rewritten", "PATCH", one_of_them, {**NEW_TOUCH, "kind": "task"}, leaves=changes(touch)),
        send("touch cleared", "PATCH", one_of_them, {"due_at": None, "outcome": None, "assigned_user_id": None}),
        send("touch left alone", "PATCH", one_of_them, {}, leaves={}),
        send("touch rewritten at once", "PATCH", one_of_them, {"body": "b"}, together=4, leaves=changes(touch)),
        send("touch body null", "PATCH", one_of_them, {"body": None}, 0, by="python"),
        *refused("unknown touch rewritten", "PATCH", TOUCHES + UNKNOWN, 404, {}),
        *removed("touch removed", one_of_them, drops(touch)),
        *refused("unknown touch removed", "DELETE", TOUCHES + UNKNOWN, 404),
    ]


def list_writes() -> list[Case]:
    stage, reason = "oe_crm_pipeline_stage", "oe_crm_win_loss_reason"
    free, used = STAGES + "{crm_stage}", STAGES + first(stage)
    kept = REASONS + first(reason, 4)
    return [
        send("stage with every field", "POST", STAGES, NEW_STAGE, 201, leaves=adds(stage)),
        send("stage of defaults", "POST", STAGES, BODY[f"POST {STAGES}"], 201, leaves=adds(stage)),
        send("stage of a taken code", "POST", STAGES, {"code": "free", "name": "x"}, 0, by="python", leaves={}),
        send("stage out of range", "POST", STAGES, {**NEW_STAGE, "default_probability_percent": 101}, 422, by="python"),
        send(
            "stage rewritten", "PATCH", free, {k: v for k, v in NEW_STAGE.items() if k != "code"}, leaves=changes(stage)
        ),
        send("stage left alone", "PATCH", free, {}, leaves={}),
        send("stage name null", "PATCH", free, {"name": None}, 0, by="python"),
        *refused("unknown stage rewritten", "PATCH", STAGES + UNKNOWN, 404, {}),
        *removed("free stage removed", free, drops(stage)),
        send("stage with deals removed", "DELETE", used, expect=0, by="python"),
        *refused("unknown stage removed", "DELETE", STAGES + UNKNOWN, 404),
        send("reason with every field", "POST", REASONS, NEW_REASON, 201, leaves=adds(reason)),
        send("reason of defaults", "POST", REASONS, BODY[f"POST {REASONS}"], 201, leaves=adds(reason)),
        send("reason of no category", "POST", REASONS, {**NEW_REASON, "category": "x"}, 422, by="python", leaves={}),
        send(
            "reason rewritten",
            "PATCH",
            kept,
            {k: v for k, v in NEW_REASON.items() if k != "code"},
            leaves=changes(reason),
        ),
        send("reason left alone", "PATCH", kept, {}, leaves={}),
        *refused("unknown reason rewritten", "PATCH", REASONS + UNKNOWN, 404, {}),
        *removed("reason removed", kept),
        *refused("unknown reason removed", "DELETE", REASONS + UNKNOWN, 404),
    ]


def forecast_writes() -> list[Case]:
    new, ahead = adds("oe_crm_forecast"), COMPUTE + "?period=2027-Q1"
    return [
        send("forecast filed", "POST", ahead, leaves=new),
        send("forecast of an owner", "POST", ahead + "&owner_user_id={ann}", leaves=new),
        send("forecast of a quarter with blank and two currencies", "POST", COMPUTE + "?period=2026-Q4", leaves=new),
        send("forecast of an empty quarter", "POST", COMPUTE + "?period=2001-Q2", leaves=new),
        send("forecast computed twice", "POST", ahead, again=200, leaves={**new, **changes("oe_crm_forecast")}),
        send("forecast of no quarter", "POST", COMPUTE + "?period=2027-Q5", expect=422, by="python", leaves={}),
        send("forecast of no period", "POST", COMPUTE, expect=422, by="python", leaves={}),
    ]


CASES += [*account_writes(), *lead_writes(), *deal_writes(), *touch_writes(), *list_writes(), *forecast_writes()]
FORECAST = VIEW + "forecasts/"
SAMPLES = VIEW + "accounts/samples/"
TOLD = "oe_integrations_delivery"
WON = {"UPDATE oe_crm_opportunity": 1, f"INSERT {TOLD}": 2, f"UPDATE {TOLD}": 2}


def win(name: str, deal: str = "{crm_deal}", body: Any = None, **more: Any) -> Case:
    if more.get("expect", 200) == 200:
        more.setdefault("leaves", WON)
    return Case(name, f"{VIEW}opportunities/{deal}/win", who="manager", method="POST", body=body or {}, **more)


CASES += [
    Case("forecast on file", FORECAST + "2025-Q1", check=lambda body: body["by_currency"][1]["total"] == "1000.10"),
    Case("forecast never checked", FORECAST + "2025-Q2", check=lambda body: body["mixed_currency"] is None),
    Case("forecast of an owner on file", FORECAST + "2025-Q3" + OWNER, check=lambda body: body["by_currency"] == []),
    Case("forecast with an odd amount", FORECAST + "2025-Q4", by="python"),
    Case("forecast of no quarter", FORECAST + "soon", expect=422, by="python"),
    Case("forecast of no owner", FORECAST + "2025-Q1?owner_user_id=ann", expect=422, by="python"),
    win("a deal won", check=lambda body: body["weighted_value"] == "1000.10" and body["probability_percent"] == 100),
    win("a deal won on a day", body={"won_at": "2026-02-31", "win_reason_code": None, "other": 1}),
    win("a deal won for a reason", "{deal_full}", {"win_reason_code": "won_by_price"}),
    win("a deal of no value won", "{deal_2}"),
    win("a deal won twice", again=400),
    win(
        "a deal won at once",
        expect=0,
        together=3,
        statuses=(200, 400),
        python_repeats=True,
        leaves={"UPDATE oe_crm_opportunity": 1, f"INSERT {TOLD}": 2},
    ),
    win("a won deal", "{deal_3}", expect=400),
    win("a lost deal", "{deal_7}", expect=400),
    win("a deal given up", "{deal_11}", expect=400),
    win("a deal won for no known reason", body={"win_reason_code": "Glück"}, expect=400),
    win("a deal won for a reason to lose", body={"win_reason_code": "lost_only"}, expect=400),
    win("a deal won for an empty reason", body={"win_reason_code": ""}, expect=400),
    win("no deal won", "{nowhere}", expect=404),
    win("a deal won on no day", body={"won_at": "soon"}, expect=422, by="python"),
    win("a deal won for a long reason", body={"win_reason_code": "x" * 65}, expect=422, by="python"),
    Case("a deal won by a viewer", f"{VIEW}opportunities/{{crm_deal}}/win", "viewer", 403, method="POST", body={}),
    # The samples come last: they would change the lists above.
    Case("no samples", SAMPLES, who="admin", check=lambda body: body == {"accounts": 0, "kept": 0}),
    Case("samples for no administrator", SAMPLES, who="manager", expect=403),
    Case(
        "samples in use and not",
        SAMPLES,
        who="admin",
        before=add_samples,
        check=lambda body: body == {"accounts": 2, "kept": 7},
    ),
    Case("a sample name with a line break", SAMPLES, who="admin", before=add_odd_sample, by="python"),
]


DEAL, STEP, TOUCH = ("oe_crm_opportunity", "oe_crm_opportunity_stage_history", "oe_crm_activity")
#: The one event, as the webhook hears it.
HEARD = {f"INSERT {TOLD}": 1, f"UPDATE {TOLD}": 1}
#: The seconds since a step of last year, which the two servers count at different moments.
SECONDS = r"^\d{7,9}$"


def conversions() -> list[Case]:
    path, lonely = (LEAD_LIST + "{lead_ready}/convert", LEAD_LIST + "{lead_homeless}/convert")
    made = adds(DEAL, STEP) | changes("oe_crm_lead") | HEARD
    full = {
        "account_id": "{crm_free}",
        "title": "  Halle  ",
        "estimated_value": "1000.005",
        "currency": " chf ",
        "expected_close_date": "2026-02-31",
        "stage_id": "{crm_stage}",
        "probability_percent": 33,
        "description": "Zwei Häuser",
    }
    return [
        send("lead becomes a deal", "POST", path, {"title": "T"}, 201, leaves=made),
        send("lead becomes a deal with every field", "POST", path, full, 201, leaves=made),
        send("lead of no account becomes a deal", "POST", lonely, full, 201, leaves=made),
        send("lead becomes a deal twice", "POST", path, {"title": "T"}, 201, again=400, leaves=made),
        *refused("lead without an account becomes a deal", "POST", lonely, 400, {"title": "T"}),
        *refused("new lead becomes a deal", "POST", LEAD_LIST + "{lead_0}/convert", 400, {"title": "T"}),
        *refused("unknown lead becomes a deal", "POST", LEAD_LIST + UNKNOWN + "/convert", 404, {"title": "T"}),
        *refused("lead becomes a deal of no stage", "POST", path, 400, {"title": "T", "stage_id": UNKNOWN}),
        *refused("lead becomes a deal of no customer", "POST", path, 400, {"title": "T", "account_id": UNKNOWN}),
        send(
            "lead becomes a deal on a closing stage",
            "POST",
            path,
            {"title": "T", "stage_id": first("oe_crm_pipeline_stage")},
            400,
            by="python",
            leaves={},
        ),
        send("lead becomes a deal of no title", "POST", path, {"title": " "}, 422, by="python", leaves={}),
    ]


def deal_changes() -> list[Case]:
    path, old = DEALS + "{crm_deal}", DEALS + first(DEAL)
    every = {
        "title": " Neu ",
        "description": "",
        "estimated_value": "10.005",
        "currency": "usd",
        "expected_close_date": None,
        "probability_percent": 50,
        "source": "event",
        "owner_user_id": None,
        "status": "open",
        "notes": "n",
        "primary_contact_id": None,
        "project_id": None,
        "competitor_names": ["B", " A "],
    }
    moved = adds(STEP) | changes(DEAL) | HEARD
    return [
        send("deal rewritten", "PATCH", path, every, leaves=changes(DEAL)),
        send("deal of another value", "PATCH", path, {"estimated_value": "33.33"}, leaves=changes(DEAL)),
        send("deal of another chance", "PATCH", path, {"probability_percent": 7}, leaves=changes(DEAL)),
        send("deal left alone", "PATCH", path, {}, leaves={}),
        send("deal given up", "PATCH", path, {"status": "abandoned"}, leaves=changes(DEAL)),
        send("deal to another stage by a change", "PATCH", path, {"stage_id": "{crm_stage}"}, leaves=moved),
        send("deal to its own stage by a change", "PATCH", path, {"stage_id": first("oe_crm_pipeline_stage", 1)}),
        send("won deal renamed", "PATCH", DEALS + "{crm_won}", {"title": "Won"}, leaves=changes(DEAL)),
        send("deal to no stage by a change", "PATCH", path, {"stage_id": UNKNOWN}, 400, by="python", leaves={}),
        send("deal title null", "PATCH", path, {"title": None}, 0, by="python"),
        *refused("won deal of another value", "PATCH", DEALS + "{crm_won}", 400, {"estimated_value": 1}),
        *refused("won deal reopened", "PATCH", DEALS + "{crm_won}", 400, {"status": "open"}),
        *refused("deal won by a change", "PATCH", path, 400, {"status": "won"}),
        *refused("unknown deal rewritten", "PATCH", DEALS + UNKNOWN, 404, {"title": "x"}),
        send("deal moved", "POST", path + "/move-stage", {"to_stage_id": "{crm_stage}"}, leaves=moved),
        send(
            "deal moved with a history",
            "POST",
            old + "/move-stage",
            {"to_stage_id": "{crm_stage}"},
            leaves=moved,
            random=SECONDS,
        ),
        send(
            "deal moved with a chance",
            "POST",
            path + "/move-stage",
            {"to_stage_id": "{crm_stage}", "override_probability_percent": 55},
            leaves=moved,
        ),
        send(
            "deal moved nowhere",
            "POST",
            path + "/move-stage",
            {"to_stage_id": first("oe_crm_pipeline_stage", 1)},
            leaves={},
        ),
        send(
            "deal moved at once",
            "POST",
            path + "/move-stage",
            {"to_stage_id": "{crm_stage}"},
            0,
            together=3,
            statuses=(200,),
            python_repeats=True,
            leaves=adds(STEP, TOLD) | changes(DEAL),
        ),
        *refused("deal moved to no stage", "POST", path + "/move-stage", 400, {"to_stage_id": UNKNOWN}),
        *refused(
            "deal moved to a closing stage",
            "POST",
            path + "/move-stage",
            400,
            {"to_stage_id": first("oe_crm_pipeline_stage")},
        ),
        *refused("won deal moved", "POST", DEALS + "{crm_won}/move-stage", 400, {"to_stage_id": "{crm_stage}"}),
        *refused("unknown deal moved", "POST", DEALS + UNKNOWN + "/move-stage", 404, {"to_stage_id": "{crm_stage}"}),
    ]


def losses_and_scores() -> list[Case]:
    path, score, quiet = (DEALS + "{crm_deal}/lose", DEALS + "{crm_deal}/score", DEALS + "{deal_2}/score")
    lost, scored = changes(DEAL) | HEARD, adds(TOUCH) | changes(DEAL) | HEARD
    four = {"budget": 90, "authority": 80, "need": 120, "timeline": -3}
    return [
        send("deal lost", "POST", path, {"lost_reason_code": "lost_only"}, leaves=lost),
        send(
            "deal lost on a day", "POST", path, {"lost_reason_code": "lost_only", "lost_at": "2026-02-31"}, leaves=lost
        ),
        send("deal lost twice", "POST", path, {"lost_reason_code": "lost_only"}, again=400, leaves=lost),
        *refused("deal lost for no known reason", "POST", path, 400, {"lost_reason_code": "Glück"}),
        *refused("deal lost for a reason to win", "POST", path, 400, {"lost_reason_code": "won_by_price"}),
        *refused("won deal lost", "POST", DEALS + "{crm_won}/lose", 400, {"lost_reason_code": "lost_only"}),
        *refused("unknown deal lost", "POST", DEALS + UNKNOWN + "/lose", 404, {"lost_reason_code": "lost_only"}),
        send("deal lost for an empty reason", "POST", path, {"lost_reason_code": ""}, 422, by="python", leaves={}),
        # The owner of this deal is told of the score.
        send("deal scored", "POST", score, four, check=lambda body: body["total"] == 72.0 and body["band"] == "warm"),
        send("deal of nobody scored", "POST", quiet, four, leaves=scored),
        send("deal scored with nothing", "POST", quiet, {}, leaves=scored, check=lambda body: body["band"] == "cold"),
        send(
            "deal scored by own weights",
            "POST",
            quiet,
            {**four, "weights": {"budget": 1, "authority": 3, "need": 4, "other": "x"}},
            leaves=scored,
            check=lambda body: body["weights"] == {"budget": 12, "authority": 38, "need": 50, "timeline": 0},
        ),
        send("deal scored in the middle", "POST", quiet, {"authority": 50, "weights": {}}, leaves=scored),
        send("deal scored by words", "POST", quiet, {"budget": "much"}, 400, by="python", leaves={}),
        send("deal scored by a text", "POST", quiet, {"budget": "7"}, by="python", leaves=scored),
        send("deal scored by a list of weights", "POST", quiet, {"weights": [1]}, 400, by="python", leaves={}),
        *refused("unknown deal scored", "POST", DEALS + UNKNOWN + "/score", 404, four),
    ]


CASES += [*conversions(), *deal_changes(), *losses_and_scores()]
