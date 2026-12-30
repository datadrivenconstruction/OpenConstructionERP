"""Site diary: the days of a project, their entries and photos, and one record of each."""

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import shipped
from kit import Case, World

VIDEO = "oe_daily_diary_video"
SURVEY = "oe_daily_diary_drone_survey"
CAPTURE = "oe_daily_diary_reality_capture"
SIGNATURE = "oe_daily_diary_archive_signature"
DIARY, ENTRY, PHOTO, WEATHER = TABLES = [
    "oe_daily_diary_diary",
    "oe_daily_diary_entry",
    "oe_daily_diary_photo",
    "oe_daily_diary_weather",
]
TABLES += [VIDEO, SURVEY, CAPTURE, SIGNATURE]
ROOT = "/api/v1/daily-diary/"
DIARIES, ENTRIES, PHOTOS = ROOT + "diaries/", ROOT + "diary-entries/", ROOT + "photos/"
ONE_PHOTO, ONE_WEATHER = ROOT + "diary-photos/", ROOT + "weather-records/"
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
ID = "7c2e0000-0000-4000-8006-00000000000{}"
FULL, NULLS, FOREIGN, ODD, BUSY = (ID.format(i) for i in range(5))
UNKNOWN = ID.format(9)
CREWS = ID.format(8)

_DIARIES = """
    INSERT INTO oe_daily_diary_diary (id, created_at, updated_at, project_id, diary_date, labour_count,
                                      equipment_count, status, notes)
    SELECT gen_random_uuid()::text, $1, $1, $2, to_char(date '2025-12-31' - i, 'YYYY-MM-DD'), i % 40, i % 7,
           CASE WHEN i % 3 = 0 THEN 'signed' ELSE 'open' END, repeat('x', 200)
      FROM generate_series(1, $3::int) AS i"""
# Ten entries share each moment, so that the id has to decide.
_ENTRIES = """
    INSERT INTO oe_daily_diary_entry (id, created_at, updated_at, diary_id, entry_type, entry_time, title, description)
    SELECT gen_random_uuid()::text, $1, $1, $2, CASE WHEN i % 5 = 0 THEN 'visitor' ELSE 'event' END,
           $1::timestamptz + i / 10 * interval '1 minute', 'compare ' || i, repeat('x', 200)
      FROM generate_series(1, $3::int) AS i"""
_PHOTOS = """
    INSERT INTO oe_daily_diary_photo (id, created_at, updated_at, project_id, taken_at, file_url, mime_type,
                                      file_size_bytes, is_360, is_drone, is_archived)
    SELECT gen_random_uuid()::text, $1, $1, $2, $1::timestamptz - i * interval '1 hour', '/p/' || i, 'image/jpeg', i,
           false, i % 2 = 0, false
      FROM generate_series(1, $3::int) AS i"""

PLAIN = {
    DIARY: {"diary_date": "2026-05-01", "labour_count": 0, "equipment_count": 0, "status": "open"},
    ENTRY: {"entry_type": "event", "entry_time": START, "title": ""},
    PHOTO: {
        "taken_at": START,
        "file_url": "/p",
        "mime_type": "image/png",
        "file_size_bytes": 0,
        "is_360": False,
        "is_drone": False,
        "is_archived": False,
    },
    WEATHER: {"captured_at": START, "source": "manual"},
}


async def add_odd(world: World) -> None:
    """Rows that only Python can answer. They come late, so that they are in nobody else's way."""
    own = {"id": ODD, "project_id": world.projects["own"]}
    await world.add(DIARY, **PLAIN[DIARY], **own, metadata='{"share": 0.00001}')
    await world.add(ENTRY, **PLAIN[ENTRY], id=ODD, diary_id=ODD, photo_ids=json.dumps([FULL.replace("7c", "7C")]))
    await world.add(PHOTO, **PLAIN[PHOTO], **own, lat=0.00001)
    await world.add(WEATHER, **PLAIN[WEATHER], **own, location_lng=-0.00001)


async def seed(world: World) -> None:
    async def add(table: str, project: str | None = "shared", **values: Any) -> None:
        of_project = {"project_id": world.projects[project]} if project else {}
        await world.add(table, **{**PLAIN[table], **of_project, **values})

    ben, many = world.people["ben"], min(world.scale, 5000)
    text, record = 'Смета «Б» "quoted"\n', json.dumps({"b": 1, "a": {"z": None, "share": 0.5}})
    await world.db.execute(_DIARIES, START, world.projects["shared"], many)
    await world.db.execute(_PHOTOS, START, world.projects["shared"], many)
    await add(
        DIARY,
        id=FULL,
        version=7,
        diary_date="2026-05-03",
        site_supervisor_id=ben,
        weather_summary=json.dumps({"t": 21.5, "text": "heiter"}),
        labour_count=41,
        equipment_count=-1,
        status="closed",
        notes=text,
        closed_at=START + timedelta(microseconds=1200),
        closed_by=ben,
        owner_signature_ref="a",
        supervisor_signature_ref="",
        pdf_export_ref=UNKNOWN,
        metadata=record,
    )
    await add(DIARY, id=NULLS, version=0, diary_date="2026-05-02")
    await add(DIARY, id=BUSY, diary_date="2026-05-01")
    await add(DIARY, "foreign", id=FOREIGN)
    await world.db.execute(_ENTRIES, START, BUSY, many)
    await add(
        ENTRY,
        None,
        id=FULL,
        version=3,
        diary_id=FULL,
        entry_type="delivery",
        entry_time=START + timedelta(microseconds=5),
        title="Beton \u2013 Öz",
        description=text,
        source_module="purchase",
        source_ref=UNKNOWN,
        author_id=ben,
        photo_ids=json.dumps([FULL, UNKNOWN]),
        metadata=record,
    )
    await add(ENTRY, None, id=NULLS, diary_id=FULL)
    await add(ENTRY, None, id=FOREIGN, diary_id=FOREIGN)
    await add(
        PHOTO,
        id=FULL,
        diary_id=FULL,
        taken_at=datetime(2026, 5, 9, tzinfo=UTC),
        photographer_id=ben,
        lat=52.520006599999995,
        lng=-13.4,
        location_label="Achse 3",
        file_url="/p/ö.jpg",
        thumbnail_url="",
        file_size_bytes=2147483647,
        description=text,
        tags=json.dumps(["Höhe", "a"]),
        is_360=True,
        is_archived=True,
        metadata=record,
    )
    await add(PHOTO, id=NULLS, taken_at=START + timedelta(days=1), lat=0.0)
    await add(PHOTO, "foreign", id=FOREIGN)
    await add(
        WEATHER,
        id=FULL,
        captured_at=START + timedelta(microseconds=120000),
        source="sensor",
        temperature_c=Decimal("-3.5"),
        humidity_pct=Decimal(100),
        wind_speed_kmh=Decimal("0.05"),
        precipitation_mm=Decimal(0),
        conditions_code="61",
        conditions_text="Regen, Öz",
        sunrise="05:41",
        sunset="",
        location_lat=52.5,
        location_lng=-13.0,
        metadata=record,
    )
    await add(WEATHER, id=NULLS)
    await add(WEATHER, "foreign", id=FOREIGN)
    await add_records(world)
    await add(DIARY, id=CREWS, diary_date="2001-01-02", labour_count=3, equipment_count=2, notes="")
    for minute, crew in enumerate(
        (
            {"labour_count": 4, "equipment_count": 1, "company": "Zimmerei Ä"},
            {"labour_count": "", "company": "nobody there"},
            {"labour_count": 2, "company": ""},
            {"labour_count": 5, "company": "Beton"},
            {"labour_count": 1, "company": "Zimmerei Ä", "equipment_count": None},
        )
    ):
        await add(ENTRY, None, diary_id=CREWS, entry_time=START + timedelta(minutes=minute), metadata=json.dumps(crew))


def ids(*wanted: str):  # noqa: ANN201
    return lambda body: [item["id"] for item in body["items"]] == list(wanted) and body["total"] == len(wanted)


def size(wanted: int):  # noqa: ANN201
    return lambda body: len(body["items"]) == wanted


SHARED = "?project_id={shared}"
OF_FULL, OF_BUSY = f"{DIARIES}{FULL}/entries", f"{DIARIES}{BUSY}/entries"


def none(limit: int):  # noqa: ANN201
    return lambda body: body == {"items": [], "total": 0, "offset": 0, "limit": limit}


def page_cases(what: str, path: str, largest: int) -> list[Case]:
    return [
        Case(f"{what}, a page", path + "limit=3&offset=2", check=size(3)),
        Case(f"{what}, the largest page", f"{path}limit={largest}"),
        Case(f"{what}, a page after the end", path + "offset=1000000", check=size(0)),
        Case(f"{what}, German", path + "limit=5", headers={"Accept-Language": "de"}),
        *(
            Case(f"{what} with {query}", path + query, expect=422, by="python")
            for query in ("limit=0", f"limit={largest + 1}", "offset=-1", "limit=x")
        ),
    ]


def record_cases(what: str, path: str, missing: str = "rust") -> list[Case]:
    return [
        Case(
            f"one {what}", path + FULL, check=lambda body: body["metadata"] == {"b": 1, "a": {"z": None, "share": 0.5}}
        ),
        Case(f"a {what} of nulls", path + NULLS, check=lambda body: body["metadata"] == {}),
        Case(f"a {what} of a foreign project", path + FOREIGN, who="stranger", expect=404),
        Case(f"a {what} of the default company", path + FOREIGN, who="clerk"),
        Case(f"a {what} of a foreign project, administrator", path + FOREIGN, who="admin"),
        Case(f"an unknown {what}", path + UNKNOWN, expect=404, by=missing),
        Case(f"a {what} id that is none", path + "nothing", expect=400, by="python"),
        Case(f"a {what} id in capitals", path + FULL.upper(), by="python"),
    ]


VIDEOS, SURVEYS = ROOT + "diary-videos/", ROOT + "drone-surveys/"
CAPTURES, SIGNATURES = ROOT + "reality-captures/", ROOT + "archive-signatures/"


async def add_records(world: World) -> None:
    """Two records of each kind, one full and one of nulls, and one of a foreign project."""
    shared, foreign, ben = world.projects["shared"], world.projects["foreign"], world.people["ben"]
    record = json.dumps({"b": 1, "a": {"z": None, "share": 0.5}})
    video = {"recorded_at": START, "file_url": "/v", "duration_seconds": 0, "file_size_bytes": 0, "tags": "[]"}
    kinds: list[tuple[str, dict[str, Any], dict[str, Any]]] = [
        (
            VIDEO,
            video,
            {"diary_id": FULL, "thumbnail_url": "", "tags": json.dumps(["Höhe"]), "description": "Öz\n"},
        ),
        (
            SURVEY,
            {"flown_at": START},
            {"pilot_name": "Öz", "area_m2": Decimal("12.50"), "elevation_min_m": Decimal("-3"), "notes": ""},
        ),
        (
            CAPTURE,
            {"captured_at": START, "capture_type": "laser_scan", "file_url": "/c"},
            {
                "point_count_estimate": 0,
                "accuracy_mm": Decimal("0.05"),
                "bbox_min": json.dumps({"x": 0, "y": -2.5, "z": 1}),
                "bbox_max": "null",
                "linked_bim_model_ref": UNKNOWN,
            },
        ),
    ]
    for table, plain, full in kinds:
        older = {**plain, **{key: START - timedelta(days=1) for key in plain if key.endswith("_at")}}
        await world.add(table, **older, id=NULLS, project_id=shared, metadata="{}")
        await world.add(table, **{**plain, **full}, id=FULL, project_id=shared, metadata=record)
        await world.add(table, **plain, id=FOREIGN, project_id=foreign, metadata="{}")
    signed = {"content_sha256": "a" * 64, "signed_at": START}
    for key, diary, revision, payload, by in (
        (FULL, FULL, 2, record, ben),
        (NULLS, NULLS, 1, "{}", None),
        (FOREIGN, FOREIGN, 1, "{}", None),
    ):
        await world.add(
            SIGNATURE, **signed, id=key, diary_id=diary, revision=revision, signature_payload=payload, signed_by=by
        )


def newest(body: list[dict[str, Any]]) -> bool:
    return [item["id"] for item in body] == [FULL, NULLS]


def kept_cases(what: str, path: str, missing: str = "python") -> list[Case]:
    return [
        Case(f"one {what}", path + FULL),
        Case(f"a {what} of nulls", path + NULLS),
        Case(f"a {what} of a foreign project", path + FOREIGN, who="stranger", expect=404),
        Case(f"a {what} of the default company", path + FOREIGN, who="clerk"),
        Case(f"an unknown {what}", path + UNKNOWN, expect=404, by=missing),
        Case(f"a {what} id that is none", path + "nothing", by="python", expect=0),
    ]


def listed_cases(what: str, path: str) -> list[Case]:
    query = path + SHARED
    return [
        Case(f"{what}, the latest first", query, check=newest),
        Case(f"{what}, a page", query + "&limit=1&offset=1", check=lambda body: [i["id"] for i in body] == [NULLS]),
        Case(f"{what}, after the end", query + "&offset=50", check=lambda body: body == []),
        Case(f"{what}, German", query, headers={"Accept-Language": "de"}),
        Case(f"{what} of a foreign project", path + "?project_id={foreign}", who="stranger", expect=404),
        Case(f"{what}, a page that is too large", query + "&limit=501", expect=422, by="python"),
        Case(f"{what} without a project", path, expect=422, by="python"),
    ]


RECORD_CASES = [
    *listed_cases("videos", VIDEOS),
    *kept_cases("video", VIDEOS),
    *listed_cases("drone surveys", SURVEYS),
    *kept_cases("drone survey", SURVEYS),
    *listed_cases("reality captures", CAPTURES),
    *kept_cases("reality capture", CAPTURES, missing="rust"),
    Case("signatures of a day", SIGNATURES + "?diary_id=" + FULL, check=lambda body: body[0]["revision"] == 2),
    Case("signatures of an unsigned day", SIGNATURES + "?diary_id=" + BUSY, check=lambda body: body == []),
    Case("signatures of a foreign day", SIGNATURES + "?diary_id=" + FOREIGN, who="stranger", expect=404),
    Case("signatures of an unknown day", SIGNATURES + "?diary_id=" + UNKNOWN, expect=404, by="python"),
    Case("signatures without a day", SIGNATURES, expect=422, by="python"),
    *kept_cases("signature", SIGNATURES, missing="rust"),
]


EMPTY = [
    Case("no diaries", DIARIES + SHARED, check=none(100)),
    Case("no photos", PHOTOS + SHARED, check=none(500)),
]
CASES = [
    Case("the latest day first", DIARIES + SHARED, check=lambda body: body["items"][0]["id"] == FULL),
    *page_cases("diaries", DIARIES + SHARED + "&", 500),
    Case("diaries by status", DIARIES + SHARED + "&status=closed", check=ids(FULL)),
    Case("diaries by an unknown status", DIARIES + SHARED + "&status=nothing", check=ids()),
    Case("diaries from a day on", DIARIES + SHARED + "&date_from=2026-05-02", check=ids(FULL, NULLS)),
    Case("diaries up to a day", DIARIES + SHARED + "&date_to=2025-12-01&limit=5"),
    Case("diaries of one day", DIARIES + SHARED + "&date_from=2026-05-02&date_to=2026-05-02", check=ids(NULLS)),
    Case("diaries from a day that is none", DIARIES + SHARED + "&date_from=2026-02-31", by="python"),
    Case("diaries from a bad day", DIARIES + SHARED + "&date_from=1.5.2026", expect=422, by="python"),
    Case("diaries without a project", DIARIES, expect=422, by="python"),
    *record_cases("diary", DIARIES),
    Case("entries by time", OF_FULL, check=ids(NULLS, FULL)),
    Case("entries of a busy day", OF_BUSY),
    *page_cases("entries", OF_BUSY + "?", 2000),
    Case("entries by type", OF_FULL + "?entry_type=delivery", check=ids(FULL)),
    Case("entries by an unknown type", OF_FULL + "?entry_type=nothing", check=ids()),
    Case("entries of an empty day", f"{DIARIES}{NULLS}/entries", check=none(500)),
    Case("entries of a foreign project", f"{DIARIES}{FOREIGN}/entries", who="stranger", expect=404),
    Case("entries of an unknown day", f"{DIARIES}{UNKNOWN}/entries", expect=404),
    *record_cases("entry", ENTRIES),
    Case("photos, the latest first", PHOTOS + SHARED, check=lambda body: body["items"][0]["id"] == FULL),
    *page_cases("photos", PHOTOS + SHARED + "&", 2000),
    Case("photos from a day on", PHOTOS + SHARED + "&date_from=2026-05-07", check=ids(FULL, NULLS)),
    Case("photos from the first moment on", PHOTOS + SHARED + "&date_from=2026-05-09", check=ids(FULL)),
    Case("photos up to a day", PHOTOS + SHARED + "&date_to=2026-05-01&limit=5"),
    Case("photos from a moment on", PHOTOS + SHARED + "&date_from=2026-05-07T08:00:00Z", by="python"),
    Case("photos from a bad day", PHOTOS + SHARED + "&date_from=yesterday", expect=422, by="python"),
    *record_cases("photo", ONE_PHOTO, missing="python"),
    *record_cases("weather record", ONE_WEATHER),
    *RECORD_CASES,
    Case("a tiny number in a diary", DIARIES + "?project_id={own}", who="lead", by="python", before=add_odd),
    Case("a photo id in capitals", f"{DIARIES}{ODD}/entries", who="lead", by="python"),
    *(
        Case(f"an odd record under {path}", path + ODD, who="lead", by="python")
        for path in (DIARIES, ENTRIES, ONE_PHOTO, ONE_WEATHER)
    ),
]
CASES += shipped.cases("/api/v1/daily-diary/productivity/trades")


def figure_cases() -> list[Case]:
    cases = []
    for figure in ("completeness", "workforce-summary"):
        one = DIARIES + "{}/" + figure
        cases += [
            Case(f"{figure} of a full day", one.format(FULL)),
            Case(f"{figure} of an empty day", one.format(NULLS)),
            Case(f"{figure} of a day with crews", one.format(CREWS)),
            Case(f"{figure} of a foreign project", one.format(FOREIGN), who="stranger", expect=404),
            Case(f"{figure} of an unknown day", one.format(UNKNOWN), expect=404),
            Case(f"{figure}, no sign-in", one.format(FULL), who=None, expect=401),
            Case(f"{figure}, a role without the permission", one.format(FULL), who="nobody", expect=403),
        ]
    weather = ROOT + "weather/today" + SHARED
    return [
        *cases,
        Case("weather of a day", weather + "&day=2026-05-06", check=lambda body: len(body) == 2),
        Case("weather of a day without any", weather + "&day=2020-01-01", check=lambda body: body == []),
        Case("weather of today", weather),
        Case("weather of a day that is none", weather + "&day=2026-02-31", expect=422, by="python"),
        Case("weather of a badly written day", weather + "&day=6.5.2026", expect=422, by="python"),
        Case("weather of a foreign project", ROOT + "weather/today?project_id={foreign}", who="stranger", expect=404),
        Case("weather, a role without the permission", weather, who="nobody", expect=403),
    ]


CASES += figure_cases()
