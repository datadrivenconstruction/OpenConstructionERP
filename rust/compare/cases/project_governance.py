"""Stage gates: decisions of a gate and change requests."""

from generated.project_governance import CASES as GENERATED
from generated.project_governance import ROWS
from kit import Case, World, put

TABLES = list(reversed(list(ROWS)))


async def seed(world: World) -> None:
    await put(world, ROWS)
    # A gate in every project the access cases ask about.
    for at, place in enumerate(("shared", "own", "foreign", "company", "archived")):
        gate = f"7c5e0000-0000-4000-800e-0000000000{at:02d}"
        row = ROWS["oe_governance_gate"][0] | {"id": gate, "project_id": f"{{{place}}}", "code": f"Z{at}"}
        await put(world, {"oe_governance_gate": [row]})
        world.objects[f"gate_id_{place}"] = gate


CASES = [*GENERATED]

EMPTY = [Case("no change requests", "/api/v1/project-governance/projects/{shared}/change-requests")]
