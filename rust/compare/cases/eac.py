"""The rule engine: rules, rulesets, runs and their results, the parameter aliases, and the writes
on rules, rulesets and block graphs."""

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

from kit import UNKNOWN, Case, Reader, World

TABLES = [
    "oe_eac_run_result_item",
    "oe_eac_run",
    "oe_eac_rule_version",
    "oe_eac_block_connection",
    "oe_eac_block",
    "oe_eac_block_graph",
    "oe_eac_rule",
    "oe_eac_ruleset",
    "oe_eac_alias_synonyms",
    "oe_eac_parameter_aliases",
]
API = "/api/v1/eac/"
BY_RECORD = (
    "rules/{rule_id}",
    "rulesets/{ruleset_id}",
    "runs/{run_id}",
    "runs/{run_id}/results",
    "runs/{run_id}/status",
    "aliases/{alias_id}",
    "aliases/{alias_id}/usages",
    "graphs/{graph_id}",
)
BASE = {API + path: API + "rules" for path in BY_RECORD}
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)


def at(minutes: int, microsecond: int = 0) -> datetime:
    return START + timedelta(minutes=minutes, microseconds=microsecond)


async def aliases(world: World, ann: str) -> tuple[str, str, str]:
    made = []
    for name, tenant, built_in, scope in (
        ("_Länge", None, True, "org"),
        ("Area", ann, False, "project"),
        ("Unused", ann, False, "org"),
    ):
        made.append(
            await world.add(
                "oe_eac_parameter_aliases",
                scope=scope,
                scope_id=world.projects["shared"] if scope == "project" else None,
                name=name,
                value_type_hint="number",
                default_unit="m" if built_in else None,
                version=1,
                is_built_in=built_in,
                tenant_id=tenant,
                created_at=at(1),
                updated_at=at(2, 500),
            )
        )
    for priority, pattern, factor in ((20, "Length", "1"), (10, "length_mm", "0.001")):
        await world.add(
            "oe_eac_alias_synonyms",
            alias_id=made[0],
            pattern=pattern,
            kind="exact",
            case_sensitive=False,
            priority=priority,
            source_filter="any",
            unit_multiplier=D(factor),
        )
    return made[0], made[1], made[2]


async def held_alias(world: World) -> None:
    """An alias of the manager's own that a rule of theirs names, so nobody's lists change."""
    manager = world.people["manager"]
    alias = await world.add(
        "oe_eac_parameter_aliases",
        scope="org",
        name="Held",
        value_type_hint="any",
        version=1,
        is_built_in=False,
        tenant_id=manager,
    )
    world.objects["eac_held"] = alias
    world.objects["eac_free"] = await world.add(
        "oe_eac_parameter_aliases",
        scope="org",
        name="Free",
        value_type_hint="any",
        version=1,
        is_built_in=False,
        tenant_id=manager,
    )
    await world.add(
        "oe_eac_rule",
        tenant_id=manager,
        definition_json=json.dumps({"alias": {"kind": "alias", "alias_id": alias}}),
        name="Holds",
        output_mode="boolean",
        tags="[]",
        version=1,
        is_active=True,
    )


async def seed(world: World) -> None:
    await graphs(world)
    ann, ben, project = world.people["ann"], world.people["ben"], world.projects["shared"]
    length, area, unused = await aliases(world, ann)
    rulesets = []
    for minute, tenant, values in (
        (1, ann, {"kind": "validation", "project_id": project, "tags": json.dumps(["Brand", "ü"])}),
        (2, ann, {"kind": "boq", "is_template": True, "description": "Vorlage"}),
        (3, ben, {"kind": "boq", "is_public_in_marketplace": True}),
    ):
        rulesets.append(
            await world.add(
                "oe_eac_ruleset",
                name=f"Satz {minute}",
                tenant_id=tenant,
                created_at=at(minute),
                updated_at=at(minute),
                **{"is_template": False, "is_public_in_marketplace": False, "tags": "[]", **values},
            )
        )
    rules = []
    named = {"selector": {"all": [{"kind": "alias", "alias_id": length}, {"kind": "exact", "alias_id": area}]}}
    for minute, tenant, body, values in (
        (1, ann, named, {"ruleset_id": rulesets[0], "project_id": project, "tags": json.dumps(["F90"])}),
        (2, ann, {}, {"name": "Wandfläche", "description": "Türen 100%", "is_active": False}),
        (3, ann, {"alias": {"kind": "alias", "alias_id": length}}, {"output_mode": "issue", "formula": "a*b"}),
        (4, ben, named, {}),
    ):
        rules.append(
            await world.add(
                "oe_eac_rule",
                tenant_id=tenant,
                definition_json=json.dumps(body),
                created_at=at(minute, 1000),
                updated_at=at(minute),
                **{
                    "name": f"Regel {minute}",
                    "output_mode": "boolean",
                    "tags": "[]",
                    "version": minute,
                    "is_active": True,
                    **values,
                },
            )
        )
    runs = []
    summary = {
        "persisted_result_items": 2,
        "rules": [{"rule_name": "F90", "error": "Formel – Zeile 4"}, {"error": "x"}, {"rule_name": "ok"}],
    }
    for minute, tenant, status, done, values in (
        (1, ann, "running", 3, {"summary_json": json.dumps(summary), "model_version_id": UNKNOWN}),
        (2, ann, "success", 5, {"finished_at": at(30, 5), "triggered_by": "scheduled"}),
        (3, ann, "pending", 0, {}),
        (4, ben, "failed", 0, {}),
    ):
        runs.append(
            await world.add(
                "oe_eac_run",
                ruleset_id=rulesets[0],
                tenant_id=tenant,
                status=status,
                started_at=at(minute),
                elements_evaluated=done,
                elements_matched=done // 2,
                error_count=minute - 1,
                **{"triggered_by": "manual", **values},
            )
        )
    for element, passed, error in (("E-1", True, None), ("E-2", False, "fehlt"), ("E-3", None, None)):
        await world.add(
            "oe_eac_run_result_item",
            run_id=runs[0],
            rule_id=rules[0],
            element_id=element,
            attribute_snapshot=json.dumps({"Höhe": "2,70", "n": 4}) if passed else None,
            result_value=json.dumps({"ok": passed}) if passed is not None else None,
            error=error,
            tenant_id=ann,
            **{"pass": passed},
        )
    await own(world, rules[0])
    world.objects.update(
        eac_rule=rules[0],
        eac_bare_rule=rules[1],
        eac_ruleset=rulesets[0],
        eac_running=runs[0],
        eac_done=runs[1],
        eac_waiting=runs[2],
        eac_length=length,
        eac_area=area,
        eac_unused=unused,
    )
    await held_alias(world)


async def graphs(world: World) -> None:
    """A canvas with two blocks and a wire, a bare one and somebody else's."""
    ann, ben = world.people["ann"], world.people["ben"]
    finding = {"rule_id": "eac_graph.wired", "severity": "warning", "message": "Über", "details": {"n": 1}}
    for key, tenant, values in (
        ("eac_graph", ann, {"description": "Wände", "tags": json.dumps(["F90"]), "validation_score": 0.75,
                            "validation_findings": json.dumps([finding]), "validation_status": "warnings"}),
        ("eac_bare_graph", ann, {}),
        ("eac_their_graph", ben, {}),
    ):  # fmt: skip
        world.objects[key] = await world.add(
            "oe_eac_block_graph",
            tenant_id=tenant,
            name=key,
            created_at=at(1),
            updated_at=at(2, 500),
            **{"output_mode": "boolean", "tags": "[]", "revision": 3, "validation_findings": "[]", **values},
        )
    slot = {"id": "out", "label": "Ausgang", "direction": "output", "dataType": "predicate"}
    for ordinal, client, slots, params in (
        (2, "b", [{"id": "in", "direction": "input", "dataType": "any", "multi": True}], {}),
        (1, "a", [slot], {"value": "F90", "depth": 2.5}),
    ):
        await world.add(
            "oe_eac_block",
            graph_id=world.objects["eac_graph"],
            client_id=client,
            ordinal=ordinal,
            kind="triplet",
            color="logic",
            title=f"Block {client}",
            position_x=12.5,
            position_y=-3.0,
            slots=json.dumps(slots),
            params=json.dumps(params),
        )
    await world.add(
        "oe_eac_block_connection",
        graph_id=world.objects["eac_graph"],
        client_id="w1",
        ordinal=0,
        source_block_client_id="a",
        source_slot_id="out",
        target_block_client_id="b",
        target_slot_id="in",
        data_type="predicate",
    )


async def own(world: World, anns_rule: str) -> None:
    """A version of ann's rule, and what a manager, who removes, owns: a ruleset with a rule and a
    run, a graph with a block and a wire, and a graph of ann's."""
    manager = world.people["manager"]
    await world.add(
        "oe_eac_rule_version",
        rule_id=anns_rule,
        version_number=1,
        definition_json="{}",
        tenant_id=world.people["ann"],
    )
    ruleset = await world.add(
        "oe_eac_ruleset",
        name="Zum Löschen",
        kind="mixed",
        is_template=False,
        is_public_in_marketplace=False,
        tags="[]",
        tenant_id=manager,
        created_at=at(9),
        updated_at=at(9),
    )
    rule = await world.add(
        "oe_eac_rule",
        ruleset_id=ruleset,
        name="Eigene",
        output_mode="boolean",
        definition_json="{}",
        tags="[]",
        version=1,
        is_active=True,
        tenant_id=manager,
        created_at=at(9),
        updated_at=at(9),
    )
    await world.add("oe_eac_rule_version", rule_id=rule, version_number=1, definition_json="{}", tenant_id=manager)
    await world.add(
        "oe_eac_run",
        ruleset_id=ruleset,
        tenant_id=manager,
        status="pending",
        triggered_by="manual",
        elements_evaluated=0,
        elements_matched=0,
        error_count=0,
    )
    graphs = []
    for tenant in (manager, world.people["ann"]):
        graphs.append(
            await world.add(
                "oe_eac_block_graph",
                name="Netz",
                output_mode="boolean",
                revision=1,
                validation_status="pending",
                validation_findings="[]",
                tags="[]",
                tenant_id=tenant,
            )
        )
    await world.add(
        "oe_eac_block",
        graph_id=graphs[0],
        client_id="a",
        ordinal=0,
        kind="input",
        color="grey",
        title="",
        position_x=0.0,
        position_y=0.0,
        slots="[]",
        params="{}",
    )
    await world.add(
        "oe_eac_block_connection",
        graph_id=graphs[0],
        client_id="w",
        ordinal=0,
        source_block_client_id="a",
        source_slot_id="o",
        target_block_client_id="a",
        target_slot_id="i",
        data_type="any",
    )
    world.objects.update(eac_own_ruleset=ruleset, eac_own_rule=rule, eac_own_graph=graphs[0], eac_anns_graph=graphs[1])


def case(name: str, path: str, expect: int = 200, **how) -> Case:
    return Case(name, API + path, expect=expect, **how)


def of_list(path: str, *queries: str) -> list[Case]:
    return [
        case(path, path),
        case(f"{path}, someone without any", path, who="stranger"),
        *[case(f"{path} {query}", f"{path}?{query}") for query in queries],
        case(f"{path}, limit zero", f"{path}?limit=0", 422, by="python"),
    ]


def of_record(path: str, record: str, unknown: str) -> list[Case]:
    good = path.replace(unknown, record)
    return [
        case(good, good),
        case(f"{good}, someone else", good, 404, who="stranger", by="python"),
        case(f"{path}, unknown", path.replace(unknown, UNKNOWN), 404, by="python"),
        case(f"{path}, no token", good, 401, who=None),
        case(f"{path}, no id", path.replace(unknown, "nothing"), 0, by="python"),
    ]


EMPTY = [case("no rules", "rules", who="stranger"), case("no runs", "runs", who="stranger")]
CASES = [
    *of_record("graphs/{graph_id}", "{eac_graph}", "{graph_id}"),
    case("a bare graph", "graphs/{eac_bare_graph}"),
    case("a graph of somebody else", "graphs/{eac_their_graph}", 404, by="python"),
    *of_list(
        "rules",
        "ruleset_id={eac_ruleset}",
        "project_id={shared}",
        "output_mode=issue",
        "is_active=false",
        "is_active=true",
        "tag=F90",
        "tag=none",
        "search=T%C3%BCren",
        "search=regel",
        "search=",
        "limit=1&offset=1",
    ),
    case("rules, unknown mode", "rules?output_mode=x", 422, by="python"),
    case("rules of a project of others", "rules?project_id={foreign}", 404, who="stranger"),
    *of_list("rulesets", "project_id={shared}", "kind=boq", "is_template=true", "is_public_in_marketplace=false"),
    case("rulesets, unknown kind", "rulesets?kind=x", 422, by="python"),
    *of_list("runs", "ruleset_id={eac_ruleset}", "status=success", "triggered_by=manual", "status=", "offset=1"),
    *of_list("aliases", "scope=org", "scope=project&scope_id={shared}", "limit=1&offset=1"),
    case("aliases, a search", "aliases?q=len", by="python"),
    *of_record("rules/{rule_id}", "{eac_rule}", "{rule_id}"),
    case("rule without a body", "rules/{eac_bare_rule}"),
    *of_record("rulesets/{ruleset_id}", "{eac_ruleset}", "{ruleset_id}"),
    *of_record("runs/{run_id}", "{eac_running}", "{run_id}"),
    case("run, finished", "runs/{eac_done}"),
    *of_record("runs/{run_id}/status", "{eac_running}", "{run_id}"),
    case("status, finished", "runs/{eac_done}/status"),
    case("status, waiting", "runs/{eac_waiting}/status"),
    *of_record("runs/{run_id}/results", "{eac_running}", "{run_id}"),
    case("results, failures", "runs/{eac_running}/results?only_failures=true"),
    case("results, with error", "runs/{eac_running}/results?has_error=true"),
    case("results, without error", "runs/{eac_running}/results?has_error=false&only_failures=false"),
    case("results of a rule", "runs/{eac_running}/results?rule_id={eac_rule}&limit=2&offset=1"),
    case("results, none", "runs/{eac_done}/results"),
    *of_record("aliases/{alias_id}", "{eac_area}", "{alias_id}"),
    case("shipped alias", "aliases/{eac_length}"),
    case("shipped alias, anyone", "aliases/{eac_length}", who="stranger"),
    *of_record("aliases/{alias_id}/usages", "{eac_area}", "{alias_id}"),
    case("usages of a shipped alias", "aliases/{eac_length}/usages"),
    case("usages, none", "aliases/{eac_unused}/usages"),
]

# ── Writes ─────────────────────────────────────────────────────────────────

RULE = "rules/{rule_id}"
SET = "rulesets/{ruleset_id}"
NEW_RULE = {"name": "Neu", "output_mode": "boolean"}
ONE_RULE = "rules/{eac_rule}"
ONE_SET = "rulesets/{eac_ruleset}"
OWN_RULE = "rules/{eac_own_rule}"
OWN_SET = "rulesets/{eac_own_ruleset}"
OWN_GRAPH = "graphs/{eac_own_graph}"

# The removals are asked by a manager, so their records are the manager's.
ROUTES = {
    f"POST {API}rules": ("rules", NEW_RULE),
    f"PUT {API}{RULE}": (ONE_RULE, {"name": "Neu"}),
    f"DELETE {API}{RULE}": (OWN_RULE, None),
    f"POST {API}rulesets": ("rulesets", {"name": "Neu"}),
    f"PUT {API}{SET}": (ONE_SET, {"name": "Neu"}),
    f"DELETE {API}{SET}": (OWN_SET, None),
    f"DELETE {API}graphs/{{graph_id}}": (OWN_GRAPH, None),
    f"PUT {API}aliases/{{alias_id}}": ("aliases/{eac_unused}", {"name": "Anders"}),
    f"DELETE {API}aliases/{{alias_id}}": ("aliases/{eac_free}", None),
}
#: Every record is its owner's alone. An administrator too is told that there is none.
READERS = {
    key: Reader(
        ("manager" if key.startswith("DELETE") else "ann",),
        refused=404,
        admin=False,
        by="python" if "aliases" in key else "rust",
    )
    for key, (path, _) in ROUTES.items()
    if "{" in path
}
BASE |= {key: API + path for key, (path, _) in ROUTES.items()}
BODY = {key: body for key, (_, body) in ROUTES.items() if body is not None}


def rows(verb: str, table: str, count: int = 1) -> dict[str, int]:
    return {f"{verb} oe_eac_{table}": count}


def write(method: str, name: str, path: str, body: object, expect: int, leaves: dict | None = None, **how) -> Case:
    return Case(name, API + path, method=method, body=body, expect=expect, leaves=leaves or {}, **how)


def drop(name: str, path: str, expect: int = 204, leaves: dict | None = None, **how) -> Case:
    how.setdefault("who", "manager")
    return write("DELETE", name, path, None, expect, leaves, **how)


MADE = rows("INSERT", "rule") | rows("INSERT", "rule_version")
RENAMED = rows("UPDATE", "rule")
RESHAPED = RENAMED | rows("INSERT", "rule_version")
MADE_SET = rows("INSERT", "ruleset")
CHANGED_SET = rows("UPDATE", "ruleset")
# The rules go with their ruleset, and the versions and runs with them.
SET_GONE = rows("DELETE", "ruleset") | rows("DELETE", "rule") | rows("DELETE", "rule_version") | rows("DELETE", "run")
GRAPH_GONE = (
    rows("DELETE", "block_graph")
    | rows("DELETE", "block")
    | rows("DELETE", "block_connection")
    | {"INSERT oe_activity_log": 1}
)
FULL_RULE = NEW_RULE | {
    "ruleset_id": "{eac_ruleset}",
    "description": "Türen",
    "output_mode": "issue",
    "definition_json": {"selector": {"all": []}, "n": 1.5, "u": "ü"},
    "formula": "a*b",
    "result_unit": "m2",
    "tags": ["F90", "ü"],
    "project_id": "{shared}",
}
FULL_SET = {
    "name": "Voll",
    "description": "d",
    "kind": "boq",
    "classifier_id": UNKNOWN,
    "parent_ruleset_id": "{eac_ruleset}",
    "project_id": "{shared}",
    "is_template": True,
    "is_public_in_marketplace": True,
    "tags": ["ü"],
}

CASES += [
    write("POST", "rule made with every field", "rules", FULL_RULE, 201, MADE, check=lambda body: body["version"] == 1),
    write("POST", "rule made bare", "rules", NEW_RULE, 201, MADE, check=lambda body: body["definition_json"] == {}),
    write(
        "POST",
        "rule made twice",
        "rules",
        NEW_RULE,
        201,
        rows("INSERT", "rule", 2) | rows("INSERT", "rule_version", 2),
        again=201,
    ),
    write("POST", "rule of an unknown mode", "rules", NEW_RULE | {"output_mode": "x"}, 422, by="python"),
    write("POST", "rule with a field nobody knows", "rules", NEW_RULE | {"version": 3}, 422, by="python"),
    write("POST", "rule without a name", "rules", {"output_mode": "boolean"}, 422, by="python"),
    write("POST", "rule by a viewer", "rules", NEW_RULE, 403, who="viewer"),
    write("POST", "rule in a project of others", "rules", NEW_RULE | {"project_id": "{foreign}"}, 404, who="stranger"),
    write("PUT", "rule renamed", ONE_RULE, {"name": "Neu", "tags": []}, 200, RENAMED),
    write(
        "PUT",
        "rule reshaped",
        ONE_RULE,
        {"definition_json": {"n": 2}, "formula": None, "change_reason": "why"},
        200,
        RESHAPED,
        check=lambda body: body["version"] == 2,
    ),
    write("PUT", "rule, nothing sent", ONE_RULE, {}, 200, RENAMED),
    write(
        "PUT", "rule, the same values", ONE_RULE, {"name": "Regel 1", "formula": None, "is_active": True}, 200, RENAMED
    ),
    write("PUT", "rule renamed twice", ONE_RULE, {"name": "Neu"}, 200, RENAMED, again=200),
    write("PUT", "rule renamed at once", ONE_RULE, {"name": "Neu"}, 200, RENAMED, together=3),
    write("PUT", "rule of someone else", ONE_RULE, {"name": "Neu"}, 404, who="stranger"),
    write("PUT", "rule unknown", f"rules/{UNKNOWN}", {"name": "Neu"}, 404),
    write("PUT", "rule changed by a viewer", ONE_RULE, {"name": "Neu"}, 403, who="viewer"),
    drop("rule switched off", OWN_RULE, leaves=RENAMED),
    drop("rule switched off twice", OWN_RULE, leaves=RENAMED, again=204),
    drop("rule switched off at once", OWN_RULE, leaves=RENAMED, together=3),
    drop("rule of someone else, not removed", ONE_RULE, 404),
    drop("rule unknown, not removed", f"rules/{UNKNOWN}", 404),
    drop("rule removed by an editor", ONE_RULE, 403, who="ann"),
    write("POST", "ruleset made with every field", "rulesets", FULL_SET, 201, MADE_SET),
    write("POST", "ruleset made bare", "rulesets", {"name": "Neu"}, 201, MADE_SET),
    write("POST", "ruleset of an unknown kind", "rulesets", {"name": "x", "kind": "x"}, 422, by="python"),
    write("POST", "ruleset by a viewer", "rulesets", {"name": "x"}, 403, who="viewer"),
    write("PUT", "ruleset changed", ONE_SET, {"kind": "mixed", "is_template": True, "tags": []}, 200, CHANGED_SET),
    write("PUT", "ruleset, nothing sent", ONE_SET, {}, 200),
    write("PUT", "ruleset, the same values", ONE_SET, {"name": "Satz 1", "kind": "validation"}, 200),
    write("PUT", "ruleset changed at once", ONE_SET, {"name": "Neu"}, 200, CHANGED_SET, together=3),
    write("PUT", "ruleset of someone else", ONE_SET, {"name": "Neu"}, 404, who="stranger"),
    write("PUT", "ruleset given a project", ONE_SET, {"project_id": "{shared}"}, 422, by="python"),
    drop("ruleset removed", OWN_SET, leaves=SET_GONE),
    drop("ruleset removed twice", OWN_SET, leaves=SET_GONE, again=404),
    drop("ruleset removed at once", OWN_SET, 0, SET_GONE, together=4, statuses=(204, 404)),
    drop("ruleset of someone else, not removed", ONE_SET, 404),
    drop("ruleset removed by an editor", ONE_SET, 403, who="ann"),
    drop("graph removed", OWN_GRAPH, leaves=GRAPH_GONE),
    drop("graph removed twice", OWN_GRAPH, leaves=GRAPH_GONE, again=404),
    drop("graph removed at once", OWN_GRAPH, 0, GRAPH_GONE, together=4, statuses=(204, 404), python_repeats=True),
    drop("graph of someone else, not removed", "graphs/{eac_anns_graph}", 404),
    drop("graph removed by an editor", "graphs/{eac_anns_graph}", 403, who="ann"),
]


# The caller's own parameter aliases.
ALIASES, SYNONYMS = "oe_eac_parameter_aliases", "oe_eac_alias_synonyms"
NEW_ALIAS = {"scope": "org", "name": "Neu"}
FULL_ALIAS = {
    "scope": "project",
    "scope_id": "{shared}",
    "name": "_Höhe",
    "description": "Höhe",
    "value_type_hint": "number",
    "default_unit": "m",
    "synonyms": [
        {
            "pattern": "H",
            "kind": "regex",
            "case_sensitive": True,
            "priority": 5,
            "pset_filter": "Pset",
            "source_filter": "type",
            "unit_multiplier": "0.001",
        },
        {"pattern": "Höhe"},
    ],
}


def alias_made(name: str, body: object, synonyms: int = 0, expect: int = 201, **how) -> Case:
    rows = {f"INSERT {ALIASES}": 1} | ({f"INSERT {SYNONYMS}": synonyms} if synonyms else {})
    how = {"who": "ann", "leaves": rows if expect == 201 else {}} | ({} if expect == 201 else {"by": "python"}) | how
    return Case(name, API + "aliases", method="POST", body=body, expect=expect, **how)


def alias_edit(name: str, body: object, alias: str = "{eac_unused}", expect: int = 200, **how) -> Case:
    rows = {f"UPDATE {ALIASES}": 1} if expect == 200 else {}
    how = {"who": "ann", "leaves": rows} | ({} if expect == 200 else {"by": "python"}) | how
    return Case(name, API + "aliases/" + alias, method="PUT", body=body, expect=expect, **how)


def alias_drop(name: str, alias: str, expect: int = 204, **how) -> Case:
    rows = {f"DELETE {ALIASES}": 1} if expect == 204 else {}
    how = {"who": "ann", "leaves": rows} | ({} if expect == 204 else {"by": "python"}) | how
    return Case(name, API + "aliases/" + alias, method="DELETE", expect=expect, **how)


CASES += [
    alias_made("new alias", FULL_ALIAS, 2),
    alias_made("new alias, only a name", NEW_ALIAS),
    alias_made("new alias, a name taken", NEW_ALIAS | {"name": "Unused"}, expect=409),
    alias_made("new alias, a name of somebody else", NEW_ALIAS | {"name": "Unused"}, who="ben"),
    alias_made("new alias twice", NEW_ALIAS, again=409),
    alias_made("new alias of no scope", NEW_ALIAS | {"scope": "team"}, expect=422),
    alias_made("new alias of no hint", NEW_ALIAS | {"value_type_hint": "x"}, expect=422),
    alias_made("new alias, an unknown field", NEW_ALIAS | {"colour": "a"}, expect=422),
    alias_made(
        "new alias, a synonym of no kind", NEW_ALIAS | {"synonyms": [{"pattern": "a", "kind": "x"}]}, expect=422
    ),
    alias_made(
        "new alias, too low a priority", NEW_ALIAS | {"synonyms": [{"pattern": "a", "priority": -1}]}, expect=422
    ),
    alias_made("new alias as viewer", NEW_ALIAS, expect=403, who="viewer"),
    alias_edit("edit an alias", {"name": "Anders", "description": "d", "value_type_hint": "date", "default_unit": "d"}),
    alias_edit("edit an alias with nothing", {}),
    alias_edit("clear an alias", {"description": None, "default_unit": None, "synonyms": None}),
    alias_edit("edit an alias twice", {"name": "Zwei"}, again=200, leaves={f"UPDATE {ALIASES}": 2}),
    alias_edit(
        "replace the synonyms",
        {"synonyms": [{"pattern": "A", "priority": 2}, {"pattern": "B", "priority": 1, "unit_multiplier": 2}]},
        leaves={f"UPDATE {ALIASES}": 1, f"INSERT {SYNONYMS}": 2},
    ),
    alias_edit("edit to no name", {"name": ""}, expect=422),
    alias_edit("edit a shipped alias", {"name": "x"}, "{eac_length}", 404),
    alias_edit("edit the alias of somebody else", {"name": "x"}, expect=404, who="ben"),
    alias_edit("edit an unknown alias", {"name": "x"}, "{none}", 404),
    alias_drop("remove an alias", "{eac_free}", who="manager"),
    alias_drop("remove an alias twice", "{eac_free}", who="manager", again=404),
    alias_drop("remove an alias in use", "{eac_held}", 500, who="manager"),
    alias_drop("remove a shipped alias", "{eac_length}", 404, who="manager"),
    alias_drop("remove the alias of somebody else", "{eac_unused}", 404, who="manager"),
    alias_drop("remove an alias as editor", "{eac_unused}", 403),
    alias_drop("remove an alias as viewer", "{eac_unused}", 403, who="viewer"),
]
