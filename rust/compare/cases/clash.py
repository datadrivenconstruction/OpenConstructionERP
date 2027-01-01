"""Clash detection: runs, the clashes of a run and the issues of a project, and the plain changes."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from kit import Case, World

RESULT, ISSUE, RUN = TABLES = ["oe_clash_result", "oe_clash_issue", "oe_clash_run"]
ROOT = "/api/v1/clash/"
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
ID = "7c2e0000-0000-4000-8008-00000000000{}"
FULL, EMPTY_RUN, FOREIGN = (ID.format(i) for i in range(3))
UNKNOWN = ID.format(9)
# An older run of the shared project, what the reads derive from and compare with.
EARLIER = ID.format(7)
MODEL, NAMELESS, SEEDED = (ID.format(at).replace("-8008-", "-8018-") for at in range(3))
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
    await run(0, id=EARLIER, rules=json.dumps(HELD))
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
    second = await issue(2, first_seen_run_id=EARLIER)
    other = await issue(3, "foreign", FOREIGN)
    world.objects |= {"issue_id_shared": first, "issue_id": second, "issue_id_foreign": other}

    world.objects["result_id"] = ID.format(8)
    await result(
        1,
        id=ID.format(8),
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
        signature="s1",
        signature_hash="hash 1",
        created_at=START,
    )
    # Resolved two hours after it was made.
    resolved = [{"field": "status", "after": "resolved", "ts": "2026-05-06T09:09:09+00:00"}]
    await result(
        2,
        clash_type="clearance",
        a_discipline="Electrical",
        severity="low",
        issue_id=first,
        signature="s2",
        signature_hash="hash 2",
        history=json.dumps(resolved),
        created_at=START + timedelta(minutes=1),
    )
    await result(
        3,
        b_discipline="Electrical",
        severity="high",
        cluster_id=0,
        signature="s3",
        created_at=START + timedelta(minutes=2),
    )
    await result(
        4, a_discipline="Mechanical", b_discipline="Structural", created_at=START + timedelta(minutes=3)
    )
    await result(20, EARLIER, signature="s1", signature_hash="hash 2")
    await result(21, EARLIER, signature="s9")
    # Three set aside as false between one pair, the deepest 0.07 m: a tolerance of 0.08 m is suggested.
    for at in (5, 6, 7):
        await result(at, EARLIER, a_discipline="Plumbing", b_discipline="Electrical", status="ignored")
    for number, label, size in ((0, "Tragwerk × TGA", 0), (1, "", 5)):
        await world.fill("oe_clash_cluster", run_id=FULL, cluster_id=number, label=label, size=size)
    for row_id, title, count in ((MODEL, "Rohbau", 12), (NAMELESS, "", 0)):
        await world.db.execute("DELETE FROM oe_bim_model WHERE id = $1", row_id)
        await world.fill(
            "oe_bim_model",
            id=row_id,
            project_id=world.projects["own"],
            name=title,
            status="ready",
            element_count=count,
            version="1",
            metadata="{}",
        )
    await world.db.execute(f"DELETE FROM {PROFILE} WHERE id = $1", SEEDED)
    await _profile(world, "Seeded", id=SEEDED, rules=json.dumps(HELD), set_a="{}")
    world.objects |= {"profile_id_seeded": SEEDED, "cluster_id": "0"}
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
    Case("runs, newest first", RUNS, check=lambda body: [row["name"] for row in body] == ["run 2", "Rohbau – TGA", "run 0"]),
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

PROFILE, SUPPRESSION = "oe_clash_profile", "oe_clash_suppression"
HELD = [
    {
        "id": "r1",
        "discipline_a": "Mechanical",
        "discipline_b": "Structural",
        "tolerance_m": 0.5,
        "severity_override": None,
        "enabled": True,
    }
]


async def _profile(world: World, title: str, **values: Any) -> str:
    row = {
        "project_id": world.projects["shared"],
        "name": title,
        "clash_type": "both",
        "mode": "cross_discipline",
        "ignore_same_model": False,
        "tolerance_m": 0.01,
        "clearance_m": 0.0,
        "spatial_grid_mm": 500,
        "rules": "[]",
        **values,
    }
    return await world.fill(PROFILE, **row)


async def arrive(world: World) -> None:
    """What only the writes need. The reads do not see any of it."""
    world.objects["profile_id"] = await _profile(world, "Weekly")
    world.objects["other_profile"] = await _profile(world, "Monthly")
    await world.db.execute(f"UPDATE {RUN} SET rules = $1::text::json WHERE id = $2", json.dumps(HELD), FULL)
    # Every project gets a rule for the pair of the general case, or the new rule would carry the time in its id.
    await world.db.execute(
        f"UPDATE {RUN} SET rules = $1::text::json WHERE id = ANY($2)",
        json.dumps(HELD),
        [world.objects[f"run_id_{project}"] for project in ("own", "company", "foreign", "archived")],
    )
    await world.spread(PROFILE, "profile_id", SEEDED)
    await world.spread(RESULT, "result_id", ID.format(8), run_id="run_id")
    # The copies belong to no issue, whose members the reads count.
    copies = [world.objects[f"result_id_{project}"] for project in ("own", "company", "foreign", "archived")]
    await world.db.execute(f"UPDATE {RESULT} SET issue_id = NULL WHERE id = ANY($1)", copies)
    world.objects |= {f"cluster_id_{name}": "0" for name in world.projects}


async def leave(world: World) -> None:
    spread = [
        world.objects.pop(f"{kind}_{project}")
        for kind in ("profile_id", "result_id")
        for project in ("own", "company", "foreign", "archived")
    ]
    await world.db.execute(f"DELETE FROM {RESULT} WHERE id = ANY($1)", spread)
    await world.db.execute(f"DELETE FROM {PROFILE} WHERE id <> $1", SEEDED)
    runs = [FULL, *(world.objects[f"run_id_{project}"] for project in ("own", "company", "foreign", "archived"))]
    await world.db.execute(f"UPDATE {RUN} SET rules = '[]' WHERE id = ANY($1)", runs)


RUN_PATH = ROOT + "projects/{shared}/runs/" + FULL
PROFILES = ROOT + "projects/{shared}/profiles"
ONE_PROFILE = PROFILES + "/{profile_id}"
WATCH = RUN_PATH + "/results/{result_id}/watch"
RULES, APPLY = RUN_PATH + "/rules", RUN_PATH + "/apply-rule-suggestion"
SUPPRESS, UNSUPPRESS = ROOT + "issues/{issue_id}/suppress", ROOT + "issues/{issue_id}/unsuppress"
# The pair has a rule already, so no rule with the time in its id is made.
PAIR = {"discipline_a": " structural ", "discipline_b": "MECHANICAL", "tolerance_m": 0.5}
ALL_OF_IT = {
    "name": " Ärzte × TGA ",
    "description": " d ",
    "clash_type": "clearance",
    "ignore_same_model": True,
    "tolerance_m": 1,
    "clearance_m": 2.5,
    "mode": "selection_sets",
    "discipline_filter": [["Structural", "Mechanical"]],
    "set_a": {"disciplines": ["Structural"], "properties": {"Ebene": ["EG"]}},
    "set_b": {},
    "rules": HELD,
    "spatial_grid_mm": 250,
}


def post(name: str, path: str, body=None, expect: int = 200, **how) -> Case:  # noqa: ANN001, ANN003
    return Case(name, path, method="POST", body=body, expect=expect, **how)


def patch(name: str, path: str, body, expect: int = 200, **how) -> Case:  # noqa: ANN001, ANN003
    return Case(name, path, method="PATCH", body=body, expect=expect, **how)


def delete(name: str, path: str, expect: int = 204, **how) -> Case:  # noqa: ANN001, ANN003
    return Case(name, path, method="DELETE", expect=expect, **how)


SCOPE = "/api/v1/clash/projects/{project_id}"
BODY = {
    f"POST {SCOPE}/profiles": {"name": "New"},
    f"PATCH {SCOPE}/profiles/{{profile_id}}": {"description": "d"},
    f"POST {SCOPE}/runs/{{run_id}}/apply-rule-suggestion": PAIR,
    f"PATCH {SCOPE}/runs/{{run_id}}/rules": {"rules": HELD},
    "POST /api/v1/clash/issues/{issue_id}/suppress": {"reason": "by design"},
}
RECORDS = {f"{SCOPE}/runs/{{run_id}}/compare": f"{SCOPE}/runs/{{run_id}}/compare?base_run_id={{run_id}}"}

WRITES = [
    delete("delete a run", RUN_PATH),
    delete("delete an empty run", ROOT + "projects/{shared}/runs/" + EMPTY_RUN),
    delete("delete a run twice", RUN_PATH, again=404),
    delete("delete an unknown run", ROOT + "projects/{shared}/runs/" + UNKNOWN, 404, by="python"),
    delete("delete a run of another project", ROOT + "projects/{shared}/runs/" + FOREIGN, 404, by="python"),
    post("a profile", PROFILES, {"name": "New"}, 201, leaves={f"INSERT {PROFILE}": 1}),
    post("a profile with all of it", PROFILES, ALL_OF_IT, 201),
    post("a profile that is there", PROFILES, {"name": " Weekly "}, 409, by="python"),
    post("a profile with a blank name", PROFILES, {"name": "  "}, 422, by="python"),
    post("a profile of no mode", PROFILES, {"name": "x", "mode": "any"}, 422, by="python"),
    post("a profile twice", PROFILES, {"name": "Twice"}, 201, again=409),
    patch("describe a profile", ONE_PROFILE, {"description": " d "}),
    patch("change all of a profile", ONE_PROFILE, ALL_OF_IT),
    patch(
        "change a profile to the same", ONE_PROFILE, {"name": "Weekly", "tolerance_m": 0.01, "set_a": None}, leaves={}
    ),
    patch("change nothing of a profile", ONE_PROFILE, {}, leaves={}),
    patch("a name of another profile", ONE_PROFILE, {"name": "Monthly"}, 409, by="python"),
    patch("an unknown profile", f"{PROFILES}/{UNKNOWN}", {}, 404, by="python"),
    delete("delete a profile", ONE_PROFILE, leaves={f"DELETE {PROFILE}": 1}),
    delete("delete a profile twice", ONE_PROFILE, again=404),
    delete("delete an unknown profile", f"{PROFILES}/{UNKNOWN}", 404, by="python"),
    post("watch a clash", WATCH),
    post("watch a clash twice", WATCH, again=200),
    post("watch a clash at once", WATCH, together=3, statuses=(200,)),
    delete("stop watching", WATCH, 200),
    post("watch an unknown clash", f"{RUN_PATH}/results/{UNKNOWN}/watch", None, 404, by="python"),
    patch("replace the rules", RULES, {"rules": [{**HELD[0], "id": "r2", "tolerance_m": 1}]}),
    patch("the same rules", RULES, {"rules": HELD}, leaves={}),
    patch("no rules", RULES, {}),
    patch("a rule without a pair", RULES, {"rules": [{"id": "r"}]}, 422, by="python"),
    post("apply a rule that is there", APPLY, PAIR, check=lambda body: body["rule_added"] is False),
    post("apply a rule twice", APPLY, PAIR, again=200),
    post("apply a rule to a blank", APPLY, {**PAIR, "discipline_a": " "}, 422, by="python"),
    post("suppress an issue", SUPPRESS, {"reason": " by design "}, check=lambda body: body["status"] == "ignored"),
    post("suppress an issue twice", SUPPRESS, {"reason": "r"}, again=200),
    post("suppress with a blank reason", SUPPRESS, {"reason": " "}, 422, by="python"),
    post("suppress an unknown issue", f"{ROOT}issues/{UNKNOWN}/suppress", {"reason": "r"}, 404, by="python"),
    post("suppress, an outsider", SUPPRESS, {"reason": "r"}, 404, who="stranger", leaves={}),
    post("unsuppress what is not", UNSUPPRESS, leaves={}),
    post("unsuppress, an outsider", UNSUPPRESS, None, 404, who="stranger", leaves={}),
]
CASES += WRITES


OF_PROJECT = ROOT + "projects/{shared}/"
MODELS = ROOT + "projects/{own}/models"
FULL_PATH = OF_PROJECT + "runs/" + FULL
BEFORE = OF_PROJECT + "runs/" + EARLIER
CLUSTERS = FULL_PATH + "/clusters"
PROPOSAL = CLUSTERS + "/0/action-proposal"
SUMMARY, FIGURES = FULL_PATH + "/summary", FULL_PATH + "/kpi"
COMPARE = FULL_PATH + "/compare?base_run_id=" + EARLIER
DIFF = ROOT + "runs/" + FULL + "/diff"
FAR = ROOT + "projects/{foreign}/runs/" + FOREIGN


def says(**wanted: Any):  # noqa: ANN201
    return lambda body: all(body[key] == value for key, value in wanted.items())


CASES += [
    Case(
        "models to pick from",
        MODELS,
        who="admin",
        check=lambda b: sorted(m["name"] for m in b) == ["Model", "Rohbau"],
    ),
    Case("models of others", MODELS, who="stranger", expect=404),
    Case("profiles", OF_PROJECT + "profiles", check=lambda b: "Seeded" in [p["name"] for p in b]),
    Case("profiles of others", OF_PROJECT + "profiles", who="stranger", expect=404),
    Case("one profile", OF_PROJECT + "profiles/" + SEEDED, check=says(name="Seeded", discipline_filter=None)),
    Case("an unknown profile read", OF_PROJECT + "profiles/" + UNKNOWN, expect=404, by="python"),
    Case("a profile of others", OF_PROJECT + "profiles/" + SEEDED, who="stranger", expect=404),
    Case("a run", FULL_PATH, check=says(name="Rohbau – TGA", rules=HELD, element_count=12)),
    Case("a run with rules", BEFORE, check=says(rules=HELD)),
    Case("a run of another project read", OF_PROJECT + "runs/" + FOREIGN, expect=404, by="python"),
    Case("a run of others", FAR, who="stranger", expect=404),
    Case("rules of a run", BEFORE + "/rules", check=lambda b: b == HELD),
    Case("rules of a run without any", OF_PROJECT + "runs/" + EMPTY_RUN + "/rules", check=lambda b: b == []),
    Case("rules of a run of others", FAR + "/rules", who="stranger", expect=404),
    Case("clusters", CLUSTERS, check=lambda b: [(c["size"], c["storey"]) for c in b] == [(2, -1), (5, None)]),
    Case("clusters of an empty run", OF_PROJECT + "runs/" + EMPTY_RUN + "/clusters", check=lambda b: b == []),
    Case("clusters of others", FAR + "/clusters", who="stranger", expect=404),
    Case("what to do about a cluster", PROPOSAL, check=says(member_count=2, max_severity="critical", confidence=0.9)),
    Case("a task for a cluster", PROPOSAL + "?target=task", check=says(target="task", suggested_assignee="Müller")),
    Case("a cluster nobody is in", CLUSTERS + "/1/action-proposal", expect=404, by="python"),
    Case("a cluster for an unknown target", PROPOSAL + "?target=mail", expect=422, by="python"),
    Case("a cluster of others", FAR + "/clusters/0/action-proposal", who="stranger", expect=404),
    Case("by discipline pair", SUMMARY, check=says(dimension="discipline_pair", levels=[])),
    Case("by level", SUMMARY + "?dimension=level", check=lambda b: b["levels"][-1]["key"] == "(no level)"),
    Case("by level and discipline", SUMMARY + "?dimension=level_discipline"),
    Case("by discipline and system", SUMMARY + "?dimension=discipline_system", check=says(has_system_data=False)),
    Case("by something else", SUMMARY + "?dimension=x", check=says(dimension="discipline_pair")),
    Case("a grouping of others", FAR + "/summary", who="stranger", expect=404),
    Case("figures of a run", FIGURES, unordered=True, check=says(mttr_hours=2.0)),
    Case("figures of an empty run", OF_PROJECT + "runs/" + EMPTY_RUN + "/kpi", check=says(total=0, mttr_hours=None)),
    Case("figures of others", FAR + "/kpi", who="stranger", expect=404),
    Case(
        "against an earlier run",
        COMPARE,
        check=lambda b: (b["stats"]["new"], b["stats"]["resolved"], b["stats"]["persistent"]) == (2, 1, 1),
    ),
    Case("against a run of another project", COMPARE.replace(EARLIER, FOREIGN), expect=404, by="python"),
    Case("against nothing", FULL_PATH + "/compare", expect=422, by="python"),
    Case("a comparison of others", FAR + "/compare?base_run_id=" + FOREIGN, who="stranger", expect=404),
    Case(
        "rule suggested",
        BEFORE + "/rule-suggestions",
        check=lambda b: b[0]["fp_count"] == 3 and b[0]["rule"]["tolerance_m"] == 0.08,
    ),
    Case("no rule to suggest", FULL_PATH + "/rule-suggestions", check=lambda b: b == []),
    Case("suggestions of others", FAR + "/rule-suggestions", who="stranger", expect=404),
    Case("a run against the issues", DIFF, check=says(new=1, persisted=1)),
    Case("an unknown run against the issues", ROOT + "runs/" + UNKNOWN + "/diff", expect=404, by="python"),
    Case("a run of others against the issues", ROOT + "runs/" + FOREIGN + "/diff", who="stranger", expect=404),
]
