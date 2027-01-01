"""Design management: the distribution matrix, deliverables, permit packages and country hints of a project."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import catalogues
from kit import UNKNOWN, Case, World

RULE = "oe_design_dist_rule"
SETUP = "oe_design_setup"
DELIVERABLE, DRAWING, ITEM = "oe_design_deliverable", "oe_design_drawing", "oe_design_permit_item"
NODE = "oe_projects_wbs"
TABLES = [RULE, SETUP, DELIVERABLE, DRAWING, ITEM, NODE, "oe_activity_log"]
ROOT = "/api/v1/design-management/projects/"
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
LIST = ROOT + "{shared}/distribution-rules"
HINTS = ROOT + "{mine}/catalogue/hints"


TOP, MIDDLE, LEAF, SHUT, UNDER, ELSEWHERE = (f"d5c10000-0000-4000-8022-{at:012d}" for at in range(1, 7))


async def breakdown(world: World) -> None:
    for ident, project, parent, meta in (
        (TOP, "mine", None, {"kind": "package", "discipline": "ARC"}),
        (MIDDLE, "mine", TOP, {}),
        (LEAF, "mine", MIDDLE, {"closed": True}),
        (SHUT, "mine", None, {"closed": True}),
        (UNDER, "mine", SHUT, {"closed": True}),
        (ELSEWHERE, "foreign", None, {}),
    ):
        await world.fill(
            NODE, id=ident, project_id=world.projects[project], parent_id=parent, code=ident[-2:], name="Ö",
            level=0, sort_order=0, wbs_type="cost", metadata=json.dumps(meta),
        )  # fmt: skip


def close(name: str, node: str, body: dict, expect: int = 200, changed: int = 0, **how) -> Case:
    leaves = {f"UPDATE {NODE}": changed} if changed else {}
    if expect == 200:
        leaves["INSERT oe_activity_log"] = 1
    path = ROOT + "{mine}/wbs/" + node + "/close"
    return Case(f"wbs {name}", path, method="POST", body=body, expect=expect, leaves=leaves, **how)


async def seed(world: World) -> None:
    await breakdown(world)

    async def rule(at: int, project: str = "shared", **values: object) -> None:
        row = {
            "project_id": world.projects[project],
            "discipline_codes": json.dumps(["ARC", "Tragwerk – Süd"]),
            "form_codes": "[]",
            "phase_codes": "[]",
            "wbs_node_ids": "[]",
            "purpose": "",
            "format": "pdf",
            "copies_paper": at,
            "ack_required": bool(at % 2),
            "active": True,
            "created_at": START + timedelta(minutes=at, microseconds=at % 2 * 1200),
            "updated_at": START,
            **values,
        }
        await world.add(RULE, **row)

    await rule(2, min_suitability="S2", purpose="construction", format="both")
    await rule(1, recipient_role_id="7c2e0000-0000-4000-8014-000000000001")
    await rule(3, "foreign")
    await to_change(world)
    for project in ("shared", "own", "company", "foreign", "archived", "mine"):
        await world.fill(
            SETUP,
            project_id=world.projects[project],
            scheme_source="shipped",
            scheme_id="default",
            scheme_version=1,
            reports_source="shipped",
            reports_id="default",
            reports_version=1,
            previous_schemes="[]",
            wbs_separator=".",
        )


def reports(column: str, value: object) -> object:
    async def change(world: World) -> None:
        await world.db.execute(f"UPDATE {SETUP} SET {column} = $2 WHERE project_id = $1", world.projects["mine"], value)

    return change


async def gone(world: World) -> None:
    await world.db.execute(f"DELETE FROM {SETUP} WHERE project_id = $1", world.projects["mine"])


def hints(*regions: str) -> object:
    return lambda body: [hint["region"] for hint in body["items"]] == list(regions) and body["limit"] == len(regions)


def hint_cases() -> list[Case]:
    place, german = catalogues.of_country, {"Accept-Language": "de"}
    return [
        Case("hints without a country", HINTS, before=place(None), check=hints()),
        Case("hints of Germany", HINTS, before=place("de"), check=hints("BY", "SH", "NI")),
        Case("hints of a region", HINTS, before=place("DE", "de-by"), check=hints("BY")),
        Case("hints of a region without any", HINTS, before=place("DE", "DE-HE"), check=hints()),
        Case("hints of another country", HINTS, before=place("FR"), check=hints()),
        Case("hints, stranger", ROOT + "{foreign}/catalogue/hints", who="stranger", expect=404),
        Case("hints, a role without the permission", ROOT + "{shared}/catalogue/hints", who="nobody", expect=403),
        Case("hints of a version that is gone", HINTS, expect=404, before=reports("reports_version", 9)),
        Case("hints of a version that is gone, German", HINTS, expect=404, headers=german),
        Case("hints of a pack", HINTS, expect=0, by="python", before=reports("reports_source", "pack")),
        Case("hints without a setup", HINTS, expect=404, before=gone),
        Case("hints without a setup, German", HINTS, expect=404, headers=german),
    ]


async def to_change(world: World) -> None:
    """A rule, a deliverable with its drawing and a permit with its item, in every project that is asked."""
    for name in ("shared", "own", "company", "foreign", "archived", "mine"):
        project = world.projects[name]
        role = await world.fill("oe_design_role", project_id=project)
        world.objects[f"role_id_{name}"] = role
        world.objects[f"rid_{name}"] = await world.fill(
            RULE,
            project_id=project,
            recipient_role_id=role,
            discipline_codes=json.dumps(["ARC"]),
            form_codes="[]",
            phase_codes="[]",
            wbs_node_ids="[]",
            purpose="",
            format="pdf",
            created_at=START + timedelta(hours=1),
        )
        deliverable = await world.fill(DELIVERABLE, project_id=project, code="D-1", required_for="[]")
        world.objects[f"did_{name}"] = deliverable
        # A drawing needs a container, and those of the shared project are counted by other case files.
        if name != "shared":
            container = await world.fill("oe_cde_container", project_id=project)
            await world.fill(DRAWING, project_id=project, deliverable_id=deliverable, container_id=container)
        permit = await world.fill("oe_design_permit", project_id=project, code="P-1", status="assembling")
        world.objects[f"pid_{name}"] = permit
        world.objects[f"item_id_{name}"] = await world.fill(ITEM, project_id=project, permit_id=permit)
    shared = world.projects["shared"]
    locked = await world.fill("oe_design_permit", project_id=shared, code="P-2", status="submitted")
    world.objects["pid_locked"] = locked
    world.objects["item_locked"] = await world.fill(ITEM, project_id=shared, permit_id=locked)
    for name, owner, project in (
        ("list_company", "ben", "company"),
        ("list_own_of_manager", "manager", None),
        ("list_own_of_ben", "ben", None),
        ("list_foreign", "ben", "foreign"),
    ):
        world.objects[name] = await world.fill(
            "oe_file_distribution_list", project_id=project and world.projects[project], owner_id=world.people[owner]
        )
    area = await world.fill("oe_governance_area", project_id=world.projects["mine"])
    await world.fill("oe_governance_document", project_id=world.projects["mine"], area_id=area, status="binding")


CASES = [
    Case("rules in the order written", LIST, check=lambda body: body["total"] == 3 and body["limit"] == 3),
    Case("rules, German", LIST, headers={"Accept-Language": "de"}),
    Case("rules of a foreign project", ROOT + "{foreign}/distribution-rules", who="stranger", expect=404),
    Case("rules, no sign-in", LIST, who=None, expect=401),
    Case("rules, a role without the permission", LIST, who="nobody", expect=403),
    *hint_cases(),
    close("closed with all below", TOP, {}, changed=2),
    close("closed again", SHUT, {"closed": True}),
    close("opened", SHUT, {"closed": False}, changed=1),
    close("opened under a closed one", UNDER, {"closed": False}, 409, by="python"),
    close("of another project", ELSEWHERE, {}, 404, by="python"),
    close("unknown field", TOP, {"why": "x"}, 422, by="python"),
    close("as viewer", TOP, {}, 403, who="viewer"),
    close("from outside", TOP, {}, 404, who="stranger"),
]
EMPTY = []

# Writes.

PROJECT = ROOT + "{shared}/"
RULES, ONE = PROJECT + "distribution-rules", PROJECT + "distribution-rules/{rid_shared}"
GONE = PROJECT + "deliverables/{did_shared}"
PACKAGE = PROJECT + "permits/{pid_shared}/items/"
ADD, SET, DROP = (f"{verb} {RULE}" for verb in ("INSERT", "UPDATE", "DELETE"))
AUDIT = "INSERT oe_activity_log"
MADE = {ADD: 1, AUDIT: 1}
NEW = {"recipient_role_id": "{role_id_shared}"}
FULL = {
    "recipient_list_id": "{list_own_of_manager}",
    "discipline_codes": [" ARC ", "Tragwerk – Süd"],
    "form_codes": ["DR"],
    "phase_codes": ["LP3"],
    "wbs_node_ids": [UNKNOWN],
    "min_suitability": "A1",
    "purpose": "for_construction",
    "format": "both",
    "copies_paper": 100,
    "ack_required": True,
    "active": False,
}

BODY = {
    "POST /api/v1/design-management/projects/{project_id}/distribution-rules": {"recipient_role_id": "{role_id}"},
    "PATCH /api/v1/design-management/projects/{project_id}/distribution-rules/{rid}": {"copies_paper": 7},
}
# The role in the body is one of the project that is asked.
RECORDS = {"POST /api/v1/design-management/projects/{project_id}/distribution-rules": True}


def post(name: str, body: Any, expect: int = 201, leaves: dict[str, int] | None = None, **how: Any) -> Case:
    return Case(name, RULES, who="manager", method="POST", body=body, expect=expect, leaves=leaves, **how)


def patch(name: str, body: Any, leaves: dict[str, int] | None = None, path: str = ONE, **how: Any) -> Case:
    how = {"who": "manager", "expect": 200, **how}
    return Case(name, path, method="PATCH", body=body, leaves=leaves, **how)


def delete(name: str, path: str, leaves: dict[str, int], expect: int = 204, **how: Any) -> Case:
    return Case(name, path, who="manager", method="DELETE", expect=expect, leaves=leaves, **how)


def refused(name: str, method: str, path: str, expect: int, body: Any = None) -> list[Case]:
    """A refusal Python words, in two languages."""
    how = {"who": "manager", "method": method, "body": body, "expect": expect, "by": "python", "leaves": {}}
    return [Case(name, path, **how), Case(f"{name}, German", path, headers={"Accept-Language": "de"}, **how)]


CASES += [
    post("a rule for a role", NEW, leaves=MADE, check=lambda body: body["format"] == "pdf" and body["active"]),
    post("a rule with every field", FULL, leaves=MADE, check=lambda body: body["discipline_codes"][0] == "ARC"),
    post("a rule for the caller's own list", {"recipient_list_id": "{list_own_of_manager}"}, leaves=MADE),
    post("a rule with no suitability and no purpose", {**NEW, "min_suitability": None, "purpose": None}, leaves=MADE),
    Case(
        "a rule for a list of the project",
        ROOT + "{company}/distribution-rules",
        who="lead",
        method="POST",
        body={"recipient_list_id": "{list_company}"},
        expect=201,
        leaves=MADE,
    ),
    post("a rule twice", NEW, leaves={"INSERT oe_design_dist_rule": 2, "INSERT oe_activity_log": 2}, again=201),
    Case(
        "a rule of a binding project",
        ROOT + "{mine}/distribution-rules",
        who="admin",
        method="POST",
        body={"recipient_role_id": "{role_id_mine}"},
        expect=201,
        by="python",
        leaves=MADE,
    ),
    *(
        case
        for name, expect, body in (
            ("a rule without a recipient", 422, {}),
            ("a rule with two recipients", 422, {**NEW, "recipient_list_id": "{list_own_of_manager}"}),
            ("a rule for a role of another project", 404, {"recipient_role_id": "{role_id_foreign}"}),
            ("a rule for another user's own list", 404, {"recipient_list_id": "{list_own_of_ben}"}),
            ("a rule for a list of another project", 404, {"recipient_list_id": "{list_foreign}"}),
            ("a rule for an unknown list", 404, {"recipient_list_id": UNKNOWN}),
            ("a rule with a field nobody knows", 422, {**NEW, "note": "x"}),
            ("a rule with null codes", 422, {**NEW, "form_codes": None}),
            ("a rule with an unknown purpose", 422, {**NEW, "purpose": "for_fun"}),
            ("a rule with an unknown suitability", 422, {**NEW, "min_suitability": "S5"}),
            ("a rule with too many copies", 422, {**NEW, "copies_paper": 101}),
        )
        for case in refused(name, "POST", RULES, expect, body)
    ),
    patch("every field of a rule", {**FULL, "recipient_role_id": None}, leaves={SET: 1}),
    patch("a rule set as it is", {"discipline_codes": ["ARC"], "format": "pdf", "purpose": None}, leaves={}),
    patch("a rule set to nothing", {}, leaves={}),
    patch("a rule changed twice", {"copies_paper": 3}, leaves={SET: 1}, again=200),
    patch("a rule changed at once", {"active": False}, leaves={SET: 1}, together=2),
    patch(
        "a rule of a binding project changed",
        {"active": False},
        {SET: 1},
        ROOT + "{mine}/distribution-rules/{rid_mine}",
        who="admin",
        by="python",
    ),
    *refused("a second recipient", "PATCH", ONE, 422, {"recipient_list_id": "{list_own_of_manager}"}),
    *refused("a rule left without a recipient", "PATCH", ONE, 422, {"recipient_role_id": None}),
    *refused("an unknown rule changed", "PATCH", RULES + "/" + UNKNOWN, 404, {"active": False}),
    *refused("a rule of another project changed", "PATCH", RULES + "/{rid_foreign}", 404, {"active": False}),
    delete("a rule removed", ONE, {DROP: 1}),
    Case(
        "a rule of a binding project removed",
        ROOT + "{mine}/distribution-rules/{rid_mine}",
        who="admin",
        method="DELETE",
        expect=204,
        leaves={DROP: 1},
    ),
    delete("a rule removed twice", ONE, {DROP: 1}, again=404),
    *refused("an unknown rule removed", "DELETE", RULES + "/" + UNKNOWN, 404),
    *refused("a rule of another project removed", "DELETE", RULES + "/{rid_foreign}", 404),
    delete("a deliverable removed", GONE, {f"DELETE {DELIVERABLE}": 1, AUDIT: 1}),
    delete("a deliverable removed twice", GONE, {f"DELETE {DELIVERABLE}": 1, AUDIT: 1}, again=404),
    Case(
        "a deliverable removed, its drawing kept",
        ROOT + "{company}/deliverables/{did_company}",
        who="lead",
        method="DELETE",
        expect=204,
        leaves={f"DELETE {DELIVERABLE}": 1, f"UPDATE {DRAWING}": 1, AUDIT: 1},
    ),
    *refused("an unknown deliverable removed", "DELETE", PROJECT + "deliverables/" + UNKNOWN, 404),
    *refused("a deliverable of another project removed", "DELETE", PROJECT + "deliverables/{did_foreign}", 404),
    delete("a permit item removed", PACKAGE + "{item_id_shared}", {f"DELETE {ITEM}": 1}),
    delete("a permit item removed twice", PACKAGE + "{item_id_shared}", {f"DELETE {ITEM}": 1}, again=404),
    *refused("an item of a submitted permit", "DELETE", PROJECT + "permits/{pid_locked}/items/{item_locked}", 409),
    *refused("an item of another permit", "DELETE", PACKAGE + "{item_locked}", 404),
    *refused("an unknown permit item", "DELETE", PACKAGE + UNKNOWN, 404),
    *refused("an item of an unknown permit", "DELETE", PROJECT + f"permits/{UNKNOWN}/items/{{item_id_shared}}", 404),
]
