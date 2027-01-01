"""Site diary: the days of a project, their entries, and what was recorded on site."""

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import uuid4

import shipped
from kit import Case, World

SIGNATURE = "oe_daily_diary_archive_signature"
DIARY, ENTRY, PHOTO, WEATHER, VIDEO, SURVEY, CAPTURE = TABLES = [
    "oe_daily_diary_diary",
    "oe_daily_diary_entry",
    "oe_daily_diary_photo",
    "oe_daily_diary_weather",
    "oe_daily_diary_video",
    "oe_daily_diary_drone_survey",
    "oe_daily_diary_reality_capture",
]
TABLES += [SIGNATURE]
ROOT = "/api/v1/daily-diary/"
DIARIES, ENTRIES, PHOTOS = ROOT + "diaries/", ROOT + "diary-entries/", ROOT + "photos/"
ONE_PHOTO, ONE_WEATHER = ROOT + "diary-photos/", ROOT + "weather-records/"
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
ID = "7c2e0000-0000-4000-8006-00000000000{}"
FULL, NULLS, FOREIGN, ODD, BUSY = (ID.format(i) for i in range(5))
UNKNOWN = ID.format(9)
CREWS = ID.format(8)

VIDEOS, SURVEYS, CAPTURES = ROOT + "diary-videos/", ROOT + "drone-surveys/", ROOT + "reality-captures/"
SIGNATURES = ROOT + "archive-signatures/"
PAIRS, BULK = PHOTOS + "before-after", DIARIES + "{diary_id}/entries/bulk"
ARCHIVE, UNLOCK = DIARIES + "{diary_id}/archive", DIARIES + "{diary_id}/unlock"
MERGE_DAY, MERGE_ENTRY = DIARIES + "{diary_id}/merge/", ENTRIES + "{entry_id}/merge/"
CLOSE, SIGN = DIARIES + "{diary_id}/close", DIARIES + "{diary_id}/sign"
SENSORS = DIARIES + "{diary_id}/sensor-weather"
#: The project of the general cases is in the body of a new record, and else that of the record in the path.
OF = {"project_id": "{project_id}"}
BODY = {
    f"POST {DIARIES}": {**OF, "diary_date": "2026-06-01", "labour_count": 12, "notes": "Öz"},
    f"PATCH {DIARIES}{{diary_id}}": {"labour_count": 13},
    f"POST {ENTRIES}": {"diary_id": "{closed}", "entry_type": "event", "entry_time": "1999-01-03T08:00:00Z"},
    f"POST {BULK}": [{"entry_type": "event", "entry_time": "1999-01-03T08:00:00Z"}],
    f"PATCH {ENTRIES}{{entry_id}}": {"title": "Öz"},
    f"POST {MERGE_DAY}": {"base_version": 1, "against_version": 1, "fields": {"notes": "Öz"}},
    f"POST {MERGE_ENTRY}": {"base_version": 1, "against_version": 1, "fields": {"title": "Öz"}},
    f"POST {ONE_WEATHER}": {**OF, "captured_at": "2026-06-01T08:00:00Z", "temperature_c": "7.5"},
    f"PATCH {ONE_WEATHER}{{weather_id}}": {"temperature_c": "-3.25"},
    f"POST {ONE_PHOTO}": {**OF, "taken_at": "2026-06-01T08:00:00Z", "file_url": "/p/1.jpg"},
    f"POST {VIDEOS}": {**OF, "recorded_at": "2026-06-01T08:00:00Z", "file_url": "/v/1.mp4"},
    f"POST {SURVEYS}": {**OF, "flown_at": "2026-06-01T08:00:00Z", "area_m2": "120.50"},
    f"POST {CAPTURES}": {**OF, "captured_at": "2026-06-01T08:00:00Z", "file_url": "/c/1.e57"},
    f"PATCH {ONE_PHOTO}{{photo_id}}": {"location_label": "Achse B"},
    f"PATCH {VIDEOS}{{video_id}}": {"duration_seconds": 61},
    f"PATCH {SURVEYS}{{survey_id}}": {"pilot_name": "Öz"},
    f"PATCH {CAPTURES}{{ds_id}}": {"accuracy_mm": "2.5"},
    f"POST {SIGN}": {"signer_role": "supervisor"},
}
QUERY = {f"POST {PAIRS}": "&date_a=1999-02-01&date_b=1999-02-02"}
#: Python counts the version, and notes the name a device gave, in a step of its own.
IN_STEPS = {
    f"POST {DIARIES}",
    f"PATCH {DIARIES}{{diary_id}}",
    f"POST {ENTRIES}",
    f"PATCH {ENTRIES}{{entry_id}}",
}
RECORDS = {
    f"POST {ENTRIES}": ENTRIES,
    f"POST {BULK}": DIARIES + "{closed}/entries/bulk",
    f"POST {ARCHIVE}": DIARIES + "{signed}/archive",
    f"POST {UNLOCK}": DIARIES + "{closed}/unlock",
    f"POST {MERGE_DAY}": DIARIES + "{closed}/merge/",
    f"POST {MERGE_ENTRY}": ENTRIES + "{entry}/merge/",
    f"POST {CLOSE}": DIARIES + "{open}/close",
    f"POST {SIGN}": DIARIES + "{closed}/sign",
    f"POST {SENSORS}": DIARIES + "{open}/sensor-weather",
    **{
        f"{method} {path}{{{key}}}": path + name
        for method in ("PATCH", "DELETE")
        for path, key, name in (
            (DIARIES, "diary_id", "{closed}"),
            (ENTRIES, "entry_id", "{entry}"),
            (ONE_WEATHER, "weather_id", "{weather}"),
            (ONE_PHOTO, "photo_id", "{photo}"),
            (VIDEOS, "video_id", "{video}"),
            (SURVEYS, "survey_id", "{survey}"),
            (CAPTURES, "ds_id", "{capture}"),
        )
    },
}
#: Python translates that there is no such record.
MISSING = {route: "python" for route in RECORDS if route.split()[1].startswith((ONE_PHOTO, VIDEOS, SURVEYS))}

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
    VIDEO: {"recorded_at": START, "file_url": "/v", "duration_seconds": 60, "file_size_bytes": 5},
    SURVEY: {"flown_at": START},
    CAPTURE: {"captured_at": START, "capture_type": "mobile_scan", "file_url": "/c"},
}


async def add_odd(world: World) -> None:
    """Rows that only Python can answer. They come late, so that they are in nobody else's way."""
    own = {"id": ODD, "project_id": world.projects["own"]}
    await world.add(DIARY, **PLAIN[DIARY], **own, metadata='{"share": 0.00001}')
    await world.add(ENTRY, **PLAIN[ENTRY], id=ODD, diary_id=ODD, photo_ids=json.dumps([FULL.replace("7c", "7C")]))
    await world.add(PHOTO, **PLAIN[PHOTO], **own, lat=0.00001)
    await world.add(WEATHER, **PLAIN[WEATHER], **own, location_lng=-0.00001)


async def to_write(world: World) -> None:
    """A sealed and a closed day and one record of each kind in every project, all long ago."""
    long_ago = START - timedelta(days=800)

    def then(minutes: int) -> datetime:
        """Lists by moment have no second order, so no two rows of a list may share one."""
        return long_ago + timedelta(minutes=minutes)

    async def add(name: str, table: str, project: str, **values: Any) -> str:
        row = {**PLAIN[table], "created_at": START, "updated_at": START, "project_id": world.projects[project]}
        world.objects[name] = await world.add(table, **{**row, **values})
        return world.objects[name]

    for project in ("shared", "own", "foreign", "company", "archived"):
        await add(f"signed_{project}", DIARY, project, diary_date="1999-01-02", status="signed", version=3)
        await add(f"closed_{project}", DIARY, project, diary_date="1999-01-03", status="closed")
        await add(f"open_{project}", DIARY, project, diary_date="1998-12-31", labour_count=2, notes="Öz")
        await world.add(ENTRY, **PLAIN[ENTRY], id=(entry := str(uuid4())), diary_id=world.objects[f"closed_{project}"])
        world.objects[f"entry_{project}"] = entry
        earlier = START - timedelta(minutes=1)
        await add(
            f"weather_{project}", WEATHER, project, captured_at=earlier, sunrise="05:41", temperature_c=Decimal("-0.5")
        )
        await add(f"photo_{project}", PHOTO, project, taken_at=long_ago, lat=1.5, tags='["a"]')
        await add(f"video_{project}", VIDEO, project, recorded_at=long_ago, tags='["a"]')
        await add(
            f"survey_{project}",
            SURVEY,
            project,
            flown_at=long_ago,
            elevation_min_m=Decimal("10.5"),
            elevation_max_m=Decimal(20),
        )
        await add(
            f"capture_{project}",
            CAPTURE,
            project,
            captured_at=long_ago,
            bbox_min='{"x": 1, "y": -2.5}',
            accuracy_mm=Decimal("0.5"),
        )
    before = {"unlocked_by": None, "unlocked_at": "2024-01-09T07:00:00+00:00", "previous_status": "signed"}
    notes = {"metadata": json.dumps({"unlock_history": [before], "zone": "Süd"})}
    await add("opened_before", DIARY, "shared", diary_date="1999-01-04", status="signed", **notes)
    odd = json.dumps({"unlock_history": {"a": 1}})
    await add("odd_history", DIARY, "shared", diary_date="1999-01-05", status="signed", metadata=odd)
    final = await add("in_archive", DIARY, "shared", diary_date="1999-01-06", status="archived")
    sealed = world.objects["signed_shared"]
    await add("sealed_photo", PHOTO, "shared", taken_at=then(1), diary_id=sealed)
    await add("archived_photo", PHOTO, "shared", taken_at=then(2), diary_id=final)
    await add("open_photo", PHOTO, "shared", taken_at=then(3), diary_id=NULLS)
    await add("opened_day", DIARY, "shared", diary_date="1999-01-09")
    # What devices have named, once with a name that is a number.
    named = {"metadata": '{"client_op_id": "seen-1"}'}
    await add("named_day", DIARY, "shared", diary_date="1999-01-08", **named)
    await add("numbered_day", DIARY, "shared", diary_date="1999-01-10", metadata='{"client_op_id": 5}')
    await add("named_foreign", DIARY, "foreign", diary_date="1999-01-08", metadata='{"client_op_id": "seen-2"}')
    await world.add(ENTRY, **PLAIN[ENTRY], id=str(uuid4()), diary_id=sealed, **named)
    whole = await add("whole_day", DIARY, "shared", diary_date="1999-01-07")
    await add("photo_of_day", PHOTO, "shared", taken_at=then(4), diary_id=whole)
    await add("video_of_day", VIDEO, "shared", recorded_at=then(4), diary_id=whole)
    for name, diary in (("one", whole), ("two", whole), ("sealed", sealed), ("archived", final)):
        world.objects[f"{name}_entry"] = str(uuid4())
        await world.add(ENTRY, **PLAIN[ENTRY], id=world.objects[f"{name}_entry"], diary_id=diary)
    # The nearest photo of the second day may be taken already, and some are too far away.
    places = [(1, 8, 52.5, 13.4), (1, 9, 52.50001, 13.4), (1, 10, 0.0, 0.0), (1, 11, 52.6, 13.4), (1, 12, 9.0, None)]
    places += [(2, 8, 52.50002, 13.40001), (2, 9, 52.50001, 13.4), (2, 10, 0.0, 0.0), (2, 11, 52.6, 13.40022)]
    for day, hour, lat, lng in places:
        at = datetime(1999, 2, day, hour, tzinfo=UTC)
        await add(f"place_{day}_{hour}", PHOTO, "shared", taken_at=at, lat=lat, lng=lng)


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
    await to_write(world)
    await add_merges(world)


async def add_merges(world: World) -> None:
    """What devices changed on two days and an entry."""
    device = {"field": "notes", "side": "device", "device_id": "tablet", "base_version": 1, "version": 2}
    for minute, (kind, record, noted, before, after) in enumerate(
        (
            ("daily_diary", FULL, device, {"notes": "alt", "labour_count": 1}, {"notes": "Öz"}),
            ("daily_diary", FULL, {"field": "weather_summary"}, None, {"weather_summary": {"b": 1, "a": [None]}}),
            ("daily_diary", FULL, {}, {"notes": "alt"}, None),
            ("daily_diary", BUSY, {**device, "version": 2.5}, None, None),
            ("daily_diary_entry", FULL, {**device, "field": "photo_ids"}, {"photo_ids": []}, {"photo_ids": [FULL]}),
        )
    ):
        await world.add(
            "oe_activity_log",
            entity_type=kind,
            entity_id=record,
            action="offline_merge",
            actor_id=world.people["ann"] if minute == 0 else None,
            metadata=json.dumps(noted),
            before_state=json.dumps(before) if before else None,
            after_state=json.dumps(after),
            created_at=START + timedelta(minutes=minute, microseconds=minute % 2),
        )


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
    return [item["id"] for item in body][:2] == [FULL, NULLS]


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


NOTED = "INSERT oe_activity_log"
#: Who hears an event: the activity feed and the webhook.
HEARD = {NOTED: 1, "INSERT oe_integrations_delivery": 1, "UPDATE oe_integrations_delivery": 1}
CHANGED_DAY = {f"UPDATE {DIARY}": 1}
OPTIONS = ("by", "who", "check", "leaves", "again", "together", "statuses", "headers", "python_repeats", "alone")
#: Four at once: each row in its last state, so the update of a delivery is part of its insert.
FOUR = {NOTED: 4, "INSERT oe_integrations_delivery": 4}


def day(name: str, what: str, expect: int = 200, **how: Any) -> Case:
    """Archive or open a day again."""
    how.setdefault("leaves", {**CHANGED_DAY, **HEARD} if expect == 200 else {})
    return Case(name, DIARIES + what, method="POST", expect=expect, **{"who": "manager", **how})


def adder(path: str, table: str, heard: dict[str, int], **least: Any) -> Callable[..., Case]:
    """Makes the cases of a new record. What is no part of a case goes into the body."""

    def create(name: str, expect: int = 201, **how: Any) -> Case:
        case = {key: how.pop(key) for key in OPTIONS if key in how}
        body = {name: value for name, value in {"project_id": "{shared}", **least, **how}.items() if value is not ...}
        case.setdefault("leaves", {f"INSERT {table}": 1, **heard} if expect == 201 else {})
        return Case(name, path, method="POST", expect=expect, body=body, **case)

    return create


def changer(path: str, table: str, key: str) -> Callable[..., Case]:
    def change(name: str, body: Any, expect: int = 200, of: str = key, **how: Any) -> Case:
        how.setdefault("leaves", {f"UPDATE {table}": 1} if expect == 200 else {})
        return Case(name, path + of, method="PATCH", expect=expect, body=body, **how)

    return change


def remove(name: str, path: str, expect: int = 204, **how: Any) -> Case:
    return Case(name, path, method="DELETE", expect=expect, **{"who": "manager", **how})


def removals(path: str, table: str, key: str, missing: str = "python") -> list[Case]:
    gone = {f"DELETE {table}": 1}
    return [
        remove("a record", path + key, leaves=gone),
        remove("an unknown record", path + UNKNOWN, 404, by=missing, leaves={}),
        remove("deleted twice", path + key, again=404, leaves=gone),
        remove("deleted four times at once", path + key, 0, together=4, statuses=(204, 404), leaves=gone),
    ]


new_photo = adder(ONE_PHOTO, PHOTO, HEARD, taken_at="2026-06-01T08:00:00Z", file_url="/p/1.jpg")
new_video = adder(VIDEOS, VIDEO, {}, recorded_at="2026-06-01T08:00:00Z", file_url="/v/1.mp4")
new_survey = adder(SURVEYS, SURVEY, HEARD, flown_at="2026-06-01T08:00:00Z")
new_capture = adder(CAPTURES, CAPTURE, HEARD, captured_at="2026-06-01T08:00:00Z", file_url="/c/1.e57")
change_photo = changer(ONE_PHOTO, PHOTO, "{photo_shared}")
change_video = changer(VIDEOS, VIDEO, "{video_shared}")
change_survey = changer(SURVEYS, SURVEY, "{survey_shared}")
change_capture = changer(CAPTURES, CAPTURE, "{capture_shared}")


def field(name: str, wanted: Any) -> Callable[[Any], bool]:
    return lambda body: body[name] == wanted


EVENING = "2026-05-03T23:30:00-03:00"
DAYS = [
    day("archive a signed day", "{signed_shared}/archive", check=field("status", "archived")),
    day("archive it twice", "{signed_shared}/archive", again=409),
    day(
        "archive it four times at once",
        "{signed_shared}/archive",
        0,
        together=4,
        statuses=(200, 409),
        python_repeats=True,
        leaves={**CHANGED_DAY, NOTED: 1, "INSERT oe_integrations_delivery": 1},
    ),
    day("archive an open day", f"{NULLS}/archive", 409),
    day("archive a closed day", f"{FULL}/archive", 409),
    day("archive an archived day", "{in_archive}/archive", 409),
    day("archive an archived day, German", "{in_archive}/archive", 409, headers={"Accept-Language": "de"}),
    day("archive an unknown day", f"{UNKNOWN}/archive", 404),
    day("archive a day whose id is none", "first/archive", 0, by="python"),
    day("archive a day of a foreign project", "{signed_foreign}/archive", 404, who="stranger"),
    day("archive without the right", "{signed_shared}/archive", 403, who="ann"),
    day(
        "open a closed day",
        "{closed_shared}/unlock?reason=Foto%20%22fehlt%22%20%C3%96%20%F0%9F%98%80",
        check=lambda body: body["status"] == "open" and len(body["metadata"]["unlock_history"]) == 1,
    ),
    day("open a signed day without a reason", "{signed_shared}/unlock", check=field("version", 3)),
    day("open a day with an empty reason", "{signed_shared}/unlock?reason="),
    day(
        "open a day that was open before",
        "{opened_before}/unlock?reason=x",
        check=lambda body: (
            [*body["metadata"]] == ["zone", "unlock_history"] and len(body["metadata"]["unlock_history"]) == 2
        ),
    ),
    day("open a day with nested notes", f"{FULL}/unlock?reason=x"),
    day("open a day with an odd history", "{odd_history}/unlock", by="python"),
    day("open an open day", f"{NULLS}/unlock?reason=x", leaves={}),
    day("open an archived day", "{in_archive}/unlock", 409),
    day("open an unknown day", f"{UNKNOWN}/unlock", 404),
    day("open an unknown day with a long reason", f"{UNKNOWN}/unlock?reason={'x' * 2001}", 422, by="python"),
    day("open with the longest reason", "{closed_shared}/unlock?reason=" + "x" * 2000),
    day("open without the right", "{closed_shared}/unlock", 403, who="ann"),
    day("open a day of a foreign project", "{closed_foreign}/unlock", 404, who="stranger"),
    day("open it twice", "{closed_shared}/unlock?reason=x", again=200),
    day(
        "open it four times at once",
        "{closed_shared}/unlock?reason=x",
        together=4,
        python_repeats=True,
        leaves={**CHANGED_DAY, NOTED: 1, "INSERT oe_integrations_delivery": 1},
    ),
    day(
        "open, close, open again and archive in vain",
        "{closed_shared}/unlock?reason=first",
        then=(
            ("POST", DIARIES + "{closed_shared}/close", None, 200),
            ("POST", DIARIES + "{closed_shared}/unlock?reason=second", None, 200),
            ("POST", DIARIES + "{closed_shared}/archive", None, 409),
        ),
        leaves=None,
    ),
]
PHOTO_WRITES = [
    new_photo("the least", check=lambda body: body["diary_id"] is None and body["mime_type"] == "image/jpeg"),
    new_photo(
        "every field",
        diary_id=NULLS,
        taken_at="2026-06-01T08:00:00.12+05:30",
        photographer_id="{ben}",
        lat=52,
        lng=-13.404954,
        location_label="  Achse \u00a0",
        file_url=" /p/ö.jpg ",
        thumbnail_url="/t/1.jpg",
        mime_type="image/webp",
        file_size_bytes=209715200,
        description='Riß "quer"\n\\ 😀',
        tags=[" Höhe ", "a", ""],
        is_360=True,
        is_drone=True,
        colour="red",
        check=lambda body: body["lat"] == 52.0 and body["tags"] == ["Höhe", "a", ""],
    ),
    new_photo("nulls", diary_id=None, lat=None, thumbnail_url=None, description=None),
    new_photo("an empty thumbnail", thumbnail_url=" ", check=field("thumbnail_url", None)),
    new_photo("a file of the web", file_url="HTTPS://files.example/ü.jpg", leaves=None),
    new_photo("joins its day", taken_at=EVENING, check=field("diary_id", FULL)),
    new_photo("no zone", taken_at="2026-05-03T10:00:00", check=field("taken_at", "2026-05-03T10:00:00")),
    new_photo("a sealed day", 409, taken_at="1999-01-02T10:00:00Z"),
    new_photo("a day named that is sealed", 409, diary_id="{signed_shared}"),
    new_photo("a day named that is archived", 409, diary_id="{in_archive}"),
    new_photo("a day named that is closed", diary_id=FULL),
    new_photo("a space for a T", taken_at="2026-06-01 08:00:00", by="python"),
    new_photo("seconds since 1970", taken_at=1780000000, by="python"),
    new_photo("a tiny latitude", lat=0.00001, by="python"),
    new_photo("a latitude in a text", lat="52.5", by="python"),
    *(
        new_photo(f"refused: {name}", 422, by="python", **values)
        for name, values in {
            "a script for a file": {"file_url": "javascript:alert(1)"},
            "an empty file": {"file_url": "  "},
            "no file": {"file_url": ...},
            "a script for a thumbnail": {"thumbnail_url": "data:x"},
            "no moment": {"taken_at": None},
            "a moment that is none": {"taken_at": "2026-02-30T08:00:00Z"},
            "a latitude off the earth": {"lat": 90.01},
            "another kind of file": {"mime_type": "image/svg+xml"},
            "a file too large": {"file_size_bytes": 209715201},
            "a long place": {"location_label": "x" * 256},
            "null tags": {"tags": None},
            "a number for a tag": {"tags": [1]},
        }.items()
    ),
    new_photo("a foreign project", 404, project_id="{foreign}", who="stranger"),
    new_photo("sent twice", again=201, leaves={f"INSERT {PHOTO}": 2, **dict.fromkeys(HEARD, 2)}),
    new_photo("sent four times at once", together=4, leaves={f"INSERT {PHOTO}": 4, **FOUR}),
    change_photo(
        "every field",
        {
            "diary_id": NULLS,
            "photographer_id": "{ann}",
            "lat": -1,
            "lng": 180,
            "location_label": " B ",
            "thumbnail_url": "http://a.example/t",
            "description": "",
            "tags": [],
            "is_360": True,
            "is_drone": True,
            "is_archived": True,
        },
        check=lambda body: body["location_label"] == "B" and body["lng"] == 180.0,
    ),
    change_photo("nulls", dict.fromkeys(("diary_id", "photographer_id", "lat", "location_label", "thumbnail_url"))),
    change_photo("nothing", {}, leaves={}),
    change_photo("what it was", {"lat": 1.5, "tags": ["a"]}),
    change_photo("a field nobody knows", {"file_url": "/other"}, leaves={}),
    change_photo("a photo of an open day", {"description": "x"}, of="{open_photo}"),
    change_photo("a photo of a signed day", {"description": "x"}, 409, "{sealed_photo}"),
    change_photo("a photo of an archived day", {}, 409, "{archived_photo}"),
    change_photo("a bad address", {"thumbnail_url": "javascript:x"}, 422, by="python"),
    change_photo("an unknown photo", {}, 404, UNKNOWN, by="python"),
    change_photo("a photo of a foreign project", {}, 404, "{photo_foreign}", who="stranger"),
    change_photo("changed twice", {"description": "x"}, again=200, leaves={f"UPDATE {PHOTO}": 2}),
    change_photo("changed four times at once", {"description": "x"}, together=4),
    *removals(ONE_PHOTO, PHOTO, "{photo_shared}"),
    remove("a photo of a signed day", ONE_PHOTO + "{sealed_photo}", 409, leaves={}),
    remove(
        "a photo of an archived day, German", ONE_PHOTO + "{archived_photo}", 409, headers={"Accept-Language": "de"}
    ),
    remove("a photo of a foreign project", ONE_PHOTO + "{photo_foreign}", 404, who="stranger", leaves={}),
]
VIDEO_WRITES = [
    new_video("the least", check=field("duration_seconds", 0)),
    new_video(
        "every field",
        diary_id=FULL,
        recorded_at="2026-06-01T08:00:00.000001Z",
        thumbnail_url="",
        duration_seconds=86400,
        file_size_bytes=2147483647,
        mime_type="video/mp4",
        description=" x ",
        tags=["b"],
        check=field("description", "x"),
    ),
    new_video("another kind of file", 422, mime_type="video/ogg", by="python"),
    new_video("too long", 422, duration_seconds=86401, by="python"),
    new_video("no address", 422, file_url="v.mp4", by="python"),
    new_video("a foreign project", 404, project_id="{foreign}", who="stranger"),
    new_video("sent twice", again=201, leaves={f"INSERT {VIDEO}": 2}),
    new_video("sent four times at once", together=4, leaves={f"INSERT {VIDEO}": 4}),
    change_video(
        "every field",
        {"diary_id": NULLS, "thumbnail_url": "t.jpg", "duration_seconds": 0, "description": "Öz", "tags": ["ä", "b"]},
    ),
    change_video("nulls", {"diary_id": None, "thumbnail_url": None, "description": None}),
    change_video("nothing", {}, leaves={}),
    change_video("a negative time", {"duration_seconds": -1}, 422, by="python"),
    change_video("an unknown video", {}, 404, UNKNOWN, by="python"),
    change_video("a video of a foreign project", {}, 404, "{video_foreign}", who="stranger"),
    change_video("changed twice", {"description": "x"}, again=200, leaves={f"UPDATE {VIDEO}": 2}),
    change_video("changed four times at once", {"description": "x"}, together=4),
    *removals(VIDEOS, VIDEO, "{video_shared}"),
]
SURVEY_WRITES = [
    new_survey("the least", check=field("area_m2", None)),
    new_survey(
        "every field",
        flown_at="2026-06-01T08:00:00+02:00",
        pilot_name=" Öz ",
        drone_model="M",
        area_m2=1234.565,
        ortho_file_url="/o.tif",
        dsm_file_url="https://a.example/d",
        point_cloud_url=" ",
        elevation_min_m="-12000",
        elevation_max_m=10000,
        notes="n",
        check=lambda body: body["area_m2"] == "1234.57" and body["elevation_max_m"] == "10000",
    ),
    new_survey(
        "digits as sent", area_m2="7.5", elevation_min_m="1.0", elevation_max_m=1, check=field("area_m2", "7.5")
    ),
    new_survey("a flight in the future", 422, flown_at="2999-01-01T00:00:00Z", by="python"),
    new_survey("upside down", 422, elevation_min_m=2, elevation_max_m=1, by="python"),
    new_survey("a negative area", 422, area_m2=-1, by="python"),
    new_survey("too large an area", 422, area_m2="100000000.01", by="python"),
    new_survey("too deep", 422, elevation_min_m="-12000.01", by="python"),
    new_survey("a script for a file", 422, dsm_file_url="javascript:x", by="python"),
    new_survey("a foreign project", 404, project_id="{foreign}", who="stranger"),
    new_survey("sent twice", again=201, leaves={f"INSERT {SURVEY}": 2, **dict.fromkeys(HEARD, 2)}),
    new_survey("sent four times at once", together=4, leaves={f"INSERT {SURVEY}": 4, **FOUR}),
    change_survey(
        "every field",
        {
            "flown_at": "2026-06-02T08:00:00.5",
            "pilot_name": "P",
            "drone_model": None,
            "area_m2": "0.005",
            "ortho_file_url": "/o",
            "dsm_file_url": "",
            "point_cloud_url": None,
            "elevation_min_m": 1.25,
            "elevation_max_m": "1.250",
            "notes": " x ",
        },
        check=lambda body: body["area_m2"] == "0.01" and body["flown_at"] == "2026-06-02T08:00:00.500000",
    ),
    change_survey("the stored height stays", {"elevation_min_m": 20}, check=field("elevation_max_m", "20.00")),
    change_survey("above the stored height", {"elevation_min_m": "20.01"}, 422),
    change_survey("below the stored depth", {"elevation_max_m": 10, "pilot_name": "x"}, 422),
    change_survey("no height", {"elevation_max_m": None, "elevation_min_m": 9999}),
    change_survey("both upside down", {"elevation_min_m": 2, "elevation_max_m": 1}, 422, by="python"),
    change_survey("a flight in the future", {"flown_at": "2999-01-01T00:00:00Z"}, 422, by="python"),
    change_survey("nothing", {}, leaves={}),
    change_survey("an unknown survey", {}, 404, UNKNOWN, by="python"),
    change_survey("a survey of a foreign project", {}, 404, "{survey_foreign}", who="stranger"),
    change_survey("changed twice", {"notes": "x"}, again=200, leaves={f"UPDATE {SURVEY}": 2}),
    change_survey("changed four times at once", {"notes": "x"}, together=4),
    *removals(SURVEYS, SURVEY, "{survey_shared}"),
]
CAPTURE_WRITES = [
    new_capture("the least", check=field("capture_type", "laser_scan")),
    new_capture(
        "every field",
        captured_at="2026-06-01T08:00:00-03:30",
        capture_type="photogrammetry",
        point_count_estimate=2000000000,
        bbox_min={"y": 1, "x": -0.5, "ö": 0},
        bbox_max={},
        accuracy_mm=0.125,
        notes="n",
        linked_bim_model_ref=UNKNOWN,
        check=lambda body: body["accuracy_mm"] == "0.13" and [*body["bbox_min"]] == ["y", "x", "ö"],
    ),
    new_capture("a corner in texts", bbox_min={"x": "1.5"}, by="python"),
    new_capture("a tiny corner", bbox_min={"x": 0.00001}, by="python"),
    new_capture("another kind", 422, capture_type="sketch", by="python"),
    new_capture("too many points", 422, point_count_estimate=2000000001, by="python"),
    new_capture("no accuracy at all", 422, accuracy_mm=1000000, by="python"),
    new_capture("a corner without a number", 422, bbox_max={"x": None}, by="python"),
    new_capture("a foreign project", 404, project_id="{foreign}", who="stranger"),
    new_capture("sent twice", again=201, leaves={f"INSERT {CAPTURE}": 2, **dict.fromkeys(HEARD, 2)}),
    new_capture("sent four times at once", together=4, leaves={f"INSERT {CAPTURE}": 4, **FOUR}),
    change_capture(
        "every field",
        {
            "captured_at": "2026-06-02T08:00:00Z",
            "capture_type": "laser_scan",
            "point_count_estimate": 0,
            "bbox_min": {"z": 3},
            "bbox_max": {"z": 4.25},
            "accuracy_mm": "999999",
            "notes": "",
            "linked_bim_model_ref": UNKNOWN,
        },
    ),
    change_capture(
        "nulls",
        dict.fromkeys(("point_count_estimate", "bbox_min", "bbox_max", "accuracy_mm", "notes", "linked_bim_model_ref")),
    ),
    change_capture("the stored corner stays", {"notes": "x"}, check=field("bbox_min", {"x": 1.0, "y": -2.5})),
    change_capture("nothing", {}, leaves={}),
    change_capture("an unknown capture", {}, 404, UNKNOWN),
    change_capture("a capture of a foreign project", {}, 404, "{capture_foreign}", who="stranger"),
    change_capture("changed twice", {"notes": "x"}, again=200, leaves={f"UPDATE {CAPTURE}": 2}),
    change_capture("changed four times at once", {"notes": "x"}, together=4),
    *removals(CAPTURES, CAPTURE, "{capture_shared}", missing="rust"),
]

new_day = adder(DIARIES, DIARY, {}, diary_date="2026-06-01")
change_day = changer(DIARIES, DIARY, "{closed_shared}")
new_entry = adder(
    ENTRIES,
    ENTRY,
    {},
    project_id=...,
    diary_id="{closed_shared}",
    entry_type="general",
    entry_time="1999-01-03T08:00:00Z",
)
change_entry = changer(ENTRIES, ENTRY, "{entry_shared}")
new_weather = adder(ONE_WEATHER, WEATHER, {}, captured_at="2026-06-01T08:00:00Z")
change_weather = changer(ONE_WEATHER, WEATHER, "{weather_shared}")


def one_wins(route: Callable[..., Case], column: str, table: str) -> Case:
    """Python checks the version before it locks the row, and loses a change."""
    return route(
        "changed at once by four who saw the same version",
        {column: "x {nth}", "version": 1},
        0,
        alone=(200, 409, 409, 409),
        check=refusal(code="version_conflict", current_version=2),
        leaves={f"UPDATE {table}": 1},
    )


def refusal(**wanted: Any) -> Callable[[Any], bool]:
    return lambda body: wanted.items() <= body["detail"].items()


GERMAN = {"Accept-Language": "de"}
STALE = refusal(code="version_conflict", current_version=1)
DAY_WRITES = [
    new_day("the least", check=lambda body: body["status"] == "open" and body["weather_summary"] == {}),
    new_day(
        "every field",
        diary_date="2026-12-01",
        site_supervisor_id="{ben}",
        weather_summary={"t": 21.5, "text": "Öz"},
        labour_count=10000,
        equipment_count=5000,
        notes=' \u00a0Riß "quer"\n ',
        metadata={"b": 1, "a": {"z": None}},
        status="signed",
        check=lambda body: body["notes"] == 'Riß "quer"' and body["status"] == "open",
    ),
    new_day("nulls", site_supervisor_id=None, notes=None, client_op_id=None),
    new_day("machines without a crew", labour_count=0, equipment_count=3),
    new_day("a key with blanks in its notes", metadata={" a ": 1}, by="python"),
    new_day("a day that is there", 409, diary_date="1999-01-03"),
    new_day("a day that is there, German", 409, diary_date="1999-01-02", headers=GERMAN),
    new_day(
        "named by the device", client_op_id=" op-1 ", check=lambda body: body["metadata"] == {"client_op_id": "op-1"}
    ),
    new_day(
        "named by the device over its own notes",
        client_op_id="op_1.a:b",
        metadata={"client_op_id": 1, "a": 2},
        check=lambda body: list(body["metadata"].items()) == [("client_op_id", "op_1.a:b"), ("a", 2)],
    ),
    new_day("a day the device has sent", 200, client_op_id="seen-1", check=field("diary_date", "1999-01-08")),
    new_day("a name that only looks like it", client_op_id="seen_1"),
    new_day("a name of a foreign day", client_op_id="seen-2"),
    new_day("a name that is a number elsewhere", client_op_id="5"),
    *(
        new_day(f"refused: {name}", 422, by="python", **values)
        for name, values in {
            "no day": {"diary_date": ...},
            "a day that is none": {"diary_date": "2026-02-30"},
            "a day in the future": {"diary_date": "2999-01-01"},
            "a day with a time": {"diary_date": "2026-06-01T00:00:00Z"},
            "too many people": {"labour_count": 10001},
            "fewer than none": {"equipment_count": -1},
            "null people": {"labour_count": None},
            "null notes of the device": {"metadata": None},
            "a name with a space": {"client_op_id": "a b"},
            "a long name": {"client_op_id": "x" * 65},
        }.items()
    ),
    new_day("a foreign project", 404, project_id="{foreign}", who="stranger"),
    new_day("sent twice", again=409),
    new_day("sent twice by a device", client_op_id="op-2", again=200),
    new_day("sent four times at once", 0, together=4, statuses=(201, 409), leaves={f"INSERT {DIARY}": 1}),
    new_day(
        "sent four times at once by a device",
        0,
        client_op_id="op-3",
        together=4,
        statuses=(200, 201, 409),
        leaves={f"INSERT {DIARY}": 1},
    ),
    change_day(
        "every field",
        {
            "version": 1,
            "site_supervisor_id": "{ann}",
            "weather_summary": {"b": [1, 2.5], "a": "ö"},
            "labour_count": 0,
            "equipment_count": 5000,
            "notes": "  ",
            "metadata": {},
        },
        check=lambda body: body["version"] == 2 and body["notes"] == "",
    ),
    change_day(
        "nulls", {"site_supervisor_id": None, "notes": None, "version": None}, of=FULL, check=field("version", 8)
    ),
    change_day("nothing", {}, check=field("version", 2)),
    change_day("a day that never counted", {"notes": "x"}, of=NULLS, check=field("version", 2)),
    change_day("an old version", {"version": 2, "notes": "x"}, 409, check=STALE),
    change_day("an old version of a rich day", {"version": 6}, 409, of=FULL, check=refusal(current_version=7)),
    change_day("an old version, German", {"version": 9}, 409, headers=GERMAN, check=STALE),
    change_day("a version in the header", {"notes": "x"}, headers={"If-Match": '"1"'}, by="python"),
    change_day("an old version in the header", {"notes": "x"}, 409, headers={"If-Match": '"2"'}, by="python"),
    change_day("version 0", {"version": 0}, 422, by="python"),
    change_day("a signed day", {"notes": "x"}, 409, of="{signed_shared}", check=refusal(code="diary_signed_immutable")),
    change_day(
        "an old version of a signed day", {"version": 1}, 409, of="{signed_shared}", check=refusal(current_version=3)
    ),
    change_day("an archived day", {}, 409, of="{in_archive}", check=refusal(status="archived")),
    change_day("too many machines", {"equipment_count": 5001}, 422, by="python"),
    change_day("an unknown day", {}, 404, of=UNKNOWN),
    change_day("a day of a foreign project", {}, 404, of="{closed_foreign}", who="stranger"),
    change_day("changed twice", {"notes": "x"}, again=200, check=field("version", 2)),
    change_day("changed twice from one version", {"notes": "x", "version": 1}, again=409),
    change_day(
        "changed four times at once",
        {"notes": "x"},
        0,
        together=4,
        statuses=(200,),
        leaves={f"UPDATE {DIARY}": 1},
    ),
    one_wins(change_day, "notes", DIARY),
    remove("an unknown day", DIARIES + UNKNOWN, 404, leaves={}),
    remove(
        "a day with all it holds",
        DIARIES + "{whole_day}",
        leaves={f"DELETE {DIARY}": 1, f"DELETE {ENTRY}": 2, f"UPDATE {PHOTO}": 1, f"UPDATE {VIDEO}": 1},
    ),
    remove("a signed day", DIARIES + "{signed_shared}", 409, leaves={}, check=refusal(code="diary_signed_immutable")),
    remove("an archived day", DIARIES + "{in_archive}", 409, leaves={}, headers=GERMAN),
    remove("a day of a foreign project", DIARIES + "{closed_foreign}", 404, who="stranger", leaves={}),
    remove("a day, deleted twice", DIARIES + "{opened_day}", again=404, leaves={f"DELETE {DIARY}": 1}),
    remove(
        "a day, deleted four times at once",
        DIARIES + "{opened_day}",
        0,
        together=4,
        statuses=(204, 404),
        leaves={f"DELETE {DIARY}": 1},
    ),
]
ONE_ENTRY = {"entry_type": "delivery", "entry_time": "1999-01-03T08:00:00+01:00"}


def bulk(name: str, body: Any, expect: int = 201, of: str = "{closed_shared}", **how: Any) -> Case:
    new = {f"INSERT {ENTRY}": len(body)} if expect == 201 and body else {}
    how.setdefault("leaves", new)
    return Case(name, f"{DIARIES}{of}/entries/bulk", method="POST", expect=expect, body=body, **how)


ENTRY_WRITES = [
    new_entry("the least", check=lambda body: body["title"] == "" and body["version"] == 1),
    new_entry(
        "every field",
        entry_type="photo_note",
        entry_time="1999-01-03T08:00:00.5-03:30",
        title=" Beton \u2013 Öz ",
        description='Riß "quer"\n\\ 😀',
        source_module="purchase",
        source_ref=UNKNOWN,
        author_id="{ben}",
        photo_ids=[FULL, UNKNOWN],
        metadata={"b": 1, "a": {"share": 0.5}},
        check=lambda body: body["title"] == "Beton – Öz" and body["photo_ids"] == [FULL, UNKNOWN],
    ),
    new_entry("nulls", description=None, source_module=None, source_ref=None, author_id=None),
    new_entry("a moment of another day", entry_time="2005-01-03T08:00:00Z"),
    new_entry("a signed day", 409, diary_id="{signed_shared}", check=refusal(code="entry_signed_immutable")),
    new_entry("an archived day, German", 409, diary_id="{in_archive}", headers=GERMAN),
    new_entry("an unknown day", 404, diary_id=UNKNOWN),
    new_entry("a day of a foreign project", 404, diary_id="{closed_foreign}", who="stranger"),
    new_entry("named by the device", client_op_id="op-1", check=field("metadata", {"client_op_id": "op-1"})),
    new_entry("an entry the device has sent", 200, diary_id="{signed_shared}", client_op_id="seen-1"),
    new_entry("a name of another day", client_op_id="seen-1"),
    *(
        new_entry(f"refused: {name}", 422, by="python", **values)
        for name, values in {
            "another kind": {"entry_type": "note"},
            "no moment": {"entry_time": ...},
            "a null title": {"title": None},
            "a long title": {"title": "x" * 501},
            "a photo that is no id": {"photo_ids": ["a"]},
            "a long name of the device": {"client_op_id": "x" * 65},
        }.items()
    ),
    new_entry("sent twice", again=201, leaves={f"INSERT {ENTRY}": 2}),
    new_entry("sent twice by a device", client_op_id="op-2", again=200),
    new_entry("sent four times at once", together=4, leaves={f"INSERT {ENTRY}": 4}),
    new_entry(
        "sent four times at once by a device",
        0,
        client_op_id="op-3",
        together=4,
        statuses=(200, 201),
        python_repeats=True,
        leaves={f"INSERT {ENTRY}": 1},
    ),
    bulk("no entries", [], check=lambda body: body == []),
    bulk(
        "two entries",
        [{**ONE_ENTRY, "title": " a "}, {**ONE_ENTRY, "photo_ids": [FULL], "metadata": {"a": 1}, "author_id": "{ann}"}],
        check=lambda body: [entry["title"] for entry in body] == ["a", ""],
    ),
    bulk("the most entries", [{**ONE_ENTRY, "title": str(i)} for i in range(500)]),
    bulk("more than the most", [ONE_ENTRY] * 501, 422, by="python"),
    bulk("one bad among good ones", [ONE_ENTRY, {**ONE_ENTRY, "entry_type": "x"}], 422, by="python"),
    bulk("a row that is none", [ONE_ENTRY, 1], 422, by="python"),
    bulk("entries of a signed day", [ONE_ENTRY], 409, of="{signed_shared}"),
    bulk("no entries of an archived day", [], 409, of="{in_archive}"),
    bulk("entries of an unknown day", [ONE_ENTRY], 404, of=UNKNOWN),
    bulk("entries of a day of a foreign project", [ONE_ENTRY], 404, of="{closed_foreign}", who="stranger"),
    bulk("entries sent twice", [ONE_ENTRY], again=201, leaves={f"INSERT {ENTRY}": 2}),
    bulk("entries sent four times at once", [ONE_ENTRY], together=4, leaves={f"INSERT {ENTRY}": 4}),
    change_entry(
        "every field",
        {
            "version": 1,
            "entry_type": "visitor",
            "entry_time": "1999-01-03T08:00:00+02:00",
            "title": " ",
            "description": "ö",
            "source_module": "m",
            "source_ref": FULL,
            "author_id": "{ann}",
            "photo_ids": [],
            "metadata": {"z": [1.5], "a": None},
        },
        check=lambda body: body["version"] == 2 and body["entry_time"] == "1999-01-03T08:00:00+02:00",
    ),
    change_entry("nulls", dict.fromkeys(("description", "source_module", "source_ref", "author_id")), of=FULL),
    change_entry("nothing", {}, check=field("version", 2)),
    change_entry("an old version", {"version": 5, "title": "x"}, 409, check=STALE),
    change_entry("an old version of a rich entry", {"version": 2}, 409, of=FULL, check=refusal(current_version=3)),
    change_entry("a version in the header", {"title": "x"}, headers={"If-Match": "1"}, by="python"),
    change_entry("another kind", {"entry_type": "x"}, 422, by="python"),
    change_entry("an entry of a signed day", {"title": "x"}, 409, of="{sealed_entry}"),
    change_entry("an old version in a signed day", {"version": 7}, 409, of="{sealed_entry}", check=STALE),
    change_entry("an entry of an archived day", {}, 409, of="{archived_entry}", headers=GERMAN),
    change_entry("an unknown entry", {}, 404, of=UNKNOWN),
    change_entry("an entry of a foreign project", {}, 404, of="{entry_foreign}", who="stranger"),
    change_entry("changed twice", {"title": "x"}, again=200, check=field("version", 2)),
    change_entry(
        "changed four times at once from one version",
        {"title": "x", "version": 1},
        0,
        together=4,
        statuses=(200, 409),
        leaves={f"UPDATE {ENTRY}": 1},
    ),
    one_wins(change_entry, "title", ENTRY),
    *removals(ENTRIES, ENTRY, "{entry_shared}", missing="rust"),
    remove("an entry of a signed day", ENTRIES + "{sealed_entry}", 409, leaves={}),
    remove("an entry of an archived day, German", ENTRIES + "{archived_entry}", 409, leaves={}, headers=GERMAN),
    remove("an entry of a foreign project", ENTRIES + "{entry_foreign}", 404, who="stranger", leaves={}),
]
WEATHER_WRITES = [
    new_weather("the least", check=field("source", "manual")),
    new_weather(
        "every field",
        captured_at="2026-06-01T08:00:00.12+05:30",
        source="sensor",
        temperature_c=-100,
        humidity_pct="100.00",
        wind_speed_kmh=0.125,
        precipitation_mm="9999",
        conditions_code=" 61 ",
        conditions_text="Regen, Öz",
        sunrise="2026-06-01T04:51",
        sunset="2026-06-01T21:17",
        location_lat=52.5,
        location_lng=-13,
        metadata={"b": 1, "a": {"share": 0.5}},
        check=lambda body: body["wind_speed_kmh"] == "0.13" and body["temperature_c"] == "-100",
    ),
    new_weather("nulls", temperature_c=None, sunrise=None, conditions_text=None, location_lat=None),
    new_weather("a forecast", source="open_meteo", captured_at="2999-01-01T00:00:00Z"),
    new_weather("only a sunset", sunset="21:17", sunrise=" "),
    new_weather("the sun of a place far east", sunrise="2026-06-01T20:00:00Z", sunset="2026-06-02T07:00:00Z"),
    new_weather("a sunset after midnight", sunrise="03:10", sunset="00:40", by="python"),
    *(
        new_weather(f"refused: {name}", 422, by="python", **values)
        for name, values in {
            "a reading in the future": {"captured_at": "2999-01-01T00:00:00Z"},
            "a sun that sets first": {"sunrise": "21:17", "sunset": "05:41"},
            "too hot": {"temperature_c": "100.01"},
            "too dry": {"humidity_pct": -1},
            "another source": {"source": "radio"},
            "no moment": {"captured_at": ...},
            "a place off the earth": {"location_lng": 180.5},
        }.items()
    ),
    new_weather("a foreign project", 404, project_id="{foreign}", who="stranger"),
    new_weather("sent twice", again=201, leaves={f"INSERT {WEATHER}": 2}),
    new_weather("sent four times at once", together=4, leaves={f"INSERT {WEATHER}": 4}),
    change_weather(
        "every field",
        {
            "captured_at": "2026-06-02T08:00:00",
            "source": "sensor",
            "temperature_c": "0.005",
            "humidity_pct": 1,
            "wind_speed_kmh": 0,
            "precipitation_mm": 2.5,
            "conditions_code": "",
            "conditions_text": "x",
            "sunrise": "05:00",
            "sunset": "21:00",
            "location_lat": -90,
            "location_lng": 180,
            "metadata": {"a": 1},
        },
        check=lambda body: body["temperature_c"] == "0.01" and body["captured_at"] == "2026-06-02T08:00:00",
    ),
    change_weather(
        "nulls", dict.fromkeys(("temperature_c", "humidity_pct", "sunrise", "sunset", "location_lat")), of=FULL
    ),
    change_weather("nothing", {}, leaves={}),
    change_weather("a sunset after the stored sunrise", {"sunset": "20:00"}, check=field("sunrise", "05:41")),
    change_weather("a sunset before the stored sunrise", {"sunset": "05:00"}, 422, by="python"),
    change_weather("a reading in the future", {"captured_at": "2999-01-01T00:00:00Z"}, 422, by="python"),
    change_weather("too windy", {"wind_speed_kmh": 1000.5}, 422, by="python"),
    change_weather("an unknown record", {}, 404, of=UNKNOWN),
    change_weather("a record of a foreign project", {}, 404, of="{weather_foreign}", who="stranger"),
    change_weather("changed twice", {"conditions_text": "x"}, again=200, leaves={f"UPDATE {WEATHER}": 2}),
    change_weather("changed four times at once", {"conditions_text": "x"}, together=4),
    *removals(ONE_WEATHER, WEATHER, "{weather_shared}", missing="rust"),
]


def pairs(name: str, query: str, found: int | None = None, expect: int = 200, **how: Any) -> Case:
    check = None if found is None else lambda body: len(body["pairs"]) == found
    path = f"{PAIRS}?project_id={{shared}}&{query}"
    return Case(name, path, method="POST", expect=expect, check=check, leaves={}, **how)


DAYS_OF_PAIRS = "date_a=1999-02-01&date_b=1999-02-02"
PAIR_CASES = [
    pairs("near each other", DAYS_OF_PAIRS, 4),
    pairs("in the same place", DAYS_OF_PAIRS + "&location_radius_m=0", 2),
    pairs("within three metres", DAYS_OF_PAIRS + "&location_radius_m=3.0", 3),
    pairs("within ten kilometres", DAYS_OF_PAIRS + "&location_radius_m=10000", 4),
    pairs("with moments", "date_a=1999-02-02T23:00:00Z&date_b=1999-02-01T01:00:00", 4),
    pairs("of one day", "date_a=1999-02-01&date_b=1999-02-01"),
    pairs("of days without photos", "date_a=1998-02-01&date_b=1998-02-02", 0),
    pairs("too far", DAYS_OF_PAIRS + "&location_radius_m=10001", expect=422, by="python"),
    pairs("no second day", "date_a=1999-02-01", expect=422, by="python"),
    pairs("a day that is none", "date_a=1999-02-30&date_b=1999-02-01", expect=422, by="python"),
    Case(
        "photos of a foreign project",
        f"{PAIRS}?project_id={{foreign}}&{DAYS_OF_PAIRS}",
        method="POST",
        who="stranger",
        expect=404,
        leaves={},
    ),
]

EMPTY = [
    Case("no diaries", DIARIES + SHARED, check=none(100)),
    Case("no photos", PHOTOS + SHARED, check=none(500)),
]
CASES = [
    *DAYS,
    *PHOTO_WRITES,
    *VIDEO_WRITES,
    *SURVEY_WRITES,
    *CAPTURE_WRITES,
    *DAY_WRITES,
    *ENTRY_WRITES,
    *WEATHER_WRITES,
    *PAIR_CASES,
    Case("the latest day first", DIARIES + SHARED, check=lambda body: body["items"][0]["id"] == FULL),
    *page_cases("diaries", DIARIES + SHARED + "&", 500),
    Case("diaries by status", DIARIES + SHARED + "&status=closed&date_from=2026-01-01", check=ids(FULL)),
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

DASHBOARD, BY_DAY, MERGES = ROOT + "dashboard", PHOTOS + "timeline", "/merge-audit/"
EMPTY += [
    Case("no dashboard", DASHBOARD + SHARED, check=lambda body: body["diaries_by_date"] == {}),
    Case("no photo timeline", BY_DAY + SHARED, check=lambda body: body["buckets"] == []),
]
CASES += [
    Case(
        "dashboard",
        DASHBOARD + SHARED,
        check=lambda body: body["signed_count"] > 1 and body["photos_total"] > 3 and body["drone_surveys_total"] > 1,
    ),
    Case("dashboard, administrator", DASHBOARD + "?project_id={foreign}", who="admin"),
    Case("dashboard of a foreign project", DASHBOARD + "?project_id={foreign}", who="stranger", expect=404),
    Case("dashboard without a project", DASHBOARD, expect=422, by="python"),
    Case("photo timeline", BY_DAY + SHARED, check=lambda body: len(body["buckets"]) > 2),
    Case("photo timeline of a foreign project", BY_DAY + "?project_id={foreign}", who="stranger", expect=404),
    Case("photo timeline from a moment on", BY_DAY + SHARED + "&date_from=2026-05-07T08:00:00Z", by="python"),
    Case("photo timeline from a bad day", BY_DAY + SHARED + "&date_to=yesterday", expect=422, by="python"),
    Case("merges of a day", DIARIES + FULL + MERGES, check=lambda body: body["items"][0]["new_value"] == "Öz"),
    Case("merges of a day, a page", DIARIES + FULL + MERGES + "?limit=1&offset=1", check=size(1)),
    Case("merges of a day without any", DIARIES + NULLS + MERGES, check=none(1000)),
    Case("merges in an odd form", DIARIES + BUSY + MERGES, expect=0, by="python"),
    Case("merges of a day, too many", DIARIES + FULL + MERGES + "?limit=1001", expect=422, by="python"),
    Case("merges of a foreign day", DIARIES + FOREIGN + MERGES, who="stranger", expect=404),
    Case("merges of an unknown day", DIARIES + UNKNOWN + MERGES, expect=404),
    Case("merges of an entry", ENTRIES + FULL + MERGES, check=size(1)),
    Case("merges of a foreign entry", ENTRIES + FOREIGN + MERGES, who="stranger", expect=404),
    Case("merges of an unknown entry", ENTRIES + UNKNOWN + MERGES, expect=404),
]


def merge(name: str, of: str, fields: Any, expect: int = 200, seen: tuple[Any, Any] = (1, 1), **how: Any) -> Case:
    """A device settles what it changed while it was offline. `chosen` and `base` go into the body."""
    body = {"base_version": seen[0], "against_version": seen[1], "fields": fields}
    if (chosen := how.pop("chosen", None)) is not None:
        body["resolutions"] = chosen
    body |= {key: how.pop(key) for key in ("base", "device_id") if key in how}
    if expect == 200:
        table = ENTRY if of.startswith(ENTRIES) else DIARY
        named = len({*fields, *(chosen or {})})
        how.setdefault("leaves", {f"UPDATE {table}": 1, **HEARD, NOTED: named + 1})
    how.setdefault("leaves", {})
    return Case(f"merge: {name}", of + "/merge/", method="POST", expect=expect, body=body, **how)


def merged(version: int, **sides: str) -> Callable[[Any], bool]:
    return lambda body: (
        body["version"] == body["item"]["version"] == version
        and {row["field"]: row["side"] for row in body["merged"]} == sides
        and [row["field"] for row in body["merged"]] == sorted(sides)
    )


_DAY, _ENTRY = DIARIES + "{closed_shared}", ENTRIES + "{entry_shared}"
_BOTH = {"notes": "vom Gerät", "labour_count": 12}
CASES += [
    merge("a day nobody else touched", _DAY, _BOTH, check=merged(2, notes="mine", labour_count="mine")),
    merge("nothing", _DAY, {}, check=merged(2)),
    merge("a day without a version", DIARIES + NULLS, {"notes": " x "}, check=merged(2, notes="mine")),
    merge(
        "every field of a rich day",
        DIARIES + FULL,
        {"notes": None, "labour_count": 0, "equipment_count": 3, "weather_summary": {"z": [1.5, None], "a": "Öz"}},
        seen=(7, 7),
        device_id="phone-1",
        check=lambda body: body["item"]["notes"] is None and [*body["item"]["weather_summary"]] == ["z", "a"],
    ),
    merge(
        "the weather in another order",
        DIARIES + FULL,
        {"weather_summary": {"text": "heiter", "t": 21.5}},
        seen=(7, 7),
        check=merged(8, weather_summary="mine"),
    ),
    merge(
        "both sides chosen",
        DIARIES + FULL,
        {"notes": "beides", "labour_count": 40},
        seen=(5, 7),
        chosen={"notes": "manual", "labour_count": "theirs", "equipment_count": "theirs"},
        check=merged(8, notes="manual", labour_count="theirs", equipment_count="theirs"),
    ),
    merge("a number both have changed", DIARIES + FULL, {"labour_count": 40}, seen=(5, 7)),
    merge("a conflict", DIARIES + FULL, _BOTH, 422, seen=(5, 7), by="python"),
    merge("a conflict, German", DIARIES + FULL, _BOTH, 422, seen=(5, 7), by="python", headers=GERMAN),
    merge("a conflict by the first text", DIARIES + FULL, _BOTH, 422, seen=(7, 7), base={"notes": "alt"}, by="python"),
    merge("a text the server left alone", _DAY, _BOTH, base={"notes": None}, check=field("version", 2)),
    merge("an old version", DIARIES + FULL, _BOTH, 409, seen=(5, 6), check=refusal(current_version=7)),
    merge("an old version, German", DIARIES + FULL, _BOTH, 409, seen=(5, 6), headers=GERMAN),
    merge("a signed day", DIARIES + "{signed_shared}", _BOTH, 409, check=refusal(code="diary_signed_immutable")),
    merge("an archived day", DIARIES + "{in_archive}", _BOTH, 409),
    merge("an unknown day", DIARIES + UNKNOWN, _BOTH, 404),
    merge("a day of a foreign project", DIARIES + "{closed_foreign}", _BOTH, 404, who="stranger"),
    merge("a day without the right", _DAY, _BOTH, 403, who="viewer"),
    merge("a day, sent twice", _DAY, _BOTH, again=409, check=merged(2, notes="mine", labour_count="mine")),
    *(
        merge(f"refused: {name}", _DAY, fields, 422, by="python", **how)
        for name, fields, how in (
            ("a field that is none", {"status": "signed"}, {}),
            ("a count below zero", {"labour_count": -1}, {}),
            ("a count that is a text", {"labour_count": "3"}, {}),
            ("a count that is true", {"labour_count": True}, {}),
            ("a long text", {"notes": "x" * 20_001}, {}),
            ("weather that is a list", {"weather_summary": []}, {}),
            ("an unknown side", {"notes": "x"}, {"chosen": {"notes": "both"}}),
            ("a side without a value", {}, {"chosen": {"notes": "mine"}}),
            ("version 0", {"notes": "x"}, {"seen": (0, 1)}),
            ("no version", {"notes": "x"}, {"seen": (1, None)}),
            ("a long device", {"notes": "x"}, {"device_id": "x" * 65}),
        )
    ),
    merge(
        "an entry",
        _ENTRY,
        {"title": "", "description": "Riß", "photo_ids": [UNKNOWN, FULL]},
        check=merged(2, title="mine", description="mine", photo_ids="mine"),
    ),
    merge("a rich entry", ENTRIES + FULL, {}, seen=(1, 3), chosen={"photo_ids": "theirs"}, check=field("version", 4)),
    merge("photos both have changed", _ENTRY, {"photo_ids": [FULL]}, 422, base={"photo_ids": [ODD]}, by="python"),
    # Python undoes the change after it has published the event.
    merge("a photo that is none", _ENTRY, {"photo_ids": ["x"]}, 0, by="python", leaves=HEARD),
    merge("an entry without a title", _ENTRY, {"title": None}, 0, by="python"),
    merge("a title that is too long", _ENTRY, {"title": "x" * 501}, 422, by="python"),
    merge("an old version of an entry", ENTRIES + FULL, {"title": "x"}, 409, check=refusal(current_version=3)),
    merge("an entry of a signed day", ENTRIES + "{sealed_entry}", {"title": "x"}, 409),
    merge("an entry of an archived day, German", ENTRIES + "{archived_entry}", {}, 409, headers=GERMAN),
    merge("an unknown entry", ENTRIES + UNKNOWN, {}, 404),
    merge("an entry of a foreign project", ENTRIES + "{entry_foreign}", {}, 404, who="stranger"),
    merge("an entry without the right", _ENTRY, {}, 403, who="viewer"),
]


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
        Case("weather of a day", weather + "&day=2026-05-06", check=lambda body: len(body) == 3),
        Case("weather of a day without any", weather + "&day=2020-01-01", check=lambda body: body == []),
        Case("weather of today", weather),
        Case("weather of a day that is none", weather + "&day=2026-02-31", expect=422, by="python"),
        Case("weather of a badly written day", weather + "&day=6.5.2026", expect=422, by="python"),
        Case("weather of a foreign project", ROOT + "weather/today?project_id={foreign}", who="stranger", expect=404),
        Case("weather, a role without the permission", weather, who="nobody", expect=403),
    ]


CASES += figure_cases()


def productivity(name: str, expect: int = 200, **sent: Any) -> Case:
    path = "/api/v1/daily-diary/productivity/compute"
    body = {"trade": "earthworks", **sent}
    how: dict[str, Any] = {"by": "python"} if expect == 422 else {}
    return Case(f"productivity: {name}", path, method="POST", expect=expect, body=body, leaves={}, **how)


CASES += [
    productivity("a dry day"),
    productivity("some rain", rain_hours=3, precipitation_mm=3.5),
    productivity("rain for longer than the shift", trade="roofing", rain_hours=12, working_hours=6),
    productivity("too cold", trade="concrete", temperature_c=-2.5),
    productivity("too warm", trade="concrete", temperature_c=40),
    productivity("every stop", trade="roofing", temperature_c=0, wind_speed_kmh=80, rain_hours=2, precipitation_mm=7),
    productivity("a trade nobody lists", trade=" dancing ", rain_hours=1),
    productivity("a share that does not end", rain_hours=1, working_hours=7),
    productivity("too many hours", 422, rain_hours=25),
    productivity("no trade", 422, trade=""),
]


async def to_measure(world: World) -> None:
    """An open day and a weather station, made late and outside the project other modules count."""
    if "measured" in world.objects:
        return
    of = world.projects["company"]
    day = {**PLAIN[DIARY], "diary_date": "1999-01-09", "created_at": START, "updated_at": START}
    world.objects["measured"] = await world.add(DIARY, **day, project_id=of)
    device = await world.fill(
        "oe_site_sensors_device",
        project_id=of,
        code="WS-1",
        kind="weather",
        unit="m/s",
    )
    for day, value in ((9, 3.125), (9, 7.5), (3, 4.0)):
        await world.db.execute(
            "INSERT INTO oe_site_sensors_reading (device_id, recorded_at, value, source, note) "
            "VALUES ($1, $2, $3, 'device', '')",
            device,
            datetime(1999, 1, day, 6 + int(value), tzinfo=UTC),
            value,
        )


def sensors(name: str, diary: str, expect: int = 200, **how: Any) -> Case:
    how.setdefault("who", "admin")
    how.setdefault("before", to_measure)
    how.setdefault("leaves", {})
    path = f"{DIARIES}{diary}/sensor-weather"
    return Case(f"sensor weather: {name}", path, method="POST", expect=expect, **how)


MEASURED = {f"UPDATE {DIARY}": 1, f"INSERT {WEATHER}": 1}
CASES += [
    sensors("an open day", "{measured}", leaves=MEASURED),
    sensors("twice", "{measured}", again=200, leaves=MEASURED),
    sensors("a closed day", "{closed_company}"),
    sensors("a day without a reading", "{signed_company}"),
    sensors("a project without a station", "{signed_own}"),
    sensors("of a foreign project", "{named_foreign}", 404, who="stranger"),
    sensors("an unknown day", UNKNOWN, 404),
    sensors("by a viewer", "{measured}", 403, who="viewer"),
]


def sign(name: str, diary: str, expect: int = 200, **how: Any) -> Case:
    """Sign a day. What is no part of a case goes into the body."""
    case = {key: how.pop(key) for key in OPTIONS if key in how}
    case.setdefault("leaves", {} if expect != 200 else None)
    body = {name: value for name, value in {"signer_role": "supervisor", **how}.items() if value is not ...}
    return Case(name, f"{DIARIES}{diary}/sign", method="POST", expect=expect, body=body, **{"who": "manager", **case})


CASES += [
    # The diary module itself answers a closed day with news of its own, so the rows are only compared.
    day("close an open day", "{open_shared}/close", check=field("status", "closed"), leaves=None),
    day("close a day with crews", f"{CREWS}/close", leaves=None),
    day("close a day with many entries", f"{BUSY}/close", leaves=None),
    day("close it twice", "{open_shared}/close", again=409, leaves=None),
    day(
        "close it four times at once",
        "{open_shared}/close",
        0,
        together=4,
        statuses=(200, 409),
        python_repeats=True,
        leaves=None,
    ),
    day("close a closed day", "{closed_shared}/close", 409),
    day("close a signed day", "{signed_shared}/close", 409),
    day("close an archived day", "{in_archive}/close", 409),
    day("close an unknown day", f"{UNKNOWN}/close", 404),
    day("close a day of a foreign project", "{open_foreign}/close", 404, who="stranger"),
    day("close without the right", "{open_shared}/close", 403, who="viewer"),
    sign("sign a closed day", "{closed_shared}", check=field("revision", 1)),
    sign(
        "sign for the owner",
        "{closed_shared}",
        signer_role="owner",
        signer_name=" Žaneta Öz ",
        signature_data="data:image/png;base64,AA==",
        algorithm="ed25519",
    ),
    sign("sign with an empty name", "{closed_shared}", signer_role="client", signer_name=" "),
    sign("sign an open day", "{open_shared}"),
    sign("sign a day with entries, photos and weather", FULL, signer_role="inspector", check=field("revision", 3)),
    sign("sign a day with many entries", BUSY),
    sign("sign a signed day", "{signed_shared}"),
    sign("sign it twice", "{closed_shared}", again=200),
    sign("sign an archived day", "{in_archive}", 409),
    sign("sign an unknown day", UNKNOWN, 404),
    sign("sign a day of a foreign project", "{closed_foreign}", 404, who="stranger"),
    sign("sign without the right", "{closed_shared}", 403, who="ann"),
    sign("sign as nobody known", "{closed_shared}", 422, signer_role="guest", by="python"),
    sign("sign without a role", "{closed_shared}", 422, signer_role=..., by="python"),
    sign("sign without a method", "{closed_shared}", 422, algorithm=None, by="python"),
    sign("sign with a long name", "{closed_shared}", 422, signer_name="x" * 256, by="python"),
]
