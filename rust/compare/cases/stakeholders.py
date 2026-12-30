"""Stakeholders: the assessment history and what a commitment can be linked to."""

import json
from datetime import UTC, datetime, timedelta

import catalogues
from kit import Case, World

TABLES = [
    "oe_stakeholders_assessment",
    "oe_stakeholders_stakeholder",
    "oe_requirements_item",
    "oe_requirements_set",
    *catalogues.TABLES,
]
FRAMEWORKS = "/api/v1/stakeholders/frameworks"
CHANGES = FRAMEWORKS + "/{}/diff"
OWN = "ca7a0005-0000-4000-8000-00000000000{}"
BASE = {
    FRAMEWORKS + "/{catalogue_id}/diff": CHANGES.format(OWN.format(1)) + "?from=1&to=2",
    FRAMEWORKS + "/shipped/{framework_id}": FRAMEWORKS + "/shipped/neutral",
}
ROOT = "/api/v1/stakeholders/projects/"
START = datetime(2026, 4, 2, 9, 0, 0, tzinfo=UTC)
ID = "57a00000-0000-4000-8000-{:012d}"
PARTY, QUIET, ELSEWHERE, UNKNOWN = (ID.format(i) for i in (1, 2, 3, 999))


def history(project: str, stakeholder: str) -> str:
    return f"{ROOT}{project}/stakeholders/{stakeholder}/assessments"


async def seed(world: World) -> None:
    await catalogues.seed(world, "stakeholder_framework", OWN)
    others = [(ID.format(10 + at), name) for at, name in enumerate(("mine", "company", "foreign", "archived"))]
    # The project cases read the party of each project by this name.
    for key, name in ((PARTY, "shared"), (ELSEWHERE, "own"), *others):
        world.objects[f"stakeholder_id_{name}"] = key
    parties = [(PARTY, "shared", "S-1"), (QUIET, "shared", "S-2"), (ELSEWHERE, "own", "S-1")]
    for key, project, code in [*parties, *((key, name, "S-1") for key, name in others)]:
        await world.add(
            "oe_stakeholders_stakeholder",
            id=key,
            project_id=world.projects[project],
            code=code,
            display_name=f"party {code}",
            category="authority",
            is_group=False,
            interests="",
            expectations="",
            concerns="",
            is_confidential=False,
            status="active",
        )
    # Each assessment of one party has its own time, two share the day.
    for at, micro, values in (
        (1, 0, {"classification": "keep_satisfied", "attitude": 0}),
        (2, 250000, {"engagement_current": "neutral", "engagement_desired": "supportive", "attitude": -2}),
        (3, 0, {"rationale": "Prüfung «Ü»\n", "assessed_by": world.people["ann"]}),
    ):
        await world.add(
            "oe_stakeholders_assessment",
            project_id=world.projects["shared"],
            stakeholder_id=PARTY,
            method_code="power_interest",
            method_version=at,
            scores=json.dumps({"power": 4, "interest": at, "note": {"b": None, "a": "x"}}),
            assessed_at=START + timedelta(days=at, microseconds=micro),
            **{"rationale": "", **values},
        )
    for number, name in ((2, "Windows"), (1, "Doors «Ü»")):
        await world.add(
            "oe_requirements_set",
            id=ID.format(100 + number),
            project_id=world.projects["shared"],
            name=name,
            description="",
            source_type="manual",
            source_filename="",
            status="draft",
            created_by="",
        )
    for at, (number, entity, attribute) in enumerate(
        ((2, "window", "u_value"), (1, "door", "fire_rating"), (1, "door", "acoustic"), (2, "sill", "depth")), start=1
    ):
        await world.add(
            "oe_requirements_item",
            id=ID.format(200 + at),
            requirement_set_id=ID.format(100 + number),
            entity=entity,
            attribute=attribute,
            constraint_type="equals",
            constraint_value="F90",
            unit="" if at % 2 else "mm",
            category="general",
            priority="must",
            source_ref="",
            status="open",
            notes="",
            created_by="",
        )


FIRST = history("{shared}", PARTY)
EMPTY = [
    Case("no requirements", ROOT + "{shared}/requirements", check=lambda b: b == {"items": []}),
]
CASES = [
    Case("newest first", FIRST, check=lambda b: [a["method_version"] for a in b["items"]] == [3, 2, 1]),
    Case("nothing assessed", history("{shared}", QUIET), check=lambda b: b["total"] == 0),
    Case("German", FIRST, headers={"Accept-Language": "de"}),
    Case("unknown stakeholder", history("{shared}", UNKNOWN), expect=404, by="python"),
    Case("stakeholder of another project", history("{shared}", ELSEWHERE), expect=404, by="python"),
    Case("stakeholder id that is none", history("{shared}", "nothing"), expect=0, by="python"),
    Case("history of a foreign project", FIRST, who="stranger", expect=404),
    Case(
        "requirements by set and entity",
        ROOT + "{shared}/requirements",
        check=lambda b: (
            [r["attribute"] for r in b["items"] if r["id"][:8] == ID[:8]]
            == ["acoustic", "fire_rating", "depth", "u_value"]
        ),
    ),
    Case("requirements of a foreign project", ROOT + "{foreign}/requirements", who="stranger", expect=404),
    Case("release items", ROOT + "{shared}/release-items", check=lambda b: b["available"] is False),
    Case("release items of a foreign project", ROOT + "{foreign}/release-items", who="stranger", expect=404),
]
SHIPPED = FRAMEWORKS + "/shipped/"
CASES += [
    *catalogues.listed(FRAMEWORKS, 4),
    *catalogues.changed(
        CHANGES,
        OWN,
        "stakeholder_categories",
        "analysis_methods",
        "engagement_levels",
        "participation_levels",
        "channels",
        "participation_formats",
        "roles",
        "body_types",
        "decision_types",
        "mandate_template",
    ),
    catalogues.another_kind(CHANGES, OWN),
    *(
        Case(f"framework {name}", SHIPPED + name, check=lambda b, name=name: b["id"] == name)
        for name in ("neutral", "elf_module_framework", "de_public_participation", "uk_planning_consultation")
    ),
    Case("framework in its version", SHIPPED + "neutral?version=1"),
    Case("framework in a version that is not there", SHIPPED + "neutral?version=7", expect=404),
    Case("framework in a version that is none", SHIPPED + "neutral?version=x", expect=422, by="python"),
    Case("unknown framework", SHIPPED + "nothing", expect=404),
    Case("unknown framework, German", SHIPPED + "nothing", expect=404, headers={"Accept-Language": "de"}),
    Case("framework without the permission", SHIPPED + "neutral", who="nobody", expect=403),
]
