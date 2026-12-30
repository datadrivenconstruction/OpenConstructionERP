"""Projects: the list, one project, and what hangs on it."""

import json
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from kit import Case, World

TABLES: list[str] = []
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


def count(expected: int) -> Callable[[Any], bool]:
    return lambda body: len(body) == expected


#: Projects that other case files add for the people of the shared one.
APART = ("apart", "framework_case", "guarantees_case")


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
    Case("no breakdown", LIST + "{mine}/wbs/", check=count(0)),
    Case(
        "milestones by day, whatever the format",
        MILESTONES,
        check=lambda body: [row["name"][-1] for row in body] == list("17052643"),
    ),
    Case("no milestones", LIST + "{own}/milestones/", who="lead", check=count(0)),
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
