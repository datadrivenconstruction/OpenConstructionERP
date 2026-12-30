"""Approval routes: the templates, the running approvals and the caller's own hand-offs."""

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

from kit import UNKNOWN, Case, World

TABLES = [
    "oe_approval_routes_step_state",
    "oe_approval_routes_instance",
    "oe_approval_routes_delegation",
    "oe_approval_routes_step",
    "oe_approval_routes_route",
]
API = "/api/v1/approval-routes/"
ROUTES = API + "routes?project_id={shared}"
INSTANCES = API + "instances?project_id={shared}"
BASE = {
    API + "routes/{route_id}": ROUTES,
    API + "instances/{instance_id}": INSTANCES,
    API + "instances/{instance_id}/timeline": INSTANCES,
}
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)


def at(minutes: int, microsecond: int = 0) -> datetime:
    return START + timedelta(minutes=minutes, microseconds=microsecond)


async def route(
    world: World, project: str | None, name: str, minute: int, steps: int, **values
) -> tuple[str, list[str]]:
    row = {"target_kind": "invoice", "is_active": True}
    made = await world.add(
        "oe_approval_routes_route",
        project_id=project,
        name=name,
        created_at=at(minute),
        updated_at=at(minute, 500),
        **{**row, **values},
    )
    ids = []
    for ordinal in range(steps, 0, -1):
        ids.append(
            await world.add(
                "oe_approval_routes_step",
                route_id=made,
                ordinal=ordinal,
                approver_role="manager" if ordinal == 1 else None,
                approver_user_id=None if ordinal == 1 else world.people["ann"],
                mode="all" if ordinal == 1 else "majority",
                required_approver_count=None if ordinal == 1 else 2,
                sla_hours=48 if ordinal == 1 else None,
            )
        )
    return made, ids


async def instance(world: World, of: str, minute: int, **values) -> str:
    row = {
        "target_kind": "invoice",
        "target_id": str(uuid.uuid4()),
        "current_step_ordinal": 1,
        "status": "pending",
        "started_at": at(minute),
    }
    return await world.add("oe_approval_routes_instance", route_id=of, **{**row, **values})


async def seed(world: World) -> None:
    project, ann, ben = world.projects["shared"], world.people["ann"], world.people["ben"]
    mine, steps = await route(world, project, "Rechnungsprüfung", 1, 2, created_by=ann)
    await route(world, project, "RFI", 3, 1, target_kind="rfi", is_active=False)
    tenant, _ = await route(world, None, "Vorlage", 2, 2, system_key="preset-invoice")
    empty, _ = await route(world, project, "Ohne Stufen", 4, 0)
    foreign, _ = await route(world, world.projects["foreign"], "Fremd", 5, 1)
    target = str(uuid.uuid4())
    running = await instance(
        world, mine, 10, target_id=target, amount=D("12.50"), amount_currency="EUR", started_by=ann
    )
    done = await instance(
        world, mine, 8, status="approved", completed_at=at(30, 1), current_step_ordinal=2, current_assignee_user_id=ben
    )
    await instance(world, tenant, 9)
    await instance(world, foreign, 11)
    far = await instance(world, foreign, 7)
    for minute, step, decision, comment in ((20, steps[1], "approved", "Geprüft, ok"), (21, steps[0], "pending", None)):
        await world.add(
            "oe_approval_routes_step_state",
            instance_id=done,
            step_id=step,
            approver_user_id=ann if comment else None,
            decision=decision,
            comment=comment,
            decided_at=at(minute, 250000) if comment else None,
            created_at=at(minute),
        )
    for minute, giver, taker, active in ((1, ann, ben, True), (2, ann, ben, False), (3, ben, ann, True)):
        await world.add(
            "oe_approval_routes_delegation",
            delegator_user_id=giver,
            delegate_user_id=taker,
            project_id=project if minute == 1 else None,
            starts_at=at(0) if minute == 1 else None,
            ends_at=at(900) if minute == 1 else None,
            is_active=active,
            reason="Urlaub" if minute == 1 else None,
            created_by=giver,
            created_at=at(minute),
        )
    world.objects.update(ap_route=mine, ap_tenant=tenant, ap_empty=empty, ap_running=running, ap_done=done, ap_far=far)
    world.objects["ap_target"] = target


def case(name: str, path: str, expect: int = 200, **how) -> Case:
    return Case(name, API + path, expect=expect, **how)


def of_record(path: str, record: str, unknown: str) -> list[Case]:
    good = path.replace(unknown, record)
    return [
        case(good, good),
        case(f"{good}, administrator", good, who="admin"),
        case(f"{good}, someone else", good, 404, who="stranger"),
        case(f"{path}, unknown", path.replace(unknown, UNKNOWN), 404, by="python"),
        case(f"{path}, no token", good, 401, who=None),
        case(f"{path}, no id", path.replace(unknown, "nothing"), 0, by="python"),
    ]


def routes(query: str, expect: int = 200, **how) -> Case:
    return case(f"routes {query}", "routes?project_id={shared}" + query, expect, **how)


def instances(query: str, expect: int = 200, **how) -> Case:
    return case(f"instances {query}", "instances?project_id={shared}" + query, expect, **how)


EMPTY = [
    case("meta", "meta"),
    case("routes, none", "routes?project_id={mine}"),
    case("instances, none", "instances?project_id={mine}"),
    case("delegations, none", "delegations"),
]
CASES = [
    case("meta", "meta"),
    case("meta, no token", "meta", 401, who=None),
    routes(""),
    routes("&target_kind=invoice"),
    routes("&include_inactive=false"),
    routes("&include_inactive=true&target_kind=rfi"),
    routes("&target_kind=nothing", 422, by="python"),
    case("routes of a project without any", "routes?project_id={mine}"),
    instances(""),
    instances("&status=approved"),
    instances("&target_kind=invoice&target_id={ap_target}"),
    instances("&route_id={ap_route}"),
    instances("&route_id={ap_tenant}"),
    instances("&limit=1"),
    instances("&limit=2&offset=1"),
    instances("&offset=90"),
    instances("&limit=0", 422, by="python"),
    instances("&limit=501", 422, by="python"),
    instances("&offset=-1", 422, by="python"),
    instances("&status=nothing", 422, by="python"),
    case("instances of a project without routes", "instances?project_id={mine}"),
    *of_record("routes/{route_id}", "{ap_route}", "{route_id}"),
    case("route of no project", "routes/{ap_tenant}"),
    case("route of no project, anyone", "routes/{ap_tenant}", who="stranger"),
    case("route without steps", "routes/{ap_empty}"),
    *of_record("instances/{instance_id}", "{ap_done}", "{instance_id}"),
    case("instance without states", "instances/{ap_running}"),
    case("timeline, finished", "instances/{ap_done}/timeline"),
    case("timeline, running", "instances/{ap_running}/timeline"),
    case("timeline, no project", "instances/{ap_far}/timeline", 404, who="stranger"),
    case("timeline, someone else", "instances/{ap_done}/timeline", 404, who="stranger"),
    case("timeline, unknown", f"instances/{UNKNOWN}/timeline", 404, by="python"),
    case("timeline, no id", "instances/nothing/timeline", 0, by="python"),
    case("delegations of mine", "delegations"),
    case("delegations of mine, all", "delegations?include_inactive=true"),
    case("delegations covering", "delegations?role=covering"),
    case("delegations of another word", "delegations?role=else"),
    case("delegations of someone without any", "delegations", who="stranger"),
    case("delegations, no token", "delegations", 401, who=None),
]
