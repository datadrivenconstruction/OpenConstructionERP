"""Stage gates: decisions of a gate and change requests."""

from datetime import UTC, datetime

from generated.project_governance import CASES as GENERATED
from generated.project_governance import ROWS
from kit import UNKNOWN, Case, World, put

CONTAINER, REVISION = "oe_cde_container", "oe_cde_revision"
TABLES = [REVISION, CONTAINER, *reversed(list(ROWS))]
HELD = "7c5e0000-0000-4000-800e-000000000100"
BOUND = "7c5e0000-0000-4000-800e-000000000102"


async def seed(world: World) -> None:
    await put(world, ROWS)
    # A gate in every project the access cases ask about.
    for at, place in enumerate(("shared", "own", "foreign", "company", "archived")):
        gate = f"7c5e0000-0000-4000-800e-0000000000{at:02d}"
        row = ROWS["oe_governance_gate"][0] | {"id": gate, "project_id": f"{{{place}}}", "code": f"Z{at}"}
        await put(world, {"oe_governance_gate": [row]})
        world.objects[f"gate_id_{place}"] = gate
        document = f"7c5e0000-0000-4000-800e-0000000000{at + 10:02d}"
        row = ROWS["oe_governance_document"][0] | {
            "id": document,
            "project_id": f"{{{place}}}",
            "doc_type": f"Z{at}",
            "container_id": HELD if place == "archived" else None,
            "bound_revision_id": BOUND if place == "archived" else None,
        }
        await put(world, {"oe_governance_document": [row]})
        world.objects[f"document_id_{place}"] = document
    await revisions(world)


async def revisions(world: World) -> None:
    """Three revisions of the document in the archived project, and two changes asked for it."""
    await world.add(
        CONTAINER,
        id=HELD,
        project_id=world.projects["archived"],
        container_code="GOV-1",
        title="Held document",
        cde_state="wip",
        metadata="{}",
    )
    for at in (3, 1, 2):
        await world.add(
            REVISION,
            id=BOUND if at == 2 else f"7c5e0000-0000-4000-800e-00000000011{at}",
            container_id=HELD,
            revision_code=f"P0{at}",
            revision_number=at,
            content_hash=None if at == 1 else "ab" * 32,
            file_name=f"plan {at} ü.pdf",
            is_preliminary=True,
            status="draft",
            metadata="{}",
            created_at=datetime(2026, 5, 6, 7, 8, at, 0 if at == 1 else 1200 * at, tzinfo=UTC),
        )
    for at in range(2):
        row = ROWS["oe_governance_change_request"][0] | {
            "id": f"7c5e0000-0000-4000-800e-00000000012{at}",
            "project_id": "{archived}",
            "document_id": "7c5e0000-0000-4000-800e-000000000014",
            "status": "rejected",
        }
        await put(world, {"oe_governance_change_request": [row]})


ROOT = "/api/v1/project-governance/projects/{}/documents/{}/history"


def history(project: str) -> str:
    return ROOT.format(f"{{{project}}}", f"{{document_id_{project}}}")


CASES = [
    *GENERATED,
    Case("history without revisions", history("shared"), check=lambda body: body["revisions"] == []),
    Case("history", history("archived"), who="lead", check=lambda body: len(body["revisions"]) == 3),
    Case("history of an unknown document", ROOT.format("{shared}", UNKNOWN), expect=404, by="python"),
    Case(
        "history of another project's document", ROOT.format("{shared}", "{document_id_own}"), expect=404, by="python"
    ),
    Case("history of a foreign project", history("foreign"), who="stranger", expect=404),
    Case("history, no sign-in", history("shared"), who=None, expect=401),
    Case("history, a role that is none", history("shared"), who="nobody", expect=403),
]

EMPTY = [Case("no change requests", "/api/v1/project-governance/projects/{shared}/change-requests")]
