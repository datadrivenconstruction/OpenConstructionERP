"""AI agents: run history and what the runs say, the caller's own agents, drafts and feedback counts."""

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

    await said(world, run)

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


KIND = "boq_position_proposal"
WALL = {"kind": KIND, "description": " Wand ", "unit": "m2", "qty": 2.5, "unit_rate": "10.10", "currency": "eur"}


async def said(world: World, run) -> None:
    """Runs with an outcome for the scoreboard, a card for the dashboard and lines for a bill."""
    ben, mine = world.people["ben"], world.projects["mine"]
    for n, (agent, confidence, right) in enumerate(
        (
            ("scorer", 0.7, True),
            ("scorer", 0.1, False),
            ("scorer", "0.35", True),
            ("scorer", 1.7, False),
            ("scorer", 1, True),
            ("scorer", "sicher", True),
            ("scorer", 0.5, None),
            ("other_scorer", 0.95, False),
        ),
        10,
    ):
        trust = {"confidence": confidence, "actual_outcome": right}
        await run(n, agent_name=agent, trust=json.dumps(trust), project_id=mine if n < 13 else None)
    await run(
        20,
        user_id=world.people["clerk"],
        trigger_source="sample",
        trust=json.dumps({"confidence": 1, "actual_outcome": True}),
    )
    for n, output in enumerate(
        (
            '{"title": "Lücke im LV", "summary": "Pos. 3 fehlt", "confidence": 85, "severity": "high"}',
            '{"headline": "Nur Kopf", "confidence": "0.4"}',
            "\n  Erste Zeile \nzweite",
            "x" * 201,
            "   ",
            "{kaputt",
        ),
        30,
    ):
        await run(n, agent_name="boq_generator-v2", project_id=mine, final_output=output)
    await run(40, project_id=mine, user_id=ben, final_output="Von Ben")
    steps = await run(50, final_output="{}")
    for order, (role, content) in enumerate(
        (
            ("observation", WALL),
            ("observation", {**WALL, "description": "WAND", "unit": "M2"}),
            ("thought", {**WALL, "description": "nur gedacht"}),
            ("observation", {"kind": KIND, "description": "Tür", "unit": "Stk", "quantity": "3", "total": "99.90"}),
            ("observation", {"kind": KIND, "description": "ohne Einheit"}),
            ("observation", {"kind": "other", "description": "a", "unit": "b"}),
        )
    ):
        await world.add(
            "oe_ai_agents_step", run_id=steps, step_idx=order, role=role, content=json.dumps(content), token_count=0
        )
    listed = [{"description": "Estrich", "unit": "m2", "qty": 12, "rate": 20, "currency": "CHF"}, WALL, 5]
    answer = await run(51, final_output=json.dumps({"items": listed}))
    world.objects.update(run_id_steps=steps, run_id_answer=answer)


def case(name: str, path: str, expect: int = 200, **how) -> Case:
    return Case(name, ROOT + path, expect=expect, **how)


def refused(path: str) -> Case:
    return case(f"refused {path}", path, 422, by="python")


DRAFTS = "catalogue/projects/{shared}/drafts"
HISTORY = "catalogue/projects/{shared}/runs"
INSIGHTS = "insights?project_id={shared}"
LISTS = ("runs/", "runs/automated", "custom/", "feedback/summary", "accuracy/", INSIGHTS, DRAFTS, HISTORY)

# A row of this module has one reader, so no address of a single row answers every person and role
# alike. The general cases use the lists instead, and who may read a row is spelled out below.
BASE = {
    ROOT + "runs/{run_id}": ROOT + "runs/",
    ROOT + "runs/{run_id}/proposals": ROOT + "runs/",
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
    case("scores of a project", "accuracy/?project_id={mine}", check=lambda body: body["scores"][0]["count"] == 3),
    case("scores of an agent", "accuracy/?agent_name=other_scorer", check=lambda body: len(body["scores"]) == 1),
    case("scores of a nameless agent", "accuracy/?agent_name=", check=lambda body: len(body["scores"]) == 2),
    case("scores of nobody", "accuracy/?agent_name=x", check=lambda body: body["scores"] == []),
    case("scores with a sample run", "accuracy/", who="clerk", by="python"),
    case("scores of a stranger", "accuracy/", who="stranger", check=lambda body: body["scores"] == []),
    case("cards, two", "insights?project_id={mine}", check=lambda body: len(body) == 2),
    case("cards, all", "insights?project_id={mine}&limit=50", check=lambda body: len(body) == 5),
    case("cards of ben", "insights?project_id={mine}", who="ben", check=lambda body: len(body) == 1),
    case("cards of a stranger", "insights?project_id={mine}", who="stranger", check=lambda body: body == []),
    case("proposals of the steps", "runs/{run_id_steps}/proposals", check=lambda body: body["count"] == 2),
    case(
        "proposals of the answer",
        "runs/{run_id_answer}/proposals",
        check=lambda body: body["currencies"] == ["CHF", "EUR"] and body["mixed_currency"],
    ),
    case("no proposals", "runs/{run_id}/proposals", check=lambda body: body["count"] == 0),
    case("proposals of someone else", "runs/{run_id_of_ben}/proposals", 404, by="python"),
    case("proposals of no run", f"runs/{UNKNOWN}/proposals", 404, by="python"),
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
        for path in ("runs/{run_id}", "runs/{run_id}/proposals", "custom/{agent_id}", "custom/{agent_id}/schedule")
        for who in ("ben", "viewer", "admin")
    ),
    *(
        case(f"{path} without a token", path, 401, who=None)
        for path in ("runs/{run_id}", "runs/{run_id}/proposals", "custom/{agent_id}", "custom/{agent_id}/schedule")
    ),
    *(refused(path) for path in ("runs/?limit=0", "runs/?limit=201", "runs/automated?limit=x")),
    *(refused(path) for path in ("insights", INSIGHTS + "&limit=51", "accuracy/?project_id=x")),
    *(refused(path) for path in (DRAFTS + "?limit=501", HISTORY + "?offset=-1")),
]
CASES += shipped.cases("/api/v1/ai-agents/triggers/")
