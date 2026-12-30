"""Cases for the company picker state, the members of a company and the removal and sites of companies.

The harness seeds companies of its own and other modules rely on who belongs to them, so no
table is emptied and only people who already belong to a company are added to another one.
"""

from __future__ import annotations

from kit import Case, Reader, World

API = "/api/v1/legal-entities"
ID = "1e9a0000-0000-4000-8000-{:012}"
MORE, CLOSED = ID.format(1), ID.format(2)
DOOMED, HOME, ABROAD = ID.format(3), ID.format(4), ID.format(5)
MEMBERS = f"{API}/entities/{MORE}/members/"

TABLES: list[str] = []


async def seed(world: World) -> None:
    for key, code, active in ((MORE, "zz-cases", True), (CLOSED, "zz-closed", False)):
        await world.add(
            "oe_legal_entities_entity", id=key, code=code, name=code, country_code="AT", functional_currency="EUR",
            is_active=active,
        )  # fmt: skip
    for who in ("lead", "clerk"):
        await world.add("oe_legal_entities_member", legal_entity_id=MORE, user_id=world.people[who])
    await world.add(
        "oe_legal_entities_entity", id=DOOMED, code="zz-gone", name="zz-gone", country_code="AT",
        functional_currency="EUR",
    )  # fmt: skip
    await world.add("oe_legal_entities_member", legal_entity_id=DOOMED, user_id=world.people["ben"])
    for key, code, country in ((HOME, "HB-1", "AT"), (ABROAD, "FAR", "DE")):
        await world.add(
            "oe_legal_entities_branch", id=key, legal_entity_id=DOOMED, code=code, name="Home", country_code=country,
            address='{"city": "Linz"}',
        )  # fmt: skip
    # The company the harness gives its project "company" to.
    found = await world.db.fetchval(
        "SELECT legal_entity_id FROM oe_projects_project WHERE id = $1", world.projects["company"]
    )
    world.objects["corp_other"] = str(found)


EMPTY: list[Case] = []

CASES = [
    Case("picker", f"{API}/ui-state", check=lambda body: body["multi_company"] and body["my_entity_ids"] == []),
    Case("picker of a member", f"{API}/ui-state", who="clerk", check=lambda body: len(body["my_entity_ids"]) == 2),
    Case("members", MEMBERS, check=lambda body: len(body["items"]) == 2),
    Case("no members", f"{API}/entities/{CLOSED}/members/", check=lambda body: body["items"] == []),
    Case("no company", f"{API}/entities/{ID.format(9)}/members/", expect=404, by="python"),
    Case("tax ids of Germany", f"{API}/tax-schemes/DE", check=lambda body: body["country_code"] == "DE"),
    Case("a country in small letters", f"{API}/tax-schemes/br", check=lambda body: body["country_code"] == "BR"),
    Case("a longer word", f"{API}/tax-schemes/USA", check=lambda body: body["country_code"] == "US"),
    Case("a country between blanks", f"{API}/tax-schemes/%20de%20", check=lambda body: body["country_code"] == "DE"),
    Case("a country outside ASCII", f"{API}/tax-schemes/%C3%B6s", by="python"),
    Case("a country with a slash", f"{API}/tax-schemes/D%2FE", expect=404, by="python"),
    Case("a country with a broken escape", f"{API}/tax-schemes/D%E4", by="python"),
    Case("a country not listed", f"{API}/tax-schemes/ZZ", check=lambda body: body["schemes"][0]["scheme"] == "other"),
]

BASE = {
    API + "/entities/{entity_id}/members/": MEMBERS,
    API + "/tax-schemes/{country_code}": f"{API}/tax-schemes/DE",
}

# ── Writes ─────────────────────────────────────────────────────────────────

ENTITY = API + "/entities/{entity_id}"
BRANCHES = ENTITY + "/branches/"
BRANCH = BRANCHES + "{branch_id}"
MINE = f"{API}/entities/{DOOMED}"
SITES = f"{MINE}/branches/"
SITE = SITES + HOME
NOBODY = ID.format(99)
INSERTED = {"INSERT oe_legal_entities_branch": 1}
CHANGED = {"UPDATE oe_legal_entities_branch": 1}
GONE = {"DELETE oe_legal_entities_branch": 1}
ALL_GONE = {
    "DELETE oe_legal_entities_entity": 1,
    "DELETE oe_legal_entities_branch": 2,
    "DELETE oe_legal_entities_member": 1,
}

READERS = {key: Reader(()) for key in (f"DELETE {ENTITY}", f"POST {BRANCHES}", f"PATCH {BRANCH}", f"DELETE {BRANCH}")}
BODY = {f"POST {BRANCHES}": {"code": "HB-9", "name": "Depot"}, f"PATCH {BRANCH}": {"name": "Yard"}}
BASE |= {
    f"DELETE {ENTITY}": MINE,
    f"POST {BRANCHES}": SITES,
    f"PATCH {BRANCH}": SITE,
    f"DELETE {BRANCH}": SITE,
}


def site(what: str, body: dict, expect: int = 201, path: str = SITES, **how: object) -> Case:
    how.setdefault("leaves", INSERTED if expect == 201 else {})
    body = {"code": "HB-9", "name": "Depot"} | body
    return Case(f"site: {what}", path, who="admin", method="POST", body=body, expect=expect, **how)


def change(what: str, body: object, expect: int = 200, path: str = SITE, **how: object) -> Case:
    how.setdefault("leaves", CHANGED if expect == 200 else {})
    return Case(f"site changed: {what}", path, who="admin", method="PATCH", body=body, expect=expect, **how)


def drop(
    what: str, path: str, expect: int = 204, leaves: dict | None = None, who: str = "admin", **how: object
) -> Case:
    return Case(what, path, who=who, method="DELETE", expect=expect, leaves=leaves or {}, **how)


GERMAN = {"Accept-Language": "de"}
FULL = {"line1": " Ring 1 ", "line2": "", "postcode": "1010", "city": "Wien", "planet": "x"}
CASES += [
    site(
        "every field",
        {"country_code": "at", "subdivision_code": "at-9", "address": FULL, "is_active": False},
        check=lambda body: (
            body["country_code"] == "AT" and body["address"]["line1"] == "Ring 1" and not body["warnings"]
        ),
    ),
    site("defaults", {}, check=lambda body: body["country_code"] == "AT" and body["address"] is None),
    site("nulls", {"country_code": None, "subdivision_code": None, "address": None}),
    site("a blank address", {"address": {"city": "  "}}, check=lambda body: body["address"] is None),
    site("abroad, which warns", {"country_code": "DE"}, by="python"),
    site("a code with a blank", {"code": "H B"}, 422, by="python"),
    site("a subdivision of another country", {"subdivision_code": "DE-BY"}, 422, by="python"),
    site("a code that is taken", {"code": "HB-1"}, 409, by="python"),
    site("a number in the address", {"address": {"city": 1}}, 422, by="python"),
    site("no name", {"name": ""}, 422, by="python"),
    site("a null switch", {"is_active": None}, 422, by="python"),
    site("of no company", {}, 404, path=f"{API}/entities/{NOBODY}/branches/"),
    site("of no company, German", {}, 404, path=f"{API}/entities/{NOBODY}/branches/", headers=GERMAN),
    Case(
        "site: by a manager",
        SITES,
        who="manager",
        method="POST",
        body={"code": "M", "name": "M"},
        expect=403,
        leaves={},
    ),
    site("at once", {}, 0, together=3, statuses=(201, 409), leaves=INSERTED),
    change(
        "every field",
        {
            "code": "HB-2",
            "name": "Yard",
            "country_code": "at",
            "subdivision_code": "AT-9",
            "address": FULL,
            "is_active": False,
        },
        check=lambda body: (body["code"], body["is_active"]) == ("HB-2", False),
    ),
    change("the address taken away", {"address": None}),
    change("the same values", {"name": "Home", "code": "HB-1", "is_active": True}, leaves={}),
    change("nothing sent", {}, leaves={}),
    change("nulls that are ignored", {"code": None, "name": None, "country_code": None, "is_active": None}, leaves={}),
    change("a code that is taken", {"code": "FAR"}, 409, by="python"),
    change("a site abroad", {"name": "x"}, path=SITES + ABROAD, by="python"),
    change("an unknown site", {"name": "x"}, 404, path=SITES + NOBODY),
    change("a site of another company", {"name": "x"}, 404, path=f"{API}/entities/{MORE}/branches/{HOME}"),
    change("of no company", {"name": "x"}, 404, path=f"{API}/entities/{NOBODY}/branches/{HOME}"),
    change("twice", {"name": "Yard"}, again=200),
    change("at once", {"name": "Yard"}, together=3),
    drop("site: removed", SITE, leaves=GONE),
    drop("site: twice", SITE, leaves=GONE, again=404),
    drop("site: at once", SITE, 0, GONE, together=4, statuses=(204, 404)),
    drop("site: unknown", SITES + NOBODY, 404),
    drop("site: unknown, German", SITES + NOBODY, 404, headers=GERMAN),
    drop("site: of another company", f"{API}/entities/{MORE}/branches/{HOME}", 404),
    drop("site: by a manager", SITE, 403, who="manager"),
    drop("company: removed", MINE, leaves=ALL_GONE),
    drop("company: twice", MINE, leaves=ALL_GONE, again=404),
    drop("company: at once", MINE, 0, ALL_GONE, together=4, statuses=(204, 404)),
    drop("company: unknown", f"{API}/entities/{NOBODY}", 404),
    drop("company: unknown, German", f"{API}/entities/{NOBODY}", 404, headers=GERMAN),
    drop("company: with a live project", f"{API}/entities/" + "{corp_other}", 409),
    drop("company: with a live project, German", f"{API}/entities/" + "{corp_other}", 409, headers=GERMAN),
    drop("company: by a manager", MINE, 403, who="manager"),
]
