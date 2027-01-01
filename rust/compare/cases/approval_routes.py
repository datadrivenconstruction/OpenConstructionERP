"""Approval routes: the templates, the running approvals and the caller's own hand-offs."""

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

from kit import UNKNOWN, Case, Reader, World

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
MOMENTS = {API + "analytics": ("generated_at", "started_after")}
BASE = {
    "PATCH " + API + "routes/{route_id}": API + "routes/{ap_rfi}",
    "DELETE " + API + "routes/{route_id}": API + "routes/{ap_empty}",
    API + "routes/{route_id}": ROUTES,
    API + "instances/{instance_id}": INSTANCES,
    API + "instances/{instance_id}/timeline": INSTANCES,
    API + "instances/{instance_id}/escalation": INSTANCES,
}
#: Nobody asks the general cases as clerk, and nobody can hand off to themselves.
BODY = {"POST " + API + "delegations": {"delegate_user_id": "{clerk}", "reason": "Urlaub"}}
#: A hand-off belongs to the one who gave it, also for an administrator.
READERS = {"DELETE " + API + "delegations/{delegation_id}": Reader(("ann",), refused=404, admin=False)}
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


async def measured(world: World, ann: str) -> None:
    """Approvals that took a long time, on two routes of one name and on one of another project."""
    for number, (place, name) in enumerate((("shared", "Zahlung"), ("shared", "Zahlung"), ("mine", "Fremd"))):
        of, _ = await route(world, world.projects[place], name, 70 + number, 0, target_kind="contract")
        steps = []
        for ordinal, role, limit in ((1, "manager", 24), (2, None, None), (3, "estimator", 100)):
            steps.append(
                await world.add(
                    "oe_approval_routes_step",
                    route_id=of,
                    ordinal=ordinal,
                    approver_role=role,
                    approver_user_id=None if role else ann,
                    mode="any",
                    sla_hours=limit,
                )
            )
        for run in range(9):
            status = ("approved", "rejected", "cancelled", "pending", "approved")[run % 5]
            start, done = -3000 * run - 7 * number, 3 if status == "approved" else run % 3
            row = await instance(
                world,
                of,
                start,
                target_kind="contract",
                status=status,
                current_step_ordinal=min(done + 1, 3),
                completed_at=None if status == "pending" else at(start + 9001 + 1111 * run, 5),
            )
            for order, step in enumerate(steps[:done]):
                # The first step has an earlier decision as well, and one still open.
                decisions = ((0, "ann"), (90, "ben"), (None, "lead")) if order == 0 else ((0, "ann"),)
                for place_in_step, (early, by) in enumerate(decisions):
                    await world.add(
                        "oe_approval_routes_step_state",
                        instance_id=row,
                        step_id=step,
                        approver_user_id=world.people[by],
                        decision="approved" if early is not None else "pending",
                        decided_at=None if early is None else at(start + (order + 1) * (1207 + 311 * run) - early),
                        created_at=at(start + order, place_in_step),
                    )


async def seed(world: World) -> None:
    project, ann, ben = world.projects["shared"], world.people["ann"], world.people["ben"]
    mine, steps = await route(world, project, "Rechnungsprüfung", 1, 2, created_by=ann)
    rfi, _ = await route(world, project, "RFI", 3, 1, target_kind="rfi", is_active=False)
    world.objects["ap_rfi"] = rfi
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
        world.objects[f"ap_hand{minute}"] = await world.add(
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
    await measured(world, ann)
    idle = await instance(world, mine, 60, current_step_ordinal=2)
    lost = await instance(world, foreign, 61, current_step_ordinal=9)
    world.objects.update(ap_idle=idle, ap_lost=lost)
    world.objects.update(ap_route=mine, ap_tenant=tenant, ap_empty=empty, ap_running=running, ap_done=done, ap_far=far)
    world.objects["ap_target"] = target


LOGGED = {"INSERT oe_activity_log": 1}
ALTERED = {"UPDATE oe_approval_routes_route": 1, **LOGGED}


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


def patch(name: str, record: str, body: dict, expect: int = 200, **how) -> Case:
    return case(f"patch, {name}", "routes/{" + record + "}", expect, method="PATCH", body=body, **how)


def removal(name: str, record: str, expect: int = 204, **how) -> Case:
    return case(f"removal of {name}", "routes/{" + record + "}", expect, method="DELETE", **how)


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
    case("routes of a project without any", "routes?project_id={own}", who="lead"),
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
    case("instances of a project without routes", "instances?project_id={own}", who="lead"),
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
    *of_record("instances/{instance_id}/escalation", "{ap_idle}", "{instance_id}"),
    case("escalation, finished", "instances/{ap_done}/escalation", check=lambda body: body["has_sla"] is False),
    case("escalation, no such step", "instances/{ap_lost}/escalation", who="admin"),
    case("escalation, a time limit", "instances/{ap_running}/escalation", by="python"),
    case("analytics", "analytics?project_id={shared}"),
    case(
        "analytics, two years",
        "analytics?project_id={shared}&days=730",
        check=lambda body: body["sample_size"] == 21 and body["kpis"]["breached_steps_total"] > 9,
    ),
    case(
        "analytics of one kind",
        "analytics?project_id={shared}&days=730&target_kind=contract",
        check=lambda body: len(body["by_step"]) == 6 and [row["role"] for row in body["by_role"]][-1] is None,
    ),
    case("analytics of a kind without approvals", "analytics?project_id={shared}&days=730&target_kind=rfi"),
    case("analytics of the own project", "analytics?project_id={mine}&days=729"),
    case("analytics of a project without routes", "analytics?project_id={own}&days=730", who="lead"),
    case("analytics, someone else", "analytics?project_id={shared}", 404, who="stranger"),
    case(
        "analytics of a period",
        "analytics?project_id={shared}&started_after=2026-05-01T00:00:00Z&started_before=2026-06-01T00:00:00Z",
        by="python",
    ),
    case("analytics, too many days", "analytics?project_id={shared}&days=731", 422, by="python"),
    case("analytics, no days", "analytics?project_id={shared}&days=0", 422, by="python"),
    case("analytics of a kind that is none", "analytics?project_id={shared}&target_kind=nothing", 422, by="python"),
    case("delegations of mine", "delegations"),
    case("delegations of mine, all", "delegations?include_inactive=true"),
    case("delegations covering", "delegations?role=covering"),
    case("delegations of another word", "delegations?role=else"),
    case("delegations of someone without any", "delegations", who="stranger"),
    case("delegations, no token", "delegations", 401, who=None),
    patch("a new name", "ap_rfi", {"name": " Fachprüfung "}, leaves=ALTERED),
    patch("paused and renamed", "ap_route", {"name": "Neu", "is_active": False}, leaves=ALTERED),
    patch("the same values", "ap_rfi", {"name": "RFI", "is_active": False}, leaves={}),
    patch("nothing sent", "ap_rfi", {}, leaves={}),
    patch("nulls", "ap_rfi", {"name": None, "is_active": None, "steps": None}, leaves={}),
    patch("an empty name", "ap_rfi", {"name": " "}, 422, by="python", leaves={}),
    patch("a preset", "ap_tenant", {"name": "x"}, 409, by="python", leaves={}),
    patch("without the right", "ap_rfi", {"name": "x"}, 403, who="viewer", leaves={}),
    patch("a route of a foreign project", "ap_rfi", {"name": "x"}, 404, who="stranger", leaves={}),
    case("patch, unknown", f"routes/{UNKNOWN}", 404, method="PATCH", body={}, by="python", leaves={}),
    removal("a route without steps", "ap_empty", leaves={"DELETE oe_approval_routes_route": 1, **LOGGED}),
    removal(
        "a route with its steps",
        "ap_rfi",
        leaves={"DELETE oe_approval_routes_route": 1, "DELETE oe_approval_routes_step": 1, **LOGGED},
    ),
    removal("a route with approvals", "ap_route", 409, by="python", leaves={}),
    removal("a preset", "ap_tenant", 409, by="python", leaves={}),
    removal("without the right", "ap_empty", 403, who="viewer", leaves={}),
    removal("from outside the project", "ap_empty", 404, who="stranger", leaves={}),
    case("removal, unknown", f"routes/{UNKNOWN}", 404, method="DELETE", by="python", leaves={}),
]

HANDS = API + "delegations"
D_TABLE, ACTIVITY = "oe_approval_routes_delegation", "oe_activity_log"
GIVEN = {f"INSERT {D_TABLE}": 1, f"INSERT {ACTIVITY}": 1}
TAKEN = {f"UPDATE {D_TABLE}": 1, f"INSERT {ACTIVITY}": 1}
TO_BEN = {"delegate_user_id": "{ben}", "reason": " Urlaub "}
TIMED = TO_BEN | {
    "project_id": "{shared}",
    "starts_at": "2026-07-01T00:00:00.000Z",
    "ends_at": "2026-07-14T18:30:00+00:00",
}


def write(method: str, name: str, path: str, body: object = None, expect: int = 200, **how) -> Case:
    how = {"who": "ann", "leaves": {}} | how
    return Case(name, path, method=method, body=body, expect=expect, **how)


def refused(method: str, name: str, path: str, body: object, expect: int, **how) -> Case:
    return write(method, name, path, body, expect, **({"by": "python"} | how))


CASES += [
    write("POST", "hand off", HANDS, TO_BEN, 201, leaves=GIVEN),
    write("POST", "hand off for a project and a time", HANDS, TIMED, 201, leaves=GIVEN),
    write(
        "POST",
        "hand off twice",
        HANDS,
        TO_BEN,
        201,
        again=201,
        leaves={f"INSERT {D_TABLE}": 2, f"INSERT {ACTIVITY}": 2},
    ),
    write(
        "POST",
        "hand off at once",
        HANDS,
        TO_BEN,
        201,
        together=3,
        leaves={f"INSERT {D_TABLE}": 3, f"INSERT {ACTIVITY}": 3},
    ),
    write(
        "POST",
        "a time in another zone",
        HANDS,
        TO_BEN | {"starts_at": "2026-07-01T00:00:00+02:00"},
        201,
        by="python",
        leaves=GIVEN,
    ),
    refused("POST", "hand off to oneself", HANDS, {"delegate_user_id": "{ann}"}, 422),
    refused("POST", "hand off to nobody", HANDS, {"delegate_user_id": UNKNOWN}, 422),
    refused(
        "POST",
        "a time that ends first",
        HANDS,
        TO_BEN | {"starts_at": "2026-07-02T00:00:00Z", "ends_at": "2026-07-01T00:00:00Z"},
        422,
    ),
    refused("POST", "hand off a foreign project", HANDS, TO_BEN | {"project_id": "{foreign}"}, 404, who="stranger"),
    refused("POST", "hand off as viewer", HANDS, TO_BEN, 403, who="viewer"),
    write("DELETE", "revoke", HANDS + "/{ap_hand1}", expect=204, again=204, leaves=TAKEN),
    write("DELETE", "revoke a revoked one", HANDS + "/{ap_hand2}", expect=204),
    write("DELETE", "revoke at once", HANDS + "/{ap_hand1}", expect=204, together=3, leaves=TAKEN, python_repeats=True),
    refused("DELETE", "revoke another's", HANDS + "/{ap_hand3}", None, 404),
    refused("DELETE", "revoke as the delegate", HANDS + "/{ap_hand1}", None, 404, who="ben"),
    refused("DELETE", "revoke nothing", HANDS + "/" + UNKNOWN, None, 404),
    refused("DELETE", "revoke as viewer", HANDS + "/{ap_hand1}", None, 403, who="viewer"),
]
