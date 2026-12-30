"""Customers: the generated rows and cases, and enough deals to measure."""

from datetime import UTC, datetime, timedelta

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
    await people_and_leads(world)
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
