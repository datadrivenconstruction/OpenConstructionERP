"""Approval workflows: the generated rows and cases, and who sees which workflow."""

import shipped
from generated.enterprise_workflows import CASES as WRITTEN
from generated.enterprise_workflows import ROWS
from kit import Case, World, put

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
    Case("every workflow", LIST, who="admin", check=lambda body: body["total"] == 7),
    Case("only those for all", LIST, who="stranger", check=lambda body: body["total"] == 2),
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
