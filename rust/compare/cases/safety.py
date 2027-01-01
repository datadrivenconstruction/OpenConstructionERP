"""Safety: incidents, observations and what a sensor exceedance becomes."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from kit import Case, World

INCIDENT, OBSERVATION = TABLES = ["oe_safety_incident", "oe_safety_observation"]
ROOT = "/api/v1/safety/"
INCIDENTS, OBSERVATIONS, SETTING = ROOT + "incidents/", ROOT + "observations/", ROOT + "sensor-exceedance-setting/"
STATS, TRENDS, INDICATORS = ROOT + "stats/", ROOT + "trends/", ROOT + "indicators/"
EXTENDED = TRENDS + "extended/"
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
ID = "7c2e0000-0000-4000-8003-00000000000{}"
FULL, NULLS, FOREIGN, TINY = (ID.format(i) for i in range(4))
UNKNOWN = ID.format(9)
LOW = ID.format(4)
BASE = {
    "DELETE /api/v1/safety/incidents/{incident_id}": INCIDENTS + FULL,
    "DELETE /api/v1/safety/observations/{observation_id}": OBSERVATIONS + FULL,
    "PATCH /api/v1/safety/observations/{observation_id}": OBSERVATIONS + FULL,
}
BODY = {"PATCH /api/v1/safety/observations/{observation_id}": {"status": "closed"}}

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


# Day, kind, treatment, days lost, metadata and corrective actions of the incidents behind the figures.
FIGURES: list[tuple[str, str, str | None, int, Any, Any]] = [
    ("2024-12-30", "injury", "medical", 0, {"man_hours_total": 1000}, []),
    ("2025-05-31", "injury", "hospital", 3, {"man_hours_total": 12345.6}, [{"status": "open"}, {"status": "closed"}]),
    ("2026-01-01", "injury", "fatality", 0, {"man_hours_total": "8000"}, [{"status": "completed"}, {"status": ""}]),
    ("2026-01-15", "near_miss", "medical", 5, {"man_hours_total": " 40.25 "}, [{"status": "verified"}, "open", 5]),
    ("2026-02-28", "injury", "first_aid", 0, {"man_hours_total": True}, [{"status": "in_progress"}]),
    ("2026-03-02", "illness", None, 1, {"man_hours_total": 5000.1}, [{"status": "other"}, {"status": 7}]),
    ("2026-03-08", "injury", None, 0, {"man_hours_total": -5}, None),
    ("2026-04-05T10:00:00+02:00", "injury", "medical", 2, {"man_hours_total": 640}, {"status": "open"}),
    ("01.05.2026", "environmental", "hospital", 9, {"man_hours_total": "many"}, []),
    ("2026/05/04", "injury", "medical", 0, {"man_hours_total": 0.1}, []),
    ("2026.05.11", "injury", "medical", 1, {"man_hours_total": 0.2}, []),
    ("9999-99-99", "injury", "hospital", 1, {"man_hours_total": 77}, []),
    ("someday", "property_damage", None, 0, {"man_hours_total": [1]}, []),
    ("", "injury", None, 0, {}, []),
]


async def add_endless_hours(world: World) -> None:
    about = {"project_id": world.projects["own"], "incident_number": "T-2"}
    await world.add(INCIDENT, **PLAIN_INCIDENT, **about, metadata='{"man_hours_total": "nan"}')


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
    # One below the critical score, for the writes. Older than every other row.
    low = {"severity": 3, "likelihood": 5, "risk_score": 15, "metadata": json.dumps({"b": 1, "a": 2})}
    await add(OBSERVATION, -900000, "own", id=LOW, **low)

    for at, (day, kind, treatment, days_lost, metadata, actions) in enumerate(FIGURES, 20):
        await add(
            INCIDENT,
            at,
            "mine",
            incident_date=day,
            incident_type=kind,
            treatment_type=treatment,
            days_lost=days_lost,
            metadata=json.dumps(metadata),
            corrective_actions=json.dumps(actions),
            osha_recordable=at % 7 == 5,
            status="closed" if at % 3 else "reported",
        )
    for at, (kind, status, score) in enumerate(
        [("near_miss", "open", 25), ("unsafe_act", "in_progress", 3), ("positive", "closed", 12), ("near_miss", "x", 7)]
    ):
        created = START - timedelta(days=at * 40)
        row = {"observation_type": kind, "status": status, "risk_score": score, "created_at": created}
        await add(OBSERVATION, 20 + at, "mine", **row)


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
    Case("no figures", STATS + SHARED, check=lambda body: body["days_without_incident_status"] == "none"),
    Case("no trend", TRENDS + SHARED, check=lambda body: body == {"period_type": "monthly", "entries": []}),
    Case("no rates", EXTENDED + SHARED, check=lambda body: body["trend_direction"] == "unknown"),
    Case("no indicators", INDICATORS + SHARED, check=lambda body: body["leading"]["observations_total"] == 0),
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


def figure_cases() -> list[Case]:
    mine, shared = "?project_id={mine}", SHARED
    return [
        Case("figures", STATS + mine, check=lambda b: b["unparseable_incident_dates"] == 2 and b["ltifr"] is not None),
        Case("trends by month", TRENDS + mine, check=lambda body: body["entries"][-1]["period"] == "unknown"),
        Case(
            "trends by week", TRENDS + mine + "&period=weekly", check=lambda b: b["entries"][0]["period"] == "2025-W01"
        ),
        Case("rates by month", EXTENDED + mine, check=lambda body: body["rolling_12_month_ltifr"] is not None),
        Case("rates by week", EXTENDED + mine + "&period=weekly", check=lambda b: b["trend_direction"] != "unknown"),
        Case("indicators", INDICATORS + mine, check=lambda body: body["lagging"]["severity_rate"] is not None),
        *(
            Case(f"indicators with {query}", f"{INDICATORS}{mine}&{query}")
            for query in (
                "period_start=2026-01-01",
                "period_end=2026-01-01",
                "period_start=2026-01-01&period_end=2026-03-08",
                "period_start=2030-01-01",
            )
        ),
        *(Case(f"{path.split('/')[-2]} of many", path + shared) for path in (STATS, TRENDS, EXTENDED, INDICATORS)),
        *(
            Case(f"{path.split('/')[-2]} with {query}", f"{path}{mine}&{query}", expect=422, by="python")
            for path, query in (
                (TRENDS, "period=daily"),
                (EXTENDED, "period="),
                (INDICATORS, "period_start=x"),
                (INDICATORS, "period_end=2026-02-30"),
            )
        ),
    ]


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
    *figure_cases(),
    Case("endless hours", STATS + "?project_id={own}", who="lead", by="python", before=add_endless_hours),
]


GERMAN = {"Accept-Language": "de"}


def change(name: str, body: Any, expect: int = 200, path: str = OBSERVATIONS + LOW, **how: Any) -> Case:
    how.setdefault("leaves", {f"UPDATE {OBSERVATION}": 1} if expect == 200 else {})
    how.setdefault("who", "lead")
    return Case(f"change observation: {name}", path, method="PATCH", expect=expect, body=body, **how)


def removals(path: str, table: str) -> list[Case]:
    what, one, gone = path.split("/")[-2], path + FULL, {f"DELETE {table}": 1}

    def remove(name: str, where: str = one, expect: int = 204, **how: Any) -> Case:
        how.setdefault("leaves", gone if expect == 204 else {})
        how.setdefault("who", "manager")
        return Case(f"delete {what}: {name}", where, method="DELETE", expect=expect, **how)

    return [
        remove("one"),
        remove("by an editor", expect=403, who="ann"),
        remove("of others", expect=404, who="stranger"),
        remove("of a foreign project, German", path + FOREIGN, 404, who="stranger", headers=GERMAN),
        remove("unknown", path + UNKNOWN, 404),
        remove("unknown, German", path + UNKNOWN, 404, headers=GERMAN),
        remove("twice", again=404, leaves=gone),
        remove("four at once", expect=0, together=4, statuses=(204, 404), leaves=gone),
    ]


CASES += [
    *removals(INCIDENTS, INCIDENT),
    *removals(OBSERVATIONS, OBSERVATION),
    change("another status", {"status": "closed"}, check=lambda body: body["risk_score"] == 15),
    change(
        "every field that is no score",
        {
            "observation_type": "near_miss",
            "description": "  Gerüst offen ",
            "location": "Achse 4",
            "immediate_action": "gesperrt",
            "corrective_action": None,
            "status": "in_progress",
            "metadata": {"c": None, "b": 9},
        },
        check=lambda body: list(body["metadata"].items()) == [("a", 2), ("b", 9), ("c", None)],
    ),
    change("nothing", {}, leaves={}),
    change("a null location", {"location": None}),
    change("over the critical score", {"likelihood": 5, "severity": 4}, leaves=None),
    change(
        "still below it", {"severity": 2}, check=lambda body: (body["risk_score"], body["risk_tier"]) == (10, "medium")
    ),
    change("a critical one stays critical", {"severity": 5}, path=OBSERVATIONS + FULL, who="ann"),
    *(
        change(f"refused: {name}", body, 422, by="python")
        for name, body in {
            "a score of six": {"severity": 6},
            "a score of nothing": {"likelihood": 0},
            "an empty description": {"description": " "},
            "a status that is none": {"status": "done"},
            "a kind that is none": {"observation_type": "other"},
            "a long location": {"location": "x" * 501},
        }.items()
    ),
    change("a status that is null", {"status": None}, 0, by="python"),
    change("unknown", {}, 404, OBSERVATIONS + UNKNOWN),
    change("unknown, German", {}, 404, OBSERVATIONS + UNKNOWN, headers=GERMAN),
    change("of others", {}, 404, who="stranger"),
    change("of another project", {}, 404, who="ann"),
    change("by a viewer", {}, 403, who="viewer"),
    change("sent twice", {"status": "closed"}, again=200, leaves={f"UPDATE {OBSERVATION}": 2}),
    change("four at once", {"status": "closed"}, together=4),
]


def choose_mode(name: str, body: Any, expect: int = 200, path: str = SETTING + SHARED, **how: Any) -> Case:
    how.setdefault("who", "lead" if path == COMPANY else "manager")
    how.setdefault("leaves", {"UPDATE oe_projects_project": 1} if expect == 200 else {})
    return Case(name, path, method="PUT", body=body, expect=expect, **how)


CASES += [
    choose_mode("a choice for sensors", {"mode": "incident"}, check=mode("incident")),
    choose_mode("a choice for sensors, twice", {"mode": "off"}, again=200),
    choose_mode("a choice for sensors, four at once", {"mode": "off"}, together=4),
    choose_mode(
        "a sensor choice beside other settings",
        {"mode": "off"},
        path=COMPANY,
        before=choose('{"a": 1, "hse_sensor_exceedance": "incident", "z": "ü"}'),
    ),
    choose_mode(
        "a sensor choice that is already made",
        {"mode": "off"},
        path=COMPANY,
        leaves={},
        before=choose('{"hse_sensor_exceedance": "off"}'),
    ),
    choose_mode("an unknown sensor choice", {"mode": "OFF"}, 422, by="python"),
    choose_mode("no sensor choice in the body", {}, 422, by="python"),
    choose_mode("a sensor choice that is no text", {"mode": 1}, 422, by="python"),
    choose_mode("a sensor choice without the permission", {"mode": "off"}, 403, who="viewer"),
]


def amend(name: str, body: Any, expect: int = 200, path: str = INCIDENTS + NULLS, **how: Any) -> Case:
    how.setdefault("leaves", {f"UPDATE {INCIDENT}": 1} if expect == 200 else {})
    how.setdefault("who", "manager")
    return Case(f"change incident: {name}", path, method="PATCH", expect=expect, body=body, **how)


BASE["PATCH /api/v1/safety/incidents/{incident_id}"] = INCIDENTS + NULLS
BODY["PATCH /api/v1/safety/incidents/{incident_id}"] = {"status": "investigating"}
CASES += [
    amend("its texts", {"title": " Sturz ", "location": "Achse B", "root_cause": "Geländer fehlt"}),
    amend("a location taken away", {"location": None}),
    amend("the figures", {"severity": "major", "days_lost": 3, "reported_to_regulator": True}),
    amend("its date and kind", {"incident_date": "2026-04-30", "incident_type": "injury"}),
    amend("the records", {"metadata": {"man_hours_total": 1200}, "injured_person_details": {"role": "Maurer"}}),
    amend("nothing", {}, leaves={}),
    amend("a day to come", {"incident_date": "2999-01-01"}, 422, by="python"),
    amend("a death called minor", {"treatment_type": "fatality", "severity": "minor"}, 422, by="python"),
    amend("an unknown kind", {"incident_type": "theft"}, 422, by="python"),
    amend("an unknown incident", {"title": "x"}, 404, INCIDENTS + UNKNOWN),
    amend("of a foreign project", {"title": "x"}, 404, INCIDENTS + FOREIGN),
    amend("without the permission", {"title": "x"}, 403, who="viewer"),
    amend("by a stranger", {"title": "x"}, 404, who="stranger"),
    amend("twice at once", {"status": "closed", "severity": "minor"}, together=2, leaves={f"UPDATE {INCIDENT}": 1}),
]


# -- Filing --

FILE_INCIDENT, FILE_SEEN = "/api/v1/safety/incidents/", "/api/v1/safety/observations/"
FILED_INCIDENT = {
    "project_id": "{shared}", "incident_date": "2026-05-06", "incident_type": "injury", "description": " Sturz Ü ",
}  # fmt: skip
FILED_SEEN = {"project_id": "{shared}", "observation_type": "unsafe_act", "description": "Ohne Helm"}
BODY["POST " + FILE_INCIDENT] = FILED_INCIDENT
BODY["POST " + FILE_SEEN] = FILED_SEEN
EVERY_FIELD = {
    "title": "Gerüst", "location": "Achse 1", "severity": "severe", "injured_person_details": {"z": 1, "a": 2},
    "treatment_type": "hospital", "days_lost": 3, "root_cause": "ü", "reported_to_regulator": True,
    "status": "closed", "metadata": {"z": 1, "a": 2},
}  # fmt: skip


def filed_as(path: str, base: dict, name: str, body: dict, expect: int = 201, **how) -> Case:
    # The project owner is told, so the rows of the subscribers are compared without a count.
    how.setdefault("leaves", None if expect == 201 else {})
    return Case(f"filed: {name}", path, method="POST", body=base | body, expect=expect, **how)


def incident_filed(name: str, body: dict, expect: int = 201, **how) -> Case:
    return filed_as(FILE_INCIDENT, FILED_INCIDENT, name, body, expect, **how)


def seen(name: str, body: dict, expect: int = 201, **how) -> Case:
    return filed_as(FILE_SEEN, FILED_SEEN, name, body, expect, **how)


CASES += [
    incident_filed("an incident", {}),
    incident_filed("an incident with every field", EVERY_FIELD),
    incident_filed("an incident twice", {}, again=201),
    incident_filed("an incident to come", {"incident_date": "2099-01-01"}, 422, by="python"),
    incident_filed("a death called minor", {"treatment_type": "fatality"}, 422, by="python"),
    incident_filed("lost days of a near miss", {"incident_type": "near_miss", "days_lost": 1}, 422, by="python"),
    incident_filed("no such day", {"incident_date": "2026-02-30"}, 422, by="python"),
    incident_filed("by a viewer", {}, 403, who="viewer"),
    incident_filed("in a foreign project", {"project_id": "{foreign}"}, 404, who="stranger"),
    seen("an observation", {}, leaves={"INSERT oe_safety_observation": 1}),
    seen("an observation of high risk", {"severity": 5, "likelihood": 4, "metadata": {"z": 1, "a": 2}}),
    seen("no description", {"description": " "}, 422, by="python"),
    seen("a risk out of range", {"severity": 6}, 422, by="python"),
    seen("by a viewer", {}, 403, who="viewer"),
]
