"""HSE frame: the frame, its register and responsibilities, readiness, validation and the writes."""

from datetime import UTC, date, datetime, timedelta
from typing import Any

import catalogues
from kit import Case, World

TABLES = ["oe_hsef_link", "oe_hsef_item", "oe_hsef_role", "oe_hsef_frame", *catalogues.TABLES]
API = "/api/v1/hse-frame/"
ID = "7c2e0000-0000-4000-8016-{:012d}"
UNKNOWN = ID.format(999)
FRAME, THEIRS, LINKED_FRAME = ID.format(1), ID.format(2), ID.format(3)
DONE, BARE, LINKED = (ID.format(i) for i in range(12, 15))
#: The items the cases of who may open a project name have the ids of those of site_prep and plant_register.
PLAIN, OWN, COMPANY, FOREIGN, ARCHIVED = (f"7e3b0000-0000-4000-8000-00000000000{i}" for i in range(5))
MORE = {"own": (ID.format(4), OWN), "company": (ID.format(5), COMPANY), "archived": (ID.format(6), ARCHIVED)}
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)


#: An entry of each project.
ENTRIES: dict[str, str] = {}


async def seed(world: World) -> None:
    await catalogues.seed(world, "hse_frame", "ca7a0016-0000-4000-8000-00000000000{}")

    async def add(table: str, ident: str, at: int, **values: Any) -> None:
        moment = START + timedelta(minutes=at, microseconds=at * 7)
        await world.add(table, id=ident, created_at=moment, updated_at=START, **values)

    for ident, project in (
        (FRAME, "shared"),
        (THEIRS, "foreign"),
        (LINKED_FRAME, "mine"),
        *((f, p) for p, (f, _) in MORE.items()),
    ):
        await add(
            "oe_hsef_frame",
            ident,
            1,
            project_id=world.projects[project],
            catalogue_source="shipped",
            catalogue_id="neutral",
            catalogue_version=1,
            state="draft",
            hazardous_work_codes="[]",
            hazardous_works_assessed=False,
            advance_notice_reference="",
            plan_status="not_started",
            later_works_status="not_started",
            notes="",
            version=1,
        )

    async def item(ident: str, at: int, topic: str, status: str, frame: str, project: str, **more: Any) -> None:
        row = {
            "project_id": world.projects[project],
            "frame_id": frame,
            "topic": topic,
            "title": f"item {at} Δ",
            "description": "",
            "audience": "[]",
            "obligation": "mandatory",
            "legal_basis": "",
            "status": status,
            "responsible_party": "",
            "target_text": "",
            "evidence_note": "",
            "waive_reason": "",
            "in_tender_documents": False,
            "source": "manual",
            "version": 1,
        }
        await add("oe_hsef_item", ident, at, **{**row, **more})

    await item(
        PLAIN,
        1,
        "welfare",
        "open",
        FRAME,
        "shared",
        template_code="T-1",
        description="two\nlines",
        audience='["contractor", "owner"]',
        legal_basis="art. 4",
        responsible_user_id=UNKNOWN,
        responsible_party="site team",
        due_date=date(2026, 6, 1),
        target_text="all",
        in_tender_documents=True,
        created_by=UNKNOWN,
    )
    await item(DONE, 2, "fire", "met", FRAME, "shared", due_date=date(2026, 6, 1), met_on=date(2026, 5, 30))
    await item(BARE, 3, "fire", "waived", FRAME, "shared", waive_reason="n/a", waived_by=UNKNOWN)
    await item(LINKED, 4, "fire", "open", LINKED_FRAME, "mine")
    await item(FOREIGN, 5, "fire", "open", THEIRS, "foreign")
    for at, (name, (frame, ident)) in enumerate(MORE.items(), 6):
        await item(ident, at, "fire", "open", frame, name)
    # The generated cases of the entry route read `{item_id_<project>}`.
    plain = {"shared": PLAIN, "foreign": FOREIGN, **{name: ident for name, (_, ident) in MORE.items()}}
    ENTRIES.update({f"item_id_{name}": ident for name, ident in plain.items()})
    await add(
        "oe_hsef_link",
        ID.format(21),
        1,
        project_id=world.projects["mine"],
        item_id=LINKED,
        link_kind="safety_incident",
        link_id=UNKNOWN,
        note="",
    )
    for n, code, status, since, until in (
        (1, "coordinator", "appointed", date(2026, 1, 1), None),
        (2, "coordinator", "appointed", date(2027, 6, 1), None),
        (3, "officer", "appointed", None, date(2026, 2, 1)),
        (4, "first_aider", "proposed", None, None),
    ):
        await add(
            "oe_hsef_role",
            ID.format(30 + n),
            n,
            project_id=world.projects["shared"],
            frame_id=FRAME,
            role_code=code,
            person_name="person",
            organisation="",
            status=status,
            appointed_on=since,
            ends_on=until,
            qualification="",
            qualification_valid_until=until,
            note="",
        )

    # The generated cases of a write of a responsibility read `{role_id_<project>}`.
    world.objects["role_id_shared"] = ID.format(31)
    for at, (name, frame) in enumerate((("foreign", THEIRS), *((p, f) for p, (f, _) in MORE.items())), 40):
        world.objects[f"role_id_{name}"] = await world.add(
            "oe_hsef_role",
            id=ID.format(at),
            created_at=START,
            updated_at=START,
            project_id=world.projects[name],
            frame_id=frame,
            role_code="security_manager",
            person_name="",
            organisation="",
            status="proposed",
            qualification="",
            note="",
        )


#: Records of other modules that only these cases may see: table, id, its values.
LINKABLE = "Gerüst"
LINKED_ROWS: list[tuple[str, int, dict[str, Any]]] = [
    ("oe_permits_roadmap", 1, {}),
    ("oe_permits_requirement", 2, {}),
    ("oe_permits_permit", 3, {"requirement_id": ID.format(102)}),
    (
        "oe_permits_condition",
        4,
        {
            "permit_id": ID.format(103),
            "number": "C-1",
            "text": f"{LINKABLE} " + "ü" * 200,
            "due_date": date(2026, 7, 1),
        },
    ),
    (
        "oe_safety_incident",
        5,
        {"incident_number": "I-1", "title": f"Fall vom {LINKABLE}", "incident_date": "2026-03-04", "severity": "major"},
    ),
    ("oe_safety_incident", 6, {"incident_number": "I-2", "title": "Cut", "incident_date": "", "status": "closed"}),
    ("oe_safety_observation", 7, {"observation_number": "O-1", "description": LINKABLE, "severity": 3}),
    ("oe_hse_advanced_ptw", 8, {"permit_number": "P-1", "description": LINKABLE, "work_end": START}),
    ("oe_hse_advanced_jsa", 9, {"task_description": LINKABLE, "work_date": "2026-04-01"}),
    ("oe_hse_advanced_audit", 10, {"audit_type": "internal", "conducted_at": START + timedelta(microseconds=5)}),
    ("oe_hse_advanced_capa", 11, {"title": LINKABLE, "target_date": date(2026, 8, 9)}),
    ("oe_inspections_inspection", 12, {"inspection_number": "QI-1", "title": "not shown"}),
    ("oe_cc_inspection", 13, {"inspection_number": "CC-1", "title": "not shown", "status": "draft"}),
]


async def arrive(world: World) -> None:
    # Another module has records under the same names.
    world.objects.update(ENTRIES)
    # A project has one roadmap, which the cases of permits may have made already.
    shared = world.projects["shared"]
    planned = await world.db.fetchval("SELECT count(*) FROM oe_permits_roadmap WHERE project_id = $1", shared)
    for minutes, (table, number, values) in enumerate(LINKED_ROWS):
        if table == "oe_permits_roadmap" and planned:
            continue
        await world.fill(
            table,
            id=ID.format(100 + number),
            project_id=shared,
            created_at=START + timedelta(minutes=minutes),
            **values,
        )


async def leave(world: World) -> None:
    for table, number, _ in reversed(LINKED_ROWS):
        await world.db.execute(f"DELETE FROM {table} WHERE id = $1", ID.format(100 + number))


def of(project: str, tail: str) -> str:
    return f"{API}projects/{{{project}}}/{tail}"


# The link picker always names what it looks through.
BODY = {
    "POST " + API + "projects/{project_id}/items": {"topic": "security", "title": "x"},
    "POST " + API + "projects/{project_id}/roles": {"role_code": "security_manager"},
}
QUERY = {API + "projects/{project_id}/link-candidates": "?kind=safety_incident"}
CASES = [
    Case("register", of("shared", "items")),
    Case("register page", of("shared", "items?offset=1&limit=1")),
    Case("register of a topic", of("shared", "items?topic=fire&status=met")),
    Case("register on a day", of("shared", "items?today=2026-05-01")),
    Case("register past the end", of("shared", "items?offset=10")),
    Case("register empty", of("own", "items?topic=welfare"), who="lead"),
    Case("register with a link", of("mine", "items"), who="admin", by="python"),
    Case("register stranger", of("shared", "items"), who="stranger", expect=404),
    Case("register field worker", of("shared", "items"), who="field_worker", expect=403),
    Case("entry", of("shared", f"items/{PLAIN}")),
    Case("entry done", of("shared", f"items/{DONE}")),
    Case("entry of another project", of("shared", f"items/{FOREIGN}"), expect=404, by="python"),
    Case("entry with a link", of("mine", f"items/{LINKED}"), who="admin", by="python"),
    Case("roles", of("shared", "roles")),
    Case("roles on a day", of("shared", "roles?today=2027-07-01")),
    Case("roles none", of("mine", "roles")),
    Case("roles stranger", of("shared", "roles"), who="stranger", expect=404),
]
CASES += [
    Case(
        f"candidates, {kind}",
        of("shared", f"link-candidates?kind={kind}"),
        check=lambda body: body["total"] >= 1,
    )
    for kind in (
        "safety_incident", "permit_condition", "safety_observation", "hse_ptw", "hse_jsa", "hse_audit",
        "hse_capa", "quality_inspection", "cc_inspection",
    )
]  # fmt: skip
CASES += [
    Case(
        "candidates by text",
        of("shared", "link-candidates?kind=safety_incident&q=%20GER%C3%9CST%20"),
        check=lambda body: [item["number"] for item in body["items"]] == ["I-1"],
    ),
    Case("candidates by status", of("shared", "link-candidates?kind=safety_incident&q=closed")),
    Case("candidates, none found", of("shared", "link-candidates?kind=hse_jsa&q=zzz"), check=lambda b: b["total"] == 0),
    Case(
        "candidates of an unknown kind", of("shared", "link-candidates?kind=nothing"), check=lambda b: b["total"] == 0
    ),
    Case("candidates of a project without", of("mine", "link-candidates?kind=hse_capa")),
    Case("candidates without a kind", of("shared", "link-candidates"), expect=422, by="python"),
    Case("candidates stranger", of("shared", "link-candidates?kind=hse_capa"), who="stranger", expect=404),
]


def marked(starts: str, pinned: str | None) -> object:
    def check(body: dict[str, Any]) -> bool:
        items = {(item["source"], item["id"]): item for item in body["items"]}
        return (
            [id for (_, id), item in items.items() if item["default"]] == [starts]
            and [id for (_, id), item in items.items() if item["pinned"]] == ([pinned] if pinned else [])
            and all("phases" not in item for item in items.values())
        )

    return check


OFFERED = API + "projects/{mine}/catalogues"
CASES += [
    *catalogues.listed(of("shared", "catalogues"), 4),
    Case("catalogues, the pinned one", OFFERED, check=marked("neutral", "neutral")),
    Case("catalogues of Germany", OFFERED, before=catalogues.of_country("DE"), check=marked("de", "neutral")),
    Case("catalogues, another one pinned", OFFERED, before=catalogues.pin("oe_hsef_frame", code="de_by")),
    Case(
        "a catalogue that extends another",
        of("mine", "catalogue"),
        check=lambda body: body["id"] == "de_by" and body["link_kinds"] and body["item_statuses"],
    ),
    Case("catalogues, stranger", of("shared", "catalogues"), who="stranger", expect=404),
    # The country put back, the catalogue the cases of a pin begin with.
    Case("catalogues without a country", OFFERED, before=catalogues.of_country(None), check=marked("neutral", "de_by")),
    Case("catalogues, neutral again", OFFERED, before=catalogues.pin("oe_hsef_frame")),
    *catalogues.pinned("oe_hsef_frame", API + "projects/{}/catalogue", 200),
    Case("catalogues, nothing pinned", OFFERED, check=marked("neutral", None)),
    *catalogues.by_country(API + "projects/{}/catalogue"),
]


def sql(*statements: str) -> Any:
    """Rows changed before a case. "{shared}", "{own}" and "{admin}" are ids."""

    async def change(world: World) -> None:
        names = {f"{{{name}}}": value for name, value in (world.people | world.projects).items()}
        for statement in statements:
            for name, value in names.items():
                statement = statement.replace(name, str(value))
            await world.db.execute(statement)

    return change


def ready(name: str, method: str, path: str, *statements: str, **how: Any) -> Case:
    """A case that prepares rows and has them put back."""
    return Case(name, path, method=method, before=sql(*statements), borrowed=True, **how)


def said(code: str) -> Any:
    return lambda body: body["detail"]["code"] == code


def send(name: str, method: str, tail: str, project: str = "shared", **how: Any) -> Case:
    return Case(name, of(project, tail), method=method, **how)


def refused(name: str, method: str, tail: str, code: str, status: int, **how: Any) -> Case:
    return send(name, method, tail, expect=status, check=said(code), **how)


HEARD = "oe_integrations_delivery"


def told(events: int = 1) -> dict[str, int]:
    return {f"INSERT {HEARD}": events, f"UPDATE {HEARD}": events}


TOUCHED = {"UPDATE oe_hsef_frame": 1}
LOGGED = {"INSERT oe_activity_log": 1}
ADDED, ALTERED = {"INSERT oe_hsef_item": 1}, {"UPDATE oe_hsef_item": 1}
GERMAN = {"Accept-Language": "de"}

FRAME_OF = "UPDATE oe_hsef_frame SET {} WHERE project_id = '{{shared}}'"
OF_GERMANY = FRAME_OF.format("catalogue_id = 'de'")
BUSY = FRAME_OF.format(
    "catalogue_id = 'de', duration_working_days = 40, peak_workers = 25, employers_count = 3, "
    "planned_start = '2026-06-05', hazardous_works_assessed = true"
)
BINDING = FRAME_OF.format("state = 'binding'")
IN_REVIEW = FRAME_OF.format("state = 'in_review', submitted_by = '{admin}'")
OF_ANOTHER = FRAME_OF.format(f"state = 'in_review', submitted_by = '{UNKNOWN}'")
NO_FRAME = (
    "DELETE FROM oe_hsef_item WHERE project_id = '{own}'",
    "DELETE FROM oe_hsef_role WHERE project_id = '{own}'",
    "DELETE FROM oe_hsef_frame WHERE project_id = '{own}'",
)
#: The permit condition of `arrive` as one that concerns safety.
CONDITION = (
    "UPDATE oe_permits_condition SET topic = 'hse', confirmed = true, status = 'open', trigger = 'before_start' "
    f"WHERE id = '{ID.format(104)}'"
)
REPRESENTED = (
    "UPDATE oe_hsef_role SET role_code = 'owner_hse_representative', status = 'appointed', "
    f"appointed_on = '2026-01-01', ends_on = NULL WHERE id = '{ID.format(34)}'"
)

CASES += [
    send("frame", "GET", "frame"),
    Case(
        "frame of Germany",
        of("shared", "frame"),
        before=sql(BUSY),
        borrowed=True,
        check=lambda b: b["duties"]["plan"] is True and b["catalogue"]["id"] == "de",
    ),
    ready(
        "frame not started",
        "GET",
        of("own", "frame"),
        *NO_FRAME,
        who="lead",
        check=lambda b: b["frame"] is None and b["duties"] is None,
    ),
    send("frame stranger", "GET", "frame", who="stranger", expect=404),
    send("frame started already", "POST", "frame", expect=201, leaves={}),
    ready(
        "frame started",
        "POST",
        of("own", "frame"),
        *NO_FRAME,
        who="lead",
        expect=201,
        leaves={"INSERT oe_hsef_frame": 1},
    ),
    send("frame start stranger", "POST", "frame", who="stranger", expect=404, leaves={}),
    send(
        "facts",
        "PATCH",
        "frame",
        body={
            "duration_working_days": 40,
            "peak_workers": 25,
            "employers_count": 3,
            "planned_start": "2027-06-01",
            "plan_status": "issued",
        },
        leaves=TOUCHED,
    ),
    ready(
        "hazardous works",
        "PATCH",
        of("shared", "frame"),
        OF_GERMANY,
        body={"hazardous_work_codes": ["excavation_deep", "excavation_deep"], "hazardous_works_assessed": True},
        check=lambda b: b["hazardous_work_codes"] == ["excavation_deep"],
        leaves=TOUCHED,
    ),
    send("facts unchanged", "PATCH", "frame", body={"notes": "", "plan_status": None}, leaves={}),
    refused(
        "unknown hazardous work",
        "PATCH",
        "frame",
        "unknown_hazardous_work",
        422,
        body={"hazardous_work_codes": ["nothing"]},
        leaves={},
    ),
    send("facts out of range", "PATCH", "frame", body={"peak_workers": -1}, expect=422, by="python", leaves={}),
    ready(
        "facts of a binding frame",
        "PATCH",
        of("shared", "frame"),
        BINDING,
        body={"notes": "x"},
        expect=409,
        check=said("frame_not_editable"),
        leaves={},
    ),
    send("facts stranger", "PATCH", "frame", body={"notes": "x"}, who="stranger", expect=404, leaves={}),
    send(
        "another catalogue",
        "PUT",
        "frame/catalogue",
        body={"source": "shipped", "catalogue_id": "de"},
        who="admin",
        leaves=TOUCHED,
    ),
    send(
        "the same catalogue",
        "PUT",
        "frame/catalogue",
        body={"source": "shipped", "catalogue_id": "neutral"},
        who="admin",
        leaves={},
    ),
    send(
        "no such catalogue",
        "PUT",
        "frame/catalogue",
        body={"source": "shipped", "catalogue_id": "zz"},
        who="admin",
        expect=404,
        by="python",
        leaves={},
    ),
    ready(
        "templates",
        "POST",
        of("shared", "frame/apply-templates"),
        OF_GERMANY,
        who="admin",
        check=lambda b: b["created"] > 0,
    ),
    ready(
        "templates with all duties",
        "POST",
        of("shared", "frame/apply-templates"),
        BUSY,
        who="admin",
        check=lambda b: b["created"] > 0,
        headers=GERMAN,
    ),
    send("templates of the neutral catalogue", "POST", "frame/apply-templates", who="admin"),
    ready(
        "templates of a binding frame",
        "POST",
        of("shared", "frame/apply-templates"),
        BINDING,
        who="admin",
        expect=409,
        check=said("frame_not_editable"),
        leaves={},
    ),
    send("templates stranger", "POST", "frame/apply-templates", who="stranger", expect=404, leaves={}),
    ready(
        "permit conditions taken over",
        "POST",
        of("shared", "frame/consolidate-permit-conditions"),
        CONDITION,
        check=lambda b: b == {"created": 1, "already_linked": 0},
        leaves={**ADDED, "INSERT oe_hsef_link": 1},
    ),
    send(
        "no permit conditions",
        "POST",
        "frame/consolidate-permit-conditions",
        check=lambda b: b["created"] == 0,
        leaves={},
    ),
    send("conditions stranger", "POST", "frame/consolidate-permit-conditions", who="stranger", expect=404, leaves={}),
    ready(
        "submitted",
        "POST",
        of("shared", "frame/submit"),
        REPRESENTED,
        who="admin",
        check=lambda b: b["state"] == "in_review",
        leaves={**TOUCHED, **LOGGED, **told()},
    ),
    refused("submitted unfinished", "POST", "frame/submit", "frame_incomplete", 422, who="admin", leaves={}),
    ready(
        "submitted twice",
        "POST",
        of("shared", "frame/submit"),
        IN_REVIEW,
        who="admin",
        expect=409,
        check=said("invalid_transition"),
        leaves={},
    ),
    send("submit stranger", "POST", "frame/submit", who="stranger", expect=404, leaves={}),
    ready(
        "approved",
        "POST",
        of("shared", "frame/approve"),
        OF_ANOTHER,
        who="admin",
        check=lambda b: b["state"] == "binding",
        leaves={**TOUCHED, **LOGGED, **told(2)},
    ),
    ready(
        "approved by the submitter",
        "POST",
        of("shared", "frame/approve"),
        IN_REVIEW,
        who="admin",
        expect=403,
        check=said("approver_is_submitter"),
        leaves={},
    ),
    refused("approved a draft", "POST", "frame/approve", "invalid_transition", 409, who="admin", leaves={}),
    send("approve stranger", "POST", "frame/approve", who="stranger", expect=404, leaves={}),
    ready(
        "revised",
        "POST",
        of("shared", "frame/revise"),
        BINDING,
        who="admin",
        body={"note": "new crane"},
        check=lambda b: b["state"] == "revising",
        leaves={**TOUCHED, **LOGGED, **told()},
    ),
    refused("revised a draft", "POST", "frame/revise", "invalid_transition", 409, who="admin", body={}, leaves={}),
    send("revise stranger", "POST", "frame/revise", who="stranger", body={}, expect=404, leaves={}),
    send(
        "new entry",
        "POST",
        "items",
        body={
            "topic": "security",
            "title": "Fence Δ",
            "due_date": "2027-03-01",
            "audience": ["owner"],
            "responsible_user_id": "{ann}",
        },
        expect=201,
        leaves=ADDED,
    ),
    send("new entry, least", "POST", "items", body={"topic": "security", "title": "x"}, expect=201, leaves=ADDED),
    refused(
        "entry of an unknown topic",
        "POST",
        "items",
        "unknown_topic",
        422,
        body={"topic": "nothing", "title": "x"},
        leaves={},
    ),
    refused(
        "entry for an outsider",
        "POST",
        "items",
        "user_not_in_project",
        422,
        body={"topic": "security", "title": "x", "responsible_user_id": "{stranger}"},
        leaves={},
    ),
    send("entry without a title", "POST", "items", body={"topic": "security"}, expect=422, by="python", leaves={}),
    send(
        "new entry stranger",
        "POST",
        "items",
        body={"topic": "security", "title": "x"},
        who="stranger",
        expect=404,
        leaves={},
    ),
    send(
        "entry changed",
        "PATCH",
        f"items/{PLAIN}",
        body={
            "title": "changed",
            "status": "in_progress",
            "due_date": None,
            "responsible_user_id": None,
            "audience": ["operator"],
            "obligation": "recommended",
            "in_tender_documents": False,
        },
        leaves=ALTERED,
    ),
    send("entry unchanged", "PATCH", f"items/{PLAIN}", body={"target_text": "all", "title": None}, leaves={}),
    refused("closed entry changed", "PATCH", f"items/{DONE}", "item_closed", 409, body={"status": "open"}, leaves={}),
    refused("no such entry", "PATCH", f"items/{UNKNOWN}", "item_not_found", 404, body={"title": "x"}, leaves={}),
    refused("entry of another", "PATCH", f"items/{FOREIGN}", "item_not_found", 404, body={"title": "x"}, leaves={}),
    send(
        "entry changed by a stranger",
        "PATCH",
        f"items/{PLAIN}",
        body={"title": "x"},
        who="stranger",
        expect=404,
        leaves={},
    ),
    send("met", "POST", f"items/{PLAIN}/meet", body={}, check=lambda b: b["status"] == "met", leaves=ALTERED),
    send(
        "met on a day",
        "POST",
        f"items/{PLAIN}/meet",
        body={"met_on": "2026-05-02", "evidence_note": "seen"},
        leaves=ALTERED,
    ),
    refused(
        "met in the future",
        "POST",
        f"items/{PLAIN}/meet",
        "date_in_future",
        422,
        body={"met_on": "2099-01-01"},
        leaves={},
    ),
    refused("met though waived", "POST", f"items/{BARE}/meet", "item_closed", 409, body={}, leaves={}),
    refused("no entry to meet", "POST", f"items/{UNKNOWN}/meet", "item_not_found", 404, body={}, leaves={}),
    send("meet stranger", "POST", f"items/{PLAIN}/meet", body={}, who="stranger", expect=404, leaves={}),
    send(
        "waived",
        "POST",
        f"items/{PLAIN}/waive",
        body={"reason": "not on this site"},
        who="admin",
        leaves={**ALTERED, **LOGGED},
    ),
    send(
        "not applicable",
        "POST",
        f"items/{PLAIN}/waive",
        body={"reason": "none", "not_applicable": True},
        who="admin",
        check=lambda b: b["status"] == "not_applicable",
        leaves={**ALTERED, **LOGGED},
    ),
    ready(
        "waived by its author",
        "POST",
        of("shared", f"items/{PLAIN}/waive"),
        f"UPDATE oe_hsef_item SET created_by = '{{admin}}' WHERE id = '{PLAIN}'",
        who="admin",
        body={"reason": "mine"},
        expect=403,
        check=said("waiver_by_author"),
        leaves={},
    ),
    refused(
        "waived though met",
        "POST",
        f"items/{DONE}/waive",
        "item_closed",
        409,
        body={"reason": "late"},
        who="admin",
        leaves={},
    ),
    send(
        "waived without a reason",
        "POST",
        f"items/{PLAIN}/waive",
        body={"reason": "x"},
        who="admin",
        expect=422,
        by="python",
        leaves={},
    ),
    refused(
        "no entry to waive",
        "POST",
        f"items/{UNKNOWN}/waive",
        "item_not_found",
        404,
        body={"reason": "none"},
        who="admin",
        leaves={},
    ),
    send("reopened", "POST", f"items/{BARE}/reopen", check=lambda b: b["status"] == "open", leaves=ALTERED),
    send("reopened open", "POST", f"items/{PLAIN}/reopen", leaves={}),
    refused("no entry to reopen", "POST", f"items/{UNKNOWN}/reopen", "item_not_found", 404, leaves={}),
    send("reopen stranger", "POST", f"items/{BARE}/reopen", who="stranger", expect=404, leaves={}),
    send("entry removed", "DELETE", f"items/{PLAIN}", expect=204, leaves={"DELETE oe_hsef_item": 1}),
    ready(
        "template entry removed",
        "DELETE",
        of("shared", f"items/{PLAIN}"),
        f"UPDATE oe_hsef_item SET source = 'template' WHERE id = '{PLAIN}'",
        expect=409,
        check=said("template_item_not_deletable"),
        leaves={},
    ),
    refused("no entry to remove", "DELETE", f"items/{UNKNOWN}", "item_not_found", 404, leaves={}),
    send("remove stranger", "DELETE", f"items/{PLAIN}", who="stranger", expect=404, leaves={}),
    send(
        "new role",
        "POST",
        "roles",
        body={
            "role_code": "security_manager",
            "person_user_id": "{ann}",
            "status": "appointed",
            "appointed_on": "2026-01-01",
            "contact_id": UNKNOWN,
            "qualification": "card",
        },
        expect=201,
        leaves={"INSERT oe_hsef_role": 1},
    ),
    refused("unknown role", "POST", "roles", "unknown_role", 422, body={"role_code": "nobody"}, leaves={}),
    refused(
        "role ends before it starts",
        "POST",
        "roles",
        "role_dates_inverted",
        422,
        body={"role_code": "security_manager", "appointed_on": "2026-02-01", "ends_on": "2026-01-01"},
        leaves={},
    ),
    refused(
        "appointed without a day",
        "POST",
        "roles",
        "appointed_without_date",
        422,
        body={"role_code": "security_manager", "status": "appointed"},
        leaves={},
    ),
    refused(
        "appointed nobody",
        "POST",
        "roles",
        "role_without_person",
        422,
        body={
            "role_code": "security_manager",
            "status": "appointed",
            "appointed_on": "2026-01-01",
            "person_name": "  ",
        },
        leaves={},
    ),
    refused(
        "role for an outsider",
        "POST",
        "roles",
        "user_not_in_project",
        422,
        body={"role_code": "security_manager", "person_user_id": "{stranger}"},
        leaves={},
    ),
    send(
        "new role stranger",
        "POST",
        "roles",
        body={"role_code": "security_manager"},
        who="stranger",
        expect=404,
        leaves={},
    ),
    send(
        "role changed",
        "PATCH",
        f"roles/{ID.format(31)}",
        body={"organisation": "firm", "ends_on": "2030-01-01", "note": None, "contact_id": UNKNOWN},
        leaves={"UPDATE oe_hsef_role": 1},
    ),
    send("role unchanged", "PATCH", f"roles/{ID.format(31)}", body={"person_name": "person"}, leaves={}),
    refused(
        "role dates turned round",
        "PATCH",
        f"roles/{ID.format(31)}",
        "role_dates_inverted",
        422,
        body={"ends_on": "2000-01-01"},
        leaves={},
    ),
    refused("no such role", "PATCH", f"roles/{UNKNOWN}", "role_not_found", 404, body={"note": "x"}, leaves={}),
    send("role stranger", "PATCH", f"roles/{ID.format(31)}", body={"note": "x"}, who="stranger", expect=404, leaves={}),
    send("role removed", "DELETE", f"roles/{ID.format(31)}", expect=204, leaves={"DELETE oe_hsef_role": 1}),
    refused("no role to remove", "DELETE", f"roles/{UNKNOWN}", "role_not_found", 404, leaves={}),
    send("remove role stranger", "DELETE", f"roles/{ID.format(31)}", who="stranger", expect=404, leaves={}),
    send("summary", "GET", "summary", check=lambda b: b["incidents_serious_open_unlinked"] == 1),
    ready(
        "summary with a condition",
        "GET",
        of("shared", "summary?today=2026-08-01"),
        CONDITION,
        check=lambda b: b["permit_conditions_hse_overdue"] == 1,
    ),
    send("summary of a project without records", "GET", "summary", project="mine", who="admin"),
    send("summary stranger", "GET", "summary", who="stranger", expect=404),
    send("readiness", "GET", "readiness"),
    ready("readiness with duties", "GET", of("shared", "readiness?today=2026-05-25"), BUSY, CONDITION),
    ready(
        "readiness before the frame",
        "GET",
        of("own", "readiness"),
        *NO_FRAME,
        who="lead",
        expect=404,
        check=said("frame_missing"),
    ),
    send("readiness on no day", "GET", "readiness?today=never", expect=422, by="python"),
    send("readiness stranger", "GET", "readiness", who="stranger", expect=404),
    send("validation", "GET", "validation?today=2026-05-25"),
    ready(
        "validation with duties",
        "GET",
        of("shared", "validation?today=2026-05-25"),
        BUSY,
        CONDITION,
        check=lambda b: any(not item["passed"] for item in b["items"]),
    ),
    ready("validation, German", "GET", of("shared", "validation?today=2027-07-01"), BUSY, CONDITION, headers=GERMAN),
    ready(
        "validation before the frame",
        "GET",
        of("own", "validation"),
        *NO_FRAME,
        who="lead",
        expect=404,
        check=said("frame_missing"),
    ),
    send("validation stranger", "GET", "validation", who="stranger", expect=404),
]

#: What every request that gets this far is told, on the rows as they are seeded.
ALWAYS = {
    f"POST {API}projects/{{project_id}}/frame/submit": 422,
    f"POST {API}projects/{{project_id}}/frame/approve": 409,
    f"POST {API}projects/{{project_id}}/frame/revise": 409,
}
EMPTY = [Case("no entries", API + "projects/{shared}/items", check=lambda body: body["total"] == 0)]
LARGE = [API + "projects/{shared}/items"]
