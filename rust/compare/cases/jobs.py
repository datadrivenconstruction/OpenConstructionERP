"""Background jobs, for administrators."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from kit import Case, World

# The server writes to the table of jobs as well, so it is not named here.
TABLES: list[str] = []
LIST = "/api/v1/jobs"
SLASH = LIST + "/"
FULL, BARE, ODD = (f"7d090000-0000-4000-8000-00000000000{i}" for i in range(1, 4))
UNKNOWN = "7d090000-0000-4000-8000-000000000009"
BASE = {SLASH + "{job_id}": SLASH + FULL}
TIMED_AS = {LIST: "admin", SLASH: "admin", SLASH + "{job_id}": "admin"}
START = datetime(2026, 5, 6, 7, 8, 9, 120000, tzinfo=UTC)


async def job(world: World, at: int, **values: Any) -> None:
    row = {
        "kind": "compare.many",
        "status": "success",
        "progress_percent": 100,
        "created_at": START + timedelta(minutes=at),
    }
    await world.add("oe_job_run", **{**row, **values})


async def seed(world: World) -> None:
    await world.db.execute("DELETE FROM oe_job_run WHERE kind LIKE 'compare.%'")
    for at in range(250):
        await job(world, at)
    await job(
        world,
        300,
        id=FULL,
        kind="compare.one",
        status="failed",
        progress_percent=40,
        tenant_id=world.people["ann"],
        payload_jsonb='{"secret": 1}',
        result_jsonb=json.dumps({"progress_message": "Lädt", "share": 0.5}),
        error_jsonb=json.dumps({"traceback": "hidden", "message": "Ошибка", "type": "ValueError"}),
        started_at=START,
        completed_at=START.replace(microsecond=0),
        retry_count=2,
        idempotency_key="key",
    )
    await job(world, 301, id=BARE, kind="compare.one", status="pending", progress_percent=0, error_jsonb="{}")


def late(world: World):  # noqa: ANN201
    return job(world, 302, id=ODD, kind="compare.odd", progress_percent=101)


def ids(*wanted: str):  # noqa: ANN201
    return lambda body: [row["id"] for row in body["items"]] == list(wanted)


def admin(name: str, path: str, **how: Any) -> Case:
    return Case(name, path, who="admin", **how)


EMPTY: list[Case] = []
CASES = [
    admin("newest first", LIST + "?kind=compare.one", check=ids(BARE, FULL)),
    admin("second address", SLASH + "?kind=compare.one&status=failed", check=ids(FULL)),
    admin(
        "a page is cut",
        LIST + "?kind=compare.many&limit=5000",
        check=lambda body: body["limit"] == 200 and len(body["items"]) == 200 and body["has_more"],
    ),
    admin(
        "the last page",
        LIST + "?kind=compare.many&limit=200&offset=200",
        check=lambda body: len(body["items"]) == 50 and not body["has_more"],
    ),
    admin("of an unknown kind", LIST + "?kind=", check=ids()),
    admin("a page that is too long", LIST + "?limit=10001", expect=422, by="python"),
    admin(
        "a job",
        SLASH + FULL,
        check=lambda body: body["error"] == {"message": "Ошибка", "type": "ValueError"} and "payload" not in body,
    ),
    admin("a job without anything", SLASH + BARE, check=lambda body: body["error"] is None and body["result"] is None),
    admin("an unknown job", SLASH + UNKNOWN, expect=404),
    admin("a job id that is none", SLASH + "nothing", expect=0, by="python"),
    admin("a progress of 101", SLASH + ODD, expect=0, by="python", before=late),
    Case("a manager", LIST, who="manager", expect=403),
    Case("a manager, German", LIST, who="manager", expect=403, headers={"Accept-Language": "de"}),
    Case("a manager, a bad page", LIST + "?limit=0", who="manager", expect=403),
]
