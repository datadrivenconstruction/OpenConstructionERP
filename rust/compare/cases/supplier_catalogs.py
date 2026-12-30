"""Supplier catalogues: net prices under every kind of discount, long price books and stock."""

import json
import uuid
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import shipped
from generated.supplier_catalogs import CASES as WRITTEN
from generated.supplier_catalogs import ROWS
from kit import UNKNOWN, Case, World, put

P = "oe_supplier_catalogs_"
TABLES = [
    "oe_documents_document",
    P + "pr_line",
    P + "pr",
] + [
    P + name
    for name in (
        "item_attachment",
        "catalog_entry",
        "discount_agreement",
        "stock_balance",
        "warehouse",
        "kyc_document",
        "scorecard",
        "price_list",
        "vendor",
        "catalog_item",
        "item_category",
        "commodity_code",
        "tolerance_profile",
    )
]
ROOT = "/api/v1/supplier-catalogs/"
ITEMS, VENDORS, WAREHOUSES = ROOT + "catalog-items", ROOT + "vendors", ROOT + "warehouses"
ITEM = ITEMS + "/{item_bolt}/"
ENTRIES = ROOT + "price-lists/{list_%s}/entries"


_ITEMS = """
INSERT INTO oe_supplier_catalogs_catalog_item
    (id, sku, name, unit_of_measure, reorder_point, active, created_at, updated_at)
SELECT found, 'T-' || lpad((at - 1)::text, 6, '0'), 'Bulk item ' || (at - 1), 'pcs', 0, true, $2, $2
FROM unnest($1::text[]) WITH ORDINALITY AS b(found, at)
"""
_ENTRIES = """
INSERT INTO oe_supplier_catalogs_catalog_entry
    (id, price_list_id, catalog_item_id, unit_price, min_order_qty, lead_time_days, created_at, updated_at)
SELECT gen_random_uuid()::text, $1, found,
       (((at - 1) % 97)::text || '.' || lpad(((at - 1) % 9973)::text, 4, '0'))::numeric, 1, 7, $3, $3
FROM unnest($2::text[]) WITH ORDINALITY AS b(found, at)
"""


TIMED_AS = {ROOT + "tolerance-profiles": "manager"}

KYC_CHECK, PRS, BARE = ROOT + "kyc/check-expiry", ROOT + "prs/", ITEMS + "/{item_bare}"
NO_DOCUMENT = "00000000-0000-4000-8000-999999999999"


async def for_writes(world: World) -> None:
    """Documents, attachments and old requisitions of a shared and of a foreign project."""
    for place in ("shared", "foreign"):
        # The shared project is counted by the cases of other modules, so the own documents go to "mine".
        project = world.projects["mine" if place == "shared" else place]
        for key in ("doc", "attached"):
            world.objects[f"{key}_{place}"] = await world.fill(
                "oe_documents_document", project_id=project, name=f"Zeichnung {key} ü"
            )
        world.objects[f"att_{place}"] = await world.add(
            P + "item_attachment",
            catalog_item_id=world.objects["item_bare"],
            document_id=world.objects[f"attached_{place}"],
            project_id=project,
            kind="drawing",
            title="Zeichnung",
        )
    for number, (key, place, status, chain) in enumerate(
        (
            ("draft", "shared", "draft", []),
            ("chain", "shared", "draft", ["{manager}"]),
            ("waiting", "shared", "approval_pending", ["{manager}"]),
            ("elsewise", "shared", "approval_pending", ["{ben}"]),
            ("done", "shared", "rejected", []),
            ("foreign", "foreign", "draft", []),
        )
    ):
        found = world.objects[f"pr_{key}"] = await world.add(
            P + "pr",
            number=f"PR-T-{number}",
            project_id=world.projects[place],
            status=status,
            total_estimate=Decimal("12.50"),
            currency="EUR",
            approval_chain_json=json.dumps([world.people[name[1:-1]] for name in chain]),
        )
        await world.add(
            P + "pr_line",
            pr_id=found,
            catalog_item_id=world.objects["item_bolt"],
            description="Bolzen",
            quantity=Decimal("2.5"),
            unit_of_measure="pcs",
            estimated_unit_price=Decimal("5"),
            estimated_total=Decimal("12.50"),
        )


def write(method: str, name: str, path: str, body=None, expect: int = 200, leaves=None, **how) -> Case:
    """One write. A refusal leaves nothing behind, whoever gives it."""
    if leaves is None and expect >= 400:
        leaves = {}
    return Case(name, path, method=method, body=body, expect=expect, leaves=leaves, **how)


def vendor_writes() -> list[Case]:
    one, none = VENDORS + "/{vendor_plain}", VENDORS + "/" + UNKNOWN
    changed = {"UPDATE " + P + "vendor": 1}
    every = {
        "name": " Neu ü ",
        "legal_name": None,
        "tax_id": "DE1",
        "contact_id": "c",
        "currency": " chf ",
        "payment_terms_days": 0,
        "country_code": "CH",
        "region": "ZH",
        "categories": [" a ", "b"],
        "preferred_for": None,
        "contacts": [{"name": " Eva ", "email": "e@example.com", "primary": True}, {"name": "Max", "role": None}],
        "notes": "n",
        "tolerance_profile_name": "strict",
    }
    rating = {"rating": 5, "comment": "gut"}
    return [
        write("PATCH", "update vendor: every field", one, every, 200, changed),
        write("PATCH", "update vendor: nothing", one, {}, 200, {}),
        write("PATCH", "update vendor: blank currency", one, {"currency": ""}, 200, changed),
        write("PATCH", "update vendor: no name", one, {"name": None}, 422, by="python"),
        write("PATCH", "update vendor: bad currency", one, {"currency": "E1"}, 422, by="python"),
        write("PATCH", "update vendor: unknown", none, {"name": "x"}, 404, by="python"),
        write("PATCH", "update vendor: a viewer", one, {"name": "x"}, 403, by="python", who="viewer"),
        write("POST", "rate vendor", one + "/rating", rating, 200, changed),
        write("POST", "rate vendor: twice", one + "/rating", {"rating": 1}, 200, changed, again=200),
        write("POST", "rate vendor: six", one + "/rating", {"rating": 6}, 422, by="python"),
        write("POST", "rate vendor: unknown", none + "/rating", rating, 404, by="python"),
        write("POST", "rate vendor: a viewer", one + "/rating", rating, 403, by="python", who="viewer"),
        write("POST", "kyc check", KYC_CHECK, who="admin"),
        write("POST", "kyc check: a long look", KYC_CHECK + "?days_ahead=365", who="admin"),
        write("POST", "kyc check: twice", KYC_CHECK, who="admin", again=200),
        write("POST", "kyc check: no days", KYC_CHECK + "?days_ahead=0", expect=422, by="python", who="admin"),
        write("POST", "kyc check: an editor", KYC_CHECK, expect=403, by="python"),
    ]


def item_writes() -> list[Case]:
    one, none = ITEMS + "/{item_bolt}", ITEMS + "/" + UNKNOWN
    changed = {"UPDATE " + P + "catalog_item": 1}
    every = {
        "name": " Bolzen ü ",
        "description": None,
        "category_id": "{category}",
        "unit_of_measure": "m",
        "manufacturer": "A",
        "mpn": None,
        "spec": {"d": 8, "grade": "8.8", "coated": True},
        "hazard_class": "",
        "shelf_life_days": 30,
        "reorder_point": "5",
        "gtin": "1",
        "commodity_code": "31",
        "commodity_scheme": "eclass",
        "active": False,
        "product_url": "",
    }
    attach, made = BARE + "/attachments", {"INSERT " + P + "item_attachment": 1}
    gone = {"DELETE " + P + "item_attachment": 1}
    new = {"document_id": "{doc_shared}"}
    return [
        write("PATCH", "update item: every field", one, every, 200, changed),
        write("PATCH", "update item: nothing", one, {}, 200, {}),
        write("PATCH", "update item: empty spec", one, {"spec": None, "shelf_life_days": None}, 200, changed),
        write("PATCH", "update item: no name", one, {"name": None}, 422, by="python"),
        write("PATCH", "update item: odd scheme", one, {"commodity_scheme": "x"}, 422, by="python"),
        write("PATCH", "update item: an address", one, {"product_url": "https://example.com"}, 200, by="python"),
        write("PATCH", "update item: unknown", none, {"name": "x"}, 404, by="python"),
        write("PATCH", "update item: a viewer", one, {"name": "x"}, 403, by="python", who="viewer"),
        write("POST", "attach", attach, new, 201, made),
        write("POST", "attach: titled", attach, {**new, "kind": "other", "title": "T ü"}, 201, made),
        write("POST", "attach: twice", attach, new, 201, made, again=201),
        write("POST", "attach: there already", attach, {"document_id": "{attached_shared}"}, 201, {}),
        write("POST", "attach: odd kind", attach, {**new, "kind": "x"}, 422, by="python"),
        write("POST", "attach: no document", attach, {"document_id": NO_DOCUMENT}, 404, by="python"),
        write("POST", "attach: no item", none + "/attachments", new, 404, by="python"),
        write("POST", "attach: a foreign document", attach, {"document_id": "{doc_foreign}"}, 404),
        write("POST", "attach: a person outside", attach, new, 404, who="stranger"),
        write("DELETE", "detach", attach + "/{att_shared}", expect=204, leaves=gone),
        write("DELETE", "detach: again", attach + "/{att_shared}", expect=204, again=404),
        write("DELETE", "detach: of another item", one + "/attachments/{att_shared}", expect=404, by="python"),
        write("DELETE", "detach: unknown", attach + "/" + UNKNOWN, expect=404, by="python"),
        write("DELETE", "detach: a person outside", attach + "/{att_shared}", expect=404, who="stranger"),
        write("DELETE", "detach: of a foreign project", attach + "/{att_foreign}", expect=404),
    ]


def warehouse_and_pr_writes() -> list[Case]:
    house, far = WAREHOUSES + "/{warehouse_shared}", WAREHOUSES + "/{warehouse_foreign}"
    moved = {"name": " Halle ", "address": None, "manager_user_id": "{ann}"}
    stored, filed = {"UPDATE " + P + "warehouse": 1}, {"UPDATE " + P + "pr": 1}
    cases = [
        write("PATCH", "update warehouse", house, moved, 200, stored),
        write("PATCH", "update warehouse: of no project", WAREHOUSES + "/{warehouse_none}", {"name": "x"}, 200, stored),
        write("PATCH", "update warehouse: nothing", house, {}, 200, {}),
        write("PATCH", "update warehouse: no name", house, {"name": None}, 422, by="python"),
        write("PATCH", "update warehouse: unknown", WAREHOUSES + "/" + UNKNOWN, {"name": "x"}, 404),
        write("PATCH", "update warehouse: a person outside", house, {"name": "x"}, 404, who="stranger"),
        write("PATCH", "update warehouse: foreign", far, {"name": "x"}, 404),
        write("PATCH", "update warehouse: a viewer", house, {"name": "x"}, 403, by="python", who="viewer"),
        write("POST", "submit", PRS + "{pr_draft}/submit", expect=200, leaves=filed),
        write("POST", "submit: with a chain", PRS + "{pr_chain}/submit", expect=200, leaves=filed),
        write("POST", "submit: done already", PRS + "{pr_done}/submit", expect=400),
        write("POST", "submit: twice", PRS + "{pr_draft}/submit", expect=200, again=400),
        write("POST", "reject", PRS + "{pr_waiting}/reject?reason=zu%20teuer", expect=200, leaves=filed, who="manager"),
        write("POST", "reject: a draft", PRS + "{pr_draft}/reject", expect=200, leaves=filed, who="manager"),
        write("POST", "reject: not the next one", PRS + "{pr_elsewise}/reject", expect=403, who="manager"),
        write("POST", "reject: done already", PRS + "{pr_done}/reject", expect=400, who="manager"),
        write("POST", "reject: an editor", PRS + "{pr_waiting}/reject", expect=403, by="python"),
    ]
    for verb, who in (("submit", "ann"), ("reject", "manager")):
        cases += [
            write("POST", f"{verb}: unknown", f"{PRS}{UNKNOWN}/{verb}", expect=404, by="python", who=who),
            write("POST", f"{verb}: a person outside", PRS + "{pr_draft}/" + verb, expect=404, who="stranger"),
            write("POST", f"{verb}: foreign", PRS + "{pr_foreign}/" + verb, expect=404, who=who),
        ]
    return cases


BODY = {
    "PATCH " + VENDORS + "/{vendor_id}": {"name": "B"},
    "POST " + VENDORS + "/{vendor_id}/rating": {"rating": 3},
    "PATCH " + ITEMS + "/{item_id}": {"name": "B"},
    "POST " + ITEMS + "/{item_id}/attachments": {"document_id": "{doc_shared}"},
    "PATCH " + WAREHOUSES + "/{warehouse_id}": {"name": "B"},
}


async def base_rows(world: World) -> None:
    await put(world, ROWS)
    start = datetime(2025, 1, 1, tzinfo=UTC)
    clock = iter(start + timedelta(seconds=i) for i in range(1_000_000))

    async def add(table: str, **values: object) -> str:
        return await world.add(P + table, created_at=next(clock), **values)

    root = await add("item_category", code="T-ROOT", name="Befestiger Ø", level=1)
    kid = await add("item_category", code="T-KID", name="Schrauben", level=2, parent_id=root)
    world.objects["category"] = kid

    async def item(sku: str, name: str, **more: object) -> str:
        return await add(
            "catalog_item",
            sku=sku,
            name=name,
            unit_of_measure="pcs",
            reorder_point=Decimal("0"),
            active=True,
            **more,
        )

    bolt = await item("T-BOLT", "Bolt M8 100%_Ø", category_id=kid, manufacturer="ACME Ü", gtin="4006381333931")
    world.objects["item_bolt"] = bolt
    world.objects["item_bare"] = await item("T-BARE", "Nothing on file for it", mpn="MPN-77")
    # Python loads every entry of a vendor's lists to count them, so their number stays moderate.
    many = min(max(world.scale, 600), 20000)
    bulk = [str(uuid.uuid5(uuid.NAMESPACE_OID, f"bulk {i}")) for i in range(many)]
    await world.db.execute(_ITEMS, bulk, start)

    async def vendor(key: str, status: str = "active", **more: object) -> str:
        found = await add(
            "vendor",
            code=f"T-{key}",
            name=f"Händler {key}",
            status=status,
            currency="EUR",
            payment_terms_days=30,
            **more,
        )
        world.objects[f"vendor_{key}"] = found
        return found

    async def price_list(key: str, of: str, status: str = "active", **more: object) -> str:
        found = await add("price_list", vendor_id=of, name=f"List {key}", currency="EUR", status=status, **more)
        world.objects[f"list_{key}"] = found
        return found

    async def entry(of: str, item_id: str, price: str, lead: int = 7, **more: object) -> None:
        await add(
            "catalog_entry",
            price_list_id=of,
            catalog_item_id=item_id,
            unit_price=Decimal(price),
            min_order_qty=Decimal("1"),
            lead_time_days=lead,
            **more,
        )

    async def agreement(of: str, **more: object) -> None:
        more.setdefault("active", True)
        for name in ("discount_pct", "fixed_net_price"):
            if name in more:
                more[name] = Decimal(str(more[name]))
        await add("discount_agreement", vendor_id=of, name="Rabatt", **more)

    keys = ("fixed", "item", "tree", "overall", "manual", "plain", "quick", "off", "old", "later")
    vendors = {
        key: await vendor(key, "blocked" if key == "off" else "active", rating=4 if key == "plain" else None)
        for key in keys
    }
    lists = {}
    for key in keys:
        dates = {"old": {"valid_to": "2000-01-01"}, "later": {"valid_from": "2099-01-01"}}.get(key, {})
        lists[key] = await price_list(key, vendors[key], **dates)
        more = {"discount_pct": Decimal("12.5"), "discount_source": "manual"} if key == "manual" else {}
        price = "5.0000" if key in ("plain", "quick") else "10.0000"
        await entry(lists[key], bolt, price, lead=1 if key == "quick" else 7, vendor_sku=f"V-{key}", **more)
    # While Python reads a list too long, the server takes it for gone and hands the route back.
    await world.db.execute(_ENTRIES, lists["fixed"], bulk[:5000], start)
    await price_list("draft", vendors["fixed"], "draft", valid_to="2000-01-01", valid_from="1999-01-01")
    await price_list("empty", vendors["plain"], "draft", valid_to="2099-12-31T00:00:00", uploaded_by="x")

    await agreement(vendors["fixed"], discount_pct=50)
    await agreement(vendors["fixed"], catalog_item_id=bolt, fixed_net_price=8)
    await agreement(vendors["item"], catalog_item_id=bolt, discount_pct=10, price_list_id=lists["item"])
    await agreement(vendors["item"], catalog_item_id=bolt, discount_pct=40)
    await agreement(vendors["tree"], category_id=root, discount_pct=25)
    await agreement(vendors["tree"], category_id=kid, discount_pct=90, active=False)
    await agreement(vendors["tree"], category_id=kid, discount_pct=80, valid_to="2001-01-01")
    await agreement(vendors["overall"], discount_pct="30")
    await agreement(vendors["overall"], discount_pct="33.3333", valid_from="2001-01-01")

    for i, place in enumerate(("shared", "shared", "own", "foreign", "archived", "unknown")):
        await add(
            "item_attachment",
            catalog_item_id=bolt,
            document_id=f"00000000-0000-4000-8000-{i:012}",
            project_id=world.projects[place],
            kind="datasheet",
            title=f"Datenblatt {i} ü",
        )

    for i, days in enumerate((datetime.now(UTC).date() + timedelta(days=10), None, date(2026, 1, 1))):
        await add("kyc_document", vendor_id=vendors["fixed"], doc_type="vat" if i else "insurance", expires_on=days)
    for year in (2024, 2026, 2025):
        await add(
            "scorecard",
            vendor_id=vendors["fixed"],
            period_start=date(year, 1, 1),
            period_end=date(year, 12, 31),
            delivery_score=Decimal("1"),
            quality_score=Decimal("2.5"),
            price_score=Decimal("3"),
            esg_score=Decimal("0"),
            composite_score=Decimal("1.63"),
            computed_at=next(clock),
        )
    for i, place in enumerate((None, "shared", "foreign", "archived")):
        warehouse = await add(
            "warehouse",
            code=f"T-{i}",
            name=f"Lager {i}",
            status="active",
            project_id=world.projects[place] if place else None,
        )
        world.objects[f"warehouse_{place or 'none'}"] = warehouse
        for found in (bolt, *bulk[: 2 if place else 300]):
            await add(
                "stock_balance",
                warehouse_id=warehouse,
                catalog_item_id=found,
                batch_lot="",
                quantity_on_hand=Decimal("2.5"),
                quantity_reserved=Decimal("0"),
                cost_state="unknown",
            )
    await for_writes(world)
    for i, (code, name, parent) in enumerate(
        (("T-31", "Schrauben Ö", None), ("T-3116", "Bolts", "T-31"), ("T-9", "Switched off", None))
    ):
        await add(
            "commodity_code", scheme="unspsc", code=code, name=name, level=1 + i % 2, parent_code=parent, active=i < 2
        )


def nets(body: object) -> bool:
    """The comparison, cheapest first."""
    return [(row["vendor_code"][2:], row["net_price"], row["discount_source"]) for row in body] == [
        ("quick", "5.0000", "none"),
        ("plain", "5.0000", "none"),
        ("overall", "6.6667", "overall"),
        ("tree", "7.5000", "category"),
        ("fixed", "8.0000", "item_fixed"),
        ("manual", "8.7500", "manual"),
        ("item", "9.0000", "item"),
    ]


#: The generated cases that take the id of a discount or an attachment for the one of its owner.
REPLACED = (
    "list_item_attachments:",
    "list_vendor_discounts:",
    "list_vendor_kyc: an unknown id",
    "list_vendor_scorecards: an unknown id",
)


def asked_by(case: Case) -> Case:
    """Tolerance profiles take a permission an editor lacks."""
    if case.name.startswith("list_tolerance_profiles:") and case.who == "ann":
        return replace(case, who="manager")
    return case


EMPTY = [
    Case(
        f"nothing on file: {path}",
        ROOT + path,
        who="manager",
        check=lambda body: body == [] or body["total"] == 0,
    )
    for path in ("categories", "commodity-codes", "tolerance-profiles", "vendors", "catalog-items", "warehouses")
]

CASES = [
    *(asked_by(case) for case in WRITTEN if not case.name.startswith(REPLACED)),
    *(
        Case(f"{what} of no vendor", VENDORS + "/{nothing}/" + what, check=lambda body: body == [])
        for what in ("kyc", "scorecards")
    ),
    Case("attachments one may open", ITEM + "attachments", check=lambda body: body["total"] == 2),
    Case("attachments, administrator", ITEM + "attachments", who="admin", check=lambda body: body["total"] == 5),
    Case("attachments, one who is in no project", ITEM + "attachments", who="stranger"),
    Case("attachments, a page", ITEM + "attachments?offset=1&limit=1", who="admin"),
    Case("attachments of no item", ITEMS + "/{nothing}/attachments", expect=404, by="python"),
    Case("catalog, a long page", ITEMS + "?limit=200", check=lambda body: len(body["items"]) == 200),
    Case("catalog, search by signs", ITEMS + "?search=100%25_", check=lambda body: body["total"] == 1),
    Case("catalog, search by maker", ITEMS + "?search=acme", check=lambda body: body["total"] == 1),
    Case("catalog, search by gtin", ITEMS + "?search=4006381", check=lambda body: body["total"] == 1),
    Case("catalog, search in capitals", ITEMS + "?search=BULK%20ITEM%2011"),
    Case("catalog, search by part number", ITEMS + "?search=mpn-77", check=lambda body: body["total"] == 1),
    Case(
        "catalog, a category",
        ITEMS + "?category_id={category}",
        check=lambda body: body["items"][0]["attachment_count"] == 6,
    ),
    Case("catalog, empty search", ITEMS + "?search=&offset=5&limit=3"),
    Case("catalog, far behind", ITEMS + "?offset=100000", check=lambda body: body["items"] == []),
    Case("catalog, too long a page", ITEMS + "?limit=201", expect=422, by="python"),
    Case("catalog, not a category", ITEMS + "?category_id=seven", expect=422, by="python"),
    Case("comparison", ITEM + "price-comparison", check=nets),
    Case("comparison, nobody sells it", ITEMS + "/{item_bare}/price-comparison", check=lambda body: body == []),
    Case("comparison of no item", ITEMS + "/{nothing}/price-comparison", expect=404, by="python"),
    *(
        Case(f"entries of the {key} list", ENTRIES % key + "?limit=5")
        for key in ("fixed", "item", "tree", "overall", "manual", "plain", "old", "later", "draft", "empty")
    ),
    Case("entries, a long page", ENTRIES % "fixed" + "?limit=200&offset=200"),
    Case(
        "entries, searched",
        ENTRIES % "fixed" + "?search=%20bolt%20",
        check=lambda body: body["total"] == 1 and body["price_list"]["entry_count"] == 0,
    ),
    Case("entries, searched by vendor number", ENTRIES % "tree" + "?search=v-tree"),
    Case("entries, a sign that stands for any", ENTRIES % "fixed" + "?search=item%201_0&limit=7"),
    Case("entries of no list", ROOT + "price-lists/{nothing}/entries", expect=404, by="python"),
    Case("price lists of a vendor", VENDORS + "/{vendor_fixed}/price-lists", check=lambda body: body["total"] == 2),
    Case("price lists, a page", VENDORS + "/{vendor_plain}/price-lists?limit=1&offset=1"),
    Case("price lists of no vendor", VENDORS + "/{nothing}/price-lists", expect=404, by="python"),
    Case("discounts of a vendor", VENDORS + "/{vendor_tree}/discounts", check=lambda body: body["total"] == 3),
    Case("discounts, a page", VENDORS + "/{vendor_tree}/discounts?limit=1&offset=2"),
    Case("discounts, none", VENDORS + "/{vendor_plain}/discounts", check=lambda body: body["total"] == 0),
    Case("discounts of no vendor", VENDORS + "/{nothing}/discounts", expect=404, by="python"),
    Case("kyc, undated", VENDORS + "/{vendor_fixed}/kyc", check=lambda body: len(body) == 3),
    Case("scorecards, the last two", VENDORS + "/{vendor_fixed}/scorecards?limit=2"),
    Case("vendors, blocked", VENDORS + "?status=blocked", check=lambda body: body["total"] == 1),
    Case("vendors, empty filter", VENDORS + "?status=&country_code=&limit=200"),
    Case("codes under a parent", ROOT + "commodity-codes?parent_code=T-31"),
    Case("codes by name", ROOT + "commodity-codes?search=schrauben%20%C3%B6"),
    Case("codes by code, level", ROOT + "commodity-codes?search=T-3116&level=2&scheme=unspsc"),
    Case("warehouses one may see", WAREHOUSES, check=lambda body: len([w for w in body if w["code"][:2] == "T-"]) == 2),
    Case("warehouses, administrator", WAREHOUSES, who="admin"),
    Case("stock, no project", WAREHOUSES + "/{warehouse_none}/balances", check=lambda body: len(body) == 301),
    Case("stock of a project", WAREHOUSES + "/{warehouse_shared}/balances", check=lambda body: len(body) == 3),
    Case("stock of a foreign project", WAREHOUSES + "/{warehouse_foreign}/balances", expect=404, by="python"),
    Case("stock of a foreign project, administrator", WAREHOUSES + "/{warehouse_foreign}/balances", who="admin"),
    Case("stock of no warehouse", WAREHOUSES + "/{nothing}/balances", expect=404, by="python"),
    *vendor_writes(),
    *item_writes(),
    *warehouse_and_pr_writes(),
]

LARGE = [
    ITEMS + "?limit=200",
    ENTRIES % "fixed" + "?limit=200",
    ITEM + "price-comparison",
    WAREHOUSES + "/{warehouse_none}/balances",
]
CASES += shipped.cases("/api/v1/supplier-catalogs/price-list-import-presets")

INVOICE = P + "invoice"
TABLES.insert(0, INVOICE)
CATEGORIES, DISCOUNTS = ROOT + "categories", ROOT + "discounts/"
PROFILES, INVOICES = ROOT + "tolerance-profiles", ROOT + "invoices"
OFFERS = VENDORS + "/{vendor_overall}/discounts"
LISTS = VENDORS + "/{vendor_plain}/price-lists"


async def changeable(world: World) -> None:
    """A discount, a fixed price and two tolerance profiles to change."""
    for name, more in (
        ("pct", {"discount_pct": Decimal("10.0000")}),
        ("fixed", {"fixed_net_price": Decimal("4.0000"), "catalog_item_id": world.objects["item_bolt"]}),
    ):
        world.objects[f"discount_{name}"] = await world.add(
            P + "discount_agreement",
            vendor_id=world.objects["vendor_plain"],
            name=f"Change {name}",
            active=True,
            created_at=datetime(2025, 2, 1, tzinfo=UTC),
            **more,
        )
    for name, floor, currency in (("held", "0", None), ("free", "5", "EUR")):
        world.objects[f"profile_{name}"] = await world.add(
            P + "tolerance_profile",
            name=f"T-{name}",
            price_tolerance_pct=Decimal("2.0000"),
            price_tolerance_abs=Decimal(floor),
            currency=currency,
            qty_tolerance_pct=Decimal("0"),
            period_tolerance_days=7,
            require_gr=True,
            is_default=False,
            created_at=datetime(2025, 2, 1, tzinfo=UTC),
        )
    await world.add(
        P + "vendor",
        code="T-HOLD",
        name="Holder",
        status="active",
        currency="JPY",
        payment_terms_days=30,
        tolerance_profile_name="T-held",
        created_at=datetime(2025, 2, 1, tzinfo=UTC),
    )


async def seed(world: World) -> None:
    await base_rows(world)
    await changeable(world)


def write(method: str, name: str, path: str, body: object = None, expect: int = 200, **how: Any) -> Case:
    return Case(name, path, method=method, body=body, expect=expect, **({"who": "admin"} | how))


def refused(method: str, name: str, path: str, body: object, expect: int, **how: Any) -> Case:
    return write(method, name, path, body, expect, **({"by": "python", "leaves": {}} | how))


def entry(item: str = "{item_bolt}", price: str = "12.34567", **more: object) -> dict[str, object]:
    return {"catalog_item_id": item, "unit_price": price, **more}


PCT, FIXED = DISCOUNTS + "{discount_pct}", DISCOUNTS + "{discount_fixed}"
HELD, FREE = PROFILES + "/{profile_held}", PROFILES + "/{profile_free}"
WARE = {"code": "W-9", "name": "Halle"}
BILL = {"number": "R-1", "vendor_id": "{vendor_plain}", "subtotal": "100.005", "tax": 19}

CASES += [
    write("POST", "new category", CATEGORIES, {"code": "N-1", "name": "Ø", "parent_id": "{category}"}, 201),
    write("POST", "new category twice", CATEGORIES, {"code": "N-2", "name": "n"}, 201, again=409),
    refused("POST", "a code in use", CATEGORIES, {"code": "T-KID", "name": "n"}, 409),
    refused("POST", "under no category", CATEGORIES, {"code": "N", "name": "n", "parent_id": "{nothing}"}, 404),
    refused("POST", "a category too deep", CATEGORIES, {"code": "N", "name": "n", "level": 11}, 422),
    refused("POST", "category as viewer", CATEGORIES, {"code": "N", "name": "n"}, 403, who="viewer"),
    write("POST", "new price list", LISTS, {"name": "2027", "entries": [entry()]}, 201),
    write("POST", "new empty price list", LISTS, {"name": "l", "currency": "usd", "valid_from": "2027-01-01"}, 201),
    write("POST", "price lists at once", LISTS, {"name": "l"}, 201, together=3),
    refused(
        "POST", "a list ending early", LISTS, {"name": "l", "valid_from": "2027-02-01", "valid_to": "2027-01-01"}, 422
    ),
    refused("POST", "one item twice", LISTS, {"name": "l", "entries": [entry(), entry()]}, 422),
    refused("POST", "an unknown item", LISTS, {"name": "l", "entries": [entry("{nothing}")]}, 404),
    refused("POST", "a list of no vendor", VENDORS + "/{nothing}/price-lists", {"name": "l"}, 404),
    refused("POST", "price list as viewer", LISTS, {"name": "l"}, 403, who="viewer"),
    write("POST", "new discount", OFFERS, {"name": " d ", "discount_pct": "12.5"}, 201),
    write(
        "POST",
        "new fixed price",
        OFFERS,
        {"name": "d", "fixed_net_price": "1.25", "catalog_item_id": "{item_bolt}"},
        201,
    ),
    write("POST", "discounts at once", OFFERS, {"name": "d", "discount_pct": 3}, 201, together=3),
    refused(
        "POST", "a discount of both kinds", OFFERS, {"name": "d", "discount_pct": "1", "fixed_net_price": "1"}, 422
    ),
    refused("POST", "a discount over a hundred", OFFERS, {"name": "d", "discount_pct": "100.5"}, 422),
    refused(
        "POST",
        "a fixed price above the list",
        OFFERS,
        {"name": "d", "fixed_net_price": "999999", "catalog_item_id": "{item_bolt}"},
        422,
    ),
    refused(
        "POST",
        "a discount on another vendor's list",
        OFFERS,
        {"name": "d", "discount_pct": "1", "price_list_id": "{list_plain}"},
        404,
    ),
    refused(
        "POST", "a discount of no vendor", VENDORS + "/{nothing}/discounts", {"name": "d", "discount_pct": "1"}, 404
    ),
    refused("POST", "discount as viewer", OFFERS, {"name": "d", "discount_pct": "1"}, 403, who="viewer"),
    write("PATCH", "change a discount", PCT, {"discount_pct": "20", "notes": "n", "valid_to": "2027-01-01"}),
    write("PATCH", "change a discount to the same", PCT, {"discount_pct": "10.0", "name": "Change pct"}),
    write("PATCH", "change discounts at once", PCT, {"discount_pct": "30"}, together=3),
    refused("PATCH", "take the name away", PCT, {"name": None}, 422),
    refused("PATCH", "take the basis away", PCT, {"discount_pct": None}, 422),
    refused("PATCH", "change no discount", DISCOUNTS + "{nothing}", {"name": "n"}, 404),
    refused("PATCH", "change a discount as viewer", PCT, {"name": "n"}, 403, who="viewer"),
    write("DELETE", "drop a discount", PCT, expect=204),
    write("DELETE", "drop a discount twice", PCT, expect=204, again=404),
    refused("DELETE", "drop a discount as viewer", FIXED, None, 403, who="viewer"),
    refused("DELETE", "drop no discount", DISCOUNTS + "{nothing}", None, 404),
    write("POST", "new warehouse", WAREHOUSES, WARE, 201),
    write(
        "POST",
        "new warehouse of a project",
        WAREHOUSES,
        WARE | {"project_id": "{shared}", "address": "x", "manager_user_id": "m"},
        201,
    ),
    write("POST", "new warehouse twice", WAREHOUSES, WARE, 201, again=409),
    refused("POST", "a warehouse code in use", WAREHOUSES, {"code": "T-0", "name": "n"}, 409),
    refused(
        "POST",
        "a warehouse of a foreign project",
        WAREHOUSES,
        WARE | {"project_id": "{foreign}"},
        404,
        who="manager",
    ),
    refused("POST", "warehouse as viewer", WAREHOUSES, WARE, 403, who="viewer"),
    write("POST", "new invoice", INVOICES, BILL, 201, leaves={f"INSERT {INVOICE}": 1}),
    write(
        "POST",
        "new invoice in yen",
        INVOICES,
        BILL | {"currency": "jpy", "subtotal": "10.5", "due_date": "soon"},
        201,
        leaves={f"INSERT {INVOICE}": 1},
    ),
    write("POST", "the same invoice twice", INVOICES, BILL, 201, again=201, leaves={f"INSERT {INVOICE}": 2}),
    refused("POST", "an invoice of no vendor", INVOICES, BILL | {"vendor_id": "{nothing}"}, 404),
    refused("POST", "an invoice of no order", INVOICES, BILL | {"po_id": "{nothing}"}, 400),
    refused("POST", "a negative invoice", INVOICES, BILL | {"subtotal": "-1"}, 422),
    refused("POST", "invoice as viewer", INVOICES, BILL, 403, who="viewer"),
    write("POST", "new profile", PROFILES, {"name": "n"}, 201),
    write(
        "POST",
        "new default profile",
        PROFILES,
        {"name": "n", "price_tolerance_abs": "7", "currency": "chf", "is_default": True},
        201,
    ),
    write("POST", "new profile twice", PROFILES, {"name": "n"}, 201, again=409),
    refused("POST", "a floor without a currency", PROFILES, {"name": "n", "price_tolerance_abs": "7"}, 422),
    refused("POST", "a profile name in use", PROFILES, {"name": "T-held"}, 409),
    refused("POST", "profile as viewer", PROFILES, {"name": "n"}, 403, who="viewer"),
    write(
        "PATCH",
        "change a profile",
        FREE,
        {"name": "T-new", "price_tolerance_pct": "3.5", "description": "d", "is_default": True},
    ),
    write("PATCH", "change nothing in a profile", FREE, {}, leaves={}),
    refused("PATCH", "clear the currency of a floor", FREE, {"currency": None}, 422),
    refused("PATCH", "rename a held profile", HELD, {"name": "T-other"}, 409),
    refused("PATCH", "change no profile", PROFILES + "/{nothing}", {"require_gr": False}, 404),
    refused("PATCH", "change a profile as viewer", FREE, {"require_gr": False}, 403, who="viewer"),
    write("DELETE", "drop a profile", FREE, expect=204),
    write("DELETE", "drop a profile twice", FREE, expect=204, again=404),
    refused("DELETE", "drop a held profile", HELD, None, 409),
    refused("DELETE", "drop a profile as viewer", FREE, None, 403, who="viewer"),
    refused("DELETE", "drop no profile", PROFILES + "/{nothing}", None, 404),
]

VALIDATION = ROOT + "price-lists/{%s}/validation"
_broken_seed = seed


async def seed_rules(world: World) -> None:
    """The rows above, and one list that breaks every rule it can."""
    await _broken_seed(world)
    vendor = await world.add(
        P + "vendor", code="T-rules", name="Rules", status="active", currency="EUR", payment_terms_days=30
    )
    found = await world.add(P + "price_list", vendor_id=vendor, name="Broken", currency="EUR", status="active")
    world.objects["list_broken"] = found
    links = (
        "https://example.com/a",
        "http://example.com/" + "x" * 90,
        "javascript:alert(1)",
        "https:///no-host",
        "https://exa mple.com",
    )
    for i, link in enumerate(links):
        item = await world.add(
            P + "catalog_item",
            sku=f"ZZ-RULE-{i}",
            name=f"Rule {i}",
            unit_of_measure="pcs",
            reorder_point=Decimal("0"),
            active=True,
            product_url=link,
        )
        await world.add(
            P + "catalog_entry",
            price_list_id=found,
            catalog_item_id=item,
            unit_price=Decimal("10.0000"),
            min_order_qty=Decimal("1"),
            lead_time_days=7,
            vendor_sku=(" same ", "SAME", "straße", "STRASSE", None)[i],
        )
        if i == 0:
            await world.add(
                P + "discount_agreement",
                vendor_id=vendor,
                name="Above",
                catalog_item_id=item,
                fixed_net_price=Decimal("12"),
                active=True,
            )
    await world.add(
        P + "discount_agreement", vendor_id=vendor, name="Too much", discount_pct=Decimal("120"), active=False
    )


seed = seed_rules


def failed_rules(*names: str):  # noqa: ANN201
    short = lambda body: {f["rule_id"].split(".")[1] for f in body["results"] if not f["passed"]}  # noqa: E731
    return lambda body: short(body) == set(names) and body["passed"] == (not names)


CASES += [
    Case(
        "validation, every rule it can break",
        VALIDATION % "list_broken",
        check=failed_rules(
            "net_not_above_gross", "discount_in_range", "no_duplicate_sku_in_price_list", "product_url_safe"
        ),
    ),
    Case("validation, German", VALIDATION % "list_broken", headers={"Accept-Language": "de"}),
    Case("validation of a clean list", VALIDATION % "list_fixed"),
    Case("validation of an empty list", VALIDATION % "list_empty", check=failed_rules()),
    Case("validation of an old list", VALIDATION % "list_old", check=lambda body: body["expired"]),
    Case("validation of no list", VALIDATION % "nothing", expect=404, by="python"),
    Case("validation, a role without the permission", VALIDATION % "list_fixed", who="nobody", expect=403),
]
