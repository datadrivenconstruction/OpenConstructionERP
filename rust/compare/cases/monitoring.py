"""Adding a threshold profile of a project's own, adding and removing points."""

from datetime import UTC, datetime
from typing import Any

from kit import OWNERS, Case, World

TABLES = [
    "oe_monitoring_alert",
    "oe_monitoring_reading",
    "oe_monitoring_epoch",
    "oe_monitoring_point",
    "oe_monitoring_profile",
    "oe_core_audit_log",
]
PATH = "/api/v1/monitoring/projects/{project_id}/profiles"
SHARED = "/api/v1/monitoring/projects/{shared}/profiles"


POINTS = "/api/v1/monitoring/projects/{project_id}/points"
POINT = "/api/v1/monitoring/points/{point_id}"
AT = "/api/v1/monitoring/points/"
UNKNOWN = "7e010000-0000-4000-8000-000000000099"


async def seed(world: World) -> None:
    """A point in every project, and one with two readings and an alert."""
    for project in OWNERS:
        ident = world.projects[project]
        point = await world.fill("oe_monitoring_point", project_id=ident, code="P-1", point_type="prism", axis="3d")
        world.objects[f"point_id_{project}"] = point
    shared = {"project_id": world.projects["shared"]}
    read = await world.fill("oe_monitoring_point", **shared, code="Höhe 2", point_type="settlement_pin", axis="z")
    world.objects["point_read"] = read
    for day in (1, 2):
        at = datetime(2026, 5, day, tzinfo=UTC)
        epoch = await world.fill("oe_monitoring_epoch", **shared, observed_at=at)
        reading = await world.fill("oe_monitoring_reading", **shared, point_id=read, epoch_id=epoch)
    await world.fill("oe_monitoring_alert", **shared, point_id=read, reading_id=reading, level="alert", observed_at=at)


GOOD = {"name": " Grenzwerte «Ü» ", "alert_mm": 5, "action_mm": 7.5, "alarm_mm": 10.125}
FULL = {**GOOD, "reference": "DIN 4107", "rate_alert": 0.5, "rate_action": 1, "rate_alarm": 2.0005}
BOTH = {f"INSERT oe_{table}": 1 for table in ("monitoring_profile", "core_audit_log", "activity_log")}


def new(name: str, sent: dict[str, Any], expect: int = 201, **how: Any) -> Case:
    return Case(name, SHARED, method="POST", body=sent, expect=expect, **how)


PIN = {"code": "S-1"}
BODY = {"POST " + PATH: GOOD, "POST " + POINTS: PIN}
BASE = {
    "POST " + PATH: SHARED,
    "POST " + POINTS: "/api/v1/monitoring/projects/{shared}/points",
    "DELETE " + POINT: AT + "{point_id_shared}",
}
EMPTY: list[Case] = []
CASES = [
    new(
        "every limit",
        FULL,
        leaves={
            "INSERT oe_monitoring_profile": 1,
            "INSERT oe_core_audit_log": 1,
            "INSERT oe_activity_log": 1,
        },
    ),
    new("one family", GOOD, leaves=BOTH),
    new("one limit, the rest null", {"name": "n", "rate_alarm": 3, "alert_mm": None}, leaves=BOTH),
    new("the same again", GOOD, again=201),
    new("at once", GOOD, together=4, statuses=(201,)),
    new("no limit", {"name": "n"}, 422, by="python"),
    new("limits that fall", {**GOOD, "alarm_mm": 6}, 422, by="python"),
    new("two limits alike", {**GOOD, "action_mm": 5}, 422, by="python"),
    new("a limit of zero", {**GOOD, "alert_mm": 0}, 422, by="python"),
    new("a blank name", {**GOOD, "name": "  "}, 422, by="python"),
    new("a profile, viewer", GOOD, 403, who="viewer", leaves={}),
    new("a profile, no sign-in", GOOD, 401, who=None),
    Case(
        "a profile of a foreign project",
        "/api/v1/monitoring/projects/{foreign}/profiles",
        method="POST",
        body=GOOD,
        who="stranger",
        expect=404,
        leaves={},
    ),
]


NOTED = {"INSERT oe_core_audit_log": 1, "INSERT oe_activity_log": 1}
ADDED = {"INSERT oe_monitoring_point": 1, **NOTED}
GONE = {"DELETE oe_monitoring_point": 1, **NOTED}


def pin(name: str, sent: dict[str, Any], expect: int = 201, **how: Any) -> Case:
    how = {"leaves": ADDED if expect == 201 else {}, "project": "shared", **how}
    path = POINTS.replace("{project_id}", "{" + how.pop("project") + "}")
    return Case(f"point, {name}", path, method="POST", body=sent, expect=expect, **how)


def drop(name: str, path: str, expect: int = 204, **how: Any) -> Case:
    how = {"leaves": GONE if expect == 204 else {}, **how}
    return Case(f"point removed, {name}", AT + path, method="DELETE", expect=expect, **how)


def read_as(axis: str) -> Any:
    return lambda body: body["axis"] == axis and body["epochs"] == 0 and body["level"] == "none"


CASES += [
    pin("the plainest", PIN, check=read_as("z")),
    pin(
        "every field",
        {"code": " S-2 ", "name": " Süd ", "point_type": "prism", "axis": "horizontal", "location": " Achse 4 "},
        check=lambda body: (body["code"], body["name"], body["axis"]) == ("S-2", "Süd", "horizontal"),
    ),
    pin("a prism", {**PIN, "point_type": "prism", "axis": None}, check=read_as("3d")),
    pin("a chord", {**PIN, "point_type": "convergence_chord"}, check=read_as("value")),
    pin("an inclinometer", {**PIN, "point_type": "inclinometer"}, check=read_as("value")),
    pin("a code of another project", {"code": "Höhe 2"}, project="own", who="lead"),
    pin("a code that is taken", {"code": " P-1 "}, 409),
    pin("twice", PIN, again=409),
    pin("no code", {"name": "x"}, 422, by="python"),
    pin("a blank code", {"code": " "}, 422, by="python"),
    pin("a long code", {"code": "x" * 65}, 422, by="python"),
    pin("a type nobody knows", {**PIN, "point_type": "tape"}, 422, by="python"),
    pin("a null for the name", {**PIN, "name": None}, 422, by="python"),
    pin("by a viewer", PIN, 403, who="viewer"),
    pin("no sign-in", PIN, 401, who=None),
    pin("by a stranger", PIN, 404, who="stranger"),
    drop("without readings", "{point_id_shared}", again=404),
    drop(
        "with readings and an alert",
        "{point_read}",
        leaves={**GONE, "DELETE oe_monitoring_reading": 2, "DELETE oe_monitoring_alert": 1},
    ),
    drop("unknown", UNKNOWN, 404),
    drop("by a stranger", "{point_id_shared}", 404, who="stranger"),
    drop("by a viewer", "{point_id_shared}", 403, who="viewer"),
    drop("no sign-in", "{point_id_shared}", 401, who=None),
]
