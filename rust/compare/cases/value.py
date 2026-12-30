"""Value: the hours given back on a project, by each axis, and the minute factors."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from kit import Case, World

ROOT = "/api/v1/value/"
HOURS = ROOT + "projects/{shared}/hours-saved"
FACTORS = ROOT + "admin/time-factors"

TABLES = ["oe_activity_log", "oe_value_time_factor"]
# Around the turn of a year, where the week of a day belongs to another year than the day.
MOMENTS = ("2025-12-29T00:00:00", "2025-12-31T23:59:59", "2026-01-01T00:00:00", "2026-03-15T12:00:00")
DONE = (
    ("rfi", "rfi_answered", 7),
    ("changeorders", "change_order_logged", 3),
    ("claims_evidence", "evidence_pack_assembled", 1),
    ("takeoff", "takeoff_parsed", 1),
    ("own", "tuned_only", 2),
    ("unknown", "nothing_saved", 4),
    (None, "no_module", 2),
)


async def seed(world: World) -> None:
    project = world.projects["shared"]
    actors = (world.people["ann"], world.people["ben"], None)
    n = 0
    for module, action, times in DONE:
        for _ in range(times):
            moment = datetime.fromisoformat(MOMENTS[n % 4]).replace(tzinfo=UTC) + timedelta(microseconds=n)
            # Some rows name the project as their parent, some as the entity itself.
            await world.add(
                "oe_activity_log",
                entity_type="rfi",
                entity_id=project if n % 5 == 0 else f"row-{n}",
                parent_entity_type="project",
                parent_entity_id=None if n % 5 == 0 else project,
                module=module,
                action=action,
                actor_id=actors[n % 3],
                created_at=moment,
                updated_at=moment,
            )
            n += 1
    for who, module, action, minutes in (
        ("admin", "rfi", "rfi_answered", Decimal("12.50")),
        ("admin", "own", "tuned_only", Decimal("0.00")),
        ("ann", "rfi", "rfi_answered", Decimal("7.25")),
        ("ann", "own", "tuned_only", Decimal("90.00")),
        ("ann", "takeoff", "takeoff_parsed", Decimal("0.00")),
    ):
        await world.add("oe_value_time_factor", tenant_id=world.people[who], module=module, action=action, minutes=minutes)


EMPTY = [
    Case("hours, nothing done", HOURS, check=lambda b: b["total_hours"] == "0.00"),
    Case("factors, none set", FACTORS, who="admin", check=lambda b: len(b["factors"]) == 9),
]

CASES = [
    Case("hours", HOURS, check=lambda b: b["event_count"] == 20 and len(b["buckets"]) == 7),
    Case("hours by feature", HOURS + "?by=feature"),
    Case("hours by user", HOURS + "?by=user", check=lambda b: len(b["buckets"]) == 3),
    Case("hours by user, ben", HOURS + "?by=user", who="viewer"),
    Case("hours by project", HOURS + "?by=project", check=lambda b: len(b["buckets"]) == 1),
    Case("hours by week", HOURS + "?by=period", check=lambda b: any(x["key"] == "2026-W01" for x in b["buckets"])),
    Case("hours by week, asked", HOURS + "?by=period&period=week"),
    Case("hours by month", HOURS + "?by=period&period=month", check=lambda b: len(b["buckets"]) == 3),
    Case("hours by an unknown period", HOURS + "?by=period&period=day"),
    Case("hours by an unknown axis", HOURS + "?by=nope&period=month", check=lambda b: b["by"] == "feature"),
    Case("hours, empty project", ROOT + "projects/{mine}/hours-saved", check=lambda b: b["buckets"] == []),
    Case("hours, foreign project", ROOT + "projects/{foreign}/hours-saved", expect=404),
    Case("hours, unknown project", ROOT + "projects/{none}/hours-saved", expect=404),
    Case("factors", FACTORS, who="admin", check=lambda b: len(b["factors"]) == 10),
    Case("factors, not an administrator", FACTORS, expect=403, by="python"),
]
