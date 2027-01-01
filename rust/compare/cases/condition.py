"""Condition: assessments and actions of a project, with exact quantities and unit costs."""

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from kit import UNKNOWN, Case, World

TABLES = ["oe_condition_action", "oe_condition_assessment", "oe_condition_scale"]
SCALES = "/api/v1/condition/scales?project_id={shared}"
ASSESSMENTS = "/api/v1/condition/assessments?project_id={shared}"
ACTIONS = "/api/v1/condition/actions?project_id={shared}"
START = datetime(2026, 1, 1, tzinfo=UTC)
RATING = "/api/v1/condition/assessments/{assessment_id}"
ACTION = "/api/v1/condition/actions/{action_id}"
NEW = "/api/v1/condition/actions"
RECORDS = {RATING: True, ACTION: True}
MISSING = {f"PATCH {RATING}": "python"}
BASE = {
    "DELETE /api/v1/condition/scales/{key}": "/api/v1/condition/scales/a_roof?project_id={shared}",
    f"PATCH {RATING}": "/api/v1/condition/assessments/{assessment_id_shared}",
}
BODY = {
    f"PATCH {RATING}": {"notes": "n"},
    f"POST {NEW}": {
        "project_id": "{project_id}",
        "element_name": "Dach",
        "action_type": "repair",
        "first_year": 2030,
    },
    ACTION: {"priority": 2},
}


async def scale(world: World, project: str, key: str, name: str, levels: object, **values: object) -> None:
    await world.add(
        "oe_condition_scale",
        project_id=world.projects[project],
        key=key,
        name=name,
        levels=json.dumps(levels, ensure_ascii=False),
        **values,
    )


async def seed(world: World) -> None:
    level = {"value": 1, "label": "gut", "color": None, "labels": {"ru": "хорошо"}}
    await scale(world, "shared", "z_roof", "Dächer", [level, {**level, "value": 2}], description="Dach\n„A“")
    await scale(world, "shared", "a_roof", "Roofs", [level], action_threshold=2)
    await scale(world, "shared", "B_roof", "Roofs", [])
    await scale(world, "foreign", "theirs", "Theirs", [level])
    amounts = [(Decimal("12.50"), Decimal("0")), (Decimal("1000"), Decimal("0.0001")), (None, None)]
    for i, (quantity, cost) in enumerate(amounts):
        assessment = await world.add(
            "oe_condition_assessment",
            project_id=world.projects["shared"],
            element_name=f"Außenwand {i}",
            rating=i + 1,
            area="Nord" if i < 2 else "Süd",
            asset_ref=f"A-{i % 2}",
            quantity=quantity,
            unit_cost=cost,
            currency="EUR" if cost is not None else None,
            assessed_at=date(2026, 1, 10 + i),
            suggestion_confidence=0.75 if i else None,
            photos='[{"id": "p1", "caption": "Riss"}]' if i == 0 else "[]",
            created_at=START + timedelta(minutes=i),
        )
        action = await world.add(
            "oe_condition_action",
            project_id=world.projects["shared"],
            assessment_id=assessment,
            element_name=f"Außenwand {i}",
            action_type="repair",
            description="Fugen erneuern",
            first_year=2027 + i,
            priority=1,
            quantity=quantity,
            unit_cost=cost,
            status="proposed" if i < 2 else "approved",
            created_at=START + timedelta(minutes=i),
        )
        if i == 0:
            world.objects["assessment_id_shared"], world.objects["action_id_shared"] = assessment, action
        if i == 2:
            world.objects["approved_action"] = action
    for project in ("own", "company", "foreign", "archived"):
        row = {"project_id": world.projects[project], "element_name": "Dach", "created_at": START}
        world.objects[f"assessment_id_{project}"] = await world.add("oe_condition_assessment", rating=2, **row)
        world.objects[f"action_id_{project}"] = await world.add(
            "oe_condition_action", action_type="repair", description="", first_year=2030, priority=3, **row
        )
    await seed_edits(world)


RATED = "oe_condition_assessment"
ACT = "oe_condition_action"
NOBODY = "00000000-0000-4000-8000-000000000000"


def create(what: str, expect: int = 201, **how: Any) -> Case:
    """A new action. What is no part of a case goes into the body."""
    case = {key: how.pop(key) for key in ("by", "who", "check", "leaves", "again", "together") if key in how}
    body = {"project_id": "{shared}", "element_name": "Dach", "action_type": "repair", "first_year": 2030, **how}
    case.setdefault("leaves", {f"INSERT {ACT}": 1} if expect == 201 else {})
    return Case(what, NEW, method="POST", expect=expect, body=body, **case)


def change(what: str, body: Any, expect: int = 200, of: str = "action_id_shared", **how: Any) -> Case:
    how.setdefault("leaves", {f"UPDATE {ACT}": 1} if expect == 200 else {})
    return Case(what, NEW + f"/{{{of}}}", method="PATCH", expect=expect, body=body, **how)


def remove(what: str, path: str, expect: int = 204, **how: Any) -> Case:
    return Case(what, path, method="DELETE", expect=expect, **how)


ONE_ACTION = NEW + "/{action_id_shared}"
ONE_RATING = "/api/v1/condition/assessments/{assessment_id_shared}"
UNRATED = {f"DELETE {RATED}": 1, f"UPDATE {ACT}": 1}

WRITES = [
    create("an action", check=lambda b: (b["status"], b["source"], b["priority"]) == ("approved", "manual", 3)),
    create(
        "every field of an action",
        assessment_id="{assessment_id_shared}",
        asset_kind=" plant_item ",
        asset_ref="P-1",
        element_name="  Pumpe  ",
        area="Keller",
        description="Dichtung",
        interval_years=5,
        quantity="12.5000",
        unit="m2",
        unit_cost=99.5,
        currency="EUR",
        priority=1,
        notes="später",
        check=lambda b: (b["quantity"], b["unit_cost"], b["element_name"]) == ("12.5", "99.5", "Pumpe"),
    ),
    create("on a rating of another project", 404, assessment_id="{assessment_id_own}"),
    create("on an unknown rating", 404, assessment_id=NOBODY),
    create("an unknown type", 422, action_type="paint", by="python"),
    create("no element", 422, element_name="  ", by="python"),
    create("too early a year", 422, first_year=1899, by="python"),
    create("a negative quantity", 422, quantity=-1, by="python"),
    create("a quantity of five places", 422, quantity="1.00001", by="python"),
    create("a cost of three places", 422, unit_cost="1.001", by="python"),
    create("a small currency", 422, currency="eur", by="python"),
    create("an action sent twice", again=201, leaves={f"INSERT {ACT}": 2}),
    create("an action sent four times at once", together=4, leaves={f"INSERT {ACT}": 4}),
    change("another priority", {"priority": 4}),
    change("another description", {"description": " neu ", "notes": "n", "interval_years": 3}),
    change("nothing of an action", {}, leaves={}),
    change("the same figures", {"quantity": "12.500", "unit_cost": "0.00", "priority": 1}, leaves={}),
    change("figures taken away", {"quantity": None, "unit_cost": None}),
    change("done", {"status": "done"}),
    change("decided by who may not", {"status": "approved"}, 403, by="python"),
    change("decided by a manager", {"status": "rejected"}, who="manager"),
    change("decided as it is", {"status": "approved"}, of="approved_action"),
    change("a priority that is null", {"priority": None}, 0, by="python"),
    change("an unknown action", {}, 404, of="none"),
    change("an action of someone else", {}, 404, of="action_id_foreign", who="stranger"),
    change("an action changed twice", {"priority": 2}, again=200),
    change("an action changed four times at once", {"priority": 2}, together=4),
    remove("an action removed", ONE_ACTION, who="manager", leaves={f"DELETE {ACT}": 1}),
    remove("an unknown action removed", NEW + "/{none}", 404, who="manager", leaves={}),
    remove("an action removed twice", ONE_ACTION, who="manager", again=404, leaves={f"DELETE {ACT}": 1}),
    remove(
        "an action removed four times at once",
        ONE_ACTION,
        0,
        who="manager",
        together=4,
        statuses=(204, 404),
        leaves={f"DELETE {ACT}": 1},
    ),
    remove("a rating removed", ONE_RATING, who="manager", leaves=UNRATED),
    remove("an unknown rating removed", "/api/v1/condition/assessments/{none}", 404, who="manager", leaves={}),
    remove("a rating removed twice", ONE_RATING, who="manager", again=404, leaves=UNRATED),
    remove(
        "a rating removed four times at once",
        ONE_RATING,
        0,
        who="manager",
        together=4,
        statuses=(204, 404),
        leaves=UNRATED,
    ),
]


async def seed_edits(world: World) -> None:
    """Rows of "mine" and "foreign" that the writes change, outside every list read above."""
    mine = world.projects["mine"]
    for name, project, key in [("plain", mine, "own_used"), ("foreign", world.projects["foreign"], "default_6")]:
        world.objects[f"rating_{name}"] = await world.add(
            "oe_condition_assessment",
            project_id=project,
            element_name="Dach Ü",
            scale_key=key,
            rating=2,
            severity=2,
            quantity=Decimal("12.5000"),
            unit_cost=Decimal("3.00"),
            currency="EUR",
            assessed_at=date(2026, 2, 1),
            photos="[]",
            created_at=START,
        )
    for key, project in [("own_used", mine), ("own_free", mine), ("own_far", world.projects["foreign"])]:
        await world.add(
            "oe_condition_scale",
            project_id=project,
            key=key,
            name=f"Skala {key}",
            action_threshold=3,
            levels='[{"level": 1, "label": "gut"}, {"level": 2, "label": "schlecht"}]',
        )
    await planned(world)


async def planned(world: World) -> None:
    """Actions of every kind in a project of its own: overdue, recurring, unpriced and out of reach."""
    for number, (first, interval, quantity, cost, status, asset) in enumerate(
        (
            (2020, None, "12.5000", "80.10", "approved", "A-1"),
            (2027, 3, "1", "1000.01", "approved", "A-1"),
            (2019, 4, None, "333.33", "approved", ""),
            (2028, 0, "0", "10", "approved", None),
            (2029, None, "2", None, "approved", "Ä-3"),
            (2150, None, "2", "5", "approved", "A-4"),
            (2030, 1, "0.3333", "0.05", "proposed", "A-5"),
            (2026, None, "1", "5", "rejected", "A-6"),
        )
    ):
        await world.add(
            "oe_condition_action", project_id=world.projects["mine"], element_name=f"Dach {number}",
            action_type="replace", description="Größe", first_year=first, interval_years=interval, priority=number,
            quantity=quantity and Decimal(quantity), unit_cost=cost and Decimal(cost), status=status, asset_ref=asset,
            unit="m2", area="Nord" if number % 2 else None, currency=("CHF", "EUR", "", None)[number % 4],
        )  # fmt: skip


PLAN = "/api/v1/condition/plan?project_id={mine}&start_year=2026"


EMPTY: list[Case] = [
    Case("no assessments", ASSESSMENTS, check=lambda body: body["items"] == [] and body["total"] == 0),
]


def own(*keys: str) -> object:
    return lambda body: sorted(s["key"] for s in body["items"] if s["source"] == "custom") == sorted(keys)


async def takes_a_shipped_key(world: World) -> None:
    from app.modules.condition.scales import builtin_scales

    await world.db.execute(
        "UPDATE oe_condition_scale SET key = $1 WHERE key = 'z_roof'", next(iter(builtin_scales()))["key"]
    )


CASES = [
    Case("scales", SCALES, check=own("a_roof", "B_roof", "z_roof")),
    Case("scales, German", SCALES, headers={"Accept-Language": "de"}),
    Case("scales of a project without own ones", SCALES.format(shared="{own}"), who="lead", check=own()),
    Case("scales of a foreign project", SCALES.format(shared="{foreign}"), who="stranger", expect=404),
    Case("scales, a role without the permission", SCALES, who="nobody", expect=403),
    Case("scales, a shipped key is not replaced", SCALES, before=takes_a_shipped_key, check=own("a_roof", "B_roof")),
    Case("assessments, newest first", ASSESSMENTS, check=lambda body: body["total"] == 3),
    Case("one area", ASSESSMENTS + "&area=Nord", check=lambda body: body["total"] == 2),
    Case("one asset", ASSESSMENTS + "&asset_ref=A-1", check=lambda body: body["total"] == 1),
    Case("empty filters", ASSESSMENTS + "&area=&asset_ref=&inspection_id=", check=lambda body: body["total"] == 3),
    Case("of an unknown inspection", ASSESSMENTS + "&inspection_id=nothing", check=lambda body: body["total"] == 0),
    Case("too long an area", ASSESSMENTS + "&area=" + "x" * 256, expect=422, by="python"),
    Case("actions by year", ACTIONS, check=lambda body: body["total"] == 3),
    Case("approved actions", ACTIONS + "&status=approved", check=lambda body: body["total"] == 1),
    Case("plan", PLAN, check=lambda body: len(body["years"]) == 10 and body["totals"]["unpriced_actions"] == 1),
    Case("plan from this year", "/api/v1/condition/plan?project_id={shared}"),
    Case("plan with proposals", PLAN + "&include_proposed=true&horizon_years=100&inflation_rate=0.02"),
    Case("plan with every rate", PLAN + "&horizon_years=40&inflation_rate=0.035&discount_rate=0.0125"),
    Case("plan with falling prices", PLAN + "&horizon_years=20&inflation_rate=-0.015&discount_rate=0.050"),
    Case("plan with zero rates", PLAN + "&inflation_rate=0.00&discount_rate=0.0"),
    Case("plan of one year and half as much again", PLAN + "&horizon_years=2&inflation_rate=0.5"),
    Case("plan of an area", PLAN + "&area=Nord&asset_ref=A-1", check=lambda body: list(body["by_asset"]) == ["A-1"]),
    Case("plan with empty filters", PLAN + "&area=&asset_ref="),
    Case("plan of nothing", PLAN + "&area=nowhere", check=lambda body: body["currencies"] == []),
    Case("plan of an unknown series", PLAN + f"&index_series_id={UNKNOWN}", expect=422, by="python"),
    Case("plan with a rate and a series", PLAN + f"&inflation_rate=0.01&index_series_id={UNKNOWN}"),
    Case("plan with a rate in another spelling", PLAN + "&inflation_rate=2e-2", by="python"),
    *(
        Case(f"plan with {query}", f"{PLAN}&{query}", expect=422, by="python")
        for query in (
            "inflation_rate=1.1",
            "inflation_rate=-0.6",
            "discount_rate=-0.1",
            "horizon_years=0",
            "horizon_years=101",
            "start_year=1899",
            "index_series_id=x",
        )
    ),
    Case("an unknown status", ACTIONS + "&status=nothing", expect=422, by="python"),
    *WRITES,
]


# Removing a project's scale and editing a rating.
SCALE_ROOT = "/api/v1/condition/scales/"
MINE_QUERY = "?project_id={mine}"
RATING = "/api/v1/condition/assessments/{rating_plain}"
RATED, SCALE = "oe_condition_assessment", "oe_condition_scale"


def removal(name: str, path: str, expect: int = 204, **how) -> Case:
    # An administrator, for no holder of the permission is in the team of "mine".
    how = {"who": "admin", "leaves": {}} | ({} if expect == 204 else {"by": "python"}) | how
    return Case(name, path, method="DELETE", expect=expect, **how)


def rated(name: str, body: object, changed: bool = True, **how) -> Case:
    how = {"who": "ann", "leaves": {f"UPDATE {RATED}": 1} if changed else {}} | how
    return Case(name, RATING, method="PATCH", body=body, **how)


def unrated(name: str, body: object, expect: int, path: str = RATING, **how) -> Case:
    how = {"who": "ann", "leaves": {}, "by": "python"} | how
    return Case(name, path, method="PATCH", body=body, expect=expect, **how)


CASES += [
    removal("remove a scale", SCALE_ROOT + "own_free" + MINE_QUERY, leaves={f"DELETE {SCALE}": 1}),
    removal("remove a scale twice", SCALE_ROOT + "own_free" + MINE_QUERY, again=404, leaves={f"DELETE {SCALE}": 1}),
    removal("remove a scale in use", SCALE_ROOT + "own_used" + MINE_QUERY, 409),
    removal("remove a shipped scale", SCALE_ROOT + "default_6" + MINE_QUERY, 404),
    removal("remove a scale of another project", SCALE_ROOT + "own_far" + MINE_QUERY, 404),
    removal("remove a scale from outside", SCALE_ROOT + "own_far?project_id={foreign}", 404, who="manager", by="rust"),
    removal("remove a scale as viewer", SCALE_ROOT + "own_free" + MINE_QUERY, 403, who="viewer", by="rust"),
    rated(
        "edit a rating",
        {
            "asset_kind": "plant_item",
            "asset_ref": " P-1 ",
            "element_name": " Dach neu ",
            "element_code": "330",
            "area": "Süd",
            "defect_description": "Riss",
            "recommended_action": "Fugen",
            "quantity": "7.2500",
            "unit": "m2",
            "unit_cost": 4.5,
            "currency": "CHF",
            "assessed_at": "2026-03-04",
            "notes": "n",
        },
    ),
    rated(
        "clear a rating",
        {"quantity": None, "unit_cost": None, "currency": None, "assessed_at": None, "asset_ref": None},
    ),
    rated("a rating as it is", {"quantity": 12.5, "unit_cost": "3", "currency": "EUR"}, changed=False),
    rated("edit a rating with nothing", {}, changed=False),
    rated("edit a rating at once", {"notes": "z"}, together=3, leaves=None),
    rated("edit the severity", {"severity": 3}, by="python", leaves=None),
    unrated("edit to a fifth place", {"quantity": "1.00001"}, 422),
    unrated("edit to a third place of the cost", {"unit_cost": "1.001"}, 422),
    unrated("edit to a negative quantity", {"quantity": -1}, 422),
    unrated("edit to a bad currency", {"currency": "eur"}, 422),
    unrated("edit to no element", {"element_name": ""}, 422),
    unrated("edit to no kind of asset", {"asset_kind": "house"}, 422),
    unrated("edit a rating as viewer", {"notes": "y"}, 403, who="viewer"),
    unrated("edit a foreign rating", {"notes": "y"}, 404, "/api/v1/condition/assessments/{rating_foreign}", by="rust"),
    unrated("edit an unknown rating", {"notes": "y"}, 404, "/api/v1/condition/assessments/{none}"),
]

CHECKS = "/api/v1/condition/validate?project_id={}"
_rated = seed


async def seed(world: World) -> None:  # noqa: F811
    """Also, in the project own, a rating off its scale, two of one asset, and work without a price."""
    await _rated(world)
    own = world.projects["own"]
    for name, reference, level, scale_key, more in (
        ("Tor", None, 9, "default_6", {}),
        ("Kran «5»", "K-1", 6, "default_6", {"severity": 2, "extent_pct": 10.0}),
        ("Kran «5»", " k-1", 6, "default_6", {}),
        ("Rampe", None, 1, "gone", {}),
        ("DACH", "", 6, "default_6", {}),
    ):
        row = {"project_id": own, "element_name": name, "asset_ref": reference, "rating": level, "scale_key": scale_key}
        day = date(2026, 2, 1) + timedelta(days=len(name))
        await world.add(RATED, **row, assessed_at=day, created_at=START, **more)
    await world.add(
        ACT,
        project_id=own,
        element_name="Zaun",
        action_type="repair",
        description="",
        first_year=2031,
        priority=3,
        status="approved",
        created_at=START,
    )


def broken(*rules: str) -> Any:
    return lambda body: {one["rule_id"].removeprefix("condition.") for one in body["results"]} == set(rules)


EVERY_RULE = ("rating_on_scale", "poor_rating_has_action", "action_priced", "defect_record_complete")
CASES += [
    Case("rules", CHECKS.format("{shared}")),
    Case("rules, all of them", CHECKS.format("{own}"), who="lead", check=broken(*EVERY_RULE)),
    Case("rules, all of them, German", CHECKS.format("{own}"), who="lead", headers={"Accept-Language": "de"}),
    Case("rules, a viewer", CHECKS.format("{shared}"), who="viewer"),
    Case("rules of a foreign project", CHECKS.format("{foreign}"), who="stranger", expect=404),
    Case("rules, a role that is none", CHECKS.format("{shared}"), who="nobody", expect=403),
]
