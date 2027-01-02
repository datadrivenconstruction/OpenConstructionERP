"""The map: exact coordinates, ordering, who may see a project, pins from addresses."""

import json
from datetime import UTC, datetime
from decimal import Decimal

from kit import UNKNOWN, Case, Reader, World, changed_rules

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


SURVEY_ID = "8b570000-0000-4000-8000-{:012}"
CAPTURE, FOREIGN_CAPTURE, SHARED_CAPTURE = (SURVEY_ID.format(at) for at in (1, 2, 10))
SCAN = "8b570000-0000-4000-8000-0000000001{:02}"


async def survey(world: World) -> None:
    """A capture of the "own" project on 11 May and a programme of three activities.

    The baseline has the first from 1 to 21 May (50 % due, 60 seen: ahead), the second over before the
    capture (100 % due, 97 seen: on track), the third keeps its own later dates (nothing due, not seen).
    """
    rows = [SURVEY_ID.format(at) for at in range(1, 20)]
    for table in (
        "oe_geo_survey_observation",
        "oe_geo_survey_capture",
        "oe_geo_hub_raster_overlay",
        "oe_schedule_baseline",
        "oe_schedule_activity",
        "oe_schedule_schedule",
    ):
        await world.db.execute(f"DELETE FROM {table} WHERE id = ANY($1)", rows)
    own = world.projects["own"]
    for at, (row_id, project) in enumerate(((CAPTURE, own), (FOREIGN_CAPTURE, world.projects["foreign"]))):
        overlay = SURVEY_ID.format(18 + at)
        await world.fill("oe_geo_hub_raster_overlay", id=overlay, project_id=project, name="Flug", metadata="{}")
        await world.fill(
            "oe_geo_survey_capture",
            id=row_id,
            project_id=project,
            tenant_id=world.people["ann"],
            kind="orthophoto",
            overlay_id=overlay,
            captured_on=datetime(2026, 5, 11).date(),
        )
    schedule = SURVEY_ID.format(3)
    await world.fill("oe_schedule_schedule", id=schedule, project_id=own, name="Bau", metadata="{}")
    for at, (title, code, start, end) in enumerate(
        (
            ("Aushub", "01", "2026-05-09", "2026-05-13"),
            ("Fundament", "", "2026-04-01", "2026-04-09"),
            ("Dach Ü", "03", "2026-06-01", "2026-06-30"),
        )
    ):
        await world.fill(
            "oe_schedule_activity",
            id=SURVEY_ID.format(4 + at),
            schedule_id=schedule,
            name=title,
            wbs_code=code,
            start_date=start,
            end_date=end,
            sort_order=at,
            metadata="{}",
        )
    snapshot = {"activities": [{"activity_id": SURVEY_ID.format(4), "start": "2026-05-01", "finish": "2026-05-21"}]}
    await world.fill(
        "oe_schedule_baseline",
        id=SURVEY_ID.format(7),
        project_id=own,
        schedule_id=schedule,
        name="B1",
        baseline_date="2026-04-30",
        snapshot_data=json.dumps(snapshot),
        is_active=True,
        metadata="{}",
    )
    for at, pct in enumerate(("60.00", "97.00")):
        await world.fill(
            "oe_geo_survey_observation",
            id=SURVEY_ID.format(8 + at),
            capture_id=CAPTURE,
            activity_id=SURVEY_ID.format(4 + at),
            observed_pct=Decimal(pct),
            note="gesehen" if at == 0 else "",
        )
    world.objects["survey_id"] = CAPTURE
    # The scans a survey can be made from, in a project that has no other ones.
    scans = (
        ({}, {}),
        (
            {"name": "Halle Ü", "captured_on": "", "capture_date": " 2026-05-09T10:00:00Z"},
            {"min_lat": "48.1", "min_lon": "11.5", "max_lat": "48.1100001", "max_lon": "11.52"},
        ),
        ({"date": 5}, {}),
        ({"name": "x" * 300, "scan_date": "2026-05-10"}, {"min_lat": "48.1"}),
    )
    await world.db.execute(
        "DELETE FROM oe_pointcloud_scan_dataset WHERE id = ANY($1)", [SCAN.format(at) for at in range(1, 9)]
    )
    for at, (metadata, box) in enumerate(scans, 1):
        await world.fill(
            "oe_pointcloud_scan_dataset",
            id=SCAN.format(at),
            project_id=world.projects["mine"],
            tenant_id=world.people["ann"],
            crs_epsg=25832 if at == 2 else None,
            scan_metadata=json.dumps(metadata),
            created_at=datetime(2026, 5, 3, 23, 30, tzinfo=UTC),
            **{f"bbox_{side}": Decimal(value) for side, value in box.items()},
        )


async def seed(world: World) -> None:
    await survey(world)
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
#: An anchor made from the address is as old as the answer.
MOMENTS = {ROOT + "map-config/{own}": ("anchor.created_at", "updated_at")}


async def unanchored(world: World) -> None:
    """The projects with an address stand without an anchor until `anchored`."""
    ids = [world.projects["own"], world.projects["company"]]
    world.objects["lifted"] = await world.db.fetchval(
        "WITH gone AS (DELETE FROM oe_geo_hub_anchor WHERE project_id = ANY($1::text[]) RETURNING *) "
        "SELECT json_agg(gone)::text FROM gone",
        ids,
    )


async def anchored(world: World) -> None:
    await world.db.execute(
        "INSERT INTO oe_geo_hub_anchor SELECT * FROM json_populate_recordset(NULL::oe_geo_hub_anchor, $1::json)",
        world.objects["lifted"],
    )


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
    Case("summary of an address", ROOT + "map-summary/{company}", who="lead", before=unanchored),
    Case("config of an address", ROOT + "map-config/{own}", who="lead", by="python"),
    Case("config of a development", ROOT + "map-config/{shared}?development_id={nowhere}", expect=404, by="python"),
    Case("config of no anchor and no address", ROOT + "map-config/{mine}", before=anchored),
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

# The writes.

#: The kinds of record with writes: the name cases go by and the table.
WRITTEN = {
    "anchors": ("anchor_id", "oe_geo_hub_anchor"),
    "tilesets": ("tileset_id", "oe_geo_hub_tileset"),
    "imagery-layers": ("layer_id", "oe_geo_hub_imagery_layer"),
    "viewpoints": ("vp_id", "oe_geo_hub_viewpoint"),
    "overlays": ("overlay_id", "oe_geo_hub_overlay"),
    "raster-overlays": ("raster_id", "oe_geo_hub_raster_overlay"),
}
#: The parameter of the path, which two kinds call alike.
_PARAM = {kind: "overlay_id" if kind == "raster-overlays" else name for kind, (name, _) in WRITTEN.items()}
CANCEL = ROOT + "jobs/{job_id}/cancel"

rows_of_the_reads = seed


async def seed(world: World) -> None:  # noqa: F811
    """What the reads have, and under each kind a record of every project that a write may change."""
    await rows_of_the_reads(world)
    for name in PROJECTS:
        if name in ("own", "company"):
            await world.add(
                "oe_geo_hub_anchor",
                project_id=world.projects[name],
                lat=Decimal("1"),
                lon=Decimal("2"),
                alt=Decimal("0"),
                epsg_code=4326,
                metadata='{"keep": "x", "b": 1}',
            )
        for param, table in [*WRITTEN.values(), ("job_id", "oe_geo_hub_tile_job")]:
            # The oldest tileset is a draft and the oldest job queued. Overlays go by their names.
            order = {"oe_geo_hub_anchor": "id", "oe_geo_hub_tileset": "created_at", "oe_geo_hub_tile_job": "created_at"}
            found = await world.db.fetchval(
                f"SELECT id FROM {table} WHERE project_id = $1 ORDER BY {order.get(table, 'name')} LIMIT 1",
                world.projects[name],
            )
            world.objects[f"{param}_{name}"] = str(found)
    await world.fill(
        "oe_geo_survey_capture",
        id=SHARED_CAPTURE,
        project_id=world.projects["shared"],
        tenant_id=world.people["ann"],
        kind="orthophoto",
        overlay_id=world.objects["raster_id_shared"],
        captured_on=datetime(2026, 5, 12).date(),
    )


GENERATE = ROOT + "tilesets/generate/"
FROM_SCAN = ROOT + "surveys/from-scan"
SEEN = ROOT + "surveys/{survey_id}/observations/{activity_id}"
RECORDS = {
    **{
        f"{method} {ROOT}{kind}/{{{_PARAM[kind]}}}": WRITTEN[kind][0]
        for kind in WRITTEN
        for method in ("PATCH", "DELETE")
    },
    f"POST {CANCEL}": "job_id",
}
_NEW = {
    "tilesets": {"project_id": "{shared}", "source_id": "ca4b0000-0000-4000-8000-000000000070"},
    "imagery-layers": {"project_id": "{shared}"},
    "viewpoints": {"project_id": "{shared}", "name": "Blick"},
    "overlays": {"project_id": "{shared}"},
}
BODY |= {
    f"POST {ROOT}anchors/": {"project_id": "{shared}", "lat": "52.5"},
    f"POST {GENERATE}": {"project_id": "{shared}", "source_id": "ca4b0000-0000-4000-8000-000000000071"},
    f"POST {FROM_SCAN}": {"scan_id": SCAN.format(1)},
    f"PUT {SEEN}": {"observed_pct": 55},
}
_CHANGE = {kind: {"address" if kind == "anchors" else "name": "neu"} for kind in WRITTEN}
BODY |= {
    **{f"POST {ROOT}{kind}/": body for kind, body in _NEW.items()},
    **{f"PATCH {ROOT}{kind}/{{{_PARAM[kind]}}}": body for kind, body in _CHANGE.items()},
}
#: The removal of a plan looks for the right only once it has found the plan.
READERS = {
    f"DELETE {ROOT}raster-overlays/{{overlay_id}}": Reader(
        ("manager", "superuser", "lead", "clerk", "stranger"), by="python"
    ),
}

_META = {"b": "neu", "c": [1, 2.5]}
_FULL = {
    "tilesets": {
        **_NEW["tilesets"],
        "source_kind": "upload",
        "name": " Halle Ü ",
        "bucket": "b",
        "prefix": "p/1",
        "tileset_json_uri": "p/1/tileset.json",
        "bounding_volume": {"sphere": [0, 0, 0, 10.5]},
        "geometric_error": "12.345",
        "tile_format": "pnts",
        "tile_count": 7,
        "total_bytes": 4096,
        "status": "ready",
        "metadata": _META,
    },
    "imagery-layers": {
        **_NEW["imagery-layers"],
        "name": " Luftbild ",
        "provider": "wms",
        "url_template": "https://example.org/wms",
        "attribution": "©",
        "requires_api_key": True,
        "default_for_project": True,
        "is_visible": False,
        "metadata": _META,
    },
    "viewpoints": {
        **_NEW["viewpoints"],
        "description": " von oben ",
        "camera_lat": "-52.12345678",
        "camera_lon": 13.4,
        "camera_alt": "-3.456",
        "heading": "720",
        "pitch": "-180",
        "roll": "0.0005",
        "metadata": _META,
    },
    "overlays": {
        **_NEW["overlays"],
        "name": " Grenze ",
        "kind": "easement",
        "source_file": "g.geojson",
        "style": {"width": 3},
        "is_visible": False,
        "metadata": _META,
    },
}


def _without(body: dict, *names: str) -> dict:
    return {key: value for key, value in body.items() if key not in names}


_ALL = {
    "anchors": {
        "lat": "-89.99999999",
        "lon": "180",
        "alt": "12.345",
        "epsg_code": 4326,
        "region_code": " AT-9 ",
        "address": " Ring 1 ",
        "accuracy_m": "2.5",
        "metadata": _META,
    },
    "tilesets": _without(
        _FULL["tilesets"],
        "project_id",
        "source_id",
        "source_kind",
        "bucket",
        "prefix",
        "tile_format",
        "tile_count",
        "total_bytes",
        "status",
    ),
    "imagery-layers": _without(_FULL["imagery-layers"], "project_id"),
    "viewpoints": _without(_FULL["viewpoints"], "project_id"),
    "overlays": _without(_FULL["overlays"], "project_id", "source_file"),
    "raster-overlays": {
        "name": " Plan neu ",
        "rotation_deg": "-719.9995",
        "opacity": "0.1234",
        "z_order": -5,
        "visible": False,
        "metadata": _META,
    },
}
#: A value Python refuses, and a change it takes while Rust leaves it to Python.
_BAD = {
    "anchors": {"lat": 91},
    "tilesets": {"geometric_error": -1},
    "imagery-layers": {"provider": "x"},
    "viewpoints": {"heading": 721},
    "overlays": {"kind": "x"},
    "raster-overlays": {"opacity": 2},
}
_HANDED = {
    "tilesets": {"status": "generating"},
    "overlays": {"geojson": {"type": "FeatureCollection", "features": []}},
    "raster-overlays": {"crop_polygon_geojson": None},
}


#: What the webhook of the integrations hears.
DELIVERED = ("INSERT oe_integrations_delivery", "UPDATE oe_integrations_delivery")


def _write(name: str, method: str, path: str, expect: int, leaves: dict | None = None, **how) -> Case:
    return Case(name, path, method=method, expect=expect, leaves=leaves or {}, **how)


for kind, (param, table) in WRITTEN.items():
    one = f"{ROOT}{kind}/{{{param}_shared}}"
    absent = ROOT + kind + "/" + UNKNOWN
    changed, inserted = {f"UPDATE {table}": 1}, {f"INSERT {table}": 1}
    gone = changed if kind == "raster-overlays" else {f"DELETE {table}": 1}
    if kind == "tilesets":
        gone |= dict.fromkeys(DELIVERED, 1)
    # The other default of the project gives way.
    both = {f"UPDATE {table}": 2} if kind == "imagery-layers" else changed
    CASES += [
        _write(f"change {kind}: every field", "PATCH", one, 200, both, body=_ALL[kind]),
        _write(f"change {kind}: nothing sent", "PATCH", one, 200, body={}),
        _write(f"change {kind}: a bad value", "PATCH", one, 422, body=_BAD[kind], by="python"),
        _write(f"change {kind}: unknown", "PATCH", absent, 404, body=_CHANGE[kind]),
        _write(f"change {kind}: from outside", "PATCH", one, 404, body=_CHANGE[kind], who="stranger"),
        _write(f"remove {kind}: without the right", "DELETE", one, 403, by="python"),
    ]
    # Removing a tileset also removes its files, which stays with Python.
    held = {"by": "python"} if kind == "tilesets" else {}
    CASES += [
        _write(f"remove {kind}", "DELETE", one, 204, gone, who="manager", **held),
        _write(f"remove {kind} twice", "DELETE", one, 204, gone, who="manager", again=404, **held),
        _write(f"remove {kind}: unknown", "DELETE", absent, 404, who="manager", **held),
        _write(f"remove {kind}: from outside", "DELETE", one, 404, who="stranger", **held),
    ]
    if kind in _HANDED:
        CASES.append(
            _write(f"change {kind}: left to Python", "PATCH", one, 0, changed, body=_HANDED[kind], by="python")
        )
    if kind not in _NEW:
        continue
    path, new = ROOT + kind + "/", _NEW[kind]
    full = inserted | (changed if kind == "imagery-layers" else {})
    CASES += [
        _write(f"create {kind}: every field", "POST", path, 201, full, body=_FULL[kind]),
        _write(f"create {kind}: defaults", "POST", path, 201, inserted, body=new),
        _write(f"create {kind}: twice", "POST", path, 201, {f"INSERT {table}": 2}, body=new, again=201),
        _write(f"create {kind}: from outside", "POST", path, 404, body=new, who="stranger", by="python"),
        _write(f"create {kind}: without the right", "POST", path, 403, body=new, who="nobody"),
    ]
CASES += [
    _write(
        "create overlays: with features",
        "POST",
        ROOT + "overlays/",
        201,
        {"INSERT oe_geo_hub_overlay": 1},
        body={**_NEW["overlays"], "geojson": {"type": "FeatureCollection", "features": []}},
        by="python",
    ),
    _write(
        "cancel a queued job",
        "POST",
        CANCEL.replace("{job_id}", "{job_id_shared}"),
        200,
        {"UPDATE oe_geo_hub_tile_job": 1},
    ),
    _write(
        "cancel a job twice",
        "POST",
        CANCEL.replace("{job_id}", "{job_id_shared}"),
        200,
        {"UPDATE oe_geo_hub_tile_job": 1},
        again=409,
    ),
    _write("cancel an unknown job", "POST", CANCEL.replace("{job_id}", UNKNOWN), 404),
    _write("cancel a job from outside", "POST", CANCEL.replace("{job_id}", "{job_id_shared}"), 404, who="stranger"),
]

PROGRESS = ROOT + "surveys/" + CAPTURE + "/progress"
STATS = ROOT + "geocode/cache/stats"


def rows(body) -> list:  # noqa: ANN001
    return [(row["planned_pct_on_date"], row["status"]) for row in body["items"]]


CASES += [
    Case(
        "a survey against the programme",
        PROGRESS,
        who="admin",
        check=lambda b: rows(b) == [(50.0, "ahead"), (100.0, "on_track"), (0.0, "unobserved")],
    ),
    Case("a survey, a page", PROGRESS + "?offset=1&limit=1", who="admin", check=lambda b: b["total"] == 3),
    Case("a survey, a page too large", PROGRESS + "?limit=2001", who="admin", expect=422, by="python"),
    Case("an unknown survey", ROOT + "surveys/" + SURVEY_ID.format(99) + "/progress", expect=404, by="python"),
    Case(
        "a survey of others",
        ROOT + "surveys/" + FOREIGN_CAPTURE + "/progress",
        who="stranger",
        expect=404,
        by="python",
    ),
    Case("counters of the geocoding cache", STATS, who="admin", check=lambda b: b["ttl_days"] == 30),
    Case("counters of the geocoding cache, not for me", STATS, expect=403),
]

SURVEYS = ROOT + "surveys/?project_id={own}"
BASE |= {
    ROOT + "surveys/": ROOT + "surveys/?project_id={shared}",
    ROOT + "surveys/{survey_id}/progress": ROOT + "surveys/" + SHARED_CAPTURE + "/progress",
}
CASES += [
    Case("surveys of a project", SURVEYS, who="lead"),
    Case("surveys of a shared project", ROOT + "surveys/?project_id={shared}", check=lambda b: b["total"] == 1),
    Case("surveys, a page", SURVEYS + "&limit=1&offset=1", who="lead"),
    Case("surveys, none there", ROOT + "surveys/?project_id={mine}", check=lambda b: b["total"] == 0),
    Case("surveys, administrator, unknown project", ROOT + "surveys/?project_id={nowhere}", who="admin"),
    Case("surveys, foreign project", ROOT + "surveys/?project_id={foreign}", who="ann", expect=404, by="python"),
    Case("surveys, no sign-in", SURVEYS, who=None, expect=401),
    Case("surveys, too many", SURVEYS + "&limit=501", expect=422, by="python"),
    Case("surveys, no project", ROOT + "surveys/", expect=422, by="python"),
]

# The writes that other modules hear of.

_TOLD = {"INSERT oe_integrations_delivery": 1, "UPDATE oe_integrations_delivery": 1}
ANCHOR, NEW_JOB = "oe_geo_hub_anchor", {"INSERT oe_geo_hub_tile_job": 1}
LAID = {f"UPDATE {ANCHOR}": 1}


def anchor(name: str, expect: int, leaves: dict | None = None, project: str = "{shared}", **how) -> Case:  # noqa: ANN003
    body = {"project_id": project} | how.pop("body", {})
    return _write(f"anchor: {name}", "POST", ROOT + "anchors/", expect, leaves, body=body, **how)


_AS_SEEDED = {
    "lat": "52.5200066",
    "lon": "-0.0000001",
    "alt": 34.5,
    "epsg_code": 25832,
    "region_code": "DE-BE",
    "address": "Unter den Linden 1",
    "accuracy_m": 0,
    "metadata": {"a": [1.5, None], "b": 1},
}
CASES += [
    anchor("over the first one", 201, LAID, body=_ALL["anchors"]),
    anchor("over the first one, the defaults", 201, LAID),
    anchor("the same again", 201, body=_AS_SEEDED),
    anchor("the first one", 201, {f"INSERT {ANCHOR}": 1} | _TOLD, project="{mine}", body=_ALL["anchors"]),
    anchor("the first one, the defaults", 201, {f"INSERT {ANCHOR}": 1} | _TOLD, project="{mine}"),
    anchor(
        "the first one, very close to zero",
        201,
        {f"INSERT {ANCHOR}": 1} | _TOLD,
        project="{mine}",
        body={"lat": "0.0000001", "lon": "1.50"},
    ),
    anchor(
        "twice",
        201,
        {f"INSERT {ANCHOR}": 1} | _TOLD,
        project="{mine}",
        body={"lat": 1},
        again=201,
    ),
    anchor("out of range", 422, body={"lon": 180.1}, by="python"),
    anchor("an unknown region", 422, body={"region_code": "de"}, by="python"),
    anchor("from outside", 404, who="stranger", by="python"),
    anchor("unknown project", 404, project=UNKNOWN, by="python"),
    anchor("without the right", 403, who="nobody"),
]


def job(name: str, expect: int, leaves: dict | None = None, **how) -> Case:  # noqa: ANN003
    body = {"project_id": "{shared}", "source_id": SURVEY_ID.format(71)} | how.pop("body", {})
    return _write(f"tile job: {name}", "POST", GENERATE, expect, leaves, body=body, **how)


async def tiles_ready(world: World) -> None:
    await world.db.execute(
        "UPDATE oe_geo_hub_tileset SET tileset_json_uri = 'tiles/2/tileset.json' WHERE project_id = $1",
        world.projects["shared"],
    )


async def newest_failed(world: World) -> None:
    await world.db.execute(
        "UPDATE oe_geo_hub_tileset SET status = 'failed' WHERE project_id = $1 AND name LIKE 'Modell 2%'",
        world.projects["shared"],
    )


_READY = {"source_id": "{shared}"}
CASES += [
    job("queued", 202, NEW_JOB | _TOLD),
    job("queued, every field", 202, NEW_JOB | _TOLD, body={"source_kind": " point_cloud ", "force": True}),
    job("tiles that are ready", 202, NEW_JOB, body=_READY, check=lambda b: b["state"] == "completed"),
    job("tiles that are ready, with their address", 202, NEW_JOB, body=_READY, before=tiles_ready),
    job("ready and forced", 202, NEW_JOB | _TOLD, body=_READY | {"force": True}),
    job("the newest tiles failed", 202, NEW_JOB | _TOLD, body=_READY, before=newest_failed),
    job("tiles of another kind", 202, NEW_JOB | _TOLD, body=_READY | {"source_kind": "federation"}),
    job("an unknown kind", 422, body={"source_kind": "x"}, by="python"),
    job("from outside", 404, who="stranger", by="python"),
    job("without the right", 403, who="nobody"),
]


def scan(name: str, number: int, expect: int, leaves: dict | None = None, **how) -> Case:  # noqa: ANN003
    body = {"scan_id": SCAN.format(number)} | how.pop("body", {})
    return _write(f"survey of a scan: {name}", "POST", FROM_SCAN, expect, leaves, body=body, **how)


def planned(starts: str | None = None, ends: str | None = None, lat: str | None = None):  # noqa: ANN201
    """The dates of the project with the scans, and where its anchor is."""

    async def arrive(world: World) -> None:
        await world.db.execute(
            "UPDATE oe_projects_project SET planned_start_date = $1, planned_end_date = $2 WHERE id = $3",
            starts,
            ends,
            world.projects["mine"],
        )
        if lat:
            await world.db.execute(f"DELETE FROM {ANCHOR} WHERE project_id = $1", world.projects["mine"])
            await world.fill(ANCHOR, project_id=world.projects["mine"], lat=Decimal(lat), lon=Decimal("11.51"))

    return arrive


SURVEYED = {"INSERT oe_geo_survey_capture": 1} | _TOLD


def dated(day: str, name: str):  # noqa: ANN201
    return lambda body: (body["captured_on"], body["name"], body["findings"]) == (day, name, [])


CASES += [
    scan("the day it was stored", 1, 201, SURVEYED, check=dated("2026-05-03", "Scan 8b570000")),
    scan("what the scan says", 2, 201, SURVEYED, check=dated("2026-05-09", "Halle Ü")),
    scan("a long name", 4, 201, SURVEYED, check=dated("2026-05-10", "x" * 255)),
    scan(
        "every field",
        2,
        201,
        SURVEYED,
        body={"captured_on": "2026-05-01", "platform": "ground", "name": " Flug "},
        check=dated("2026-05-01", " Flug "),
    ),
    scan("an empty name", 1, 201, SURVEYED, body={"name": "", "captured_on": None}),
    scan(
        "a month before the start", 1, 201, SURVEYED, body={"captured_on": "2026-04-20"}, before=planned("2026-05-20", "")
    ),
    scan("a month after the end", 1, 201, SURVEYED, body={"captured_on": "2026-05-31"}, before=planned(None, "2026-05-01")),
    scan("long after the end", 1, 201, SURVEYED, before=planned(None, "2026-03-01"), by="python"),
    scan("around the anchor", 2, 201, SURVEYED, before=planned(lat="48.105")),
    scan("four kilometres off the anchor", 2, 201, SURVEYED, before=planned(lat="48.064")),
    scan("six kilometres off the anchor", 2, 201, SURVEYED, before=planned(lat="48.046"), by="python"),
    scan("an odd date in the scan", 3, 201, SURVEYED, by="python"),
    scan("in the future", 1, 422, body={"captured_on": "2999-01-01"}, by="python"),
    scan("an unknown platform", 1, 422, body={"platform": "balloon"}, by="python"),
    scan("unknown", 99, 404),
    scan("from outside", 1, 404, who="stranger", by="python"),
    scan("without the right", 1, 403, who="nobody"),
]


#: The captures of the general cases are in a project only the lead may open, the scans in one of ann.
READERS |= {
    f"PUT {SEEN}": Reader(("lead",), refused=404, by="rust"),
    f"POST {FROM_SCAN}": Reader(("ann",), refused=404),
}


def seen(name: str, activity: int, expect: int, leaves: dict | None = None, capture: str = CAPTURE, **how) -> Case:  # noqa: ANN003
    path = f"{ROOT}surveys/{capture}/observations/{SURVEY_ID.format(activity)}"
    how.setdefault("body", {"observed_pct": 55})
    return _write(f"observation: {name}", "PUT", path, expect, leaves, **how)


_SEEN = "oe_geo_survey_observation"
CASES += [
    seen("the first", 6, 200, {f"INSERT {_SEEN}": 1} | _TOLD, body={"observed_pct": "33.335", "note": " halb ü "}),
    seen("another", 4, 200, {f"UPDATE {_SEEN}": 1} | _TOLD, body={"observed_pct": 100}),
    seen("nothing done yet", 5, 200, {f"UPDATE {_SEEN}": 1} | _TOLD, body={"observed_pct": 0, "note": "0"}),
    seen("more than all", 4, 422, body={"observed_pct": 100.01}, by="python"),
    seen("no figure", 4, 422, body={"note": "x"}, by="python"),
    seen("an activity that is not there", 90, 404, by="python"),
    seen("an activity of another project", 4, 404, capture=FOREIGN_CAPTURE, who="ben", by="python"),
    seen("an unknown survey", 4, 404, capture=UNKNOWN),
    seen("from outside", 4, 404, who="stranger"),
    seen("without the right", 4, 403, who="nobody"),
]
CASES += changed_rules(
    "geo_hub_survey",
    f"{ROOT}surveys/{CAPTURE}/observations/{SURVEY_ID.format(4)}",
    method="PUT",
    body={"observed_pct": 55},
)
