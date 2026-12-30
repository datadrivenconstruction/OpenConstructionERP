"""Pipelines: the saved pipelines, who may open one, and their runs with what each node gave."""

from datetime import UTC, datetime, timedelta
from typing import Any

from kit import UNKNOWN, Case, Reader, World

TABLES = ["oe_pipeline_node_state", "oe_pipeline_run", "oe_job_run", "oe_pipeline"]
LIST = "/api/v1/pipelines/"
START = datetime(2026, 1, 1, tzinfo=UTC)
ONE, RUNS, RUN = LIST + "{pipeline_id}", LIST + "{pipeline_id}/runs/", LIST + "runs/{run_id}"
MINE = LIST + "{pipe_mine}"
BASE = {ONE: MINE, RUNS: MINE + "/runs/", RUN: LIST + "runs/{pipe_run}"}
#: The author, and ben because the project of the pipeline is his.
READERS = dict.fromkeys(BASE, Reader(("ann", "ben")))


async def seed(world: World) -> None:
    async def pipeline(i: int, author: str, project: str | None, graph: str) -> str:
        return await world.add(
            "oe_pipeline",
            name=f"Ablauf {i} – Prüfung",
            description="Mengen → LV" if i == 1 else None,
            project_id=world.projects[project] if project else None,
            created_by=world.people[author],
            graph=graph,
            policy='{"retries": 2}',
            is_published=i == 1,
            updated_at=START + timedelta(hours=i, microseconds=i * 1000),
        )

    mine = await pipeline(1, "ann", "shared", '{"nodes": [{"id": "a"}, {"id": "b"}], "edges": [], "zoom": 1.5}')
    free = await pipeline(2, "ann", None, "{}")
    theirs = await pipeline(3, "ben", "shared", '{"nodes": null}')
    world.objects.update(pipe_mine=mine, pipe_free=free, pipe_theirs=theirs)

    async def run(of: str, at: int, trigger: str, **job: Any) -> str:
        done = await world.fill("oe_job_run", kind="pipeline", **job) if job else None
        return await world.add(
            "oe_pipeline_run",
            pipeline_id=of,
            job_run_id=done,
            graph_snapshot="{}",
            trigger=trigger,
            created_at=START + timedelta(minutes=at),
        )

    first = await run(
        mine,
        1,
        '{"type": "manual", "actor_id": null}',
        status="success",
        progress_percent=100,
        started_at=START + timedelta(seconds=5),
        completed_at=START + timedelta(seconds=9, microseconds=120),
    )
    broken = await run(
        mine, 3, "{}", status="failed", progress_percent=40, started_at=START, error_jsonb='{"message": "Größe fehlt"}'
    )
    waiting = await run(mine, 2, "{}")
    odd = await run(mine, 0, "{}", status="failed", error_jsonb='{"message": {"text": "x"}}')
    foreign = await run(theirs, 1, "{}", status="queued", error_jsonb='{"type": "x"}')
    world.objects.update(
        pipe_run=first, pipe_broken=broken, pipe_waiting=waiting, pipe_odd=odd, pipe_foreign_run=foreign
    )
    for i, (node, status, output, error, begun) in enumerate(
        [
            ("b", "success", '{"rows": [1, 2.5], "Name": "Wände"}', None, 2),
            ("a", "success", "{}", None, 1),
            ("c", "pending", "{}", None, None),
            ("d", "failed", "{}", "kein Preis", 3),
        ]
    ):
        await world.add(
            "oe_pipeline_node_state",
            run_id=first,
            node_id=node,
            node_type="boq.read",
            status=status,
            inputs="{}",
            output=output,
            error=error,
            took_ms=i * 10 if begun else None,
            started_at=START + timedelta(seconds=begun) if begun else None,
            finished_at=START + timedelta(seconds=begun, microseconds=500) if begun else None,
        )


RUN_OF = LIST + "runs/{{{}}}"
STATES = ("failed", "pending", "success", "failed")

#: Nothing here can be asked before there are rows to name.
EMPTY: list[Case] = []

CASES = [
    Case("my pipelines", LIST, check=lambda body: [p["node_count"] for p in body] == [0, 2]),
    Case("of one project", LIST + "?project_id={shared}", check=lambda body: len(body) == 1),
    Case("every pipeline", LIST, who="admin", check=lambda body: len(body) == 3),
    Case("none of my own", LIST, who="stranger", check=lambda body: body == []),
    Case("no project id", LIST + "?project_id=nothing", expect=404, by="python"),
    Case("mine", MINE, check=lambda body: body["graph"]["zoom"] == 1.5 and body["policy"] == {"retries": 2}),
    Case("mine, no project", LIST + "{pipe_free}", check=lambda body: body["project_id"] is None),
    Case("mine, the owner of the project", MINE, who="ben"),
    Case("of a colleague, a member of the project", LIST + "{pipe_theirs}", expect=403, by="python"),
    Case("of a colleague, administrator", LIST + "{pipe_theirs}", who="admin"),
    Case("no project, not the author", LIST + "{pipe_free}", who="ben", expect=403, by="python"),
    Case("someone outside the project", MINE, who="stranger", expect=403, by="python"),
    Case("no such pipeline", LIST + UNKNOWN, expect=404, by="python"),
    Case("no pipeline id", LIST + "nothing", expect=404, by="python"),
    Case("the node types without a slash", LIST + "node-types", expect=0, by="python"),
    Case("runs", MINE + "/runs/", check=lambda body: [r["status"] for r in body] == [*STATES]),
    Case("runs, none", LIST + "{pipe_free}/runs/", check=lambda body: body == []),
    Case("runs of a colleague", LIST + "{pipe_theirs}/runs/", expect=403, by="python"),
    Case("runs, someone outside", MINE + "/runs/", who="stranger", expect=403, by="python"),
    Case("runs of no pipeline", LIST + UNKNOWN + "/runs/", expect=404, by="python"),
    Case("a run", RUN_OF.format("pipe_run"), check=lambda body: [n["node_id"] for n in body["nodes"]] == [*"abdc"]),
    Case("a run that failed", RUN_OF.format("pipe_broken"), check=lambda body: body["error"] == "Größe fehlt"),
    Case("a run without a job", RUN_OF.format("pipe_waiting"), check=lambda body: body["status"] == "pending"),
    Case("a run with an odd error", RUN_OF.format("pipe_odd"), expect=0, by="python"),
    Case("a run of a colleague", RUN_OF.format("pipe_foreign_run"), expect=403, by="python"),
    Case("a run of a colleague, its owner", RUN_OF.format("pipe_foreign_run"), who="ben"),
    Case("a run, someone outside", RUN_OF.format("pipe_run"), who="stranger", expect=403, by="python"),
    Case("no such run", LIST + "runs/" + UNKNOWN, expect=404, by="python"),
]


_GONE = {"DELETE oe_pipeline": 1}


def _drop(name: str, path: str, expect: int = 204, **how: Any) -> Case:
    return Case(name, path, method="DELETE", expect=expect, **how)


CASES += [
    _drop("delete a pipeline with runs", MINE),
    _drop("delete a pipeline of no project", LIST + "{pipe_free}", leaves=_GONE),
    _drop("delete twice", LIST + "{pipe_free}", again=404),
    _drop("the owner of the project deletes another's", LIST + "{pipe_mine}", who="ben"),
    _drop("delete somebody else's", LIST + "{pipe_free}", 404, who="ben", leaves={}, by="python"),
    _drop("delete no pipeline", LIST + UNKNOWN, 404, leaves={}, by="python"),
    _drop("delete, no sign-in", LIST + "{pipe_free}", 401, who=None),
]
