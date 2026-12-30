"""Contacts: the address book of each caller, its search, figures and tags."""

import json
from datetime import UTC, datetime, timedelta

from kit import Case, Reader, World

TABLES = ["oe_contacts_contact"]
ROOT = "/api/v1/contacts/"
SEARCH, COMPANY, STATS, TAGS = ROOT + "search/", ROOT + "by-company/", ROOT + "stats/", ROOT + "tags/"
START = datetime(2026, 3, 2, 7, 0, 0, 340000, tzinfo=UTC)
ID = "c0470000-0000-4000-8000-{:012d}"

ONE = ROOT + "{}"
#: The record of the general cases is ann's.
READERS = {"/api/v1/contacts/{contact_id}": Reader(("ann",), refused=403)}


async def seed(world: World) -> None:
    ann, ben = world.people["ann"], world.people["ben"]
    shared, foreign = world.projects["shared"], world.projects["foreign"]
    # number, tenant, author, company, last name, kind, country, active, project, tags
    for number, tenant, author, company, last, kind, country, active, project, tags in (
        (1, ann, ann, "Bau «Ü» GmbH", "Zimmer", "legal_entity", "DE", True, shared, ["paid", "de"]),
        (2, ann, ben, "Alpha Works", "Young", None, "DE", True, None, ["de"]),
        (3, None, ann, None, "Xaver", "natural_person", "AT", True, None, ["paid", "", 7]),
        (4, ann, ann, "  ", "Weber", None, None, True, shared, []),
        (5, ben, ann, "Bens Yard", "Vogel", None, "FR", True, foreign, ["fr"]),
        (6, ann, ann, "Closed Co", "Unger", None, "DE", False, None, ["old"]),
        (7, None, None, "Orphan Ltd", "Toth", None, "DE", True, None, ["de"]),
        (8, ann, ann, "Alpha Works", "Sommer", "natural_person", "CH", True, None, []),
    ):
        metadata = {"tags": tags, "share": 0.5}
        if project is not None:
            metadata["project_id"] = project
        await world.add(
            "oe_contacts_contact",
            id=ID.format(number),
            contact_type="client" if number % 2 else "supplier",
            is_platform_user=number == 1,
            user_id=ben if number == 1 else None,
            first_name="Uta" if number != 2 else None,
            last_name=last,
            company_name=company,
            legal_name=None,
            party_kind=kind,
            country_code=country,
            address=json.dumps({"street": "Weg 1", "floor": None}) if number == 1 else None,
            billing_address=None,
            primary_email=f"contact{number}@example.com",
            primary_phone="+49 1" if number == 1 else None,
            certifications=json.dumps([{"name": "ISO"}, "other"] if number == 1 else []),
            insurance=json.dumps([]),
            prequalification_status="approved" if number < 4 else None,
            qualified_until="2027-01-01" if number < 3 else None,
            payment_terms_days="30" if number == 1 else None,
            currency_code="EUR" if number == 1 else None,
            name_translations=json.dumps({"de": "Bau"}) if number == 1 else None,
            notes="Zeile «Ü»\n" if number == 1 else None,
            is_active=active,
            tenant_id=tenant,
            created_by=author,
            metadata=json.dumps(metadata),
            module_tags=json.dumps(["broker"] if number == 1 else []),
            custom_properties=json.dumps({"broker": {"rate": 2}} if number == 1 else {}),
            created_at=START + timedelta(days=number),
        )


def ids(*numbers: int):  # noqa: ANN201
    """An admin also sees the contacts that belong to nobody, which other modules seed."""
    return lambda body: [i["id"] for i in body["items"] if i["id"][:8] == ID[:8]] == [ID.format(n) for n in numbers]


EMPTY = [
    Case("an empty address book", ROOT, check=lambda body: body["items"] == [] and body["total"] == 0),
    Case("no tags", TAGS, check=lambda body: body == {"items": []}),
    Case("no figures", STATS, check=lambda body: body["total"] == 0),
]
CASES = [
    Case("own contacts, newest first", ROOT, check=ids(8, 5, 4, 3, 2, 1)),
    Case("another person's book", ROOT, who="ben", check=ids(5, 2)),
    Case("an admin sees every one", ROOT, who="admin", check=ids(8, 7, 5, 4, 3, 2, 1)),
    Case("contacts, German", ROOT, headers={"Accept-Language": "de"}),
    Case("inactive contacts", ROOT + "?is_active=false", check=ids(6)),
    Case("contacts of one type", ROOT + "?contact_type=supplier", check=ids(8, 4, 2)),
    Case("contacts of one country", ROOT + "?country_code=DE", check=ids(2, 1)),
    Case("contacts of a country that is none", ROOT + "?country_code=", check=ids()),
    Case("contacts of a project", ROOT + "?project_id={shared}", check=ids(4, 1)),
    Case("contacts of a foreign project", ROOT + "?project_id={foreign}", who="stranger", expect=404),
    Case("contacts of a project that is none", ROOT + "?project_id=nothing", expect=422, by="python"),
    Case("oldest first", ROOT + "?sort_by=created_at&sort_order=asc", check=ids(1, 2, 3, 4, 5, 8)),
    Case("by last name", ROOT + "?sort_by=last_name&sort_order=asc", check=ids(8, 5, 4, 3, 2, 1)),
    Case("by email, from the end", ROOT + "?sort_by=email", check=ids(8, 5, 4, 3, 2, 1)),
    Case("by an unknown field", ROOT + "?sort_by=nothing&sort_order=asc", by="python"),
    Case("a sort direction that is none", ROOT + "?sort_order=up", expect=422, by="python"),
    Case("a page of contacts", ROOT + "?offset=1&limit=2", check=ids(5, 4)),
    Case("a page past the end", ROOT + "?offset=50", check=ids()),
    Case("a limit too large", ROOT + "?limit=501", expect=422, by="python"),
    Case("a cursor is Python's", ROOT + "?cursor=", by="python"),
    Case("a tag filter is Python's", ROOT + "?tag=de", by="python"),
    Case("search by company", SEARCH + "?q=alpha", check=ids(8, 2)),
    Case("search by mail", SEARCH + "?q=contact3%40", check=ids(3)),
    Case("search for companies only", SEARCH + "?q=example&companies_only=true", check=ids(5, 2, 1)),
    Case("search that finds nothing", SEARCH + "?q=nothing-here", check=ids()),
    Case("search of one type, paged", SEARCH + "?q=a&contact_type=client&limit=1", check=lambda b: b["limit"] == 1),
    Case("search as an admin", SEARCH + "?q=orphan", who="admin", check=ids(7)),
    Case("search without a word", SEARCH, expect=422, by="python"),
    Case("search with an empty word", SEARCH + "?q=", expect=422, by="python"),
    Case("one company, any case", COMPANY + "?company_name=ALPHA%20works", check=ids(8, 2)),
    Case("a company that is none", COMPANY + "?company_name=nobody", check=ids()),
    Case("no company named", COMPANY, expect=422, by="python"),
    Case("figures", STATS, check=lambda b: b["total"] == 6 and b["with_expiring_prequalification"] == 2),
    Case("figures of an admin", STATS, who="admin", check=lambda b: b["total"] >= 7),
    Case("figures of a project", STATS + "?project_id={shared}", check=lambda b: b["total"] == 2),
    Case("figures of a foreign project", STATS + "?project_id={foreign}", who="stranger", expect=404),
    Case(
        "tags by use then name",
        TAGS,
        check=lambda b: [(t["tag"], t["count"]) for t in b["items"]] == [("de", 2), ("paid", 2), ("fr", 1)],
    ),
    Case("one tag only", TAGS + "?limit=1", check=lambda b: len(b["items"]) == 1),
    Case("too many tags asked", TAGS + "?limit=201", expect=422, by="python"),
    Case("one contact with every field", ONE.format(ID.format(1))),
    Case("a contact recorded before tenants", ONE.format(ID.format(3))),
    Case("an admin opens any contact", ONE.format(ID.format(5)), who="admin"),
    Case("somebody else's contact", ONE.format(ID.format(5)), expect=403, by="python"),
    Case("a contact written for another's book", ONE.format(ID.format(5)), who="ben"),
    Case("unknown contact", ONE.format(ID.format(999)), expect=404, by="python"),
    Case("contact id that is none", ONE.format("nothing"), expect=0, by="python"),
]
