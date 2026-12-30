"""The rule engine: rules, rulesets, runs and their results, and the parameter aliases."""

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

from kit import UNKNOWN, Case, World

TABLES = [
    "oe_eac_block_connection",
    "oe_eac_block",
    "oe_eac_block_graph",
    "oe_eac_run_result_item",
    "oe_eac_run",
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
