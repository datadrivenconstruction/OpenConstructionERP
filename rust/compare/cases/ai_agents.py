"""AI agents: run history and what the runs say, the caller's own agents, drafts and feedback counts."""

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import shipped
from kit import UNKNOWN, Case, Reader, World

TABLES = [
    "oe_ai_agents_step",
    "oe_ai_agents_draft",
    "oe_ai_agents_run",
    "oe_ai_agents_custom",
    "oe_ai_feedback",
    "oe_ai_agents_project_setting",
    "oe_ai_agents_project_guard",
]
ROOT = "/api/v1/ai-agents/"
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)


def at(minutes: int, microsecond: int = 0) -> datetime:
    return START + timedelta(minutes=minutes, microseconds=microsecond)


def automation(*triggers: str) -> str:
    return json.dumps(
        {"cron": "0 9 * * *", "schedule_enabled": False, "triggers": triggers, "allowed_tools": ["a"]}
    )


async def triggered(world: World, *triggers: str) -> None:
    sql = "UPDATE oe_ai_agents_custom SET automation = $2::text::json WHERE id = $1"
    await world.db.execute(sql, world.objects["agent_id"], automation(*triggers))


async def arrive(world: World) -> None:
    """Started by a new question only here: in the cases of other modules it would run at any moment."""
    await triggered(world, "rfi_created")


async def leave(world: World) -> None:
    await triggered(world)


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
        automation=automation(),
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

    # What a review changes: one pending draft in every project a project case opens.
    for where in ("own", "shared", "company", "foreign", "archived"):
        world.objects[f"draft_id_{where}"] = await world.add(
            "oe_ai_agents_draft",
            project_id=world.projects[where],
            agent_name="rfi_drafter",
            draft_kind="rfi",
            title=f"Prüfen {where}",
            payload=json.dumps({"subject": "Decke", "keep": [1, 2.5]}),
            confidence=0.5,
            sources="[]",
            status="pending",
            created_by=ann,
            created_at=at(-100),
        )
    world.objects["draft_id_unknown"] = UNKNOWN
    await configured(world)
    await run(60, agent_name="document_controller", project_id=world.projects["own"], user_id=world.people["manager"])
    # A kind nobody applies, so that Python accepts it "with apply" without creating a record.
    world.objects["draft_id_note"] = await world.add(
        "oe_ai_agents_draft",
        project_id=project,
        agent_name="rfi_drafter",
        draft_kind="note",
        title="Notiz",
        payload="{}",
        confidence=0.0,
        sources="[]",
        status="pending",
        created_by=ann,
        created_at=at(-101),
    )


async def configured(world: World) -> None:
    """Two projects with settings and drafts that wait: short of their limit, past it, and one of no agent."""
    mine, own, ann = world.projects["mine"], world.projects["own"], world.people["ann"]
    for project, agent, enabled, config in (
        (mine, "rfi_drafter", True, {"extra": "ä", "review_after_days": 30}),
        (mine, "clause_reviewer", False, {"review_after_days": 0, "checklist": []}),
        (mine, "document_controller", True, {}),
        (mine, "gone", True, {"a": 1}),
        (own, "rfi_drafter", True, {"review_after_days": "3"}),
    ):
        await world.add(
            "oe_ai_agents_project_setting",
            project_id=project,
            agent_name=agent,
            enabled=enabled,
            config=json.dumps(config),
            max_tokens_per_run=12_000,
        )
    await world.add("oe_ai_agents_project_guard", project_id=mine, halted=True, reason="Prüfung läuft", set_by=ann)
    now = datetime.now(UTC)
    for n, (agent, days, status) in enumerate(
        (
            ("rfi_drafter", 29.9, "pending"),
            ("rfi_drafter", 30.1, "pending"),
            ("clause_reviewer", 7.1, "pending"),
            ("clause_reviewer", 6.9, "pending"),
            ("document_controller", 3.5, "pending"),
            ("daily_reporter", 9.5, "accepted"),
            ("gone", 90, "pending"),
        )
    ):
        await world.add(
            "oe_ai_agents_draft",
            project_id=mine,
            agent_name=agent,
            draft_kind="rfi",
            title=f"Entwurf {{{n}}}",
            payload="{}",
            confidence=0.5,
            sources="[]",
            status=status,
            created_by=ann,
            created_at=now - timedelta(days=days),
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
CATALOGUE = "catalogue/projects/{shared}"
LISTS = (
    "runs/",
    "runs/automated",
    "custom/",
    "feedback/summary",
    "accuracy/",
    INSIGHTS,
    DRAFTS,
    HISTORY,
    CATALOGUE,
    CATALOGUE + "/validation",
)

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


def agents_of_mine(body) -> bool:
    agents = {agent["name"]: agent for agent in body["agents"]}
    return (
        body["halted"]
        and len(agents) == 5
        and agents["rfi_drafter"]["config"] == {"review_after_days": 30, "extra": "ä"}
        and agents["clause_reviewer"]["config"]["checklist"] == []
        and not agents["daily_reporter"]["enabled"]
    )


WAITING = "catalogue/projects/{mine}/validation"
CASES += [
    case("agents of a project with settings", "catalogue/projects/{mine}", check=agents_of_mine),
    case("agents of a foreign project", "catalogue/projects/{foreign}", 404),
    *(
        case(
            f"drafts that wait{query}",
            WAITING + query,
            check=lambda body: body["checked"] == 5 and len(body["findings"]) == 3,
        )
        for query in ("", "?locale=de", "?locale=fr")
    ),
    case("drafts that wait, the header says nothing", WAITING, headers={"Accept-Language": "de"}),
    case("drafts that wait, unknown language", WAITING + "?locale=xx", by="python"),
    case("drafts that wait, no language", WAITING + "?locale=", by="python"),
    case("drafts that wait, a limit as text", "catalogue/projects/{own}/validation", who="lead"),
    case("drafts that wait in a foreign project", "catalogue/projects/{foreign}/validation", 404),
    refused(WAITING + "?locale=" + "e" * 13),
    case(
        "history of an agent of another module",
        "catalogue/projects/{own}/runs",
        who="lead",
        check=lambda body: [row["agent_name"] for row in body["items"]] == ["document_controller"],
    ),
]


AGENT = "custom/{agent_id}"
BARE = "custom/{agent_id_bare}"
OUTCOME = "runs/{run_id}/outcome"
REVIEW = "catalogue/projects/{project_id}/drafts/{draft_id}/review"
ONE = "catalogue/projects/{shared}/drafts/{draft_id_shared}/review"
NEW = {"display_name": "Neuer Helfer", "system_prompt": "Du prüfst Angebote."}
FULL = {
    "display_name": "  Helfer für Ausschreibungen  ",
    "tagline": " kurz ",
    "description": "lang",
    "category": " Estimating ",
    "icon": "",
    "example_prompts": ["  eins ", "", "   ", "zwei"],
    "system_prompt": "  Du hilfst.  ",
    "guided": None,
}
SAME = {
    "display_name": "Helfer 2",
    "system_prompt": "Du hilfst bei Angeboten.",
    "category": "general",
    "icon": "sparkles",
}
GERMAN = {"Accept-Language": "de"}
CREATE, ALTER = "INSERT oe_ai_agents_custom", "UPDATE oe_ai_agents_custom"
RUN, REVIEWED, SAID = "UPDATE oe_ai_agents_run", "UPDATE oe_ai_agents_draft", "INSERT oe_ai_feedback"


def write(method: str, name: str, path: str, body: object = None, expect: int = 200, *, rows: tuple = (), **how):
    return case(name, path, expect, method=method, body=body, leaves=dict.fromkeys(rows, 1), **how)


def times(made: Case, changes: dict[str, int]) -> Case:
    return replace(made, leaves=changes)


def refusal(method: str, name: str, path: str, body: object, expect: int, **how) -> list[Case]:
    """A refusal Python words, in two languages. Rust words the one of a role itself."""
    how = {"by": "python"} | how
    german = {"headers": GERMAN} | ({"by": "rust"} if expect == 403 else {})
    return [
        write(method, name, path, body, expect, **how),
        write(method, f"{name}, German", path, body, expect, **how | german),
    ]


WRITES = [
    write("POST", "new agent", "custom/", NEW, 201, rows=(CREATE,)),
    write("POST", "new agent, every field", "custom/", FULL, 201, rows=(CREATE,)),
    write("POST", "new agent, unknown category", "custom/", NEW | {"category": "fun"}, 201, rows=(CREATE,)),
    write(
        "POST", "new agent, guided", "custom/", NEW | {"guided": {"goal": "Prüfen"}}, 201, by="python", rows=(CREATE,)
    ),
    times(write("POST", "new agent, twice", "custom/", NEW, 201, again=201), {CREATE: 2}),
    times(write("POST", "new agents at once", "custom/", NEW, 201, together=3), {CREATE: 3}),
    *refusal("POST", "new agent without a prompt", "custom/", {"display_name": "Leer"}, 422),
    *refusal("POST", "new agent, short name", "custom/", NEW | {"display_name": " x "}, 422),
    *refusal("POST", "new agent, seven examples", "custom/", NEW | {"example_prompts": ["a"] * 7}, 422),
    *refusal("POST", "new agent as viewer", "custom/", NEW, 403, who="viewer"),
    write("PUT", "change an agent", AGENT, FULL, rows=(ALTER,)),
    write("PUT", "change to the same values", BARE, SAME),
    write("PUT", "change an agent twice", AGENT, FULL, again=200, rows=(ALTER,)),
    write("PUT", "change an agent at once", AGENT, FULL, together=3, rows=(ALTER,)),
    write("PUT", "change to a guided agent", AGENT, NEW | {"guided": {"goal": "Prüfen"}}, by="python", rows=(ALTER,)),
    *refusal("PUT", "change to no prompt", AGENT, {"display_name": "Leer"}, 422),
    *refusal("PUT", "change the agent of another", "custom/{agent_id_of_ben}", NEW, 404),
    *refusal("PUT", "change an agent as admin", AGENT, NEW, 404, who="admin"),
    *refusal("PUT", "change an unknown agent", f"custom/{UNKNOWN}", NEW, 404),
    write("DELETE", "remove an agent", BARE, expect=204, rows=("DELETE oe_ai_agents_custom",)),
    write("DELETE", "remove an agent twice", BARE, expect=204, again=404, rows=("DELETE oe_ai_agents_custom",)),
    write(
        "DELETE",
        "remove an agent at once",
        BARE,
        expect=204,
        together=3,
        statuses=(204, 404),
        rows=("DELETE oe_ai_agents_custom",),
    ),
    *refusal("DELETE", "remove the agent of another", "custom/{agent_id_of_ben}", None, 404),
    *refusal("DELETE", "remove an agent as viewer", AGENT, None, 403, who="viewer"),
    write("DELETE", "remove a schedule", f"{AGENT}/schedule", expect=204, rows=(ALTER,)),
    write("DELETE", "remove a blank schedule", f"{BARE}/schedule", expect=204, rows=(ALTER,)),
    times(write("DELETE", "remove a schedule twice", f"{AGENT}/schedule", expect=204, again=204), {ALTER: 2}),
    write("DELETE", "remove a schedule at once", f"{AGENT}/schedule", expect=204, together=3, rows=(ALTER,)),
    *refusal("DELETE", "remove the schedule of another", "custom/{agent_id_of_ben}/schedule", None, 404),
    write("POST", "outcome of a scored run", OUTCOME, {"correct": True, "note": "passt"}, rows=(RUN,)),
    write("POST", "outcome without a note", OUTCOME, {"correct": False, "note": ""}, rows=(RUN,)),
    times(write("POST", "outcome twice", OUTCOME, {"correct": True}, again=200), {RUN: 2}),
    write("POST", "outcomes at once", OUTCOME, {"correct": True}, together=3, rows=(RUN,)),
    *refusal("POST", "outcome of the run of another", "runs/{run_id_of_ben}/outcome", {"correct": True}, 404),
    *refusal("POST", "outcome of an unknown run", f"runs/{UNKNOWN}/outcome", {"correct": True}, 404),
    *refusal("POST", "outcome without a verdict", OUTCOME, {}, 422),
    write(
        "POST",
        "feedback",
        "feedback",
        {"surface": " advisor ", "correct": True, "ref": "  ", "note": " gut "},
        201,
        rows=(SAID,),
    ),
    write(
        "POST",
        "feedback of a shared project",
        "feedback",
        {"surface": "ai_estimator", "correct": False, "project_id": "{shared}", "ref": "r-1"},
        201,
        rows=(SAID,),
    ),
    write(
        "POST",
        "feedback of a foreign project",
        "feedback",
        {"surface": "x", "correct": True, "project_id": "{foreign}"},
        404,
        who="stranger",
    ),
    write(
        "POST",
        "feedback of an unknown project",
        "feedback",
        {"surface": "x", "correct": True, "project_id": UNKNOWN},
        404,
    ),
    times(write("POST", "feedback twice", "feedback", {"surface": "x", "correct": True}, 201, again=201), {SAID: 2}),
    times(write("POST", "feedback at once", "feedback", {"surface": "x", "correct": True}, 201, together=3), {SAID: 3}),
    *refusal("POST", "feedback without a surface", "feedback", {"surface": "", "correct": True}, 422),
    *refusal("POST", "feedback as viewer", "feedback", {"surface": "x", "correct": True}, 403, who="viewer"),
    write("POST", "accept a draft", ONE, {"decision": "accepted", "note": "gut"}, rows=(REVIEWED,)),
    write(
        "POST",
        "reject with edits",
        ONE,
        {"decision": "rejected", "edits": {"subject": "Boden", "more": None}},
        rows=(REVIEWED,),
    ),
    write("POST", "reject, applied", ONE, {"decision": "rejected", "apply": True, "edits": {}}, rows=(REVIEWED,)),
    write(
        "POST",
        "accept and apply",
        "catalogue/projects/{shared}/drafts/{draft_id_note}/review",
        {"decision": "accepted", "apply": True},
        by="python",
        rows=(REVIEWED,),
    ),
    write("POST", "review twice", ONE, {"decision": "accepted"}, again=409, rows=(REVIEWED,)),
    write("POST", "reviews at once", ONE, {"decision": "accepted"}, together=3, statuses=(200, 409), rows=(REVIEWED,)),
    *refusal(
        "POST",
        "review an unknown draft",
        f"catalogue/projects/{{shared}}/drafts/{UNKNOWN}/review",
        {"decision": "accepted"},
        404,
    ),
    *refusal(
        "POST",
        "review a draft of another project",
        "catalogue/projects/{shared}/drafts/{draft_id_own}/review",
        {"decision": "accepted"},
        404,
    ),
    *refusal("POST", "review without a decision", ONE, {"decision": "later"}, 422),
]
CASES += WRITES

BODY = {
    f"POST {ROOT}custom/": NEW,
    f"PUT {ROOT}{AGENT}": NEW,
    f"POST {ROOT}{OUTCOME}": {"correct": True},
    f"POST {ROOT}feedback": {"surface": "advisor", "correct": True},
    f"POST {ROOT}{REVIEW}": {"decision": "accepted"},
}
RECORDS = {f"POST {ROOT}{REVIEW}": True}
OWNED = {
    f"PUT {ROOT}{AGENT}": AGENT,
    f"DELETE {ROOT}{AGENT}": AGENT,
    f"DELETE {ROOT}{AGENT}/schedule": f"{AGENT}/schedule",
    f"POST {ROOT}{OUTCOME}": OUTCOME,
}
BASE |= {route: ROOT + path for route, path in OWNED.items()}
READERS = dict.fromkeys(OWNED, Reader(("ann",), refused=404, admin=False))
