"""Central purchasing: bundles with their split and checks, cost lines and cost code catalogues."""

from decimal import Decimal
from typing import Any

from kit import Case, Reader, World

ROOT = "/api/v1/central-purchasing/cost-lines"
LINES = ROOT + "?project_id={shared}"

TABLES = [
    "oe_central_purchasing_split",
    "oe_central_purchasing_share",
    "oe_central_purchasing_line",
    "oe_central_purchasing_project",
    "oe_central_purchasing_bundle",
    "oe_costmodel_budget_line",
    "oe_costmodel_cost_line",
]

CATALOGUES = "/api/v1/central-purchasing/catalogues"
ID = "ce9a0000-0000-4000-8000-{:012}"
BUNDLE, PEERS, OTHERS, BARE = ID.format(1), ID.format(2), ID.format(3), ID.format(4)
COMPANIES = (("cp-de", "DE", True), ("cp-us", "US", True), ("cp-ca", "CA", True), ("cp-gb", "GB", False))
ENTITY, MEMBER = "oe_legal_entities_entity", "oe_central_purchasing_project"
HEAD = "oe_central_purchasing_bundle"
LINE, SHARE, SPLIT = "oe_central_purchasing_line", "oe_central_purchasing_share", "oe_central_purchasing_split"
DRAFT, AWARDED, MINE, THEIRS = ID.format(30), ID.format(31), ID.format(40), ID.format(41)
TILES, STEEL, SAND = ID.format(50), ID.format(51), ID.format(52)

QUERY = {ROOT: "?project_id={shared}"}
# The project that is added is one of ann, so of those who manage bundles only an administrator may add it.
READERS = {"POST /api/v1/central-purchasing/{bundle_id}/projects": Reader((), refused=404, by="rust")}
# Python writes the cost line of a share after the share itself.
IN_STEPS = {"POST /api/v1/central-purchasing/{bundle_id}/lines"}


async def seed(world: World) -> None:
    priced = []
    for i in range(12):
        priced.append(await world.add(
            "oe_costmodel_cost_line",
            project_id=world.projects["shared"],
            code=f"CL-{11 - i:03d}",
            # One longer than the 200 characters that are answered, in letters of two bytes.
            description="Ü" * 250 if i == 3 else "" if i == 4 else f"Line {i}",
        ))  # fmt: skip
    await world.add("oe_costmodel_cost_line", project_id=world.projects["foreign"], code="X", description="x")
    await bundles(world, priced[0])


async def bundles(world: World, cost_line: str) -> None:
    """Bundles of the caller and of others, a draft with a budget it is over, and an awarded one."""
    shared = world.projects["shared"]
    for key, who, project in ((BUNDLE, "manager", "foreign"), (PEERS, "lead", "shared"), (OTHERS, "lead", "foreign")):
        await world.fill(
            HEAD, id=key, code=f"CP-{key[-1]}", title="steel", status="draft", created_by=world.people[who]
        )
        await world.fill(MEMBER, bundle_id=key, project_id=world.projects[project])
    # A line, so that taking this bundle back takes what hangs on it along.
    await world.fill(LINE, id=ID.format(6), bundle_id=BUNDLE, description="rebar", unit="t", order_index=0)
    await world.fill(HEAD, id=BARE, code="CP-4", title="no project", status="draft", created_by=world.people["lead"])
    for key, code, status, member in ((DRAFT, "CP-30", "draft", MINE), (AWARDED, "CP-31", "awarded", THEIRS)):
        await world.fill(
            HEAD, id=key, code=code, title="tiles", status=status, currency="EUR", created_by=world.people["manager"],
        )  # fmt: skip
        await world.fill(MEMBER, id=member, bundle_id=key, project_id=shared)
    for at, (line, code, quantity, rate, cost_code) in enumerate(
        ((TILES, "01", "10", "12.5", "cl-011"), (STEEL, "", "4", None, None))
    ):
        await world.fill(
            LINE, id=line, bundle_id=DRAFT, order_index=at, code=code, description="x", unit="m2",
            quantity=Decimal(quantity), unit_rate=None if rate is None else Decimal(rate), cost_code=cost_code,
        )  # fmt: skip
    await world.fill(
        LINE, id=SAND, bundle_id=AWARDED, order_index=0, code="9", unit="t",
        quantity=Decimal("3"), unit_rate=Decimal("7.3333"),
    )  # fmt: skip
    for line, member, quantity, priced in ((TILES, MINE, "8.5", cost_line), (SAND, THEIRS, "3", None)):
        await world.fill(SHARE, line_id=line, bundle_project_id=member, quantity=Decimal(quantity), cost_line_id=priced)
    await world.fill(
        "oe_costmodel_budget_line", project_id=shared, cost_line_id=cost_line, planned_amount="80.00", category="x"
    )
    await world.fill(
        SPLIT, bundle_id=AWARDED, bundle_project_id=THEIRS, gross=Decimal("22"), discount=Decimal("0"),
        net=Decimal("22"), document_type="contract",
    )  # fmt: skip
    await world.db.execute(f"UPDATE {HEAD} SET awarded_gross = 22, awarded_net = 22 WHERE id = $1", AWARDED)


async def arrive(world: World) -> None:
    """Companies of three markets, one of them closed."""
    for at, (code, country, active) in enumerate(COMPANIES):
        await world.fill(
            ENTITY, id=ID.format(20 + at), code=code, name=code, country_code=country, functional_currency="EUR",
            is_active=active, is_default=False,
        )  # fmt: skip


async def leave(world: World) -> None:
    for at in range(len(COMPANIES)):
        await world.db.execute(f"DELETE FROM {ENTITY} WHERE id = $1", ID.format(20 + at))


def standards(body: list[dict[str, object]]) -> bool:
    return {"din276", "masterformat"} <= {entry["standard"] for entry in body}


EMPTY = [Case("cost lines, none", LINES, who="manager", check=lambda b: b["total"] == 0)]

QUERY = {ROOT: "?project_id={shared}"}
#: Python adds the share first and its cost line after.
IN_STEPS = {"POST /api/v1/central-purchasing/{bundle_id}/lines"}

CASES = [
    Case("cost lines", LINES, who="manager", check=lambda b: b["total"] == 12),
    Case("cost lines, a page", LINES + "&limit=3&offset=4", who="manager", check=lambda b: len(b["items"]) == 3),
    Case("cost lines, past the end", LINES + "&offset=99", who="manager", check=lambda b: b["items"] == []),
    Case("cost lines, limit too high", LINES + "&limit=501", who="manager", expect=422, by="python"),
    Case("cost lines, no permission", LINES, who="viewer", expect=403),
    Case("cost lines, unknown project", ROOT + "?project_id={none}", who="manager", expect=404),
    Case("catalogues", CATALOGUES, who="manager", check=standards),
    Case("catalogues of an own bundle", f"{CATALOGUES}?bundle_id={BUNDLE}", who="manager", check=standards),
    Case("catalogues of a bundle in own projects", f"{CATALOGUES}?bundle_id={PEERS}", who="manager"),
    Case(
        "catalogues, somebody else's bundle", f"{CATALOGUES}?bundle_id={OTHERS}", who="manager", expect=404, by="python"
    ),
    Case(
        "catalogues, a bundle without project", f"{CATALOGUES}?bundle_id={BARE}", who="manager", expect=404, by="python"
    ),
    Case("catalogues, the same for an admin", f"{CATALOGUES}?bundle_id={OTHERS}", who="admin", check=standards),
    Case(
        "catalogues, no such bundle", f"{CATALOGUES}?bundle_id={ID.format(9)}", who="manager", expect=404, by="python"
    ),
    Case("catalogues, a bad bundle id", f"{CATALOGUES}?bundle_id=7", who="manager", expect=422, by="python"),
    Case("catalogues, no permission", CATALOGUES, who="viewer", expect=403),
    Case("catalogues, no token", CATALOGUES, who=None, expect=401),
]


HOME = "/api/v1/central-purchasing/"
ONE, PREVIEW = HOME + DRAFT, HOME + DRAFT + "/preview"
DONE = HOME + AWARDED
GERMAN = {"Accept-Language": "de"}
NEW_HEAD, SET_HEAD = {f"INSERT {HEAD}": 1}, {f"UPDATE {HEAD}": 1}
SET_LINE, SET_MEMBER = {f"UPDATE {LINE}": 1}, {f"UPDATE {MEMBER}": 1}


def write(
    name: str, path: str, body: object, rows: dict[str, int] | None = None, method: str = "POST", **how: Any
) -> Case:
    """A change by the buyer that leaves `rows`, and nothing when it is refused."""
    how.setdefault("who", "manager")
    how.setdefault("leaves", rows or {})
    return Case(name, path, method=method, body=body, **how)


def refusals(name: str, path: str, body: object, method: str, done: str) -> list[Case]:
    """What every change of a bundle refuses."""
    return [
        write(f"{name}, awarded", done, body, method=method, expect=409),
        write(f"{name}, awarded, German", done, body, method=method, expect=409, headers=GERMAN),
        write(f"{name}, no permission", path, body, method=method, who="viewer", expect=403),
        write(f"{name}, no token", path, body, method=method, who=None, expect=401),
    ]


CASES += [
    Case("bundles", HOME, who="manager", check=lambda b: b["total"] == 4),
    Case("bundles, all for an admin", HOME, who="admin", check=lambda b: b["total"] == 6),
    Case("bundles, a page", HOME + "?limit=1&offset=1", who="manager", check=lambda b: len(b["items"]) == 1),
    Case("bundles, German", HOME, who="manager", headers=GERMAN),
    Case("bundles, limit too low", HOME + "?limit=0", who="manager", expect=422, by="python"),
    Case("bundles, no permission", HOME, who="viewer", expect=403),
    Case("bundle", ONE, who="manager", check=lambda b: len(b["findings"]) > 0 and len(b["lines"]) == 2),
    Case("bundle, German", ONE, who="manager", headers=GERMAN),
    Case("bundle, awarded", DONE, who="manager", check=lambda b: b["split"]["rows"][0]["net"] == "22.00"),
    Case("bundle of others", HOME + OTHERS, who="manager", expect=404),
    Case("bundle, unknown", HOME + ID.format(99), who="manager", expect=404),
    Case("bundle, bad id", HOME + "7", who="manager", expect=400, by="python"),
    write("new bundle", HOME, {"title": "Doors", "currency": "usd"}, NEW_HEAD, expect=201),
    write(
        "new bundle, every field",
        HOME,
        {
            "title": "Doors",
            "description": "d",
            "kind": "supply",
            "mode": "framework_call_off",
            "currency": "EUR",
            "cost_code_standard": None,
            "budget_tolerance_pct": "2.123456",
        },
        NEW_HEAD,
        expect=201,
    ),  # fmt: skip
    write("new bundle, twice", HOME, {"title": "Doors"}, {f"INSERT {HEAD}": 2}, expect=201, again=201),
    write("new bundle, no title", HOME, {"currency": "EUR"}, expect=422, by="python"),
    write("new bundle, another kind", HOME, {"title": "x", "kind": "hire"}, expect=422, by="python"),
    write("new bundle, tolerance too high", HOME, {"title": "x", "budget_tolerance_pct": 101}, expect=422, by="python"),
    write("new bundle, no permission", HOME, {"title": "x"}, who="viewer", expect=403),
    write("edit", ONE, {"title": "Tiles II", "vendor_name": "Acme"}, SET_HEAD, "PATCH", again=200),
    write("edit, nothing new", ONE, {"title": "tiles", "discount_pct": None}, method="PATCH"),
    write("edit, a discount", ONE, {"discount_pct": "2.5", "lump_sum": None}, SET_HEAD, "PATCH"),
    write("edit, clear flags", ONE, {"clear_discount": True, "clear_lump_sum": True}, method="PATCH"),
    write("edit, both terms", ONE, {"discount_pct": 1, "lump_sum": 100}, method="PATCH", expect=422),
    write("edit, a discount of all", ONE, {"discount_pct": 100}, method="PATCH", expect=422, by="python"),
    write("edit, at once", ONE, {"title": "Once"}, SET_HEAD, "PATCH", together=3),
    write("edit, others", HOME + OTHERS, {"title": "x"}, method="PATCH", expect=404),
    *refusals("edit", ONE, {"title": "x"}, "PATCH", DONE),
    write("preview, lump sum", PREVIEW, {"lump_sum": "99.999"}),
    write("preview, discount and a rate", PREVIEW, {"discount_pct": 3, "rates": {STEEL: "1.23456"}}),
    write("preview, nothing", PREVIEW, {}),
    write("preview, German", PREVIEW, {"lump_sum": 1000}, headers=GERMAN),
    write("preview, both terms", PREVIEW, {"discount_pct": 1, "lump_sum": 1}, expect=422),
    write("preview, negative", PREVIEW, {"lump_sum": -1}, expect=422, by="python"),
    write("preview, unknown bundle", HOME + ID.format(99) + "/preview", {}, expect=404),
    write("preview, no permission", PREVIEW, {}, who="viewer", expect=403),
    write(
        "add a project",
        ONE + "/projects",
        {"project_id": "{mine}", "budget_amount": "500.005"},
        {f"INSERT {MEMBER}": 1},
        who="admin",
        again=409,
    ),  # fmt: skip
    write("add a project twice", ONE + "/projects", {"project_id": "{shared}"}, expect=409),
    write("add a project of others", ONE + "/projects", {"project_id": "{foreign}"}, expect=404),
    write("add an unknown project", ONE + "/projects", {"project_id": "{none}"}, expect=404),
    write("add a project, no id", ONE + "/projects", {}, expect=422, by="python"),
    *refusals("add a project", ONE + "/projects", {"project_id": "{shared}"}, "POST", DONE + "/projects"),
    write("a budget", f"{ONE}/projects/{MINE}", {"budget_amount": 1000}, SET_MEMBER, "PATCH", again=200),
    write("a budget, cleared when none", f"{ONE}/projects/{MINE}", {"clear_budget": True}, method="PATCH"),
    write("a budget, unknown member", f"{ONE}/projects/{THEIRS}", {}, method="PATCH", expect=404),
    *refusals("a budget", f"{ONE}/projects/{MINE}", {}, "PATCH", f"{DONE}/projects/{THEIRS}"),
    write(
        "remove a project",
        f"{ONE}/projects/{MINE}",
        None,
        {f"DELETE {MEMBER}": 1, f"DELETE {SHARE}": 1},
        "DELETE",
        again=404,
    ),  # fmt: skip
    write("remove an unknown member", f"{ONE}/projects/{THEIRS}", None, method="DELETE", expect=404),
    *refusals("remove a project", f"{ONE}/projects/{MINE}", None, "DELETE", f"{DONE}/projects/{THEIRS}"),
    write("a line", ONE + "/lines", {"quantity": "2.00005"}, {f"INSERT {LINE}": 1}),
    write(
        "a line with its share",
        ONE + "/lines",
        {
            "code": "7",
            "quantity": 5,
            "unit_rate": "3",
            "cost_code": "kg CL-005",
            "shares": [{"bundle_project_id": MINE, "quantity": 5}],
        },
        {f"INSERT {LINE}": 1, f"INSERT {SHARE}": 1},
    ),  # fmt: skip
    write(
        "a line with a share of nobody",
        ONE + "/lines",
        {"quantity": 1, "shares": [{"bundle_project_id": THEIRS}]},
        expect=404,
    ),  # fmt: skip
    write("a line, no quantity", ONE + "/lines", {"code": "1"}, expect=422, by="python"),
    *refusals("a line", ONE + "/lines", {"quantity": 1}, "POST", DONE + "/lines"),
    write("a rate", f"{ONE}/lines/{TILES}", {"unit_rate": "13", "code": None}, SET_LINE, "PATCH", again=200),
    write("a rate, cleared", f"{ONE}/lines/{TILES}", {"clear_rate": True}, SET_LINE, "PATCH"),
    write("a line, nothing new", f"{ONE}/lines/{TILES}", {"quantity": "10.0"}, method="PATCH"),
    write(
        "a share, changed",
        f"{ONE}/lines/{TILES}",
        {"shares": [{"bundle_project_id": MINE, "quantity": "10", "cost_line_id": None}]},
        {f"UPDATE {SHARE}": 1},
        "PATCH",
    ),  # fmt: skip
    write(
        "a share, new",
        f"{ONE}/lines/{STEEL}",
        {"shares": [{"bundle_project_id": MINE, "quantity": 4}]},
        {f"INSERT {SHARE}": 1},
        "PATCH",
    ),  # fmt: skip
    write("an unknown line", f"{ONE}/lines/{SAND}", {}, method="PATCH", expect=404),
    *refusals("a rate", f"{ONE}/lines/{TILES}", {}, "PATCH", f"{DONE}/lines/{SAND}"),
    write(
        "remove a line",
        f"{ONE}/lines/{TILES}",
        None,
        {f"DELETE {LINE}": 1, f"DELETE {SHARE}": 1, f"UPDATE {LINE}": 1},
        "DELETE",
        again=404,
    ),  # fmt: skip
    write("remove an unknown line", f"{ONE}/lines/{SAND}", None, method="DELETE", expect=404),
    *refusals("remove a line", f"{ONE}/lines/{TILES}", None, "DELETE", f"{DONE}/lines/{SAND}"),
]


# ── Taking a bundle back ──


def delete(name: str, bundle: str, expect: int = 204, **how: Any) -> Case:
    how.setdefault("leaves", {})
    return Case(name, HOME + bundle, method="DELETE", expect=expect, **{"who": "manager", **how})


GONE = {f"DELETE {HEAD}": 1, f"DELETE {MEMBER}": 1}

CASES += [
    delete("a bundle with a line", BUNDLE, leaves={**GONE, f"DELETE {LINE}": 1}),
    delete("a bundle of own projects", PEERS, leaves=GONE),
    delete("an awarded bundle", AWARDED, 409),
    delete("an awarded bundle, in German", AWARDED, 409, headers=GERMAN),
    delete("somebody else's bundle removed", OTHERS, 404, by="python"),
    delete("a bundle without project", BARE, 404, by="python"),
    delete("an admin deletes any bundle", OTHERS, who="admin", leaves=GONE),
    delete("no such bundle", ID.format(9), 404, by="python"),
    delete("a bundle id that is none", "first", 400, by="python"),
    delete("delete without permission", BUNDLE, 403, who="viewer"),
    delete("delete without a token", BUNDLE, 401, who=None),
    delete("a bundle deleted twice", PEERS, again=404, leaves=GONE),
    delete("a bundle deleted four times at once", PEERS, 0, together=4, statuses=(204, 404), leaves=GONE),
]
