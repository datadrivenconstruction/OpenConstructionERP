"""The agent rules of the caller, their versions and runs."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from kit import Case, Reader, World

RULE = "oe_agent_rules_rule"
VERSION = "oe_agent_rules_version"
RUN = "oe_agent_rules_run"
ACTION = "oe_erp_chat_action"
TABLES = [VERSION, RUN, RULE]
ROOT = "/api/v1/agent-rules/"
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
ID = "7c2e0000-0000-4000-8011-0000000000{:02}"
FULL, BARE, THEIRS, RAN, TRIED, ACTED = (ID.format(i) for i in range(6))
UNKNOWN = ID.format(99)


async def seed(world: World) -> None:
    async def rule(row_id: str, at: int, who: str = "ann", **values: Any) -> None:
        row = {
            "id": row_id,
            "owner_id": world.people[who],
            "project_id": world.projects["shared"],
            "name": f"Regel {at} – Süd",
            "description": "",
            "definition": json.dumps({"steps": [at, 1.5, None]}),
            "trigger_type": "manual",
            "created_at": START + timedelta(minutes=at, microseconds=1200),
            **values,
        }
        await world.add(RULE, **row)

    await rule(
        FULL,
        3,
        template_key="overdue",
        enabled=True,
        version=2,
        trigger_type="schedule",
        trigger_event="rfi.created",
        next_run_at=START + timedelta(days=1),
        last_run_at=START,
    )
    await rule(BARE, 2)
    await rule(THEIRS, 1, "ben")
    for version in (1, 2):
        await world.add(
            VERSION,
            rule_id=FULL,
            version=version,
            name=f"v{version}",
            definition=json.dumps({"v": version}),
            saved_by=world.people["ann"],
            note="",
            created_at=START + timedelta(minutes=version, microseconds=3400),
        )

    async def run(row_id: str, at: int, **values: Any) -> None:
        row = {
            "id": row_id,
            "rule_id": FULL,
            "version": 2,
            "mode": "dry_run",
            "trigger": "manual",
            "status": "ok",
            "started_by": world.people["ann"],
            "scanned": at,
            "matched": 1,
            "proposed": 0,
            "skipped": 0,
            "results": json.dumps([{"entity": at}]),
            "created_at": START + timedelta(minutes=at),
            **values,
        }
        await world.add(RUN, **row)

    await run(TRIED, 1, status="failed", error=json.dumps({"code": "x", "message": "nein"}))
    await run(RAN, 2, window_days=30, finished_at=START + timedelta(hours=1, microseconds=5600))
    await world.add(
        ACTION,
        id=ACTED,
        requested_by=world.people["ann"],
        project_id=world.projects["shared"],
        action_type="create_task",
        status="proposed",
        title="Frist prüfen",
        summary=None,
        original_payload="{}",
        payload="{}",
        preview="{}",
        batch_id=f"rule-run:{RAN}",
        target_entity_id=UNKNOWN,
    )


def size(wanted: int):  # noqa: ANN201
    return lambda body: len(body["items"]) == wanted


ONE = ROOT + FULL

READERS = dict.fromkeys(
    (ROOT + "{rule_id}/versions", ROOT + "{rule_id}/runs", ROOT + "{rule_id}/runs/{run_id}"),
    Reader(("ann",), refused=404, admin=False),
)
CASES = [
    Case("what a rule can be built from", ROOT + "catalog", check=lambda body: len(body["templates"]) > 0),
    Case("the catalogue, German", ROOT + "catalog", headers={"Accept-Language": "de"}),
    Case("my rules, newest first", ROOT, check=lambda body: body["total"] == 2 and body["items"][0]["id"] == FULL),
    Case("rules of somebody else", ROOT, who="ben", check=size(1)),
    Case("my rules, a page", ROOT + "?limit=1&offset=1", check=size(1)),
    Case("rules of a project", ROOT + "?project_id={shared}", by="python"),
    *(
        Case(f"rules with {query}", f"{ROOT}?{query}", expect=422, by="python")
        for query in ("limit=0", "limit=201", "offset=-1")
    ),
    Case("my rules, German", ROOT, headers={"Accept-Language": "de"}),
    Case("rules, a role without the permission", ROOT, who="nobody", expect=403),
    Case("a rule", ONE),
    Case("a rule with little in it", ROOT + BARE),
    Case("a rule, no sign-in", ONE, who=None, expect=401),
    Case("a rule of somebody else", ROOT + THEIRS, expect=404, by="python"),
    Case("a rule, unknown", ROOT + UNKNOWN, expect=404, by="python"),
    Case("versions, newest first", ONE + "/versions", check=lambda body: body["items"][0]["version"] == 2),
    Case("versions of a rule without any", f"{ROOT}{BARE}/versions", check=size(0)),
    Case("versions of somebody else", f"{ROOT}{THEIRS}/versions", expect=404, by="python"),
    Case("runs, newest first", ONE + "/runs", check=lambda body: body["items"][0]["results"] == []),
    Case("runs, a page", ONE + "/runs?limit=1&offset=1", check=size(1)),
    Case("runs of somebody else", f"{ROOT}{THEIRS}/runs", expect=404, by="python"),
    Case("a run with what it proposed", f"{ONE}/runs/{RAN}", check=lambda body: len(body["actions"]) == 1),
    Case("a run that failed", f"{ONE}/runs/{TRIED}", check=lambda body: body["actions"] == []),
    Case("a run of another rule", f"{ROOT}{BARE}/runs/{RAN}", expect=404, by="python"),
    Case("a run, unknown", f"{ONE}/runs/{UNKNOWN}", expect=404, by="python"),
    Case("a run, a role without the permission", f"{ONE}/runs/{RAN}", who="nobody", expect=403),
]
EMPTY = []
LARGE = []
