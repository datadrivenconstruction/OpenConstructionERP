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
    "oe_geo_hub_viewpoint",
    "oe_geo_hub_overlay",
    "oe_geo_hub_raster_overlay",
]
ROOT = "/api/v1/geo-hub/"
PROJECTS = ("shared", "own", "foreign", "company", "archived")
LISTS = ("anchors", "tilesets", "jobs", "imagery-layers", "viewpoints", "overlays", "raster-overlays")
#: The list of each kind of record with its own path, and the name its seeded ids go by.
RECORDS = {"anchors": "anchor", "tilesets": "tileset", "jobs": "job", "raster-overlays": "raster"}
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
for kind, record in RECORDS.items():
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

CONFORMANCE = "/api/v1/geo-hub/ogc/conformance"
CASES += [
    Case("conformance", CONFORMANCE, check=lambda body: len(body["conformsTo"]) == 5),
    Case("conformance as json", CONFORMANCE + "?f=GeoJSON"),
    Case("conformance as a format not served", CONFORMANCE + "?f=html", expect=400, by="python"),
    Case("conformance, an empty format", CONFORMANCE + "?f=", expect=400, by="python"),
    Case("conformance, no token", CONFORMANCE, who="nobody", expect=401, by="python"),
]
