"""CDE: containers with their revisions and audit trail, organisations, readiness and reference data."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import shipped
from kit import Case, World

TABLES = [
    "oe_transmittals_item",
    "oe_transmittals_transmittal",
    "oe_cde_state_transition",
    "oe_cde_revision",
    "oe_cde_container",
    "oe_cde_project_org",
    "oe_cde_naming_rule",
    "oe_cde_settings",
]
ROOT = "/api/v1/cde/"
LIST = ROOT + "containers/"
ORGS = ROOT + "organisations/"
SHARED = "?project_id={shared}"
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
ID = "cde00000-0000-4000-8000-{:012d}"
A_WIP, B_WIP, B_SHARED, FREE_WIP, GONE_WIP, ARCHIVED, C_WIP, FOREIGN, OWN = (ID.format(i) for i in range(1, 10))
A_REV, B_REV, FOREIGN_REV, SHARED_REV = (ID.format(i) for i in (101, 102, 103, 106))
UNKNOWN = ID.format(999)

_MANY = """
    INSERT INTO oe_cde_container (id, created_at, updated_at, project_id, container_code, cde_state, title,
                                  discipline_code, metadata)
    SELECT gen_random_uuid()::text, $1::timestamptz, $1, $2, 'Z-' || lpad(i::text, 6, '0'), 'shared',
           'compare ' || i, CASE WHEN i % 3 = 0 THEN 'AR' WHEN i % 3 = 1 THEN 'ST' END, '{}'
      FROM generate_series(1, $3::int) AS i"""


async def seed(world: World) -> None:
    people, projects = world.people, world.projects
    for project in ("shared", "own", "company", "foreign", "archived"):
        gate = {"go_live_gate_enabled": True, "min_readiness_level": "forming"} if project == "company" else {}
        if project == "shared":
            gate = {"go_live_gate_enabled": False}
        await world.add("oe_cde_settings", project_id=projects[project], role_assignments="{}", **gate)

    async def org(
        number: int, code: str, members: dict[str, str] | None, project: str = "shared", **values: Any
    ) -> str:
        team = None
        if members is not None:
            team = await world.add(
                "oe_teams_team", project_id=projects[project], name=f"cde {code} {project}", metadata="{}"
            )
            for who, role in members.items():
                await world.add("oe_teams_membership", team_id=team, user_id=people[who], role=role)
        row = {"name": f"Organisation {code}", "role": "appointed_party", "status": "active", **values}
        return await world.add(
            "oe_cde_project_org",
            id=ID.format(200 + number),
            project_id=projects[project],
            code=code,
            team_id=team,
            **row,
        )

    # Only people of the shared project's team: a membership elsewhere would open that project to them.
    a = await org(1, "AAA", {"ann": "lead"}, role="lead_appointed_party")
    b = await org(2, "BBB", {"viewer": "member"}, contact_id=ID.format(500), invited_by=people["ben"])
    c = await org(3, "CCC", {"manager": "lead"}, status="invited", name="Büro Süd «Ü»")
    d = await org(4, "DDD", {"estimator": "member"}, status="removed", role="appointing_party")
    await org(5, "EEE", None, lead_user_id=people["site_inspector"], role="appointing_party")
    mine = await org(6, "OWN", None, project="own")

    async def container(at: int, key: str, code: str, state: str, project: str = "shared", **values: Any) -> str:
        row = {
            "id": key,
            "project_id": projects[project],
            "container_code": code,
            "cde_state": state,
            "title": f"container {code}",
            "created_at": START + timedelta(minutes=at, microseconds=at % 3 * 1200),
            **values,
        }
        return await world.add("oe_cde_container", **row)

    await container(
        1,
        A_WIP,
        "A-001",
        "wip",
        owner_org_id=a,
        originator_code="AAA",
        functional_breakdown="ZZ",
        spatial_breakdown="XX",
        form_code="DR",
        discipline_code="AR",
        sequence_number="0001",
        classification_system="uniclass",
        classification_code="Pr_20",
        suitability_code="S0",
        current_revision_id=A_REV,
        title="Grundriss Süd «EG»",
        description='Смета "quoted"\n',
        security_classification="internal",
        created_by=people["ann"],
        metadata=json.dumps({"b": 1, "a": {"z": None, "ä": [True]}}),
    )
    await container(2, B_WIP, "B-001", "wip", owner_org_id=b, discipline_code="ST", current_revision_id=B_REV)
    await container(3, B_SHARED, "B-002", "shared", owner_org_id=b, discipline_code="other")
    await container(4, FREE_WIP, "F-001", "wip")
    await container(5, GONE_WIP, "D-001", "wip", owner_org_id=d)
    await container(6, ARCHIVED, "X-001", "archived", suitability_code="AR", discipline_code="")
    await container(7, C_WIP, "C-001", "wip", owner_org_id=c)
    await container(8, FOREIGN, "O-001", "published", project="foreign")
    await container(9, OWN, "M-001", "wip", project="own", owner_org_id=mine)
    await world.db.execute(_MANY, START, projects["shared"], min(world.scale, 5000))

    async def revision(key: str, parent: str, number: int, **values: Any) -> str:
        row = {
            "id": key,
            "container_id": parent,
            "revision_code": f"P{number:02}",
            "revision_number": number,
            "is_preliminary": True,
            "file_name": f"plan-{number}.pdf",
            "status": "draft",
            "created_at": START + timedelta(hours=number),
            **values,
        }
        return await world.add("oe_cde_revision", **row)

    await revision(
        A_REV,
        A_WIP,
        3,
        revision_code="C01",
        is_preliminary=False,
        content_hash="ab" * 32,
        file_size="12345",
        mime_type="application/pdf",
        storage_key="cde/a.pdf",
        status="approved",
        approved_by=people["ben"],
        change_summary="Türen geändert",
        document_id=ID.format(600),
        created_by=people["ann"],
        metadata=json.dumps({"z": 1, "a": "x"}),
    )
    first = await revision(ID.format(104), A_WIP, 1)
    await revision(ID.format(105), A_WIP, 2)
    await revision(B_REV, B_WIP, 1)
    await revision(FOREIGN_REV, FOREIGN, 1)
    await revision(SHARED_REV, B_SHARED, 1)

    for parent, states, signature in ((A_WIP, ("shared", "wip"), "B. Signer"), (B_WIP, ("shared", "wip"), None)):
        previous = "wip"
        for minute, state in enumerate(states):
            await world.add(
                "oe_cde_state_transition",
                container_id=parent,
                from_state=previous,
                to_state=state,
                gate_code="A" if minute == 0 else None,
                user_id=people["ann"],
                user_role="manager",
                reason="Prüfung" if minute else None,
                signature=signature if minute == 0 else None,
                transitioned_at=START + timedelta(days=minute, microseconds=minute * 500),
            )
            previous = state

    for number, (revision_id, issued) in enumerate(((A_REV, "2026-05-07"), (first, None), (B_REV, None)), start=1):
        transmittal = await world.add(
            "oe_transmittals_transmittal",
            project_id=projects["shared"],
            transmittal_number=f"TR-{number:03}",
            subject=f"Versand {number}",
            purpose_code="for_information",
            issued_date=issued,
            status="issued" if issued else "draft",
            is_locked=False,
            metadata="{}",
            created_at=START + timedelta(days=number),
        )
        await world.add("oe_transmittals_item", transmittal_id=transmittal, revision_id=revision_id, item_number=1)


def codes(*wanted: str):  # noqa: ANN201
    """The containers in the list, without the many of the bulk."""
    return lambda body: [c["container_code"] for c in body if not c["container_code"].startswith("Z-")] == list(wanted)


def orgs(*wanted: str, managed: str = ""):  # noqa: ANN201
    return lambda body: (
        [o["code"] for o in body["items"]] == list(wanted)
        and " ".join(o["code"] for o in body["items"] if o["can_manage_members"]) == managed
    )


def mine(code: str | None, bypass: bool, manages: bool):  # noqa: ANN201
    return lambda body: (
        (
            (body["organisation"] or {}).get("code"),
            body["bypass"],
            body["can_manage"],
        )
        == (code, bypass, manages)
    )


async def masked(world: World) -> None:
    """A naming mask of the own project: Python reads it to warn about the codes."""
    await world.add(
        "oe_cde_naming_rule",
        project_id=world.projects["own"],
        scope_key="project",
        mode="warn",
        preset_id="custom",
        scheme=json.dumps({"fields": [{"code": "originator", "code_list": "free"}]}),
    )


SETUP = ROOT + "settings/"
SETUP_BARE = ROOT + "settings"
FOLDER = "cde00000-0000-4000-8000-000000000999"
MASK = ROOT + "naming/folders/" + FOLDER
BODY = {SETUP: {"setup_step": 2}, SETUP_BARE: {"setup_step": 2}}
QUERY = {"DELETE " + ROOT + "naming/folders/{folder_id}": SHARED}


async def no_mask(world: World) -> None:
    await world.db.execute("DELETE FROM oe_cde_naming_rule WHERE scope_key = $1", FOLDER)


async def folder_mask(world: World) -> None:
    """A mask of one folder of the shared project. One that a refused removal has left goes first."""
    await no_mask(world)
    await world.add(
        "oe_cde_naming_rule",
        project_id=world.projects["shared"],
        scope_key=FOLDER,
        mode="warn",
        preset_id="custom",
    )


def save(what: str, body: Any, expect: int = 200, path: str = SETUP, project: str = SHARED, **how: Any) -> Case:
    how.setdefault("leaves", {"UPDATE oe_cde_settings": 1} if expect == 200 else {})
    return Case(what, path + project, method="PATCH", expect=expect, body=body, **how)


def unmask(what: str, expect: int = 204, **how: Any) -> Case:
    how.setdefault("who", "manager")
    return Case(what, MASK + SHARED, method="DELETE", expect=expect, **how)




def unmasked(times: int = 1, removed: int = 1, updates: int = 1) -> dict[str, int]:
    """What removals leave. Each is noted and told, also when there was no mask."""
    rows = {"DELETE oe_cde_naming_rule": removed, "UPDATE oe_integrations_delivery": updates}
    return {kind: count for kind, count in rows.items() if count} | {
        "INSERT oe_activity_log": times,
        "INSERT oe_integrations_delivery": times,
    }


WRITES = [
    save("a step saved", {"setup_step": 3}, check=lambda body: body["setup_step"] == 3),
    save("a step saved without the slash", {"setup_step": 3}, path=SETUP_BARE),
    save(
        "every field of the setup",
        {
            "naming_convention": "  ISO 19650  ",
            "suitability_set": "uk",
            "review_preset_key": "two_step",
            "go_live_gate_enabled": True,
            "min_readiness_level": "operational",
            "setup_completed": True,
            "setup_step": 20,
        },
        check=lambda body: body["naming_convention"] == "ISO 19650" and body["role_assignments"] == {},
    ),
    save("nothing of the setup", {}, leaves={}),
    save("the setup as it is", {"setup_step": 0, "review_preset_key": None}, leaves={}),
    save("an unknown level", {"min_readiness_level": "nothing"}, 422, by="python"),
    save("a step too far", {"setup_step": 21}, 422, by="python"),
    save("a role map", {"role_assignments": {}}, by="python", leaves={}),
    save("a step that is null", {"setup_step": None}, 0, by="python"),
    save("the setup of someone else", {}, 404, project="?project_id={foreign}", who="stranger"),
    save("the setup saved twice", {"setup_step": 4}, again=200),
    save("the setup saved four times at once", {"setup_step": 4}, together=4),
    unmask("a folder mask removed", before=folder_mask, leaves=unmasked()),
    unmask("a folder without a mask", before=no_mask, leaves=unmasked(removed=0)),
    unmask("a folder mask removed by who may not", 403, who="ann", before=folder_mask, leaves={}),
    unmask("a folder mask removed twice", before=folder_mask, again=204, leaves=unmasked(2, updates=2)),
    unmask("a folder mask removed four times at once", before=folder_mask, together=4, leaves=unmasked(4, updates=0)),
]

PAGE = LIST + SHARED + "&limit=10"
NOT_FOUND = {"expect": 404}
EMPTY = [
    Case("no containers", LIST + SHARED, check=lambda body: body == []),
    Case("no figures", ROOT + "stats/" + SHARED, check=lambda body: body["total"] == 0 and body["by_state"] == {}),
    Case("nothing to score", ROOT + "readiness/" + SHARED, check=lambda body: body["score"] == 0),
    Case("no organisations", ORGS + SHARED, check=lambda body: body["total"] == 0),
    Case("no own organisation", ORGS + "mine/" + SHARED, check=mine(None, False, False)),
]

# The first good case of a route with an id is the one the sign-in and role cases use.
_BY_ID = [
    Case("a shared container", LIST + B_SHARED),
    Case("history of a shared container", LIST + B_SHARED + "/history/", check=lambda b: b == []),
    Case("transmittals of a shared container", LIST + B_SHARED + "/transmittals/"),
    Case("revisions of a shared container", LIST + B_SHARED + "/revisions/", check=lambda b: len(b) == 1),
    Case("a shared revision", ROOT + "revisions/" + SHARED_REV),
    Case(
        "a container", LIST + A_WIP, check=lambda b: (b["owner_org_code"], b["current_revision_id"]) == ("AAA", A_REV)
    ),
    Case("its history", LIST + A_WIP + "/history/", check=lambda b: [t["to_state"] for t in b] == ["wip", "shared"]),
    Case(
        "its transmittals",
        LIST + A_WIP + "/transmittals/",
        check=lambda b: [t["transmittal_number"] for t in b] == ["TR-002", "TR-001"],
    ),
    Case("its revisions", LIST + A_WIP + "/revisions/", check=lambda b: [r["revision_number"] for r in b] == [3, 2, 1]),
    Case("a revision", ROOT + "revisions/" + A_REV, check=lambda b: b["revision_code"] == "C01"),
]


def _guarded(name: str, tail: str) -> list[Case]:
    """Who may read what hangs on a container: the same rule for every such route."""

    def case(label: str, key: str, who: str, expect: int = 200) -> Case:
        return Case(f"{name}, {label}", LIST + key + tail, who=who, expect=expect)

    return [
        case("work in progress of another organisation", B_WIP, "ann", 404),
        case("work in progress of a removed organisation", GONE_WIP, "estimator", 404),
        case("work in progress, no organisation", A_WIP, "site_inspector", 404),
        case("work in progress, own organisation", B_WIP, "viewer"),
        case("work in progress, invited organisation", C_WIP, "manager"),
        case("work in progress, project owner", B_WIP, "ben"),
        case("work in progress, administrator", B_WIP, "admin"),
        case("shared work of another organisation", B_SHARED, "ann"),
        case("work in progress of nobody", FREE_WIP, "viewer"),
        case("foreign project", FOREIGN, "stranger", 404),
        case("foreign project, organisation member", FOREIGN, "lead", 404),
        case("project of the default company", FOREIGN, "clerk"),
        case("own project", OWN, "lead"),
        case("unknown container", UNKNOWN, "ann", 404),
        Case(f"{name}, id that is none", LIST + "nothing" + tail, expect=0, by="python"),
    ]


CASES = [
    *_BY_ID,
    *_guarded("container", ""),
    *_guarded("history", "/history/"),
    *_guarded("transmittals", "/transmittals/"),
    *_guarded("revisions", "/revisions/"),
    Case("revisions, a page", LIST + A_WIP + "/revisions/?limit=1&offset=1", check=lambda b: len(b) == 1),
    Case("revisions, after the end", LIST + A_WIP + "/revisions/?offset=9", check=lambda b: b == []),
    Case("revisions, too many", LIST + A_WIP + "/revisions/?limit=101", expect=422, by="python"),
    Case("revision of hidden work", ROOT + "revisions/" + B_REV, **NOT_FOUND),
    Case("revision of hidden work, its organisation", ROOT + "revisions/" + B_REV, who="viewer"),
    Case("revision of hidden work, owner", ROOT + "revisions/" + B_REV, who="ben"),
    Case("revision of a foreign project", ROOT + "revisions/" + FOREIGN_REV, who="stranger", **NOT_FOUND),
    Case("unknown revision", ROOT + "revisions/" + UNKNOWN, **NOT_FOUND),
    Case("revision id that is none", ROOT + "revisions/nothing", expect=0, by="python"),
    Case("list of a member", PAGE, check=codes("A-001", "B-002", "F-001", "X-001")),
    Case("list of another organisation", PAGE, who="viewer", check=codes("B-001", "B-002", "F-001", "X-001")),
    Case("list of an invited organisation", PAGE, who="manager", check=codes("B-002", "C-001", "F-001", "X-001")),
    Case("list of a removed organisation", PAGE, who="estimator", check=codes("B-002", "F-001", "X-001")),
    Case("list without organisation", PAGE, who="site_inspector", check=codes("B-002", "F-001", "X-001")),
    Case(
        "list of the owner", PAGE, who="ben", check=codes("A-001", "B-001", "B-002", "C-001", "D-001", "F-001", "X-001")
    ),
    Case("list of an administrator", PAGE, who="admin"),
    Case("list, default page", LIST + SHARED, check=lambda b: len(b) == 50),
    Case("list, a later page", LIST + SHARED + "&offset=3&limit=100"),
    Case("list, after the end", LIST + SHARED + "&offset=100000", check=lambda b: b == []),
    Case("by state", LIST + SHARED + "&state=wip", check=codes("A-001", "F-001")),
    Case("by discipline", LIST + SHARED + "&discipline=AR&limit=5"),
    Case("by both", LIST + SHARED + "&state=wip&discipline=AR", check=codes("A-001")),
    Case("by an empty state", LIST + SHARED + "&state=", check=lambda b: b == []),
    Case("by an unknown state", LIST + SHARED + "&state=nothing", check=lambda b: b == []),
    Case("list, German", PAGE, headers={"Accept-Language": "de"}),
    *(
        Case(f"list with {query}", f"{LIST}{SHARED}&{query}", expect=422, by="python")
        for query in ("limit=0", "limit=101", "offset=-1", "limit=x")
    ),
    Case("list without a project", LIST, expect=422, by="python"),
    Case("list, bare path", ROOT + "containers" + SHARED + "&limit=10"),
    Case("figures of a member", ROOT + "stats/" + SHARED),
    Case("figures of the owner", ROOT + "stats/" + SHARED, who="ben", check=lambda b: b["latest_revisions"] == 3),
    Case(
        "figures without organisation",
        ROOT + "stats/" + SHARED,
        who="site_inspector",
        check=lambda b: b["latest_revisions"] == 1,
    ),
    Case("figures, bare path", ROOT + "stats" + SHARED),
    Case("score", ROOT + "readiness/" + SHARED, check=lambda b: (b["score"], b["level"]) == (100, "mature")),
    Case("score of a foreign project", ROOT + "readiness/?project_id={foreign}", who="clerk"),
    Case("score, bare path", ROOT + "readiness" + SHARED),
    Case("organisations", ORGS + SHARED, check=orgs("AAA", "BBB", "CCC", "EEE", managed="AAA BBB CCC EEE")),
    Case("organisations, a member", ORGS + SHARED, who="viewer", check=orgs("AAA", "BBB", "CCC", "EEE")),
    Case("organisations, an invited lead", ORGS + SHARED, who="manager", check=orgs("AAA", "BBB", "CCC", "EEE")),
    Case(
        "organisations, a lead without a team",
        ORGS + SHARED,
        who="site_inspector",
        check=orgs("AAA", "BBB", "CCC", "EEE", managed="AAA BBB CCC EEE"),
    ),
    Case(
        "organisations with the removed",
        ORGS + SHARED + "&include_removed=true",
        check=orgs("AAA", "BBB", "CCC", "DDD", "EEE", managed="AAA BBB CCC DDD EEE"),
    ),
    Case("organisations, a page", ORGS + SHARED + "&limit=2&offset=1", check=lambda b: b["total"] == 4),
    Case("organisations, after the end", ORGS + SHARED + "&offset=50", check=lambda b: b["items"] == []),
    Case("organisations without a team", ORGS + "?project_id={own}", who="lead", check=orgs("OWN", managed="OWN")),
    Case("organisations of a foreign project", ORGS + SHARED, who="stranger", **NOT_FOUND),
    *(
        Case(f"organisations with {query}", f"{ORGS}{SHARED}&{query}", expect=422, by="python")
        for query in ("limit=501", "limit=0", "include_removed=perhaps")
    ),
    Case("organisations without a project", ORGS, expect=422, by="python"),
    Case("my organisation", ORGS + "mine/" + SHARED, check=mine("AAA", False, True)),
    Case("my organisation, no managing role", ORGS + "mine/" + SHARED, who="viewer", check=mine("BBB", False, False)),
    Case("my organisation, invited", ORGS + "mine/" + SHARED, who="manager", check=mine("CCC", False, False)),
    Case("my organisation, removed", ORGS + "mine/" + SHARED, who="estimator", check=mine(None, False, False)),
    Case("my organisation, owner", ORGS + "mine/" + SHARED, who="ben", check=mine(None, True, True)),
    Case("my organisation, administrator", ORGS + "mine/" + SHARED, who="admin", check=mine(None, True, True)),
    Case("organisation roles", ORGS + "roles/", check=lambda b: len(b) == 3),
    Case("naming presets", ROOT + "naming/presets/", check=lambda b: len(b["items"]) > 0),
    Case("organisations with a naming mask", ORGS + "?project_id={own}", who="lead", by="python", before=masked),
    *WRITES,
]
CASES += shipped.cases(
    "/api/v1/cde/functional-roles/",
    "/api/v1/cde/functional-roles",
    "/api/v1/cde/suitability-codes/",
    "/api/v1/cde/suitability-codes",
)


GO_LIVE = ROOT + "go-live/"
ONE = LIST.rstrip("/") + "/"


def change(what: str, key: str, body: Any, expect: int = 200, who: str | None = "ann", **how: Any) -> Case:
    how.setdefault("leaves", {"UPDATE oe_cde_container": 1} if expect == 200 and body else {})
    return Case(f"a container changed, {what}", ONE + key, method="PATCH", expect=expect, body=body, who=who, **how)


CASES += [
    Case("go live, the gate off", GO_LIVE + SHARED, check=lambda b: b["allowed"] and not b["gate_enabled"]),
    Case("go live, without the slash", GO_LIVE.rstrip("/") + SHARED),
    Case("go live, blocked", GO_LIVE + "?project_id={company}", who="ben", check=lambda b: not b["allowed"]),
    Case("go live, a foreign project", GO_LIVE + "?project_id={foreign}", who="stranger", **NOT_FOUND),
    Case("go live, no sign-in", GO_LIVE + SHARED, who=None, expect=401),
    change(
        "every field",
        A_WIP,
        {
            "title": " Neu ",
            "description": None,
            "classification_system": "din276",
            "classification_code": "300",
            "suitability_code": "S0",
            "security_classification": "restricted",
        },
    ),
    change("nothing", A_WIP, {}),
    change("the code of another state", A_WIP, {"suitability_code": "A1"}, 400),
    change(
        "the code of another state, German", A_WIP, {"suitability_code": "A1"}, 400, headers={"Accept-Language": "de"}
    ),
    change("the code taken away", A_WIP, {"suitability_code": None}),
    change("an archived one", ARCHIVED, {"title": "T"}, 400),
    change("a naming part", A_WIP, {"sequence_number": "0002"}, by="python"),
    change("metadata", A_WIP, {"metadata": {"k": 1}}, by="python"),
    change("a null title", A_WIP, {"title": None}, 0, by="python", leaves={}),
    change("another organisation's work", B_WIP, {"title": "T"}, 404),
    change("unknown", UNKNOWN, {"title": "T"}, 404),
    change("a foreign project", A_WIP, {"title": "T"}, 404, who="stranger"),
    change("a viewer", B_SHARED, {"title": "T"}, 403, who="viewer"),
    change("no sign-in", A_WIP, {"title": "T"}, 401, who=None),
    change("at once", B_SHARED, {"title": "T"}, together=4),
]
BODY["PATCH " + ONE + "{container_id}"] = {"title": "T"}
