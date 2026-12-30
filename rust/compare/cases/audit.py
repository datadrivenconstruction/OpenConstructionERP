"""The audit log, read by an administrator."""

import json
from datetime import UTC, datetime, timedelta

from kit import Case, Reader, World

TABLES = ["oe_core_audit_log"]
LOG = "/api/v1/audit"
COUNT = "/api/v1/audit/count"
#: Python words the refusal of everybody else; the cases below state it.
READERS = dict.fromkeys((LOG, COUNT), Reader((), refused=0))
START = datetime(2026, 3, 1, 23, 59, 59, tzinfo=UTC)


async def seed(world: World) -> None:
    ben = world.people["ben"]
    details = {"old": {"name": "Ärger"}, "new": {"name": "B"}, "n": 0.5, "list": [1, None, True]}
    for i, (action, kind, user) in enumerate(
        [("create", "project", ben), ("update", "project", ben), ("delete", "contact", None), ("export", "boq", ben)]
    ):
        await world.add(
            "oe_core_audit_log",
            action=action,
            entity_type=f"compare_{kind}",
            entity_id=world.projects["shared"] if i < 2 else None,
            user_id=user,
            ip_address="192.0.2.1" if i else None,
            details=json.dumps(details if i else {}),
            created_at=START + timedelta(days=i, microseconds=i % 2 * 250),
        )


def rows(count: int):  # noqa: ANN201
    return lambda body: len(body) == count


def total(count: int):  # noqa: ANN201
    return lambda body: body == {"total": count}


PROJECT = "?entity_type=compare_project"

#: Nothing here can be asked before there are rows to name.
EMPTY: list[Case] = []

CASES = [
    *(
        Case(name, path, who="admin", check=check, **how)
        for name, path, check, how in (
            ("newest first", LOG, None, {}),
            ("oldest first", LOG + "?sort=asc", None, {}),
            ("one kind", LOG + PROJECT, rows(2), {}),
            ("one record", LOG + "?entity_id={shared}", rows(2), {}),
            ("one person", LOG + PROJECT + "&user_id_filter={ben}&action=update", rows(1), {}),
            ("an empty action", LOG + "?action=", rows(0), {}),
            ("a page", LOG + "?sort=asc&entity_type=compare_boq&limit=1&offset=0", rows(1), {}),
            ("behind the end", LOG + PROJECT + "&offset=10", rows(0), {}),
            ("from a day", LOG + PROJECT + "&date_from=2026-03-02", rows(1), {}),
            ("until a day, which is its first moment", LOG + PROJECT + "&date_to=2026-03-02", rows(1), {}),
            ("as the screen asks", LOG + "?date_from=2026-03-01T00:00:00Z&date_to=2026-03-01T23:59:59Z", rows(1), {}),
            ("with milliseconds", LOG + PROJECT + "&date_from=2026-03-02T23:59:59.000Z", rows(1), {}),
            ("German", LOG + PROJECT, rows(2), {"headers": {"Accept-Language": "de"}}),
            ("count all of one kind", COUNT + PROJECT, total(2), {}),
            ("count of a person", COUNT + "?user_id_filter={ben}&action=export", total(1), {}),
            ("count in a range", COUNT + PROJECT + "&date_to=2026-03-01T23:59:59%2B00:00", total(1), {}),
            ("count of nothing", COUNT + "?entity_type=compare_none", total(0), {}),
        )
    ),
    Case("a date that is none", LOG + "?date_from=soon", who="admin", by="python"),
    Case("a day that does not exist", COUNT + "?date_to=2026-02-30", who="admin", by="python"),
    Case("a person that is none", LOG + "?user_id_filter=nobody", who="admin", by="python"),
    Case("too large a page", LOG + "?limit=201", who="admin", expect=422, by="python"),
    Case("an unknown order", LOG + "?sort=up", who="admin", expect=422, by="python"),
    Case("a manager, who has the permission only", LOG, who="manager", expect=403, by="python"),
    Case("a viewer", COUNT, who="viewer", expect=403, by="python"),
    Case("the trail of one record", LOG + "/compare_project/{shared}", who="admin", by="python"),
]
