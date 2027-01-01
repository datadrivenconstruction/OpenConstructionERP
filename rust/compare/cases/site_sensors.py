"""Site sensors: the concrete mixes, their calibration points and the formwork strips."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal as D
from typing import Any
from uuid import NAMESPACE_URL, uuid5

from kit import UNKNOWN, Case, Reader, World

# Readings have no model; they go with their device.
TABLES = [
    "oe_site_sensors_alert",
    "oe_site_sensors_reading_audit",
    "oe_site_sensors_strip",
    "oe_site_sensors_calibration",
    "oe_site_sensors_device",
    "oe_site_sensors_mix",
]
API = "/api/v1/site-sensors/"
OF_SHARED = "?project_id={shared}"
CALIBRATION = API + "mixes/{mix_id}/calibration"
MATURITY = API + "devices/{device_id}/maturity"
READINGS = API + "devices/{device_id}/readings"
AUDIT = READINGS + "/audit"
STRUCK = API + "strips/bim-status/"
CONTEXT = API + "context/"
GERMAN = str(uuid5(NAMESPACE_URL, "site_sensors_case"))
#: The route of one mix takes the roles and the rest of the standard cases from the list.
BASE = dict.fromkeys((CALIBRATION, MATURITY, READINGS, AUDIT), API + "mixes/" + OF_SHARED)
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)


def at(minutes: int, microsecond: int = 0) -> datetime:
    return START + timedelta(minutes=minutes, microseconds=microsecond)


async def mix(world: World, project: str | None, code: str, **values) -> str:
    row = {"name": "", "datum_temp_c": D("0"), "curve_a": D("12.5"), "curve_b": D("-3.0001")}
    return await world.add("oe_site_sensors_mix", project_id=project, code=code, **{**row, **values})


async def seed(world: World) -> None:
    project = world.projects["shared"]
    world.objects["ss_common"] = await mix(world, None, "C25/30")
    main = await mix(
        world,
        project,
        "C30/37",
        name="Decke über Erdgeschoß",
        datum_temp_c=D("-10"),
        method="arrhenius",
        activation_energy_kj_mol=D("33.5"),
        reference_temp_c=D("22.25"),
        strip_strength_mpa=D("20"),
        notes="Würfelprüfung",
        fit_r2=0.9876543210123,
        calibrated_min=100.0,
        calibrated_max=1e4,
    )
    world.objects["ss_mix"] = main
    world.objects["ss_other"] = await mix(world, world.projects["mine"], "A1")
    for index, strength, age, note in ((250.5, "7.5", None, ""), (100.0, "3", 24.0, "erste Probe")):
        await world.add(
            "oe_site_sensors_calibration",
            mix_id=main,
            maturity_index=index,
            strength_mpa=D(strength),
            age_hours=age,
            note=note,
        )
    device = await world.add(
        "oe_site_sensors_device",
        project_id=project,
        code="M-1",
        name="",
        kind="concrete_maturity",
        unit="degC",
        mix_id=main,
    )
    for minute, element, values in (
        (2, "Wand Achse B", {}),
        (
            1,
            "Decke 2. OG",
            {
                "status": "struck",
                "schedule_activity_id": project,
                "planned_at": at(60),
                "released_at": at(90, 5),
                "struck_at": at(120, 123456),
                "strength_at_strike_mpa": D("18.4"),
                "strike_reason": "Würfel 21 MPa",
                "struck_by": world.people["ann"],
                "bim_model_id": project,
                "bim_element_id": project,
            },
        ),
    ):
        await world.add(
            "oe_site_sensors_strip",
            project_id=project,
            device_id=device,
            element=element,
            target_strength_mpa=D("20"),
            created_at=at(minute),
            **values,
        )
    await pours(world, project, device)
    await for_writes(world, project)


async def alert(world: World, project: str, device: str, **values) -> str:
    row = {"kind": "limit", "status": "open", "raised_at": START, "limit_source": "", **values}
    return await world.add("oe_site_sensors_alert", project_id=project, device_id=device, **row)


async def for_writes(world: World, project: str) -> None:
    """What the writes change: alerts, hand-entered readings and the same in a foreign project."""
    device = world.objects["ss_pour"]
    world.objects["ss_open_shared"] = await alert(world, project, device, value=81.5, limit_value=70.0)
    world.objects["ss_done_shared"] = await alert(
        world, project, device, status="acknowledged", acknowledged_at=at(5), note="Zaun geschlossen"
    )
    far = await world.add(
        "oe_site_sensors_device",
        project_id=world.projects["foreign"],
        code="M-9",
        name="",
        kind="concrete_maturity",
        unit="degC",
    )
    world.objects["ss_far_device"] = far
    world.objects["ss_open_foreign"] = await alert(world, world.projects["foreign"], far)
    world.objects["ss_mix_foreign"] = await mix(world, world.projects["foreign"], "F1")
    hand = world.objects["ss_hand"] = await world.add(
        "oe_site_sensors_device",
        project_id=project,
        code="M-8",
        name="",
        kind="concrete_maturity",
        unit="degC",
        last_seen_at=at(30),
        last_value=22.5,
    )
    ann, ben = world.people["ann"], world.people["ben"]
    await readings(world, hand, [(at(10), 20.5)], source="manual", entered_by=ann, note="eins")
    await readings(world, hand, [(at(20), 21.5)], source="manual", entered_by=ben)
    await readings(world, hand, [(at(30, 250000), 22.5)], source="import", entered_by=ann)
    await readings(world, hand, [(at(0), 19.0)])
    await readings(world, far, [(at(10), 20.5)], source="manual", entered_by=ann)
    await german(world)


async def readings(world: World, device: str, rows: list[tuple[datetime, float]], **values) -> None:
    for moment, value in rows:
        await world.db.execute(
            "INSERT INTO oe_site_sensors_reading (device_id, recorded_at, value, source, entered_by, note) "
            "VALUES ($1, $2, $3, $4, $5, $6)",
            device,
            moment,
            value,
            values.get("source", "device"),
            values.get("entered_by"),
            values.get("note", ""),
        )


async def hourly(world: World, device: str, hours: list[tuple[datetime, float]]) -> None:
    for hour, average in hours:
        await world.db.execute(
            "INSERT INTO oe_site_sensors_reading_hourly (device_id, hour, n, v_min, v_max, v_avg) "
            "VALUES ($1, $2, $3, $4, $5, $6)",
            device,
            hour,
            4,
            average - 1.5,
            average + 1.5,
            average,
        )


async def pours(world: World, project: str, first: str) -> None:
    """A pour on each path of the maturity: both methods, a gap, a curve with no calibration."""
    cast = START.replace(minute=0, second=0)
    warm = [(cast + timedelta(hours=h), 18.0 + 0.7 * h) for h in range(1, 9)]
    await hourly(world, first, [(cast - timedelta(hours=3), 9.0), (cast, 15.25), *warm[:4]])
    await readings(world, first, warm[4:])
    await readings(
        world,
        first,
        [(cast + timedelta(hours=9, microseconds=250000), 24.125)],
        source="manual",
        entered_by=world.people["ann"],
        note="Kontrollmessung",
    )
    world.objects["ss_pour"] = first
    for name, code, values, temps in (
        ("ss_nurse", "M-2", {"mix_id": world.objects["ss_other"], "cast_at": cast}, warm),
        ("ss_plain", "M-3", {}, [(cast, -4.0), (cast + timedelta(minutes=30), -2.0), (cast + timedelta(hours=2), 3.5)]),
        ("ss_silent", "M-4", {}, []),
        ("ss_long", "M-5", {"mix_id": world.objects["ss_common"]}, []),
    ):
        world.objects[name] = await world.add(
            "oe_site_sensors_device",
            project_id=project,
            code=code,
            name="",
            kind="concrete_maturity",
            unit="degC",
            **values,
        )
        await readings(world, world.objects[name], temps)
    many = [(cast + timedelta(minutes=10 * i), 20.0 + (i % 7) * 0.3) for i in range(230)]
    await readings(world, world.objects["ss_long"], many)


async def german(world: World) -> None:
    """A project of these cases in a country with limits, and a device on each way to a limit."""
    await world.db.execute(
        "INSERT INTO oe_projects_project SELECT (json_populate_record(p, json_build_object('id', $1::text, "
        "'name', 'site_sensors_case', 'country_code', 'DE', 'metadata', json_build_object('unit_system', 'imperial')"
        "))).* FROM oe_projects_project p WHERE p.id = $2",
        GERMAN,
        world.projects["mine"],
    )
    ways: list[dict[str, Any]] = [
        {"kind": "noise"},
        {"kind": "noise", "noise_zone": "a"},
        {"kind": "noise", "noise_zone": "x"},
        {"kind": "noise", "limit_value": D("62.5"), "limit_note": "Auflage", "last_value": 58.4, "last_seen_at": at(3)},
        {"kind": "noise", "limit_value": D("62"), "record_only": True},
        {"kind": "noise", "country_code": "US"},
        {"kind": "noise", "country_code": "FR"},
        {"kind": "vibration"},
        {"kind": "vibration", "building_class": "3", "frequency_band": "10_50"},
        {"kind": "vibration", "building_class": "7", "frequency_band": "gt100"},
        {"kind": "vibration", "country_code": "GB", "lower_limit": D("0.5"), "rolling_mean_hours": 0.5},
        {"kind": "dust_pm10", "lat": 49.0123, "lng": -8.5, "bim_model_id": GERMAN, "bim_element_id": GERMAN},
        {"kind": "custom", "limit_value": D("3")},
        {"kind": "water_level", "active": False},
    ]
    for number, values in enumerate(ways):
        await world.add(
            "oe_site_sensors_device", project_id=GERMAN, code=f"D-{number:02}", name="", unit="", **values,
        )  # fmt: skip
    # Ready to strike: with a strength, without a mix, and no longer once it is struck.
    for minute, (device, status, struck) in enumerate(
        (("ss_nurse", "released", None), ("ss_plain", "released", None), ("ss_nurse", "released", at(9)),
         ("ss_nurse", "planned", None))
    ):  # fmt: skip
        await world.add(
            "oe_site_sensors_strip", project_id=GERMAN, device_id=world.objects[device], element=f"Wand {minute}",
            target_strength_mpa=D("20.5"), status=status, struck_at=struck, created_at=at(minute),
        )  # fmt: skip


def of_device(path: str) -> list[Case]:
    label = path.rsplit("/", 1)[-1]

    def case(name: str, device: str, expect: int = 200, **how) -> Case:
        return Case(f"{label}, {name}", path.replace("{device_id}", device), expect=expect, **how)

    return [
        *[case(name, "{" + name + "}") for name in ("ss_pour", "ss_nurse", "ss_plain", "ss_silent", "ss_long")],
        case("someone else", "{ss_pour}", 404, who="stranger"),
        case("unknown", UNKNOWN, 404, by="python"),
        case("no id", "nothing", 0, by="python"),
    ]


def of_list(path: str) -> list[Case]:
    def case(label: str, query: str, expect: int = 200, **more) -> Case:
        return Case(f"{path}, {label}", API + path + query, expect=expect, **more)

    return [
        case("normal", OF_SHARED),
        case("another project", "?project_id={mine}"),
        case("page", OF_SHARED + "&limit=1&offset=1"),
        case("past the end", OF_SHARED + "&offset=99"),
        case("unknown project", "?project_id=" + UNKNOWN, 404),
        case("no id", "?project_id=nothing", 422, by="python"),
        case("limit zero", OF_SHARED + "&limit=0", 422, by="python"),
        case("limit high", OF_SHARED + "&limit=101", 422, by="python"),
        case("offset low", OF_SHARED + "&offset=-1", 422, by="python"),
    ]


def of_calibration() -> list[Case]:
    def case(label: str, mix_id: str, expect: int = 200, **more) -> Case:
        return Case(f"calibration, {label}", CALIBRATION.replace("{mix_id}", mix_id), expect=expect, **more)

    return [
        case("with points", "{ss_mix}"),
        case("shared mix", "{ss_common}"),
        case("another project", "{ss_other}"),
        case("unknown", UNKNOWN, 404, by="python"),
        case("no id", "nothing", 0, by="python"),
    ]


def write(method: str, name: str, path: str, body=None, expect: int = 200, leaves=None, **how) -> Case:
    """One write. A refusal leaves nothing behind, whoever gives it."""
    if leaves is None and expect >= 400:
        leaves = {}
    return Case(name, path, method=method, body=body, expect=expect, leaves=leaves, **how)


MIXES, MIX, ALERTS = API + "mixes/", API + "mixes/{mix_id}", API + "alerts/"
MANUAL = API + "devices/{ss_hand}/readings/manual"
DOWNSAMPLE = API + "maintenance/downsample"
MOMENT = "?recorded_at=2026-05-06T07:18:09Z"
#: The webhook of the test world hears of it.
HEARD = {"INSERT oe_integrations_delivery": 1, "UPDATE oe_integrations_delivery": 1}


def mix_writes() -> list[Case]:
    who, made = {"who": "manager"}, {"INSERT oe_site_sensors_mix": 1}
    changed = {"UPDATE oe_site_sensors_mix": 1}
    least = {"code": "M1", "curve_a": "1", "curve_b": 2}
    every = {
        "project_id": "{shared}",
        "code": " C35/45 ",
        "name": " W\u00e4nde ",
        "datum_temp_c": -10,
        "method": "equivalent_age",
        "activation_energy_kj_mol": "33.555",
        "reference_temp_c": 22.5,
        "curve_a": "-12.12345",
        "curve_b": "0.0001",
        "strip_strength_mpa": 18,
        "notes": " n ",
    }
    one = MIXES + "{ss_mix}"
    foreign = MIXES + "{ss_mix_foreign}"
    values = {"name": "x", "datum_temp_c": "-5", "notes": None}
    return [
        write("POST", "create mix: the least", MIXES, least, 201, made, **who),
        write("POST", "create mix: every field", MIXES, every, 201, made, **who),
        write("POST", "create mix: no curve", MIXES, {"code": "M2"}, 422, by="python", **who),
        write("POST", "create mix: slope zero", MIXES, {**least, "curve_b": "0"}, 422, by="python", **who),
        write("POST", "create mix: an editor", MIXES, least, 403, by="python"),
        write("POST", "create mix: a person outside", MIXES, every, 404, who="stranger"),
        write("POST", "create mix: foreign project", MIXES, {**every, "project_id": "{foreign}"}, 404, **who),
        write("PATCH", "update mix: values", one, values, 200, changed, **who),
        write("PATCH", "update mix: the same values", one, {"datum_temp_c": "-10", "name": None}, 200, {}, **who),
        write("PATCH", "update mix: no more strength", one, {"strip_strength_mpa": None}, 200, changed, **who),
        write("PATCH", "update mix: datum too cold", one, {"datum_temp_c": "-31"}, 422, by="python", **who),
        write("PATCH", "update mix: shared", MIXES + "{ss_common}", {"name": "x"}, 403, by="python", **who),
        write("PATCH", "update mix: unknown", MIXES + UNKNOWN, {"name": "x"}, 404, by="python", **who),
        write("PATCH", "update mix: a person outside", one, {"name": "x"}, 404, who="stranger"),
        write("PATCH", "update mix: foreign", foreign, {"name": "x"}, 404, **who),
        write("PATCH", "update mix: an editor", one, {"name": "x"}, 403, by="python"),
    ]


def calibration_writes() -> list[Case]:
    who = {"who": "manager"}
    cubes = [
        {"maturity_index": 1000, "strength_mpa": "21.5", "age_hours": 48, "note": "B"},
        {"maturity_index": 250.5, "strength_mpa": 9},
        {"maturity_index": 4000, "strength_mpa": "33.25", "age_hours": None},
    ]
    one = MIXES + "{ss_mix}/calibration"
    table = "oe_site_sensors_calibration"
    fitted = {f"DELETE {table}": 2, f"INSERT {table}": 3, "UPDATE oe_site_sensors_mix": 1}
    body = {"points": cubes}
    falling = {"points": [cubes[0], {**cubes[1], "strength_mpa": 40}]}
    far = MIXES + "{ss_mix_foreign}/calibration"
    return [
        write("PUT", "calibration: fitted", one, body, 200, fitted, **who),
        write("PUT", "calibration: cleared", one, {"points": []}, **who),
        write("PUT", "calibration: one cube", one, {"points": cubes[:1]}, **who),
        write("PUT", "calibration: falling", one, falling, **who),
        write("PUT", "calibration: shared mix", MIXES + "{ss_common}/calibration", body, **who),
        write("PUT", "calibration: no strength", one, {"points": [{"maturity_index": 5}]}, 422, by="python", **who),
        write("PUT", "calibration: unknown", MIXES + UNKNOWN + "/calibration", body, 404, by="python", **who),
        write("PUT", "calibration: a person outside", one, body, 404, who="stranger"),
        write("PUT", "calibration: foreign", far, body, 404, **who),
        write("PUT", "calibration: an editor", one, body, 403, by="python"),
    ]


def alert_writes() -> list[Case]:
    one, done = ALERTS + "{ss_open_shared}", ALERTS + "{ss_done_shared}"
    far = ALERTS + "{ss_open_foreign}"
    changed = {"UPDATE oe_site_sensors_alert": 1}
    noted = changed | HEARD
    found = {"diary_id": "{shared}", "punch_item_id": "{shared}"}
    cases = [
        write("POST", "acknowledge", one + "/acknowledge", {"note": "gesehen"}, 200, noted),
        write("POST", "acknowledge: twice", one + "/acknowledge", {}, 200, noted, again=200),
        write("POST", "acknowledge: already done", done + "/acknowledge", {"note": "x"}, 200, {}),
        write("POST", "acknowledge: a viewer", one + "/acknowledge", {}, 403, by="python", who="viewer"),
        write("POST", "links", one + "/links", found, 200, changed),
        write("POST", "links: none", one + "/links", {}, 200, {}),
        write("POST", "links: no id", one + "/links", {"diary_id": "x"}, 422, by="python"),
    ]
    for tail in ("/acknowledge", "/links"):
        cases += [
            write("POST", f"alert{tail}: unknown", ALERTS + UNKNOWN + tail, {}, 404, by="python"),
            write("POST", f"alert{tail}: a person outside", one + tail, {}, 404, who="stranger"),
            write("POST", f"alert{tail}: foreign", far + tail, {}, 404),
        ]
    return cases


def reading_writes() -> list[Case]:
    gone = {
        "DELETE oe_site_sensors_reading": 1,
        "INSERT oe_site_sensors_reading_audit": 1,
        "UPDATE oe_site_sensors_device": 1,
    } | HEARD
    last = "?recorded_at=2026-05-06T07:38:09.250000%2B00:00"
    bens, sensor = "?recorded_at=2026-05-06T07:28:09Z", "?recorded_at=2026-05-06T07:08:09Z"
    missing = "?recorded_at=2026-05-06T06:00:00Z"
    far = API + "devices/{ss_far_device}/readings/manual"
    one = MANUAL + MOMENT
    return [
        write("DELETE", "delete reading", one, expect=204),
        write("DELETE", "delete reading: the last one", MANUAL + last, expect=204, leaves=gone),
        write("DELETE", "delete reading: again", one, expect=204, again=404),
        write("DELETE", "delete reading: of another person", MANUAL + bens, expect=403, by="python"),
        write("DELETE", "delete reading: of another, a manager", MANUAL + bens, expect=204, who="manager"),
        write("DELETE", "delete reading: from the sensor", MANUAL + sensor, expect=422, by="python"),
        write("DELETE", "delete reading: none there", MANUAL + missing, expect=404, by="python"),
        write("DELETE", "delete reading: no moment", MANUAL, expect=422, by="python"),
        write("DELETE", "delete reading: a person outside", one, expect=404, who="stranger"),
        write("DELETE", "delete reading: foreign", far + MOMENT, expect=404),
    ]


def downsample_writes() -> list[Case]:
    who = {"who": "manager"}
    return [
        write("POST", "downsample: the default", DOWNSAMPLE, **who),
        write("POST", "downsample: nothing old enough", DOWNSAMPLE + "?older_than_days=3650", leaves={}, **who),
        write("POST", "downsample: zero days", DOWNSAMPLE + "?older_than_days=0", expect=422, by="python", **who),
        write("POST", "downsample: an editor", DOWNSAMPLE, expect=403, by="python"),
    ]


BODY = {
    "POST " + MIXES: {"code": "B1", "curve_a": "1", "curve_b": "2"},
    "PATCH " + MIX: {"name": "B"},
    "PUT " + MIX + "/calibration": {"points": []},
    "POST " + ALERTS + "{alert_id}/acknowledge": {},
    "POST " + ALERTS + "{alert_id}/links": {},
}
BASE["PUT " + CALIBRATION] = MIXES + "{ss_mix}/calibration"
# A reading goes by who entered it, which is ann, or by a manager.
READERS = {
    "DELETE " + API + "devices/{device_id}/readings/manual": Reader(("ann", "manager", "lead", "clerk", "superuser"))
}
QUERY = {"DELETE " + API + "devices/{device_id}/readings/manual": MOMENT}

EMPTY = [Case("no strips", API + "strips/" + OF_SHARED), Case("no mixes", API + "mixes/" + OF_SHARED)]
CASES = [
    *of_list("devices/"),
    Case("devices, every limit", f"{API}devices/?project_id={GERMAN}", check=lambda body: body["total"] == 14),
    Case("devices of a kind", f"{API}devices/?project_id={GERMAN}&kind=vibration", check=lambda b: b["total"] == 4),
    Case("devices of an empty kind", f"{API}devices/?project_id={GERMAN}&kind=&limit=1&offset=3"),
    Case("devices, foreign project", API + "devices/?project_id={foreign}", expect=404),
    Case("context", CONTEXT + OF_SHARED),
    Case("context, limits and strips", f"{CONTEXT}?project_id={GERMAN}", check=lambda b: len(b["strike_ready"]) == 2),
    Case("context, foreign project", CONTEXT + "?project_id={foreign}", expect=404),
    Case("context, a role that is none", CONTEXT + OF_SHARED, who="nobody", expect=403),
    *of_list("mixes/"),
    *of_list("strips/"),
    Case("mixes/, no project", API + "mixes/", by="python"),
    *of_calibration(),
    Case("bim status", STRUCK + OF_SHARED, check=lambda body: len(body) > 0),
    Case("bim status, another project", STRUCK + "?project_id={mine}"),
    Case("bim status, foreign project", STRUCK + "?project_id={foreign}", expect=404),
    Case("bim status, stranger", STRUCK + OF_SHARED, who="stranger", expect=404),
    *of_device(MATURITY),
    *of_device(READINGS),
    *of_device(AUDIT),
    Case(
        "readings, a window",
        READINGS.replace("{device_id}", "{ss_pour}") + "?since=2026-05-06T09:00:00Z",
        by="python",
    ),
    *mix_writes(),
    *calibration_writes(),
    *alert_writes(),
    *reading_writes(),
    *downsample_writes(),
]
