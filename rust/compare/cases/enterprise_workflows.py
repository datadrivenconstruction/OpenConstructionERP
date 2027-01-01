"""Approval workflows: the generated rows and cases, and who sees which workflow."""

from typing import Any

import shipped
from generated.enterprise_workflows import CASES as WRITTEN
from generated.enterprise_workflows import ROWS
from kit import (
    Case,
    Reader,
    World,
    as_sent,
    put,
)

TABLES = ["oe_workflows_request", "oe_workflows_approval"]
LIST = "/api/v1/enterprise-workflows/"
REQUESTS = LIST + "requests/"


async def seed(world: World) -> None:
    for table in ROWS:
        for i, row in enumerate(ROWS[table]):
            row["created_at"] = {"moment": f"2026-01-28T00:{i:02}:00+00:00"}
    await put(world, ROWS)
    for i, project in enumerate([None, "foreign"]):
        workflow = await world.add(
            "oe_workflows_approval",
            project_id=world.projects[project] if project else None,
            entity_type="invoice",
            name=f"Freigabe {i}",
            steps='[{"order": 1, "role": "manager"}]',
            is_active=bool(i),
        )
        await world.add(
            "oe_workflows_request",
            workflow_id=workflow,
            entity_type="invoice",
            entity_id=f"R-{i}",
            current_step=1,
            requested_by=world.people["ben"],
            status="pending",
            metadata='{"note": "ü"}',
        )
        for name, status, who in (
            ("open", "pending", "ben"),
            ("closed", "approved", "ben"),
            ("anns", "pending", "ann"),
        ):
            world.objects[f"{name}_{i}"] = await world.add(
                "oe_workflows_request",
                workflow_id=workflow,
                entity_type="boq",
                entity_id=f"{name}-{i}",
                current_step=1,
                requested_by=world.people[who],
                status=status,
                metadata='{"audit_log": [{"actor": "x", "action": "approve"}]}',
            )
        world.objects[["for_all", "far_flow"][i]] = workflow


def names(body: dict) -> set[str]:
    return {item["name"] for item in body["items"]}


#: Nothing here can be asked before there are rows to name.
EMPTY: list[Case] = []

CASES = [
    # Python says 404 for a workflow that is not there, which the generator does not know.
    *[case for case in WRITTEN if case.name != "list_approval_requests: workflow_id of nothing"],
    Case(
        "workflows I may see", LIST, check=lambda body: "Freigabe 0" in names(body) and "Freigabe 1" not in names(body)
    ),
    Case("every workflow", LIST, who="admin", check=lambda body: body["total"] == 14),
    Case("only those for all", LIST, who="stranger", check=lambda body: body["total"] == 3),
    Case("of one project", LIST + "?project_id={shared}", check=lambda body: "Freigabe 0" not in names(body)),
    Case("of one kind, inactive", LIST + "?entity_type=invoice&is_active=false", check=lambda body: body["total"] == 1),
    Case("a page of workflows", LIST + "?limit=2&offset=1", check=lambda body: len(body["items"]) == 2),
    Case("of a foreign project", LIST + "?project_id={foreign}", expect=404),
    Case("too large a page", LIST + "?limit=101", expect=422, by="python"),
    Case("a workflow for all", LIST + "{for_all}", who="stranger", check=lambda body: body["project_id"] is None),
    Case("requests I may see", REQUESTS + "?entity_type=invoice", check=lambda body: body["total"] == 1),
    Case("requests of a foreign workflow", REQUESTS + "?workflow_id={far_flow}", expect=404),
    Case("requests of an unknown workflow", REQUESTS + "?workflow_id={nothing}", expect=404, by="python"),
]
CASES += shipped.cases("/api/v1/enterprise-workflows/entity-types/")


FLOW, ASKED = "oe_workflows_approval", "oe_workflows_request"
NOTHING = "aaaaaaaa-0000-4000-8000-000000000999"
STEPS = [{"order": 1, "role": "manager", "action_type": "approve", "note": "Prüfen"}, {"role": " QS ", "n": 1.5}]
NEW = {"entity_type": "boq", "name": " Freigabe neu ", "steps": STEPS, "metadata": {"b": 1, "a": None}}
BODY = {
    "POST " + LIST: {"project_id": "{shared}", "entity_type": "boq", "name": "new"},
    LIST + "{workflow_id}": {"name": "renamed"},
    "POST " + REQUESTS: {"workflow_id": "{flow}", "entity_type": "boq", "entity_id": "{bill}"},
}
BASE = {
    "PATCH " + LIST + "{workflow_id}": LIST + "{flow}",
    "DELETE " + LIST + "{workflow_id}": LIST + "{flow}",
    # A step that names nobody and no role.
    "POST " + REQUESTS + "{request_id}/approve/": REQUESTS + "{stepped}/approve/",
    "POST " + REQUESTS + "{request_id}/reject/": REQUESTS + "{stepped}/reject/",
}
# Only who asked and an administrator withdraw a request.
READERS = {"POST " + REQUESTS + "{request_id}/cancel/": Reader(("ben", "superuser"), refused=403)}


async def seed_writes(world: World) -> None:
    for name, project in (("flow", "shared"), ("open_flow", None), ("foreign_flow", "foreign")):
        world.objects[name] = await world.add(
            "oe_workflows_approval",
            project_id=world.projects[project] if project else None,
            entity_type="boq",
            name=name,
            steps="[]",
            is_active=True,
            metadata='{"keep": 1, "b": 2}',
        )
    for name, project in (("bill", "shared"), ("far_bill", "foreign")):
        world.objects[name] = await world.add(
            "oe_boq_boq",
            project_id=world.projects[project],
            name=name,
            description="",
            status="draft",
            is_locked=False,
            metadata="{}",
        )
    await world.add(
        "oe_workflows_request",
        workflow_id=world.objects["flow"],
        entity_type="boq",
        entity_id=world.objects["bill"],
        current_step=1,
        requested_by=world.people["ben"],
        status="pending",
    )


rows_first = seed


async def seed(world: World) -> None:  # noqa: F811
    await rows_first(world)
    await seed_writes(world)


def make(name: str, body: dict, expect: int = 201, who: str = "manager", **how: Any) -> Case:
    how.setdefault("leaves", {f"INSERT {FLOW}": 1} if expect == 201 else {})
    return Case(name, LIST, method="POST", body=body, expect=expect, who=who, **how)


def change(name: str, flow: str, body: dict, expect: int = 200, who: str = "manager", **how: Any) -> Case:
    how.setdefault("leaves", {f"UPDATE {FLOW}": 1} if expect == 200 else {})
    return Case(name, LIST + flow, method="PATCH", body=body, expect=expect, who=who, **how)


def drop(name: str, flow: str, expect: int = 204, who: str = "manager", **how: Any) -> Case:
    how.setdefault("leaves", {f"DELETE {FLOW}": 1} if expect == 204 else {})
    return Case(name, LIST + flow, method="DELETE", expect=expect, who=who, **how)


def submit(name: str, flow: str, record: str, expect: int = 201, **how: Any) -> Case:
    body = {"workflow_id": flow, "entity_type": how.pop("kind", "boq"), "entity_id": record}
    body |= {"metadata": {"note": "bitte"}}
    how.setdefault("leaves", {f"INSERT {ASKED}": 1} if expect == 201 else {})
    return Case(name, REQUESTS, method="POST", body=body, expect=expect, **how)


CASES += [
    make("a new route", {**NEW, "project_id": "{shared}", "description": "x", "is_active": False}),
    make("a route for all, defaults", {"entity_type": "rfi", "name": "n"}),
    make("a route in a foreign project", {**NEW, "project_id": "{foreign}"}, 404),
    make("a route of an outsider", {**NEW, "project_id": "{shared}"}, 404, who="stranger"),
    make("an unknown role", {**NEW, "steps": [{"role": "<script>"}]}, 400, by="python"),
    make("an unknown action", {**NEW, "steps": [{"action_type": "run"}]}, 400, by="python"),
    make("too many steps", {**NEW, "steps": [{}] * 33}, 400, by="python"),
    make("no name", {"entity_type": "boq"}, 422, by="python"),
    make("a route twice", NEW, again=201, leaves={f"INSERT {FLOW}": 2}),
    change(
        "every field",
        "{flow}",
        {"name": "n2", "entity_type": "rfi", "description": None, "steps": STEPS, "is_active": False},
    ),
    change("metadata is merged", "{flow}", {"metadata": {"b": 3, "c": [1]}}),
    change("nothing sent", "{flow}", {}, leaves={}),
    change("the same name", "{flow}", {"name": "flow"}),
    change("a move", "{flow}", {"project_id": "{shared}"}, 0, by="python", leaves=None),
    change("a null name", "{flow}", {"name": None}, 0, by="python", leaves=None),
    change("a foreign route", "{foreign_flow}", {"name": "x"}, 404),
    change("an outsider changes", "{flow}", {"name": "x"}, 404, who="stranger"),
    change("an unknown route", NOTHING, {"name": "x"}, 404),
    change("changed twice", "{flow}", {"name": "x"}, leaves={f"UPDATE {FLOW}": 2}, again=200),
    drop("delete with its requests", "{flow}", leaves={f"DELETE {FLOW}": 1, f"DELETE {ASKED}": 1}),
    drop("delete a route for all", "{open_flow}"),
    drop("delete a foreign route", "{foreign_flow}", 404),
    drop("an outsider deletes", "{flow}", 404, who="stranger"),
    drop("delete an unknown route", NOTHING, 404),
    drop("deleted twice", "{open_flow}", again=404),
    drop("deleted at once", "{open_flow}", 0, together=4, statuses=(204, 404), leaves={f"DELETE {FLOW}": 1}),
    submit("submit a bill", "{flow}", "{bill}"),
    submit("submit into a route for all", "{open_flow}", "{bill}"),
    submit("a record of a foreign project", "{open_flow}", "{far_bill}", 404),
    submit("a record of another project", "{flow}", "{far_bill}", 404),
    submit("an unknown record", "{flow}", NOTHING, 404),
    submit("a foreign route to submit into", "{foreign_flow}", "{far_bill}", 404),
    submit("an outsider submits", "{flow}", "{bill}", 404, who="stranger"),
    submit("an unknown route to submit into", NOTHING, "{bill}", 404),
    submit("another record type", "{flow}", "{bill}", 400, kind="rfi", by="python"),
    submit("a record id that is none", "{flow}", "first", 404, by="python"),
    submit("submitted twice", "{flow}", "{bill}", again=201, leaves={f"INSERT {ASKED}": 2}),
]


def _cancel(name: str, request: str, expect: int = 200, **how) -> Case:  # noqa: ANN003
    return Case(name, LIST + f"requests/{{{request}}}/cancel/", method="POST", expect=expect, **how)


_GONE = {"UPDATE oe_workflows_request": 1}

CASES += [
    _cancel("withdraw one's own request", "open_0", who="ben", leaves=_GONE),
    _cancel("an admin withdraws", "anns_0", who="admin", leaves=_GONE),
    _cancel("withdraw what is decided", "closed_0", 400, who="ben", leaves={}),
    _cancel("withdraw somebody else's", "anns_0", 403, who="ben", by="python", leaves={}),
    _cancel("withdraw, a foreign project", "open_1", 404, who="stranger", leaves={}),
    _cancel("withdraw, viewer", "open_0", 403, who="viewer", leaves={}),
]


# A create answers its objects as they were written, not in the order jsonb keeps.
CASES += [
    as_sent(CASES, "a new route", "metadata", "steps"),
    as_sent(CASES, "submit a bill", "metadata"),
]


def _decide(name: str, action: str, flow: str, expect: int = 200, body: dict | None = None, **how) -> Case:  # noqa: ANN003
    how.setdefault("leaves", {f"UPDATE {ASKED}": 1} if expect == 200 else {})
    asked = flow if flow == NOTHING else f"{{{flow}}}"
    return Case(
        name, LIST + f"requests/{asked}/{action}/", method="POST", body=body or {}, expect=expect, **how
    )


_OPEN = {"decision_notes": "  geprüft  "}

CASES += [
    _decide("approve the only step", "approve", "open_0", body=_OPEN, who="manager"),
    _decide("approve without notes", "approve", "open_0", who="manager"),
    _decide("approve the first of two steps", "approve", "stepped"),
    _decide("approve by the named reviewer", "approve", "named", who="manager"),
    _decide("approve a step of another reviewer", "approve", "named", 403, who="admin"),
    _decide("approve below the role", "approve", "ranked", 403),
    _decide("approve with the role", "approve", "ranked", who="admin"),
    _decide("approve what is decided", "approve", "closed_0", 400),
    _decide("approve past the last step allowed", "approve", "beyond", 400),
    _decide("approve, a foreign project", "approve", "open_1", 404, who="stranger"),
    _decide("approve, viewer", "approve", "open_0", 403, who="viewer"),
    _decide("approve an unknown request", "approve", NOTHING, 404),
    _decide("approve twice", "approve", "open_0", again=400, who="manager"),
    _decide("reject with notes", "reject", "open_0", body=_OPEN, who="manager"),
    _decide("reject a step of another reviewer", "reject", "named", 403, who="admin"),
    _decide("reject what is decided", "reject", "closed_0", 400),
    _decide("reject, a foreign project", "reject", "open_1", 404, who="stranger"),
    _decide("notes that are no text", "reject", "open_0", 422, body={"decision_notes": 1}, by="python"),
]


async def seed_decisions(world: World) -> None:
    steps = {
        "stepped": ('[{"name": "a"}, {"name": "b"}]', 1),
        "named": ('[{{"assignee_id": "{}"}}]'.format(world.people["manager"]), 1),
        "ranked": ('[{"role": "admin"}]', 1),
        "beyond": ('[{"name": "a"}]', 33),
    }
    for name, (sent, step) in steps.items():
        flow = await world.add(
            "oe_workflows_approval",
            project_id=world.projects["shared"],
            entity_type="boq",
            name=name,
            steps=sent,
            is_active=True,
            metadata="{}",
        )
        world.objects[name] = await world.add(
            "oe_workflows_request",
            workflow_id=flow,
            entity_type="boq",
            entity_id=world.objects["bill"],
            current_step=step,
            requested_by=world.people["ben"],
            status="pending",
        )


_seed_before_decisions = seed


async def seed(world: World) -> None:  # noqa: F811
    await _seed_before_decisions(world)
    await seed_decisions(world)
