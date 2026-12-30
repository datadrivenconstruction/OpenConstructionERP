"""The map: exact coordinates, ordering, who may see a project, pins from addresses."""

import json
from datetime import UTC, datetime
from decimal import Decimal

from kit import Case, World

TABLES = [
    "oe_geo_hub_tile_job",
    "oe_geo_hub_tileset",
    "oe_geo_hub_anchor",
    "oe_geo_hub_imagery_layer",
    "oe_geo_hub_terrain_source",
    "oe_geo_hub_geocode_cache",
    "oe_geo_hub_viewpoint",
    "oe_geo_hub_overlay",
    "oe_geo_hub_raster_overlay",
]
ROOT = "/api/v1/geo-hub/"
PROJECTS = ("shared", "own", "foreign", "company", "archived")
LISTS = ("anchors", "tilesets", "jobs", "imagery-layers", "viewpoints", "overlays", "raster-overlays")
#: The list of each kind of record with its own path, and the name its seeded ids go by.
KINDS = {"anchors": "anchor", "tilesets": "tileset", "jobs": "job", "raster-overlays": "raster"}
ADDRESSES = {
    "own": {"lat": 48.1, "lng": 11, "city": "München", "street": "Weg", "houseNumber": "7", "country_code": "de"},
    "company": {"lat": "-33.8688000", "lon": "151.2093", "house_number": "", "country_code": " "},
    "foreign": {"lat": 91, "lng": 0, "city": "Nowhere"},
    "shared": {"city": "Berlin", "postcode": "10115", "country": "Deutschland"},
}
CORNERS = "[[13.404954, 52.520008], [13.41, 52.520008], [13.41, 52.5156], [13.404954, 52.5156]]"


def at(day: int) -> datetime:
    return datetime(2026, 5, day, 8, 0, 0, 120 if day % 2 else 0, tzinfo=UTC)


async def seed(world: World) -> None:
    for name in PROJECTS:
        project = world.projects[name]
        if name in ADDRESSES:
            await world.db.execute(
                "UPDATE oe_projects_project SET address = $1 WHERE id = $2", json.dumps(ADDRESSES[name]), project
            )
        if name in ("shared", "foreign", "archived"):
            world.objects[f"anchor_{name}"] = await world.add(
                "oe_geo_hub_anchor",
                project_id=project,
                lat=Decimal("52.5200066") if name == "shared" else Decimal("0"),
                lon=Decimal("-0.0000001") if name == "shared" else Decimal("179.9999999"),
                alt=Decimal("34.5"),
                epsg_code=25832,
                region_code="DE-BE",
                address="Unter den Linden 1",
                accuracy_m=Decimal("0") if name == "shared" else None,
                metadata='{"b": 1, "a": [1.5, null]}',
            )
        for i in range(3):
            tileset = await world.add(
                "oe_geo_hub_tileset",
                project_id=project,
                source_kind="bim_model",
                source_id=project,
                name=f"Modell {i} ü",
                bucket="",
                prefix="",
                tileset_json_uri=None if i else "tiles/tileset.json",
                bounding_volume=[None, "null", '{"region": [0.2337, 0.9165, 0.2339, 0.9167, 0, 120.5]}'][i],
                geometric_error=Decimal("12.5") * i,
                tile_format="b3dm",
                tile_count=i,
                total_bytes=i * 1000,
                status="ready" if i else "draft",
                generated_at=at(9) if i else None,
                created_at=at(1 + i),
                metadata="{}",
            )
            job = await world.add(
                "oe_geo_hub_tile_job",
                project_id=project,
                tileset_id=tileset if i else None,
                source_kind="bim_model",
                source_id=project,
                requested_by=world.people["ann"] if i else None,
                state="done" if i else "queued",
                progress_pct=50 * i,
                started_at=at(3) if i else None,
                error_message=None if i else "Fehler",
                created_at=at(1 + i),
                metadata="{}",
            )
            world.objects.setdefault(f"tileset_{name}", tileset)
            world.objects.setdefault(f"job_{name}", job)
            await world.add(
                "oe_geo_hub_imagery_layer",
                project_id=project,
                name=f"Layer {i}",
                provider="osm",
                url_template="https://example.org/{z}/{x}/{y}.png",
                attribution="©",
                requires_api_key=i == 1,
                default_for_project=i == 2,
                is_visible=i != 0,
                created_at=at(1 + i),
                metadata="{}",
            )
            await world.add(
                "oe_geo_hub_viewpoint",
                project_id=project,
                name=f"Blick {i}",
                description="" if i else None,
                camera_lat=Decimal("52.52") * (i % 2),
                camera_lon=Decimal("13.4049540"),
                camera_alt=Decimal("-12.30"),
                heading=Decimal("359.999"),
                pitch=Decimal("-45"),
                roll=Decimal("0"),
                created_by=world.people["ann"] if i else None,
                created_at=at(3 - i),
                metadata="{}",
            )
            await world.add(
                "oe_geo_hub_overlay",
                project_id=project,
                name=f"Grenze {i}",
                kind="boundary" if i else "annotation",
                geojson='{"type": "FeatureCollection", "features": [{"type": "Feature", "geometry": '
                '{"type": "Point", "coordinates": [13.404954, 52.520008000000004, 0]}, "properties": {}}]}',
                source_file=None,
                style='{"width": 2, "color": "#f00"}',
                is_visible=True,
                created_at=at(3 - i),
                metadata="{}",
            )
            raster = await world.add(
                "oe_geo_hub_raster_overlay",
                project_id=project,
                name=f"Plan {i}",
                source_kind="pdf",
                source_page=1,
                raster_width_px=100,
                raster_height_px=200,
                corners_geojson=CORNERS if i else "[]",
                rotation_deg=Decimal("0") if i else Decimal("90.5"),
                opacity=Decimal("0.7"),
                crop_polygon_geojson='{"type": "Polygon", "coordinates": []}' if i == 1 else None,
                z_order=2 - i,
                visible=i != 1,
                deleted_at=at(9) if i == 2 else None,
                metadata="{}",
            )
            world.objects.setdefault(f"raster_{name}", raster)
            if i == 2:
                world.objects[f"gone_{name}"] = raster
    # Pins of other registers, outside the shared project so that their modules count nothing new.
    for name in ("own", "foreign"):
        for i in range(3):
            project = world.projects[name]
            placed = i != 2
            await world.fill(
                "oe_safety_incident",
                project_id=project,
                incident_number=f"INC-{3 - i:03}",
                title="" if i else "Sturz Δ",
                incident_type="near_miss",
                severity="minor" if i else "major",
                status="reported",
                geo_lat=52.52 if placed else None,
                geo_lon=13.405 + i if placed else None,
            )
            await world.fill(
                "oe_punchlist_item",
                project_id=project,
                title=f"Mangel {i}",
                priority="high" if i else "low",
                status="open",
                category=None if i else "paint",
                geo_lat=48.1 if placed else None,
                geo_lon=11.0 if placed else None,
                created_at=at(5 - i),
            )
            await world.fill(
                "oe_daily_diary_photo",
                project_id=project,
                taken_at=at(1 + i),
                lat=-33.8688 if placed else None,
                lng=151.2093 if placed else None,
                file_url=f"/files/{i}.jpg",
                thumbnail_url=None if i else "/files/0-small.jpg",
                is_360=i == 1,
                is_drone=False,
                is_archived=False,
            )
    for i, name in enumerate(("Zeta", "Alpha", "Welt")):
        await world.add(
            "oe_geo_hub_terrain_source",
            name=name,
            provider="ellipsoid",
            is_default=i == 2,
            ion_token="never shown",
            metadata="{}",
        )


EMPTY = [Case("no terrain on file", ROOT + "terrain-sources/", check=lambda body: body == [])]

TERRAIN, PINS = ROOT + "terrain-sources/", ROOT + "projects"
SHARED_LIST = ROOT + "tilesets/?project_id={shared}"
CASES = [Case("terrain sources", TERRAIN), Case("pins", PINS)]
for kind in LISTS:
    path = ROOT + kind + "/?project_id="
    CASES += [
        Case(f"{kind} of {name}", path + f"{{{name}}}", who=who)
        for name, who in (("shared", "ann"), ("own", "lead"), ("company", "lead"), ("archived", "lead"))
    ]
    CASES += [
        Case(f"{kind}, team member", path + "{shared}", who="manager"),
        Case(f"{kind}, foreign project", path + "{foreign}", who="stranger", expect=404, by="python"),
        Case(f"{kind}, no sign-in", path + "{shared}", who=None, expect=401),
        Case(f"{kind}, unknown project", path + "{nowhere}", who="lead", expect=404, by="python"),
        Case(f"{kind}, unknown project, administrator", path + "{nowhere}", who="admin"),
        Case(f"{kind}, no project", ROOT + kind + "/", expect=422, by="python"),
    ]
for kind, record in KINDS.items():
    path = ROOT + kind + "/"
    CASES += [
        Case(f"one of {kind}", path + f"{{{record}_shared}}"),
        Case(f"one of {kind}, team member", path + f"{{{record}_shared}}", who="manager"),
        Case(f"one of {kind}, foreign", path + f"{{{record}_foreign}}", who="stranger", expect=404, by="python"),
        Case(f"one of {kind}, no sign-in", path + f"{{{record}_shared}}", who=None, expect=401),
        Case(f"one of {kind}, unknown", path + "{nowhere}", expect=404, by="python"),
    ]
CASES += [
    Case("a removed plan", ROOT + "raster-overlays/{gone_shared}", expect=404, by="python"),
    Case("visible plans", ROOT + "raster-overlays/?project_id={shared}&include_hidden=false"),
    Case("ready tilesets", SHARED_LIST + "&tileset_status=ready"),
    Case("any status", SHARED_LIST + "&tileset_status="),
    Case("tilesets, a page", SHARED_LIST + "&limit=1&offset=1"),
    Case("queued jobs", ROOT + "jobs/?project_id={shared}&state=queued"),
    Case("jobs, a page", ROOT + "jobs/?project_id={shared}&limit=2&offset=2"),
    Case("boundaries", ROOT + "overlays/?project_id={shared}&kind=boundary"),
    Case("too many rows", SHARED_LIST + "&limit=201", expect=422, by="python"),
    Case("pins of the administrator", PINS, who="admin"),
    Case("pins of the lead", PINS, who="lead"),
    Case("pins of a stranger", PINS, who="stranger"),
    Case("pins, the newest two", PINS + "?limit=2", who="admin"),
    Case("pins, limit of none", PINS + "?limit=0", expect=422, by="python"),
]

# The map of one project. "own" has no anchor and an address, "company" the same in texts.
MAP = {"/api/v1/geo-hub/map-config/{project_id}": ROOT + "map-config/{shared}"}
MAP |= {"/api/v1/geo-hub/map-summary/{project_id}": ROOT + "map-summary/{shared}"}
PINNED = ("hse-pins", "punchlist-pins", "diary-photo-pins")
MAP |= {f"/api/v1/geo-hub/projects/{{project_id}}/{kind}": ROOT + f"projects/{{shared}}/{kind}" for kind in PINNED}
BASE = MAP

PARTS = [ROOT + "map-config/{}", ROOT + "map-summary/{}", *(ROOT + "projects/{}/" + kind for kind in PINNED)]
for part in PARTS:
    label = part.removeprefix(ROOT)
    CASES += [
        Case(f"{label}, shared", part.format("{shared}")),
        Case(f"{label}, team member", part.format("{shared}"), who="manager"),
        Case(f"{label}, foreign", part.format("{foreign}"), who="stranger", expect=404, by="python"),
        Case(f"{label}, no sign-in", part.format("{shared}"), who=None, expect=401),
        Case(f"{label}, unknown project", part.format("{nowhere}"), who="lead", expect=404, by="python"),
        Case(f"{label}, foreign, administrator", part.format("{foreign}"), who="admin"),
    ]
CASES += [
    Case(
        "summary with pins", ROOT + "map-summary/{own}", who="lead", check=lambda body: body["hse_pins"]["total"] == 2
    ),
    Case("summary of an address", ROOT + "map-summary/{company}", who="lead"),
    Case("config of an address", ROOT + "map-config/{own}", who="lead", by="python"),
    Case("config of a development", ROOT + "map-config/{shared}?development_id={nowhere}", expect=404, by="python"),
    Case("config of no anchor and no address", ROOT + "map-config/{mine}"),
]
for pin in PINNED:
    path = ROOT + "projects/{own}/" + pin
    CASES += [
        Case(f"{pin}, placed ones", path, who="lead", check=lambda body: len(body) == 2),
        Case(f"{pin}, one", path + "?limit=1", who="lead", check=lambda body: len(body) == 1),
        Case(f"{pin}, too many", path + "?limit=2001", who="lead", expect=422, by="python"),
    ]
SOURCE = TERRAIN + "{source}"
CACHE = ROOT + "geocode/cache"
SRC = ROOT + "terrain-sources/{src_id}"
CATALOGUE, CACHED = "oe_geo_hub_terrain_source", "oe_geo_hub_geocode_cache"
NEW_SOURCE = {"name": " Own mesh ", "provider": "quantized_mesh", "endpoint": "https://t.example", "metadata": {"a": 1}}


async def arrive(world: World) -> None:
    """A source and an old cache row that only the changes need."""
    world.objects["source"] = await world.fill(
        CATALOGUE, name="Mine", provider="ellipsoid", is_default=False, metadata='{"k": 1, "z": 2}'
    )
    world.objects["cached"] = await world.fill(
        CACHED, query_hash="f" * 64, query_text="old", cached_at=datetime(2025, 1, 1, tzinfo=UTC)
    )


async def leave(world: World) -> None:
    await world.db.execute(f"DELETE FROM {CATALOGUE} WHERE id = $1", world.objects["source"])
    await world.db.execute(f"DELETE FROM {CACHED} WHERE id = $1", world.objects["cached"])


def post(name: str, path: str, body=None, expect: int = 201, **how) -> Case:  # noqa: ANN001, ANN003
    return Case(name, path, who="admin", method="POST", body=body, expect=expect, **how)


def patch(name: str, path: str, body, expect: int = 200, **how) -> Case:  # noqa: ANN001, ANN003
    return Case(name, path, who="admin", method="PATCH", body=body, expect=expect, **how)


def delete(name: str, path: str, expect: int = 204, **how) -> Case:  # noqa: ANN001, ANN003
    return Case(name, path, who="admin", method="DELETE", expect=expect, **how)


BODY = {f"POST {TERRAIN}": NEW_SOURCE, f"PATCH {SRC}": {"endpoint": "e"}}

CASES += [
    post("a new terrain source", TERRAIN, NEW_SOURCE),
    post("a new default source", TERRAIN, {"name": "Default", "is_default": True}),
    post("a source with a token", TERRAIN, {"name": "Ion", "ion_token": "t"}, by="python"),
    post("a source without a name", TERRAIN, {}, 422, by="python"),
    patch("change a source", SOURCE, {"endpoint": "e", "metadata": {"k": 3, "n": 4}}),
    patch("make it the default", SOURCE, {"is_default": True, "ion_token": None}),
    patch("change nothing of a source", SOURCE, {}, leaves={}),
    patch("change an unknown source", TERRAIN + "{nowhere}", {}, 404, by="python"),
    delete("delete a source", SOURCE, leaves={f"DELETE {CATALOGUE}": 1}),
    delete("delete an unknown source", TERRAIN + "{nowhere}", 404, by="python"),
    delete("purge the old cache", CACHE, 200),
    delete("purge the whole cache", CACHE + "?older_than_days=0", 200),
]
