"""Design management: the distribution matrix, deliverables, permit packages and country hints of a project."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import catalogues
from kit import UNKNOWN, Case, World

RULE = "oe_design_dist_rule"
SETUP = "oe_design_setup"
DELIVERABLE, DRAWING, ITEM = (
    "oe_design_deliverable",
    "oe_design_drawing",
    "oe_design_permit_item",
)
NODE = "oe_projects_wbs"
ROLE, POINT, REVIEW = "oe_design_role", "oe_design_approval_point", "oe_design_review"
COMMENT, REPORT = "oe_design_review_comment", "oe_design_report"
TABLES = [
    RULE, SETUP, DELIVERABLE, DRAWING, ITEM, NODE, ROLE, POINT, REVIEW, COMMENT, REPORT, "oe_design_permit",
    "oe_activity_log", "oe_design_number_counter", "oe_design_number_reservation", "oe_cde_container",
    "oe_design_expected_sheet", "oe_design_release", "oe_approval_routes_instance",
]  # fmt: skip
ROOT = "/api/v1/design-management/projects/"
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
LIST = ROOT + "{shared}/distribution-rules"
HINTS = ROOT + "{mine}/catalogue/hints"


TOP, MIDDLE, LEAF, SHUT, UNDER, ELSEWHERE = (
    f"d5c10000-0000-4000-8022-{at:012d}" for at in range(1, 7)
)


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


def close(
    name: str, node: str, body: dict, expect: int = 200, changed: int = 0, **how
) -> Case:
    leaves = {f"UPDATE {NODE}": changed} if changed else {}
    if expect == 200:
        leaves["INSERT oe_activity_log"] = 1
    path = ROOT + "{mine}/wbs/" + node + "/close"
    return Case(
        f"wbs {name}",
        path,
        method="POST",
        body=body,
        expect=expect,
        leaves=leaves,
        **how,
    )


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
    await registers(world)
    await packages(world)
    await numbered(world)
    await delivery(world)
    for project in ("shared", "own", "company", "foreign", "archived", "mine"):
        await world.fill(
            SETUP,
            project_id=world.projects[project],
            scheme_source="shipped",
            scheme_id="iso19650_generic",
            scheme_version=1,
            reports_source="shipped",
            reports_id="default",
            reports_version=1,
            previous_schemes="[]",
            wbs_separator=".",
        )
    await family(world)
    await judged(world)


def reports(column: str, value: object) -> object:
    async def change(world: World) -> None:
        await world.db.execute(
            f"UPDATE {SETUP} SET {column} = $2 WHERE project_id = $1",
            world.projects["mine"],
            value,
        )

    return change


async def gone(world: World) -> None:
    await world.db.execute(
        f"DELETE FROM {SETUP} WHERE project_id = $1", world.projects["mine"]
    )


def hints(*regions: str) -> object:
    return lambda body: (
        [hint["region"] for hint in body["items"]] == list(regions)
        and body["limit"] == len(regions)
    )


def hint_cases() -> list[Case]:
    place, german = catalogues.of_country, {"Accept-Language": "de"}
    return [
        Case("hints without a country", HINTS, before=place(None), check=hints()),
        Case(
            "hints of Germany", HINTS, before=place("de"), check=hints("BY", "SH", "NI")
        ),
        Case(
            "hints of a region", HINTS, before=place("DE", "de-by"), check=hints("BY")
        ),
        Case(
            "hints of a region without any",
            HINTS,
            before=place("DE", "DE-HE"),
            check=hints(),
        ),
        Case("hints of another country", HINTS, before=place("FR"), check=hints()),
        Case(
            "hints, stranger",
            ROOT + "{foreign}/catalogue/hints",
            who="stranger",
            expect=404,
        ),
        Case(
            "hints, a role without the permission",
            ROOT + "{shared}/catalogue/hints",
            who="nobody",
            expect=403,
        ),
        Case(
            "hints of a version that is gone",
            HINTS,
            expect=404,
            before=reports("reports_version", 9),
        ),
        Case(
            "hints of a version that is gone, German", HINTS, expect=404, headers=german
        ),
        Case(
            "hints of a pack",
            HINTS,
            expect=0,
            by="python",
            before=reports("reports_source", "pack"),
        ),
        Case("hints without a setup", HINTS, expect=404, before=gone),
        Case("hints without a setup, German", HINTS, expect=404, headers=german),
    ]


async def to_change(world: World) -> None:
    """A rule, a deliverable with its drawing and a permit with its item, in every project that is asked."""
    for name in ("shared", "own", "company", "foreign", "archived", "mine"):
        project = world.projects[name]
        role = await world.fill(
            "oe_design_role", project_id=project, responsible_wbs_ids="[]"
        )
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
        deliverable = await world.fill(
            DELIVERABLE, project_id=project, code="D-1", required_for="[]"
        )
        world.objects[f"did_{name}"] = deliverable
        # A drawing needs a container, and those of the shared project are counted by other case files.
        if name != "shared":
            container = await world.fill("oe_cde_container", project_id=project)
            await world.fill(
                DRAWING,
                project_id=project,
                deliverable_id=deliverable,
                container_id=container,
            )
        permit = await world.fill(
            "oe_design_permit", project_id=project, code="P-1", status="assembling"
        )
        world.objects[f"pid_{name}"] = permit
        world.objects[f"item_id_{name}"] = await world.fill(
            ITEM, project_id=project, permit_id=permit
        )
    shared = world.projects["shared"]
    locked = await world.fill(
        "oe_design_permit", project_id=shared, code="P-2", status="submitted"
    )
    world.objects["pid_locked"] = locked
    world.objects["item_locked"] = await world.fill(
        ITEM, project_id=shared, permit_id=locked
    )
    for name, owner, project in (
        ("list_company", "ben", "company"),
        ("list_own_of_manager", "manager", None),
        ("list_own_of_ben", "ben", None),
        ("list_foreign", "ben", "foreign"),
    ):
        world.objects[name] = await world.fill(
            "oe_file_distribution_list",
            project_id=project and world.projects[project],
            owner_id=world.people[owner],
        )
    area = await world.fill("oe_governance_area", project_id=world.projects["mine"])
    await world.fill(
        "oe_governance_document",
        project_id=world.projects["mine"],
        area_id=area,
        status="binding",
    )


POINT_ROUTE = "d5c10000-0000-4000-8026-{:012d}"
RELEASE_ROUTE = "d5c10000-0000-4000-8027-000000000001"
PROJECTS_WITH_A_NODE = ("shared", "own", "company", "foreign", "archived")


async def arrive(world: World) -> None:
    """A node to close in every project. The cases of the projects count those of the shared one."""
    for name in PROJECTS_WITH_A_NODE:
        world.objects[f"node_id_{name}"] = await world.fill(
            NODE, project_id=world.projects[name], code=f"N-{name}", name="Ö", level=0, sort_order=0,
            wbs_type="cost", metadata="{}",
        )  # fmt: skip
    # A route for approval points in every project, so that one can be submitted.
    for at, name in enumerate(("shared", "own", "company", "foreign", "archived")):
        await route(world, POINT_ROUTE.format(at), "design_approval_point", name)


async def route(world: World, ident: str, kind: str, project: str) -> None:
    await world.fill(
        "oe_approval_routes_route", id=ident, project_id=world.projects[project], name="Freigabeweg",
        target_kind=kind, is_active=True,
    )  # fmt: skip
    await world.fill("oe_approval_routes_step", route_id=ident, ordinal=1, mode="all")


async def leave(world: World) -> None:
    nodes = [world.objects.pop(f"node_id_{name}") for name in PROJECTS_WITH_A_NODE]
    await world.db.execute(f"DELETE FROM {NODE} WHERE id = ANY($1)", nodes)
    await world.db.execute(
        "DELETE FROM oe_approval_routes_route WHERE id = ANY($1)",
        [POINT_ROUTE.format(at) for at in range(5)],
    )


CASES = [
    Case(
        "rules in the order written",
        LIST,
        check=lambda body: body["total"] == 3 and body["limit"] == 3,
    ),
    Case("rules, German", LIST, headers={"Accept-Language": "de"}),
    Case(
        "rules of a foreign project",
        ROOT + "{foreign}/distribution-rules",
        who="stranger",
        expect=404,
    ),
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
    "POST /api/v1/design-management/projects/{project_id}/distribution-rules": {
        "recipient_role_id": "{role_id}"
    },
    "PATCH /api/v1/design-management/projects/{project_id}/distribution-rules/{rid}": {
        "copies_paper": 7
    },
}
RULE_OF = (
    "PATCH /api/v1/design-management/projects/{project_id}/distribution-rules/{rid}"
)
# The bodies of the first good cases are not for everybody who asks: a list of one person, a field of managers.
BASE = {RULE_OF: ONE}
# The role in the body is one of the project that is asked.
RECORDS = {
    "POST /api/v1/design-management/projects/{project_id}/distribution-rules": True
}


def post(
    name: str,
    body: Any,
    expect: int = 201,
    leaves: dict[str, int] | None = None,
    **how: Any,
) -> Case:
    return Case(
        name,
        RULES,
        who="manager",
        method="POST",
        body=body,
        expect=expect,
        leaves=leaves,
        **how,
    )


def patch(
    name: str,
    body: Any,
    leaves: dict[str, int] | None = None,
    path: str = ONE,
    **how: Any,
) -> Case:
    how = {"who": "manager", "expect": 200, **how}
    return Case(name, path, method="PATCH", body=body, leaves=leaves, **how)


def delete(
    name: str, path: str, leaves: dict[str, int], expect: int = 204, **how: Any
) -> Case:
    return Case(
        name, path, who="manager", method="DELETE", expect=expect, leaves=leaves, **how
    )


def refused(
    name: str, method: str, path: str, expect: int, body: Any = None
) -> list[Case]:
    """A refusal Python words, in two languages."""
    how = {
        "who": "manager",
        "method": method,
        "body": body,
        "expect": expect,
        "by": "python",
        "leaves": {},
    }
    return [
        Case(name, path, **how),
        Case(f"{name}, German", path, headers={"Accept-Language": "de"}, **how),
    ]


CASES += [
    post(
        "a rule for a role",
        NEW,
        leaves=MADE,
        check=lambda body: body["format"] == "pdf" and body["active"],
    ),
    post(
        "a rule with every field",
        FULL,
        leaves=MADE,
        check=lambda body: body["discipline_codes"][0] == "ARC",
    ),
    post(
        "a rule for the caller's own list",
        {"recipient_list_id": "{list_own_of_manager}"},
        leaves=MADE,
    ),
    post(
        "a rule with no suitability and no purpose",
        {**NEW, "min_suitability": None, "purpose": None},
        leaves=MADE,
    ),
    Case(
        "a rule for a list of the project",
        ROOT + "{company}/distribution-rules",
        who="lead",
        method="POST",
        body={"recipient_list_id": "{list_company}"},
        expect=201,
        leaves=MADE,
    ),
    post("a rule twice", NEW, leaves={ADD: 2, AUDIT: 2}, again=201),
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
            (
                "a rule with two recipients",
                422,
                {**NEW, "recipient_list_id": "{list_own_of_manager}"},
            ),
            (
                "a rule for a role of another project",
                404,
                {"recipient_role_id": "{role_id_foreign}"},
            ),
            (
                "a rule for another user's own list",
                404,
                {"recipient_list_id": "{list_own_of_ben}"},
            ),
            (
                "a rule for a list of another project",
                404,
                {"recipient_list_id": "{list_foreign}"},
            ),
            ("a rule for an unknown list", 404, {"recipient_list_id": UNKNOWN}),
            ("a rule with a field nobody knows", 422, {**NEW, "note": "x"}),
            ("a rule with null codes", 422, {**NEW, "form_codes": None}),
            ("a rule with an unknown purpose", 422, {**NEW, "purpose": "for_fun"}),
            (
                "a rule with an unknown suitability",
                422,
                {**NEW, "min_suitability": "S5"},
            ),
            ("a rule with too many copies", 422, {**NEW, "copies_paper": 101}),
        )
        for case in refused(name, "POST", RULES, expect, body)
    ),
    patch(
        "every field of a rule", {**FULL, "recipient_role_id": None}, leaves={SET: 1}
    ),
    patch(
        "a rule set as it is",
        {"discipline_codes": ["ARC"], "format": "pdf", "purpose": None},
        leaves={},
    ),
    patch("a rule set to nothing", {}, leaves={}),
    patch("a rule changed twice", {"copies_paper": 3}, leaves={SET: 1}, again=200),
    patch("a rule changed at once", {"active": True}, leaves={SET: 1}, together=2),
    patch(
        "a rule of a binding project changed",
        {"active": True},
        {SET: 1},
        ROOT + "{mine}/distribution-rules/{rid_mine}",
        who="admin",
        by="python",
    ),
    *refused(
        "a second recipient",
        "PATCH",
        ONE,
        422,
        {"recipient_list_id": "{list_own_of_manager}"},
    ),
    *refused(
        "a rule left without a recipient",
        "PATCH",
        ONE,
        422,
        {"recipient_role_id": None},
    ),
    *refused(
        "an unknown rule changed",
        "PATCH",
        RULES + "/" + UNKNOWN,
        404,
        {"active": False},
    ),
    *refused(
        "a rule of another project changed",
        "PATCH",
        RULES + "/{rid_foreign}",
        404,
        {"active": False},
    ),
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
    *refused(
        "a rule of another project removed", "DELETE", RULES + "/{rid_foreign}", 404
    ),
    delete("a deliverable removed", GONE, {f"DELETE {DELIVERABLE}": 1, AUDIT: 1}),
    delete(
        "a deliverable removed twice",
        GONE,
        {f"DELETE {DELIVERABLE}": 1, AUDIT: 1},
        again=404,
    ),
    Case(
        "a deliverable removed, its drawing kept",
        ROOT + "{company}/deliverables/{did_company}",
        who="lead",
        method="DELETE",
        expect=204,
        leaves={f"DELETE {DELIVERABLE}": 1, f"UPDATE {DRAWING}": 1, AUDIT: 1},
    ),
    *refused(
        "an unknown deliverable removed",
        "DELETE",
        PROJECT + "deliverables/" + UNKNOWN,
        404,
    ),
    *refused(
        "a deliverable of another project removed",
        "DELETE",
        PROJECT + "deliverables/{did_foreign}",
        404,
    ),
    delete(
        "a permit item removed", PACKAGE + "{item_id_shared}", {f"DELETE {ITEM}": 1}
    ),
    delete(
        "a permit item removed twice",
        PACKAGE + "{item_id_shared}",
        {f"DELETE {ITEM}": 1},
        again=404,
    ),
    *refused(
        "an item of a submitted permit",
        "DELETE",
        PROJECT + "permits/{pid_locked}/items/{item_locked}",
        409,
    ),
    *refused("an item of another permit", "DELETE", PACKAGE + "{item_locked}", 404),
    *refused("an unknown permit item", "DELETE", PACKAGE + UNKNOWN, 404),
    *refused(
        "an item of an unknown permit",
        "DELETE",
        PROJECT + f"permits/{UNKNOWN}/items/{{item_id_shared}}",
        404,
    ),
]


async def registers(world: World) -> None:
    """Roles, approval points, reviews with comments and reports, mostly of the shared project."""

    async def one(table: str, project: str, values: dict[str, object]) -> str:
        return await world.fill(table, project_id=world.projects[project], **values)

    async def role(
        code: str, party: str, state: str, originator: str | None = None
    ) -> str:
        values = {
            "code": code,
            "title": "Büro " + code,
            "party_kind": party,
            "status": state,
        }
        return await one(
            ROLE,
            "shared",
            values | {"originator_code": originator, "responsible_wbs_ids": "[]"},
        )

    world.objects["role_at_shared"] = world.objects["role_free"] = await role(
        "ROLE-009", "owner", "planned"
    )
    world.objects["role_used"] = used = await role(
        "R-ARC", "discipline_designer", "active", "ARC"
    )
    world.objects["role_checker"] = await role("R-CHK", "checker", "appointed", "PRF")

    async def point(
        code: str, state: str, project: str = "shared", **values: object
    ) -> str:
        row = {
            "code": code,
            "title": "Freigabe",
            "kind": "cost_check",
            "status": state,
            "note": "",
        }
        return await one(POINT, project, row | values)

    world.objects["ap_open"] = world.objects["ap_id_shared"] = await point(
        "AP-001", "open", approver_role_id=used
    )
    world.objects["ap_rejected"] = await point(
        "AP-002", "rejected", decided_at=START, note="nein"
    )
    world.objects["ap_done"] = await point("AP-003", "approved", decided_at=START)
    world.objects["ap_id_foreign"] = await point("AP-001", "open", "foreign")

    async def review(code: str, state: str, project: str = "shared") -> str:
        row = {
            "code": code,
            "title": "Prüfung",
            "status": state,
            "deliverable_ids": "[]",
            "reviewer_role_ids": "[]",
        }
        return await one(REVIEW, project, row)

    world.objects["review_at_shared"] = world.objects["review_new"] = await review(
        "REV-001", "planned"
    )
    world.objects["review_open"] = busy = await review("REV-002", "open")
    world.objects["review_closed"] = await review("REV-003", "comments_closed")
    world.objects["review_foreign"] = await review("REV-001", "open", "foreign")

    async def comment(state: str, severity: str, minute: int) -> str:
        row = {
            "review_id": busy,
            "text": "Maß fehlt",
            "severity": severity,
            "status": state,
            "answer": "",
        }
        return await one(
            COMMENT, "shared", row | {"created_at": START + timedelta(minutes=minute)}
        )

    world.objects["comment_open"] = world.objects["cid_shared"] = await comment(
        "open", "major", 1
    )
    world.objects["comment_done"] = await comment("answered", "minor", 2)

    async def report(
        code: str, state: str, check: str = "none", **values: object
    ) -> str:
        row = {
            "code": code, "kind_code": "acoustics", "title": "Schall", "status": state, "independent_check": check,
            "required": True, "required_reason": "manual", "rationale": "", "conditions_text": "",
            "governance_condition_ids": "[]",
        }  # fmt: skip
        return await one(REPORT, "shared", row | values)

    world.objects["cycle_shared"] = cycle = await world.fill(
        "oe_review_authority_cycle",
        project_id=world.projects["mine"],
        status="approved",
    )
    world.objects["report_at_shared"] = world.objects["rpt_new"] = await report(
        "RPT-001", "required"
    )
    world.objects["rpt_strict"] = await report(
        "RPT-002", "under_check", "required_by_rule"
    )
    world.objects["rpt_linked"] = await report(
        "RPT-003", "in_progress", review_cycle_id=cycle
    )


def lists(total: int, **first: object) -> object:
    return lambda body: (
        body["total"] == total
        and all(body["items"][0][key] == value for key, value in first.items())
    )


def change(
    name: str, method: str, path: str, body: Any = None, leaves: dict[str, int] | None = None, expect: int = 200,
    **how: Any,
) -> Case:  # fmt: skip
    how = {"who": "manager", **how}
    return Case(
        name,
        PROJECT + path,
        method=method,
        body=body,
        expect=expect,
        leaves=leaves,
        **how,
    )


def register_cases() -> list[Case]:
    add = {table: f"INSERT {table}" for table in (ROLE, POINT, REVIEW, COMMENT, REPORT)}
    edit = {
        table: f"UPDATE {table}" for table in (ROLE, POINT, REVIEW, COMMENT, REPORT)
    }

    def made(table: str) -> dict[str, int]:
        return {add[table]: 1, AUDIT: 1}

    cases = [
        *(
            Case(f"{what} listed, {who}", PROJECT + what, who=who)
            for what in (
                "roles",
                "approval-points",
                "reviews",
                "reports",
                "reviews/{review_open}/comments",
            )
            for who in ("manager", "viewer")
        ),
        Case(
            "reviews count comments",
            PROJECT + "reviews",
            check=lambda body: body["items"][1]["comments_open"] == 2,
        ),
        Case(
            "comments of an unknown review",
            PROJECT + f"reviews/{UNKNOWN}/comments",
            expect=404,
            by="python",
        ),
        Case(
            "comments of a foreign review",
            PROJECT + "reviews/{review_foreign}/comments",
            expect=404,
            by="python",
        ),
        Case(
            "roles of a binding project",
            ROOT + "{mine}/roles",
            who="admin",
            by="python",
        ),
        change(
            "a role with every field",
            "POST",
            "roles",
            {
                "code": "R-1",
                "title": " Statik ",
                "party_kind": "discipline_designer",
                "discipline_code": "STR",
                "originator_code": "str",
                "user_id": UNKNOWN,
                "contract_package_id": UNKNOWN,
                "responsible_wbs_ids": [],
            },
            made(ROLE),
            201,
        ),
        change(
            "a role with the next code",
            "POST",
            "roles",
            {"party_kind": "owner"},
            made(ROLE),
            201,
        ),
        change(
            "roles made at once",
            "POST",
            "roles",
            {"party_kind": "owner"},
            {add[ROLE]: 3, AUDIT: 3},
            201,
            together=3,
            unordered=True,
        ),
        change("a role without a kind", "POST", "roles", {}, {}, 422, by="python"),
        change(
            "a designer without originator",
            "POST",
            "roles",
            {"party_kind": "discipline_designer"},
            {},
            422,
            by="python",
        ),
        change(
            "a designer with a taken originator",
            "POST",
            "roles",
            {"party_kind": "discipline_designer", "originator_code": "arc"},
            {},
            409,
            by="python",
        ),
        change(
            "a role with a taken code",
            "POST",
            "roles",
            {"party_kind": "owner", "code": "R-ARC"},
            {},
            409,
            by="python",
        ),
        change(
            "a role with a bad code",
            "POST",
            "roles",
            {"party_kind": "owner", "code": "-x"},
            {},
            422,
            by="python",
        ),
        change(
            "a role with an unknown contact",
            "POST",
            "roles",
            {"party_kind": "owner", "contact_id": UNKNOWN},
            {},
            404,
            by="python",
        ),
        change(
            "a role as viewer",
            "POST",
            "roles",
            {"party_kind": "owner"},
            {},
            403,
            who="viewer",
        ),
        change(
            "a role appointed",
            "PATCH",
            "roles/{role_free}",
            {"state": "appointed", "title": "Bauherr", "discipline_code": None},
            {edit[ROLE]: 1, AUDIT: 2},
        ),
        change(
            "a role left as it is",
            "PATCH",
            "roles/{role_free}",
            {"state": "planned"},
            {AUDIT: 1},
        ),
        change(
            "a role moved too far",
            "PATCH",
            "roles/{role_free}",
            {"state": "released"},
            {},
            409,
            by="python",
        ),
        change(
            "an unknown role changed",
            "PATCH",
            "roles/" + UNKNOWN,
            {"title": "x"},
            {},
            404,
            by="python",
        ),
        change(
            "a role removed",
            "DELETE",
            "roles/{role_free}",
            None,
            {f"DELETE {ROLE}": 1, AUDIT: 1},
            204,
            again=404,
        ),
        change(
            "a role in use removed",
            "DELETE",
            "roles/{role_used}",
            None,
            {},
            409,
            by="python",
        ),
        change(
            "an unknown role removed",
            "DELETE",
            "roles/" + UNKNOWN,
            None,
            {},
            404,
            by="python",
        ),
        change(
            "a point with every field",
            "POST",
            "approval-points",
            {
                "code": "AP-9",
                "title": "Bauantrag",
                "phase_code": "LP4",
                "kind": "authority",
                "approver_role_id": "{role_used}",
                "note": " bitte ",
            },
            made(POINT),
            201,
        ),
        change(
            "a point with the next code",
            "POST",
            "approval-points",
            {"kind": "cost_check"},
            made(POINT),
            201,
        ),
        change(
            "a point without a kind",
            "POST",
            "approval-points",
            {},
            {},
            422,
            by="python",
        ),
        change(
            "a point for an unknown role",
            "POST",
            "approval-points",
            {"kind": "cost_check", "approver_role_id": UNKNOWN},
            {},
            404,
            by="python",
        ),
        change(
            "a point for an unknown gate",
            "POST",
            "approval-points",
            {"kind": "cost_check", "governance_gate_id": UNKNOWN},
            {},
            404,
            by="python",
        ),
        change(
            "a point changed",
            "PATCH",
            "approval-points/{ap_open}",
            {"title": "Neu", "note": "x", "approver_role_id": None, "phase_code": None},
            {edit[POINT]: 1},
        ),
        change(
            "a point set as it is",
            "PATCH",
            "approval-points/{ap_id_shared}",
            {"title": "Freigabe"},
            {},
        ),
        change(
            "an approved point changed",
            "PATCH",
            "approval-points/{ap_done}",
            {"title": "x"},
            {},
            409,
            by="python",
        ),
        change(
            "a foreign point changed",
            "PATCH",
            "approval-points/{ap_id_foreign}",
            {"title": "x"},
            {},
            404,
            by="python",
        ),
        change(
            "a point reopened",
            "POST",
            "approval-points/{ap_rejected}/reopen",
            None,
            {edit[POINT]: 1, AUDIT: 1},
            again=409,
        ),
        change(
            "an open point reopened",
            "POST",
            "approval-points/{ap_id_shared}/reopen",
            None,
            {},
            409,
            by="python",
        ),
        change(
            "a review with every field",
            "POST",
            "reviews",
            {
                "code": "REV-9",
                "title": "LP3",
                "phase_code": "LP3",
                "deliverable_ids": ["{did_shared}"],
                "reviewer_role_ids": ["{role_used}", "{role_checker}"],
            },
            made(REVIEW),
            201,
        ),
        change("a review with defaults", "POST", "reviews", {}, made(REVIEW), 201),
        change(
            "a review of an unknown deliverable",
            "POST",
            "reviews",
            {"deliverable_ids": [UNKNOWN]},
            {},
            404,
            by="python",
        ),
        change(
            "a review with a taken code",
            "POST",
            "reviews",
            {"code": "REV-001"},
            {},
            409,
            by="python",
        ),
        change(
            "a review opened",
            "POST",
            "reviews/{review_new}/transition",
            {"target": "open"},
            {edit[REVIEW]: 1, AUDIT: 1},
        ),
        change(
            "comments closed too early",
            "POST",
            "reviews/{review_open}/transition",
            {"target": "comments_closed"},
            {},
            409,
            by="python",
        ),
        change(
            "concluded by transition",
            "POST",
            "reviews/{review_closed}/transition",
            {"target": "concluded"},
            {},
            409,
            by="python",
        ),
        change(
            "a review moved to nowhere",
            "POST",
            "reviews/{review_new}/transition",
            {"target": "x"},
            {},
            409,
            by="python",
        ),
        change(
            "a review concluded",
            "POST",
            "reviews/{review_closed}/conclude",
            {"outcome": "accepted_with_comments"},
            {edit[REVIEW]: 1, AUDIT: 1},
            again=409,
        ),
        change(
            "an open review concluded",
            "POST",
            "reviews/{review_open}/conclude",
            {"outcome": "rework"},
            {},
            409,
            by="python",
        ),
        change(
            "an unknown review concluded",
            "POST",
            f"reviews/{UNKNOWN}/conclude",
            {"outcome": "rework"},
            {},
            404,
            by="python",
        ),
        change(
            "a comment",
            "POST",
            "reviews/{review_open}/comments",
            {"text": " Tür fehlt ", "severity": "critical"},
            {add[COMMENT]: 1},
            201,
        ),
        change(
            "a first comment opens the review",
            "POST",
            "reviews/{review_new}/comments",
            {"text": "x"},
            {add[COMMENT]: 1, edit[REVIEW]: 1, AUDIT: 1},
            201,
        ),
        change(
            "a comment on a closed review",
            "POST",
            "reviews/{review_closed}/comments",
            {"text": "x"},
            {},
            409,
            by="python",
        ),
        change(
            "an empty comment",
            "POST",
            "reviews/{review_open}/comments",
            {"text": "  "},
            {},
            422,
            by="python",
        ),
        change(
            "a comment answered",
            "POST",
            "comments/{comment_open}/transition",
            {"target": "answered", "answer": "Ergänzt", "role_id": "{role_used}"},
            {edit[COMMENT]: 1, AUDIT: 1},
        ),
        change(
            "a comment answered with nothing",
            "POST",
            "comments/{comment_open}/transition",
            {"target": "answered"},
            {},
            422,
            by="python",
        ),
        change(
            "a comment closed",
            "POST",
            "comments/{comment_done}/transition",
            {"target": "closed"},
            {edit[COMMENT]: 1, AUDIT: 1},
            again=409,
        ),
        change(
            "a comment closed too early",
            "POST",
            "comments/{comment_open}/transition",
            {"target": "closed"},
            {},
            409,
            by="python",
        ),
        change(
            "an unknown comment",
            "POST",
            f"comments/{UNKNOWN}/transition",
            {"target": "closed"},
            {},
            404,
            by="python",
        ),
        change(
            "a report with every field",
            "POST",
            "reports",
            {
                "code": "RPT-9",
                "kind_code": "fire_safety_concept",
                "title": "Brand",
                "phase_code": "LP4",
                "author_role_id": "{role_used}",
                "checker_role_id": "{role_checker}",
                "external_check": True,
                "required": False,
                "independent_check": "required_by_rule",
                "rationale": "Sonderbau",
                "from_catalogue": True,
            },
            made(REPORT),
            201,
        ),
        change(
            "a report with defaults",
            "POST",
            "reports",
            {"kind_code": "structural_proof_check"},
            made(REPORT),
            201,
        ),
        change(
            "a report of an unknown kind",
            "POST",
            "reports",
            {"kind_code": "nothing"},
            {},
            422,
            by="python",
        ),
        change(
            "a hint overridden without words",
            "POST",
            "reports",
            {"kind_code": "acoustics", "independent_check": "optional"},
            {},
            422,
            by="python",
        ),
        change(
            "a report changed",
            "PATCH",
            "reports/{rpt_new}",
            {
                "title": "Neu",
                "conditions_text": "a",
                "author_role_id": "{role_used}",
                "rationale": "weil",
                "required": False,
            },
            {edit[REPORT]: 1, AUDIT: 1},
        ),
        change(
            "a required report dropped without words",
            "PATCH",
            "reports/{rpt_new}",
            {"required": False},
            {},
            422,
            by="python",
        ),
        change(
            "a gate field as editor",
            "PATCH",
            "reports/{rpt_new}",
            {"external_check": True},
            {},
            403,
            who="ann",
            by="python",
        ),
        change(
            "a frozen gate field",
            "PATCH",
            "reports/{rpt_strict}",
            {"external_check": True},
            {},
            409,
            by="python",
        ),
        change(
            "an empty checker filled when frozen",
            "PATCH",
            "reports/{rpt_strict}",
            {"checker_role_id": "{role_checker}"},
            {edit[REPORT]: 1, AUDIT: 1},
        ),
        change(
            "a report set as it is",
            "PATCH",
            "reports/{rpt_new}",
            {"title": "Schall"},
            {AUDIT: 1},
        ),
        change(
            "a report commissioned",
            "POST",
            "reports/{rpt_new}/transition",
            {"target": "commissioned"},
            {edit[REPORT]: 1, AUDIT: 1},
            again=409,
        ),
        change(
            "a report not required",
            "POST",
            "reports/{rpt_new}/transition",
            {"target": "not_required", "rationale": "kein Bedarf"},
            {edit[REPORT]: 1, AUDIT: 1},
        ),
        change(
            "not required without words",
            "POST",
            "reports/{rpt_new}/transition",
            {"target": "not_required"},
            {},
            422,
            by="python",
        ),
        change(
            "accepted without an author",
            "POST",
            "reports/{rpt_strict}/transition",
            {"target": "accepted"},
            {},
            422,
            by="python",
        ),
        change(
            "a linked report synced",
            "POST",
            "reports/{rpt_linked}/sync",
            None,
            {edit[REPORT]: 1, AUDIT: 2},
            again=200,
        ),
        change(
            "a report without a cycle synced",
            "POST",
            "reports/{rpt_new}/sync",
            None,
            {},
        ),
        change(
            "an unknown report synced",
            "POST",
            f"reports/{UNKNOWN}/sync",
            None,
            {},
            404,
            by="python",
        ),
    ]
    return cases


REGISTERS = "/api/v1/design-management/projects/{project_id}/"
BODY |= {
    "POST " + REGISTERS + "roles": {"party_kind": "owner"},
    "PATCH " + REGISTERS + "roles/{role_id}": {"title": "x"},
    "POST " + REGISTERS + "approval-points": {"kind": "cost_check"},
    "PATCH " + REGISTERS + "approval-points/{ap_id}": {"title": "x"},
    "POST " + REGISTERS + "reviews": {},
    "POST " + REGISTERS + "reviews/{rid}/transition": {"target": "open"},
    "POST " + REGISTERS + "reviews/{rid}/conclude": {"outcome": "rework"},
    "POST " + REGISTERS + "reviews/{rid}/comments": {"text": "x"},
    "POST " + REGISTERS + "comments/{cid}/transition": {"target": "closed"},
    "POST " + REGISTERS + "reports": {"kind_code": "acoustics"},
    "PATCH " + REGISTERS + "reports/{rid}": {"title": "x"},
    "POST " + REGISTERS + "reports/{rid}/transition": {"target": "commissioned"},
}
BASE["PATCH " + REGISTERS + "reports/{rid}"] = PROJECT + "reports/{rpt_new}"
# A rule, a review and a report are all a {rid}. These names have a record in the shared project only,
# so every other project gets a copy of the one the first good case asks.
RECORDS |= {
    f"{method} {REGISTERS}{path}": REGISTERS + path.replace(param, name)
    for param, name, requests in (
        ("{role_id}", "{role_at}", ["PATCH roles/{role_id}", "DELETE roles/{role_id}"]),
        ("{rid}", "{review_at}", [
            "GET reviews/{rid}/comments", "POST reviews/{rid}/comments", "POST reviews/{rid}/transition",
            "POST reviews/{rid}/conclude",
        ]),
        ("{rid}", "{report_at}", [
            "PATCH reports/{rid}", "POST reports/{rid}/transition", "POST reports/{rid}/sync",
        ]),
        ("{pid}", "{granted}", ["POST permits/{pid}/conditions"]),
    )
    for method, path in (request.split() for request in requests)
}  # fmt: skip
# Python moves the state of a row first and sets the other fields after it.
IN_STEPS = {
    "PATCH " + REGISTERS + "roles/{role_id}",
    "POST " + REGISTERS + "approval-points/{ap_id}/reopen",
    "POST " + REGISTERS + "reviews/{rid}/conclude",
    "POST " + REGISTERS + "comments/{cid}/transition",
    "PATCH " + REGISTERS + "reports/{rid}",
    "POST " + REGISTERS + "reports/{rid}/sync",
    "POST " + REGISTERS + "permits/{pid}/transition",
    "POST " + REGISTERS + "permits/{pid}/sync",
}
CASES += register_cases()


async def packages(world: World) -> None:
    """Permit packages of the shared project in the states their writes start from."""
    shared = world.projects["shared"]
    container = await world.fill(
        "oe_cde_container", project_id=world.projects["mine"], container_code="PK-001", cde_state="shared",
        current_revision_id="7c2e0000-0000-4000-8014-0000000000c1",
    )  # fmt: skip
    cycle = await world.fill(
        "oe_review_authority_cycle",
        project_id=world.projects["mine"],
        status="approved",
    )

    async def permit(
        key: str, code: str, state: str, item: bool = True, **values: object
    ) -> None:
        world.objects[key] = made = await world.fill(
            "oe_design_permit", project_id=shared, code=code, title="Antrag", profile_code="neutral",
            status=state, superseded_content=False, conditions="[]", **values,
        )  # fmt: skip
        if item:
            await world.fill(
                ITEM, project_id=shared, permit_id=made, kind="drawing", title="Plan", container_id=container,
                required=True, included_revision_id=None,
            )  # fmt: skip

    await permit("pp_full", "PK-1", "assembling")
    await permit("pp_empty", "PK-2", "assembling", item=False)
    await permit("pp_ready", "PK-3", "ready")
    await permit(
        "pp_cycle", "PK-4", "submitted", review_cycle_id=cycle, submitted_at=START
    )
    await permit("pp_approved", "PK-5", "approved", item=False)
    world.objects["granted_shared"] = world.objects["pp_approved"]


def package_cases() -> list[Case]:
    permit, item, activity = "oe_design_permit", ITEM, "INSERT oe_activity_log"
    one = PROJECT + "permits/{pp_full}"

    def write(
        name: str,
        method: str,
        path: str,
        body: Any,
        leaves: dict[str, int] | None,
        expect: int = 200,
        **how: Any,
    ) -> Case:
        how = {"who": "manager", **how}
        return Case(
            name,
            PROJECT + path,
            method=method,
            body=body,
            expect=expect,
            leaves=leaves,
            **how,
        )

    def listed(body: Any) -> bool:
        return (
            body["total"] >= 5
            and body["items"][0]["state"] == body["items"][0]["status"]
        )

    return [
        Case("permit packages", PROJECT + "permits", check=listed),
        Case(
            "permit packages, stranger",
            ROOT + "{foreign}/permits",
            who="stranger",
            expect=404,
        ),
        Case(
            "a package with items",
            one,
            check=lambda body: len(body["items"]) == 1 and body["missing"] == [],
        ),
        write(
            "an item with a container of another project",
            "POST",
            "permits/{pp_full}/items",
            {"kind": "form", "container_id": UNKNOWN},
            {},
            404,
            by="python",
        ),
        Case("a package without items", PROJECT + "permits/{pp_empty}"),
        Case("a submitted package of a cycle", PROJECT + "permits/{pp_cycle}"),
        Case(
            "an unknown package",
            PROJECT + f"permits/{UNKNOWN}",
            expect=404,
            by="python",
        ),
        write(
            "a package with every field",
            "POST",
            "permits",
            {
                "profile_code": "de_bauantrag",
                "code": "PX-1",
                "title": "Bau",
                "target_submission_date": "2026-09-01",
            },
            {f"INSERT {permit}": 1, activity: 1},
            201,
        ),
        write(
            "a package with defaults",
            "POST",
            "permits",
            {"profile_code": "neutral"},
            {f"INSERT {permit}": 1, activity: 1},
            201,
        ),
        write(
            "a package of an unknown profile",
            "POST",
            "permits",
            {"profile_code": "nothing"},
            {},
            422,
            by="python",
        ),
        write(
            "a package without a profile", "POST", "permits", {}, {}, 422, by="python"
        ),
        write(
            "a package with a used code",
            "POST",
            "permits",
            {"profile_code": "neutral", "code": "PK-1"},
            {},
            409,
            by="python",
        ),
        write(
            "a package renamed",
            "PATCH",
            "permits/{pp_full}",
            {"title": "Neu"},
            {f"UPDATE {permit}": 1},
        ),
        write(
            "a package changed by nothing",
            "PATCH",
            "permits/{pp_full}",
            {"code": "other"},
            {},
        ),
        write(
            "a cycle swapped after submission",
            "PATCH",
            "permits/{pp_cycle}",
            {"review_cycle_id": None},
            {},
            409,
            by="python",
        ),
        write(
            "an unknown package changed",
            "PATCH",
            f"permits/{UNKNOWN}",
            {"title": "x"},
            {},
            404,
            by="python",
        ),
        write(
            "an item added",
            "POST",
            "permits/{pp_full}/items",
            {"kind": "form", "title": "Formblatt"},
            {f"INSERT {item}": 1},
            201,
        ),
        write(
            "an item reopens a ready package",
            "POST",
            "permits/{pp_ready}/items",
            {"kind": "drawing"},
            {f"INSERT {item}": 1, f"UPDATE {permit}": 1, activity: 1},
            201,
        ),
        write(
            "an item of a locked package",
            "POST",
            "permits/{pp_cycle}/items",
            {"kind": "form"},
            {},
            409,
            by="python",
        ),
        write(
            "a report item without a report",
            "POST",
            "permits/{pp_full}/items",
            {"kind": "report"},
            {},
            404,
            by="python",
        ),
        write(
            "a package ready",
            "POST",
            "permits/{pp_full}/transition",
            {"target": "ready"},
            None,
        ),
        write(
            "a package submitted from assembling",
            "POST",
            "permits/{pp_full}/transition",
            {"target": "submitted"},
            None,
        ),
        write(
            "an empty package ready",
            "POST",
            "permits/{pp_empty}/transition",
            {"target": "ready"},
            {},
            422,
            by="python",
        ),
        write(
            "a decision typed beside a cycle",
            "POST",
            "permits/{pp_cycle}/transition",
            {"target": "approved"},
            {},
            409,
            by="python",
        ),
        write(
            "a move that does not exist",
            "POST",
            "permits/{pp_full}/transition",
            {"target": "approved"},
            {},
            409,
            by="python",
        ),
        write(
            "a package synced with its cycle",
            "POST",
            "permits/{pp_cycle}/sync",
            None,
            {f"UPDATE {permit}": 1, activity: 2},
        ),
        write(
            "a package without a cycle synced",
            "POST",
            "permits/{pp_full}/sync",
            None,
            {},
        ),
        write(
            "an unknown package synced",
            "POST",
            f"permits/{UNKNOWN}/sync",
            None,
            {},
            404,
            by="python",
        ),
        write(
            "conditions proposed",
            "POST",
            "permits/{pp_approved}/conditions",
            {
                "conditions": [
                    {"text": "Brandschutz", "due_date": "2026-10-01"},
                    {"text": "Lärm"},
                ]
            },
            {f"UPDATE {permit}": 1},
            random=r'"id": ?"[0-9a-f-]{36}", ?"text"',
        ),
        write(
            "conditions before approval",
            "POST",
            "permits/{pp_full}/conditions",
            {"conditions": [{"text": "x"}]},
            {},
            409,
            by="python",
        ),
        write(
            "no condition",
            "POST",
            "permits/{pp_approved}/conditions",
            {"conditions": []},
            {},
            422,
            by="python",
        ),
        write(
            "a deliverable with every field",
            "POST",
            "deliverables",
            {
                "code": "LP-1",
                "title": "Pläne",
                "discipline_code": "ARC",
                "form_code": "DR",
                "planned_count": 3,
                "required": False,
                "target_suitability": "S2",
            },
            {f"INSERT {DELIVERABLE}": 1, activity: 1},
            201,
        ),
        write(
            "a deliverable with defaults",
            "POST",
            "deliverables",
            {"planned_count": 0},
            {f"INSERT {DELIVERABLE}": 1, activity: 1},
            201,
            check=lambda body: (
                body["planned_count"] == 1 and body["can"]["waive"]["applies"]
            ),
        ),
        write(
            "deliverables at once", "POST", "deliverables", {}, None, 201, together=3
        ),
        write(
            "a deliverable of an unknown role",
            "POST",
            "deliverables",
            {"role_id": UNKNOWN},
            {},
            404,
            by="python",
        ),
    ]


PACKAGES = "/api/v1/design-management/projects/{project_id}/"
BODY |= {
    "POST " + PACKAGES + "permits": {"profile_code": "neutral"},
    "PATCH " + PACKAGES + "permits/{pid}": {"title": "x"},
    "POST " + PACKAGES + "permits/{pid}/items": {"kind": "form"},
    "POST " + PACKAGES + "permits/{pid}/transition": {"target": "ready"},
    "POST " + PACKAGES + "permits/{pid}/conditions": {"conditions": [{"text": "x"}]},
    "POST " + PACKAGES + "deliverables": {},
}
CASES += package_cases()


# The breakdown tree.

A, A1, A11, LONE, TWIN, TWAIN, DROPPED, DROPPED1 = (
    f"d5c10000-0000-4000-8022-{at:012d}" for at in range(11, 19)
)
TREE = ROOT + "{mine}/wbs"
OPTIONS = ROOT + "{mine}/options/"


async def family(world: World) -> None:
    """A clean branch of three, nodes to remove, a doubled code and the rows that point at nodes."""
    mine = world.projects["mine"]
    for ident, parent, code, level in (
        (A, None, "A", 0),
        (A1, A, "A.1", 1),
        (A11, A1, "A.1.1", 2),
        (LONE, None, "B", 0),
        (TWIN, None, "DUP", 0),
        (TWAIN, None, "dup", 0),
        (DROPPED, None, "C", 0),
        (DROPPED1, DROPPED, "C.1", 1),
    ):
        await world.fill(
            NODE, id=ident, project_id=mine, parent_id=parent, code=code, name="Bauteil " + code, level=level,
            sort_order=1, wbs_type="cost", metadata="{}",
        )  # fmt: skip
    await world.db.execute(
        f"UPDATE {SETUP} SET hierarchical_codes = true WHERE project_id = $1", mine
    )
    await world.fill(
        "oe_design_role",
        project_id=mine,
        code="WBS",
        responsible_wbs_ids=json.dumps([A11, "a.1", "nowhere", ""]),
    )
    await world.fill("oe_finance_budget", project_id=mine, wbs_id=" a.1.1 ")


def tree_cases() -> list[Case]:
    added, changed, removed = (
        f"{verb} {NODE}" for verb in ("INSERT", "UPDATE", "DELETE")
    )
    german = {"Accept-Language": "de"}

    def write(
        name: str,
        method: str,
        path: str,
        body: Any,
        expect: int,
        leaves: dict[str, int],
        **how: Any,
    ) -> Case:
        if expect >= 400:
            how = {"by": "python", **how}
        return Case(
            f"wbs {name}",
            TREE + path,
            method=method,
            body=body,
            expect=expect,
            leaves=leaves,
            **how,
        )

    def create(name: str, body: Any, expect: int = 201, **how: Any) -> Case:
        leaves = {added: 1, AUDIT: 1} if expect == 201 else {}
        return write(name, "POST", "", body, expect, leaves, **how)

    def patch(
        name: str, node: str, body: Any, rows: int = 0, expect: int = 200, **how: Any
    ) -> Case:
        leaves = ({changed: rows} if rows else {}) | (
            {AUDIT: 1} if expect == 200 else {}
        )
        return write(name, "PATCH", "/" + node, body, expect, leaves, **how)

    def preview(name: str, node: str, code: str, expect: int = 200, **how: Any) -> Case:
        return write(
            name, "POST", f"/{node}/renumber-preview", {"code": code}, expect, {}, **how
        )

    def remove(
        name: str, node: str, rows: int = 0, expect: int = 204, **how: Any
    ) -> Case:
        leaves = {removed: rows, AUDIT: 1} if rows else {}
        return write(name, "DELETE", "/" + node, None, expect, leaves, **how)

    full = {
        "code": " A.7 ",
        "name": "Öffnungen",
        "parent_id": A,
        "kind": "system",
        "discipline": "ARC",
        "wbs_type": "scope",
        "sort_order": 3,
    }
    return [
        Case(
            "wbs tree",
            TREE,
            check=lambda body: (
                list(body["duplicates"]) and body["total"] == body["limit"]
            ),
        ),
        Case("wbs tree, German", TREE, headers=german),
        Case("wbs tree of another project of the caller", ROOT + "{shared}/wbs"),
        Case(
            "wbs tree of a foreign project",
            ROOT + "{foreign}/wbs",
            who="stranger",
            expect=404,
        ),
        Case(
            "wbs tree, a role without the permission",
            ROOT + "{shared}/wbs",
            who="nobody",
            expect=403,
        ),
        Case(
            "wbs references without a node",
            TREE + "/unresolved",
            check=lambda body: "nowhere" in [item["value"] for item in body["items"]],
        ),
        Case(
            "wbs references of a foreign project",
            ROOT + "{foreign}/wbs/unresolved",
            who="stranger",
            expect=404,
        ),
        create(
            "node with every field",
            full,
            check=lambda body: body["code"] == "A.7" and body["level"] == 1,
        ),
        create(
            "node with defaults",
            {"code": "N1"},
            check=lambda body: body["name"] == "N1",
        ),
        create(
            "node with nulls", {"code": "N2", "parent_id": None, "discipline": None}
        ),
        create("node with a code in use", {"code": "a"}, 409),
        create("node with a code in use, German", {"code": "a"}, 409, headers=german),
        create("node not under its parent", {"code": "X.1", "parent_id": A}, 422),
        create("node under a closed one", {"code": "04.9", "parent_id": SHUT}, 422),
        create(
            "node under another project", {"code": "06.1", "parent_id": ELSEWHERE}, 422
        ),
        create("node without a code", {}, 422),
        create("node with a blank code", {"code": "   "}, 422),
        create("node with a long code", {"code": "x" * 51}, 422),
        create("node of an unknown kind", {"code": "N3", "kind": "room"}, 422),
        create("node with an unknown field", {"code": "N3", "why": "x"}, 422),
        create("node as viewer", {"code": "N4"}, 403, who="viewer"),
        create("node from outside", {"code": "N4"}, 404, who="stranger", by="rust"),
        patch("node renamed", A, {"name": "Neu"}, 1),
        patch("node renumbered with all below", A, {"code": "K"}, 3),
        patch("node moved", LONE, {"parent_id": A, "code": "A.9"}, 1),
        patch("node moved to the top", A1, {"parent_id": None}, 2),
        patch("node of another kind", A, {"kind": "system", "discipline": "STR"}, 1),
        patch("node without a discipline", A, {"discipline": None}, 1),
        patch("node changed by nothing", A, {}),
        patch("node set as it is", A, {"name": "Bauteil A", "code": "A"}),
        write(
            "node renamed twice",
            "PATCH",
            "/" + A,
            {"name": "Neu"},
            200,
            {changed: 1, AUDIT: 2},
            again=200,
        ),
        write(
            "node renamed at once",
            "PATCH",
            "/" + A,
            {"name": "Neu"},
            200,
            {changed: 1, AUDIT: 2},
            together=2,
        ),
        patch("node to a code in use", A, {"code": "b"}, expect=409),
        patch(
            "node into its own branch",
            A,
            {"parent_id": A11, "code": "A.1.1.1"},
            expect=422,
        ),
        patch("node with no name", A, {"name": None}, expect=422),
        patch("unknown node changed", UNKNOWN, {"name": "x"}, expect=404),
        patch("node of another project changed", ELSEWHERE, {"name": "x"}, expect=404),
        patch("node changed as viewer", A, {"name": "x"}, expect=403, who="viewer"),
        preview(
            "renumbering shown",
            A,
            "K",
            check=lambda body: [step["new"] for step in body["items"]][-1] == "K.1.1",
        ),
        preview(
            "renumbering to the same code",
            A,
            "A",
            check=lambda body: body["items"] == [],
        ),
        preview("renumbering onto a used code", A, "B", 409),
        preview("renumbering an unknown node", UNKNOWN, "K", 404),
        preview("renumbering a node of another project", ELSEWHERE, "K", 404),
        preview("renumbering as viewer", A, "K", 404, who="viewer", by="rust"),
        remove("node removed", LONE, 1),
        remove("node removed with all below", DROPPED, 2),
        remove("node removed twice", LONE, 1, again=404),
        remove("node that is pointed at", A, expect=409),
        remove("node with a pointer below, German", A1, expect=409, headers=german),
        remove("unknown node removed", UNKNOWN, expect=404),
        remove("node of another project removed", ELSEWHERE, expect=404),
        remove("node removed as viewer", LONE, expect=403, who="viewer"),
        *(
            Case(f"options {kind}", OPTIONS + kind)
            for kind in (
                "wbs_nodes",
                "recipient_lists",
                "review_cycles",
                "authority_submissions",
                "contract_packages",
            )
        ),
        *(
            Case(f"options {kind}", OPTIONS + kind, by="python")
            for kind in ("contacts", "governance_gates", "forms")
        ),
        Case("options of an unknown kind", OPTIONS + "rooms", expect=400, by="python"),
        Case(
            "options of a foreign project",
            ROOT + "{foreign}/options/wbs_nodes",
            who="stranger",
            expect=404,
        ),
        Case(
            "options, a role without the permission",
            ROOT + "{shared}/options/wbs_nodes",
            who="nobody",
            expect=403,
        ),
    ]


BRANCH = PACKAGES + "wbs/{node_id}"
BODY |= {
    "POST " + PACKAGES + "wbs": {"code": "GEN-1"},
    "PATCH " + BRANCH: {"name": "x"},
    "POST " + BRANCH + "/renumber-preview": {"code": "GEN-2"},
}
# The preview is a read for every role of the project everybody is in.
BASE["POST " + BRANCH + "/renumber-preview"] = (
    PROJECT + "wbs/{node_id_shared}/renumber-preview"
)
RECORDS["GET " + PACKAGES + "options/{kind}"] = PACKAGES + "options/wbs_nodes"
CASES += tree_cases()


PARTS = {
    "project": "PRJ1",
    "originator": "ABC",
    "functional": "ZZ",
    "spatial": "01",
    "form": "DR",
    "discipline": "A",
}
MOVED = "d5c10000-0000-4000-8023-000000000001"


async def numbered(world: World) -> None:
    """A drawing of an earlier scheme in a project of its own cases, and a role that may originate it."""
    mine = world.projects["mine"]
    container = await world.fill(
        "oe_cde_container", project_id=mine, container_code="OLD-7", originator_code="ABC",
        functional_breakdown="ZZ", spatial_breakdown="01", form_code="DR", discipline_code="A",
        cde_state="wip", metadata=json.dumps({"kept": "ü"}),
    )  # fmt: skip
    await world.fill(
        DRAWING, id=MOVED, project_id=mine, container_id=container, legacy_scheme=True, aliases="[]",
        title="Alt", sheet_size="A1",
    )  # fmt: skip


def numbering_cases() -> list[Case]:
    base = ROOT + "{mine}/numbering/"
    full = {"fields": PARTS}

    def ask(
        name: str, path: str, body: Any = None, expect: int = 200, **how: Any
    ) -> Case:
        how = {"leaves": {}, **how}
        return Case(
            f"numbering {name}",
            base + path,
            method="POST",
            body=body,
            expect=expect,
            **how,
        )

    def valid(expected: bool) -> object:
        return lambda body: body["valid"] is expected

    apply = {"mapping": {MOVED: "PRJ1-ABC-ZZ-01-DR-A-0009"}}
    return [
        ask(
            "preview",
            "preview",
            full,
            check=lambda body: body["number"] == "PRJ1-ABC-ZZ-01-DR-A-0001",
        ),
        ask(
            "preview with nothing",
            "preview",
            {},
            check=lambda body: "originator" in body["missing"],
        ),
        ask(
            "preview in lower case",
            "preview",
            {"fields": {**PARTS, "discipline": "a"}, "phase_code": "P1"},
        ),
        ask("preview without a setup", "preview", full, 404, before=gone),
        ask(
            "preview without a setup, German",
            "preview",
            full,
            404,
            headers={"Accept-Language": "de"},
        ),
        ask("preview with an unknown field", "preview", {"why": "x"}, 422, by="python"),
        ask(
            "allocation",
            "allocate",
            full,
            leaves={"INSERT oe_design_number_counter": 1},
            check=lambda body: body["parts"]["number"] == "0001",
        ),
        ask("allocation twice", "allocate", full, leaves=None, again=200),
        ask("allocation with fields missing", "allocate", {}, 422, by="python"),
        ask(
            "of a good number",
            "validate",
            {"number": "PRJ1-ABC-ZZ-01-DR-A-0001"},
            check=valid(True),
        ),
        ask(
            "of a number in lower case",
            "validate",
            {"number": "prj1-abc-zz-01-dr-a-0001"},
            check=valid(False),
        ),
        ask(
            "of a number with a status",
            "validate",
            {"number": "PRJ1-ABC-ZZ-S2-DR-A-0001"},
            check=valid(False),
        ),
        ask(
            "of a number that is too short",
            "validate",
            {"number": "PRJ1-ABC-0001"},
            check=valid(False),
        ),
        ask("of no number", "validate", {}, 422, by="python"),
        ask("of the register", "bulk-validate", check=lambda body: body["total"] >= 2),
        ask(
            "of the register as viewer",
            "bulk-validate",
            expect=404,
            who="viewer",
            by="rust",
        ),
        ask(
            "proposed again", "renumber-preview", check=lambda body: body["total"] == 1
        ),
        ask(
            "applied",
            "renumber-apply",
            apply,
            leaves=None,
            check=lambda body: body["items"][0]["old"] == "OLD-7",
        ),
        ask(
            "applied to nothing new",
            "renumber-apply",
            {"mapping": {MOVED: "OLD-7"}},
            leaves={"INSERT oe_activity_log": 1},
        ),
        ask(
            "applied with a bad number",
            "renumber-apply",
            {"mapping": {MOVED: "x"}},
            422,
            by="python",
        ),
        ask(
            "applied to an unknown drawing",
            "renumber-apply",
            {"mapping": {UNKNOWN: "x"}},
            404,
            by="python",
        ),
        ask("applied to nothing", "renumber-apply", {"mapping": {}}, 422, by="python"),
    ]


NUMBERING = REGISTERS + "numbering/"
BODY |= {
    "POST " + NUMBERING + "preview": {"fields": PARTS},
    "POST " + NUMBERING + "allocate": {"fields": PARTS},
    "POST " + NUMBERING + "validate": {"number": "PRJ1-ABC-ZZ-01-DR-A-0001"},
    "POST " + NUMBERING + "renumber-apply": {
        "mapping": {MOVED: "PRJ1-ABC-ZZ-01-DR-A-0009"}
    },
}
CASES += numbering_cases()


# Expected sheets and completeness.

SHEETS, REV, REV_LOW, PACK, LOW, SPARE = (
    f"d5c10000-0000-4000-8024-{at:012d}" for at in range(1, 7)
)
S1, S2, S3, FREE = (f"d5c10000-0000-4000-8025-{at:012d}" for at in range(1, 5))
SHEET = "oe_design_expected_sheet"


def verdict(
    state: str, expected: int = 0, present: int = 0, ok: int = 0, **lists: Any
) -> dict[str, Any]:
    """A cached verdict as Python writes it."""
    out = {
        "state": state,
        "derived": False,
        "expected": expected,
        "present": present,
        "ok": ok,
    }
    out |= {
        name: lists.get(name, [])
        for name in ("missing", "wrong_status", "late", "extras")
    }
    out["derived"] = lists.get("derived", False)
    joined = [",".join(out[name]) for name in ("missing", "wrong_status", "extras")]
    return out | {"signature": "|".join([state, str(expected), str(present), *joined])}


async def delivery(world: World) -> None:
    """A package of three sheets in `mine` with two drawings, and a package with one sheet in every project."""
    mine = world.projects["mine"]
    await world.fill(
        DELIVERABLE, id=PACK, project_id=mine, code="DL-SH", title="Pläne", discipline_code="QS",
        required=True, planned_count=3, required_for="[]",
    )  # fmt: skip
    for container, revision, code, suitability in (
        (LOW, REV_LOW, "QS-002", "S1"),
        (SPARE, REV, "QS-001", "S4"),
    ):
        await world.fill(
            "oe_cde_container", id=container, project_id=mine, container_code=code, title=f"Plan {code}",
            discipline_code="QS", cde_state="published", suitability_code=suitability,
            current_revision_id=revision,
        )  # fmt: skip
        await world.fill(
            "oe_cde_revision", id=revision, container_id=container, revision_code="P01"
        )
        await world.fill(
            DRAWING,
            project_id=mine,
            deliverable_id=PACK,
            container_id=container,
            aliases="[]",
        )
    await world.fill(
        "oe_cde_container", id=FREE, project_id=mine, container_code="FREE-1"
    )
    for ident, code, due, order in (
        (S1, "001", None, 1),
        (S2, "002", "2020-01-01", 2),
        (S3, "003", "2099-01-01", 3),
    ):
        await world.fill(
            SHEET, id=ident, project_id=mine, deliverable_id=PACK, code=code, due_date=due,
            sort_order=order, required=True,
        )  # fmt: skip
    for name in ("shared", "own", "company", "foreign", "archived", "mine"):
        project = world.projects[name]
        package = await world.fill(
            DELIVERABLE, project_id=project, code="D-SH", required_for="[]"
        )
        world.objects[f"sid_{name}"] = await world.fill(
            SHEET,
            project_id=project,
            deliverable_id=package,
            code="001",
            required=True,
            sort_order=1,
        )
        world.objects[f"rel_{name}"] = await world.fill(
            "oe_design_release", project_id=project, code="R-1", status="draft", approval_status="none",
            purpose="for_information",
            revision_ids=json.dumps([REV] if name == "mine" else []), transmittal_ids="[]", issue_plan="[]",
        )  # fmt: skip
    # Who gets the drawings of `mine`: a role all of them, a list only published ones.
    for key, value, lowest in (
        ("recipient_role_id", "{role}", None),
        ("recipient_list_id", SHEETS, "A1"),
    ):
        await world.fill(
            RULE, project_id=mine, discipline_codes=json.dumps(["QS"]), form_codes="[]", phase_codes="[]",
            wbs_node_ids="[]", purpose="", format="pdf", active=True, min_suitability=lowest,
            **{key: world.objects["role_id_mine"] if value == "{role}" else value},
        )  # fmt: skip


async def judged(world: World) -> None:
    """Every package holds the verdict and the state Python would compute, so that a read changes nothing."""
    rows = await world.db.fetch(
        f"SELECT d.id::text AS id, d.waived, d.required, d.planned_count, "
        f"ARRAY(SELECT s.code FROM {SHEET} s WHERE s.deliverable_id = d.id AND s.required ORDER BY s.code) AS codes, "
        f"EXISTS (SELECT 1 FROM {SHEET} s WHERE s.deliverable_id = d.id) AS listed FROM {DELIVERABLE} d"
    )
    for row in rows:
        planned = row["planned_count"] if row["required"] else 0
        codes, state = list(row["codes"]), "not_started"
        if row["waived"]:
            summary, state = verdict("waived"), "waived"
        elif row["id"] == PACK:
            summary, state = (
                verdict(
                    "incomplete",
                    3,
                    2,
                    1,
                    missing=["003"],
                    wrong_status=["002"],
                    late=["002"],
                ),
                "in_progress",
            )
        elif row["listed"]:
            summary = verdict(
                "incomplete" if codes else "complete", len(codes), missing=codes
            )
        elif planned > 0:
            summary = verdict("incomplete", planned, derived=True)
        else:
            summary = verdict("no_plan")
        await world.db.execute(
            f"UPDATE {DELIVERABLE} SET status = $2, completeness_state = $3, completeness = $4 WHERE id = $1",
            row["id"], state, summary["state"], json.dumps(summary),
        )  # fmt: skip


async def unjudged(world: World) -> None:
    await world.db.execute(
        f"UPDATE {DELIVERABLE} SET completeness = '{{}}' WHERE id = $1", PACK
    )


def sheet_cases() -> list[Case]:
    base = ROOT + "{mine}/"
    sheets, one = base + f"deliverables/{PACK}/sheets", base + "sheets/"
    package = base + f"deliverables/{PACK}"
    gate = base + "completeness/gate"
    new, edited, dropped = (
        f"{verb} {SHEET}" for verb in ("INSERT", "UPDATE", "DELETE")
    )
    judged_again, audit = f"UPDATE {DELIVERABLE}", "INSERT oe_activity_log"
    german = {"Accept-Language": "de"}

    def ask(
        name: str,
        method: str,
        path: str,
        body: Any = None,
        expect: int = 200,
        **how: Any,
    ) -> Case:
        how = {"leaves": {}, **how}
        return Case(
            f"sheets {name}", path, method=method, body=body, expect=expect, **how
        )

    def refusal(name: str, method: str, path: str, body: Any, expect: int) -> Case:
        return ask(name, method, path, body, expect, by="python")

    def short(body: Any) -> bool:
        return [row["code"] for row in body["incomplete"]] == ["DL-SH"] and body[
            "incomplete"
        ][0]["missing"] == ["003"]

    return [
        ask(
            "packages",
            "GET",
            base + "deliverables",
            check=lambda body: body["total"] >= 3,
        ),
        ask(
            "packages of no phase",
            "GET",
            base + "deliverables?phase_code=NONE",
            check=lambda b: b["total"] == 0,
        ),
        ask(
            "overview",
            "GET",
            base + "completeness",
            check=lambda body: body["totals"]["late_sheets"] == 1,
        ),
        ask("overview, German", "GET", base + "completeness", headers=german),
        ask(
            "overview with a verdict to write",
            "GET",
            base + "completeness",
            before=unjudged,
            by="python",
            leaves=None,
        ),
        ask(
            "of a package",
            "GET",
            sheets,
            check=lambda body: body["verdict"]["wrong_status"] == ["002"],
        ),
        ask(
            "of an unknown package",
            "GET",
            base + f"deliverables/{UNKNOWN}/sheets",
            expect=404,
        ),
        ask(
            "of an unknown package, German",
            "GET",
            base + f"deliverables/{UNKNOWN}/sheets",
            expect=404,
            headers=german,
        ),
        ask(
            "of a release",
            "GET",
            base + "releases/{rel_mine}/completeness",
            check=short,
        ),
        ask(
            "of an unknown release",
            "GET",
            base + f"releases/{UNKNOWN}/completeness",
            expect=404,
        ),
        ask("gate of a revision", "POST", gate, {"revision_ids": [REV]}, check=short),
        ask(
            "gate of nothing",
            "POST",
            gate,
            {},
            check=lambda body: body["packages"] == [],
        ),
        ask("gate of an unknown revision", "POST", gate, {"revision_ids": [UNKNOWN]}),
        refusal("gate of a wrong id", "POST", gate, {"revision_ids": ["x"]}, 422),
        ask(
            "added",
            "POST",
            sheets,
            {"code": "004", "due_date": "2030-01-31"},
            201,
            leaves={new: 1, judged_again: 1, audit: 1},
            check=lambda body: body["sort_order"] == 4,
        ),
        ask(
            "added with a pinned container",
            "POST",
            sheets,
            {
                "code": "X-9",
                "container_id": FREE,
                "required": False,
                "required_suitability": "A1",
            },
            201,
            leaves={new: 1, audit: 1},
        ),
        refusal("added twice", "POST", sheets, {"code": "1"}, 409),
        refusal("added without a code", "POST", sheets, {"title": "x"}, 422),
        refusal(
            "added with an unknown container",
            "POST",
            sheets,
            {"code": "8", "container_id": UNKNOWN},
            404,
        ),
        refusal(
            "added with a bad date",
            "POST",
            sheets,
            {"code": "8", "due_date": "soon"},
            422,
        ),
        ask(
            "added to an unknown package",
            "POST",
            base + f"deliverables/{UNKNOWN}/sheets",
            {"code": "8"},
            404,
        ),
        ask(
            "renamed",
            "PATCH",
            one + S3,
            {"title": " Schnitt "},
            leaves={edited: 1, audit: 1},
            check=lambda body: body["title"] == "Schnitt",
        ),
        ask(
            "made optional",
            "PATCH",
            one + S3,
            {"required": False},
            leaves={edited: 1, judged_again: 1, audit: 1},
        ),
        ask("changed in nothing", "PATCH", one + S3, {}, leaves={audit: 1}),
        refusal("renumbered onto another", "PATCH", one + S3, {"code": "02"}, 409),
        refusal("with a title of null", "PATCH", one + S3, {"title": None}, 422),
        ask("of an unknown sheet changed", "PATCH", one + UNKNOWN, {"title": "x"}, 404),
        ask(
            "removed",
            "DELETE",
            one + S3,
            None,
            204,
            leaves={dropped: 1, judged_again: 1, audit: 1},
        ),
        ask("of an unknown sheet removed", "DELETE", one + UNKNOWN, None, 404),
        ask(
            "generated",
            "POST",
            sheets + "/generate",
            {"end": 4, "title_template": "Blatt {n} ({code})"},
            leaves={new: 1, judged_again: 1, audit: 1},
            check=lambda body: body["created"] == 1,
        ),
        ask(
            "generated from the count",
            "POST",
            sheets + "/generate",
            {"from_planned_count": True},
            leaves={audit: 1},
            check=lambda body: body["created"] == 0,
        ),
        refusal("generated without an end", "POST", sheets + "/generate", {}, 422),
        refusal(
            "generated backwards",
            "POST",
            sheets + "/generate",
            {"start": 5, "end": 4},
            422,
        ),
        ask(
            "package renamed",
            "PATCH",
            package,
            {"title": "Neu"},
            leaves={judged_again: 1, audit: 1},
            check=lambda body: (
                body["state"] == "in_progress" and body["can"]["waive"]["allowed"]
            ),
        ),
        ask(
            "package waived",
            "PATCH",
            package,
            {"waived": True, "waived_rationale": "not needed any more"},
            leaves={judged_again: 1, audit: 1},
            check=lambda body: body["completeness_state"] == "waived",
        ),
        ask(
            "package planned smaller",
            "PATCH",
            package,
            {"planned_count": 2, "planned_count_rationale": "one sheet was merged"},
            leaves={judged_again: 1, audit: 1},
        ),
        refusal(
            "package planned smaller without a reason",
            "PATCH",
            package,
            {"planned_count": 2},
            422,
        ),
        refusal(
            "package waived without a reason", "PATCH", package, {"waived": True}, 422
        ),
        refusal(
            "package of an unknown role", "PATCH", package, {"role_id": UNKNOWN}, 404
        ),
        ask(
            "package unknown",
            "PATCH",
            base + f"deliverables/{UNKNOWN}",
            {"title": "x"},
            404,
        ),
    ]


BODY |= {
    "PATCH " + REGISTERS + "deliverables/{did}": {"title": "x"},
    "POST " + REGISTERS + "deliverables/{did}/sheets": {"code": "007"},
    "PATCH " + REGISTERS + "sheets/{sid}": {"title": "x"},
    "POST " + REGISTERS + "deliverables/{did}/sheets/generate": {"end": 2},
    "POST " + REGISTERS + "completeness/gate": {},
}
RECORDS["GET " + REGISTERS + "releases/{rid}/completeness"] = (
    REGISTERS + "releases/{rel}/completeness"
)
CASES += sheet_cases()


# Releases.


def release_cases() -> list[Case]:
    base = ROOT + "{mine}/releases"
    one = base + "/{rel_mine}"
    new, edited = "INSERT oe_design_release", "UPDATE oe_design_release"
    audit = "INSERT oe_activity_log"

    def ask(
        name: str,
        method: str,
        path: str,
        body: Any = None,
        expect: int = 200,
        **how: Any,
    ) -> Case:
        how = {"leaves": {}, **how}
        return Case(
            f"releases {name}", path, method=method, body=body, expect=expect, **how
        )

    def refusal(
        name: str, method: str, path: str, body: Any, expect: int, **how: Any
    ) -> Case:
        return ask(name, method, path, body, expect, by="python", **how)

    def ready(reason: str | None) -> object:
        return lambda body: (
            body["items"][0]["can"]["transitions"]["ready"]["reason"] == reason
        )

    return [
        ask("listed", "GET", base, check=ready(None)),
        ask("listed for a viewer", "GET", base, who="viewer", expect=404, by="rust"),
        ask(
            "listed with four eyes and no route",
            "GET",
            base,
            before=setting("four_eyes_release", True),
            check=ready("no_approval_route"),
        ),
        ask(
            "listed with a blocking gate",
            "GET",
            base,
            before=setting("completeness_gate", "block"),
            check=ready("package_incomplete"),
        ),
        ask(
            "listed with the gate off",
            "GET",
            base,
            before=setting("completeness_gate", "off"),
            check=ready(None),
        ),
        refusal(
            "listed with a verdict to write",
            "GET",
            base,
            None,
            200,
            before=unjudged,
            leaves=None,
        ),
        ask(
            "previewed", "GET", one + "/preview", check=lambda body: body["total"] == 2
        ),
        ask("previewed unknown", "GET", base + f"/{UNKNOWN}/preview", expect=404),
        refusal(
            "previewed with a revision of yesterday",
            "GET",
            one + "/preview",
            None,
            422,
            before=moved_on,
        ),
        ask(
            "drafted",
            "POST",
            base,
            {"revision_ids": [REV_LOW, REV, REV_LOW], "purpose": "for_review"},
            201,
            leaves={new: 1, audit: 1},
            check=lambda body: (
                body["code"] == "REL-002" and body["revision_ids"] == [REV, REV_LOW]
            ),
        ),
        ask(
            "drafted with nothing",
            "POST",
            base,
            {},
            201,
            leaves={new: 1, audit: 1},
            check=lambda body: body["title"] == body["code"],
        ),
        ask(
            "drafted with its own code",
            "POST",
            base,
            {"code": "IFC.01", "title": " Rohbau "},
            201,
            leaves={new: 1, audit: 1},
            check=lambda body: body["title"] == "Rohbau",
        ),
        refusal("drafted with a taken code", "POST", base, {"code": "R-1"}, 409),
        refusal(
            "drafted with an unknown revision",
            "POST",
            base,
            {"revision_ids": [UNKNOWN]},
            404,
        ),
        refusal("drafted for nothing known", "POST", base, {"purpose": "for_fun"}, 422),
        ask(
            "renamed",
            "PATCH",
            one,
            {"title": "Neu"},
            leaves={edited: 1, audit: 1},
            check=lambda body: body["title"] == "Neu",
        ),
        ask(
            "filled again",
            "PATCH",
            one,
            {"revision_ids": [REV], "purpose": "for_construction"},
            leaves={edited: 1, audit: 1},
            check=lambda body: (
                body["can"]["transitions"]["ready"]["reason"]
                == "release_needs_published"
            ),
        ),
        ask("changed in nothing", "PATCH", one, {}, leaves={audit: 1}),
        ask("unknown changed", "PATCH", base + f"/{UNKNOWN}", {"title": "x"}, 404),
        refusal(
            "changed when ready", "PATCH", one, {"title": "x"}, 409, before=made_ready
        ),
        refusal("changed to no purpose", "PATCH", one, {"purpose": None}, 422),
    ]


def setting(column: str, value: object) -> object:
    async def change(world: World) -> None:
        await world.db.execute(
            f"UPDATE {SETUP} SET {column} = $2 WHERE project_id = $1",
            world.projects["mine"],
            value,
        )

    return change


async def moved_on(world: World) -> None:
    await world.db.execute(
        "UPDATE oe_cde_container SET current_revision_id = NULL WHERE id = $1", SPARE
    )


async def made_ready(world: World) -> None:
    await world.db.execute(
        "UPDATE oe_design_release SET status = 'ready' WHERE project_id = $1",
        world.projects["mine"],
    )


BODY |= {
    "POST " + REGISTERS + "releases": {},
    "PATCH " + REGISTERS + "releases/{rid}": {"title": "x"},
}
RECORDS |= {
    "PATCH " + REGISTERS + "releases/{rid}": REGISTERS + "releases/{rel}",
    "GET " + REGISTERS + "releases/{rid}/preview": REGISTERS + "releases/{rel}/preview",
}
CASES += release_cases()


# Sending a point or a release through its approval route.


async def with_release_route(world: World) -> None:
    await setting("four_eyes_release", True)(world)
    await route(world, RELEASE_ROUTE, "design_release", "mine")


async def without_point_routes(world: World) -> None:
    await world.db.execute(
        "UPDATE oe_approval_routes_route SET is_active = false WHERE target_kind LIKE 'design_%'"
    )


def approval_cases() -> list[Case]:
    points, releases = PROJECT + "approval-points/", ROOT + "{mine}/releases/"
    one = releases + "{rel_mine}/transition"
    point, release = "UPDATE oe_design_approval_point", "UPDATE oe_design_release"
    instance, audit = "INSERT oe_approval_routes_instance", "INSERT oe_activity_log"

    def ask(
        name: str, path: str, body: Any = None, expect: int = 200, **how: Any
    ) -> Case:
        how = {"leaves": {}, **how}
        return Case(
            f"approval {name}", path, method="POST", body=body, expect=expect, **how
        )

    def refusal(name: str, path: str, body: Any, expect: int, **how: Any) -> Case:
        return ask(name, path, body, expect, by="python", **how)

    return [
        ask(
            "of an open point",
            points + "{ap_open}/submit",
            leaves={point: 1, instance: 1, audit: 2},
            check=lambda body: body["state"] == "in_review",
        ),
        ask(
            "of a rejected point",
            points + "{ap_rejected}/submit",
            leaves={point: 1, instance: 1, audit: 3},
        ),
        refusal("of an approved point", points + "{ap_done}/submit", None, 409),
        refusal("of an unknown point", points + f"{UNKNOWN}/submit", None, 404),
        refusal(
            "of a point without a route",
            points + "{ap_open}/submit",
            None,
            422,
            before=without_point_routes,
        ),
        ask(
            "of a release",
            one,
            {"target": "ready"},
            leaves={release: 1, audit: 1},
            check=lambda body: (
                body["state"] == "ready" and body["approval_status"] == "none"
            ),
        ),
        ask(
            "of a release with four eyes",
            one,
            {"target": "ready"},
            before=with_release_route,
            leaves={release: 1, instance: 1, audit: 2},
            check=lambda body: body["approval_status"] == "pending",
        ),
        ask(
            "of a release with a verdict to write",
            one,
            {"target": "ready"},
            before=unjudged,
            leaves={release: 1, f"UPDATE {DELIVERABLE}": 1, audit: 1},
        ),
        refusal(
            "of a release without a route",
            one,
            {"target": "ready"},
            422,
            before=setting("four_eyes_release", True),
        ),
        refusal(
            "of a release with a short package",
            one,
            {"target": "ready"},
            422,
            before=setting("completeness_gate", "block"),
        ),
        ask(
            "cancelled",
            one,
            {"target": "cancelled", "rationale": "not needed"},
            leaves={release: 1, audit: 1},
        ),
        ask(
            "taken back",
            one,
            {"target": "draft"},
            before=made_ready,
            leaves={release: 1, audit: 1},
        ),
        refusal("issued by a move", one, {"target": "issued"}, 409),
        refusal(
            "of an empty release",
            PROJECT + "releases/{rel_shared}/transition",
            {"target": "ready"},
            422,
        ),
        refusal("without a target", one, {}, 422),
        ask(
            "of an unknown release",
            releases + f"{UNKNOWN}/transition",
            {"target": "ready"},
            404,
        ),
    ]


BODY |= {"POST " + REGISTERS + "releases/{rid}/transition": {"target": "cancelled"}}
RECORDS |= {
    "POST " + REGISTERS + "releases/{rid}/transition": REGISTERS
    + "releases/{rel}/transition"
}
CASES += approval_cases()
