"""Compliance rules of users: the caller's own list, one rule, the sentences the builder knows."""

from datetime import UTC, datetime, timedelta

from kit import ROLES, Case, World

TABLES = ["oe_compliance_dsl_rule"]
ROOT = "/api/v1/compliance/dsl"
RULES = ROOT + "/rules"
START = datetime(2026, 3, 4, 5, 6, 7, tzinfo=UTC)
ID = "c1d0c1d0-0000-4000-8000-0000000000{:02}"
FIRST, BARE, OFF, OF_BEN, SHARED_TENANT = (ID.format(i) for i in range(5))
BASE = {RULES + "/{rule_pk}": RULES + "/{me}"}


async def rule(world: World, id: str, tenant: str | None, minutes: int, **values: object) -> None:
    row = {
        "tenant_id": tenant,
        "rule_id": f"custom.rule_{id[-2:]}",
        "name": "Walls need a rating",
        "severity": "error",
        "standard": "custom",
        "definition_yaml": "rule_id: custom.rule\n",
        "owner_user_id": world.people["ann"],
        "is_active": True,
        "created_at": START + timedelta(minutes=minutes),
        "updated_at": START + timedelta(minutes=minutes, microseconds=1500),
    }
    await world.add("oe_compliance_dsl_rule", id=id, **{**row, **values})


async def seed(world: World) -> None:
    ann = world.people["ann"]
    await rule(
        world, FIRST, ann, 1, description='Brandschutz "F90"\n', definition_yaml="name: Außenwände\nscope: wall\n"
    )
    await rule(world, BARE, ann, 2, name="", standard="")
    await rule(world, OFF, ann, 3, is_active=False, severity="info")
    await rule(world, OF_BEN, world.people["ben"], 4, owner_user_id=world.people["ben"])
    await rule(world, SHARED_TENANT, None, 5)
    for who in ROLES:
        me = world.people[who]
        await rule(world, me, me, 0, owner_user_id=me, rule_id="custom.mine")
    for number in range(1, 301):
        await rule(world, ID.replace("c1d0c1d0", f"{number:08x}").format(9), ann, -number, rule_id=f"many.{number}")


EMPTY = [Case("no rules", RULES, check=lambda body: body == {"total": 0, "items": []})]

CASES = [
    Case(
        "the caller's rules",
        RULES + "?limit=3",
        check=lambda body: [row["id"] for row in body["items"]] == [OFF, BARE, FIRST],
    ),
    Case("without a limit", RULES),
    Case("only active", RULES + "?active_only=true&limit=2", check=lambda body: body["items"][0]["id"] == BARE),
    Case("all of them", RULES + "?active_only=false&limit=1&offset=1"),
    Case("beyond the end", RULES + "?offset=100000", check=lambda body: body["items"] == [] and body["total"] >= 3),
    Case("another user", RULES, who="ben", check=lambda body: body["total"] == 1),
    Case("an administrator has rules of their own only", RULES, who="admin", check=lambda body: body["total"] == 1),
    Case("too many", RULES + "?limit=501", expect=422, by="python"),
    Case("a limit of nothing", RULES + "?limit=0", expect=422, by="python"),
    Case("an odd flag", RULES + "?active_only=yes", by="python"),
    Case("one rule", f"{RULES}/{FIRST}", check=lambda body: body["is_active"] is True),
    Case("a rule without a text", f"{RULES}/{BARE}", check=lambda body: body["description"] is None),
    Case("a rule of another user", f"{RULES}/{OF_BEN}", expect=404),
    Case("a rule without a tenant", f"{RULES}/{SHARED_TENANT}", expect=404),
    Case("an administrator and a rule of another user", f"{RULES}/{FIRST}", who="admin", expect=404),
    Case("an unknown rule", f"{RULES}/{ID.format(99)}", expect=404),
    Case("no id", f"{RULES}/first", expect=400, by="python"),
    Case("the sentences", ROOT + "/nl-patterns", check=lambda body: len(body["items"]) == 8),
    Case("the sentences for a viewer", ROOT + "/nl-patterns", who="viewer"),
]
