"""Procurement concept: what a package can be linked to, framework agreements, profiles, gates and rule snapshots."""

import hashlib
import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import catalogues
from kit import Case, Reader, World

# The bills go into the project of another company: other case files look into the shared one.
TABLES = [
    "oe_procurement_concept_reference",
    "oe_procurement_concept_candidate",
    "oe_procurement_concept_sounding",
    "oe_procurement_concept_rule_override",
    "oe_procurement_concept_rule_snapshot",
    "oe_procurement_concept_prequal_profile",
    "oe_procurement_concept_award_package",
    "oe_procurement_concept_framework",
    "oe_procurement_concept_profile_confirmation",
    "oe_delivery_model_package",
    "oe_tendering_package",
    "oe_boq_position",
    "oe_boq_boq",
    "oe_procurement_concept_concept",
    *catalogues.TABLES,
]
KIND = "procurement_procedures"
CATALOGUES = "/api/v1/procurement-concept/catalogues"
OWN = "ca7a0003-0000-4000-8000-00000000000{}"
SHIPPED = Path(__file__).parents[3] / "backend/app/modules/procurement_concept/catalogues/neutral.json"
ROOT = "/api/v1/procurement-concept/projects/"
COMPANY_REFS = ROOT + "{company}/cost-refs"
COMPANY_TENDERS = ROOT + "{company}/tender-packages"
START = datetime(2026, 3, 1, 8, 30, 15, tzinfo=UTC)
ID = "9c000000-0000-4000-8000-{:012d}"
BILL = ID.format(1)


async def seed(world: World) -> None:
    # Python reads the published ones by their model, so the body has to be a real one.
    body = json.loads(SHIPPED.read_text(encoding="utf-8"))
    await catalogues.add(world, OWN.format(1), "ann", KIND, "draft", draft=body)
    await catalogues.add(world, OWN.format(2), "lead", KIND, "published", draft=body, versions=(body,))
    for name in ("shared", "own", "company", "foreign", "archived", "mine"):
        await world.add(
            "oe_procurement_concept_concept",
            project_id=world.projects[name],
            jurisdiction="neutral",
            client_type="private",
            public_client=False,
            vat_rate_pct=Decimal(0),
            state="draft",
            release_gate_code="",
            version=1,
            catalogue_source="shipped",
            catalogue_id="de_national" if name == "own" else "neutral",
            catalogue_version=1,
        )
        world.objects[f"package_id_{name}"] = await world.fill(
            PACKAGE, project_id=world.projects[name], state="planned"
        )
    await agreements(world)
    await confirmations(world)
    await steered(world)
    project = world.projects["company"]
    for number, name in ((1, "Rohbau Süd"), (2, "Ausbau")):
        await world.add(
            "oe_boq_boq",
            id=ID.format(number),
            project_id=project,
            name=name,
            description="",
            status="draft",
            is_locked=False,
            metadata="{}",
        )

    async def line(at: int, unit: str, bill: str = BILL, **values: Any) -> str:
        row = {
            "id": ID.format(100 + at),
            "boq_id": bill,
            "ordinal": f"{at:02}",
            "description": f"line {at} «Ü»",
            "unit": unit,
            "quantity": "0",
            "unit_rate": "0",
            "total": "0",
            "classification": "{}",
            "source": "manual",
            "cad_element_ids": "[]",
            "validation_status": "pending",
            "metadata": "{}",
            "sort_order": at,
            "version": 1,
        }
        return await world.add("oe_boq_position", **{**row, **values})

    first = await line(1, "section")
    await line(2, "m2", parent_id=first)
    await line(3, "m3", parent_id=first)
    await line(4, "  Section ")
    await line(5, "")
    await line(6, "psch")
    await line(7, "section", bill=ID.format(2))

    tenders = {}
    for at, (name, status, deadline) in enumerate(
        (("Fenster", "draft", None), ("Dach", "issued", "2026-05-01"), ("Estrich «Ü»", "draft", "")), start=1
    ):
        tenders[name] = await world.add(
            "oe_tendering_package",
            id=ID.format(200 + at),
            project_id=project,
            name=name,
            description="",
            status=status,
            deadline=deadline,
            metadata="{}",
        )
    for code, order, kind, linked in (
        ("P-1", 2, "tender_package", "Dach"),
        ("P-2", 1, "tender_package", "Dach"),
        ("P-3", 3, "rfq", "Fenster"),
    ):
        await world.add(
            "oe_delivery_model_package",
            project_id=project,
            code=code,
            kind="trade",
            sort_order=order,
            link_kind=kind,
            link_id=tenders[linked],
        )


EMPTY = [
    Case(
        "no sections", COMPANY_REFS, who="lead", check=lambda b: b == {"items": [], "total": 0, "offset": 0, "limit": 0}
    ),
    Case("no tender packages", COMPANY_TENDERS, who="lead", check=lambda b: b["total"] == 0),
]
CASES = [
    Case("sections, a shared project", ROOT + "{shared}/cost-refs"),
    Case("tenders, a shared project", ROOT + "{shared}/tender-packages"),
    Case(
        "sections of the bills",
        COMPANY_REFS,
        who="lead",
        check=lambda b: (
            [(r["code"], r["positions"]) for r in b["items"]] == [("07", 0), ("01", 2), ("04", 0), ("05", 0)]
        ),
    ),
    Case(
        "tender packages with their links",
        COMPANY_TENDERS,
        who="lead",
        check=lambda b: (
            # Other modules have tenders in this project too.
            [
                (t["name"], t["linked_package_code"], t["can"]["link"]["allowed"])
                for t in b["items"]
                if t["name"] in ("Dach", "Estrich «Ü»", "Fenster")
            ]
            == [("Dach", "P-1", False), ("Estrich «Ü»", None, True), ("Fenster", None, True)]
        ),
    ),
    Case("sections, German", COMPANY_REFS, who="lead", headers={"Accept-Language": "de"}),
    Case("sections of a foreign company", COMPANY_REFS, who="clerk", expect=404),
    Case("tenders of a foreign company", COMPANY_TENDERS, who="stranger", expect=404),
]

PINNED = ROOT + "{}/catalogue"
CASES += [
    *catalogues.listed(CATALOGUES, 5, own=1),
    Case("catalogues with a published one", CATALOGUES, who="lead", by="python"),
    Case("pinned catalogue of a country", PINNED.format("{own}"), who="lead", check=lambda b: b["id"] == "de_national"),
    *catalogues.pinned("oe_procurement_concept_concept", PINNED, 404),
]

PACKAGE = "oe_procurement_concept_award_package"
AGREEMENTS = "/api/v1/procurement-concept/frameworks"
PROFILE = "/api/v1/procurement-concept/profiles/"
ANNS, LEADS, BENS, BARE = (ID.format(i) for i in (601, 602, 603, 604))
UNKNOWN = "00000000-0000-4000-8000-000000000000"
GERMAN = {"Accept-Language": "de"}
BASE = {
    AGREEMENTS: AGREEMENTS,
    AGREEMENTS + "/{framework_id}": f"{AGREEMENTS}/{ANNS}",
    AGREEMENTS + "/{framework_id}/ledger": f"{AGREEMENTS}/{ANNS}/ledger",
    PROFILE + "{code}/values": PROFILE + "DE/values?day=2026-03-01",
}
READERS = dict.fromkeys(
    (AGREEMENTS + "/{framework_id}", AGREEMENTS + "/{framework_id}/ledger"),
    Reader(("ann",), refused=404, admin=False, by="rust"),
)

#: A project apart, for the rows in the tables of other modules.
APART = ID.format(900)
TOLD = ROOT + "{plan}/"
AREA, FRAME, CHANGE, LIVE, GONE, USED, SPARE = (ID.format(i) for i in (901, 902, 903, 911, 912, 921, 922))
OTHER_DOCUMENT = ID.format(904)


async def agreements(world: World) -> None:
    for key, who, code, values in (
        (ANNS, "ann", "FA-2", {"state": "active", "max_value": Decimal("100000.50"), "currency": "eur"}),
        (BARE, "ann", "FA-1", {"state": "draft", "currency": "CHF"}),
        (ID.format(605), "ann", "FA-3", {"state": "terminated", "currency": "EUR"}),
        (LEADS, "lead", "FA-1", {"state": "exhausted", "max_value": Decimal("5"), "currency": "EUR"}),
        (BENS, "ben", "FA-1", {"state": "active", "currency": "EUR"}),
    ):
        await world.fill(
            "oe_procurement_concept_framework",
            id=key,
            tenant_id=world.people[who],
            code=code,
            title=f"Rahmen {code} «Ü»",
            package_kinds='["trade"]',
            lots='[{"b": 1, "a": "x"}]',
            call_off_mode="direct",
            **values,
        )


async def confirmations(world: World) -> None:
    from app.modules.procurement_concept.profile_service import exported_profiles

    profiles = exported_profiles()
    for who, code, at, more in (
        ("ann", "DE", 0, {"note": "geprüft «Ü»", "confirmed_by": world.people["manager"]}),
        ("ann", "EU", 0, {}),
        ("ann", "EU", 1, {"value_hash": "0" * 64}),
        ("ben", "EU", 1, {}),
        ("ben", "GB", 0, {}),
    ):
        entry = profiles[code]["values"][at]
        row = {"value_hash": entry["value_hash"], "source_checked": "https://example.org/a", **more}
        await world.fill(
            "oe_procurement_concept_profile_confirmation",
            tenant_id=world.people[who],
            jurisdiction=code,
            path=entry["path"],
            confirmed_at=START,
            **row,
        )


async def snapshots(world: World) -> None:
    """Three of one package: as it was taken, changed since, and without a result."""
    for number, (result, spoiled) in enumerate(
        (
            ({"catalogue_review_status": "verified", "ü": [1, 2.5, None]}, False),
            ({"outcome": "warn"}, True),
            (None, False),
        )
    ):
        inputs, rules = {"value": "1000.00", "b": True, "a": {"z": 1, "y": "«"}}, [{"code": "limit", "at": number}]
        content = {
            "procedure_code": "open",
            "catalogue": ["shipped", "neutral", 1],
            "checked_on": "2026-03-01",
            "inputs": inputs,
            "rules": rules,
            "result": result,
        }
        raw = json.dumps(content, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        key = await world.fill(
            "oe_procurement_concept_rule_snapshot",
            id=ID.format(930 + number),
            project_id=APART,
            package_id=LIVE,
            procedure_code="open",
            catalogue_source="shipped",
            catalogue_id="neutral",
            catalogue_version=1,
            checked_on="2026-03-01",
            inputs=json.dumps(inputs),
            rules=json.dumps(rules),
            result=json.dumps(result),
            digest=hashlib.sha256((raw + " " * spoiled).encode()).hexdigest(),
            taken_by=world.people["ann"] if number else None,
            created_at=START.replace(day=1 + number // 2),
        )
        for minute in range(2 - number):
            await world.fill(
                "oe_procurement_concept_rule_override",
                project_id=APART,
                snapshot_id=key,
                rule_code=f"limit_{minute}",
                original_outcome="block",
                override_outcome="warn",
                reason="weil «Ü»",
                overridden_by=world.people["manager"] if minute else None,
                overridden_at=START.replace(minute=50 - minute, microsecond=minute),
            )


async def orders(world: World) -> None:
    for number, (amount, currency, agreement, more) in enumerate(
        (
            ("250.25", "EUR", ANNS, {}),
            ("99", "EUR", ANNS, {"award_package_id": LIVE}),
            ("10.5", "EUR", ANNS, {"award_package_id": GONE}),
            ("", "EUR", ANNS, {}),
            ("70", "EUR", BENS, {}),
            ("7", "EUR", LEADS, {}),
        )
    ):
        await world.fill(
            "oe_procurement_po",
            id=ID.format(940 + number),
            project_id=APART,
            po_number=f"PO-{number}",
            status="issued",
            currency_code=currency,
            amount_subtotal=amount,
            metadata=json.dumps({"framework_agreement_id": agreement, **more}),
        )


async def arrive(world: World) -> None:
    await world.project_apart(APART)
    world.objects["plan"] = world.objects.pop("shared")
    await world.fill(
        "oe_procurement_concept_concept",
        project_id=APART,
        jurisdiction="neutral",
        client_type="private",
        state="draft",
        catalogue_source="shipped",
        catalogue_id="neutral",
        catalogue_version=1,
        default_profile_id=SPARE,
    )
    await world.fill(
        "oe_governance_model",
        project_id=APART,
        catalogue_source="shipped",
        catalogue_id="neutral",
        catalogue_version=1,
    )
    await world.fill(
        "oe_governance_area",
        id=AREA,
        project_id=APART,
        code="procurement",
        applicable=True,
        deputy_user_id=world.people["ann"],
    )
    for key, kind in ((FRAME, "procurement_strategy"), (OTHER_DOCUMENT, "cost_plan")):
        await world.fill(
            "oe_governance_document",
            id=key,
            project_id=APART,
            area_id=AREA,
            doc_type=kind,
            required_at_gates="[]",
            status="draft",
        )
    for order, code, values in (
        (3, "detail_to_tender", {"from_phase": "detail", "to_phase": "tender", "target_date": "2026-05-01"}),
        (1, "strategy_to_brief", {"from_phase": "strategy", "to_phase": "brief", "status": "passed"}),
        (2, "own_gate", {}),
        (0, "old_gate", {"historic": True}),
    ):
        await world.fill(
            "oe_governance_gate",
            project_id=APART,
            catalogue_id="neutral",
            code=code,
            sort_order=order,
            **{"status": "open", **values},
        )
    await world.fill("oe_delivery_model_package", id=LIVE, project_id=APART, code="P-1", kind="trade")
    for key, state, agreement, amount in (
        (LIVE, "planned", ANNS, Decimal("1000.10")),
        (GONE, "planned", ANNS, Decimal("5")),
        (ID.format(913), "cancelled", ANNS, Decimal("6")),
    ):
        await world.fill(
            PACKAGE,
            id=key,
            project_id=APART,
            state=state,
            framework_agreement_id=agreement,
            estimated_value=amount,
            currency="EUR",
            prequal_profile_id=USED if key == LIVE else None,
        )
    for key, name, values in (
        (USED, "Eignung «Ü»", {"package_id": LIVE, "criteria": '[{"weight": 1.50, "code": "a"}]'}),
        (SPARE, "Standard", {"criteria": "[]", "pass_mark": Decimal("62.5"), "validity_months": 12}),
        (ID.format(923), "Frei", {"criteria": "[]"}),
    ):
        await world.fill("oe_procurement_concept_prequal_profile", id=key, project_id=APART, name=name, **values)
    await snapshots(world)
    await orders(world)


async def leave(world: World) -> None:
    await world.clear_apart(
        APART,
        "oe_procurement_concept_rule_override",
        "oe_procurement_concept_rule_snapshot",
        "oe_procurement_concept_prequal_profile",
        PACKAGE,
        "oe_procurement_concept_concept",
        "oe_procurement_po",
        "oe_delivery_model_package",
        "oe_governance_change_request",
        "oe_governance_gate",
        "oe_governance_document",
        "oe_governance_area",
        "oe_governance_model",
    )


def run(sql: str, *values: Any):
    async def change(world: World) -> None:
        await world.db.execute(sql, *values)

    return change


def order(number: int, column: str, value: str):
    return run(f"UPDATE oe_procurement_po SET {column} = $2 WHERE id = $1", ID.format(940 + number), value)


async def in_two_currencies(world: World) -> None:
    await order(3, "amount_subtotal", "")(world)
    await order(0, "currency_code", "CHF")(world)


async def concept_again(world: World) -> None:
    """The cases of the pinned catalogue have taken the concept of "mine" away."""
    mine = world.projects["mine"]
    await world.db.execute("DELETE FROM oe_procurement_concept_concept WHERE project_id = $1", mine)
    await world.fill(
        "oe_procurement_concept_concept",
        project_id=mine,
        jurisdiction="neutral",
        client_type="private",
        state="draft",
        catalogue_source="shipped",
        catalogue_id="neutral",
        catalogue_version=1,
    )


def concept(column: str, value: str):
    return run(f"UPDATE oe_procurement_concept_concept SET {column} = $2 WHERE project_id = $1", APART, value)


async def submitted(world: World) -> None:
    await world.fill(
        "oe_governance_change_request",
        id=CHANGE,
        project_id=APART,
        document_id=FRAME,
        proposed_revision_id=UNKNOWN,
        status="submitted",
    )


def ledger(called: str, left: str | None, *, complete: bool = True, other: int = 0):
    def check(body: dict[str, Any]) -> bool:
        found = (body["call_off_value"], body["remaining_value"], body["complete"], body["unconverted_entries"])
        return found == (called, left, complete, other)

    return check


def may(reason: str | None):
    return lambda body: body["can"]["create"]["reason"] == reason


LEDGER = f"{AGREEMENTS}/{ANNS}/ledger"
PREQUAL, SHOTS = TOLD + "prequal-profiles", TOLD + f"packages/{LIVE}/rule-snapshots"
CASES += [
    Case("agreements of ann", AGREEMENTS, check=lambda b: [i["code"] for i in b["items"]] == ["FA-1", "FA-2", "FA-3"]),
    Case("agreements of a manager", AGREEMENTS, who="lead", check=lambda b: b["can"]["create"]["allowed"] is True),
    Case("agreements of nobody", AGREEMENTS, who="stranger", check=lambda b: b["total"] == 0),
    Case("own agreement", f"{AGREEMENTS}/{LEADS}", who="lead", check=lambda b: b["can"]["transitions"] != []),
    Case("agreement of another company", f"{AGREEMENTS}/{BENS}", expect=404),
    Case("agreement of another company, German", f"{AGREEMENTS}/{BENS}", expect=404, headers=GERMAN),
    Case("no such agreement", f"{AGREEMENTS}/{UNKNOWN}", expect=404),
    Case("ledger of another company", f"{AGREEMENTS}/{BENS}/ledger", expect=404),
    Case("no such ledger", f"{AGREEMENTS}/{UNKNOWN}/ledger", expect=404, headers=GERMAN),
    Case("ledger of nothing", f"{AGREEMENTS}/{BARE}/ledger", check=ledger("0", "0.00")),
    Case(
        "ledger",
        LEDGER,
        check=lambda b: [i["kind"] for i in b["items"]] == ["award_package"] + ["purchase_order"] * 3 and b["complete"],
    ),
    Case("ledger of a manager", f"{AGREEMENTS}/{LEADS}/ledger", who="lead"),
    Case("ledger with an amount that is none", LEDGER, before=order(3, "amount_subtotal", "many")),
    Case("ledger of a loose amount", LEDGER, by="python", before=order(3, "amount_subtotal", "1e2")),
    Case(
        "ledger in two currencies",
        LEDGER,
        before=in_two_currencies,
        check=lambda b: b["unconverted_entries"] == 1 and b["remaining_value"] is None,
    ),
    Case(
        "agreements around a shared project",
        TOLD + "frameworks",
        check=lambda b: b["items"][-1]["code"] == "FA-3",
    ),
    Case("agreements around a company project", ROOT + "{company}/frameworks", who="lead"),
    Case("agreements around a project, manager", TOLD + "frameworks", who="manager"),
    Case("agreements around a project, stranger", TOLD + "frameworks", who="stranger", expect=404),
    *(
        Case(f"profile {code} on {day}", f"{PROFILE}{code}/values?day={day}", who=who)
        for code in ("EU", "DE", "DE-BY", "DE-NW", "de_national", "GB", "uk", "US")
        for day, who in (("2026-03-01", "ann"), ("2024-06-30", "ann"), ("2031-01-01", "lead"))
    ),
    Case("profile of today", PROFILE + "DE/values"),
    Case(
        "values one's own company confirmed",
        PROFILE + "DE/values?day=2026-03-01",
        check=lambda b: len([v for v in b["values"] if v["confirmation"]]) >= 1 and b["chain"] == ["EU", "DE"],
    ),
    Case(
        "values another company confirmed",
        PROFILE + "GB/values?day=2026-03-01",
        check=lambda b: not any(v["confirmation"] for v in b["values"]),
    ),
    Case("no such profile", PROFILE + "XX/values", expect=404),
    Case("no such profile, German", PROFILE + "de/values", expect=404, headers=GERMAN),
    Case("profile on no day", PROFILE + "DE/values?day=x", expect=422, by="python"),
    Case(
        "gates of the plan",
        TOLD + "gates",
        check=lambda b: b["resolved_release_gate_code"] == "detail_to_tender" and b["total"] == 3,
    ),
    Case("gates of the plan, German", TOLD + "gates", headers=GERMAN),
    Case(
        "gates of the plan with one that is named",
        TOLD + "gates",
        before=concept("release_gate_code", "own_gate"),
        check=lambda b: b["resolved_release_gate_code"] == "own_gate",
    ),
    Case(
        "gates of the plan with one that is gone",
        TOLD + "gates",
        before=concept("release_gate_code", "lost"),
        check=lambda b: b["resolved_release_gate_code"] is None and b["release_gate_code"] == "lost",
    ),
    Case("gates of the plan, stranger", TOLD + "gates", who="stranger", expect=404),
    Case(
        "gates of a project without",
        ROOT + "{mine}/gates",
        before=concept_again,
        check=lambda b: b["gates_in_use"] is False,
    ),
    Case(
        "rule snapshots",
        SHOTS,
        check=lambda b: (
            sorted(s["integrity_ok"] for s in b["items"]) == [False, True, True]
            and sorted(len(s["overrides"]) for s in b["items"]) == [0, 1, 2]
        ),
    ),
    Case("rule snapshots, viewer", SHOTS, who="viewer"),
    Case("rule snapshots, stranger", SHOTS, who="stranger", expect=404),
    Case("rule snapshots of no package", TOLD + f"packages/{UNKNOWN}/rule-snapshots", expect=404),
    Case(
        "rule snapshots of a package elsewhere",
        ROOT + f"{{mine}}/packages/{LIVE}/rule-snapshots",
        expect=404,
        headers=GERMAN,
    ),
    Case("rule snapshots of no such id", TOLD + "packages/x/rule-snapshots", expect=400, by="python"),
    Case(
        "bidder profiles, deputy of the area",
        PREQUAL,
        check=lambda b: b["can"]["create"]["allowed"] and [i["in_use"] for i in b["items"]].count(True) == 2,
    ),
    Case("bidder profiles, manager", PREQUAL, who="manager", check=may(None)),
    Case("bidder profiles, viewer", PREQUAL, who="viewer", check=may("permission_denied")),
    Case("bidder profiles, stranger", PREQUAL, who="stranger", expect=404),
    Case("bidder profiles, submitted", PREQUAL, before=concept("state", "in_review"), check=may("concept_locked")),
    Case(
        "bidder profiles, binding",
        PREQUAL,
        before=run("UPDATE oe_governance_document SET status = 'binding' WHERE id = $1", FRAME),
        check=may("binding_requires_change_request"),
    ),
    Case("bidder profiles, submitted and changing", PREQUAL, before=submitted, check=may("concept_locked")),
    Case("bidder profiles, reopened", PREQUAL, before=concept("state", "approved"), check=may(None)),
    Case(
        "bidder profiles, in another document",
        PREQUAL,
        before=concept("governance_document_id", OTHER_DOCUMENT),
        check=may("concept_locked"),
    ),
    Case(
        "bidder profiles, no deputy any more",
        PREQUAL,
        before=run("UPDATE oe_governance_area SET deputy_user_id = NULL WHERE id = $1", AREA),
        check=may("not_procurement_owner"),
    ),
    Case("bidder profiles, own project", ROOT + "{mine}/prequal-profiles"),
    Case("bidder profiles, German", PREQUAL, headers=GERMAN),
]


REFERENCE, SOUNDING = "oe_procurement_concept_reference", "oe_procurement_concept_sounding"
CONFIRMED = "oe_procurement_concept_profile_confirmation"
CANDIDATE, FAR_CANDIDATE, A_REFERENCE, A_SOUNDING, FAR_SOUNDING, MINE, THEIRS = (ID.format(n) for n in range(300, 307))
REFERENCES = ROOT + "{shared}/candidates/" + CANDIDATE + "/references"
SOUNDINGS = ROOT + "{shared}/market-soundings/"
CONFIRMATIONS = "/api/v1/procurement-concept/profiles/confirmations/"
BODY = {
    "POST " + ROOT + "{project_id}/candidates/{candidate_id}/references": {"project_name": "Schule"},
}
BASE |= {
    "POST " + ROOT + "{project_id}/candidates/{candidate_id}/references": REFERENCES,
    "DELETE " + ROOT + "{project_id}/candidates/{candidate_id}/references/{reference_id}": REFERENCES
    + "/"
    + A_REFERENCE,
    "DELETE " + ROOT + "{project_id}/market-soundings/{sounding_id}": SOUNDINGS + A_SOUNDING,
    "DELETE " + CONFIRMATIONS + "{confirmation_id}": CONFIRMATIONS + MINE,
}
#: What belongs to the manager's company is there for nobody else, and who steers may remove a candidate.
THE_MANAGER = Reader(("manager",), refused=404, admin=False)
READERS |= {
    "DELETE " + CONFIRMATIONS + "{confirmation_id}": THE_MANAGER,
    "POST " + AGREEMENTS + "/{framework_id}/state": THE_MANAGER,
    "DELETE " + ROOT + "{project_id}/candidates/{candidate_id}": Reader(
        ("manager", "lead", "clerk", "stranger", "superuser")
    ),
}

rows_first = seed


async def seed(world: World) -> None:  # noqa: F811
    await rows_first(world)
    for row, project in ((CANDIDATE, "shared"), (FAR_CANDIDATE, "foreign")):
        await world.fill(
            "oe_procurement_concept_candidate",
            id=row,
            project_id=world.projects[project],
            package_id=ID.format(310),
            free_name="Bau «Ü»",
            source="own_list",
            list_kind="long",
        )
    await world.fill("oe_procurement_concept_reference", id=A_REFERENCE, candidate_id=CANDIDATE, project_name="Halle")
    for row, project in ((A_SOUNDING, "shared"), (FAR_SOUNDING, "foreign")):
        await world.fill(
            "oe_procurement_concept_sounding",
            id=row,
            project_id=world.projects[project],
            package_ids="[]",
            held_on="2026-03-01",
            participant_candidate_ids="[]",
        )
    for row, who in ((MINE, "manager"), (THEIRS, "lead")):
        await world.fill(
            "oe_procurement_concept_profile_confirmation",
            id=row,
            tenant_id=str(world.people[who]),
            jurisdiction="DE",
            path=f"p.{who}",
            value_hash="a" * 64,
        )
    for name in ("candidate_id", "reference_id", "sounding_id"):
        for project in ("shared", "own", "company", "foreign", "archived"):
            world.objects.pop(f"{name}_{project}", None)
    await world.spread("oe_procurement_concept_candidate", "candidate_id", CANDIDATE)
    await world.spread(REFERENCE, "reference_id", A_REFERENCE, candidate_id="candidate_id")
    await world.spread(SOUNDING, "sounding_id", A_SOUNDING)


def refer(name: str, path: str, body: dict, expect: int = 201, **how: Any) -> Case:
    how.setdefault("leaves", {f"INSERT {REFERENCE}": 1} if expect == 201 else {})
    return Case(name, path, method="POST", body=body, expect=expect, **how)


def drop(name: str, path: str, table: str, expect: int = 204, **how: Any) -> Case:
    how.setdefault("leaves", {f"DELETE {table}": 1} if expect == 204 else {})
    return Case(name, path, method="DELETE", expect=expect, **how)


FULL = {
    "project_name": " Schule «Ü» ",
    "client": "Stadt",
    "value": "1234.50",
    "currency": "EUR",
    "year": 2024,
    "role": "GU",
    "contact": "x",
    "verified": True,
}
ONE_REFERENCE = REFERENCES + "/" + A_REFERENCE
FAR_REFERENCES = ROOT + "{shared}/candidates/" + FAR_CANDIDATE + "/references"

CASES += [
    refer("a reference with every field", REFERENCES, FULL, check=lambda b: b["verified"] is True),
    refer("a reference by name only", REFERENCES, {"project_name": "n"}),
    refer("no value and year", REFERENCES, {"project_name": "n", "value": None, "year": None}),
    refer("a value as a number", REFERENCES, {"project_name": "n", "value": 12}),
    refer("a value as a number with a fraction", REFERENCES, {"project_name": "n", "value": 12.5}, 422, by="python"),
    refer("a negative value", REFERENCES, {"project_name": "n", "value": "-1"}, 422, by="python"),
    refer("three decimals", REFERENCES, {"project_name": "n", "value": "1.005"}, 422, by="python"),
    refer("an unknown field", REFERENCES, {"project_name": "n", "note": "x"}, 422, by="python"),
    refer("a null client", REFERENCES, {"project_name": "n", "client": None}, 422, by="python"),
    refer("a candidate of another project", FAR_REFERENCES, {"project_name": "n"}, 404, by="python"),
    refer("an outsider adds", REFERENCES, {"project_name": "n"}, 404, who="stranger"),
    refer("added twice", REFERENCES, {"project_name": "n"}, again=201, leaves={f"INSERT {REFERENCE}": 2}),
    drop("delete a reference", ONE_REFERENCE, REFERENCE),
    drop("delete an unknown reference", REFERENCES + "/" + UNKNOWN, REFERENCE, 404, by="python"),
    drop("an outsider deletes a reference", ONE_REFERENCE, REFERENCE, 404, who="stranger"),
    drop("a reference deleted twice", ONE_REFERENCE, REFERENCE, again=404),
    drop("delete a sounding", SOUNDINGS + A_SOUNDING, SOUNDING),
    drop("a sounding of another project", SOUNDINGS + FAR_SOUNDING, SOUNDING, 404, by="python"),
    drop("an outsider deletes a sounding", SOUNDINGS + A_SOUNDING, SOUNDING, 404, who="stranger"),
    drop("a sounding deleted twice", SOUNDINGS + A_SOUNDING, SOUNDING, again=404),
    drop("revoke my confirmation", CONFIRMATIONS + MINE, CONFIRMED, who="manager"),
    drop("revoke one of another tenant", CONFIRMATIONS + THEIRS, CONFIRMED, 404, who="manager", by="python"),
    drop("revoke an unknown one", CONFIRMATIONS + UNKNOWN, CONFIRMED, 404, who="manager", by="python"),
    drop("an editor may not revoke", CONFIRMATIONS + MINE, CONFIRMED, 403),
    drop("revoked twice", CONFIRMATIONS + MINE, CONFIRMED, who="manager", again=404),
]

# Removing a candidate, the sounding log and the state of an agreement.
HELD_CANDIDATE, HELD_SOUNDING, FAR_HELD, OUR_AGREEMENT = (ID.format(i) for i in (701, 702, 703, 704))
CANDIDATE_TABLE, SOUNDING_TABLE = "oe_procurement_concept_candidate", "oe_procurement_concept_sounding"
AGREEMENT_TABLE = "oe_procurement_concept_framework"


async def steered(world: World) -> None:
    """A candidate and a sounding of "shared", a candidate of "foreign" and an agreement of the manager."""
    for key, name in ((HELD_CANDIDATE, "shared"), (FAR_HELD, "foreign")):
        await world.fill(CANDIDATE_TABLE, id=key, project_id=world.projects[name])
    await world.fill(
        SOUNDING_TABLE,
        id=HELD_SOUNDING,
        project_id=world.projects["shared"],
        package_ids="[]",
        participant_candidate_ids=f'["{HELD_CANDIDATE}"]',
        trade="Rohbau",
        held_on="2026-03-02",
        method="meeting",
        capacity_signal="tight",
        price_signal="unknown",
    )
    await world.fill(
        AGREEMENT_TABLE,
        id=OUR_AGREEMENT,
        tenant_id=world.people["manager"],
        code="FA-9",
        title="Rahmen «Ü»",
        state="draft",
        currency="EUR",
    )


def sent(name: str, path: str, table: str, method: str, expect: int, body: Any = None, **how: Any) -> Case:
    kind = {"POST": "INSERT", "PATCH": "UPDATE", "DELETE": "DELETE"}[method]
    rows = {f"{kind} {table}": 1, "INSERT oe_activity_log": 1} if expect < 300 else {}
    how = {"leaves": rows} | ({} if expect < 300 else {"by": "python"}) | how
    return Case(name, path, method=method, expect=expect, body=body, **how)


HELD_PATH = ROOT + "{shared}/candidates/" + HELD_CANDIDATE
LOGGED = ROOT + "{shared}/market-soundings"
ONE = LOGGED + "/" + HELD_SOUNDING
SOUNDED = {"held_on": "2026-03-05"}
WHOLE = SOUNDED | {
    "trade": "  Ausbau «Ü»  ",
    "method": "rfi",
    "participant_candidate_ids": [HELD_CANDIDATE, HELD_CANDIDATE],
    "findings": "zwei Anbieter",
    "capacity_signal": "insufficient",
    "price_signal": "above_estimate",
    "lead_time_signal_days": 40,
    "mitigation": "",
    "resplit": False,
}


def removed(name: str, expect: int = 204, path: str = HELD_PATH, **how: Any) -> Case:
    return sent(name, path, CANDIDATE_TABLE, "DELETE", expect, **({"who": "manager"} | how))


def noted(name: str, body: Any, expect: int = 201, **how: Any) -> Case:
    return sent(name, LOGGED, SOUNDING_TABLE, "POST", expect, body, **how)


def patched(name: str, body: Any, expect: int = 200, **how: Any) -> Case:
    return sent(name, ONE, SOUNDING_TABLE, "PATCH", expect, body, **how)


def moved(name: str, target: str, expect: int = 200, key: str = OUR_AGREEMENT, **how: Any) -> Case:
    path = f"{AGREEMENTS}/{key}/state"
    how = (
        {"who": "manager"}
        | ({"leaves": {f"UPDATE {AGREEMENT_TABLE}": 1, "INSERT oe_activity_log": 1}} if expect == 200 else {})
        | how
    )
    return sent(name, path, AGREEMENT_TABLE, "POST", expect, {"target": target}, **how)


CASES += [
    removed("remove a candidate"),
    removed("remove a candidate twice", again=404),
    removed("remove a candidate as one who does not steer", 403, who="ann"),
    removed("remove a candidate of another project", 404, ROOT + "{shared}/candidates/" + FAR_HELD),
    removed("remove a candidate, viewer", 403, who="viewer"),
    noted("note a sounding", SOUNDED),
    noted("note a sounding, every field", WHOLE),
    noted("note a sounding without a day", {}, 422),
    noted("note a sounding with a null", SOUNDED | {"trade": None}, 422),
    noted("note a sounding with an unknown field", SOUNDED | {"other": 1}, 422),
    noted("note a sounding with an unknown package", SOUNDED | {"package_ids": [UNKNOWN]}, 404),
    noted(
        "note a sounding with a candidate of another project", SOUNDED | {"participant_candidate_ids": [FAR_HELD]}, 404
    ),
    noted("note a sounding, viewer", SOUNDED, 403, who="viewer"),
    patched("change a sounding", {"mitigation": "zweiter Aufruf", "lead_time_signal_days": 12}),
    patched("change a sounding to what it is", {"trade": "Rohbau"}, leaves={"INSERT oe_activity_log": 1}),
    patched("change the people of a sounding", {"participant_candidate_ids": []}),
    patched("clear the days of a sounding", {"lead_time_signal_days": None}, leaves={"INSERT oe_activity_log": 1}),
    patched("change nothing", {}, leaves={"INSERT oe_activity_log": 1}),
    patched("change a sounding with a null", {"findings": None}, 422),
    patched("change a sounding, too many days", {"lead_time_signal_days": 1501}, 422),
    moved("activate an agreement", "active"),
    moved("end an agreement", "terminated"),
    moved("expire a draft agreement", "expired", 409),
    moved("activate an agreement twice", "active", again=409),
    moved("move the agreement of another company", "terminated", 404, LEADS),
    moved("move an agreement as an editor", "terminated", 403, ANNS, who="ann"),
    moved("move an agreement to draft", "draft", 422),
]

PERMITTED = ROOT + "{shared}/permit-conditions"
CASES += [
    Case("soundings", LOGGED, check=lambda body: body["total"] > 0),
    Case("soundings of a viewer", LOGGED, who="viewer"),
    Case("soundings of a foreign project", ROOT + "{foreign}/market-soundings", who="stranger", expect=404),
    Case("conditions of the permits", PERMITTED, check=lambda body: body["available"]),
    Case(
        "conditions without permits",
        ROOT + "{mine}/permit-conditions",
        check=lambda body: body["available"] and body["items"] == [],
    ),
    Case("conditions of a foreign project", ROOT + "{foreign}/permit-conditions", who="stranger", expect=404),
]

BIDDERS = ROOT + "{shared}/packages/{package_id_shared}/candidates"
NAMED = run(
    f"UPDATE {CANDIDATE_TABLE} SET free_name = 'Alt', list_kind = 'long', source = 'own_list' WHERE id = $1",
    HELD_CANDIDATE,
)


def bidder(name: str, body: Any, expect: int = 201, path: str = BIDDERS, **how: Any) -> Case:
    return sent(f"add a candidate {name}", path, CANDIDATE_TABLE, "POST", expect, body, **how)


def changed_bidder(name: str, body: Any, expect: int = 200, path: str = HELD_PATH, **how: Any) -> Case:
    how = {"before": NAMED} | how
    return sent(f"change a candidate, {name}", path, CANDIDATE_TABLE, "PATCH", expect, body, **how)


CASES += [
    bidder("by name", {"free_name": "  Bau «Ü» GmbH  "}),
    bidder(
        "excluded by one who steers",
        {"free_name": "x", "list": "excluded", "decision_rationale": "zu spät"},
        who="manager",
    ),
    bidder("excluded without a reason", {"free_name": "x", "list": "excluded"}, 422, who="manager"),
    bidder("short without a company", {"free_name": "x", "list": "short"}, 422, who="manager"),
    bidder("short by one who does not steer", {"free_name": "x", "list": "short"}, 403),
    bidder("without a company", {}, 422),
    bidder("of an unknown vendor", {"vendor_id": UNKNOWN}, 404),
    bidder("with a null name", {"free_name": None}, 422),
    bidder("with a strange field", {"free_name": "x", "colour": "red"}, 422),
    bidder("to an unknown package", {"free_name": "x"}, 404, ROOT + "{shared}/packages/" + UNKNOWN + "/candidates"),
    bidder("as a viewer", {"free_name": "x"}, 403, who="viewer"),
    changed_bidder("note", {"conflict_of_interest_declared": True, "conflict_note": " Schwager «Ü» "}),
    changed_bidder("nothing new", {"free_name": "Alt", "vendor_id": None}, leaves={"INSERT oe_activity_log": 1}),
    changed_bidder("to the excluded", {"list": "excluded", "decision_rationale": "zu spät"}, who="manager"),
    changed_bidder("name taken away", {"free_name": " "}, 422),
    changed_bidder("list by one who does not steer", {"list": "short"}, 403),
    changed_bidder("of another project", {}, 404, ROOT + "{shared}/candidates/" + FAR_HELD),
    changed_bidder("as a viewer", {}, 403, who="viewer"),
]
