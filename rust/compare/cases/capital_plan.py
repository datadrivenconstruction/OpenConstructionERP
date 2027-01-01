"""Capital plans: the order of plans, envelopes, scenarios and items, and amounts with their digits."""

from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from kit import (
    UNKNOWN,
    Case,
    World,
    as_sent,
)

TABLES = [
    "oe_capital_plan_item",
    "oe_capital_plan_scenario",
    "oe_capital_plan_envelope",
    "oe_capital_plan",
]
PLANS = "/api/v1/capital-plan/plans/"
NOBODY = "00000000-0000-4000-8000-000000000000"


def at(day: int) -> datetime:
    return datetime(2026, 5, day, 8, 0, 0, 120 if day % 2 else 0, tzinfo=UTC)


async def seed(world: World) -> None:
    for i, (name, start) in enumerate((("Schulen", 2027), ("Brücken", 2027), ("Depot", 2031))):
        plan = await world.add(
            "oe_capital_plan",
            name=name,
            currency="EUR",
            start_year=start,
            horizon_years=5 + i,
            created_by=world.people["ann"] if i else None,
            created_at=at(1 + i),
            metadata='{"b": 1, "a": [1.5, null]}' if i else "{}",
        )
        if i:
            continue
        world.objects["plan"] = plan
        for year, label, amount in ((2028, "", "0"), (2027, "Zuschuss", "1250000.5"), (2027, "", "999999999999.99")):
            await world.add("oe_capital_plan_envelope", plan_id=plan, year=year, label=label, amount=Decimal(amount))
        for day, baseline, title in ((3, False, "Sparen"), (4, True, "Basis"), (5, False, "Ausbau")):
            world.objects[title] = await world.add(
                "oe_capital_plan_scenario",
                plan_id=plan,
                name=title,
                is_baseline=baseline,
                notes="Zeile\nzwei" if baseline else "",
                created_at=at(day),
            )
        for number, (project, priority, year, phasing, score) in enumerate(
            (
                (None, 2, 2028, '["100.00", "0.5", "1E+2"]', None),
                ("shared", 2, 2027, "[]", 80),
                ("mine", 1, 2029, '["12.340"]', 0),
                ("foreign", 1, 2027, "[]", None),
                ("company", 3, 2027, "[]", None),
                ("archived", 3, 2027, "[]", None),
            )
        ):
            await world.add(
                "oe_capital_plan_item",
                scenario_id=world.objects["Basis" if number else "Ausbau"],
                project_id=world.projects[project] if project else None,
                title=f"Maßnahme {number}",
                priority=priority,
                start_year=year,
                duration_years=1 + number,
                total_cost=Decimal("1234567.8"),
                phasing_json=phasing,
                status="proposed",
                score=score,
            )
        await world.add(
            "oe_capital_plan_item",
            scenario_id=world.objects["Basis"],
            project_id=None,
            title="Ohne Projekt",
            priority=2,
            start_year=2027,
            duration_years=2,
            total_cost=Decimal("0"),
            phasing_json='["100.00", "0.5"]',
            status="funded",
        )
        await seed_reserve(world, plan)
    await seed_writes(world)


async def seed_reserve(world: World, plan: str) -> None:
    """What became of the items of "Basis" in another scenario."""
    reserve = await world.add("oe_capital_plan_scenario", plan_id=plan, name="Reserve", is_baseline=False, notes="")
    world.objects["Reserve"] = reserve
    for project, title, start, status, phasing in (
        ("shared", "Maßnahme 1, später", 2028, "funded", '["0.3333", "0.6667"]'),
        ("mine", "Maßnahme 2", 2029, "proposed", '["12.340"]'),
        (None, "Ohne Projekt", 2027, "deferred", "[]"),
        (None, "Neubau", 2030, "proposed", "[]"),
    ):
        await world.add(
            "oe_capital_plan_item",
            scenario_id=reserve,
            project_id=world.projects[project] if project else None,
            title=title,
            start_year=start,
            duration_years=3,
            total_cost=Decimal("1000000.01"),
            phasing_json=phasing,
            status=status,
        )


ITEMS = "/api/v1/capital-plan/scenarios/{Basis}/items/"


def titles(*numbers: int) -> Callable[[Any], bool]:
    """The numbered items of the scenario, and the one without a project."""
    wanted = {f"Maßnahme {number}" for number in numbers} | {"Ohne Projekt"}
    return lambda body: {row["title"] for row in body["items"]} == wanted and body["total"] == len(wanted)


async def seed_writes(world: World) -> None:
    """Two plans for the writes, which sort after those the reads look at."""
    node = await world.fill("oe_portfolio_node", name="Nord")
    world.objects["cp_node"] = node

    async def plan(key: str, year: int) -> str:
        world.objects[key] = await world.add(
            "oe_capital_plan", name=key, currency="EUR", start_year=year, horizon_years=5, created_at=at(1)
        )
        return world.objects[key]

    async def scenario(key: str, parent: str, baseline: bool = False) -> str:
        world.objects[key] = await world.add(
            "oe_capital_plan_scenario", plan_id=parent, name=key, is_baseline=baseline, notes="n", created_at=at(2)
        )
        return world.objects[key]

    async def item(key: str, parent: str, project: str | None = None, title: str = "", **values) -> None:
        row = {
            "scenario_id": parent,
            "project_id": project and world.projects[project],
            "title": title or key,
            "priority": 2,
            "start_year": 2027,
            "duration_years": 2,
            "total_cost": Decimal("100"),
            "phasing_json": '["0.25", "0.75"]',
            "status": "proposed",
            "created_at": at(3),
            **values,
        }
        world.objects[key] = await world.add("oe_capital_plan_item", **row)

    open_plan = await plan("cp_plan", 2020)
    await scenario("cp_base", open_plan, baseline=True)
    other = await scenario("cp_alt", open_plan)
    await item("cp_item", other)
    await item("cp_item_shared", other, "shared", priority=1, score=7, phasing_json="[]")
    for year, label in ((2027, ""), (2028, "Zuschuss")):
        await world.add("oe_capital_plan_envelope", plan_id=open_plan, year=year, label=label, amount=Decimal("5"))

    locked = await plan("cp_locked", 2019)
    await scenario("cp_lbase", locked, baseline=True)
    await item("cp_hidden", await scenario("cp_only", locked), "foreign")
    # The same item twice: either of the two may go.
    for key in ("cp_twin_a", "cp_twin_b"):
        await item(f"{key}_item", await scenario(key, locked), "own", title="Zwilling")


def one(tail: str = "") -> str:
    return PLANS + "{plan}/" + tail


COMPARED = one("compare/?a={Sparen}&b={Basis}")


def changes(body: Any) -> bool:
    kinds = [row["change"] for row in body["changed_items"]]
    return sorted(kinds) == ["added", "changed", "changed", "removed", "removed", "removed"]


EMPTY = [
    Case("no envelopes", PLANS + NOBODY + "/envelopes/", expect=404, by="python"),
]
CASES = [
    Case("plans", PLANS),
    Case("plans from the second", PLANS + "?offset=1&limit=1", check=lambda body: body["total"] == 6),
    Case("plans of a node", PLANS + "?node_id=" + NOBODY, expect=0, by="python"),
    Case("one plan", one()),
    Case("no such plan", PLANS + NOBODY + "/", expect=404, by="python"),
    Case("envelopes", one("envelopes/"), check=lambda body: body["total"] == 3),
    Case("envelopes past the end", one("envelopes/?offset=9")),
    Case("scenarios", one("scenarios/")),
    Case("scenarios, one", one("scenarios/?limit=1")),
    Case("items", ITEMS, check=titles(1, 2)),
    Case("items, administrator", ITEMS, who="admin", check=titles(1, 2, 3, 4, 5)),
    Case("items, colleague of the company", ITEMS, who="clerk"),
    Case("items, no project at all", ITEMS, who="stranger", check=titles()),
    Case("items, second", ITEMS + "?offset=1&limit=1", check=lambda body: len(body["items"]) == 1),
    Case("items, none", ITEMS.replace("Basis", "Sparen"), check=lambda body: body["total"] == 0),
    Case("items with a share Python writes another way", ITEMS.replace("Basis", "Ausbau"), by="python"),
    Case("items of no scenario", ITEMS.replace("{Basis}", NOBODY), expect=404, by="python"),
    Case("compared", COMPARED, check=lambda body: len(body["years"]) == 5 and len(body["changed_items"]) == 3),
    Case("compared, administrator", COMPARED, who="admin", check=lambda body: len(body["changed_items"]) == 6),
    Case("compared, no project at all", COMPARED, who="stranger"),
    Case("compared, changed items", one("compare/?a={Basis}&b={Reserve}"), who="admin", check=changes),
    Case("compared, the other way", one("compare/?a={Reserve}&b={Basis}"), who="admin"),
    Case("compared with itself", one("compare/?a={Basis}&b={Basis}"), check=lambda b: b["changed_items"] == []),
    Case("compared, a share Python writes another way", one("compare/?a={Basis}&b={Ausbau}"), by="python"),
    Case("compared, no such scenario", one("compare/?a={Basis}&b=" + NOBODY), expect=404, by="python"),
    Case("compared, scenario of another plan", one("compare/?a={Basis}&b={cp_alt}"), expect=404, by="python"),
    Case("compared, one scenario only", one("compare/?a={Basis}"), expect=422, by="python"),
    Case("compared, no such plan", f"{PLANS}{NOBODY}/compare/?a={{Basis}}&b={{Basis}}", expect=404, by="python"),
    Case("too many items", ITEMS + "?limit=5001", expect=422, by="python"),
    Case("too many scenarios", one("scenarios/?limit=501"), expect=422, by="python"),
]


API = "/api/v1/capital-plan/"
PLAN = PLANS + "{cp_plan}/"
LOCKED = PLANS + "{cp_locked}/"
ALT = PLAN + "scenarios/{cp_alt}/"
ALT_ITEMS = API + "scenarios/{cp_alt}/items/"
ITEM = API + "items/{cp_item}/"
HIDDEN = API + "items/{cp_hidden}/"
ENVELOPES = PLAN + "envelopes/"

P, E = "oe_capital_plan", "oe_capital_plan_envelope"
S, I = "oe_capital_plan_scenario", "oe_capital_plan_item"
GERMAN = {"Accept-Language": "de"}

NEW_PLAN = {"name": " Kitas ", "currency": "chf", "start_year": 2028}
NEW_SCENARIO = {"name": "Später"}
NEW_ITEM = {"title": "Dach", "start_year": 2028}
# Amounts with both places: Python answers them as sent or as stored, whichever its memory still holds.
NEW_ENVELOPES = {
    "envelopes": [
        {"year": 2029, "amount": "1000.50", "label": " Land "},
        {"year": 2028, "amount": "250000.00"},
        {"year": 2028, "amount": "0.10", "label": "Ärar"},
    ]
}
FUND = {"items": [{"id": "{cp_item}", "status": "funded"}]}


def write(method: str, name: str, path: str, body: object = None, expect: int = 200, **how) -> Case:
    how = {"who": "manager", "leaves": {}} | how
    return Case(name, path, method=method, body=body, expect=expect, **how)


def refusal(method: str, name: str, path: str, body: object, expect: int, **how) -> list[Case]:
    """A refusal Python words, in two languages."""
    how = {"by": "python"} | how
    return [
        write(method, name, path, body, expect, **how),
        write(method, f"{name}, German", path, body, expect, headers=GERMAN, **how),
    ]


def made(**counts: int) -> dict[str, int]:
    """What changed: `insert_p=1` is one row added to the plans."""
    tables = {"p": P, "e": E, "s": S, "i": I}
    return {f"{key[:-2].upper()} {tables[key[-1]]}": count for key, count in counts.items()}


CASES += [
    write("POST", "new plan", PLANS, NEW_PLAN, 201, leaves=made(insert_p=1, insert_s=1)),
    write(
        "POST",
        "new plan of a node",
        PLANS,
        NEW_PLAN | {"node_id": "{cp_node}", "horizon_years": 15, "metadata": {"b": " x ", "a": [1.5, None]}},
        201,
        leaves=made(insert_p=1, insert_s=1),
    ),
    write(
        "POST",
        "new plan with a padded key",
        PLANS,
        NEW_PLAN | {"metadata": {" k ": 1}},
        201,
        by="python",
        leaves=made(insert_p=1, insert_s=1),
    ),
    write("POST", "new plan twice", PLANS, NEW_PLAN, 201, again=201, leaves=made(insert_p=2, insert_s=2)),
    write("POST", "new plans at once", PLANS, NEW_PLAN, 201, together=3, leaves=made(insert_p=3, insert_s=3)),
    *refusal("POST", "new plan of an unknown node", PLANS, NEW_PLAN | {"node_id": UNKNOWN}, 404),
    *refusal("POST", "new plan with a field nobody knows", PLANS, NEW_PLAN | {"owner": "x"}, 422),
    *refusal("POST", "new plan as editor", PLANS, NEW_PLAN, 403, who="ann", by="rust"),
    write(
        "PATCH",
        "change a plan",
        PLAN,
        {"name": " Neu ", "currency": "usd", "start_year": 2021},
        leaves=made(update_p=1),
    ),
    write("PATCH", "move a plan to a node", PLAN, {"node_id": "{cp_node}", "name": None}, leaves=made(update_p=1)),
    write("PATCH", "change a plan to the same", PLAN, {"currency": "eur", "node_id": None, "horizon_years": 5}),
    write("PATCH", "change a plan twice", PLAN, {"horizon_years": 9}, again=200, leaves=made(update_p=1)),
    write("PATCH", "change a plan at once", PLAN, {"horizon_years": 9}, together=3, leaves=made(update_p=1)),
    *refusal("PATCH", "move a plan to an unknown node", PLAN, {"node_id": UNKNOWN}, 404),
    *refusal("PATCH", "change an unknown plan", f"{PLANS}{UNKNOWN}/", {"name": "x"}, 404),
    *refusal("PATCH", "change a plan as viewer", PLAN, {"name": "x"}, 403, who="viewer", by="rust"),
    write("DELETE", "remove a plan", PLAN, expect=204, leaves=made(delete_p=1, delete_s=2, delete_i=2, delete_e=2)),
    write(
        "DELETE",
        "remove a plan twice",
        PLAN,
        expect=204,
        again=404,
        leaves=made(delete_p=1, delete_s=2, delete_i=2, delete_e=2),
    ),
    write(
        "DELETE",
        "remove a plan at once",
        PLAN,
        expect=204,
        together=3,
        statuses=(204, 404),
        leaves=made(delete_p=1, delete_s=2, delete_i=2, delete_e=2),
    ),
    write(
        "DELETE",
        "remove a plan with hidden items as admin",
        LOCKED,
        expect=204,
        who="admin",
        leaves=made(delete_p=1, delete_s=4, delete_i=3),
    ),
    *refusal("DELETE", "remove a plan with hidden items", LOCKED, None, 403),
    *refusal("DELETE", "remove an unknown plan", f"{PLANS}{UNKNOWN}/", None, 404),
    write("PUT", "new envelopes", ENVELOPES, NEW_ENVELOPES, leaves=made(delete_e=2, insert_e=3)),
    write("PUT", "no envelopes left", ENVELOPES, {}, leaves=made(delete_e=2)),
    write("PUT", "no envelopes twice", ENVELOPES, {"envelopes": []}, again=200, leaves=made(delete_e=2)),
    write("PUT", "no envelopes at once", ENVELOPES, {"envelopes": []}, together=3, leaves=made(delete_e=2)),
    *refusal(
        "PUT",
        "envelopes twice for a year",
        ENVELOPES,
        {"envelopes": [{"year": 2028, "amount": "1"}, {"year": 2028, "amount": "2", "label": " "}]},
        422,
    ),
    *refusal(
        "PUT", "an envelope with three places", ENVELOPES, {"envelopes": [{"year": 2028, "amount": "1.005"}]}, 422
    ),
    *refusal("PUT", "envelopes of an unknown plan", f"{PLANS}{UNKNOWN}/envelopes/", {}, 404),
    write("POST", "new scenario", PLAN + "scenarios/", NEW_SCENARIO | {"notes": " n "}, 201, leaves=made(insert_s=1)),
    write("POST", "new scenarios at once", PLAN + "scenarios/", NEW_SCENARIO, 201, together=3, leaves=made(insert_s=3)),
    *refusal("POST", "a second baseline", PLAN + "scenarios/", NEW_SCENARIO | {"is_baseline": True}, 409),
    *refusal("POST", "scenario of an unknown plan", f"{PLANS}{UNKNOWN}/scenarios/", NEW_SCENARIO, 404),
    write(
        "PATCH", "change a scenario", ALT, {"name": " B ", "notes": "", "is_baseline": False}, leaves=made(update_s=1)
    ),
    write("PATCH", "change a scenario to the same", ALT, {"name": "cp_alt", "notes": None}),
    write("PATCH", "change a scenario twice", ALT, {"name": "B"}, again=200, leaves=made(update_s=1)),
    write("PATCH", "change a scenario at once", ALT, {"name": "B"}, together=3, leaves=made(update_s=1)),
    write("PATCH", "the baseline stays one", PLAN + "scenarios/{cp_base}/", {"is_baseline": True}),
    *refusal("PATCH", "promote a second baseline", ALT, {"is_baseline": True}, 409),
    *refusal("PATCH", "scenario of another plan", PLAN + "scenarios/{cp_only}/", {"name": "x"}, 404),
    write("DELETE", "remove a scenario", ALT, expect=204, leaves=made(delete_s=1, delete_i=2)),
    write("DELETE", "remove a scenario twice", ALT, expect=204, again=404, leaves=made(delete_s=1, delete_i=2)),
    write(
        "DELETE",
        "remove a scenario at once",
        ALT,
        expect=204,
        together=3,
        statuses=(204, 404),
        leaves=made(delete_s=1, delete_i=2),
    ),
    write(
        "DELETE",
        "remove a scenario whose hidden item lives on",
        LOCKED + "scenarios/{cp_twin_a}/",
        expect=204,
        leaves=made(delete_s=1, delete_i=1),
    ),
    write(
        "DELETE",
        "remove a hidden item with its scenario as admin",
        LOCKED + "scenarios/{cp_only}/",
        expect=204,
        who="admin",
        leaves=made(delete_s=1, delete_i=1),
    ),
    *refusal("DELETE", "remove the only home of a hidden item", LOCKED + "scenarios/{cp_only}/", None, 403),
    *refusal("DELETE", "remove the baseline", PLAN + "scenarios/{cp_base}/", None, 409),
    write("POST", "new item", ALT_ITEMS, NEW_ITEM, 201, leaves=made(insert_i=1)),
    write(
        "POST",
        "new item, every field",
        ALT_ITEMS,
        NEW_ITEM
        | {
            "project_id": "{shared}",
            "priority": 5,
            "duration_years": 3,
            "total_cost": "1200.5",
            "phasing": ["0.2", 0.3, "0.50"],
            "status": "deferred",
            "score": 100,
        },
        201,
        leaves=made(insert_i=1),
    ),
    write("POST", "new items at once", ALT_ITEMS, NEW_ITEM, 201, together=3, leaves=made(insert_i=3)),
    *refusal("POST", "new item of a foreign project", ALT_ITEMS, NEW_ITEM | {"project_id": "{foreign}"}, 404),
    *refusal(
        "POST", "new item of an archived project", ALT_ITEMS, NEW_ITEM | {"project_id": "{archived}"}, 404, who="admin"
    ),
    *refusal("POST", "new item with a fraction above one", ALT_ITEMS, NEW_ITEM | {"phasing": ["1.1"]}, 422),
    *refusal("POST", "item of an unknown scenario", f"{API}scenarios/{UNKNOWN}/items/", NEW_ITEM, 404),
    write(
        "PATCH", "change an item", ITEM, {"title": " Fenster ", "total_cost": "7", "score": 3}, leaves=made(update_i=1)
    ),
    write("PATCH", "the same cost in other digits", ITEM, {"total_cost": "100.0", "score": None}),
    write("PATCH", "a new duration drops the fractions", ITEM, {"duration_years": 4}, leaves=made(update_i=1)),
    write("PATCH", "a duration of null drops them too", ITEM, {"duration_years": None}, leaves=made(update_i=1)),
    write("PATCH", "new fractions", ITEM, {"duration_years": 3, "phasing": ["1", "0", "0"]}, leaves=made(update_i=1)),
    write(
        "PATCH",
        "an item off its project",
        API + "items/{cp_item_shared}/",
        {"project_id": None},
        leaves=made(update_i=1),
    ),
    write("PATCH", "change an item twice", ITEM, {"priority": 4}, again=200, leaves=made(update_i=1)),
    write("PATCH", "change an item at once", ITEM, {"priority": 4}, together=3, leaves=made(update_i=1)),
    *refusal("PATCH", "an item to a foreign project", ITEM, {"project_id": "{foreign}"}, 404),
    *refusal("PATCH", "a hidden item", HIDDEN, {"title": "x"}, 404),
    *refusal("PATCH", "an unknown item", f"{API}items/{UNKNOWN}/", {"title": "x"}, 404),
    *refusal("PATCH", "change an item as editor", ITEM, {"title": "x"}, 403, who="ann", by="rust"),
    write("PATCH", "fund items", ALT_ITEMS, FUND, leaves=made(update_i=1)),
    write(
        "PATCH",
        "fund two items",
        ALT_ITEMS,
        {"items": [*FUND["items"], {"id": "{cp_item_shared}", "status": "deferred"}]},
        leaves=made(update_i=2),
    ),
    write("PATCH", "fund what is as it was", ALT_ITEMS, {"items": [{"id": "{cp_item}", "status": "proposed"}]}),
    write("PATCH", "fund twice", ALT_ITEMS, FUND, again=200, leaves=made(update_i=1)),
    write("PATCH", "fund at once", ALT_ITEMS, FUND, together=3, leaves=made(update_i=1)),
    *refusal(
        "PATCH",
        "fund an item of another scenario",
        ALT_ITEMS,
        {"items": [{"id": "{cp_hidden}", "status": "funded"}]},
        404,
    ),
    *refusal(
        "PATCH",
        "fund a hidden item",
        API + "scenarios/{cp_only}/items/",
        {"items": [{"id": "{cp_hidden}", "status": "funded"}]},
        404,
    ),
    *refusal("PATCH", "fund nothing", ALT_ITEMS, {"items": []}, 422),
    write("DELETE", "remove an item", ITEM, expect=204, leaves=made(delete_i=1)),
    write("DELETE", "remove an item twice", ITEM, expect=204, again=404, leaves=made(delete_i=1)),
    write(
        "DELETE", "remove an item at once", ITEM, expect=204, together=3, statuses=(204, 404), leaves=made(delete_i=1)
    ),
    write("DELETE", "remove a hidden item as admin", HIDDEN, expect=204, who="admin", leaves=made(delete_i=1)),
    *refusal("DELETE", "remove a hidden item", HIDDEN, None, 404),
]

BODY = {
    f"POST {PLANS}": NEW_PLAN,
    f"PATCH {PLANS}{{plan_id}}/": {"name": "Neu"},
    f"PUT {PLANS}{{plan_id}}/envelopes/": NEW_ENVELOPES,
    f"POST {PLANS}{{plan_id}}/scenarios/": NEW_SCENARIO,
    f"PATCH {PLANS}{{plan_id}}/scenarios/{{scenario_id}}/": {"name": "B"},
    f"POST {API}scenarios/{{scenario_id}}/items/": NEW_ITEM,
    f"PATCH {API}scenarios/{{scenario_id}}/items/": FUND,
    f"PATCH {API}items/{{item_id}}/": {"priority": 4},
}


# A create answers its objects as they were written, not in the order jsonb keeps.
CASES += [
    as_sent(CASES, "new plan", "metadata"),
]


# -- the figures of a scenario and what to fund ----------------------------------------------------

ONE = API + "scenarios/{scenario_id}/"
BASE = {
    f"{ONE}summary/": API + "scenarios/{Basis}/summary/",
    f"POST {ONE}autofund/": API + "scenarios/{cp_rich}/autofund/",
}
_old_seed = seed


async def seed(world: World) -> None:  # noqa: F811
    """A plan with two baselines and an envelope that runs out, whose second project is hidden from most."""
    await _old_seed(world)
    plan = await world.add(
        "oe_capital_plan", name="cp_rich", currency="chf", start_year=2018, horizon_years=3, created_at=at(1)
    )
    for year, amount in ((2018, "600"), (2018, "400.005"), (2019, "500")):
        await world.add("oe_capital_plan_envelope", plan_id=plan, year=year, label=amount, amount=Decimal(amount))
    for key in ("cp_rich", "cp_rich_two"):
        world.objects[key] = await world.add(
            "oe_capital_plan_scenario", plan_id=plan, name=key, is_baseline=True, notes="", created_at=at(2)
        )
    for number, (project, priority, score, year, years, cost, phasing, status) in enumerate((
        (None, 2, None, 2018, 1, "300", "[]", "proposed"),
        (None, 2, 50, 2018, 1, "350", "[]", "funded"),
        ("mine", 1, 10, 2018, 2, "600.01", '["0.25", "0.75"]', "proposed"),
        ("mine", 3, 10, 2018, 1, "90", '["0.5", "0.4"]', "proposed"),
        (None, 3, None, 2017, 2, "20", "[]", "proposed"),
        (None, 4, None, 2019, 3, "0", "[]", "proposed"),
        (None, 1, 99, 2018, 1, "1", "[]", "deferred"),
        ("foreign", 1, None, 2018, 1, "100", "[]", "funded"),
        ("foreign", 1, None, 2018, 1, "200", "[]", "proposed"),
    )):  # fmt: skip
        await world.add(
            "oe_capital_plan_item", scenario_id=world.objects["cp_rich"], title=f"Los {number}", priority=priority,
            project_id=world.projects[project] if project else None, start_year=year, duration_years=years,
            total_cost=Decimal(cost), phasing_json=phasing, status=status, score=score,
        )  # fmt: skip


def figures(name: str, key: str, expect: int = 200, **how: Any) -> list[Case]:
    path = API + "scenarios/" + (key if key == NOBODY else "{" + key + "}")
    return [
        Case(f"figures, {name}", path + "/summary/", expect=expect, **how),
        Case(f"advice, {name}", path + "/autofund/", method="POST", expect=expect, leaves={}, **how),
    ]


CASES += [
    *figures("as owner of one project", "cp_rich"),
    *figures("as administrator", "cp_rich", who="admin"),
    *figures("no project at all", "cp_rich", who="stranger"),
    *figures("the baseline", "Basis"),
    *figures("the baseline, administrator", "Basis", who="admin"),
    *figures("the reserve", "Reserve"),
    *figures("without items", "Sparen"),
    *figures("a share Python writes another way", "Ausbau", by="python"),
    *figures("no such scenario", NOBODY, 404, by="python"),
    Case(
        "figures, what is hidden has one sum",
        API + "scenarios/{cp_rich}/summary/",
        check=lambda body: (
            body["rows"][0]["restricted_demand"] == "300.00" and body["totals"]["beyond_horizon"] == "10.00"
        ),
    ),
]
