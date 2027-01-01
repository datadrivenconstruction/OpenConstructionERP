"""The AI settings rows and estimate jobs of two people, listed and one by one."""

import json
from datetime import UTC, datetime, timedelta

import shipped
from kit import Case, Reader, World

JOBS, TENANT, ASSISTANT = "oe_ai_estimate_job", "oe_ai_tenant_settings", "oe_ai_assistant_settings"
TABLES = [JOBS, TENANT, ASSISTANT]
API = "/api/v1/ai"
TENANTS, ASSIST, ESTIMATES = f"{API}/tenant-settings/", f"{API}/assistant-settings/", f"{API}/estimates/"
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)

LINES = [
    {"description": "Wand", "total": 120.5},
    {"total": "80.255", "currency": " EUR "},
    {"total": 7, "currency": "USD"},
    {"total": "about"},
    {"total": None},
    "not a line",
]

ID = "a1e50000-0000-4000-8000-0000000000{:02}"
PRICED, BARE, TEXTS, OTHERS = (ID.format(i) for i in range(4))
MADE = datetime(2026, 4, 5, 6, 7, 8, 90000, tzinfo=UTC)
PRICED_LINES = [
    {"ordinal": "01", "description": "Wand Δ", "quantity": 12.5, "unit_rate": 107.5, "total": 1343.75,
     "classification": {"din276": "331"}, "confidence": 0.8, "currency": " EUR "},
    "not a line",
    {"description": "Decke", "unit": "m3", "quantity": 3, "unit_rate": 100, "total": 300.005, "category": "Concrete"},
    {"quantity": 1, "unit_rate": 0.0, "total": 0, "confidence": "high", "currency": "USD"},
]  # fmt: skip


async def seed(world: World) -> None:
    await world.add(
        TENANT,
        scope="default",
        provider="openai",
        model="gpt",
        azure_endpoint="",
        azure_api_version="",
        api_key="sealed",
        cost_cap_usd=12.5,
        updated_by="",
    )
    await world.add(
        ASSISTANT,
        scope="default",
        config=json.dumps({"document_chat": {"temperature": 0.5, "model": None, "unknown": 1}, "ai_takeoff": []}),
        history=json.dumps([{"config": {}}]),
        updated_by=world.people["ben"],
    )
    for minutes, who, project, status, result, cost in (
        (1, "ann", "shared", "completed", LINES, 0.00001),
        (2, "ann", None, "failed", None, 0.0),
        (3, "ann", "own", "completed", {"not": "a list"}, 0.125),
        (4, "ben", "shared", "completed", [{"total": 5}], 1.0),
    ):
        await world.add(
            JOBS,
            user_id=world.people[who],
            project_id=world.projects[project] if project else None,
            input_type="text",
            input_text=f"Schätzung {minutes}",
            status=status,
            result=None if result is None else json.dumps(result),
            tokens_used=minutes,
            duration_ms=10 * minutes,
            cost_usd_estimate=cost,
            created_at=START + timedelta(minutes=minutes),
        )
    await one_job(world)


async def one_job(world: World) -> None:
    """The jobs that are read one by one."""
    for job, who, result, cost in (
        (PRICED, "ann", PRICED_LINES, 0.0123),
        (BARE, "ann", None, 0.0),
        # A number as text is converted by Python, so Python answers.
        (TEXTS, "ann", [{"total": "12"}], 0.00001),
        (OTHERS, "ben", PRICED_LINES, 0.0),
    ):
        await world.add(
            JOBS,
            id=job,
            created_at=MADE,
            updated_at=MADE,
            user_id=world.people[who],
            project_id=world.projects["mine"] if job == PRICED else None,
            input_type="text",
            input_text="Büro 200 m2" if result else None,
            status="completed" if result else "pending",
            result=None if result is None else json.dumps(result),
            model_used="model" if result else None,
            tokens_used=1200 if result else 0,
            duration_ms=900 if result else 0,
            cost_usd_estimate=cost,
        )


def mine(count: int):  # noqa: ANN201
    return lambda body: body["total"] == count


EMPTY = [
    Case("no workspace settings", TENANTS, check=lambda body: body["configured"] is False),
    Case("no assistant settings", ASSIST, check=lambda body: body["can_undo"] is False),
    Case("no estimates", ESTIMATES, check=mine(0)),
]

CASES = [
    Case("workspace settings", TENANTS, check=lambda body: body["api_key_set"] is True),
    Case("workspace settings, a viewer", TENANTS, who="viewer"),
    Case("workspace settings, no sign-in", TENANTS, who=None, expect=401),
    Case("assistant settings", ASSIST, check=lambda body: body["document_chat"]["temperature"] == 0.5),
    Case("assistant settings, no sign-in", ASSIST, who=None, expect=401),
    Case("estimates, own only", ESTIMATES, check=mine(6)),
    Case("estimates of another person", ESTIMATES, who="ben", check=mine(2)),
    Case("estimates of a project", ESTIMATES + "?project_id={shared}", check=mine(1)),
    Case("estimates by status", ESTIMATES + "?status_filter=completed", check=mine(4)),
    Case("estimates, empty filters", ESTIMATES + "?project_id=&status_filter=", check=mine(6)),
    Case("estimates, a page", ESTIMATES + "?limit=1&offset=1", check=lambda body: len(body["items"]) == 1),
    Case("estimates, a limit of nothing", ESTIMATES + "?limit=0", check=lambda body: body["limit"] == 1),
    Case("estimates, a large limit", ESTIMATES + "?limit=5000", check=lambda body: body["limit"] == 100),
    Case("estimates of a foreign project", ESTIMATES + "?project_id={foreign}", expect=404),
    Case("estimates, an outsider", ESTIMATES + "?project_id={shared}", who="stranger", expect=404),
    Case("estimates, no such id", ESTIMATES + "?project_id=nothing", expect=400, by="python"),
    Case("estimates, no sign-in", ESTIMATES, who=None, expect=401),
    Case("estimates, a role without the permission", ESTIMATES, who="nobody", expect=403),
]
CASES += shipped.cases(
    "/api/v1/ai/providers/",
    "/api/v1/ai/providers",
)

JOB = f"{API}/estimate/{{}}"
BASE = {f"{API}/estimate/{{job_id}}": JOB.format(PRICED)}
READERS = dict.fromkeys(BASE, Reader(("ann",), refused=404, admin=False))
CASES += [
    Case("a priced job", JOB.format(PRICED), check=lambda body: body["grand_total"] == "1643.76"),
    Case("a job without a result", JOB.format(BARE), check=lambda body: body["grand_total"] == "0.00"),
    Case("a result Python converts", JOB.format(TEXTS), by="python"),
    Case("someone else's job", JOB.format(OTHERS), expect=404, by="python"),
    Case("no such job", JOB.format(ID.format(99)), expect=404, by="python"),
    Case("job, no sign-in", JOB.format(PRICED), who=None, expect=401),
    Case("job, viewer", JOB.format(PRICED), who="viewer", expect=403),
]
