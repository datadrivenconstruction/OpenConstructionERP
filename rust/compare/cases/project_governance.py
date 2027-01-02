"""Stage gates: decisions of a gate and change requests."""

from datetime import UTC, datetime
from typing import Any

import catalogues
from generated.project_governance import CASES as GENERATED
from generated.project_governance import ROWS
from kit import PEOPLE, UNKNOWN, Case, Reader, World, put

CONTAINER, REVISION = "oe_cde_container", "oe_cde_revision"
WRITTEN = [
    "oe_approval_routes_step_state",
    "oe_approval_routes_instance",
    "oe_approval_routes_step",
    "oe_approval_routes_route",
    "oe_governance_condition",
    "oe_governance_check",
    "oe_governance_model",
]
TABLES = [*WRITTEN, REVISION, CONTAINER, *reversed(list(ROWS)), *catalogues.TABLES]
HELD = "7c5e0000-0000-4000-800e-000000000100"
BOUND = "7c5e0000-0000-4000-800e-000000000102"
CATALOGUES = "/api/v1/project-governance/catalogues"
CHANGES = CATALOGUES + "/{}/diff"
OWN = "ca7a0004-0000-4000-8000-00000000000{}"
BASE = {CATALOGUES + "/{catalogue_id}/diff": CATALOGUES}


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


def uid(kind: int, at: int) -> str:
    return f"7c5e0000-0000-4000-8{kind:03x}-0000000000{at:02d}"


#: Who decided in each project, and who owns the area whose checks are attested.
PLACES = {"shared": "manager", "own": "lead", "foreign": "clerk", "company": "lead", "archived": "lead"}
LONG_AGO = datetime(2020, 2, 3, 4, 5, 6, tzinfo=UTC)
#: What `arrive` has added, the models of other modules it has set aside and the documents it has changed.
CHANGED: list[Any] = []
ADDED: list[tuple[str, str]] = []
ASIDE: list[Any] = []


async def add(world: World, table: str, **values: Any) -> str:
    made = await world.add(table, **values)
    ADDED.append((table, made))
    return made


async def arrive(world: World) -> None:
    """The phase model of every project and what its writes need. Only the cases of this module see them."""
    for place in (*PLACES, "mine"):
        project = world.projects[place]
        ASIDE.extend(await world.db.fetch("SELECT * FROM oe_governance_model WHERE project_id = $1", project))
        await world.db.execute("DELETE FROM oe_governance_model WHERE project_id = $1", project)
    for at, place in enumerate(PLACES):
        await frame(world, at, place)
    # One with no gates, so that nothing freezes its settings.
    await model(world, 9, "mine", None, None)
    # The document of each project is a draft that its area can still work on.
    for at, place in enumerate(PLACES):
        CHANGED.extend(
            await world.db.fetch(
                "SELECT * FROM oe_governance_document WHERE id = $1", world.objects[f"document_id_{place}"]
            )
        )
        await world.db.execute(
            "UPDATE oe_governance_document SET status = 'draft', read_only = false, area_id = $2, "
            "bound_content_hash = NULL, approved_gate_id = NULL WHERE id = $1",
            world.objects[f"document_id_{place}"],
            uid(2, at),
        )


async def leave(world: World) -> None:
    # Before the areas go: a document goes with its area.
    while CHANGED:
        row = CHANGED.pop()
        await world.db.execute(
            "UPDATE oe_governance_document SET status = $2, read_only = $3, area_id = $4, "
            "bound_content_hash = $5, approved_gate_id = $6 WHERE id = $1",
            *(row[name] for name in ("id", "status", "read_only", "area_id", "bound_content_hash", "approved_gate_id")),
        )
    while ADDED:
        table, made = ADDED.pop()
        await world.db.execute(f"DELETE FROM {table} WHERE id = $1", made)
    while ASIDE:
        row = ASIDE.pop()
        columns = ", ".join(f'"{name}"' for name in row.keys())
        marks = ", ".join(f"${number}" for number in range(1, len(row) + 1))
        await world.db.execute(f"INSERT INTO oe_governance_model ({columns}) VALUES ({marks})", *row.values())


async def model(world: World, at: int, place: str, decisions: str | None, changes: str | None) -> None:
    await add(
        world,
        "oe_governance_model",
        id=uid(1, at),
        project_id=world.projects[place],
        catalogue_source="shipped",
        catalogue_id="elf_module_framework",
        catalogue_version=1,
        current_phase="development",
        four_eyes=False,
        decision_route_id=decisions,
        change_route_id=changes,
        stopped=False,
    )


async def route(world: World, at: int, place: str, kind: str, decider: str) -> str:
    made = await add(
        world,
        "oe_approval_routes_route",
        id=uid(16 if kind == "phase_gate" else 17, at),
        project_id=world.projects[place],
        name=f"{kind} {place}",
        target_kind=kind,
        is_active=True,
        created_at=LONG_AGO,
        updated_at=LONG_AGO,
    )
    step = {"route_id": made, "ordinal": 1, "mode": "any", "approver_user_id": world.people[decider]}
    await add(world, "oe_approval_routes_step", **step)
    return made


async def frame(world: World, at: int, place: str) -> None:
    """The model of a project with everything the writes of it need, under `<name>_<place>`."""
    project, decider = world.projects[place], PLACES[place]
    named = {"project_id": project}
    decisions = await route(world, at, place, "phase_gate", decider)
    await model(world, at, place, decisions, await route(world, at, place, "frame_change", decider))

    def keep(name: str, value: str) -> str:
        world.objects[f"{name}_{place}"] = value
        return value

    # The documents belong to ann; the checks to the decider, with the administrator as deputy.
    docs = keep("area_id", uid(2, at))
    checks = keep("attested_id", uid(3, at))
    for area, code, owner, deputy in (
        (docs, "m02_contract_management", "ann", None),
        (checks, "m01_project_management", decider, "admin"),
    ):
        await add(
            world,
            "oe_governance_area",
            id=area,
            code=code,
            name_override="",
            sort_order=1,
            owner_user_id=world.people[owner],
            deputy_user_id=world.people[deputy] if deputy else None,
            applicable=True,
            na_rationale="",
            retired=False,
            **named,
        )
    for name, kind, code, order, status, outcome in (
        ("gate_id", 4, "development_to_execution", 1, "not_started", ""),
        ("held_id", 5, "H1", 2, "on_hold", "hold"),
        ("decided_id", 6, "D1", 3, "decided", "go"),
        ("conditioned_id", 7, "C1", 0, "decided", "go_with_conditions"),
    ):
        gate = keep(name, uid(kind, at))
        await add(
            world,
            "oe_governance_gate",
            id=gate,
            catalogue_id="elf_module_framework",
            code=code,
            from_phase="development",
            to_phase="execution",
            sort_order=order,
            status=status,
            attempt_no=1,
            target_date="",
            hold_resume_date="",
            last_outcome=outcome,
            historic=False,
            version=1,
            **named,
        )
        if outcome:
            await add(
                world,
                "oe_governance_decision",
                id=uid(kind + 20, at),
                gate_id=gate,
                gate_code=code,
                attempt_no=1,
                outcome=outcome,
                rationale="",
                decided_by=world.people[decider],
                decided_at=LONG_AGO,
                snapshot="{}",
                proceed_at_risk_areas="[]",
                accepted_not_applicable="[]",
                hold_resume_date="",
                **named,
            )
    await add(
        world,
        "oe_governance_check",
        gate_id=uid(4, at),
        attempt_no=1,
        area_id=checks,
        status="ready",
        rag="green",
        note="alt",
        confirmed_by=world.people[decider],
        confirmed_at=LONG_AGO,
        confirmed_revisions="{}",
        stale=False,
        na_rationale="",
        criteria="{}",
        **named,
    )
    for number, (status, due) in enumerate((("open", "2020-01-01"), ("cleared", ""), ("waived", "2099-01-01"))):
        row = await add(
            world,
            "oe_governance_condition",
            id=uid(40 + number, at),
            decision_id=uid(27, at),
            gate_id=uid(7, at),
            gate_code="C1",
            text=f"Auflage {number} ü",
            owner_user_id=world.people["ann"],
            due_date=due,
            severity="essential",
            status=status,
            evidence="",
            waiver_rationale="",
            **named,
        )
        if status == "open":
            keep("condition_id", row)
    await documents(world, at, place, docs, keep)


async def documents(world: World, at: int, place: str, area: str, keep) -> None:
    """A document to submit, one to return and a binding one, each with its container."""
    project = world.projects[place]
    for number, (name, status) in enumerate(
        (("ready_id", "draft"), ("review_id", "in_review"), ("binding_id", "binding"))
    ):
        container = await add(
            world,
            CONTAINER,
            id=uid(50 + number, at),
            project_id=project,
            container_code=f"DOC-{number}",
            title="Frame",
            cde_state="wip",
            metadata="{}",
        )
        first, second = uid(60 + number, at), uid(70 + number, at)
        for revision, rank in ((first, 1), (second, 2)):
            await add(
                world,
                REVISION,
                id=revision,
                container_id=container,
                revision_code=f"P0{rank}",
                revision_number=rank,
                content_hash="cd" * 32,
                file_name="frame.pdf",
                is_preliminary=True,
                status="draft",
                metadata="{}",
            )
        await world.db.execute(f"UPDATE {CONTAINER} SET current_revision_id = $1 WHERE id = $2", second, container)
        if name == "ready_id":
            keep("container_id", container)
        binding = name == "binding_id"
        row = await add(
            world,
            "oe_governance_document",
            id=uid(80 + number, at),
            project_id=project,
            area_id=area,
            doc_type=f"frame {number}",
            required_at_gates='["development_to_execution"]',
            status=status,
            container_id=container,
            bound_revision_id=first if binding else None,
            bound_content_hash="cd" * 32 if binding else None,
            read_only=False,
        )
        keep(name, row)


async def revisions(world: World) -> None:
    """Three revisions of the document in the archived project, and two changes asked for it."""
    await add(
        world,
        CONTAINER,
        id=HELD,
        project_id=world.projects["archived"],
        container_code="GOV-1",
        title="Held document",
        cde_state="wip",
        metadata="{}",
    )
    for at in (3, 1, 2):
        await add(
            world,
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


def starts_with(wanted: str | None):
    """The one catalogue a new project begins with."""
    return lambda body: [item["id"] for item in body["items"] if item["default"]] == ([wanted] if wanted else [])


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

P = "/api/v1/project-governance/projects/{project_id}"
AREA, CHECK = P + "/areas/{area_id}", P + "/gates/{gate_id}/checks/{attested_id}"
RECORDS = {
    # The body names an area of the project, which only a record path exchanges.
    "POST " + P + "/documents": P + "/documents",
    "POST " + P + "/gates/{gate_id}/resume": P + "/gates/{held_id}/resume",
    "POST " + P + "/gates/{gate_id}/reopen": P + "/gates/{decided_id}/reopen",
    "POST " + P + "/gates/{gate_id}/conditions": P + "/gates/{conditioned_id}/conditions",
    "PUT " + P + "/gates/{gate_id}/checks/{area_id}": CHECK,
    "PUT " + P + "/gates/{gate_id}/checks/{area_id}/criteria/{code}": CHECK + "/criteria/frame_document_approved",
    "POST " + P + "/gates/{gate_id}/checks/{area_id}/not-applicable": CHECK + "/not-applicable",
    "POST " + P + "/documents/{document_id}/attach": P + "/documents/{document_id}/attach",
    "POST " + P + "/documents/{document_id}/submit": P + "/documents/{ready_id}/submit",
    "POST " + P + "/documents/{document_id}/return": P + "/documents/{review_id}/return",
    "POST " + P + "/documents/{document_id}/change-requests": P + "/documents/{binding_id}/change-requests",
}
BODY = {
    "PATCH " + P + "/model": {"four_eyes": False},
    "PATCH " + AREA: {"name_override": "Verträge"},
    "PATCH " + P + "/gates/{gate_id}": {"target_date": "2027-03-01"},
    "POST " + P + "/gates/{gate_id}/reopen": {"rationale": "neu bewerten"},
    "PUT " + P + "/gates/{gate_id}/checks/{area_id}": {"status": "not_ready", "rag": "red", "note": " offen "},
    "PUT " + P + "/gates/{gate_id}/checks/{area_id}/criteria/{code}": {"met": True, "note": " geprüft "},
    "POST " + P + "/gates/{gate_id}/checks/{area_id}/not-applicable": {"rationale": " entfällt "},
    "POST " + P + "/gates/{gate_id}/conditions": {"text": " Nachweis ", "due_date": "2099-05-06"},
    "POST " + P + "/documents": {"area_id": "{area_id}", "doc_type": "m02_contract_management_frame"},
    "POST " + P + "/documents/{document_id}/attach": {"container_id": "{container_id}"},
    "POST " + P + "/documents/{document_id}/change-requests": {"reason": " Änderung ", "impact": "Termin"},
    "POST " + P + "/conditions/{condition_id}/clear": {"evidence": "Protokoll 7"},
    "POST " + P + "/conditions/{condition_id}/waive": {"rationale": " vertretbar "},
}


def only(*who: str, by: str = "python", refused: int = 403) -> Reader:
    return Reader(who, refused=refused, admin=False, by=by)


#: Whoever decided, per project. Everyone else is judged by the approval engine, which is Python's.
DECIDER = only("manager", "lead", "clerk")
#: The owners and deputies of the attested areas.
ATTESTS = only("manager", "admin", "lead", "clerk", by="rust")
#: The owner of the documents' area, and whoever may manage.
AUTHORS = only("ann", "manager", "admin", "lead", "clerk", "superuser", "stranger", by="rust")
#: Of the conditions, what an administrator who decided nothing may waive is Python's to say.
ASKS_ENGINE = only(*(name for name in PEOPLE if name not in ("admin", "superuser")), refused=0)
READERS = {
    "POST " + P + "/gates/{gate_id}/resume": DECIDER,
    "POST " + P + "/gates/{gate_id}/reopen": DECIDER,
    "POST " + P + "/gates/{gate_id}/conditions": DECIDER,
    "POST " + P + "/conditions/{condition_id}/waive": DECIDER,
    "POST " + P + "/conditions/{condition_id}/clear": only(
        "ann", "manager", "admin", "lead", "clerk", "superuser", "stranger", by="rust"
    ),
    "GET " + P + "/conditions": ASKS_ENGINE,
    "POST " + P + "/conditions/escalate": ASKS_ENGINE,
    "PUT " + P + "/gates/{gate_id}/checks/{area_id}": ATTESTS,
    "PUT " + P + "/gates/{gate_id}/checks/{area_id}/criteria/{code}": ATTESTS,
    "POST " + P + "/gates/{gate_id}/checks/{area_id}/not-applicable": ATTESTS,
    "POST " + P + "/documents": AUTHORS,
    "POST " + P + "/documents/{document_id}/attach": AUTHORS,
    "POST " + P + "/documents/{document_id}/submit": AUTHORS,
    "POST " + P + "/documents/{document_id}/return": AUTHORS,
    "POST " + P + "/documents/{document_id}/change-requests": AUTHORS,
}

HERE = "/api/v1/project-governance/projects/{shared}"
GATES = HERE + "/gates/{gate_id_shared}"
HELD_GATE = HERE + "/gates/{held_id_shared}"
DECIDED = HERE + "/gates/{decided_id_shared}"
GIVEN = HERE + "/gates/{conditioned_id_shared}/conditions"
CHECKED = GATES + "/checks/{attested_id_shared}"
UNCHECKED = HELD_GATE + "/checks/{attested_id_shared}"
DOCS = HERE + "/documents"
MINE_MODEL = "/api/v1/project-governance/projects/{mine}/model"
CONDITION = HERE + "/conditions/{condition_id_shared}"

LOG = "oe_activity_log"


def logged(table: str, verb: str = "UPDATE", rows: int = 1) -> dict[str, int]:
    return {f"{verb} oe_governance_{table}": 1, f"INSERT {LOG}": rows}


def read(name: str, path: str, expect: int = 200, **how) -> Case:
    return Case(name, path, expect=expect, **how)


def write(method: str, name: str, path: str, body: object = None, expect: int = 200, **how) -> Case:
    return Case(name, path, method=method, body=body, expect=expect, **how)


def refuses(method: str, name: str, path: str, body: object, expect: int, **how) -> Case:
    return write(method, name, path, body, expect, **({"leaves": {}} | how))


async def without_model(world: World) -> None:
    await world.db.execute("DELETE FROM oe_governance_model WHERE project_id = $1", world.projects["shared"])


def code(wanted: str):
    return lambda body: body["detail"]["code"] == wanted


def refusal(method: str, name: str, path: str, body: object, expect: int, wanted: str, **how) -> Case:
    return refuses(method, name, path, body, expect, check=code(wanted), **how)


CASES += [
    read("model", HERE + "/model", check=lambda body: body["can"] == {"manage": False} and body["phases"] != []),
    read("model, German manager", HERE + "/model", who="manager", headers={"Accept-Language": "de"}),
    read("no model", HERE + "/model", 404, before=without_model, check=code("model_missing"), borrowed=True),
    read("areas", HERE + "/areas", check=lambda body: body["total"] >= 2),
    read("areas with retired ones", HERE + "/areas?include_retired=true", who="manager"),
    read("areas, a flag that is none", HERE + "/areas?include_retired=maybe", 422, by="python"),
    read("areas of a viewer", HERE + "/areas", who="viewer"),
    read("areas without a model", HERE + "/areas", before=without_model, borrowed=True),
    read("gates", HERE + "/gates", check=lambda body: body["total"] >= 4),
    read("gates with historic ones", HERE + "/gates?include_historic=1"),
    read("gates without a model", HERE + "/gates", before=without_model, borrowed=True),
    read("documents", DOCS, check=lambda body: body["total"] >= 4),
    read("documents of a viewer", DOCS, who="viewer"),
    read("documents of a manager", DOCS, who="manager"),
    read("documents without a model", DOCS, before=without_model, borrowed=True),
    read(
        "findings",
        HERE + "/validation",
        check=lambda body: (
            {row["rule_id"].split(".")[1] for row in body["items"] if not row["passed"]}
            >= {"binding_document_unchanged", "conditions_not_overdue"}
        ),
    ),
    read("findings, German viewer", HERE + "/validation", who="viewer", headers={"Accept-Language": "de"}),
    read("findings before a condition is due", HERE + "/validation?today=2019-01-01"),
    read(
        "findings without a model",
        HERE + "/validation",
        404,
        before=without_model,
        borrowed=True,
        check=code("model_missing"),
    ),
    read("findings of no day", HERE + "/validation?today=soon", 422, by="python"),
    read("findings of a foreign project", HERE.replace("{shared}", "{foreign}") + "/validation", 404, who="lead"),
    read("conditions", HERE + "/conditions", check=lambda body: body["total"] >= 3),
    read("conditions of the decider", HERE + "/conditions", who="manager"),
    read("open conditions", HERE + "/conditions?status=open"),
    read("overdue conditions", HERE + "/conditions?status=overdue", check=lambda body: body["total"] == 1),
    read("cleared conditions", HERE + "/conditions?status=cleared", check=lambda body: body["total"] == 1),
    read("one page of conditions", HERE + "/conditions?offset=1&limit=1", check=lambda body: len(body["items"]) == 1),
    read("conditions of no status", HERE + "/conditions?status=late", 422, by="python"),
    read("conditions, no limit", HERE + "/conditions?limit=0", 422, by="python"),
    # settings
    write("PATCH", "four eyes on", MINE_MODEL, {"four_eyes": True}, who="admin", leaves=logged("model")),
    write("PATCH", "nothing sent", MINE_MODEL, {}, who="admin", leaves={f"INSERT {LOG}": 1}),
    refusal(
        "PATCH",
        "settings in review",
        HERE + "/model",
        {"four_eyes": True},
        409,
        "settings_frozen_in_review",
        who="manager",
    ),
    refusal("PATCH", "four eyes null", HERE + "/model", {"four_eyes": None}, 422, "null_not_allowed", who="manager"),
    refusal(
        "PATCH",
        "a route that is none",
        HERE + "/model",
        {"change_route_id": UNKNOWN},
        422,
        "route_not_pinnable",
        who="manager",
    ),
    write("PATCH", "no route", HERE + "/model", {"change_route_id": None}, who="manager", leaves=logged("model")),
    refusal(
        "PATCH",
        "settings without a model",
        HERE + "/model",
        {},
        404,
        "model_missing",
        who="manager",
        before=without_model,
        borrowed=True,
    ),
    refuses("PATCH", "settings by an editor", HERE + "/model", {}, 403),
    write(
        "PATCH",
        "area renamed",
        HERE + "/areas/{area_id_shared}",
        {"name_override": " Neu "},
        who="manager",
        leaves=logged("area"),
    ),
    write(
        "PATCH",
        "area handed over",
        HERE + "/areas/{attested_id_shared}",
        {"owner_user_id": "{ben}"},
        who="manager",
        leaves={
            "UPDATE oe_governance_area": 1,
            "UPDATE oe_governance_check": 1,
            f"INSERT {LOG}": 2,
            "INSERT oe_notifications_notification": 1,
            "INSERT oe_integrations_delivery": 1,
            "UPDATE oe_integrations_delivery": 1,
        },
    ),
    write("PATCH", "area without owner", HERE + "/areas/{area_id_shared}", {"owner_user_id": None}, who="manager"),
    refusal(
        "PATCH",
        "area to a stranger",
        HERE + "/areas/{area_id_shared}",
        {"owner_user_id": "{stranger}"},
        422,
        "owner_not_project_member",
        who="manager",
    ),
    refusal(
        "PATCH",
        "area taken out while a gate is held",
        HERE + "/areas/{area_id_shared}",
        {"applicable": False, "na_rationale": " "},
        409,
        "settings_frozen_in_review",
        who="manager",
    ),
    refusal(
        "PATCH",
        "area null",
        HERE + "/areas/{area_id_shared}",
        {"name_override": None},
        422,
        "null_not_allowed",
        who="manager",
    ),
    refusal("PATCH", "unknown area", HERE + f"/areas/{UNKNOWN}", {}, 404, "area_not_found", who="manager"),
    refusal(
        "PATCH", "area of another project", HERE + "/areas/{area_id_own}", {}, 404, "area_not_found", who="manager"
    ),
    # gates
    write("PATCH", "gate day cleared", GATES, {"target_date": None}, who="manager", leaves={f"INSERT {LOG}": 1}),
    refusal(
        "PATCH",
        "activity of no project",
        GATES,
        {"schedule_activity_id": UNKNOWN},
        422,
        "activity_not_in_project",
        who="manager",
    ),
    refuses("PATCH", "a day that is none", GATES, {"target_date": "01.03.2027"}, 422, who="manager", by="python"),
    refusal("PATCH", "plan an unknown gate", HERE + f"/gates/{UNKNOWN}", {}, 404, "gate_not_found", who="manager"),
    write(
        "POST",
        "prepare",
        GATES + "/prepare",
        leaves={"UPDATE oe_governance_gate": 1, "INSERT oe_governance_check": 3, f"INSERT {LOG}": 1},
    ),
    refusal("POST", "prepare twice", HELD_GATE + "/prepare", None, 409, "invalid_transition"),
    refusal("POST", "prepare an unknown gate", HERE + f"/gates/{UNKNOWN}/prepare", None, 404, "gate_not_found"),
    write("POST", "submit", GATES + "/submit"),
    refusal("POST", "submit a decided gate", DECIDED + "/submit", None, 409, "invalid_transition"),
    write(
        "POST", "resume", HELD_GATE + "/resume", who="manager", leaves=logged("gate") | {"UPDATE oe_governance_gate": 2}
    ),
    refusal("POST", "resume a gate not held", GATES + "/resume", None, 409, "gate_not_on_hold", who="manager"),
    write("POST", "reopen", DECIDED + "/reopen", {"rationale": "neu", "rewind_phase": True}, who="manager"),
    refusal(
        "POST",
        "reopen without a reason",
        DECIDED + "/reopen",
        {"rationale": " "},
        422,
        "rationale_required",
        who="manager",
    ),
    refusal(
        "POST", "reopen an open gate", GATES + "/reopen", {"rationale": "x"}, 409, "gate_not_decided", who="manager"
    ),
    refusal(
        "POST",
        "reopen before a later gate",
        HERE + "/gates/{conditioned_id_shared}/reopen",
        {"rationale": "x"},
        409,
        "later_gate_active",
        who="manager",
    ),
    # attestations
    write("PUT", "confirm", CHECKED, {"status": "ready", "rag": "green"}, who="manager", leaves=logged("check")),
    write(
        "PUT",
        "confirm the first time",
        UNCHECKED,
        {"status": "ready"},
        who="manager",
        leaves=logged("check", "INSERT") | {"UPDATE oe_governance_check": 1},
    ),
    refuses("PUT", "confirm a status that is none", CHECKED, {"status": "done"}, 422, who="manager", by="python"),
    refusal(
        "PUT",
        "confirm a decided gate",
        DECIDED + "/checks/{attested_id_shared}",
        {"status": "ready"},
        409,
        "invalid_transition",
        who="manager",
    ),
    refusal("PUT", "confirm for someone else", CHECKED, {"status": "ready"}, 403, "not_area_owner"),
    refusal("PUT", "confirm an unknown area", GATES + f"/checks/{UNKNOWN}", {"status": "ready"}, 404, "area_not_found"),
    write(
        "PUT",
        "tick",
        CHECKED + "/criteria/frame_document_approved",
        {"met": False},
        who="manager",
        leaves=logged("check"),
    ),
    refusal(
        "PUT",
        "tick an unknown criterion",
        CHECKED + "/criteria/nothing",
        {"met": True},
        422,
        "unknown_criterion",
        who="manager",
    ),
    write(
        "POST", "not applicable", CHECKED + "/not-applicable", {"rationale": "x"}, who="manager", leaves=logged("check")
    ),
    refusal(
        "POST",
        "not applicable without a reason",
        CHECKED + "/not-applicable",
        {"rationale": " "},
        422,
        "not_applicable_needs_rationale",
        who="manager",
    ),
    # conditions
    write(
        "POST",
        "condition added",
        GIVEN,
        {"text": "x", "area_code": "m01_project_management", "severity": "critical", "gate": "{conditioned_id_shared}"},
        201,
        who="manager",
        leaves=logged("condition", "INSERT"),
    ),
    refusal("POST", "condition without text", GIVEN, {"text": "  "}, 422, "condition_text_required", who="manager"),
    refusal(
        "POST",
        "condition of no area",
        GIVEN,
        {"text": "x", "area_code": "nothing"},
        422,
        "condition_unknown_area",
        who="manager",
    ),
    refusal(
        "POST",
        "condition for a stranger",
        GIVEN,
        {"text": "x", "owner_user_id": "{stranger}"},
        422,
        "owner_not_project_member",
        who="manager",
    ),
    refusal(
        "POST",
        "condition on a plain go",
        DECIDED + "/conditions",
        {"text": "x"},
        409,
        "conditions_not_allowed",
        who="manager",
    ),
    write("POST", "cleared", CONDITION + "/clear", {}, leaves=logged("condition")),
    write("POST", "cleared twice", CONDITION + "/clear", {"evidence": "x"}, again=409, leaves=logged("condition")),
    refusal(
        "POST", "clear an unknown condition", HERE + f"/conditions/{UNKNOWN}/clear", {}, 404, "condition_not_found"
    ),
    write("POST", "waived", CONDITION + "/waive", {"rationale": "x"}, who="manager", leaves=logged("condition")),
    refusal(
        "POST",
        "waived without a reason",
        CONDITION + "/waive",
        {"rationale": " "},
        422,
        "waiver_needs_rationale",
        who="manager",
    ),
    refusal(
        "POST",
        "waive an unknown condition",
        HERE + f"/conditions/{UNKNOWN}/waive",
        {"rationale": "x"},
        404,
        "condition_not_found",
        who="manager",
    ),
    write(
        "POST",
        "escalated",
        HERE + "/conditions/escalate",
        who="manager",
        check=lambda body: body["total"] == 1,
        leaves={
            "UPDATE oe_governance_condition": 1,
            f"INSERT {LOG}": 1,
            "INSERT oe_notifications_notification": 1,
            "INSERT oe_integrations_delivery": 2,
            "UPDATE oe_integrations_delivery": 2,
        },
    ),
    # documents
    write(
        "POST",
        "document added",
        DOCS,
        {"area_id": "{area_id_shared}", "doc_type": "m02_contract_management_frame"},
        201,
        leaves=logged("document", "INSERT"),
    ),
    refusal(
        "POST",
        "document of an unknown type",
        DOCS,
        {"area_id": "{area_id_shared}", "doc_type": "nothing"},
        422,
        "unknown_document_type",
    ),
    refusal("POST", "document of an unknown area", DOCS, {"area_id": UNKNOWN, "doc_type": "x"}, 404, "area_not_found"),
    refuses("POST", "document without a type", DOCS, {"area_id": "{area_id_shared}", "doc_type": ""}, 422, by="python"),
    write(
        "POST",
        "container attached",
        DOCS + "/{document_id_shared}/attach",
        {"container_id": "{container_id_shared}"},
        leaves=logged("document"),
    ),
    refusal(
        "POST",
        "container of another project",
        DOCS + "/{document_id_shared}/attach",
        {"container_id": "{container_id_own}"},
        422,
        "container_not_in_project",
    ),
    refusal(
        "POST",
        "attach to a binding document",
        DOCS + "/{binding_id_shared}/attach",
        {"container_id": "{container_id_shared}"},
        409,
        "binding_requires_change_request",
    ),
    refusal(
        "POST",
        "attach to an unknown document",
        DOCS + f"/{UNKNOWN}/attach",
        {"container_id": UNKNOWN},
        404,
        "document_not_found",
    ),
    write("POST", "submitted", DOCS + "/{ready_id_shared}/submit"),
    refusal(
        "POST", "submit without a revision", DOCS + "/{document_id_shared}/submit", None, 422, "no_pending_revision"
    ),
    refusal("POST", "submit twice", DOCS + "/{review_id_shared}/submit", None, 409, "invalid_transition"),
    write("POST", "returned", DOCS + "/{review_id_shared}/return", leaves=logged("document")),
    refusal("POST", "return a draft", DOCS + "/{ready_id_shared}/return", None, 409, "invalid_transition"),
    write("POST", "change asked", DOCS + "/{binding_id_shared}/change-requests", {"reason": "x"}, 201),
    write("POST", "change asked twice", DOCS + "/{binding_id_shared}/change-requests", {"reason": "x"}, 201, again=409),
    refusal(
        "POST",
        "change without a reason",
        DOCS + "/{binding_id_shared}/change-requests",
        {"reason": " "},
        422,
        "rationale_required",
    ),
    refusal(
        "POST",
        "change of a draft",
        DOCS + "/{ready_id_shared}/change-requests",
        {"reason": "x"},
        409,
        "document_not_binding",
    ),
    refusal(
        "POST",
        "change to an unknown revision",
        DOCS + "/{binding_id_shared}/change-requests",
        {"reason": "x", "proposed_revision_id": UNKNOWN},
        422,
        "no_pending_revision",
    ),
]
