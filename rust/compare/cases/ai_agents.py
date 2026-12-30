"""AI agents: run history, the caller's own agents, drafts waiting for review and feedback counts."""

import json
from datetime import UTC, datetime, timedelta

import shipped
from kit import UNKNOWN, Case, World

TABLES = [
    "oe_ai_agents_step",
    "oe_ai_agents_draft",
    "oe_ai_agents_run",
    "oe_ai_agents_custom",
    "oe_ai_feedback",
]
ROOT = "/api/v1/ai-agents/"
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)


def at(minutes: int, microsecond: int = 0) -> datetime:
    return START + timedelta(minutes=minutes, microseconds=microsecond)


async def seed(world: World) -> None:
    project = world.projects["shared"]
    ann, ben = world.people["ann"], world.people["ben"]

    async def run(n: int, **values):
        row = {
            "agent_name": "rfi_drafter",
            "user_id": ann,
            "project_id": project,
            "status": "completed",
            "user_input": f"Frage {n}: Trockenbau?",
            "iterations": n,
            "total_tokens": n * 100,
            "created_at": at(n),
            "updated_at": at(n, 500),
            **values,
        }
        return await world.add("oe_ai_agents_run", **row)

    full = await run(
        1,
        final_output="Antwort mit Umlauten äöü",
        started_at="2026-05-06T07:08:09",
        trust=json.dumps({"confidence": 0.75, "rationale": "ok", "sources": []}),
    )
    await run(2, status="failed", failure_reason="no_llm", project_id=None)
    await run(3, agent_name="boq_helper", trigger_source="schedule")
    await run(4, trigger_source="event:rfi_created", status="skipped")
    world.objects["run_id"] = full
    world.objects["run_id_of_ben"] = await run(5, user_id=ben)
    for idx, role, content in (
        (1, "answer", {"text": "Fertig", "score": 12.5}),
        (0, "thought", "Ich prüfe die Pläne"),
        (2, "observation", [1, None, {"a": []}]),
    ):
        await world.add(
            "oe_ai_agents_step", run_id=full, step_idx=idx, role=role, content=json.dumps(content), token_count=idx * 7
        )

    async def custom(n: int, user: str = ann, **values):
        row = {
            "user_id": user,
            "display_name": f"Helfer {n}",
            "tagline": "",
            "description": "",
            "system_prompt": "Du hilfst bei Angeboten.",
            "category": "general",
            "icon": "sparkles",
            "example_prompts": "[]",
            "created_at": at(n),
            **values,
        }
        return await world.add("oe_ai_agents_custom", **row)

    world.objects["agent_id"] = await custom(
        1,
        category="",
        icon="",
        example_prompts=json.dumps(["Schreibe ein Anschreiben"]),
        guided=json.dumps({"goal": "  Angebote prüfen  ", "role": "Kalkulator", "extra": 1}),
        automation=json.dumps(
            {"cron": "0 9 * * *", "schedule_enabled": False, "triggers": ["rfi_created"], "allowed_tools": ["a"]}
        ),
    )
    world.objects["agent_id_bare"] = await custom(2, guided="null", automation=json.dumps({"cron": "  "}))
    world.objects["agent_id_of_ben"] = await custom(3, user=ben)

    for n, status in enumerate(("pending", "accepted", "pending"), 1):
        await world.add(
            "oe_ai_agents_draft",
            project_id=project,
            run_id=full if n == 1 else None,
            agent_name="rfi_drafter",
            draft_kind="rfi",
            title=f"Entwurf {n}",
            payload=json.dumps({"subject": "Wände", "count": n}),
            confidence=0.8 if n == 1 else 0.0,
            sources=json.dumps([{"sheet": "A-101"}]) if n == 1 else "[]",
            status=status,
            created_by=ann,
            created_at=at(n),
        )

    for user, surface, correct in (
        (ann, "advisor", True),
        (ann, "advisor", False),
        (ann, "advisor", True),
        (ann, "Estimator", True),
        (ann, "match_elements", False),
        (ben, "advisor", False),
    ):
        await world.add(
            "oe_ai_feedback",
            user_id=user,
            surface=surface,
            correct=correct,
            project_id=project if surface == "advisor" else None,
        )


def case(name: str, path: str, expect: int = 200, **how) -> Case:
    return Case(name, ROOT + path, expect=expect, **how)


def refused(path: str) -> Case:
    return case(f"refused {path}", path, 422, by="python")


DRAFTS = "catalogue/projects/{shared}/drafts"
HISTORY = "catalogue/projects/{shared}/runs"
LISTS = ("runs/", "runs/automated", "custom/", "feedback/summary", DRAFTS, HISTORY)

# A row of this module has one reader, so no address of a single row answers every person and role
# alike. The general cases use the lists instead, and who may read a row is spelled out below.
BASE = {
    ROOT + "runs/{run_id}": ROOT + "runs/",
    ROOT + "custom/{agent_id}": ROOT + "custom/",
    ROOT + "custom/{agent_id}/schedule": ROOT + "custom/",
}
EMPTY = [case(f"nothing yet, {path}", path) for path in LISTS]
CASES = [
    *(case(path, path) for path in LISTS),
    case("runs of a project", "runs/?project_id={shared}&limit=2"),
    case("automated, one", "runs/automated?limit=1"),
    case("runs of ben", "runs/", who="ben"),
    case("one run", "runs/{run_id}"),
    case("run of someone else", "runs/{run_id_of_ben}", 404, by="python"),
    case("unknown run", f"runs/{UNKNOWN}", 404, by="python"),
    case("one agent", "custom/{agent_id}"),
    case("one bare agent", "custom/{agent_id_bare}"),
    case("schedule", "custom/{agent_id}/schedule"),
    case("schedule of a bare agent", "custom/{agent_id_bare}/schedule"),
    case("agent of someone else", "custom/{agent_id_of_ben}", 404, by="python"),
    case("schedule of someone else", "custom/{agent_id_of_ben}/schedule", 404, by="python"),
    case("drafts, pending, second", DRAFTS + "?status=pending&limit=1&offset=1"),
    case("drafts, any status", DRAFTS + "?status="),
    case("drafts, unknown status", DRAFTS + "?status=none"),
    case("history, paged", HISTORY + "?limit=2&offset=1"),
    case("feedback of a project", "feedback/summary?project_id={shared}"),
    case("feedback of a surface", "feedback/summary?surface=%20advisor%20"),
    case("ben reads their own run", "runs/{run_id_of_ben}", who="ben"),
    case("ben reads their own agent", "custom/{agent_id_of_ben}", who="ben"),
    *(
        case(f"{path} of another, {who}", path, 404, who=who, by="python")
        for path in ("runs/{run_id}", "custom/{agent_id}", "custom/{agent_id}/schedule")
        for who in ("ben", "viewer", "admin")
    ),
    *(
        case(f"{path} without a token", path, 401, who=None)
        for path in ("runs/{run_id}", "custom/{agent_id}", "custom/{agent_id}/schedule")
    ),
    *(refused(path) for path in ("runs/?limit=0", "runs/?limit=201", "runs/automated?limit=x")),
    *(refused(path) for path in (DRAFTS + "?limit=501", HISTORY + "?offset=-1")),
]
CASES += shipped.cases("/api/v1/ai-agents/triggers/")
