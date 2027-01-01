"""A run of the AI estimator with its work groups and its timeline."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import shipped
from kit import Case, World

RUN_TABLE, GROUP, STEP = "oe_ai_estimator_run", "oe_ai_estimator_group", "oe_ai_estimator_step"
TABLES = [STEP, GROUP, RUN_TABLE]
ID = "7e5a0000-0000-4000-8000-{:012}"
RUN, BARE, FOREIGN = (ID.format(at) for at in range(3))
GROUP_A, GROUP_B, GROUP_C, FOREIGN_GROUP = (ID.format(at) for at in range(10, 14))
UNKNOWN = ID.format(99)
ROOT = "/api/v1/ai-estimator/runs/"
START = datetime(2026, 4, 5, 6, 7, 8, 9000, tzinfo=UTC)


def run(row: str) -> str:
    return ROOT + row


def group(of: str, row: str) -> str:
    return f"{ROOT}{of}/groups/{row}"


BASE = {
    ROOT + "{run_id}": run(RUN),
    ROOT + "{run_id}/groups": run(RUN) + "/groups",
    ROOT + "{run_id}/groups/{group_id}": group(RUN, GROUP_A),
    ROOT + "{run_id}/steps": run(RUN) + "/steps",
}

TRACE = {
    "passes": [
        {"pass": "semantic", "kept": 3, "dropped": 1, "notes": "ok", "extra": 1},
        {"pass": "unit_scale", "kept": 3},
    ],
    "final_method": "vector",
}
CANDIDATES = [
    {
        "candidate_id": "c1",
        "code": "03.1",
        "description": "Stahlbeton Ü",
        "unit": "m3",
        "unit_rate": "185.50",
        "currency": "EUR",
        "score": 0.91,
        "confidence_band": "high",
    },
    {"code": "03.2", "unit_rate": "0", "score": 0, "rate_outlier": True},
    {"code": "03.3", "unit_rate": ""},
    "not a candidate",
]
RESOURCES = [
    {
        "name": "Beton",
        "code": "B1",
        "unit": "m3",
        "factor": 1.05,
        "quantity": 12,
        "unit_rate": 99.5,
        "type": "material",
    },
    {"name": "Lohn"},
]


async def seed(world: World) -> None:
    for at, (row_id, project, values) in enumerate(
        (
            (
                RUN,
                "shared",
                {
                    "name": "Rohbau",
                    "checkpoints": json.dumps({"scope": {"ok": True, "n": 1.5}}),
                    "group_by": json.dumps(["trade", "material"]),
                    "grand_total": "12345.60",
                    "currency_subtotals": json.dumps({"EUR": "12345.60"}),
                    "completeness_score": 0.75,
                    "validation_report": json.dumps({"errors": []}),
                    "total_tokens": 1200,
                    "duration_ms": 5,
                },
            ),
            (BARE, "shared", {"grand_total": "", "cost_usd_estimate": 0.0125}),
            (FOREIGN, "foreign", {}),
        )
    ):
        row = {
            "project_id": world.projects[project],
            "user_id": world.people["ben"],
            "status": "review",
            "current_stage": "matching",
            "created_at": START + timedelta(minutes=at),
            "updated_at": START + timedelta(minutes=at),
            **values,
        }
        await world.fill(RUN_TABLE, id=row_id, **row)
    groups: tuple[tuple[str, str, dict[str, Any]], ...] = (
        (
            GROUP_A,
            RUN,
            {
                "sort_order": 1,
                "element_count": 4,
                "status": "suggested",
                "quantities": json.dumps({"volume_m3": 12.5, "count": 4, "mass_kg": 2500}),
                "chosen_unit": "m3",
                "chosen_code": "03.1",
                "unit_rate": "185.50",
                "currency": "EUR",
                "score": 0.91,
                "confidence": 0.5,
                "confidence_band": "high",
                "match_method": "vector",
                "element_ids": json.dumps(["e1", "e2"]),
                "envelope": json.dumps({"a": [1, 2.5, None, "Ü"]}),
                "resources": json.dumps(RESOURCES),
                "candidates": json.dumps(CANDIDATES),
                "confirmed_by": world.people["ann"],
                "confirmed_at": START,
                "notes": "n",
                "metadata": json.dumps(
                    {"source": "cad", "derivation": "l x b x h", "assumptions": ["a"], "mapping_trace": TRACE}
                ),
            },
        ),
        (
            GROUP_B,
            RUN,
            {
                "sort_order": 1,
                "element_count": 9,
                "status": "unmatched",
                "quantities": json.dumps({"mass_kg": 2500}),
                "chosen_unit": "t",
                "unit_rate": "0",
                "metadata": json.dumps({"assumptions": "no list", "mapping_trace": {}}),
            },
        ),
        (GROUP_C, RUN, {"sort_order": 0, "status": "unmatched", "candidates": json.dumps(CANDIDATES[:2])}),
        (FOREIGN_GROUP, FOREIGN, {"status": "unmatched"}),
    )
    for row_id, of, values in groups:
        row = {"run_id": of, "group_key": f"key {row_id[-2:]}", **values}
        await world.fill(GROUP, id=row_id, **row)
    steps = (
        (RUN, 2, "answer", json.dumps("fertig"), {"took_ms": 12, "token_count": 7}),
        (RUN, 0, "thought", json.dumps({"text": "Ü", "n": 0.5}), {}),
        (RUN, 1, "observation", json.dumps([1, "a"]), {}),
        (RUN, 3, "stage_complete", "null", {}),
        (FOREIGN, 0, "thought", "null", {}),
    )
    for at, (of, index, role, content, values) in enumerate(steps):
        row = {"run_id": of, "step_idx": index, "role": role, "content": content, "stage": "matching", **values}
        await world.fill(STEP, id=ID.format(20 + at), created_at=START + timedelta(seconds=at), **row)


LISTED = "/api/v1/ai-estimator/runs"
IN_SHARED = LISTED + "?project_id={shared}"

EMPTY: list[Case] = []

CASES = [
    Case("a run", run(RUN), check=lambda b: b["grand_total"] == "12345.60" and b["cost_usd_estimate"] == "0.0"),
    Case("a run with nothing yet", run(BARE), check=lambda b: b["grand_total"] is None and b["group_by"] == []),
    Case("a run of others", run(FOREIGN), who="stranger", expect=404),
    Case("a run, unknown", run(UNKNOWN), expect=404, by="python"),
    Case("a run, a role without the permission", run(RUN), who="nobody", expect=403),
    Case("groups", run(RUN) + "/groups", check=lambda b: [g["element_count"] for g in b["groups"]] == [0, 9, 4]),
    Case("groups of one status", run(RUN) + "/groups?status=unmatched", check=lambda b: b["total"] == 2),
    Case(
        "groups of two statuses",
        run(RUN) + "/groups?status=unmatched&status=suggested",
        check=lambda b: b["total"] == 3,
    ),
    Case("groups of no run", run(BARE) + "/groups", check=lambda b: b["groups"] == [] and b["summary"] == {}),
    Case("groups of a run of others", run(FOREIGN) + "/groups", who="stranger", expect=404),
    Case("a group", group(RUN, GROUP_A), check=lambda b: len(b["candidates"]) == 3 and b["unit_rate"] == "185.50"),
    Case("a group in tonnes", group(RUN, GROUP_B), check=lambda b: b["primary_quantity"] == 2.5),
    Case("a bare group", group(RUN, GROUP_C), check=lambda b: b["chosen_unit"] == "pcs"),
    Case("a group of another run", group(RUN, FOREIGN_GROUP), expect=404, by="python"),
    Case("a group of a run of others", group(FOREIGN, FOREIGN_GROUP), who="stranger", expect=404),
    Case("a group, unknown", group(RUN, UNKNOWN), expect=404, by="python"),
    Case("steps", run(RUN) + "/steps", check=lambda b: [s["step_idx"] for s in b] == [0, 1, 2, 3]),
    Case("the first steps", run(RUN) + "/steps?limit=2", check=lambda b: len(b) == 2),
    Case("steps, none", run(BARE) + "/steps", check=lambda b: b == []),
    Case("steps, too many", run(RUN) + "/steps?limit=2001", expect=422, by="python"),
    Case("steps of a run of others", run(FOREIGN) + "/steps", who="stranger", expect=404),
]
CASES += [
    Case("runs of a project", IN_SHARED, check=lambda body: body["total"] == 2 and body["runs"][0]["id"] == BARE),
    Case("runs, a page", IN_SHARED + "&limit=1&offset=1", check=lambda body: body["runs"][0]["group_count"] == 3),
    Case("runs past the end", IN_SHARED + "&offset=9", check=lambda body: body["runs"] == [] and body["total"] == 2),
    Case("runs of a foreign project", LISTED + "?project_id={foreign}", who="stranger", expect=404),
    Case("runs of a company one is not of", LISTED + "?project_id={foreign}", who="lead", expect=404),
    Case("runs of the default company", LISTED + "?project_id={foreign}", who="clerk", check=lambda b: b["total"] == 1),
    Case("every run of a member", LISTED, check=lambda body: body["total"] == 2),
    Case("every run of the owner", LISTED, who="ben", check=lambda body: body["total"] == 3),
    Case("every run of the default company", LISTED, who="clerk", check=lambda body: body["total"] >= 1),
    Case("every run of an outsider", LISTED, who="stranger", check=lambda body: body["total"] == 0),
    Case("every run, an administrator by team like anybody", LISTED, who="admin", check=lambda b: b["total"] == 2),
    Case("runs for a role without the permission", LISTED, who="nobody", expect=403),
    Case("runs without sign-in", LISTED, who=None, expect=401),
    Case("runs, too many", LISTED + "?limit=1001", expect=422, by="python"),
    Case("runs of a project that is none", LISTED + "?project_id=x", expect=422, by="python"),
]
CASES += shipped.cases(
    "/api/v1/ai-estimator/meta",
    "/api/v1/ai-estimator/catalogues",
    "/api/v1/ai-estimator/project-types",
)

GROUP_ROUTE = ROOT + "{run_id}/groups/{group_id}"
BASE |= {"PATCH " + GROUP_ROUTE: group(RUN, GROUP_A)}
BODY = {"PATCH " + GROUP_ROUTE: {"notes": "geprüft"}}


def regroup(name: str, body: Any, row: str = GROUP_A, of: str = RUN, **how: Any) -> Case:
    return Case(name, group(of, row), method="PATCH", body=body, **how)


CASES += [
    regroup("texts and quantities", {"description": " Wände Ü ", "chosen_unit": "m2", "notes": "",
                                     "quantities": {"area_m2": 12, "volume_m3": 2.5}, "extra": 1}),
    regroup("nothing to edit", {}, leaves={}),
    regroup("nulls only", {"description": None, "status": None, "candidate_id": None}, leaves={}),
    regroup("another candidate", {"candidate_id": "c1"}, check=lambda b: b["status"] == "overridden"),
    regroup("a candidate and a status", {"candidate_id": "c1", "status": "tbd"}),
    regroup("a candidate that is none of the group", {"candidate_id": "zz"}, row=GROUP_C, expect=400, by="python"),
    regroup("a group skipped", {"status": "skipped"}),
    regroup("a decision set by hand", {"status": "confirmed"}, expect=400, by="python"),
    regroup("no such status", {"status": "done"}, expect=422, by="python"),
    regroup("an unknown group", {"notes": "x"}, row=UNKNOWN, expect=404, by="python"),
    regroup("a group of another run", {"notes": "x"}, row=FOREIGN_GROUP, expect=404, by="python"),
    regroup("a group of others", {"notes": "x"}, row=FOREIGN_GROUP, of=FOREIGN, who="stranger", expect=404),
    regroup("edited by a role without the permission", {"notes": "x"}, who="nobody", expect=403, leaves={}),
    regroup("edited twice", {"notes": "x"}, again=200),
    regroup("edited four times at once", {"notes": "x"}, together=4),
]
