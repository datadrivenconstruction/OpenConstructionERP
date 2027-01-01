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
    await moving(world)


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


# ── An approval on its way ────────────────────────────────────────────

LONG_AGO = datetime(2020, 2, 3, 4, 5, 6, tzinfo=UTC)
OUTBOX, STATE, RUN = "oe_integrations_delivery", "oe_approval_routes_step_state", "oe_approval_routes_instance"
TO_PAY = "0b9d0c52-6f0b-4b38-8b1e-0d8a3f0d{:04d}"


def heard(events: int = 1) -> dict[str, int]:
    return {f"INSERT {OUTBOX}": events, f"UPDATE {OUTBOX}": events}


async def chain(world: World, key: str, project: str, kind: str, steps: list[dict]) -> str:
    """A route, its steps under `<key>_1`, `<key>_2` and so on."""
    made = await world.add(
        "oe_approval_routes_route",
        project_id=world.projects[project],
        name=key,
        target_kind=kind,
        is_active=True,
        created_at=LONG_AGO,
        updated_at=LONG_AGO,
    )
    world.objects[key] = made
    for ordinal, step in enumerate(steps, 1):
        world.objects[f"{key}_{ordinal}"] = await world.add(
            "oe_approval_routes_step", route_id=made, ordinal=ordinal, **({"mode": "any"} | step)
        )
    return made


async def moving(world: World) -> None:
    """Routes and approvals to start, decide, hand over and cancel. They began long ago, so that no
    other list or statistic meets them."""
    people = world.people
    role = await chain(
        world,
        "ap_by_role",
        "shared",
        "invoice",
        [{"approver_role": "editor"}, {"approver_role": "estimator"}, {"approver_role": "manager"}],
    )
    named = await chain(
        world,
        "ap_by_name",
        "shared",
        "invoice",
        [{"approver_user_id": people["ben"], "mode": "all"}, {"approver_role": "editor"}],
    )
    both = await chain(
        world, "ap_by_two", "shared", "invoice", [{"approver_role": "editor", "mode": "all", "sla_hours": 5}]
    )
    most = await chain(
        world,
        "ap_by_most",
        "shared",
        "invoice",
        [{"approver_role": "editor", "mode": "majority", "required_approver_count": 1}],
    )
    faced = await chain(world, "ap_faced", "shared", "interface", [{"approver_role": "editor"}])
    bands = await chain(
        world,
        "ap_bands",
        "mine",
        "purchase_order",
        [
            {"approver_role": "editor", "amount_max": D("1000.00")},
            {"approver_role": "editor", "amount_min": D("1000.00")},
            {"approver_role": "editor", "amount_min": D("500.00"), "amount_max": D("5000.00")},
        ],
    )
    await chain(world, "ap_narrow", "mine", "invoice", [{"approver_role": "editor", "amount_max": D("10.00")}])
    for name, of, values in (
        ("ap_role_1", role, {}),
        ("ap_role_2", role, {"current_step_ordinal": 2, "started_by": people["ann"]}),
        ("ap_role_3", role, {"current_step_ordinal": 3}),
        ("ap_role_4", role, {"current_assignee_user_id": people["ben"]}),
        ("ap_role_5", role, {"current_assignee_user_id": people["ann"], "started_by": people["ben"]}),
        ("ap_named", named, {}),
        ("ap_two", both, {}),
        ("ap_most", most, {}),
        ("ap_face", faced, {"target_kind": "interface", "started_by": people["ann"]}),
        (
            "ap_order",
            bands,
            {"target_kind": "purchase_order", "amount": D("700.00"), "amount_currency": "EUR"},
        ),
    ):
        world.objects[name] = await instance(
            world, of, 0, **({"started_at": LONG_AGO, "created_at": LONG_AGO, "updated_at": LONG_AGO} | values)
        )
    for number, value, currency in ((1, "1234.567", "chf"), (2, "", "")):
        world.objects[f"ap_po_{number}"] = await world.add(
            "oe_procurement_po",
            id=TO_PAY.format(number),
            project_id=world.projects["mine"],
            po_number=f"AP-{number}",
            po_type="standard",
            status="draft",
            tax_amount="0",
            amount_total="0",
            amount_subtotal=value,
            currency_code=currency,
        )


RUNS = API + "instances"
NEW_TARGET = TO_PAY.format(90)
BEGUN = {f"INSERT {RUN}": 1, **LOGGED, **heard()}
STAYS = {f"INSERT {STATE}": 1, **LOGGED}
GOES = {**STAYS, f"UPDATE {RUN}": 1, **heard()}


def begin(route_key: str, kind: str = "invoice", target: str = NEW_TARGET, **values) -> dict:
    return {"route_id": "{" + route_key + "}", "target_kind": kind, "target_id": target, **values}


def decision(name: str, run: str, step: str, expect: int = 200, word: str = "approved", **how) -> Case:
    body = {"step_id": step, "decision": word} | how.pop("more", {})
    return write("POST", name, f"{RUNS}/{run}/decide", body, expect, **how)


def handed(name: str, run: str, to: str, expect: int = 200, **how) -> Case:
    return write("POST", name, f"{RUNS}/{run}/reassign", {"to_user_id": to} | how.pop("more", {}), expect, **how)


def skips(*ordinals: int):
    return lambda body: body["skipped_step_ordinals"] == list(ordinals)


PASSED_ON = {f"UPDATE {RUN}": 1, "INSERT oe_activity_log": 2, "INSERT oe_notifications_notification": 1, **heard(2)}
BODY = {
    f"POST {RUNS}": {
        "route_id": "{ap_by_role}",
        "target_kind": "invoice",
        "target_id": NEW_TARGET,
    },
    f"POST {RUNS}/{{instance_id}}/decide": {"step_id": "{ap_by_role_1}", "decision": "approved"},
    f"POST {RUNS}/{{instance_id}}/cancel": {},
    f"POST {RUNS}/{{instance_id}}/reassign": {"to_user_id": "{viewer}"},
}
CASES += [
    write("POST", "approval begins", RUNS, begin("ap_by_role"), 201, leaves=BEGUN),
    write(
        "POST",
        "approval of an amount begins",
        RUNS,
        begin("ap_by_role", amount="12.345", amount_currency=" eur "),
        201,
        leaves=BEGUN,
        check=lambda body: body["amount"] == "12.345" and body["amount_currency"] == "EUR",
    ),
    write("POST", "approval of a currency alone", RUNS, begin("ap_by_role", amount_currency="EUR"), 201, leaves=BEGUN),
    write("POST", "approval begins twice", RUNS, begin("ap_by_role"), 201, again=409, leaves=BEGUN),
    write(
        "POST",
        "approval begins at once",
        RUNS,
        begin("ap_by_role"),
        0,
        together=3,
        statuses=(201, 409),
        python_repeats=True,
        leaves=BEGUN,
    ),
    write(
        "POST",
        "approval of an order",
        RUNS,
        begin("ap_bands", "purchase_order", "{ap_po_1}", amount=1),
        201,
        leaves=BEGUN,
        check=lambda body: skips(1)(body) and body["amount"] == "1234.567" and body["amount_currency"] == "CHF",
    ),
    write(
        "POST",
        "approval of an order without a value",
        RUNS,
        begin("ap_bands", "purchase_order", "{ap_po_2}", amount=1),
        201,
        leaves=BEGUN,
        check=skips(2, 3),
    ),
    write(
        "POST",
        "approval of an order that is not on file",
        RUNS,
        begin("ap_bands", "purchase_order", amount=1000),
        201,
        leaves=BEGUN,
        check=skips(1),
    ),
    write(
        "POST",
        "approval of no amount on bands",
        RUNS,
        begin("ap_bands", "purchase_order"),
        201,
        leaves=BEGUN,
        check=skips(),
    ),
    refused("POST", "approval of an amount no step covers", RUNS, begin("ap_narrow", amount=10), 422),
    refused("POST", "approval of a negative amount", RUNS, begin("ap_by_role", amount=-1), 422),
    refused("POST", "approval of a long currency", RUNS, begin("ap_by_role", amount=1, amount_currency="EURO"), 422),
    refused("POST", "approval by a paused route", RUNS, begin("ap_rfi", "rfi"), 422, by="rust"),
    refused("POST", "approval by a route without steps", RUNS, begin("ap_empty"), 422, by="rust"),
    refused("POST", "approval by a route of another kind", RUNS, begin("ap_by_role", "rfi"), 422),
    refused("POST", "approval of a pending record", RUNS, begin("ap_by_role", target="{ap_target}"), 409, by="rust"),
    refused("POST", "approval by no route", RUNS, begin("ap_by_role") | {"route_id": UNKNOWN}, 404),
    refused("POST", "approval from outside", RUNS, begin("ap_by_role"), 404, by="rust", who="stranger"),
    refused("POST", "approval by a viewer", RUNS, begin("ap_by_role"), 403, by="rust", who="viewer"),
    decision(
        "first step approved",
        "{ap_role_1}",
        "{ap_by_role_1}",
        leaves=GOES,
        check=lambda body: body["status"] == "pending" and body["current_step_ordinal"] == 2,
    ),
    decision("step approved twice", "{ap_role_1}", "{ap_by_role_1}", again=409, leaves=GOES),
    decision(
        "step approved at once",
        "{ap_role_1}",
        "{ap_by_role_1}",
        0,
        together=3,
        statuses=(200, 409),
        leaves=GOES,
    ),
    decision(
        "step of a title approved with a comment",
        "{ap_role_2}",
        "{ap_by_role_2}",
        more={"comment": "  Geprüft "},
        leaves=GOES,
    ),
    decision(
        "last step approved",
        "{ap_role_3}",
        "{ap_by_role_3}",
        who="admin",
        leaves=GOES | heard(2),
        check=lambda body: body["status"] == "approved" and body["completed_at"] is not None,
    ),
    decision(
        "step rejected",
        "{ap_role_1}",
        "{ap_by_role_1}",
        word="rejected",
        more={"comment": ""},
        leaves=GOES,
        check=lambda body: body["status"] == "rejected" and len(body["step_states"]) == 1,
    ),
    decision(
        "one of two approves",
        "{ap_two}",
        "{ap_by_two_1}",
        leaves=STAYS,
        again=409,
        check=lambda body: body["status"] == "pending",
    ),
    decision("most of one approve", "{ap_most}", "{ap_by_most_1}", leaves=GOES | heard(2)),
    decision("named approver approves", "{ap_named}", "{ap_by_name_1}", who="ben", leaves=GOES),
    decision("stand-in of the named approver approves", "{ap_named}", "{ap_by_name_1}", leaves=GOES),
    decision("somebody else approves", "{ap_named}", "{ap_by_name_1}", 403, who="manager"),
    decision(
        "assigned approver approves",
        "{ap_role_5}",
        "{ap_by_role_1}",
        leaves=GOES,
        check=lambda body: body["current_assignee_user_id"] is None,
    ),
    decision("approval by another than the assigned one", "{ap_role_4}", "{ap_by_role_1}", 403),
    decision("step of a higher role", "{ap_role_3}", "{ap_by_role_3}", 403),
    decision("own interface approved", "{ap_face}", "{ap_faced_1}", 403),
    decision("own interface rejected", "{ap_face}", "{ap_faced_1}", word="rejected", leaves=GOES),
    decision("interface of somebody else approved", "{ap_face}", "{ap_faced_1}", who="ben", leaves=GOES | heard(2)),
    decision(
        "order passes the step its amount skips",
        "{ap_order}",
        "{ap_bands_1}",
        leaves=GOES,
        check=lambda body: body["current_step_ordinal"] == 3 and skips(2)(body),
    ),
    decision("step of another route", "{ap_role_1}", "{ap_by_name_1}", 422),
    decision("step that is none", "{ap_role_1}", UNKNOWN, 422),
    decision("step that is not the current one", "{ap_role_1}", "{ap_by_role_2}", 409, by="python"),
    decision("decision of a finished approval", "{ap_done}", "{ap_by_role_1}", 409, by="python"),
    decision("decision of no approval", UNKNOWN, "{ap_by_role_1}", 404, by="python"),
    decision("decision that is none", "{ap_role_1}", "{ap_by_role_1}", 422, word="pending", by="python"),
    decision("decision from outside", "{ap_role_1}", "{ap_by_role_1}", 404, who="stranger"),
    decision("decision of a viewer", "{ap_role_1}", "{ap_by_role_1}", 403, who="viewer"),
    write(
        "POST",
        "approval cancelled",
        RUNS + "/{ap_role_4}/cancel",
        {"reason": " Doppelt "},
        who="manager",
        leaves={f"UPDATE {RUN}": 1, **LOGGED, **heard()},
        check=lambda body: body["status"] == "cancelled" and body["current_assignee_user_id"] is not None,
    ),
    write(
        "POST",
        "approval on bands cancelled",
        RUNS + "/{ap_order}/cancel",
        {},
        who="admin",
        leaves={f"UPDATE {RUN}": 1, **LOGGED, **heard()},
        check=skips(2),
    ),
    refused("POST", "finished approval cancelled", RUNS + "/{ap_done}/cancel", {}, 409, who="manager"),
    refused("POST", "no approval cancelled", RUNS + f"/{UNKNOWN}/cancel", {}, 404, who="manager"),
    refused(
        "POST", "approval cancelled from outside", RUNS + "/{ap_role_1}/cancel", {}, 404, by="rust", who="stranger"
    ),
    refused("POST", "approval cancelled by an editor", RUNS + "/{ap_role_1}/cancel", {}, 403, by="rust"),
    handed("step handed over", "{ap_role_1}", "{viewer}", more={"reason": " Urlaub "}, leaves=PASSED_ON),
    handed("step of an assigned one handed on", "{ap_role_5}", "{manager}", leaves=PASSED_ON),
    handed(
        "step handed to the same one",
        "{ap_role_5}",
        "{ann}",
        leaves={key: count for key, count in PASSED_ON.items() if key != f"UPDATE {RUN}"},
    ),
    handed("step handed over by a manager", "{ap_role_4}", "{viewer}", who="manager", leaves=PASSED_ON),
    handed("step handed over by a stand-in", "{ap_named}", "{viewer}", leaves=PASSED_ON),
    handed("step of another handed over", "{ap_role_4}", "{viewer}", 403),
    handed("step of a higher role handed over", "{ap_role_3}", "{viewer}", 403),
    handed("step handed to the starter", "{ap_role_5}", "{ben}", 422),
    handed("step handed to an outsider", "{ap_role_1}", "{stranger}", 422),
    handed("step handed to an administrator", "{ap_role_1}", "{admin}", leaves=PASSED_ON),
    handed("step handed to nobody", "{ap_role_1}", UNKNOWN, 422),
    handed("step for two handed over", "{ap_two}", "{viewer}", 422, by="python"),
    handed("finished approval handed over", "{ap_done}", "{viewer}", 409, by="python"),
    handed("no approval handed over", UNKNOWN, "{viewer}", 404, by="python"),
    handed("step handed over from outside", "{ap_role_1}", "{viewer}", 404, who="stranger"),
    handed("step handed over by a viewer", "{ap_role_1}", "{viewer}", 403, who="viewer"),
]
