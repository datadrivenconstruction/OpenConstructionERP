"""Documents: photos, drawing sheets, links to model elements and shared links."""

from datetime import UTC, datetime, timedelta

from kit import (
    UNKNOWN,
    Case,
    Reader,
    World,
    as_sent,
)

PHOTO, LINK, FILE = "oe_documents_photo", "oe_documents_bim_link", "oe_documents_document"
MODEL, ELEMENT = "oe_bim_model", "oe_bim_element"
SHEET, FOLDER = "oe_documents_sheet", "oe_documents_folder"
SHARED, EVENT = "oe_documents_share_link", "oe_documents_share_link_event"
ORG, CONTAINER, REVISION = "oe_cde_project_org", "oe_cde_container", "oe_cde_revision"
TABLES = [LINK, EVENT, SHARED, FOLDER, SHEET, PHOTO, REVISION, CONTAINER, ORG, FILE, ELEMENT, MODEL]
PHOTOS = "/api/v1/documents/photos/{}"
LINKS = "/api/v1/documents/bim-links/"
ID = "d0c50000-0000-4000-8021-{:012d}"
OURS, THEIRS, ARCHIVED = ID.format(1), ID.format(2), ID.format(3)
PLAN, THEIR_PLAN, LINKED = ID.format(11), ID.format(12), ID.format(13)
WALL, SLAB, THEIR_WALL = ID.format(21), ID.format(22), ID.format(23)
SHEETS = "/api/v1/documents/sheets/{}"
SHEET_A, SHEET_B, SHEET_C, SHEET_B2 = (ID.format(31 + n) for n in range(4))
THEIR_SHEET, ROUND, TRIP = ID.format(35), ID.format(36), ID.format(37)
DOOR, THEIR_DOOR = ID.format(41), ID.format(42)
OPEN, LOCKED, GONE, LOOSE, THEIR_LINK = (ID.format(51 + n) for n in range(5))
START = datetime(2026, 3, 2, 8, 0, 0, tzinfo=UTC)


async def seed_reads(world: World) -> None:
    projects, when = world.projects, (START + timedelta(hours=hour, microseconds=hour % 2) for hour in range(1000))
    for project in ("shared", "own", "company", "foreign", "archived"):
        for caption, category, taken in (
            (" Rohbau ", "progress", START),
            ("rohbau", "site", None),
            (None, "site", START - timedelta(days=400)),
            ("", "defect", None),
            (f"Dach 50% {project}", "aerial", START + timedelta(days=900)),
        ):
            await world.fill(
                PHOTO, project_id=projects[project], filename=f"IMG_{category}.jpg", file_path="x/b.jpg",
                category=category, caption=caption, taken_at=taken, tags='["roof", "Süd"]' if caption else "[]",
                metadata="{}", gps_lat=48.5, gps_lon=-9.25, thumbnail_path="t.jpg" if taken else None,
                created_at=next(when),
            )  # fmt: skip
    team = await world.add("oe_teams_team", project_id=projects["company"], name="documents org", metadata="{}")
    await world.add("oe_teams_membership", team_id=team, user_id=world.people["lead"], role="member")
    orgs = {}
    for code, of_team in (("OWN", team), ("OTH", None)):
        orgs[code] = await world.fill(
            ORG, project_id=projects["company"], name=code, code=code, status="active", team_id=of_team
        )
    files = {}
    for name, category, size, state, org in (
        ("free", "drawing", 1_363_149, "wip", None),
        ("ours", "drawing", 5, "wip", "OWN"),
        ("theirs", "contract", 700_000, "wip", "OTH"),
        ("theirs shared", "permit", 10, "shared", "OTH"),
        ("theirs by container", "other", 20, None, "OTH"),
        ("late", "photo", 0, None, None),
    ):
        files[name] = await world.fill(
            FILE, project_id=projects["company"], name=name, category=category, file_size=size, cde_state=state,
            owner_org_id=orgs.get(org), tags="[]", metadata="{}", created_at=next(when),
        )  # fmt: skip
    container = await world.fill(CONTAINER, project_id=projects["company"], container_code="DOC-1", cde_state="wip")
    await world.fill(REVISION, container_id=container, document_id=files["theirs by container"])
    for ident, project, page, previous, extraction in (
        (SHEET_A, "shared", 1, UNKNOWN, '{"extraction": {"needs_review": true}}'),
        (SHEET_B, "shared", 1, SHEET_A, '{"extraction": {"needs_review": false}, "ü": 1}'),
        (SHEET_B2, "shared", 2, SHEET_A, "{}"),
        (SHEET_C, "shared", 3, SHEET_B, '{"extraction": null}'),
        (THEIR_SHEET, "foreign", 1, None, "{}"),
        (ROUND, "mine", 1, TRIP, "{}"),
        (TRIP, "mine", 1, ROUND, "{}"),
    ):
        await world.fill(
            SHEET, id=ident, project_id=projects[project], document_id=PLAN if page == 1 else "", page_number=page,
            sheet_number=f"A-{page}", discipline={1: "Structural", 2: "Architectural"}.get(page), revision=f"P{page}",
            revision_date=START if page == 1 else None, is_current=page == 3, previous_version_id=previous,
            metadata=extraction, created_at=next(when),
        )  # fmt: skip
    for ident, project in ((DOOR, "mine"), (THEIR_DOOR, "foreign")):
        await world.fill(FOLDER, id=ident, project_id=projects[project], code="A", name="A", source="manual")
    for ident, project, folder, revoked, password in (
        (OPEN, "mine", DOOR, False, None),
        (LOCKED, "mine", DOOR, False, "hash"),
        (GONE, "mine", DOOR, True, None),
        (LOOSE, None, None, False, None),
        (THEIR_LINK, "foreign", THEIR_DOOR, False, None),
    ):
        await world.fill(
            SHARED, id=ident, project_id=projects.get(project), folder_id=folder, scope="folder", token=f"t-{ident}",
            revoked=revoked, password_hash=password, filter_spec="{}", created_by=world.people["ann"],
            expires_at=START if password else None, download_count=3, created_at=next(when),
        )  # fmt: skip
    for action in ("view", "download", "refused"):
        await world.fill(
            EVENT, link_id=OPEN, action=action, target_kind="document", guest_name="Gast", created_at=next(when)
        )


async def seed(world: World) -> None:
    await seed_reads(world)
    for ident, project in ((OURS, "shared"), (THEIRS, "foreign"), (ARCHIVED, "archived")):
        await world.fill(
            PHOTO, id=ident, project_id=world.projects[project], filename="Ü.jpg", file_path="x/a.jpg",
            category="site", tags='["roof"]', metadata='{"w": 2}',
        )  # fmt: skip
    for ident, project in ((PLAN, "mine"), (THEIR_PLAN, "foreign"), (LINKED, "mine")):
        await world.fill(FILE, id=ident, project_id=world.projects[project], name="Plan", tags="[]", metadata="{}")
    models = {}
    for project in ("mine", "foreign"):
        models[project] = await world.fill(
            MODEL, project_id=world.projects[project], name=f"Model {project}", metadata="{}"
        )
    for ident, project in ((WALL, "mine"), (SLAB, "mine"), (THEIR_WALL, "foreign")):
        await world.fill(
            ELEMENT, id=ident, model_id=models[project], stable_id=ident, properties="{}", quantities="{}",
            metadata="{}",
        )  # fmt: skip
    await world.fill(LINK, document_id=LINKED, bim_element_id=WALL, link_type="manual", metadata="{}")


def patch(name: str, ident: str, body: dict, expect: int = 200, **how) -> Case:
    how.setdefault("leaves", {f"UPDATE {PHOTO}": 1} if expect == 200 else {})
    return Case(f"photo, {name}", PHOTOS.format(ident), method="PATCH", body=body, expect=expect, **how)


def link(name: str, document: str, element: str, expect: int = 201, **how) -> Case:
    how.setdefault("leaves", {f"INSERT {LINK}": 1} if expect == 201 else {})
    body = {"document_id": document, "bim_element_id": element, **how.pop("more", {})}
    return Case(f"link, {name}", LINKS, method="POST", body=body, expect=expect, **how)


CASES = [
    patch("every field", OURS, {"caption": " Nordseite ", "tags": [" Dach ", "OG1"], "category": "defect"}),
    patch("cleared", OURS, {"caption": None, "location_id": None}),
    patch("nothing", OURS, {}, leaves={}),
    patch("in an archived project", ARCHIVED, {"caption": "x"}, 404, by="python"),
    patch("placed", OURS, {"location_id": UNKNOWN}, 422, by="python"),
    patch("another category", OURS, {"category": "party"}, 422, by="python"),
    patch("of a foreign project", THEIRS, {"caption": "x"}, 404, by="python"),
    patch("unknown", UNKNOWN, {"caption": "x"}, 404, by="python"),
    patch("as viewer", OURS, {"caption": "x"}, 403, who="viewer"),
    patch("from outside", OURS, {"caption": "x"}, 404, who="stranger", by="python"),
    link("bare", PLAN, SLAB),
    link(
        "every field",
        PLAN,
        WALL,
        more={"link_type": "auto", "confidence": "0.8", "region_bbox": {"x": 1, "y": 2.5}, "metadata": {"page": 3}},
    ),
    link("twice", LINKED, WALL, 409, by="python"),
    link("a document of a foreign project", THEIR_PLAN, SLAB, 404, by="python"),
    link("an element of a foreign project", PLAN, THEIR_WALL, 404, by="python"),
    link("an unknown document", UNKNOWN, SLAB, 404, by="python"),
    link("an unknown element", PLAN, UNKNOWN, 404, by="python"),
    link("a type too long", PLAN, SLAB, 422, more={"link_type": "x" * 51}, by="python"),
    link("as viewer", PLAN, SLAB, 403, who="viewer"),
    link("from outside", PLAN, SLAB, 404, who="stranger", by="python"),
]

OF_SHARED, OF_COMPANY = "?project_id={shared}", "?project_id={company}"
FIRST = "/api/v1/documents/"
FOLDERS, AUDITS = FIRST + "folders/{}/share-links/", FIRST + "share-links/by-id/{}/events/"


def python(name: str, path: str, expect: int = 422, **how) -> Case:
    return Case(name, path, expect=expect, by="python", **how)


def total(count: int):
    return lambda body: body["total"] == count


def tagged(count: int):
    return lambda body: len(body["items"]) == count


def ids(*wanted: str):
    return lambda body: [row["id"] for row in body["history"]] == list(wanted)


CASES += [
    Case("summary", FIRST + "summary/" + OF_COMPANY, who="lead", check=total(4)),
    Case("summary for an administrator", FIRST + "summary/" + OF_COMPANY, who="admin", check=total(6)),
    Case("summary for the owner", FIRST + "summary/" + OF_COMPANY, who="ben", check=total(6)),
    Case("summary of a foreign project", FIRST + "summary/" + OF_COMPANY, who="stranger", expect=404),
    Case("summary of another project", FIRST + "summary/" + OF_SHARED, who="viewer"),
    Case("photos", PHOTOS.format("") + OF_COMPANY, check=total(5), who="lead"),
    Case("photos, a page", PHOTOS.format("") + OF_COMPANY + "&limit=2&offset=1", who="lead"),
    Case("photos of a category", PHOTOS.format("") + OF_COMPANY + "&category=aerial", check=total(1), who="lead"),
    Case("photos of no category", PHOTOS.format("") + OF_COMPANY + "&category=", check=total(0), who="lead"),
    Case("photos with a tag", PHOTOS.format("") + OF_COMPANY + "&tag=roof", check=tagged(3), who="lead"),
    Case("photos, a page with a tag", PHOTOS.format("") + OF_COMPANY + "&tag=roof&limit=2", check=total(5), who="lead"),
    Case("photos with an empty tag", PHOTOS.format("") + OF_COMPANY + "&tag=", check=total(5), who="lead"),
    Case("photos searched", PHOTOS.format("") + OF_COMPANY + "&search=ROHBAU", check=total(2), who="lead"),
    Case(
        "photos searched by a pattern",
        PHOTOS.format("") + OF_COMPANY + "&search=50%25_company",
        check=total(1),
        who="lead",
    ),
    Case("photos searched for nothing", PHOTOS.format("") + OF_COMPANY + "&search=", check=total(5), who="lead"),
    Case("photos of a place", PHOTOS.format("") + OF_COMPANY + "&location_id=" + UNKNOWN, check=total(0), who="lead"),
    Case("photos with empty days", PHOTOS.format("") + OF_COMPANY + "&date_from=&date_to=", check=total(5), who="lead"),
    Case("photos of a foreign project", PHOTOS.format("") + "?project_id={foreign}", who="stranger", expect=404),
    python("photos since a day", PHOTOS.format("") + OF_COMPANY + "&date_from=2026-03-02", 200, who="lead"),
    python("photos, a day that is none", PHOTOS.format("") + OF_COMPANY + "&date_to=soon", 200, who="lead"),
    python("photos, too many", PHOTOS.format("") + OF_COMPANY + "&limit=501", who="lead"),
    python("photos of a place that is none", PHOTOS.format("") + OF_COMPANY + "&location_id=x", who="lead"),
    Case("photo timeline", PHOTOS.format("timeline/") + OF_COMPANY, check=total(5), who="lead"),
    Case("photo timeline, foreign", PHOTOS.format("timeline/") + "?project_id={foreign}", who="stranger", expect=404),
    Case("recent photos", PHOTOS.format("recent/")),
    Case("recent photos of a manager", PHOTOS.format("recent/"), who="lead"),
    Case("recent photos of a company", PHOTOS.format("recent/"), who="clerk"),
    Case("recent photos of an outsider", PHOTOS.format("recent/"), who="stranger", check=lambda body: body == []),
    Case("recent photos of an administrator", PHOTOS.format("recent/?limit=48"), who="admin"),
    Case("recent photos, one", PHOTOS.format("recent/?limit=1"), check=lambda body: len(body) == 1),
    Case(
        "recent photos of a project",
        PHOTOS.format("recent/") + OF_SHARED,
        check=lambda body: [(row["caption"] or "").strip().lower() for row in body].count("rohbau") == 1,
    ),
    Case("recent photos, foreign", PHOTOS.format("recent/") + "?project_id={foreign}", check=lambda body: body == []),
    python("recent photos, too many", PHOTOS.format("recent/?limit=49")),
    python("recent photos, none", PHOTOS.format("recent/?limit=0")),
    Case("photo", PHOTOS.format(OURS), who="viewer"),
    python("photo, foreign", PHOTOS.format(THEIRS), 404),
    python("photo, unknown", PHOTOS.format(UNKNOWN), 404),
    Case("sheets", SHEETS.format("") + OF_SHARED, check=total(4)),
    Case("sheets, a page", SHEETS.format("") + OF_SHARED + "&limit=2&offset=1", check=total(4)),
    Case("sheets of a discipline", SHEETS.format("") + OF_SHARED + "&discipline=Structural", check=total(2)),
    Case("sheets of a revision", SHEETS.format("") + OF_SHARED + "&revision=P2", check=total(1)),
    Case("sheets of a document", SHEETS.format("") + OF_SHARED + "&document_id=" + PLAN, check=total(2)),
    Case("sheets, the current ones", SHEETS.format("") + OF_SHARED + "&current_only=true", check=total(1)),
    Case("sheets to review", SHEETS.format("") + OF_SHARED + "&needs_review=true", check=total(1)),
    Case("sheets not to review", SHEETS.format("") + OF_SHARED + "&needs_review=false", check=total(3)),
    Case("sheets of a foreign project", SHEETS.format("") + "?project_id={foreign}", who="stranger", expect=404),
    python("sheets, a flag in words", SHEETS.format("") + OF_SHARED + "&needs_review=yes", 200),
    python("sheets, too many", SHEETS.format("") + OF_SHARED + "&limit=501"),
    Case(
        "disciplines",
        SHEETS.format("disciplines/") + OF_SHARED,
        check=lambda body: body == ["Architectural", "Structural"],
    ),
    Case("disciplines, foreign", SHEETS.format("disciplines/") + "?project_id={foreign}", who="stranger", expect=404),
    Case("sheet", SHEETS.format(SHEET_B)),
    python("sheet, foreign", SHEETS.format(THEIR_SHEET), 404),
    python("sheet, unknown", SHEETS.format(UNKNOWN), 404),
    Case("versions of the first", SHEETS.format(SHEET_A) + "/versions/", check=ids(SHEET_B, SHEET_B2, SHEET_C)),
    Case("versions of the last", SHEETS.format(SHEET_C) + "/versions/", check=ids(SHEET_A, SHEET_B, SHEET_B2)),
    python("versions in a circle", SHEETS.format(ROUND) + "/versions/", 200),
    python("versions, foreign", SHEETS.format(THEIR_SHEET) + "/versions/", 404),
    python("versions, unknown", SHEETS.format(UNKNOWN) + "/versions/", 404),
    Case("links of an element", LINKS + "?element_id=" + WALL, check=total(1)),
    Case("links of a document", LINKS + "?document_id=" + LINKED, check=total(1)),
    Case("links of a document without any", LINKS + "?document_id=" + PLAN, check=total(0)),
    python("links of both", LINKS + f"?document_id={PLAN}&element_id={WALL}"),
    python("links of nothing", LINKS),
    python("links of a foreign element", LINKS + "?element_id=" + THEIR_WALL, 404),
    python("links of a foreign document", LINKS + "?document_id=" + THEIR_PLAN, 404),
    python("links of an unknown element", LINKS + "?element_id=" + UNKNOWN, 404),
    Case("shared links of a folder", FOLDERS.format(DOOR), check=total(2)),
    Case("shared links of a folder, a page", FOLDERS.format(DOOR) + "?limit=1&offset=1", check=total(2)),
    python("shared links of a folder, too many", FOLDERS.format(DOOR) + "?limit=501"),
    python("shared links of a foreign folder", FOLDERS.format(THEIR_DOOR), 404),
    python("shared links of an unknown folder", FOLDERS.format(UNKNOWN), 404),
    Case("events of a shared link", AUDITS.format(OPEN), check=total(3)),
    Case("events of a shared link, a page", AUDITS.format(OPEN) + "?limit=1&offset=1", check=total(3)),
    Case("events of a revoked link", AUDITS.format(GONE), check=total(0)),
    python("events of a link of no project", AUDITS.format(LOOSE), 404),
    python("events of a foreign link", AUDITS.format(THEIR_LINK), 404),
    python("events of an unknown link", AUDITS.format(UNKNOWN), 404),
]
EMPTY = [
    Case("no photos", PHOTOS.format("") + OF_SHARED, check=total(0)),
    Case("no sheets", SHEETS.format("") + OF_SHARED, check=total(0)),
    Case("no recent photos", PHOTOS.format("recent/"), check=lambda body: body == []),
    Case("no documents", FIRST + "summary/" + OF_SHARED, check=total(0)),
]


# A create answers its objects as they were written, not in the order jsonb keeps.
CASES += [
    as_sent(CASES, "link, bare", "metadata"),
]

# Their records are in projects of ann. Python refuses the others in its own words.
READERS = dict.fromkeys(
    (
        LINKS,
        FIRST + "folders/{folder_id}/share-links/",
        FIRST + "share-links/by-id/{link_id}/events/",
    ),
    Reader(("ann",), refused=404),
)
