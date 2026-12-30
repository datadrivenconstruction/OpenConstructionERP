"""Documents: the details of a site photo and the link from a document to a model element."""

from kit import UNKNOWN, Case, World

PHOTO, LINK, FILE = "oe_documents_photo", "oe_documents_bim_link", "oe_documents_document"
MODEL, ELEMENT = "oe_bim_model", "oe_bim_element"
TABLES = [LINK, PHOTO, FILE, ELEMENT, MODEL]
PHOTOS = "/api/v1/documents/photos/{}"
LINKS = "/api/v1/documents/bim-links/"
ID = "d0c50000-0000-4000-8021-{:012d}"
OURS, THEIRS, ARCHIVED = ID.format(1), ID.format(2), ID.format(3)
PLAN, THEIR_PLAN, LINKED = ID.format(11), ID.format(12), ID.format(13)
WALL, SLAB, THEIR_WALL = ID.format(21), ID.format(22), ID.format(23)


async def seed(world: World) -> None:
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
    patch("placed", OURS, {"location_id": UNKNOWN}, 404, by="python"),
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
EMPTY: list[Case] = []
