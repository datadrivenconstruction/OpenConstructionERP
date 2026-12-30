"""Clash detection: runs, the clashes of a run and the issues of a project."""

import json
from datetime import UTC, date, datetime, timedelta
from typing import Any

from kit import Case, World

RESULT, ISSUE, RUN = TABLES = ["oe_clash_result", "oe_clash_issue", "oe_clash_run"]
ROOT = "/api/v1/clash/"
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
ID = "7c2e0000-0000-4000-8008-00000000000{}"
FULL, EMPTY_RUN, FOREIGN = (ID.format(i) for i in range(3))
UNKNOWN = ID.format(9)
RUNS = ROOT + "projects/{shared}/runs/"
ISSUES = ROOT + "issues?project_id={shared}"


def results_of(run: str, project: str = "{shared}") -> str:
    return f"{ROOT}projects/{project}/runs/{run}/results"


RESULTS = results_of(FULL)


async def seed(world: World) -> None:
    async def run(at: int, project: str = "shared", **values: Any) -> None:
        row = {
            "project_id": world.projects[project],
            "name": f"run {at}",
            "model_ids": "[]",
            "clash_type": "both",
            "ignore_same_model": False,
            "tolerance_m": 0.01,
            "clearance_m": 0.0,
            "mode": "cross_discipline",
            "status": "completed",
            "element_count": 0,
            "total_clashes": 0,
            "summary": "{}",
            "rules": "[]",
            "spatial_grid_mm": 500,
            "created_by": world.people["ben"],
            "created_at": START + timedelta(minutes=at, microseconds=at % 3 * 1200),
            **values,
        }
        await world.add(RUN, **row)

    await run(
        1,
        id=FULL,
        name="Rohbau – TGA",
        description="d",
        model_ids=json.dumps([UNKNOWN]),
        element_count=12,
        total_clashes=4,
        federation_id=UNKNOWN,
        completed_at=START,
    )
    await run(2, id=EMPTY_RUN, status="pending")
    await run(3, "foreign", id=FOREIGN)
    world.objects |= {"run_id_shared": FULL, "run_id_foreign": FOREIGN}
    for at, project in ((4, "own"), (5, "company"), (6, "archived")):
        world.objects[f"run_id_{project}"] = ID.format(at)
        await run(at, project, id=ID.format(at))

    async def result(at: int, run_id: str = FULL, **values: Any) -> None:
        row = {
            "run_id": run_id,
            "a_element_id": UNKNOWN,
            "b_element_id": UNKNOWN,
            "a_stable_id": f"a{at}",
            "b_stable_id": f"b{at}",
            "a_name": f"wall {at}",
            "b_name": "duct",
            "a_discipline": "Structural",
            "b_discipline": "Mechanical",
            "a_element_type": "",
            "b_element_type": "",
            "a_element_system": "",
            "b_element_system": "",
            "a_model_id": UNKNOWN,
            "b_model_id": UNKNOWN,
            "clash_type": "hard",
            "penetration_m": at / 100,
            "distance_m": 0.0,
            "cx": 1.5,
            "cy": -2.25,
            "cz": 0.0,
            "status": "new",
            "severity": "medium",
            "signature": "",
            "signature_hash": "",
            "signature_quality": "strong",
            "tolerance_at_signature_time_mm": 10.0,
            "comments": "[]",
            "watchers": "[]",
            "history": "[]",
            "meta": "{}",
            **values,
        }
        await world.add(RESULT, **row)

    async def issue(at: int, project: str = "shared", run_id: str = FULL, **values: Any) -> str:
        row = {
            "project_id": world.projects[project],
            "signature_hash": f"hash {at}",
            "status": "new",
            "first_seen_run_id": run_id,
            "last_seen_run_id": run_id,
            "missing_run_count": 0,
            "priority": "medium",
            "server_assigned_id": f"CL-{at}",
            "tags": "[]",
            "signature_quality": "strong",
            "created_at": START + timedelta(minutes=at),
            **values,
        }
        return await world.add(ISSUE, **row)

    first = await issue(1, status="persisted", resolved_run_id=EMPTY_RUN, assignee_id=UNKNOWN, tags='["Ü", "b"]')
    await issue(2)
    await issue(3, "foreign", FOREIGN)

    await result(
        1,
        a_storey=0,
        b_storey=-1,
        status="reviewed",
        severity="critical",
        assigned_to="Müller",
        due_date="2026-06-01",
        comments=json.dumps([{"author": "A", "text": "schau – mal", "ts": "2026-05-01", "extra": 1}, {}]),
        watchers=json.dumps(["x"]),
        history=json.dumps([{"field": "status", "before": None, "after": "reviewed"}]),
        meta=json.dumps({"b": 1, "a": {"z": 0.5}}),
        cluster_id=0,
        bcf_topic_guid=UNKNOWN,
        issue_id=first,
    )
    await result(2, clash_type="clearance", a_discipline="Electrical", severity="low", issue_id=first)
    await result(3, b_discipline="Electrical", severity="high")
    await result(4, a_discipline="Mechanical", b_discipline="Structural")
    for i in range(10, 10 + min(world.scale, 1000)):
        await result(i, a_discipline="Plumbing", b_discipline="Plumbing")
    await result(5, FOREIGN)


def names(*wanted: str):  # noqa: ANN201
    return lambda body: [row["a_name"] for row in body["items"]][: len(wanted)] == list(wanted)


def total(wanted: int):  # noqa: ANN201
    return lambda body: body["total"] == wanted


def paged(path: str, joint: str) -> list[Case]:
    what = path.split("?")[0].split("/")[-1]
    return [
        Case(f"{what}, the largest page", f"{path}{joint}limit=500"),
        Case(f"{what}, a page after the end", f"{path}{joint}offset=100000", check=lambda body: body["items"] == []),
        Case(f"{what}, German", f"{path}{joint}limit=2", headers={"Accept-Language": "de"}),
        *(
            Case(f"{what} with {query}", f"{path}{joint}{query}", expect=422, by="python")
            for query in ("limit=0", "limit=501", "offset=-1", "limit=x", "status=nothing", "status=")
        ),
    ]


PLAIN = RESULTS + "?discipline_a="
EMPTY = [
    Case("no runs", RUNS, check=lambda body: body == []),
    Case("no issues", ISSUES, check=lambda body: body == {"items": [], "total": 0, "offset": 0, "limit": 100}),
]
CASES = [
    Case("runs, newest first", RUNS, check=lambda body: [row["name"] for row in body] == ["run 2", "Rohbau – TGA"]),
    Case("runs of a foreign project", ROOT + "projects/{foreign}/runs/", who="stranger", expect=404),
    Case("runs, a role without the permission", RUNS, who="nobody", expect=403),
    Case("clashes, by kind and depth", RESULTS + "?limit=2", check=names("wall 2", "wall 1009")),
    Case("clashes, worst first", RESULTS + "?order_by=severity&limit=2", check=names("wall 1", "wall 3")),
    Case("clashes, another order asked", RESULTS + "?order_by=x&limit=2", check=names("wall 2")),
    Case("clashes by status", RESULTS + "?status=reviewed", check=names("wall 1")),
    Case("clashes by kind", RESULTS + "?clash_type=clearance", check=names("wall 2")),
    Case("clashes by severity", RESULTS + "?severity=high", check=names("wall 3")),
    Case("clashes of a discipline", RESULTS + "?discipline=Electrical", check=total(2)),
    Case("clashes of an empty discipline", RESULTS + "?discipline=&status=reviewed", check=total(1)),
    Case("clashes of a pair", PLAIN + "Structural&discipline_b=Mechanical", check=total(2)),
    Case("clashes of one side", PLAIN + "Electrical", check=total(2)),
    Case("clashes of the other side", RESULTS + "?discipline_b=Electrical", check=total(2)),
    Case("clashes of an empty run", results_of(EMPTY_RUN), check=total(0)),
    Case("clashes of an unknown run", results_of(UNKNOWN), expect=404, by="python"),
    Case("clashes of a run of another project", results_of(FOREIGN), expect=404, by="python"),
    Case("clashes of a foreign project", results_of(FOREIGN, "{foreign}"), who="stranger", expect=404),
    Case("clashes, a role without the permission", RESULTS, who="nobody", expect=403),
    *paged(RESULTS, "?"),
    Case("issues, newest first", ISSUES, check=lambda body: [row["member_count"] for row in body["items"]] == [0, 2]),
    Case("issues by status", ISSUES + "&status=persisted", check=total(1)),
    Case("issues of a foreign project", ROOT + "issues?project_id={foreign}", who="stranger", expect=404),
    Case("issues, a role without the permission", ISSUES, who="nobody", expect=403),
    *paged(ISSUES, "&"),
]
LARGE = [RESULTS + "?limit=500"]
