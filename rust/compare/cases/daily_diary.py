"""Site diary: the days of a project, their entries and photos, and one record of each."""

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from kit import Case, World

DIARY, ENTRY, PHOTO, WEATHER = TABLES = [
    "oe_daily_diary_diary",
    "oe_daily_diary_entry",
    "oe_daily_diary_photo",
    "oe_daily_diary_weather",
]
ROOT = "/api/v1/daily-diary/"
DIARIES, ENTRIES, PHOTOS = ROOT + "diaries/", ROOT + "diary-entries/", ROOT + "photos/"
ONE_PHOTO, ONE_WEATHER = ROOT + "diary-photos/", ROOT + "weather-records/"
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
ID = "7c2e0000-0000-4000-8006-00000000000{}"
FULL, NULLS, FOREIGN, ODD, BUSY = (ID.format(i) for i in range(5))
UNKNOWN = ID.format(9)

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
    Case("a tiny number in a diary", DIARIES + "?project_id={own}", who="lead", by="python", before=add_odd),
    Case("a photo id in capitals", f"{DIARIES}{ODD}/entries", who="lead", by="python"),
    *(
        Case(f"an odd record under {path}", path + ODD, who="lead", by="python")
        for path in (DIARIES, ENTRIES, ONE_PHOTO, ONE_WEATHER)
    ),
]
