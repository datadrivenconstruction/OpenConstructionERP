"""Lines matched against a cost base, their queue, and the rulings people gave on them."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from kit import Case, Reader, World

TABLES = ["oe_cost_match_decision", "oe_cost_match_result", "oe_cost_match_run"]
ROOT = "/api/v1/cost-match/"
NOBODY = "00000000-0000-4000-8000-000000000000"
BASE = {
    ROOT + "runs/{run_id}": ROOT + "runs/{match_shared}",
    ROOT + "runs/{run_id}/results": ROOT + "runs/{match_shared}/results",
    ROOT + "runs/{run_id}/review-queue": ROOT + "runs/{match_shared}/review-queue",
    ROOT + "results/{result_id}": ROOT + "results/{match_line}",
    ROOT + "results/{result_id}/decisions": ROOT + "results/{match_line}/decisions",
}
LARGE = [
    ROOT + "runs/?project_id={mine}",
    ROOT + "runs/{match_large}/results?limit=500&locale=de",
    ROOT + "runs/{match_large}/review-queue",
]


def at(minute: int) -> dict[str, datetime]:
    made = datetime(2026, 3, 3, 10, 0, 0, 40 if minute % 2 else 0, tzinfo=UTC) + timedelta(minutes=minute)
    return {"created_at": made, "updated_at": made}


OTHERS = (
    '[{"cost_item_id": "00000000-0000-4000-8000-000000000001", "code": "A.1", "description": "Béton", "unit": "m3", '
    '"rate": "120.5000", "currency": "EUR", "confidence": "0.4200", "band": "low", "reason_codes": ["unit_match"]}, '
    '{"code": "A.2", "rate": null, "more": 1}]'
)


async def seed(world: World) -> None:
    ann = world.people["ann"]
    texts = {
        "source_ref": "",
        "source_unit": "",
        "suggested_code": "",
        "suggested_description": "",
        "suggested_unit": "",
        "suggested_currency": "",
        "hint_code": "",
    }

    async def run(project: str, minute: int, **values: Any) -> str:
        fields = {
            "name": f"Los {minute}",
            "source_label": "",
            "source_locale": "de",
            "cost_source": "cwicr",
            "status": "matched",
            "item_count": 0,
            "candidate_limit": 40,
            **at(minute),
            **values,
        }
        return await world.add("oe_cost_match_run", project_id=world.projects[project], **fields)

    async def line(project: str, of: str, number: int, tier: str, state: str = "pending", **values: Any) -> str:
        fields = {
            **texts,
            "source_description": f"Beton {number}",
            "tier": tier,
            "confidence": Decimal("0"),
            "tie": False,
            "decision_state": state,
            **at(number),
            **values,
        }
        return await world.add(
            "oe_cost_match_result", run_id=of, project_id=world.projects[project], line_no=number, **fields
        )

    main = await run(
        "shared",
        1,
        source_label="Bieter „Nord“",
        region="DE_BERLIN",
        catalog_id=NOBODY,
        item_count=6,
        created_by=ann,
        tenant_id=NOBODY,
        notes="",
    )
    await run("shared", 2, status="closed")
    chosen = await line(
        "shared",
        main,
        1,
        "high_confidence",
        "overridden",
        source_ref="01.02",
        source_unit="m³",
        source_quantity=Decimal("12.5"),
        confidence=Decimal("0.875"),
        tie=True,
        reason_codes='["partial_overlap", "unit_match"]',
        factors='{"coverage": 0.75, "unit": 1, "z": 0.30000000000000004}',
        alternatives=OTHERS,
        suggested_cost_item_id=NOBODY,
        suggested_code="B-1",
        suggested_description="Stahlbeton",
        suggested_unit="m3",
        suggested_rate=Decimal("99.9"),
        suggested_currency="EUR",
    )
    for seq, decision in ((2, "overridden"), (1, "rejected")):
        await world.add(
            "oe_cost_match_decision",
            result_id=chosen,
            run_id=main,
            seq=seq,
            decision=decision,
            tier_at_decision="high_confidence",
            confidence_at_decision=Decimal("0.875"),
            decided_cost_item_id=NOBODY if seq == 2 else None,
            decided_code="C-3" if seq == 2 else "",
            decided_description="",
            decided_unit="",
            decided_rate=Decimal("101") if seq == 2 else None,
            decided_currency="",
            decided_by=ann if seq == 2 else None,
            note="passt „so“" if seq == 2 else None,
            **at(seq),
        )
    await line(
        "shared", main, 3, "needs_review", reason_codes='["weak_overlap", "unit_unknown"]', factors='{"a": true}'
    )
    empty = await line("shared", main, 2, "unmatched", hint_code="no_candidates")
    await line("shared", main, 4, "exact", "confirmed", reason_codes='["exact_match"]')
    await line("shared", main, 5, "unmatched", "rejected", hint_code="empty_query")
    # Python makes a phrase of a code it has no sentence for.
    odd_run = await run("own", 1)
    await line("own", odd_run, 1, "unmatched", hint_code="odd_code")
    runs = {"shared": main, "own": odd_run}
    for project in ("company", "archived", "foreign"):
        runs[project] = await run(project, 1)
        await line(project, runs[project], 1, "exact")
    large = await run("mine", 1)
    for number in range(min(world.scale, 5000)):
        await line(
            "mine",
            large,
            number,
            ("exact", "needs_review", "unmatched")[number % 3],
            reason_codes='["strong_overlap", "unit_mismatch"]',
            factors='{"coverage": 0.5}',
            alternatives=OTHERS,
        )
    world.objects |= {f"match_{project}": row for project, row in runs.items()}
    world.objects |= {"match_line": chosen, "match_empty": empty, "match_large": large}


P = "?project_id={shared}"
RESULTS = ROOT + "runs/{match_shared}/results"
EMPTY = [Case("no runs", ROOT + "runs/" + P, check=lambda body: body == [])]
CASES = [
    Case(
        "runs",
        ROOT + "runs/" + P,
        check=lambda body: (
            [row["counts"]["total"] for row in body] == [0, 5] and body[1]["counts"]["queue_length"] == 2
        ),
    ),
    Case("closed runs", ROOT + "runs/" + P + "&status=closed", check=lambda body: len(body) == 1),
    Case("runs of any status", ROOT + "runs/" + P + "&status=&limit=1&offset=1", check=lambda body: len(body) == 1),
    Case("too many runs", ROOT + "runs/" + P + "&limit=201", expect=422, by="python"),
    Case("runs of a foreign project", ROOT + "runs/" + P, who="stranger", expect=404),
    Case("one run", ROOT + "runs/{match_shared}", check=lambda body: body["counts"]["rejected"] == 1),
    Case("one run, stranger", ROOT + "runs/{match_shared}", who="stranger", expect=404),
    Case("no run", ROOT + "runs/" + NOBODY, expect=404, by="python"),
    Case("lines", RESULTS, check=lambda body: [row["line_no"] for row in body["items"]] == [1, 2, 3, 4, 5]),
    Case("the module is there", ROOT + "cost-match/_health", check=lambda body: body["status"] == "healthy"),
    Case("a page of lines", RESULTS + "?offset=1&limit=2", check=lambda body: body["total"] == 5),
    Case(
        "lines in German", RESULTS + "?locale=DE_at", check=lambda body: "Einheiten" in body["items"][0]["explanation"]
    ),
    Case("lines in simplified Chinese", RESULTS + "?locale=zh-Hans-TW"),
    Case("lines in traditional Chinese", RESULTS + "?locale=zh-TW"),
    Case("lines in no language", RESULTS + "?locale="),
    Case("ruled lines", RESULTS + "?tier=unmatched&decision_state=rejected", check=lambda body: body["total"] == 1),
    Case("lines, empty filters", RESULTS + "?tier=&decision_state=", check=lambda body: body["total"] == 5),
    Case("lines of an unknown tier", RESULTS + "?tier=good", expect=422, by="python"),
    Case("lines, stranger", RESULTS + "?tier=good", who="stranger", expect=404),
    Case(
        "lines that wait",
        ROOT + "runs/{match_shared}/review-queue?locale=fr",
        check=lambda body: [row["line_no"] for row in body["items"]] == [2, 3],
    ),
    Case("lines that wait, stranger", ROOT + "runs/{match_shared}/review-queue", who="stranger", expect=404),
    Case("a code without a sentence", ROOT + "runs/{match_own}/results", who="lead", by="python"),
    Case(
        "one line",
        ROOT + "results/{match_line}",
        check=lambda body: [row["seq"] for row in body["decisions"]] == [1, 2] and len(body["alternatives"]) == 2,
    ),
    Case("one line without an offer", ROOT + "results/{match_empty}?locale=ru", check=lambda body: body["hint"]),
    Case("one line, stranger", ROOT + "results/{match_line}", who="stranger", expect=404),
    Case("no line", ROOT + "results/" + NOBODY, expect=404, by="python"),
    Case("rulings", ROOT + "results/{match_line}/decisions", check=lambda body: len(body) == 2),
    Case("no rulings", ROOT + "results/{match_empty}/decisions", check=lambda body: body == []),
    Case("rulings, stranger", ROOT + "results/{match_line}/decisions", who="stranger", expect=404),
]


# -- update_run, delete_run ----------------------------------------------------------------------

RUNS = "oe_cost_match_run"
MINE_RUN, THEIR_RUN = (f"c0570000-0000-4000-8000-0000000000{n:02}" for n in (1, 2))
_read_seed = seed


async def seed(world: World) -> None:  # noqa: F811
    await _read_seed(world)
    for id, project in ((MINE_RUN, "mine"), (THEIR_RUN, "foreign")):
        await world.fill(
            RUNS, id=id, project_id=world.projects[project], name="Before", source_label="a.xlsx",
            status="matched", notes="n",
        )  # fmt: skip


ONE_RUN = ROOT + "runs/{run_id}"
BASE |= {"PATCH " + ONE_RUN: ROOT + "runs/" + MINE_RUN, "DELETE " + ONE_RUN: ROOT + "runs/" + MINE_RUN}
BODY = {"PATCH " + ONE_RUN: {"name": "After"}}
READERS = {f"{method} {ONE_RUN}": Reader(("ann",), refused=404, by="rust") for method in ("PATCH", "DELETE")}


def on_run(name: str, method: str, expect: int, id: str = MINE_RUN, **how: Any) -> Case:
    if expect not in (200, 204, 0):
        how.setdefault("leaves", {})
    return Case(name, ROOT + "runs/" + id, method=method, expect=expect, **how)


CHANGED, GONE = {f"UPDATE {RUNS}": 1}, {f"DELETE {RUNS}": 1}
UNKNOWN_RUN = "c0570000-0000-4000-8000-000000000099"
CASES = [
    *CASES,
    on_run("every field", "PATCH", 200, body={"name": " Neu ", "status": "closed", "notes": None}, leaves=CHANGED),
    on_run("nulls that are skipped", "PATCH", 200, body={"name": None, "status": None}, leaves={}),
    on_run("the same values", "PATCH", 200, body={"name": "Before"}, leaves={}),
    on_run("a wrong status", "PATCH", 422, body={"status": "open"}, by="python"),
    on_run("a foreign run changed", "PATCH", 404, THEIR_RUN, body={"name": "x"}),
    on_run("an unknown run changed", "PATCH", 404, UNKNOWN_RUN, body={"name": "x"}, by="python"),
    on_run("changed twice", "PATCH", 200, body={"name": "x"}, again=200),
    on_run("changed at once", "PATCH", 200, body={"name": "x"}, together=4),
    on_run("a run deleted", "DELETE", 204, leaves=GONE),
    on_run("a foreign run deleted", "DELETE", 404, THEIR_RUN),
    on_run("an unknown run deleted", "DELETE", 404, UNKNOWN_RUN, by="python"),
    on_run("deleted twice", "DELETE", 204, again=404),
    on_run("deleted at once", "DELETE", 0, together=4, statuses=(204, 404), leaves=GONE),
]


# -- validate_run, validate_result ----------------------------------------------------------------

LINES, RULINGS = "oe_cost_match_result", "oe_cost_match_decision"
BAD_RUN, BARE_RUN = "c0570000-0000-4000-8000-000000000010", "c0570000-0000-4000-8000-000000000011"
LINE = "c0570000-0000-4000-8000-0000000001{:02}"
_write_seed = seed


async def seed(world: World) -> None:  # noqa: F811
    """A batch that breaks every rule, one fault to a line where that is possible."""
    await _write_seed(world)
    mine, ann = world.projects["mine"], world.people["ann"]
    for id in (BAD_RUN, BARE_RUN):
        await world.fill(RUNS, id=id, project_id=mine, name="Checked", source_label="", status="matched", notes="")
    ruled: dict[int, tuple[dict[str, Any], dict[str, Any] | None]] = {
        1: ({"source_description": "  ", "source_ref": "01", "source_unit": ""}, None),
        2: (
            {"source_description": "Béton  C30/37", "source_unit": "m²", "decision_state": "confirmed", "tie": True,
             "alternatives": OTHERS, "suggested_code": "B-1", "source_quantity": Decimal("2.5")},
            {"decided_code": "B-1", "decided_unit": "m3", "decided_rate": Decimal("10"), "decided_currency": "EUR",
             "confidence_at_decision": Decimal("0.4"), "decided_by": ann},
        ),
        3: (
            {"source_description": "beton c30 37", "source_unit": "cu yd", "decision_state": "overridden",
             "source_quantity": Decimal("1")},
            {"decided_code": "B-2", "decided_unit": "m³", "decided_rate": Decimal("0"), "decided_currency": "usd"},
        ),
        4: (
            {"source_description": "Dämmung " * 9, "source_unit": "sack", "decision_state": "overridden",
             "source_quantity": Decimal("0")},
            {"decided_code": "D", "decided_unit": "m2", "decided_currency": "", "decided_by": ann},
        ),
        5: (
            {"source_description": "Stahl", "source_unit": "t", "decision_state": "confirmed",
             "confidence": Decimal("0.45"), "source_quantity": Decimal("7")},
            None,
        ),
        6: ({"source_description": "Tür", "source_unit": "Stück", "decision_state": "rejected"}, {"decided_by": ann}),
        7: (
            {"source_description": "Schalung", "source_unit": "qm", "decision_state": "confirmed",
             "source_quantity": Decimal("3")},
            {"decided_cost_item_id": NOBODY, "decided_code": "S", "decided_unit": "m2", "decided_rate": Decimal("4.5"),
             "decided_currency": "EUR", "confidence_at_decision": Decimal("0.9"), "decided_by": ann},
        ),
    }  # fmt: skip
    for number, (line, ruling) in ruled.items():
        blank = dict.fromkeys(
            ("source_ref", "suggested_code", "suggested_description", "suggested_unit", "suggested_currency",
             "hint_code"), "",
        )  # fmt: skip
        await world.add(
            LINES, **{"id": LINE.format(number), "run_id": BAD_RUN, "project_id": mine, "line_no": number,
                      "tier": "needs_review", "confidence": Decimal("0"), "tie": False, "decision_state": "pending",
                      **blank, **at(number), **line},
        )  # fmt: skip
        if ruling is not None:
            none = {"decided_code": "", "decided_description": "", "decided_unit": "", "decided_currency": ""}
            await world.add(
                RULINGS, **{"result_id": LINE.format(number), "run_id": BAD_RUN, "seq": 1,
                            "decision": line["decision_state"], "tier_at_decision": "needs_review",
                            "confidence_at_decision": Decimal("0.5"), **none, **at(number), **ruling},
            )  # fmt: skip


def judged(name: str, path: str, expect: int = 200, **how: Any) -> Case:
    return Case("rules, " + name, ROOT + path + "/validate", method="POST", expect=expect, leaves={}, **how)


def broken(status: str, *rules: str) -> Any:
    wanted = ["cost_match." + rule for rule in rules]
    return lambda body: body["status"] == status and [one["rule_id"] for one in body["findings"]] == wanted


BASE |= {
    f"POST {ROOT}runs/{{run_id}}/validate": ROOT + "runs/{match_shared}/validate",
    f"POST {ROOT}results/{{result_id}}/validate": ROOT + "results/{match_line}/validate",
}
FAULTS: dict[int, tuple[str, ...]] = {
    1: ("errors", "source_description_present", "source_unit_present", "quantity_present"),
    2: ("errors", "unit_dimension_matches", "confidence_above_floor", "tie_resolved_by_reviewer"),
    3: ("errors", "rate_present", "decision_has_reviewer"),
    4: ("errors", "rate_present", "quantity_present"),
    5: ("errors", "rate_present", "decision_has_reviewer"),
    6: ("info", "quantity_present"),
    7: ("passed",),
}
CASES += [
    judged("a batch", "runs/{match_shared}"),
    judged(
        "a batch with every fault",
        "runs/" + BAD_RUN,
        check=lambda body: (
            [one["rule_id"] for one in body["findings"][:3]]
            == [
                "cost_match." + rule
                for rule in ("currency_consistent", "duplicate_lines_agree", "review_queue_cleared")
            ]
            and len(body["findings"]) == 3 + sum(len(rules) - 1 for rules in FAULTS.values())
        ),
    ),
    judged("a batch without lines", "runs/" + BARE_RUN, check=broken("passed")),
    judged("a foreign batch", "runs/" + THEIR_RUN, 404),
    judged("an unknown batch", "runs/" + UNKNOWN_RUN, 404, by="python"),
    *[judged(f"line {n}", "results/" + LINE.format(n), check=broken(*rules)) for n, rules in FAULTS.items()],
    judged("a line overridden", "results/{match_line}", headers={"Accept-Language": "de"}),
    judged("a line that waits", "results/{match_empty}"),
    judged("a line, stranger", "results/{match_line}", 404, who="stranger"),
    judged("an unknown line", "results/" + NOBODY, 404, by="python"),
]
