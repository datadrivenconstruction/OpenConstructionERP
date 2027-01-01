"""Adding a threshold profile of a project's own."""

from typing import Any

from kit import Case, World

TABLES = ["oe_monitoring_profile", "oe_core_audit_log"]
PATH = "/api/v1/monitoring/projects/{project_id}/profiles"
SHARED = "/api/v1/monitoring/projects/{shared}/profiles"


async def seed(world: World) -> None:
    """Nothing has to be on file."""


GOOD = {"name": " Grenzwerte «Ü» ", "alert_mm": 5, "action_mm": 7.5, "alarm_mm": 10.125}
FULL = {**GOOD, "reference": "DIN 4107", "rate_alert": 0.5, "rate_action": 1, "rate_alarm": 2.0005}
BOTH = {f"INSERT oe_{table}": 1 for table in ("monitoring_profile", "core_audit_log", "activity_log")}


def new(name: str, sent: dict[str, Any], expect: int = 201, **how: Any) -> Case:
    return Case(name, SHARED, method="POST", body=sent, expect=expect, **how)


BODY = {"POST " + PATH: GOOD}
BASE = {"POST " + PATH: SHARED}
EMPTY: list[Case] = []
CASES = [
    new("every limit", FULL, leaves={
        "INSERT oe_monitoring_profile": 1,
        "INSERT oe_core_audit_log": 1,
        "INSERT oe_activity_log": 1,
    }),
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
