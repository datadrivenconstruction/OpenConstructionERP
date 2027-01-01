"""Cases for the words of earned value management, its forecast alerts and measurements."""

from datetime import UTC, date, datetime, timedelta
from typing import Any

from kit import Case, Reader, World

GLOSSARY = "/api/v1/full-evm/glossary/"
ROOT = "/api/v1/full-evm/"
FORECAST = "oe_evm_forecast"
BASELINE = "oe_full_evm_baseline"
MEASURE = "oe_full_evm_measure"
TABLES = [MEASURE, BASELINE, FORECAST]
START = datetime(2026, 4, 5, 6, 7, 8, tzinfo=UTC)
UNKNOWN = "00000000-0000-4000-8000-000000000000"


async def seed(world: World) -> None:
    for project in ("shared", "own", "foreign"):
        of = world.projects[project]
        for name, state, metadata in (
            ("alert", "triggered", '{"z": 1, "a": "Ü"}'),
            ("seen", "acknowledged", "{}"),
        ):
            world.objects[f"{name}_{project}"] = await world.add(
                FORECAST,
                project_id=of,
                forecast_date="2026-04-01",
                etc="10.50",
                eac="100",
                vac="-1",
                tcpi="1.1",
                forecast_method="cpi",
                alert_status=state,
                triggered_at=START,
                metadata=metadata,
                created_at=START,
                updated_at=START,
            )
        baseline = await world.fill(BASELINE, project_id=of, name="BL")
        world.objects[f"measure_{project}"] = await world.fill(
            MEASURE, baseline_id=baseline, project_id=of, data_date=date(2026, 4, 1)
        )
        world.objects[f"baseline_{project}"] = baseline
        world.objects[f"approved_{project}"] = await world.fill(
            BASELINE, project_id=of, name="BL approved", status="approved"
        )


def write(method: str, name: str, path: str, expect: int, body: object = None, **how: Any) -> Case:
    how.setdefault("who", "admin")
    how.setdefault("leaves", {})
    return Case(f"{method} {name}", ROOT + path, method=method, expect=expect, body=body, **how)


CHANGED = {f"UPDATE {FORECAST}": 1}
GONE = {f"DELETE {MEASURE}": 1}


def alerts(action: str, body: object) -> list[Case]:
    one = f"forecasts/{{alert_shared}}/{action}/"
    return [
        write("POST", f"{action}", one, 200, body, leaves=CHANGED),
        write("POST", f"{action} by the owner", one, 200, body, who="ben", leaves=CHANGED),
        write("POST", f"{action} by a team member", one, 404, body, who="manager", by="python"),
        write(
            "POST",
            f"{action}, a foreign project",
            f"forecasts/{{alert_foreign}}/{action}/",
            404,
            body,
            who="lead",
            by="python",
        ),
        write("POST", f"{action}, unknown", f"forecasts/{UNKNOWN}/{action}/", 404, body, by="python"),
        write(
            "POST",
            f"{action}, unknown, German",
            f"forecasts/{UNKNOWN}/{action}/",
            404,
            body,
            by="python",
            headers={"Accept-Language": "de"},
        ),
        write("POST", f"{action}, a viewer", one, 403, body, who="viewer"),
        write("POST", f"{action}, no sign-in", one, 401, body, who=None),
    ]


# Only the owner of the project and an administrator may: the routes ask for no team.
READERS = dict.fromkeys(
    (
        "POST " + ROOT + "forecasts/{forecast_id}/acknowledge/",
        "POST " + ROOT + "forecasts/{forecast_id}/snooze/",
        "DELETE " + ROOT + "measures/{measure_id}/",
        "DELETE " + ROOT + "baselines/{baseline_id}/",
    ),
    Reader(("ben",), refused=404),
)

#: The first case snoozes for two days, and the general cases send its body.
SET_LATER = {"POST " + ROOT + "forecasts/{forecast_id}/snooze/": timedelta(days=2)}

EMPTY: list[Case] = []

CASES = [
    Case("the glossary", GLOSSARY, check=lambda body: body["metrics"][0]["code"] == "AC"),
    Case("the glossary for somebody without projects", GLOSSARY, who="stranger"),
    *alerts("acknowledge", None),
    write("POST", "acknowledged before", "forecasts/{seen_shared}/acknowledge/", 200),
    *alerts("snooze", {"hours": 48}),
    write(
        "POST",
        "snooze, the default",
        "forecasts/{seen_shared}/snooze/",
        200,
        {},
        leaves=CHANGED,
        later=timedelta(days=1),
    ),
    write("POST", "snooze, too long", "forecasts/{alert_shared}/snooze/", 422, {"hours": 8761}, by="python"),
    write("DELETE", "measure", "measures/{measure_shared}/", 204, leaves=GONE),
    write("DELETE", "measure by the owner", "measures/{measure_own}/", 204, who="lead", leaves=GONE),
    write("DELETE", "measure, twice", "measures/{measure_shared}/", 204, again=404, leaves=GONE),
    write("DELETE", "measure by a team member", "measures/{measure_shared}/", 404, who="manager", by="python"),
    write("DELETE", "measure, unknown", f"measures/{UNKNOWN}/", 404, by="python"),
    write("DELETE", "measure, a viewer", "measures/{measure_shared}/", 403, who="viewer"),
]

BASE_GONE = {f"DELETE {BASELINE}": 1, f"DELETE {MEASURE}": 1}
BL = "baselines/{baseline_shared}/"
CASES += [
    write("DELETE", "baseline", BL, 204, leaves=BASE_GONE),
    write("DELETE", "baseline by the owner", "baselines/{baseline_own}/", 204, who="lead", leaves=BASE_GONE),
    write("DELETE", "baseline, twice", BL, 204, again=404, leaves=BASE_GONE),
    write("DELETE", "approved baseline", "baselines/{approved_shared}/", 409),
    write(
        "DELETE", "approved baseline, German", "baselines/{approved_shared}/", 409, headers={"Accept-Language": "de"}
    ),
    write("DELETE", "baseline by a team member", BL, 404, who="manager", by="python"),
    write("DELETE", "baseline, unknown", f"baselines/{UNKNOWN}/", 404, by="python"),
    write("DELETE", "baseline, a viewer", BL, 403, who="viewer"),
]
