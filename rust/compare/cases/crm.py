"""Customers: the generated rows and cases, and enough deals to measure."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from generated.crm import CASES as WRITTEN
from generated.crm import ROWS
from kit import Case, World, put

TABLES = [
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


async def people_and_leads(world: World) -> None:
    """Contacts of the first account, a hierarchy under it and leads with something to hide."""
    account = ROWS["oe_crm_account"][0]["id"]
    contacts = (
        ("Anna", "Berg", None, "anna@example.org", "+49 30 1234567", False, 3),
        (None, None, "Bau GmbH", None, None, True, 2),
        (" ", None, None, "nur@example.org", "0301234", False, 1),
    )
    for first, last, company, email, phone, primary, day in contacts:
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
    Case("accounts in order", LISTS[0], check=lambda body: [row["name"][0] for row in body] == list("01234")),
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
    Case("stages", VIEW + "pipeline-stages/", check=lambda body: len(body) == 5),
    Case("board", VIEW + "pipeline/kanban", check=lambda body: len(body["columns"]) == 5),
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
