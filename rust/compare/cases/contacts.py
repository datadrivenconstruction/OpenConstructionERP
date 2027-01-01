"""Contacts: the address book of each caller, its search, figures and tags."""

import json
from datetime import UTC, datetime, timedelta

from kit import (
    Case,
    Reader,
    World,
    as_sent,
)

REVIEW_TABLE = "oe_contacts_party_review"
TABLES = [
    REVIEW_TABLE,
    "oe_tendering_bid_invitation",
    "oe_tendering_bid",
    "oe_tendering_package",
    "oe_contacts_contact",
    "oe_core_audit_log",
]
ROOT = "/api/v1/contacts/"
SEARCH, COMPANY, STATS, TAGS = ROOT + "search/", ROOT + "by-company/", ROOT + "stats/", ROOT + "tags/"
START = datetime(2026, 3, 2, 7, 0, 0, 340000, tzinfo=UTC)
ID = "c0470000-0000-4000-8000-{:012d}"

ONE = ROOT + "{}"
#: The record of the general cases is ann's.
READERS = {
    "/api/v1/contacts/{contact_id}": Reader(("ann",), refused=403),
    "DELETE /api/v1/contacts/{contact_id}": Reader(("manager",), refused=403, by="rust"),
    "/api/v1/contacts/parties/review/{review_id}/reject/": Reader(("ann",), refused=404),
}
#: Contacts of the manager, who may remove his own: one with a tenant, one from before there were any.
HELD, UNTENANTED = (f"c0470001-0000-4000-8000-{at:012d}" for at in (1, 2))


REVIEWS = [f"c0480000-0000-4000-8000-{at:012d}" for at in range(1, 7)]


async def reviews(world: World) -> None:
    """Suggested links of ann's contacts to records of a project of hers."""
    package = await world.fill("oe_tendering_package", project_id=world.projects["mine"], name="P", metadata="{}")
    invitation = await world.fill(
        "oe_tendering_bid_invitation", package_id=package, company_name="Dach Ü", email="a@example.com",
    )  # fmt: skip
    bid = await world.fill(
        "oe_tendering_bid", package_id=package, company_name="Gerüst", contact_email="", metadata="{}"
    )
    for at, (kind, record, contact, state) in enumerate(
        (
            ("tender_invitation", invitation, 1, "pending"),
            ("tender_bid", bid, 3, "pending"),
            ("tender_bid", ID.format(900), 4, "pending"),
            ("portal_user", ID.format(901), 2, "pending"),
            ("tender_invitation", invitation, 2, "confirmed"),
        )
    ):
        await world.fill(
            REVIEW_TABLE, id=REVIEWS[at], entity_type=kind, entity_id=record, contact_id=ID.format(contact),
            method="name", confidence=0.6, reason="weak", status=state, owner_id=world.people["ann"],
        )  # fmt: skip


def rejected(name: str, review: str, expect: int = 200, **how) -> Case:
    how.setdefault("leaves", {f"UPDATE {REVIEW_TABLE}": 1} if expect == 200 else {})
    path = ROOT + f"parties/review/{review}/reject/"
    return Case(f"reject {name}", path, method="POST", expect=expect, **how)


async def held_by_manager(world: World) -> None:
    who = world.people["manager"]
    for row, tenant in ((HELD, who), (UNTENANTED, None)):
        await world.fill(
            "oe_contacts_contact", id=row, tenant_id=tenant, created_by=who, contact_type="client", is_active=True,
            company_name="Managers Yard", created_at=START,
        )  # fmt: skip


async def seed(world: World) -> None:
    await held_by_manager(world)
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
    await reviews(world)

    await seed_picker(world)
    await seed_reviews(world)


async def seed_picker(world: World) -> None:
    """Who works where: on a project of ann, on one of ben, and one who has left."""
    for number, project, active in ((5, "mine", True), (7, "mine", True), (6, "mine", True), (8, "mine", False)):
        await world.fill(
            "oe_teams_roster_member",
            id=ID.format(100 + number),
            project_id=world.projects[project],
            contact_id=ID.format(number),
            display_name=f"Person {number}",
            is_active=active,
        )


async def seed_reviews(world: World) -> None:
    await world.fill(
        "oe_portal_user", id=ID.format(201), email="portal@example.com", full_name="Zoë Portal", portal_role="client"
    )
    for number, kind, entity, contact, confidence, status, owner in (
        (1, "portal_user", ID.format(201), 1, 0.5, "pending", "ann"),
        (2, "portal_user", ID.format(299), 4, 0.9, "pending", "ann"),
        (3, "tender_bid", ID.format(299), 3, 0.7, "pending", "ann"),
        (4, "tender_invitation", ID.format(299), 2, 0.7, "confirmed", "ann"),
        (5, "other", ID.format(201), 7, 1.0, "pending", "ben"),
        (6, "portal_user", ID.format(201), 5, 0.6, "rejected", None),
    ):
        await world.add(
            "oe_contacts_party_review",
            id=ID.format(300 + number),
            entity_type=kind,
            entity_id=entity,
            contact_id=ID.format(contact),
            method="name",
            confidence=confidence,
            reason="weak",
            status=status,
            owner_id=world.people[owner] if owner else None,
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
    Case("a page of contacts", ROOT + "?contact_type=client&offset=1&limit=2", check=lambda b: len(b["items"]) == 2),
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
    Case("figures", STATS, check=lambda b: b["total"] >= 6 and b["with_expiring_prequalification"] == 2),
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
    rejected("an invitation", REVIEWS[0]),
    rejected("a bid without an address", REVIEWS[1]),
    rejected("a record that is gone", REVIEWS[2]),
    rejected("a portal account that is gone", REVIEWS[3]),
    rejected("as administrator", REVIEWS[0], who="admin"),
    rejected("decided already", REVIEWS[4], 409, by="python"),
    rejected("of another owner", REVIEWS[0], 404, who="ben", by="python"),
    rejected("unknown", REVIEWS[5], 404, by="python"),
    rejected("as viewer", REVIEWS[0], 403, who="viewer"),
]


NEW = {"contact_type": "supplier", "company_name": " Kran & Sohn «Ü» ", "primary_email": "Info@Kran.Example"}
FULL = {
    **NEW,
    "primary_email": "full@kran.example",
    "is_platform_user": True,
    "first_name": "Ana",
    "last_name": "Ölz",
    "legal_name": "Kran GmbH",
    "party_kind": "legal_entity",
    "vat_number": "DE123456789",
    "tax_office": "Wiesloch",
    "country_code": "DE",
    "address": {"street": "Ringstraße 1", "floor": 2},
    "billing_address": {},
    "primary_phone": "+49 170 1234567",
    "website": "https://kran.example",
    "certifications": [{"name": "ISO 9001"}],
    "insurance": ["Haftpflicht"],
    "prequalification_status": "approved",
    "qualified_until": "2027-01-31",
    "payment_terms_days": "30",
    "currency_code": "EUR",
    "name_translations": {"de": "Kran"},
    "notes": "Zeile",
    "metadata": {"tags": ["neu"]},
}
MADE = {"INSERT oe_contacts_contact": 1, "INSERT oe_core_audit_log": 1, "INSERT oe_activity_log": 1}
PUT_AWAY = {"UPDATE oe_contacts_contact": 1, "INSERT oe_core_audit_log": 1, "INSERT oe_activity_log": 1}


def new(name: str, sent: dict, expect: int = 201, **how) -> Case:  # noqa: ANN001, ANN003
    return Case(name, ROOT, method="POST", body=sent, expect=expect, **how)


def drop(name: str, number: int | str, expect: int = 204, **how) -> Case:  # noqa: ANN001, ANN003
    return Case(
        name,
        ONE.format(ID.format(number) if isinstance(number, int) else number),
        method="DELETE",
        expect=expect,
        **how,
    )


BODY = {"POST " + ROOT: NEW}
BASE = {"DELETE " + ROOT + "{contact_id}": ONE.format(HELD)}
CASES += [
    new("a contact with every field", FULL, leaves=MADE),
    new("a contact with a company only", NEW, leaves=MADE),
    new("a person", {"contact_type": "lead", "first_name": "Ana", "last_name": "Ölz"}, leaves=MADE),
    new("a nameless contact", {"contact_type": "lead"}, leaves=MADE),
    new("the same address again", NEW, again=409, leaves=MADE),
    new("a type Python does not know", {"contact_type": "x"}, 422, by="python"),
    new("an address that is none", {**NEW, "primary_email": "x@y"}, 422, by="python"),
    new("a contact, viewer", NEW, 403, who="viewer", leaves={}),
    new("a contact, no sign-in", NEW, 401, who=None),
    drop("put a contact away", HELD, leaves=dict.fromkeys(PUT_AWAY, 2), again=204),
    drop("an admin puts one away", 5, who="admin", leaves=PUT_AWAY),
    drop("put away what its author does not own", 2, 403, who="ben", leaves={}),
    drop("put away what has no tenant", UNTENANTED, leaves=PUT_AWAY),
    drop("put no contact away", 99, 404, leaves={}),
    drop("put away, no sign-in", 1, 401, who=None),
]


def groups(team: tuple[int, ...], company: tuple[int, ...]):  # noqa: ANN201
    def same(body: dict[str, list[dict[str, str]]]) -> bool:
        found = [[row["id"] for row in body[name] if row["id"][:8] == ID[:8]] for name in ("team", "company")]
        return found == [[ID.format(n) for n in numbers] for numbers in (team, company)]

    return same


def listed(*numbers: int):  # noqa: ANN201
    return ids(*(300 + number for number in numbers))


PICK, REVIEW = ROOT + "pickable/", ROOT + "parties/review/"
EMPTY += [
    Case("nobody to pick", PICK, check=lambda body: body == {"team": [], "company": []}),
    Case("nothing to review", REVIEW, check=lambda body: body == {"items": [], "total": 0}),
]
CASES += [
    Case("whom to pick", PICK, check=groups((), (8, 7, 5, 4, 3, 2, 1))),
    Case("whom a stranger may pick", PICK, who="stranger", check=groups((), ())),
    Case("whom ben may pick", PICK, who="ben", check=groups((), (5, 2))),
    Case("whom an admin may pick", PICK, who="admin", check=groups((), (8, 7, 5, 4, 3, 2, 1))),
    Case("whom to pick, the team first", PICK + "?project_id={mine}", check=groups((7, 5), (8, 4, 3, 2, 1))),
    Case("whom an admin may pick, the team first", PICK + "?project_id={mine}", who="admin"),
    Case("whom to pick, a team of nobody", PICK + "?project_id={own}", who="lead", check=groups((), ())),
    Case("whom to pick, by word", PICK + "?q=%20ALPHA%20&project_id={mine}", check=groups((), (8, 2))),
    Case("whom to pick, by a pattern", PICK + "?q=contact_%40", check=groups((), (8, 7, 5, 4, 3, 2, 1))),
    Case("whom to pick, by blanks", PICK + "?q=%20%20", check=groups((), (8, 7, 5, 4, 3, 2, 1))),
    Case("whom to pick, one of each", PICK + "?limit=1&project_id={mine}", check=lambda b: len(b["company"]) == 1),
    Case("whom to pick on a foreign project", PICK + "?project_id={foreign}", who="stranger", expect=404),
    Case("too many to pick", PICK + "?limit=501", expect=422, by="python"),
    Case("too long a word to pick by", PICK + "?q=" + "a" * 201, expect=422, by="python"),
    Case("links to review", REVIEW, check=listed(2, 3, 1)),
    Case("links confirmed", REVIEW + "?status=confirmed", check=listed(4)),
    Case("links rejected, of nobody", REVIEW + "?status=rejected", check=listed()),
    Case("links rejected, as an admin", REVIEW + "?status=rejected", who="admin", check=listed(6)),
    Case("links to review, as an admin", REVIEW, who="admin", check=listed(5, 2, 3, 1)),
    Case("links to review of ben", REVIEW, who="ben", check=listed(5)),
    Case("links in a state that is none", REVIEW + "?status=open", expect=422, by="python"),
]


# A create answers its objects as they were written, not in the order jsonb keeps.
CASES += [
    as_sent(
        CASES,
        "a contact with every field",
        "address",
        "billing_address",
        "certifications",
        "insurance",
        "metadata",
        "name_translations",
    ),
]
