"""Cases for sealed estimates: the register, its figures, the custody logs and the openings.

The database refuses to delete a seal, so no table is emptied.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from kit import Case, World

API = "/api/v1/estimate-archive/seals"
ID = "ea5e0000-0000-4000-8000-{:012}"
MINE, FOREIGN, BARE = ID.format(1), ID.format(2), ID.format(3)
OLD, ELSEWHERE, CONTRACT = ID.format(4), ID.format(5), ID.format(21)
ROOT = "/api/v1/estimate-archive"
EVENTS = f"{API}/{MINE}/events"
PAYLOAD = (
    '{"positions": [{"unit": "m3", "quantity": "12.5", "resources": [{"code": "a"}]}, '
    '{"unit": "m2", "quantity": 4}, {"unit": "section", "quantity": "9"}, {"unit": "pcs", "quantity": "0.00"}, '
    '{"unit": "", "quantity": 3}, {"unit": "t", "quantity": "n/a"}]}'
)
START = datetime(2026, 5, 4, 8, 15, 30, 123456, tzinfo=UTC)

TABLES: list[str] = []


async def seed(world: World) -> None:
    for at, (key, project) in enumerate(((MINE, "shared"), (FOREIGN, "foreign"), (BARE, "shared"))):
        await world.add(
            "oe_estimate_archive_seal", id=key, project_id=world.projects[project], label="Award",
            schema_version="oe.estimate_seal/1", payload="{}", content_hash="0" * 64,
            sealed_at=START - timedelta(minutes=at),
            award_total=Decimal("0"), currency="EUR", basis_kind="award", status="sealed", deposit_mode="platform",
            supersede_reason="", profile="neutral", metadata="{}",
        )  # fmt: skip
    for at, (kind, actor) in enumerate((("sealed", "ann"), ("read", None), ("export", "lead"))):
        await world.add(
            "oe_estimate_archive_event", seal_id=MINE, event_type=kind,
            actor_id=world.people[actor] if actor else None, actor_name="Ärztin «A»" if actor else "",
            actor_organisation="", detail='{"file": "a.pdf", "sizes": [1, 2.5], "ok": true}' if at else "{}",
            opening_id=ID.format(9) if at == 2 else None, created_at=START + timedelta(hours=at),
        )  # fmt: skip
    await world.add(
        "oe_contracts_contract", id=CONTRACT, project_id=world.projects["own"], code="C-7", title="Rohbau",
        contract_type="lump_sum", counterparty_type="client", total_value=Decimal("0"), currency="EUR",
        retention_percent=Decimal("0"), retention_release_event="handover", status="draft",
    )  # fmt: skip
    # The newest contract with the client that is in force decides, ahead of a later draft.
    for at, (status, meta, terms) in enumerate(
        (
            ("active", '{"standard_form": "VOB/B"}', "{}"),
            ("draft", "{}", '{"standard_form": "NEC4"}'),
        )
    ):
        await world.fill(
            "oe_contracts_contract", code=f"P-{at}", title="policy", counterparty_type="client",
            project_id=world.projects["mine"], status=status, metadata=meta, terms=terms,
            created_at=START + timedelta(days=at),
        )  # fmt: skip
    # A superseded seal with its successor, and one of a project only its owner sees.
    for at, (key, project, status, replaced) in enumerate(
        ((OLD, "shared", "superseded", None), (ELSEWHERE, "foreign", "sealed", None)),
        start=1,
    ):
        await world.add(
            "oe_estimate_archive_seal", id=key, project_id=world.projects[project], label=f"Stand {at}",
            schema_version="oe.estimate_seal/1", payload=PAYLOAD, content_hash=str(at) * 64,
            sealed_at=START - timedelta(days=30 * at), award_total=Decimal("1234567.50"), currency="CHF",
            basis_kind="award", status=status, deposit_mode="platform", supersede_reason="", profile="de",
            metadata="{}", sealed_by=world.people["ann"], supersedes_id=replaced,
        )  # fmt: skip
    newer = ID.format(6)
    await world.add(
        "oe_estimate_archive_seal", id=newer, project_id=world.projects["shared"], contract_id=CONTRACT,
        label="Nachtrag", schema_version="oe.estimate_seal/1", payload=PAYLOAD, content_hash="6" * 64,
        sealed_at=START + timedelta(days=1), award_total=Decimal("0.10"), currency="", basis_kind="award",
        status="sealed", deposit_mode="external", supersede_reason="Preise neu", profile="neutral", metadata="{}",
        supersedes_id=OLD, tsa_authority="https://tsa.example", last_verified_at=START + timedelta(days=2),
        last_verified_ok=False,
    )  # fmt: skip
    for status in ("requested", "signed"):
        await world.add(
            "oe_estimate_archive_receipt", seal_id=newer, kind="external", external_reference="",
            acknowledged_hash="6" * 64, status=status,
        )  # fmt: skip
    for seal, status, asked in (
        (newer, "open", START),
        (newer, "closed", datetime.now(UTC)),
        (ELSEWHERE, "requested", START),
    ):
        world.objects[f"opening_{status}"] = await world.add(
            "oe_estimate_archive_opening", seal_id=seal, reason="audit", reference_type="", reference_label="",
            scope="full", scope_ordinals="[]", attendees="[]", one_party_reason="", status=status,
            requested_at=asked, positions_viewed="[]",
        )  # fmt: skip
    await world.add(
        "oe_estimate_archive_event", seal_id=ELSEWHERE, event_type="sealed", actor_id=world.people["lead"],
        actor_name="L", actor_organisation="", detail="{}", created_at=START - timedelta(days=1),
    )  # fmt: skip
    openings = (
        (MINE, "requested", "ann", "LV 01 Δ", 0),
        (MINE, "open", "lead", "", 1),
        (MINE, "closed", None, "LV 02", 2),
        (FOREIGN, "open", "ben", "not for ann", 3),
    )
    for seal, state, who, label, at in openings:
        await world.add(
            "oe_estimate_archive_opening", seal_id=seal, requested_by=world.people[who] if who else None,
            reason="other", reference_type="", reference_label=label, scope="positions",
            scope_ordinals='["01.01"]', attendees='[{"name": "A"}, {"name": "B", "organisation": "Ü"}]',
            one_party_reason="", status=state, requested_at=START + timedelta(days=at),
            opened_at=None if state == "requested" else START + timedelta(days=at, hours=1),
            closed_at=START + timedelta(days=at, hours=2) if state == "closed" else None,
            positions_viewed="[]",
        )  # fmt: skip


OPENINGS = "/api/v1/estimate-archive/openings"
EMPTY: list[Case] = []

CASES = [
    Case(
        "log",
        EVENTS,
        check=lambda body: body["total"] == 3 and body["items"][0]["event_type"] == "export",
    ),
    Case(
        "an empty log",
        f"{API}/{BARE}/events",
        check=lambda body: body == {"items": [], "total": 0},
    ),
    Case("log, someone else's", f"{API}/{FOREIGN}/events", expect=404),
    Case("no such seal", f"{API}/{ID.format(8)}/events", expect=404, by="python"),
]


def shows(*labels: str):  # noqa: ANN201
    return lambda body: [item["label"] for item in body["items"]] == list(labels)


def about(path: str, world_key: str) -> list[Case]:
    """The project filter of one listing, asked by people who may and may not see that project."""
    return [
        Case(f"{path}, one project", f"{ROOT}/{path}?project_id={{{world_key}}}"),
        Case(
            f"{path}, a foreign project",
            f"{ROOT}/{path}?project_id={{foreign}}",
            expect=404,
        ),
        Case(
            f"{path}, a project that is none",
            f"{ROOT}/{path}?project_id={{unknown}}",
            expect=404,
        ),
        Case(
            f"{path}, a bad project",
            f"{ROOT}/{path}?project_id=7",
            expect=422,
            by="python",
        ),
        Case(f"{path}, without a token", f"{ROOT}/{path}", who=None, expect=401),
    ]


CASES += [
    Case(
        "register",
        f"{ROOT}/seals",
        check=shows("Nachtrag", "Award", "Award", "Stand 1"),
    ),
    Case("register, of the owner", f"{ROOT}/seals", who="lead"),
    Case("register, of an admin", f"{ROOT}/seals", who="admin"),
    Case("register by status", f"{ROOT}/seals?status=superseded", check=shows("Stand 1")),
    Case(
        "register by contract",
        f"{ROOT}/seals?contract_id={CONTRACT}",
        check=shows("Nachtrag"),
    ),
    Case(
        "register, unknown contract",
        f"{ROOT}/seals?contract_id={ID.format(8)}",
        check=shows(),
    ),
    Case(
        "register, status too long",
        f"{ROOT}/seals?status={'x' * 31}",
        expect=422,
        by="python",
    ),
    Case("figures", f"{ROOT}/kpis"),
    Case("figures, of an admin", f"{ROOT}/kpis", who="admin"),
    Case("events", f"{ROOT}/events", check=lambda body: body["total"] == 3),
    Case(
        "events of an admin",
        f"{ROOT}/events",
        who="admin",
        check=lambda body: body["total"] == 4,
    ),
    Case(
        "events by kind",
        f"{ROOT}/events?event_type=read",
        check=lambda body: body["total"] == 1,
    ),
    Case(
        "events by actor",
        f"{ROOT}/events?actor_id={{ann}}",
        check=lambda body: body["total"] == 1,
    ),
    Case("events, bad actor", f"{ROOT}/events?actor_id=ann", expect=422, by="python"),
    *about("seals", "shared"),
    *about("kpis", "shared"),
    *about("events", "shared"),
    Case(
        "policy of the country",
        f"{ROOT}/policy?project_id={{shared}}",
        check=lambda b: not b["has_contract"],
    ),
    Case(
        "policy of a named form",
        f"{ROOT}/policy?project_id={{mine}}",
        check=lambda b: b["profile"] == "de",
    ),
    Case(
        "policy of a contract without a form",
        f"{ROOT}/policy?project_id={{own}}",
        who="lead",
    ),
    Case(
        "policy, somebody else's project",
        f"{ROOT}/policy?project_id={{foreign}}",
        who="stranger",
        expect=404,
    ),
    Case("policy without a project", f"{ROOT}/policy", expect=422, by="python"),
    Case("policy of no project", f"{ROOT}/policy?project_id={{none}}", expect=404),
]

BASE = {API + "/{seal_id}/events": EVENTS}
#: A seal cannot be changed, which everybody is told.
ALWAYS = {f"{method} {API}/{{seal_id}}": 409 for method in ("PATCH", "PUT", "DELETE")}

CASES += [
    Case("openings", OPENINGS, check=lambda body: "not for ann" not in str(body) and body["total"] == 5),
    Case("openings, German", OPENINGS, headers={"Accept-Language": "de"}),
    Case("openings, administrator", OPENINGS, who="admin", check=lambda body: body["total"] == 7),
    Case("openings of a stranger", OPENINGS, who="stranger", check=lambda body: body["total"] == 0),
    Case("openings of a seal", OPENINGS + f"?seal_id={MINE}&status=open", check=lambda body: body["total"] == 1),
    Case("openings of a project", OPENINGS + "?project_id={shared}&status=", check=lambda body: body["total"] == 5),
    Case("openings of someone else's seal", OPENINGS + f"?seal_id={FOREIGN}", expect=404),
    Case("openings of someone else's project", OPENINGS + "?project_id={foreign}", who="stranger", expect=404),
    Case("openings of no seal", OPENINGS + f"?seal_id={ID.format(8)}", expect=404, by="python"),
    Case("openings, no sign-in", OPENINGS, who=None, expect=401),
]

SEAL = f"{API}/{MINE}"
VIEWED = f"{API}/{ID.format(6)}/positions/01.02/viewed"
RECEIPT = f"{SEAL}/receipt/external"
CLOSE = ROOT + "/openings/{opening_open}/close"


def post(name: str, path: str, body=None, expect: int = 200, **how) -> Case:  # noqa: ANN001, ANN003
    return Case(name, path, method="POST", body=body, expect=expect, **how)


# Last, for what they add stays.
CASES += [
    *[Case(f"{method} a seal", SEAL, method=method, expect=409, leaves={}) for method in ("PATCH", "PUT", "DELETE")],
    Case(
        "change a seal, in German",
        SEAL,
        method="DELETE",
        expect=409,
        headers={"Accept-Language": "de"},
        leaves={},
    ),
    Case(
        "change a foreign seal",
        f"{API}/{FOREIGN}",
        method="DELETE",
        expect=404,
        leaves={},
    ),
    post("a looked-at position", VIEWED, expect=204),
    post("a looked-at position, no opening", f"{SEAL}/positions/7/viewed", expect=204),
    post(
        "a looked-at position, an outsider",
        VIEWED,
        expect=404,
        who="stranger",
        leaves={},
    ),
    post("a receipt from outside", RECEIPT, {"external_reference": "R-1"}, 201),
    post("a receipt without a reference", RECEIPT, {}, 422, by="python"),
    post(
        "a receipt, a viewer",
        RECEIPT,
        {"external_reference": "x"},
        403,
        who="viewer",
        leaves={},
    ),
    post("close an opening", CLOSE, {}),
    post("close an opening twice", CLOSE, {}, again=409),
    post("close an opening, an outsider", CLOSE, {}, 404, who="stranger", leaves={}),
]
