"""Procurement concept: the cost references and tender packages a package can be linked to."""

import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import catalogues
from kit import Case, World

# The bills go into the project of another company: other case files look into the shared one.
TABLES = [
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
    await catalogues.add(world, OWN.format(2), "manager", KIND, "published", draft=body, versions=(body,))
    for name, pin in (
        ("shared", {}),
        ("own", {"catalogue_id": "de_national"}),
        ("company", {"catalogue_version": 9}),
        ("mine", {"catalogue_source": "pack"}),
    ):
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
            **{"catalogue_source": "shipped", "catalogue_id": "neutral", "catalogue_version": 1, **pin},
        )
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
    Case("catalogues with a published one", CATALOGUES, who="manager", by="python"),
    Case("pinned catalogue", PINNED.format("{shared}"), check=lambda body: body["id"] == "neutral"),
    Case("pinned catalogue of a country", PINNED.format("{own}"), who="lead"),
    Case("pinned catalogue that is gone", PINNED.format("{company}"), who="lead", expect=404),
    Case("pinned catalogue of a pack", PINNED.format("{mine}"), expect=404, by="python"),
    Case("no concept", PINNED.format("{archived}"), who="lead", expect=404),
    Case("no concept, German", PINNED.format("{archived}"), who="lead", expect=404, headers={"Accept-Language": "de"}),
    Case("pinned catalogue of a foreign project", PINNED.format("{foreign}"), who="stranger", expect=404),
]
