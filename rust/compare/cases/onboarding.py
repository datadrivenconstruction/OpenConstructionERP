"""Cases for the state of the onboarding jobs."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from kit import Case, World

API = "/api/v1/onboarding/jobs/"
ID = "0b0a0000-0000-4000-8000-{:012}"
ONE = f"{API}{ID.format(0)}"

TABLES = ["oe_job_run"]


async def seed(world: World) -> None:
    jobs = [
        ("onboarding.load_cwicr", "success", "ann", ', "db_id": "DE_BERLIN"',
         '{"imported": 10, "total_items": 10, "text_language": "de"}', None),
        ("onboarding.install_demo", "success", "ann", ', "db_id": "", "demo_id": "house"', '{"failed": 2}', None),
        ("onboarding.load_cwicr", "failed", "ann", "", "{}", '{"message": "kein Platz"}'),
        ("onboarding.install_demo", "success", "ann", "", '{"skipped": true, "reason": "schon da"}', None),
        ("onboarding.load_cwicr", "started", "lead", "", '{"progress_message": "half"}', None),
        ("other.kind", "success", "ann", "", "{}", None),
    ]  # fmt: skip
    for at, (kind, status, who, arg, result, error) in enumerate(jobs):
        start = datetime(2026, 3, 1, tzinfo=UTC) + timedelta(minutes=at)
        await world.add(
            "oe_job_run", id=ID.format(at), kind=kind, status=status, progress_percent=50 if at == 4 else 100,
            payload_jsonb=f'{{"owner_user_id": "{world.people[who]}"{arg}}}', result_jsonb=result, error_jsonb=error,
            retry_count=0, created_at=start, completed_at=None if at == 4 else start + timedelta(seconds=9),
        )  # fmt: skip


EMPTY = [Case("no jobs", API, check=lambda body: body == {"jobs": []})]

CASES = [
    Case("my jobs", API, check=lambda body: len(body["jobs"]) == 4),
    Case("jobs of another", API, who="lead", check=lambda body: body["jobs"][0]["outcome"] is None),
    Case("one job", ONE, check=lambda body: body["outcome"] == "completed"),
    Case("a job of another", f"{API}{ID.format(4)}", expect=404),
    Case("without a sign-in", API, who=None, expect=401),
]

BASE = {API + "{job_id}": ONE}

STATUS = "/api/v1/onboarding/status"
NONE_OF_THEM = {"ids": ["7c2e0000-0000-4000-8042-000000000001"]}

BODY = {f"POST {STATUS}": {"ids": []}}

CASES += [
    Case("status of nothing", STATUS, method="POST", body={}, leaves={}),
    Case("status of an unknown job", STATUS, method="POST", body=NONE_OF_THEM, leaves={}),
    Case("status of another spelling", STATUS, method="POST", body={"ids": ["x"]}, leaves={}, by="python"),
]
