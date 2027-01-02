"""HSE frame: the register of requirements, one entry, the responsibilities and the catalogue."""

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
    Case(
        "catalogues of Germany",
        OFFERED,
        before=catalogues.of_country("DE"),
        check=marked("de", "neutral"),
    ),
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
EMPTY = [Case("no entries", API + "projects/{shared}/items", check=lambda body: body["total"] == 0)]
LARGE = [API + "projects/{shared}/items"]
