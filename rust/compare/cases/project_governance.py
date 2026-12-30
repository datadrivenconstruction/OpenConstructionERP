"""Stage gates: decisions of a gate and change requests."""

import catalogues
from generated.project_governance import CASES as GENERATED
from generated.project_governance import ROWS
from kit import Case, World, put

TABLES = [*reversed(list(ROWS)), *catalogues.TABLES]
CATALOGUES = "/api/v1/project-governance/catalogues"
CHANGES = CATALOGUES + "/{}/diff"
OWN = "ca7a0004-0000-4000-8000-00000000000{}"
BASE = {CATALOGUES + "/{catalogue_id}/diff": CHANGES.format(OWN.format(1)) + "?from=1&to=2"}


async def seed(world: World) -> None:
    await catalogues.seed(world, "phase_model", OWN)
    await catalogues.add(world, OWN.format(6), "ann", "abort_basis", "lists", versions=(catalogues.OLD, catalogues.NEW))
    await put(world, ROWS)
    # A gate in every project the access cases ask about.
    for at, place in enumerate(("shared", "own", "foreign", "company", "archived")):
        gate = f"7c5e0000-0000-4000-800e-0000000000{at:02d}"
        row = ROWS["oe_governance_gate"][0] | {"id": gate, "project_id": f"{{{place}}}", "code": f"Z{at}"}
        await put(world, {"oe_governance_gate": [row]})
        world.objects[f"gate_id_{place}"] = gate




def starts_with(wanted: str | None):
    """The one catalogue a new project begins with."""
    return lambda body: [item["id"] for item in body["items"] if item["default"]] == ([wanted] if wanted else [])


CASES = [
    *GENERATED,
    *catalogues.listed(CATALOGUES, 6),
    *(
        Case(f"catalogues for {country or 'no country'}", f"{CATALOGUES}?country={country}", check=starts_with(wanted))
        for country, wanted in (
            ("DE", "hoai_lph"),
            ("gb", "riba_2020"),
            ("US", "aia_b101"),
            ("AT", "neutral"),
            ("ZZ", "neutral"),
            ("%20", "neutral"),
            ("", "neutral"),
        )
    ),
    *(
        Case(f"catalogues of {kind}", f"{CATALOGUES}?kind={kind}&country=DE", check=starts_with(wanted))
        for kind, wanted in (("staffing_model", "de"), ("permit_type", None), ("abort_basis", None))
    ),
    Case("catalogues of a kind nobody knows", f"{CATALOGUES}?kind=nothing", expect=404, by="python"),
    Case("catalogues of a long country", f"{CATALOGUES}?country=DEU", expect=422, by="python"),
    *catalogues.changed(CHANGES, OWN, "phases", "gates", "areas", "folders", "document_types", "readiness_criteria"),
    Case(
        "changes of a kind that names no lists",
        CHANGES.format(OWN.format(6)) + "?from=1&to=2",
        check=lambda body: list(body["groups"]) == ["folders", "phases", "readiness_criteria", "roles", "tiers"],
    ),
]

EMPTY = [Case("no change requests", "/api/v1/project-governance/projects/{shared}/change-requests")]
