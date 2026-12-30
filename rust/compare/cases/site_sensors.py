"""Site sensors: the concrete mixes, their calibration points and the formwork strips."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

from kit import UNKNOWN, Case, World

# Readings have no model; they go with their device.
TABLES = [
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


EMPTY = [Case("no strips", API + "strips/" + OF_SHARED), Case("no mixes", API + "mixes/" + OF_SHARED)]
CASES = [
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
]
