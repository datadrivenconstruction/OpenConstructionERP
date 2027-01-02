"""Risks: the register and one risk."""

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from kit import Case, World

TABLES = ["oe_risk_register", "oe_finance_budget", "oe_commitment_matrix"]
LIST = "/api/v1/risk/"
SUMMARY, MATRIX = LIST + "summary/", LIST + "matrix/"
LAST = LIST + "projects/{}/simulate/last"
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
OLD = datetime(2020, 1, 2, 3, 4, 5, 678, tzinfo=UTC)
ID = "7c2e0000-0000-4000-8004-00000000000{}"
FULL, BLANK, FOREIGN, HALF, HUGE = (ID.format(i) for i in range(5))
UNKNOWN = ID.format(9)

# Every number differs from row to row, so that each order has one answer only.
_MANY = """
    INSERT INTO oe_risk_register (id, created_at, updated_at, project_id, code, title, description, category,
                                  probability, impact_cost, impact_schedule_days, impact_severity, risk_score, status,
                                  mitigation_strategy, contingency_plan, owner_name, response_cost, currency)
    SELECT gen_random_uuid()::text, $1::timestamptz - i * interval '1 minute',
           $1::timestamptz + i * interval '1 second', $2, 'B-' || lpad(i::text, 6, '0'),
           'compare ' || lpad(i::text, 6, '0'), repeat('x', 200),
           CASE WHEN i % 5 = 0 THEN 'financial' ELSE 'technical' END, (i / 10000.0)::numeric(6, 4)::text,
           (i * 12.5)::numeric(12, 2)::text, i, CASE WHEN i % 2 = 0 THEN 'high' ELSE 'low' END, i::text,
           CASE WHEN i % 3 = 0 THEN 'closed' ELSE 'identified' END, '', '', '', (i * 3)::text, 'EUR'
      FROM generate_series(1, $3::int) AS i
     WHERE i % 625 <> 0"""

PLAIN = {
    "code": "R-900",
    "title": "risk",
    "description": "",
    "category": "technical",
    "probability": "0.5",
    "impact_cost": "0",
    "impact_schedule_days": -7,
    "impact_severity": "medium",
    "risk_score": "-7",
    "status": "identified",
    "mitigation_strategy": "",
    "contingency_plan": "",
    "owner_name": "",
    "response_cost": "0",
    "currency": "EUR",
}


def add_late(row: str, **values: Any):  # noqa: ANN201
    """A row that only Python can answer. It comes late, so that it is in nobody else's way."""

    async def add(world: World) -> None:
        await world.add(TABLES[0], **{**PLAIN, "id": row, "project_id": world.projects["own"], **values})

    return add


#: The projects with a line of contingency, and the ids of the lines.
APART = ("shared", "own", "foreign", "company", "archived")
LINES = {name: UNKNOWN[:-2] + f"c{at}" for at, name in enumerate((*APART, "a", "b"))}


async def seed(world: World) -> None:
    async def risk(at: int, project: str = "shared", **values: Any) -> str:
        row = {
            **PLAIN,
            "project_id": world.projects[project],
            "code": f"R-{at:03}",
            "title": f"risk {at}",
            "created_at": START + timedelta(minutes=at, microseconds=at % 3 * 1200),
            **values,
        }
        return await world.add(TABLES[0], **row)

    await world.db.execute(_MANY, START, world.projects["shared"], min(world.scale, 5000))
    await risk(
        1,
        id=FULL,
        title="Grundwasser \u2013 Baugrube",
        description='Смета «Б» "quoted"\n',
        category="environmental",
        probability="0.7",
        impact_cost="250000.50",
        impact_schedule_days=30,
        impact_severity="catastrophic",
        risk_score="99999",
        probability_score=4,
        impact_score_cost=5,
        impact_score_time=3,
        risk_tier="critical",
        status="mitigating",
        mitigation_strategy="a",
        contingency_plan="b",
        owner_name="Ada",
        owner_user_id=world.people["ann"],
        response_cost="0012.10",
        currency="CHF",
        escalated=True,
        escalated_at=START + timedelta(microseconds=120),
        escalation_trigger="severity",
        escalation_threshold=15,
        metadata=json.dumps({"b": 0.5, "a": {"z": None}}),
    )
    await risk(
        2,
        id=BLANK,
        probability="",
        impact_cost="",
        response_cost="-0",
        risk_score="",
        currency="",
        impact_severity="unheard of",
        impact_schedule_days=-1,
    )
    await risk(3, "foreign", id=FOREIGN)
    for at, (probability, severity) in enumerate(
        (("0", "low"), ("1", "critical"), ("0.335", "negligible"), ("0.35", "moderate"), ("0.0001", "major")), 4
    ):
        await risk(at, "company", probability=probability, impact_severity=severity)

    # Behind the figures: several currencies, drawn and occurred risks, numbers in odd forms.
    drawn = [UNKNOWN[:-2] + f"a{i}" for i in range(4)]
    for at, values in enumerate(
        [
            {"id": drawn[0], "probability": "0.35", "impact_cost": "1000.555", "status": "monitoring"},
            {"id": drawn[1], "probability": "0.9", "impact_cost": "99", "status": "occurred"},
            {"id": drawn[2], "probability": "0.2", "impact_cost": "12.345", "status": " Occurred "},
            {"probability": "0.6", "impact_cost": "333333", "currency": "JPY", "impact_severity": "major"},
            {"probability": "0.8", "impact_cost": "2.00005", "currency": "KWD", "impact_severity": "critical"},
            {"probability": "2", "impact_cost": "10", "currency": "", "risk_tier": "high"},
            {"probability": "-1", "impact_cost": "10", "impact_severity": "very_low", "status": "closed"},
            {"probability": "?", "impact_cost": "many", "impact_severity": "", "mitigation_strategy": " "},
            {"probability": "", "impact_cost": "", "impact_severity": "minor", "mitigation_strategy": "a"},
            {"probability": "0.4", "impact_cost": "12345678901234567890", "impact_severity": "moderate"},
            {"probability": "0.125", "impact_cost": "5", "impact_severity": "very_low", "status": "mitigated"},
        ],
        20,
    ):
        await risk(at, "mine", **values)
    budget = {"project_id": world.projects["mine"], "original_budget": 0, "revised_budget": 5, "currency_code": "EUR"}
    budget |= {"committed": 0, "actual": 0, "forecast_final": 0}
    drawdowns = {f"contingency_drawdown:risk:{drawn[0]}": {"amount": "50.00"}, "note": 1}
    await world.add(
        TABLES[1], **budget, id=LINES["a"], wbs_id="a", category="Contingency", metadata=json.dumps(drawdowns)
    )
    drawdowns = {f"contingency_drawdown:risk:{drawn[1]}": {"amount": "0"}}
    await world.add(
        TABLES[1], **budget, id=LINES["b"], wbs_id="b", category="contingency", metadata=json.dumps(drawdowns)
    )
    drawdowns = {f"contingency_drawdown:risk:{drawn[2]}": {"amount": "5"}}
    await world.add(TABLES[1], **budget, wbs_id="c", category="works", metadata=json.dumps(drawdowns))

    # In every project a risk that has drawn on its one line of contingency, see arrive. Older than all others.
    for name in APART:
        values = {"impact_cost": "100.01", "impact_schedule_days": -11, "probability": "0.7777", "risk_score": "1.5"}
        values |= {"title": "drawn", "created_at": OLD, "status": "occurred"}
        world.objects[f"risk_id_{name}"] = await risk(900, name, **values)
    for name in ("foreign", "company"):
        values = {"impact_cost": "333.335", "title": "to confirm", "created_at": OLD + timedelta(minutes=1)}
        world.objects[f"occurred_{name}"] = await risk(901, name, **values, status=" Occurred", risk_score="1.6")
    world.objects |= {f"line_{name}": id for name, id in LINES.items()}
    world.objects["occurred_mine"] = drawn[1]

    entry = {"lower": 0.0, "upper": 10.5, "count": 3}
    bar = {"risk_id": FULL, "code": "R-001", "contribution": 12.25}
    simulated = {
        "iterations": 1000,
        "risk_count": 2,
        "mode": "both",
        "p50_cost": 1250.5,
        "p80_cost": 2000,
        "p90_cost": 2500.0,
        "p95_cost": None,
        "p50_schedule_days": 4,
        "histogram_bins": [entry, entry],
        "tornado": [bar],
        "currency": "EUR",
        "range_low_pct": 5,
        "confidence": 90,
        "later": 1,
    }
    await risk(1, "archived", last_simulation="null")
    await risk(2, "archived", last_simulation=json.dumps({"iterations": 0}))
    await risk(3, "archived", last_simulation=json.dumps(simulated))
    await risk(4, "archived", last_simulation=json.dumps({"iterations": 5}))
    await risk(5, "foreign", last_simulation=json.dumps({"iterations": 5, "risk_count": 0, "mode": "cost"}))


async def arrive(world: World) -> None:
    """Lines of a budget that the cases of finance must not see."""
    for name in APART:
        one = world.objects[f"risk_id_{name}"]
        record = {"amount": "50.00", "currency": "EUR", "risk_id": one, "risk_code": "R-900", "risk_title": "drawn"}
        record |= {"confirmed_by": world.people["ben"], "confirmed_at": OLD.isoformat(), "note": "first"}
        await world.fill(
            TABLES[1],
            id=LINES[name],
            project_id=world.projects[name],
            revised_budget=1000,
            wbs_id="z",
            currency_code="EUR",
            category="Contingency",
            metadata=json.dumps({"kept": [1, "a"], f"contingency_drawdown:risk:{one}": record}),
        )


async def leave(world: World) -> None:
    await world.db.execute("DELETE FROM oe_finance_budget WHERE id = ANY($1)", [LINES[name] for name in APART])
    await world.db.execute("DELETE FROM oe_commitment_matrix WHERE project_id = $1", world.projects["company"])


def titles(*wanted: str):  # noqa: ANN201
    return lambda body: [item["title"] for item in body["items"]] == list(wanted) and body["total"] == len(wanted)


def first(title: str):  # noqa: ANN201
    return lambda body: body["items"][0]["title"] == title


def full(body: dict[str, Any]) -> bool:
    return (body["impact_cost"], body["response_cost"], body["risk_score"]) == ("250000.5", "12.1", 3.5)


NAME = "Grundwasser \u2013 Baugrube"
SHARED = LIST + "?project_id={shared}"
EMPTY = [
    Case("no risks", SHARED, check=lambda body: body == {"items": [], "total": 0, "offset": 0, "limit": 50}),
    Case("no figures", SUMMARY + "?project_id={shared}", check=lambda body: body["total"] == 0),
    Case("no cells", MATRIX + "?project_id={shared}", check=lambda body: len(body["cells"]) == 25),
    Case("no simulation", LAST.format("{shared}"), check=lambda body: body is None),
]
CASES = [
    Case("newest first", SHARED, check=first("risk 2")),
    Case("a page", SHARED + "&limit=3&offset=2", check=lambda body: len(body["items"]) == 3 and body["offset"] == 2),
    Case("the largest page", SHARED + "&limit=100"),
    Case("a page after the end", SHARED + "&offset=1000000", check=lambda body: body["items"] == []),
    Case("by status", SHARED + "&status=mitigating", check=titles(NAME)),
    Case("by category", SHARED + "&category=environmental", check=titles(NAME)),
    Case("by severity", SHARED + "&severity=catastrophic", check=titles(NAME)),
    Case("all filters", SHARED + "&category=financial&status=closed&severity=high&limit=5"),
    Case("by an unknown status", SHARED + "&status=nothing", check=titles()),
    Case("by an empty category", SHARED + "&category=", check=titles()),
    Case("the highest score", SHARED + "&sort_by=risk_score&sort_order=desc", check=first(NAME)),
    Case("the score upwards", SHARED + "&sort_by=risk_score&sort_order=asc", check=first("risk 2")),
    Case("the largest cost, by default", SHARED + "&sort_by=impact_cost", check=first(NAME)),
    *(
        Case(f"by {field} {way}", f"{SHARED}&sort_by={field}&sort_order={way}&limit=20")
        for field in ("probability", "impact_cost", "created_at", "updated_at", "code", "title", "impact_schedule_days")
        for way in ("asc", "desc")
    ),
    Case("the response cost, largest first", SHARED + "&sort_by=response_cost"),
    Case("by the only tier", SHARED + "&sort_by=risk_tier&sort_order=asc&limit=1", check=first(NAME)),
    Case("by an unknown field", SHARED + "&sort_by=owner_name&sort_order=asc", check=first("risk 2")),
    Case("by an empty field", SHARED + "&sort_by=", check=first("risk 2")),
    Case(
        "scores of every kind",
        LIST + "?project_id={company}",
        who="lead",
        check=lambda body: [item["risk_score"] for item in body["items"]] == [0.0, 1.05, 0.34, 5.0, 0.0, 1.5, 2.33],
    ),
    Case("German", SHARED + "&limit=5", headers={"Accept-Language": "de"}),
    *(
        Case(f"list with {query}", f"{SHARED}&{query}", expect=422, by="python")
        for query in ("limit=0", "limit=101", "offset=-1", "limit=x", "sort_order=up", "sort_order=", "sort_order=DESC")
    ),
    Case("no project", LIST, expect=422, by="python"),
    Case("a bad order of a foreign project", LIST + "?project_id={foreign}&sort_order=x", expect=422, by="python"),
    Case("one risk", LIST + FULL, check=full),
    Case("a risk without numbers", LIST + BLANK, check=lambda body: body["probability"] == 0.5),
    Case("risk of a foreign project", LIST + FOREIGN, who="stranger", expect=404),
    Case("risk of the default company", LIST + FOREIGN, who="clerk"),
    Case("risk of a foreign project, administrator", LIST + FOREIGN, who="admin"),
    Case("unknown risk", LIST + UNKNOWN, expect=404),
    Case("risk id that is none", LIST + "nothing", expect=400, by="python"),
    Case("risk id in capitals", LIST + FULL.upper(), by="python"),
    Case(
        "a score between two hundredths",
        LIST + "?project_id={own}",
        who="lead",
        by="python",
        before=add_late(HALF, probability="0.125", impact_severity="very_low"),
        check=lambda body: body["items"][0]["risk_score"] == 0.12,
    ),
    Case(
        "an amount beyond a float",
        LIST + HUGE,
        who="lead",
        by="python",
        before=add_late(HUGE, impact_cost="1234567890123456.78"),
    ),
    Case(
        "figures",
        SUMMARY + "?project_id={mine}",
        check=lambda body: body["exposure_by_currency"]["EUR"] == 111.97 and body["total_exposure"] == "0",
    ),
    Case("figures of one currency", SUMMARY + "?project_id={company}", who="lead"),
    Case("figures of many", SUMMARY + "?project_id={shared}", check=lambda body: len(body["top_risks"]) == 5),
    Case("matrix", MATRIX + "?project_id={mine}", check=lambda body: sum(c["count"] for c in body["cells"]) == 10),
    Case("matrix of many", MATRIX + "?project_id={shared}"),
    Case("last simulation", LAST.format("{archived}"), who="lead", check=lambda body: body["p50_cost"] == "1250.5"),
    Case("a short simulation", LAST.format("{foreign}"), who="ben", check=lambda body: body["confidence"] == 80),
    Case("never simulated", LAST.format("{shared}"), check=lambda body: body is None),
    Case(
        "a chance with an exponent",
        SUMMARY + "?project_id={own}",
        who="lead",
        by="python",
        before=add_late(UNKNOWN[:-2] + "b1", probability="1e-1"),
    ),
]


REMOVE, MOVE = LIST + "batch/delete/", LIST + "batch/status/"
PROJECT = LIST + "projects/{}/"
SWEEP, SIMULATE, CARD = PROJECT + "escalate", PROJECT + "simulate", PROJECT + "contingency"
DRAW = CARD + "/drawdowns/{}"
BODY = {
    "POST " + REMOVE: {"ids": [FULL]},
    "PATCH " + MOVE: {"ids": [FULL], "status": "closed"},
    "PATCH " + LIST + "{risk_id}": {"title": "renamed"},
    "POST " + SWEEP.format("{project_id}"): {"threshold": None},
    "POST " + SIMULATE.format("{project_id}"): {"iterations": 1000},
    "POST " + DRAW.format("{project_id}", "{risk_id}"): {"amount": "60.505", "note": " a note "},
}
BASE = {"POST " + SIMULATE.format("{project_id}"): SIMULATE.format("{mine}")}


def left(changed: str, wanted: int, removed: int) -> Callable[[Any], bool]:
    return lambda body: (body["requested"], body[changed]) == (wanted, removed)


def batch(name: str, path: str, ids: list[str], did: int, who: str = "manager", **how: Any) -> Case:
    """A batch of risks. `did` is how many of them the person may reach."""
    removing = path == REMOVE
    body = how.pop("body", {"ids": ids} if removing else {"ids": ids, "status": "closed"})
    how.setdefault("expect", 200)
    if how["expect"] == 200 and "again" not in how and "together" not in how:
        table = f"{'DELETE' if removing else 'UPDATE'} oe_risk_register"
        how.setdefault("leaves", {table: did} if did else {})
        how.setdefault("check", left("deleted" if removing else "updated", len(ids), did))
    else:
        how.setdefault("leaves", {} if how["expect"] >= 400 else None)
    method = "POST" if removing else "PATCH"
    return Case(name, path, method=method, body=body, who=who, **how)


for path, word in ((REMOVE, "removed"), (MOVE, "moved")):
    CASES += [
        batch(f"two risks {word}", path, [FULL, BLANK], 2),
        batch(f"a risk {word} and a foreign one", path, [FULL, FOREIGN], 1),
        batch(f"a risk named twice {word}", path, [FULL, FULL], 1),
        batch(f"an unknown risk {word}", path, [UNKNOWN], 0),
        batch(f"risks {word} from outside the project", path, [FULL, BLANK], 0, "stranger"),
        batch(f"a foreign risk {word} by an administrator", path, [FOREIGN], 1, "admin"),
        batch(f"no risks {word}", path, [], 0, expect=422, by="python"),
        batch(f"no id {word}", path, ["first"], 0, expect=422, by="python"),
        batch(f"risks {word} twice", path, [FULL], 1, again=200),
        batch(f"risks {word} four times at once", path, [FULL, BLANK], 2, together=4, expect=0),
    ]
CASES += [
    batch("risks removed without the right", REMOVE, [FULL], 0, "ann", expect=403),
    batch("risks moved without the right", MOVE, [FULL], 0, "viewer", expect=403),
    batch("risks moved by an editor", MOVE, [FULL, BLANK], 2, "ann"),
    batch("risks moved to where they are", MOVE, [FULL], 1, body={"ids": [FULL], "status": "mitigating"}),
    batch("no such status", MOVE, [FULL], 0, body={"ids": [FULL], "status": "done"}, expect=400),
    batch(
        "no such status, German",
        MOVE,
        [FULL],
        0,
        body={"ids": [FULL], "status": "done"},
        expect=400,
        headers={"Accept-Language": "de"},
    ),
]


def remove(name: str, id: str, expect: int = 204, who: str = "manager", **how: Any) -> Case:
    # leaves=None: the rows of the subscribers
    return Case(name, LIST + id, method="DELETE", who=who, expect=expect, leaves=None, **how)


CASES += [
    remove("a risk removed", FULL, again=404),
    remove("a risk removed twice at once", BLANK, together=2, statuses=(204, 404), python_repeats=True),
    remove("a risk removed by an editor", FULL, 403, "ann", by="python"),
    remove("a risk removed from outside the project", FULL, 404, "stranger", by="python"),
    remove("a foreign risk removed", FOREIGN, 404, by="python"),
    remove("an unknown risk removed", UNKNOWN, 404, by="python"),
]


def told(events: int, **rows: int) -> dict[str, int]:
    """The rows of a change that publishes so many events without a subscriber of their own."""
    changed = {f"UPDATE {table}": count for table, count in rows.items()}
    return changed | {f"{kind} oe_integrations_delivery": events for kind in ("INSERT", "UPDATE") if events}


def edit(name: str, body: Any, id: str = FULL, expect: int = 200, **how: Any) -> Case:
    if expect >= 400 or not expect:
        how.setdefault("leaves", {})
    elif "leaves" not in how:
        how["leaves"] = told(1, oe_risk_register=1)
    return Case(f"risk {name}", LIST + id, method="PATCH", body=body, expect=expect, **how)


ALL = {
    "metadata": {"b": 1, "new": {"y": 1, "x": None}},
    "escalation_threshold": None,
    "currency": " USD ",
    "response_cost": "12.50",
    "owner_name": "  Bo ",
    "contingency_plan": "",
    "mitigation_strategy": "walls",
    "status": "monitoring",
    "impact_severity": "major",
    "impact_schedule_days": 36500,
    "impact_cost": 1000.25,
    "probability": 0.85,
    "category": "safety",
    "description": "Gr\u00fcn",
    "title": " new ",
}
CASES += [
    edit("renamed", {"title": " renamed "}, check=lambda body: body["title"] == "renamed"),
    edit(
        "with every field", ALL, check=lambda body: (body["risk_tier"], body["impact_cost"]) == ("critical", "1000.25")
    ),
    edit("with nothing", {}, leaves={}, check=full),
    edit("with an unknown field", {"code": "X"}, leaves={}, check=full),
    edit(
        "no longer severe", {"probability": 0.2}, leaves=told(1, oe_risk_register=2), check=lambda b: not b["escalated"]
    ),
    edit("still severe", {"probability": 1}, check=lambda body: body["probability_score"] == 5 and body["escalated"]),
    edit("without an owner", {"owner_user_id": None}, check=lambda body: body["owner_user_id"] is None),
    edit("with the owner it has", {"owner_user_id": "{ann}"}),
    # leaves=None: the rows of the notice
    edit("with a new owner", {"owner_user_id": "{ben}"}, leaves=None),
    edit("with an owner nobody knows", {"owner_user_id": UNKNOWN}, expect=0, by="python"),
    edit(
        "that got severe",
        {"probability": 0.9, "impact_severity": "critical"},
        BLANK,
        leaves=told(2, oe_risk_register=2),
        check=lambda body: body["escalation_trigger"] == "severity" and body["risk_score"] == 4.5,
    ),
    edit(
        "with a review that is overdue",
        {"metadata": {"next_review_date": "2020-01-02"}},
        BLANK,
        leaves=told(2, oe_risk_register=2),
        check=lambda body: body["escalation_trigger"] == "review_lapsed",
    ),
    edit(
        "with an overdue moment",
        {"metadata": {"next_review_at": None, "review_due_date": "2020-01-02T03:04:05+02:00"}},
        BLANK,
        leaves=told(2, oe_risk_register=2),
    ),
    edit("with a review to come", {"metadata": {"next_review_at": "2999-01-02T03:04:05Z"}}, BLANK),
    edit("with a review at no time", {"metadata": {"next_review_at": "soon"}}, BLANK, by="python"),
    edit("with its own threshold", {"escalation_threshold": 1}, BLANK, check=lambda body: not body["escalated"]),
    edit("mitigated without words", {"status": "mitigating"}, BLANK, 422),
    edit("mitigated without words, German", {"status": "mitigated"}, BLANK, 422, headers={"Accept-Language": "de"}),
    edit("mitigated with words", {"status": "mitigated", "mitigation_strategy": "a"}, BLANK),
    edit("without its mitigation", {"mitigation_strategy": " "}, expect=422),
    edit(
        "assessed without an owner",
        {"status": "assessed", "impact_severity": "high"},
        BLANK,
        check=lambda body: [found["rule_id"] for found in body["validation_warnings"]] == ["risk.owner_named"],
    ),
    edit(
        "dearer than the loss",
        {"impact_cost": "10", "response_cost": "10.01"},
        check=lambda b: b["validation_warnings"],
    ),
    edit("dearer, German", {"impact_cost": 10, "response_cost": 10.5}, headers={"Accept-Language": "de"}),
    edit("closed unexamined", {"status": "closed", "impact_severity": "major"}, BLANK),
    edit("without a title", {"title": " "}, expect=422, by="python"),
    edit("without a title at all", {"title": None}, expect=0, by="python"),
    edit("of no such severity", {"impact_severity": "huge"}, expect=422, by="python"),
    edit("more than certain", {"probability": 1.01}, expect=422, by="python"),
    edit("with a gain", {"impact_cost": -1}, expect=422, by="python"),
    edit("of an absurd size", {"impact_cost": "1000000000000000"}, expect=422, by="python"),
    edit("with a threshold of none", {"escalation_threshold": 0}, expect=422, by="python"),
    edit("changed by a reader", {"title": "a"}, expect=403, who="viewer"),
    edit("changed from outside the project", {"title": "a"}, expect=404, who="stranger"),
    edit("of a foreign project changed", {"title": "a"}, FOREIGN, 404),
    edit("of a foreign project changed by an administrator", {"title": "a"}, FOREIGN, who="admin"),
    edit("unknown changed", {"title": "a"}, UNKNOWN, 404),
    edit("changed twice", {"probability": 0.9, "impact_severity": "critical"}, BLANK, leaves=None, again=200),
    edit("changed four times at once", {"title": "b"}, leaves=None, together=4, expect=0),
]


async def sweepable(world: World) -> None:
    for at, values in enumerate(
        (
            {"probability_score": 4, "impact_score_cost": 4},
            {"probability_score": 3, "impact_score_cost": 5},
            {"probability_score": 1, "impact_score_cost": 2, "escalation_threshold": 2},
            {"metadata": json.dumps({"next_review_at": "2020-01-02T03:04:05"}), "owner_user_id": world.people["ben"]},
            {"probability_score": 5, "impact_score_cost": 5, "escalated": True},
            {
                "probability_score": 5,
                "impact_score_cost": 5,
                "mitigation_actions": json.dumps([{"description": "kept", "auto_escalation": True}]),
            },
        )
    ):
        row = {**PLAIN, "project_id": world.projects["foreign"], "code": f"E-{at}", "title": f"swept {at}"}
        await world.add(TABLES[0], **{**row, "created_at": OLD - timedelta(minutes=at + 1), **values})


def sweep(name: str, body: Any, project: str = "foreign", expect: int = 200, who: str = "admin", **how: Any) -> Case:
    how.setdefault("leaves", {})
    path = SWEEP.format(f"{{{project}}}")
    return Case(f"sweep {name}", path, method="POST", body=body, expect=expect, who=who, **how)


def swept(escalated: int, **triggers: int) -> Callable[[Any], bool]:
    return lambda body: (body["escalated"], body["triggers"]) == (escalated, triggers)


CASES += [
    sweep("that finds nothing", {}, "shared", who="manager", check=swept(0)),
    sweep(
        "of severe risks",
        {},
        before=sweepable,
        unordered=True,
        leaves=told(4, oe_risk_register=4),
        check=swept(4, severity=3, review_lapsed=1),
    ),
    sweep(
        "with a lower threshold",
        {"threshold": 15},
        unordered=True,
        leaves=told(5, oe_risk_register=5),
        check=swept(5, severity=4, review_lapsed=1),
    ),
    sweep("twice", {}, unordered=True, leaves=None, again=200),
    sweep("with a threshold beyond the scale", {"threshold": 26}, expect=422, by="python"),
    sweep("without the right", {}, "shared", 403, "ann"),
    sweep("from outside the project", {}, "foreign", 404, "stranger"),
]


def simulate(name: str, body: Any, project: str = "mine", expect: int = 200, **how: Any) -> Case:
    if expect >= 400:
        how.setdefault("leaves", {})
    path = SIMULATE.format(f"{{{project}}}")
    return Case(f"simulation {name}", path, method="POST", body=body, expect=expect, **how)


async def spread(world: World) -> None:
    """One risk with a range. Every other one of the project is closed, so it is the only one that is drawn."""
    await world.db.execute(
        "UPDATE oe_risk_register SET status = 'closed' WHERE project_id = $1", world.projects["mine"]
    )
    row = {**PLAIN, "project_id": world.projects["mine"], "title": "spread", "created_at": OLD, "probability_score": 5}
    row |= {"cost_p10": 100, "cost_p50": 200, "cost_p90": 400, "schedule_p10": 9, "schedule_p90": 2}
    await world.add(TABLES[0], **{**row, "impact_cost": "1", "impact_schedule_days": 5})


NUMBER = r"\b\d+(?:\.\d+)?\b"
CASES += [
    simulate(
        "of several currencies", {"iterations": 1000}, check=lambda b: b["mixed_currency"] and b["p50_cost"] is None
    ),
    simulate(
        "of the costs of several currencies", {"iterations": 1000, "mode": "cost"}, check=lambda b: not b["tornado"]
    ),
    simulate("of the days", {"iterations": 1234, "mode": "schedule", "confidence": 99}),
    simulate(
        "of one currency",
        {"iterations": 1000, "confidence": 50, "range_low_pct": 0, "range_high_pct": 0.0},
        "foreign",
        who="admin",
        check=lambda body: body["p50_cost"] == body["target_cost"] and len(body["histogram_bins"]) == 1,
    ),
    simulate("of costs alone", {"mode": "cost", "iterations": 1000}, "company", who="lead"),
    simulate("with a range of nothing", {"iterations": 1000, "range_low_pct": 91}, expect=422, by="python"),
    simulate("of few runs", {"iterations": 999}, expect=422, by="python"),
    simulate("of no such kind", {"mode": "money"}, expect=422, by="python"),
    simulate("by a reader", {}, "shared", 403, who="viewer"),
    simulate("from outside the project", {"iterations": 1000}, "foreign", 404, who="stranger"),
    simulate("of an unknown project", {"iterations": 1000}, "unknown", 404),
]


def draw(name: str, body: Any, project: str = "foreign", risk: str = "", expect: int = 200, **how: Any) -> Case:
    """A drawdown is confirmed, or taken back where there is no body."""
    how = {"who": "admin", "method": "DELETE" if body is None else "POST"} | how
    how.setdefault("leaves", {} if expect >= 400 else told(1, oe_finance_budget=1))
    path = DRAW.format(f"{{{project}}}", risk or f"{{occurred_{project}}}")
    return Case(f"drawdown {name}", path, body=body, expect=expect, **how)


def card(name: str, project: str, **how: Any) -> Case:
    return Case(f"contingency {name}", CARD.format(f"{{{project}}}"), **how)


async def rates(world: World) -> None:
    await world.db.execute(
        "UPDATE oe_projects_project SET currency = 'EUR', fx_rates = "
        """'[{"code": "jpy", "rate": "0.0061"}, {"code": "KWD", "rate": 3.05}, {"code": "CHF", "rate": 0}]' """
        "WHERE id = $1",
        world.projects["mine"],
    )


async def matrix_on(world: World) -> None:
    await world.fill("oe_commitment_matrix", project_id=world.projects["company"], enforcement="block")


DRAWN, AMOUNT = "{risk_id_foreign}", {"amount": "60.505", "note": " a note "}
CASES += [
    draw("confirmed", AMOUNT, "shared", "{risk_id_shared}", who="manager", check=lambda b: b["drawn"] == "60.51"),
    draw("of a second risk", AMOUNT, check=lambda body: body["drawn"] == "110.51" and body["pending"] == []),
    draw("of the same amount again", {"amount": 50, "note": "first"}, risk=DRAWN, leaves={}),
    draw("of another amount", {"amount": 50.5}, risk=DRAWN, check=lambda body: body["drawn"] == "50.50"),
    draw("of more than there is", {"amount": "99999"}, check=lambda body: body["state"] == "overdrawn"),
    draw("from a chosen line", {"amount": 1, "budget_id": "{line_foreign}"}),
    draw("from a line of another project", {"amount": 1, "budget_id": "{line_own}"}, expect=404),
    draw("from one of several lines", {"amount": 1}, "mine", expect=422),
    draw("from the second line", {"amount": "1.005", "budget_id": "{line_b}"}, "mine"),
    draw("for an open risk", {"amount": 1}, risk=FOREIGN, expect=409),
    draw("for an open risk, German", {"amount": 1}, risk=FOREIGN, expect=409, headers={"Accept-Language": "de"}),
    draw("for a risk of another project", {"amount": 1}, risk=FULL, expect=404),
    draw("for an unknown risk", {"amount": 1}, risk=UNKNOWN, expect=404),
    draw("of nothing", {"amount": 0}, expect=422, by="python"),
    draw("without the right", {"amount": 1}, "shared", FULL, 403, who="ann"),
    draw("from outside the project", {"amount": 1}, expect=404, who="stranger"),
    draw("confirmed twice", {"amount": 3}, leaves=told(1, oe_finance_budget=1), again=200),
    draw("taken back", None, risk=DRAWN, check=lambda body: body["drawn"] == "0.00" and len(body["pending"]) == 2),
    draw("taken back twice", None, risk=DRAWN, again=404),
    draw("taken back that was never made", None, expect=404),
    draw("taken back without the right", None, "shared", "{risk_id_shared}", 403, who="ann"),
    draw("taken back from outside the project", None, risk=DRAWN, expect=404, who="stranger"),
    card("of one currency", "foreign", who="admin", check=lambda body: body["percentile_method"] == "exact"),
    card("of a few risks", "company", who="lead", check=lambda body: body["state"] == "covered"),
    card("of many risks", "shared"),
    card("of several currencies", "mine", check=lambda body: body["currency"] == ""),
    card("from outside the project", "foreign", who="stranger", expect=404),
    # From here on the rows of the seed are changed.
    draw("that the release matrix has a say on", {"amount": 1}, "company", before=matrix_on, expect=409, by="python"),
    card(
        "with rates",
        "mine",
        before=rates,
        check=lambda body: body["currency"] == "EUR" and not body["missing_fx_rates"],
    ),
    draw("in a project with rates", {"amount": "1.005", "budget_id": "{line_a}"}, "mine"),
    simulate(
        "with a range",
        {"iterations": 1000},
        before=spread,
        random=NUMBER,
        check=lambda body: 100 <= float(body["p50_cost"]) < float(body["p95_cost"]) <= 400,
    ),
]
