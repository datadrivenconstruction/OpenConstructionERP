"""Cases for the company picker state and the members of a company.

The harness seeds companies of its own and other modules rely on who belongs to them, so no
table is emptied and only people who already belong to a company are added to another one.
"""

from __future__ import annotations

from kit import Case, World

API = "/api/v1/legal-entities"
ID = "1e9a0000-0000-4000-8000-{:012}"
MORE, CLOSED = ID.format(1), ID.format(2)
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
