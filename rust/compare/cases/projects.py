"""Projects: the list, one project, and what hangs on it."""

import json
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from kit import (
    UNKNOWN,
    Case,
    World,
    as_sent,
)

TABLES: list[str] = ["oe_projects_wbs", "oe_projects_milestone", "oe_core_audit_log"]
LIST = "/api/v1/projects/"
ONE = LIST + "{shared}"
UNITS, PARTS, PRESETS = LIST + "unit-system-default", LIST + "subdivisions", LIST + "wizard/presets"
PROFILE, MODULES = ONE + "/profile", ONE + "/modules"
HISTORY, WBS = ONE + "/status-history", ONE + "/wbs/"
MILESTONES, RIGHTS, MATCHING = (
    LIST + "{mine}/" + part for part in ("milestones/", "folder-permissions/", "match-settings")
)

START = datetime(2026, 1, 31, 23, 59, 59, tzinfo=UTC)
FULL = {
    "name": "  Büro \t am   Main  ",
    "description": "Beam <200 mm & R&D \n\n  второй этаж \n",
    "region": "DACH",
    "classification_standard": "din276",
    "currency": "EUR",
    "locale": "de",
    "validation_rule_sets": '["boq_quality", "din276"]',
    "compliance_rule_packs": '["universal"]',
    "metadata": '{"z": 1, "a": {"y": null, "b": [true, 0.1, -2.5, 1e2]}, "ü": "ß"}',
    "project_code": "P-0001",
    "project_type": "office",
    "phase": "design",
    "address": '{"street": "Mainkai 1", "lat": 50.110924, "lng": 8.682127000000001, "country": "Canada"}',
    "country_code": None,
    "contract_value": "1234567890123.4500",
    "budget_estimate": "0",
    "contingency_pct": "-0.50",
    "gross_floor_area": "",
    "planned_start_date": "2026-01-15",
    "planned_end_date": "31.12.2026",
    "custom_fields": "{}",
    "fx_rates": '[{"code": "USD", "rate": "0.9200", "label": "US-Dollar"}, {"code": "HUF", "rate": "1E-3"}]',
    "default_vat_rate": "19.0",
    "custom_units": '["Stk", "м²"]',
}


async def write(world: World, project: str, **values: Any) -> None:
    sets = ", ".join(f'"{name}" = ${i}' for i, name in enumerate(values, 2))
    await world.db.execute(
        f"UPDATE oe_projects_project SET {sets} WHERE id = $1", world.projects[project], *values.values()
    )


def having(table: str, project: str, **values: Any) -> Callable[[World], Awaitable[None]]:
    """Change the rows of a project before the case."""
    key = "id" if table == "oe_projects_project" else "project_id"
    sets = ", ".join(f'"{name}" = ${i}' for i, name in enumerate(values, 2))

    async def change(world: World) -> None:
        await world.db.execute(f"UPDATE {table} SET {sets} WHERE {key} = $1", world.projects[project], *values.values())

    return change


async def seed(world: World) -> None:
    ids, people = world.projects, world.people
    for i, name in enumerate(("shared", "own", "mine", "foreign", "company", "archived")):
        # Two pairs share their creation time, so the id has to decide.
        moment = START + timedelta(days=i // 2, microseconds=500000 if i % 4 == 0 else 0)
        await write(world, name, created_at=moment, updated_at=moment, fx_rates="[]", custom_units="[]")
    await write(world, "shared", **FULL)
    await write(world, "own", country_code="tr", parent_project_id=ids["shared"], status="on_hold")
    await write(world, "mine", country_code="US", subdivision_code="US-CA", address="null", status="finished")

    for project in ("shared", "own", "mine", "foreign", "company", "archived"):
        await world.add(
            "oe_project_profile",
            project_id=ids[project],
            preset="cost_estimation_only",
            activity='["construction", "", null, "design"]',
            phases='"tender"',
            role="estimator",
            region="Zürich",
            language="de",
            extensions_enabled="[]",
            setup_completion='{"wizard_steps_completed": [1, 2], "completion_score": 0.83}',
        )
        await world.add("oe_projects_match_settings", project_id=ids[project], auto_link_threshold=0.85)
    rows = [("boq", True, "must", 100, 2), ("schedule", False, "hidden", -5, None), ("costs", True, "should", 0, 1)]
    for name, enabled, tier, score, ordinal in rows:
        await world.add(
            "oe_project_module",
            project_id=ids["shared"],
            module_name=name,
            enabled=enabled,
            tier=tier,
            score=score,
            ordinal=ordinal,
            why="größer" if enabled else None,
        )

    for i, (before, after) in enumerate((("active", "on_hold"), (None, "active"), ("on_hold", "archived"))):
        await world.add(
            "oe_project_status_history",
            project_id=ids["shared"],
            from_status=before,
            to_status=after,
            changed_by=people["ben"] if i else None,
            note="wegen Prüfung" if i else None,
            created_at=START + timedelta(hours=i // 2),
        )

    parent = await world.add(
        "oe_projects_wbs",
        project_id=ids["shared"],
        code="1",
        name="Rohbau",
        name_translations='{"en": "Shell", "ru": "Коробка"}',
        level=0,
        sort_order=2,
        wbs_type="cost",
        planned_cost="1000.5000",
        planned_hours="0",
    )
    for code, order, translations in (("1.1", 3, "null"), ("0", -1, "{}")):
        await world.add(
            "oe_projects_wbs",
            project_id=ids["shared"],
            parent_id=parent,
            code=code,
            name=code,
            name_translations=translations,
            level=1,
            sort_order=order,
            wbs_type="scope",
            metadata='{"b": 1, "a": 2}',
        )

    dates = ["2026-05-01", "30.04.2026", "05/02/2026", None, "soon", "2026-05-01T08:00:00", "", " 2026-05-01 "]
    for i, planned in enumerate(dates):
        await world.add(
            "oe_projects_milestone",
            project_id=ids["mine"],
            name=f"Meilenstein {i}",
            milestone_type="payment",
            planned_date=planned,
            status="pending",
            linked_payment_pct="33.30" if i else None,
            created_at=START - timedelta(minutes=i),
        )

    rights = [("document", None, "viewer", 0), ("document", "drawing", "editor", 2), ("photo", None, "owner", None)]
    for person, revoked in (("ben", False), ("viewer", False), ("manager", True)):
        for kind, path, role, hours in rights:
            # One granted hour each, so that no two rows of the answer tie.
            granted = None if hours is None else START + timedelta(hours=hours, minutes=len(person))
            if granted is None and person != "ben":
                continue
            await world.add(
                "oe_documents_folder_permission",
                project_id=ids["mine"],
                user_id=people[person],
                scope_kind=kind,
                scope_path=path,
                role=role,
                granted_by=people["ann"],
                granted_at=granted,
                revoked=revoked,
            )
    await world.db.execute("UPDATE oe_users_user SET full_name = '' WHERE id = $1", people["viewer"])
    await to_change(world)


async def to_change(world: World) -> None:
    """The nodes and milestones the write cases change."""
    for project in ("mine", "own", "foreign"):
        ids = world.projects[project]
        node = {"project_id": ids, "level": 0, "sort_order": 0, "wbs_type": "cost", "name_translations": "null"}
        parent = await world.add("oe_projects_wbs", code="1", name="Rohbau", metadata='{"b": 1}', **node)
        world.objects[f"wbs_id_{project}"] = parent
        if project == "mine":
            child = {**node, "level": 1, "parent_id": parent}
            world.objects["wbs_child"] = await world.add("oe_projects_wbs", code="1.1", name="Decke", **child)
        else:
            # "mine" has its milestones already, with the dates the reads sort by.
            world.objects[f"milestone_id_{project}"] = await world.add(
                "oe_projects_milestone", project_id=ids, name="Abnahme", milestone_type="general", status="pending"
            )
    world.objects["milestone_id_mine"] = await world.add(
        "oe_projects_milestone",
        project_id=world.projects["mine"],
        name="Richtfest",
        milestone_type="general",
        planned_date="2026-06-01",
        status="pending",
        linked_payment_pct="10",
    )


def state(status: str) -> Callable[[World], Awaitable[None]]:
    async def change(world: World) -> None:
        await world.db.execute(
            "UPDATE oe_projects_milestone SET status = $1 WHERE id = $2", status, world.objects["milestone_id_mine"]
        )

    return change


async def designed(world: World) -> None:
    """Give a project a design setup, which has its breakdown checked."""
    await world.fill("oe_design_setup", project_id=world.projects["company"], hierarchical_codes=False)


def count(expected: int) -> Callable[[Any], bool]:
    return lambda body: len(body) == expected


#: Projects that other case files add for the people of the shared one.
APART = ("apart", "framework_case", "guarantees_case", "plan_case")


def listed(expected: int) -> Callable[[Any], bool]:
    return lambda body: sum(row["name"] not in APART for row in body) == expected


def values(name: str, *expected: Any) -> Callable[[Any], bool]:
    return lambda body: [row[name] for row in body] == list(expected)


def has(**expected: Any) -> Callable[[Any], bool]:
    return lambda body: {name: body[name] for name in expected} == expected


def full(body: dict[str, Any]) -> bool:
    return (
        body["name"] == "Büro am Main"
        and body["description"] == "Beam <200 mm & R&D\n\nвторой этаж"
        and body["contract_value"] == "1234567890123.4500"
        and body["payment_forms"] == ["aia-application"]
        and body["is_hakedis_eligible"] is False
        and body["address"]["lng"] == 8.682127000000001
    )


def changed(title: str, /, project: str = "own", by: str = "rust", expect: int = 200, **stored: Any) -> list[Case]:
    """One project, and the list it is in, with other values stored. Later cases see them too."""
    before = having("oe_projects_project", project, **stored)
    return [
        Case(f"{title}: {what}", path, who="lead", by=by, before=before, expect=expect)
        for what, path in (("project", LIST + "{" + project + "}"), ("list", LIST))
    ]


def python(name: str, path: str, expect: int = 422, **how: Any) -> Case:
    return Case(name, path, expect=expect, by="python", **how)


EMPTY = [
    Case("no project", LIST, who="stranger", check=count(0)),
    *(Case("nothing yet", path, check=count(0)) for path in (HISTORY, HISTORY + "/", WBS, MILESTONES, RIGHTS)),
]
CASES = [
    # The list: who sees what, in which order.
    Case("own and team projects", LIST, check=listed(2)),
    Case("owner of several", LIST, who="ben", check=listed(3)),
    Case("own projects and those of the company", LIST, who="lead", check=listed(2)),
    Case("projects of the default company", LIST, who="clerk", check=lambda body: len(body) >= 4),
    Case("no project", LIST, who="stranger", check=count(0)),
    Case("administrator", LIST, who="admin", check=lambda body: len(body) >= 5),
    Case("language of the reader", LIST, headers={"Accept-Language": "de"}, check=listed(2)),
    *(
        Case(f"status {status}", f"{LIST}?status={status}", who=who, check=listed(found))
        for status, who, found in (
            ("all", "lead", 3),
            ("archived", "lead", 1),
            ("active", "ann", 1),
            ("finished", "ann", 1),
            ("on_hold", "lead", 1),
            ("template", "ann", 0),
        )
    ),
    *(
        Case(f"page {query}", f"{LIST}?{query}", who="admin")
        for query in ("limit=1", "limit=1&offset=1", "limit=2&offset=1&status=all", "limit=500", "offset=100000")
    ),
    Case("a parameter twice", LIST + "?limit=500&limit=1", check=count(1)),
    Case("an unknown parameter", LIST + "?sort=name", check=listed(2)),
    *(
        python(f"bad {query}", f"{LIST}?{query}")
        for query in ("limit=0", "limit=501", "limit=x", "offset=-1", "status=", "status=deleted", "status=Active")
    ),
    # One project.
    Case("every field", ONE, check=full),
    Case("every field, in Russian", ONE, headers={"Accept-Language": "ru"}, check=full),
    Case("Turkish project", LIST + "{own}", who="lead", check=has(is_hakedis_eligible=True, payment_forms=[])),
    Case("American project", LIST + "{mine}", check=has(is_aia_eligible=True, address=None)),
    *changed("numbers beyond a float", metadata='{"n": 18446744073709551615, "m": -9223372036854775808}'),
    *changed("empty lists", validation_rule_sets="[]", compliance_rule_packs="[]"),
    *changed("country of the address", country_code="", address='{"country": " u.s.a. "}'),
    *changed("no country in the address", address='{"country": null}'),
    *changed("markup in a name", name="Tower <b>A</b>"),
    Case("a name without its markup", LIST + "{own}", who="lead", check=has(name="Tower A")),
    *changed("an entity in a text", name="Tower", description="A &amp; B"),
    Case("a text without its entity", LIST + "{own}", who="lead", check=has(description="A & B")),
    *changed("a tag that goes with its content", by="python", description="<script>x</script>door"),
    *changed("a small fraction", by="python", description="", metadata='{"n": 0.00001}'),
    # jsonb stores these two as a whole number and as zero.
    *changed("a large fraction", metadata='{"n": 1e16}'),
    Case("a large fraction as stored", LIST + "{own}", who="lead", check=has(metadata={"n": 10**16})),
    *changed("a negative zero", metadata='{"n": -0.0}'),
    *changed("a number of many digits", by="python", metadata='{"n": 1e30}'),
    *changed("a project of a pack", metadata='{"partner_pack": "somebody"}')[:1],
    changed("a project of a pack", by="python", metadata='{"partner_pack": "somebody"}')[1],
    *changed("back to nothing", metadata="{}"),
    # Defaults by country.
    *(
        Case(f"{path.rsplit('/', 1)[1]} {query}", f"{path}?{query}")
        for path in (UNITS, PARTS)
        for query in (
            "",
            "country_code=US",
            "country_code=%20us%20",
            "country_code=DE",
            "country_code=ZZ",
            "country_code=toolong8",
            "country_code=&region=Canada",
            "country_code=CA&region=US",
            "region=uk",
            "region=US",
            "region=Deutschland",
            "region=%20united%20states%20",
            "region=%D0%93%D0%B5%D1%80%D0%BC%D0%B0%D0%BD%D0%B8%D1%8F",
            "region=DACH",
            "region=" + "x" * 100,
        )
    ),
    *(
        python(f"too long: {query}", f"{path}?{query}")
        for path in (UNITS, PARTS)
        for query in ("country_code=123456789", "region=" + "x" * 101)
    ),
    Case("imperial", UNITS + "?country_code=us", check=has(unit_system="imperial")),
    Case("states", PARTS + "?region=USA", check=lambda body: len(body["subdivisions"]) >= 50),
    Case("presets", PRESETS, check=count(9)),
    # Setup.
    Case("profile", PROFILE, check=lambda body: body["enabled_count"] == 2 and body["must_count"] == 1),
    Case("modules in order", MODULES, check=values("module_name", "costs", "boq", "schedule")),
    Case("no modules", LIST + "{mine}/modules", check=count(0)),
    *(
        Case(
            f"profile with {name} stored as {value}",
            PROFILE,
            before=having("oe_project_profile", "shared", **{name: value}),
        )
        for name, value in (
            ("activity", "null"),
            ("activity", '""'),
            ("phases", "[]"),
            ("setup_completion", "[]"),
            ("setup_completion", "{}"),
        )
    ),
    *(
        python(
            f"profile with {name} stored as {value}",
            PROFILE,
            expect=200,
            before=having("oe_project_profile", "shared", **{name: value}),
        )
        for name, value in (("activity", "[1, 2]"), ("activity", "5"))
    ),
    Case("profile restored", PROFILE, before=having("oe_project_profile", "shared", activity='["design"]')),
    # What hangs on a project.
    *(
        Case("newest change first", path, check=lambda body: len(body) == 3 and body[0]["to_status"] == "archived")
        for path in (HISTORY, HISTORY + "/")
    ),
    Case("breakdown in order", WBS, check=values("code", "0", "1", "1.1")),
    Case("no breakdown", LIST + "{company}/wbs/", who="ben", check=count(0)),
    Case(
        "milestones by day, whatever the format",
        MILESTONES,
        check=lambda body: [row["name"][-1] for row in body] == list("17052t643"),
    ),
    Case("no milestones", ONE + "/milestones/", who="ben", check=count(0)),
    python(
        "a date without leading zeros",
        MILESTONES,
        expect=200,
        before=having("oe_projects_milestone", "mine", planned_date="1.4.2026"),
    ),
    Case("one date for all", MILESTONES, before=having("oe_projects_milestone", "mine", planned_date="2026-04-01")),
    Case("folder rights", RIGHTS, check=count(5)),
    Case("no folder rights", LIST + "{own}/folder-permissions/", who="lead", check=count(0)),
    *(
        Case(f"folder rights, {query}", f"{RIGHTS}?{query}", check=count(found))
        for query, found in (
            ("scope_kind=document", 2),
            ("scope_kind=document&scope_path=", 2),
            ("scope_kind=document&scope_path=drawing", 2),
            ("scope_kind=document&scope_path=other", 0),
            ("scope_path=drawing", 5),
            ("scope_kind=photo", 1),
            ("scope_kind=", 0),
        )
    ),
    Case("match settings", MATCHING, check=has(auto_link_threshold=0.85, mode="manual")),
    *(
        Case(
            f"threshold {value}",
            MATCHING,
            before=having("oe_projects_match_settings", "mine", auto_link_threshold=value),
        )
        for value in (0.0, 1.0, 0.30000000000000004, 0.0001)
    ),
    python(
        "a tiny threshold",
        MATCHING,
        expect=200,
        before=having("oe_projects_match_settings", "mine", auto_link_threshold=0.00001),
    ),
    Case(
        "a catalogue and one source",
        MATCHING,
        before=having(
            "oe_projects_match_settings",
            "mine",
            auto_link_threshold=0.9,
            cost_database_id="DE_BERLIN",
            sources_enabled=json.dumps(["bim"]),
        ),
        check=has(cost_database_id="DE_BERLIN", sources_enabled=["bim"]),
    ),
    # The other spelling of each path.
    *(
        python("the other spelling of the path", path, expect=0)
        for path in (LIST[:-1], ONE + "/", WBS[:-1], MILESTONES[:-1], RIGHTS[:-1], MATCHING + "/", PROFILE + "/")
    ),
]

# Writes.

NODES, NODE = LIST + "{mine}/wbs/", LIST + "{mine}/wbs/{wbs_id_mine}"
STONE = MILESTONES + "{milestone_id_mine}"
UNKNOWN_NODE, UNKNOWN_STONE = NODES + UNKNOWN, MILESTONES + UNKNOWN
GERMAN = {"Accept-Language": "de"}
ADD_NODE, SET_NODE, DROP_NODE = (f"{verb} oe_projects_wbs" for verb in ("INSERT", "UPDATE", "DELETE"))
ADD_STONE, SET_STONE, DROP_STONE = (f"{verb} oe_projects_milestone" for verb in ("INSERT", "UPDATE", "DELETE"))

NEW_NODE = {
    "parent_id": "{wbs_id_mine}",
    "code": " 1.2 ",
    "name": "  Wände – Süd ",
    "name_translations": {"en": "Walls", "ru": "Стены"},
    "level": 1,
    "sort_order": 7,
    "wbs_type": "scope",
    "planned_cost": "1000.50",
    "planned_hours": "40",
    "metadata": {"z": 1, "a": {"b": [True, None, 0.5, "ü"]}},
}
NEW_STONE = {
    "name": " Übergabe ",
    "milestone_type": "payment",
    "planned_date": "2026-07-01",
    "actual_date": "02.07.2026",
    "status": "completed",
    "linked_payment_pct": " 12.50 ",
    "metadata": {"z": 1, "a": "ü"},
}

BODY = {
    "POST /api/v1/projects/{project_id}/wbs/": {"code": "9", "name": "Dach"},
    "PATCH /api/v1/projects/{project_id}/wbs/{wbs_id}": {"name": "Dach"},
    "POST /api/v1/projects/{project_id}/milestones/": {"name": "Dach dicht"},
    "PATCH /api/v1/projects/{project_id}/milestones/{milestone_id}": {"name": "Dach dicht"},
    "PATCH /api/v1/projects/{project_id}/match-settings": {"mode": "auto"},
}


def post(name: str, path: str, body: Any, expect: int = 201, leaves: dict[str, int] | None = None, **how: Any) -> Case:
    return Case(name, path, method="POST", body=body, expect=expect, leaves=leaves, **how)


def patch(name: str, path: str, body: Any, expect: int = 200, leaves: dict[str, int] | None = None, **how: Any) -> Case:
    return Case(name, path, method="PATCH", body=body, expect=expect, leaves=leaves, **how)


def delete(name: str, path: str, leaves: dict[str, int], expect: int = 204, **how: Any) -> Case:
    return Case(name, path, method="DELETE", expect=expect, leaves=leaves, **how)


def refused(make: Callable[..., Case], name: str, path: str, body: Any, expect: int = 422, **how: Any) -> list[Case]:
    """A refusal Rust words itself or leaves to Python, in two languages."""
    by = "python" if expect == 422 else "rust"
    return [
        make(name, path, body, expect, {}, by=by, **how),
        make(f"{name}, German", path, body, expect, {}, by=by, headers=GERMAN, **how),
    ]


ONE_NODE, ONE_STONE = {ADD_NODE: 1}, {ADD_STONE: 1}
NODE_SET, STONE_SET = {SET_NODE: 1}, {SET_STONE: 1}
BARE = {"code": "2", "name": "Ausbau"}

CASES += [
    post("a node with every field", NODES, NEW_NODE, leaves=ONE_NODE, check=has(code="1.2", name="Wände – Süd")),
    post("a node with the defaults", NODES, BARE, leaves=ONE_NODE, check=has(wbs_type="cost", name_translations=None)),
    post(
        "a node with nulls",
        NODES,
        {**BARE, "parent_id": None, "name_translations": None, "planned_cost": None, "planned_hours": None},
        leaves=ONE_NODE,
    ),
    post("a node with a code on file", NODES, {**BARE, "code": "1"}, leaves=ONE_NODE),
    post("a node twice", NODES, BARE, leaves={ADD_NODE: 2}, again=201),
    *refused(post, "a node under nothing", NODES, {**BARE, "parent_id": UNKNOWN}, 400),
    *refused(post, "a node under one of another project", NODES, {**BARE, "parent_id": "{wbs_id_foreign}"}, 400),
    *(
        post(f"a node {name}", NODES, body, 422, {}, by="python")
        for name, body in (
            ("without a code", {"name": "Ausbau"}),
            ("with a blank name", {**BARE, "name": "  "}),
            ("with a long code", {**BARE, "code": "1" * 51}),
            ("below level zero", {**BARE, "level": -1}),
        )
    ),
    post("a node with a name to strip", NODES, {**BARE, "name_translations": {"en": " Fit out "}}, by="python"),
    post("a node of a designed project", LIST + "{company}/wbs/", BARE, who="ben", by="python", before=designed),
    patch("a node renamed", NODE, {"name": " Rohbau neu "}, leaves=NODE_SET, check=has(name="Rohbau neu", code="1")),
    patch("every field of a node", NODE, {**NEW_NODE, "parent_id": None}, leaves=NODE_SET),
    patch(
        "a node emptied",
        NODE,
        {"parent_id": None, "name_translations": None, "planned_cost": None, "planned_hours": None, "metadata": {}},
        leaves=NODE_SET,
    ),
    patch("a node set as it is", NODE, {"name": "Rohbau"}, leaves=NODE_SET),
    patch("a node set to nothing", NODE, {}, leaves={}),
    patch("a node under its child", NODE, {"parent_id": "{wbs_child}"}, leaves=NODE_SET),
    patch("a node changed twice", NODE, {"sort_order": 3}, leaves={SET_NODE: 2}, again=200),
    patch("a node changed at once", NODE, {"sort_order": 4}, leaves=NODE_SET, together=2),
    *refused(patch, "a node as its own parent", NODE, {"parent_id": "{wbs_id_mine}"}, 400),
    *refused(patch, "a node moved under nothing", NODE, {"parent_id": UNKNOWN}, 400),
    *refused(patch, "a node moved to another project", NODE, {"parent_id": "{wbs_id_foreign}"}, 400),
    *refused(patch, "an unknown node", UNKNOWN_NODE, {"name": "x"}, 404),
    *refused(patch, "an unknown node, nothing to set", UNKNOWN_NODE, {}, 404),
    *refused(patch, "a node of another project", NODES + "{wbs_id_foreign}", {"name": "x"}, 404),
    patch("a node without a name", NODE, {"name": None}, 0, by="python"),
    patch("a node with a blank code", NODE, {"code": " "}, 422, {}, by="python"),
    delete("a node with a child removed", NODE, {DROP_NODE: 1, SET_NODE: 1}),
    delete("a child removed", NODES + "{wbs_child}", {DROP_NODE: 1}),
    delete("an unknown node removed", UNKNOWN_NODE, {}),
    delete("a node of another project removed", NODES + "{wbs_id_foreign}", {}),
    delete("a node removed twice", NODES + "{wbs_child}", {DROP_NODE: 1}, again=204),
    delete("a node removed at once", NODES + "{wbs_child}", {DROP_NODE: 1}, together=2),
    post(
        "a milestone with every field", MILESTONES, NEW_STONE, leaves=ONE_STONE, check=has(linked_payment_pct="12.50")
    ),
    post(
        "a milestone with the defaults",
        MILESTONES,
        {"name": "Start"},
        leaves=ONE_STONE,
        check=has(milestone_type="general", status="pending", planned_date=None),
    ),
    post(
        "a milestone with nulls and a blank share",
        MILESTONES,
        {"name": "Start", "planned_date": None, "actual_date": None, "linked_payment_pct": " "},
        leaves=ONE_STONE,
        check=has(linked_payment_pct=None),
    ),
    *(
        post(f"a milestone on {day}", MILESTONES, {"name": "Start", "planned_date": day}, leaves=ONE_STONE)
        for day in ("31.12.2026", "12/31/2026")
    ),
    post("a milestone twice", MILESTONES, {"name": "Start"}, leaves={ADD_STONE: 2}, again=201),
    *(
        post(f"a milestone {name}", MILESTONES, {"name": "Start", **body}, expect, leaves, by="python")
        for name, body, expect, leaves in (
            ("on a date without leading zeros", {"planned_date": "1.4.2026"}, 201, ONE_STONE),
            ("on no date", {"planned_date": "soon"}, 422, {}),
            ("on a day there is none of", {"actual_date": "2026-02-30"}, 422, {}),
            ("with an unknown status", {"status": "done"}, 422, {}),
            ("with a share above all", {"linked_payment_pct": "100.01"}, 422, {}),
            ("with a share below nothing", {"linked_payment_pct": "-1"}, 422, {}),
            ("with a share in words", {"linked_payment_pct": "half"}, 422, {}),
        )
    ),
    patch("every field of a milestone", STONE, {**NEW_STONE, "status": "in_progress"}, leaves=STONE_SET),
    patch(
        "a milestone emptied",
        STONE,
        {"planned_date": None, "actual_date": None, "linked_payment_pct": "", "metadata": {}},
        leaves=STONE_SET,
        check=has(planned_date=None, linked_payment_pct=None),
    ),
    patch("a milestone set to nothing", STONE, {}, leaves={}),
    patch("a milestone left in its state", STONE, {"status": "pending"}, leaves=STONE_SET, before=state("pending")),
    *(
        patch(f"a milestone from {old} to {new}", STONE, {"status": new}, leaves=STONE_SET, before=state(old))
        for old, new in (
            ("pending", "in_progress"),
            ("pending", "cancelled"),
            ("in_progress", "completed"),
            ("in_progress", "pending"),
            ("completed", "in_progress"),
            ("cancelled", "pending"),
        )
    ),
    *(
        case
        for old, new in (("pending", "completed"), ("completed", "cancelled"), ("cancelled", "completed"))
        for case in refused(
            patch, f"a milestone not from {old} to {new}", STONE, {"status": new}, 400, before=state(old)
        )
    ),
    patch("a milestone out of no known state", STONE, {"status": "pending"}, 400, {}, by="python", before=state("x")),
    patch("a milestone without a state", STONE, {"status": None}, 0, by="python", before=state("pending")),
    patch("a milestone changed twice", STONE, {"status": "in_progress"}, leaves={SET_STONE: 2}, again=200),
    patch("a milestone changed at once", STONE, {"name": "Fest"}, leaves=STONE_SET, together=2),
    *refused(patch, "an unknown milestone", UNKNOWN_STONE, {"name": "x"}, 404),
    *refused(patch, "a milestone of another project", MILESTONES + "{milestone_id_foreign}", {"name": "x"}, 404),
    delete("a milestone removed", STONE, {DROP_STONE: 1}),
    delete("an unknown milestone removed", UNKNOWN_STONE, {}),
    delete("a milestone of another project removed", MILESTONES + "{milestone_id_foreign}", {}),
    delete("a milestone removed twice", STONE, {DROP_STONE: 1}, again=204),
    delete("a milestone removed at once", STONE, {DROP_STONE: 1}, together=2),
]


# A create answers its objects as they were written, not in the order jsonb keeps.
CASES += [
    as_sent(CASES, "a node with every field", "metadata"),
    as_sent(CASES, "a milestone with every field", "metadata"),
]

RESET = MATCHING + "/reset"
NO_SETTINGS = LIST + "{company}/match-settings"
EVERY_SETTING = {
    "target_language": " DE ",
    "classifier": "DIN276",
    "auto_link_threshold": 0.5,
    "auto_link_enabled": True,
    "mode": "Auto",
    "sources_enabled": ["DWG", " bim ", "", "dwg"],
    "cost_database_id": " DE_BERLIN ",
}
AUDITED = {
    "UPDATE oe_projects_match_settings": 1,
    "INSERT oe_core_audit_log": 1,
    "INSERT oe_activity_log": 1,
}
# The row is as before, the audit rows are written.
NOTED = {"INSERT oe_core_audit_log": 1, "INSERT oe_activity_log": 1}
NOTED_TWICE = dict.fromkeys(NOTED, 2)
AUDITED_TWICE = AUDITED | NOTED_TWICE
DEFAULTS = having(
    "oe_projects_match_settings", "mine", classifier="none", cost_database_id=None, auto_link_threshold=0.85,
    auto_link_enabled=False, mode="manual", target_language="en",
    sources_enabled=json.dumps(["bim", "pdf", "dwg", "photo"]),
)  # fmt: skip
CHANGED = having(
    "oe_projects_match_settings", "mine", classifier="nrm", cost_database_id="DE_BERLIN", auto_link_threshold=0.9
)


async def unset(world: World) -> None:
    await world.db.execute("DELETE FROM oe_projects_match_settings WHERE project_id = $1", world.projects["company"])


CASES += [
    patch("every match setting", MATCHING, EVERY_SETTING, leaves=AUDITED, check=has(sources_enabled=["dwg", "bim"])),
    patch("a threshold of one", MATCHING, {"auto_link_threshold": 1}, leaves=AUDITED),
    patch("no source", MATCHING, {"sources_enabled": []}, leaves=AUDITED),
    patch("a catalogue taken away", MATCHING, {"cost_database_id": None}, leaves=AUDITED, before=CHANGED),
    patch("match settings set as they are", MATCHING, {"mode": "manual"}, leaves=NOTED),
    patch("match settings set to nothing", MATCHING, {}, leaves={}),
    patch("match settings changed twice", MATCHING, {"mode": "auto"}, leaves=AUDITED_TWICE, again=200),
    patch(
        "match settings set at once to what they are", MATCHING, {"classifier": "nrm"}, leaves=NOTED_TWICE, together=2
    ),
    *(
        patch(f"match settings {name}", MATCHING, body, expect, {} if expect == 422 else None, by="python")
        for name, body, expect in (
            ("with another classifier", {"classifier": "cesmm"}, 422),
            ("with another mode", {"mode": "semi"}, 422),
            ("with another source", {"sources_enabled": ["video"]}, 422),
            ("with a long language", {"target_language": "deu"}, 422),
            ("above one", {"auto_link_threshold": 1.01}, 422),
            ("with a long catalogue", {"cost_database_id": "x" * 33}, 422),
            ("with a null mode", {"mode": None}, 0),
        )
    ),
    patch("the first change of settings", NO_SETTINGS, {"mode": "auto"}, by="python", who="ben", before=unset),
    Case("match settings put back", RESET, method="POST", expect=200, leaves=AUDITED, before=CHANGED),
    Case("default settings put back", RESET, method="POST", expect=200, leaves=NOTED, before=DEFAULTS),
    Case(
        "settings put back at once",
        RESET,
        method="POST",
        leaves=AUDITED_TWICE,
        before=CHANGED,
        alone=(200, 200),
    ),
    Case(
        "a real change of the settings at once",
        MATCHING,
        method="PATCH",
        body={"classifier": "din276"},
        leaves=AUDITED_TWICE,
        before=CHANGED,
        alone=(200, 200),
    ),
    *(
        Case(
            f"{name}: settings put back",
            f"{LIST}{path}/match-settings/reset",
            method="POST",
            expect=expect,
            leaves={},
            by=by,
        )
        for name, path, expect, by in (
            ("an unknown project", UNKNOWN, 404, "python"),
            ("another's project", "{foreign}", 403, "rust"),
        )
    ),
]
