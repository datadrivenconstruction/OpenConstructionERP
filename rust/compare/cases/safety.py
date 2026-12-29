"""Safety: incidents, observations and what a sensor exceedance becomes."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from kit import Case, World

INCIDENT, OBSERVATION = TABLES = ["oe_safety_incident", "oe_safety_observation"]
ROOT = "/api/v1/safety/"
INCIDENTS, OBSERVATIONS, SETTING = ROOT + "incidents/", ROOT + "observations/", ROOT + "sensor-exceedance-setting/"
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
ID = "7c2e0000-0000-4000-8003-00000000000{}"
FULL, NULLS, FOREIGN, TINY = (ID.format(i) for i in range(4))
UNKNOWN = ID.format(9)

_INCIDENTS = """
    INSERT INTO oe_safety_incident (id, created_at, updated_at, project_id, incident_number, title, incident_date,
                                    incident_type, severity, description, days_lost, reported_to_regulator, status)
    SELECT gen_random_uuid()::text, $1::timestamptz - i * interval '1 minute', $1, $2, 'B-' || i, 'compare ' || i,
           '2026-05-01', CASE WHEN i % 5 = 0 THEN 'near_miss' ELSE 'injury' END, 'minor', repeat('x', 200), i % 4,
           i % 2 = 0, CASE WHEN i % 3 = 0 THEN 'closed' ELSE 'reported' END
      FROM generate_series(1, $3::int) AS i"""
_OBSERVATIONS = """
    INSERT INTO oe_safety_observation (id, created_at, updated_at, project_id, observation_number, observation_type,
                                       description, severity, likelihood, risk_score, status)
    SELECT gen_random_uuid()::text, $1::timestamptz - i * interval '1 minute', $1, $2, 'B-' || i,
           CASE WHEN i % 5 = 0 THEN 'unsafe_act' ELSE 'unsafe_condition' END, repeat('x', 200), 1 + i % 5, 1, i % 26,
           CASE WHEN i % 3 = 0 THEN 'closed' ELSE 'open' END
      FROM generate_series(1, $3::int) AS i"""

PLAIN_INCIDENT = {
    "title": "incident",
    "incident_date": "2026-05-01",
    "incident_type": "injury",
    "severity": "minor",
    "description": "?",
    "days_lost": 0,
    "reported_to_regulator": False,
    "status": "reported",
}
PLAIN_OBSERVATION = {
    "observation_type": "unsafe_act",
    "description": "?",
    "severity": 1,
    "likelihood": 1,
    "risk_score": 1,
    "status": "open",
}


async def add_tiny(world: World) -> None:
    """Rows that only Python can answer. They come late, so that they are in nobody else's way."""
    about = {"id": TINY, "project_id": world.projects["own"]}
    await world.add(INCIDENT, **PLAIN_INCIDENT, **about, incident_number="T-1", geo_lon=-0.00001)
    await world.add(OBSERVATION, **PLAIN_OBSERVATION, **about, observation_number="T-1", metadata='{"n": 1e-7}')


def choose(settings: str):  # noqa: ANN201
    async def change(world: World) -> None:
        await world.db.execute(
            "UPDATE oe_projects_project SET metadata = $2::json WHERE id = $1", world.projects["company"], settings
        )

    return change


async def seed(world: World) -> None:
    async def add(table: str, at: int, project: str = "shared", **values: Any) -> None:
        plain = PLAIN_INCIDENT if table == INCIDENT else PLAIN_OBSERVATION
        number = "incident_number" if table == INCIDENT else "observation_number"
        row = {
            **plain,
            "project_id": world.projects[project],
            number: f"N-{at:03}",
            "created_at": START + timedelta(minutes=at, microseconds=at % 3 * 1200),
            **values,
        }
        await world.add(table, **row)

    many = min(world.scale, 5000)
    await world.db.execute(_INCIDENTS, START, world.projects["shared"], many)
    await world.db.execute(_OBSERVATIONS, START, world.projects["shared"], many)
    await add(
        INCIDENT,
        1,
        id=FULL,
        title="Sturz \u2013 Gerüst",
        location="Achse 3",
        incident_type="property_damage",
        severity="critical",
        description='Смета «Б» "quoted"\n',
        injured_person_details=json.dumps({"role": "Maurer", "age": 41, "share": 0.5}),
        treatment_type="first_aid",
        days_lost=4,
        root_cause="a",
        corrective_actions=json.dumps([{"action": "Netz", "done": False}, {}]),
        reported_to_regulator=True,
        status="investigating",
        geo_lat=52.520006599999995,
        geo_lon=-13.4,
        created_by=world.people["ben"],
        metadata=json.dumps({"b": 1, "a": {"z": None}}),
        osha_recordable=True,
        osha_case_number="C-1",
        days_away=2,
        days_restricted=0,
        root_cause_method="5_whys",
        root_cause_tags=json.dumps(["Höhe", "a"]),
    )
    await add(
        INCIDENT,
        2,
        id=NULLS,
        title="",
        injured_person_details="null",
        corrective_actions="null",
        root_cause_tags=None,
        geo_lat=0.0,
        incident_date="unknown",
    )
    await add(INCIDENT, 3, "foreign", id=FOREIGN)
    await add(
        OBSERVATION,
        1,
        id=FULL,
        observation_type="positive",
        description="Schöne Ordnung\n",
        location="Achse 3",
        severity=4,
        likelihood=4,
        risk_score=16,
        immediate_action="a",
        corrective_action="",
        status="in_progress",
        created_by=world.people["ben"],
        metadata=json.dumps({"b": 1.5, "a": []}),
    )
    for at, score in enumerate((15, 11, 10, 6, 5, 0, -3), 2):
        await add(OBSERVATION, at, risk_score=score)
    await add(OBSERVATION, 9, "foreign", id=FOREIGN)


def only(*descriptions: str):  # noqa: ANN201
    def check(body: Any) -> bool:
        rows = body if isinstance(body, list) else body["items"]
        return [row["description"] for row in rows] == list(descriptions)

    return check


def tiers(body: list[dict[str, Any]]) -> bool:
    wanted = ["low", "low", "low", "medium", "medium", "high", "high", "critical"]
    return [row["risk_tier"] for row in body[:8]] == wanted


SHARED = "?project_id={shared}"
FALL, ORDER = 'Смета «Б» "quoted"\n', "Schöne Ordnung\n"
NONE = {"items": [], "total": 0, "offset": 0, "limit": 50}
EMPTY = [
    Case("no incidents", INCIDENTS + SHARED, check=lambda body: body == NONE),
    Case("no observations", OBSERVATIONS + SHARED, check=lambda body: body == []),
]


def list_cases(path: str, kind: str, status: str, first: str) -> list[Case]:
    what, path = path.split("/")[-2], path + SHARED
    size = lambda body: len(body if isinstance(body, list) else body["items"])  # noqa: E731
    return [
        Case(f"{what}, a page", path + "&limit=3&offset=2", check=lambda body: size(body) == 3),
        Case(f"{what}, the largest page", path + "&limit=100", check=lambda body: size(body) == 100),
        Case(f"{what}, a page after the end", path + "&offset=1000000", check=only()),
        Case(f"{what} by type", f"{path}&type={kind}", check=only(first)),
        Case(f"{what} by status", f"{path}&status={status}", check=only(first)),
        Case(f"{what} by both", f"{path}&status=closed&type=near_miss&limit=5"),
        Case(f"{what} by an unknown status", path + "&status=nothing", check=only()),
        Case(f"{what} by an empty type", path + "&type=", check=only()),
        Case(f"{what}, German", path + "&limit=5", headers={"Accept-Language": "de"}),
        *(
            Case(f"{what} with {query}", f"{path}&{query}", expect=422, by="python")
            for query in ("limit=0", "limit=101", "offset=-1", "limit=x")
        ),
    ]


def record_cases(path: str) -> list[Case]:
    what = path.split("/")[-2]
    return [
        Case(f"{what}, one", path + FULL),
        Case(f"{what}, one of a foreign project", path + FOREIGN, who="stranger", expect=404),
        Case(f"{what}, one of the default company", path + FOREIGN, who="clerk"),
        Case(f"{what}, one of a foreign project, administrator", path + FOREIGN, who="admin"),
        Case(f"{what}, unknown", path + UNKNOWN, expect=404),
        Case(f"{what}, an id that is none", path + "nothing", expect=400, by="python"),
        Case(f"{what}, an id in capitals", path + FULL.upper(), by="python"),
    ]


def mode(wanted: str):  # noqa: ANN201
    return lambda body: body == {"mode": wanted}


COMPANY = SETTING + "?project_id={company}"
CASES = [
    Case("incidents, newest first", INCIDENTS + SHARED, check=lambda body: body["items"][1]["days_lost"] == 4),
    *list_cases(INCIDENTS, "property_damage", "investigating", FALL),
    *record_cases(INCIDENTS),
    Case("an incident of nulls", INCIDENTS + NULLS, check=lambda body: body["root_cause_tags"] == []),
    Case("observations, newest first", OBSERVATIONS + SHARED, check=tiers),
    *list_cases(OBSERVATIONS, "positive", "in_progress", ORDER),
    *record_cases(OBSERVATIONS),
    Case("no choice for sensors", SETTING + SHARED, check=mode("observation")),
    *(
        Case(f"sensors with {settings}", COMPANY, who="lead", check=mode(wanted), before=choose(settings))
        for settings, wanted in (
            ('{"hse_sensor_exceedance": "off"}', "off"),
            ('{"a": 0.00001, "hse_sensor_exceedance": "incident"}', "incident"),
            ('{"hse_sensor_exceedance": "observation"}', "observation"),
            ('{"hse_sensor_exceedance": "OFF"}', "observation"),
            ('{"hse_sensor_exceedance": 1}', "observation"),
            ("{}", "observation"),
        )
    ),
    Case("sensors without a project", SETTING, expect=422, by="python"),
    Case("a tiny coordinate", INCIDENTS + "?project_id={own}", who="lead", by="python", before=add_tiny),
    Case("an incident with a tiny coordinate", INCIDENTS + TINY, who="lead", by="python"),
    Case("a tiny number in the metadata", OBSERVATIONS + TINY, who="lead", by="python"),
]
