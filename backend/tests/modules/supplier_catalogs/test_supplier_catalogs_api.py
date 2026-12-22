"""Supplier catalogs HTTP API: endpoint contracts, two country setups (DE/EUR and JP/JPY, AE/AED), ownership as 404."""

from __future__ import annotations

import io
import uuid
from decimal import Decimal

import pytest
from httpx import AsyncClient

BASE = "/api/v1/supplier-catalogs"


def _code(prefix: str = "V") -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


async def _vendor(client, h, currency: str | None = "EUR", country: str = "DE", **kw) -> dict:
    body = {"code": _code(), "name": "Vendor " + country, "country_code": country, **kw}
    if currency is not None:
        body["currency"] = currency
    r = await client.post(f"{BASE}/vendors", json=body, headers=h)
    assert r.status_code == 201, r.text
    return r.json()


async def _item(client, h, **kw) -> dict:
    r = await client.post(f"{BASE}/catalog-items", json={"sku": _code("SKU"), "name": "Rebar B500", **kw}, headers=h)
    assert r.status_code == 201, r.text
    return r.json()


async def _project(client, h, currency: str, name: str = "P") -> str:
    r = await client.post("/api/v1/projects/", json={"name": f"{name} {currency}", "currency": currency}, headers=h)
    assert r.status_code in (200, 201), r.text
    return r.json()["id"]


# -- vendors -----------------------------------------------------------------


@pytest.mark.asyncio
async def test_vendor_crud_lifecycle_and_errors(client: AsyncClient, admin_auth) -> None:
    _, h = admin_auth
    de = await _vendor(client, h, "eur", "DE")
    jp = await _vendor(client, h, "JPY", "JP")
    ae = await _vendor(client, h, "AED", "AE")
    assert (de["currency"], jp["currency"], ae["currency"]) == ("EUR", "JPY", "AED")
    assert de["status"] == "active"

    blank = await _vendor(client, h, None, "AE")
    assert len(blank["currency"]) == 3 and blank["currency"].isupper()

    # validation and duplicates
    for bad in ({"currency": "EURO"}, {"currency": "E1"}, {"payment_terms_days": 999}, {"name": ""}):
        r = await client.post(f"{BASE}/vendors", json={"code": _code(), "name": "x", **bad}, headers=h)
        assert r.status_code == 422, bad
    assert (await client.post(f"{BASE}/vendors", json={"code": de["code"], "name": "x"}, headers=h)).status_code == 409

    # list: filters, total and pages
    page = (await client.get(f"{BASE}/vendors", params={"country_code": "JP", "limit": 1}, headers=h)).json()
    assert page["total"] >= 1 and len(page["items"]) == 1 and page["limit"] == 1
    assert all(v["country_code"] == "JP" for v in page["items"])
    assert (
        await client.get(f"{BASE}/vendors", params={"status": "blacklisted", "country_code": "ZZ"}, headers=h)
    ).json()["total"] == 0
    for params in ({"limit": 0}, {"limit": 201}, {"offset": -1}):
        assert (await client.get(f"{BASE}/vendors", params=params, headers=h)).status_code == 422

    # get / patch
    assert (await client.get(f"{BASE}/vendors/{de['id']}", headers=h)).json()["code"] == de["code"]
    assert (await client.get(f"{BASE}/vendors/{uuid.uuid4()}", headers=h)).status_code == 404
    r = await client.patch(f"{BASE}/vendors/{de['id']}", json={"currency": "chf", "notes": "n"}, headers=h)
    assert r.status_code == 200 and r.json()["currency"] == "CHF"
    for field in ("name", "currency", "payment_terms_days"):
        assert (await client.patch(f"{BASE}/vendors/{de['id']}", json={field: None}, headers=h)).status_code == 422, (
            field
        )
    assert (await client.patch(f"{BASE}/vendors/{uuid.uuid4()}", json={"notes": "x"}, headers=h)).status_code == 404

    # rating
    assert (await client.post(f"{BASE}/vendors/{de['id']}/rating", json={"rating": 4}, headers=h)).json()["rating"] == 4
    for bad in (0, 6):
        assert (
            await client.post(f"{BASE}/vendors/{de['id']}/rating", json={"rating": bad}, headers=h)
        ).status_code == 422
    assert (
        await client.post(f"{BASE}/vendors/{uuid.uuid4()}/rating", json={"rating": 3}, headers=h)
    ).status_code == 404

    # status lifecycle
    r = await client.patch(f"{BASE}/vendors/{jp['id']}/suspend", params={"reason": "audit"}, headers=h)
    assert r.json()["status"] == "suspended"
    assert (await client.patch(f"{BASE}/vendors/{jp['id']}/suspend", headers=h)).status_code == 400
    assert (await client.patch(f"{BASE}/vendors/{jp['id']}/blacklist", headers=h)).json()["status"] == "blacklisted"
    assert (await client.patch(f"{BASE}/vendors/{uuid.uuid4()}/blacklist", headers=h)).status_code == 404

    # delete: free vendor goes, referenced vendor is refused
    assert (await client.delete(f"{BASE}/vendors/{blank['id']}", headers=h)).status_code == 204
    assert (await client.delete(f"{BASE}/vendors/{blank['id']}", headers=h)).status_code == 404
    await client.post(f"{BASE}/vendors/{ae['id']}/kyc", json={"doc_type": "trn"}, headers=h)
    r = await client.delete(f"{BASE}/vendors/{ae['id']}", headers=h)
    assert r.status_code == 409


@pytest.mark.asyncio
async def test_permissions(client: AsyncClient, admin_auth, viewer_auth) -> None:
    _, h = admin_auth
    _, v = viewer_auth
    assert (await client.get(f"{BASE}/vendors", headers=v)).status_code == 200
    r = await client.post(f"{BASE}/vendors", json={"code": _code(), "name": "x"}, headers=v)
    assert r.status_code == 403
    vendor = await _vendor(client, h)
    assert (await client.delete(f"{BASE}/vendors/{vendor['id']}", headers=v)).status_code == 403
    assert (await client.get(f"{BASE}/vendors")).status_code in (401, 403)


# -- catalog -----------------------------------------------------------------


@pytest.mark.asyncio
async def test_categories_and_items(client: AsyncClient, admin_auth) -> None:
    _, h = admin_auth
    code = _code("CAT")
    r = await client.post(f"{BASE}/categories", json={"code": code, "name": "Steel"}, headers=h)
    assert r.status_code == 201
    cat = r.json()
    assert (await client.post(f"{BASE}/categories", json={"code": code, "name": "Steel"}, headers=h)).status_code == 409
    # the refusal speaks the caller's language
    de = await client.post(
        f"{BASE}/categories", json={"code": code, "name": "Steel"}, headers={**h, "Accept-Language": "de"}
    )
    assert de.status_code == 409 and "existiert bereits" in de.json()["detail"] and code in de.json()["detail"]
    r = await client.post(
        f"{BASE}/categories", json={"code": _code("CAT"), "name": "x", "parent_id": str(uuid.uuid4())}, headers=h
    )
    assert r.status_code == 404
    child = await client.post(
        f"{BASE}/categories",
        json={"code": _code("CAT"), "name": "Rebar", "parent_id": cat["id"], "level": 1},
        headers=h,
    )
    assert child.status_code == 201
    assert code in {c["code"] for c in (await client.get(f"{BASE}/categories", headers=h)).json()}

    item = await _item(client, h, category_id=cat["id"], unit_of_measure="t", reorder_point="5")
    assert item["category_id"] == cat["id"] and item["active"] is True
    dup = await client.post(f"{BASE}/catalog-items", json={"sku": item["sku"], "name": "x"}, headers=h)
    assert dup.status_code == 409
    for bad in (
        {"category_id": str(uuid.uuid4())},
        {"reorder_point": "-1"},
        {"sku": ""},
        {"product_url": "javascript:alert(1)"},
    ):
        r = await client.post(f"{BASE}/catalog-items", json={"sku": _code("SKU"), "name": "x", **bad}, headers=h)
        assert r.status_code in (404, 422), bad

    # list: category / search / pages
    for i in range(3):
        await _item(client, h, category_id=cat["id"], name=f"Anchor bolt {i}")
    page = (await client.get(f"{BASE}/catalog-items", params={"category_id": cat["id"], "limit": 2}, headers=h)).json()
    assert page["total"] == 4 and len(page["items"]) == 2
    found = (
        await client.get(f"{BASE}/catalog-items", params={"search": "Anchor bolt", "category_id": cat["id"]}, headers=h)
    ).json()
    assert found["total"] == 3
    assert (await client.get(f"{BASE}/catalog-items", params={"search": item["sku"]}, headers=h)).json()["total"] >= 1

    # patch
    r = await client.patch(
        f"{BASE}/catalog-items/{item['id']}", json={"name": "Rebar B500B", "active": False}, headers=h
    )
    assert r.status_code == 200 and r.json()["name"] == "Rebar B500B" and r.json()["active"] is False
    assert r.json()["sku"] == item["sku"]
    for field in ("name", "unit_of_measure", "reorder_point", "active"):
        assert (
            await client.patch(f"{BASE}/catalog-items/{item['id']}", json={field: None}, headers=h)
        ).status_code == 422, field
    assert (
        await client.patch(f"{BASE}/catalog-items/{item['id']}", json={"commodity_scheme": "nope"}, headers=h)
    ).status_code == 422
    assert (
        await client.patch(f"{BASE}/catalog-items/{uuid.uuid4()}", json={"name": "x"}, headers=h)
    ).status_code == 404

    # delete: free one goes, a quoted one is refused
    free = await _item(client, h)
    assert (await client.delete(f"{BASE}/catalog-items/{free['id']}", headers=h)).status_code == 204
    assert (await client.delete(f"{BASE}/catalog-items/{free['id']}", headers=h)).status_code == 404
    vendor = await _vendor(client, h)
    pl = await client.post(
        f"{BASE}/price-lists/{vendor['id']}",
        json={"name": "L", "entries": [{"catalog_item_id": item["id"], "unit_price": "10"}]},
        headers=h,
    )
    assert pl.status_code == 201
    assert (await client.delete(f"{BASE}/catalog-items/{item['id']}", headers=h)).status_code == 409


# -- price lists, discounts, comparison --------------------------------------


@pytest.mark.asyncio
async def test_price_list_currency_comes_from_the_vendor(client: AsyncClient, admin_auth) -> None:
    _, h = admin_auth
    item = await _item(client, h)
    expected = {}
    for country, currency in (("DE", "EUR"), ("JP", "JPY"), ("AE", "AED")):
        v = await _vendor(client, h, currency, country)
        r = await client.post(
            f"{BASE}/price-lists/{v['id']}",
            json={"name": f"List {country}", "entries": [{"catalog_item_id": item["id"], "unit_price": "100.50"}]},
            headers=h,
        )
        assert r.status_code == 201, r.text
        assert r.json()["currency"] == currency
        expected[v["id"]] = currency
    cmp_rows = (await client.get(f"{BASE}/catalog-items/{item['id']}/price-comparison", headers=h)).json()
    assert {r["vendor_id"]: r["currency"] for r in cmp_rows} == expected
    assert (await client.get(f"{BASE}/catalog-items/{uuid.uuid4()}/price-comparison", headers=h)).status_code == 404


@pytest.mark.asyncio
async def test_price_list_validation_and_listing(client: AsyncClient, admin_auth) -> None:
    _, h = admin_auth
    v = await _vendor(client, h, "AED", "AE")
    item = await _item(client, h)
    url = f"{BASE}/price-lists/{v['id']}"
    entry = {"catalog_item_id": item["id"], "unit_price": "5"}
    assert (await client.post(f"{BASE}/price-lists/{uuid.uuid4()}", json={"name": "x"}, headers=h)).status_code == 404
    bad = [
        {"name": "x", "currency": "DIRHAM"},
        {"name": "x", "valid_from": "01/02/2026"},
        {"name": "x", "valid_from": "2026-06-01", "valid_to": "2026-05-01"},
        {"name": "x", "entries": [{"catalog_item_id": str(uuid.uuid4()), "unit_price": "1"}]},
        {"name": "x", "entries": [entry, entry]},
        {"name": "x", "entries": [{**entry, "unit_price": "-1"}]},
    ]
    for body in bad:
        r = await client.post(url, json=body, headers=h)
        assert r.status_code in (404, 422), (body, r.status_code, r.text)
    ok = await client.post(
        url, json={"name": "Q1", "valid_from": "2026-01-01", "valid_to": "2026-12-31", "entries": [entry]}, headers=h
    )
    assert ok.status_code == 201
    pl_id = ok.json()["id"]
    lst = (await client.get(f"{BASE}/vendors/{v['id']}/price-lists", params={"limit": 1}, headers=h)).json()
    assert lst["total"] == 1 and lst["items"][0]["id"] == pl_id
    entries = (await client.get(f"{BASE}/price-lists/{pl_id}/entries", headers=h)).json()
    assert entries["total"] == 1 and Decimal(entries["items"][0]["gross_price"]) == Decimal("5")
    assert (await client.get(f"{BASE}/price-lists/{uuid.uuid4()}/entries", headers=h)).status_code == 404
    val = (await client.get(f"{BASE}/price-lists/{pl_id}/validation", headers=h)).json()
    assert val["price_list_id"] == pl_id and isinstance(val["results"], list)


@pytest.mark.asyncio
async def test_legacy_csv_import_rejects_bad_prices_and_defaults_currency(client: AsyncClient, admin_auth) -> None:
    _, h = admin_auth
    v = await _vendor(client, h, "JPY", "JP")
    a, b, c = await _item(client, h), await _item(client, h), await _item(client, h)
    csv_text = f"sku,unit_price,lead_time_days\n{a['sku']},120,3\n{b['sku']},-5,3\n{c['sku']},NaN,3\nNO-SUCH-SKU,10,3\n"
    files = {"file": ("prices.csv", io.BytesIO(csv_text.encode()), "text/csv")}
    r = await client.post(f"{BASE}/price-lists/{v['id']}/import", files=files, headers=h)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["imported_count"] == 1
    assert any("invalid unit_price" in e for e in body["errors"]) and any("unknown sku" in e for e in body["errors"])
    pls = (await client.get(f"{BASE}/vendors/{v['id']}/price-lists", headers=h)).json()["items"]
    assert pls[0]["currency"] == "JPY"  # not a hard-coded EUR
    files = {"file": ("prices.csv", io.BytesIO(csv_text.encode()), "text/csv")}
    r = await client.post(f"{BASE}/price-lists/{v['id']}/import", params={"currency": "x1"}, files=files, headers=h)
    assert r.status_code == 422
    files = {"file": ("prices.csv", io.BytesIO(csv_text.encode()), "text/csv")}
    assert (await client.post(f"{BASE}/price-lists/{uuid.uuid4()}/import", files=files, headers=h)).status_code == 404


@pytest.mark.asyncio
async def test_import_preview_and_commit(client: AsyncClient, admin_auth) -> None:
    _, h = admin_auth
    v = await _vendor(client, h, "EUR", "DE")
    a = await _item(client, h)
    presets = (await client.get(f"{BASE}/price-list-import-presets", headers=h)).json()
    assert presets and {"name", "fields"} <= set(presets[0])
    csv = f"sku,unit_price\n{a['sku']},12.5\n".encode()

    def files():
        return {"file": ("p.csv", io.BytesIO(csv), "text/csv")}

    pre = await client.post(f"{BASE}/price-lists/{v['id']}/import/preview", files=files(), headers=h)
    assert pre.status_code == 200, pre.text
    before = (await client.get(f"{BASE}/vendors/{v['id']}/price-lists", headers=h)).json()["total"]
    assert before == 0  # a dry run writes nothing
    r = await client.post(
        f"{BASE}/price-lists/{v['id']}/import/preview", files=files(), data={"mapping": "[1]"}, headers=h
    )
    assert r.status_code == 422
    r = await client.post(
        f"{BASE}/price-lists/{v['id']}/import/commit", files=files(), data={"name": "Jan", "currency": "chf"}, headers=h
    )
    assert r.status_code == 201, r.text
    pls = (await client.get(f"{BASE}/vendors/{v['id']}/price-lists", headers=h)).json()["items"]
    assert [p["currency"] for p in pls] == ["CHF"]
    r = await client.post(
        f"{BASE}/price-lists/{v['id']}/import/commit", files=files(), data={"currency": "12"}, headers=h
    )
    assert r.status_code == 422
    r = await client.post(
        f"{BASE}/price-lists/{v['id']}/import/commit",
        files=files(),
        data={"valid_from": "2026-06-01", "valid_to": "2026-05-01"},
        headers=h,
    )
    assert r.status_code == 422
    assert (
        await client.post(f"{BASE}/price-lists/{uuid.uuid4()}/import/preview", files=files(), headers=h)
    ).status_code == 404


@pytest.mark.asyncio
async def test_discount_agreements(client: AsyncClient, admin_auth) -> None:
    _, h = admin_auth
    v = await _vendor(client, h, "EUR", "DE")
    item = await _item(client, h)
    pl = (
        await client.post(
            f"{BASE}/price-lists/{v['id']}",
            json={"name": "L", "entries": [{"catalog_item_id": item["id"], "unit_price": "200"}]},
            headers=h,
        )
    ).json()
    url = f"{BASE}/vendors/{v['id']}/discounts"
    for bad in (
        {"name": "x"},
        {"name": "x", "discount_pct": "101"},
        {"name": "x", "discount_pct": "10", "fixed_net_price": "5", "catalog_item_id": item["id"]},
        {"name": "x", "discount_pct": "10", "valid_from": "2026-06-01", "valid_to": "2026-05-01"},
        {"name": "x", "fixed_net_price": "5"},
    ):
        assert (await client.post(url, json=bad, headers=h)).status_code == 422, bad
    r = await client.post(url, json={"name": "Framework", "discount_pct": "10"}, headers=h)
    assert r.status_code == 201, r.text
    agr = r.json()
    entries = (await client.get(f"{BASE}/price-lists/{pl['id']}/entries", headers=h)).json()
    assert Decimal(entries["items"][0]["net_price"]) == Decimal("180")
    assert (await client.get(url, params={"limit": 1}, headers=h)).json()["total"] == 1
    for field in ("name", "active"):
        assert (await client.patch(f"{BASE}/discounts/{agr['id']}", json={field: None}, headers=h)).status_code == 422
    r = await client.patch(f"{BASE}/discounts/{agr['id']}", json={"discount_pct": "25"}, headers=h)
    assert r.status_code == 200
    entries = (await client.get(f"{BASE}/price-lists/{pl['id']}/entries", headers=h)).json()
    assert Decimal(entries["items"][0]["net_price"]) == Decimal("150")
    assert (await client.delete(f"{BASE}/discounts/{agr['id']}", headers=h)).status_code == 204
    assert (await client.delete(f"{BASE}/discounts/{agr['id']}", headers=h)).status_code == 404
    assert (await client.patch(f"{BASE}/discounts/{uuid.uuid4()}", json={"notes": "x"}, headers=h)).status_code == 404


@pytest.mark.asyncio
async def test_item_attachments_follow_project_access(
    client: AsyncClient, admin_auth, project_id, editor_auth, editor_project_id
) -> None:
    _, h = admin_auth
    _, ed = editor_auth
    from app.database import async_session_factory
    from app.modules.documents.models import Document

    async with async_session_factory() as session:
        doc = Document(project_id=uuid.UUID(project_id), name="Datasheet.pdf", uploaded_by=admin_auth[0])
        session.add(doc)
        await session.commit()
        doc_id = str(doc.id)
    item = await _item(client, h)
    url = f"{BASE}/catalog-items/{item['id']}/attachments"
    # the editor cannot reach the project that holds the document
    assert (await client.post(url, json={"document_id": doc_id}, headers=ed)).status_code == 404
    assert (await client.post(url, json={"document_id": str(uuid.uuid4())}, headers=h)).status_code == 404
    assert (await client.post(url, json={"document_id": doc_id, "kind": "bogus"}, headers=h)).status_code == 422
    r = await client.post(url, json={"document_id": doc_id, "title": "Spec"}, headers=h)
    assert r.status_code == 201 and r.json()["title"] == "Spec"
    att = r.json()
    assert (await client.get(url, headers=h)).json()["total"] == 1
    assert (await client.get(url, headers=ed)).json()["total"] == 0  # hidden, not leaked
    assert (await client.delete(f"{url}/{att['id']}", headers=ed)).status_code == 404
    assert (await client.delete(f"{url}/{att['id']}", headers=h)).status_code == 204
    assert (await client.delete(f"{url}/{att['id']}", headers=h)).status_code == 404
    assert (await client.get(f"{BASE}/catalog-items/{uuid.uuid4()}/attachments", headers=h)).status_code == 404


# -- requisition, order, receipt, invoice, stock ------------------------------


async def _approved_pr(client, h, project: str, item: dict, qty: str, price: str) -> dict:
    r = await client.post(
        f"{BASE}/prs",
        json={
            "project_id": project,
            "lines": [
                {"catalog_item_id": item["id"], "description": "Rebar", "quantity": qty, "estimated_unit_price": price}
            ],
        },
        headers=h,
    )
    assert r.status_code == 201, r.text
    pr = r.json()
    assert (await client.post(f"{BASE}/prs/{pr['id']}/submit", headers=h)).status_code == 200
    r = await client.post(f"{BASE}/prs/{pr['id']}/approve", headers=h)
    assert r.status_code == 200, r.text
    return pr


@pytest.mark.asyncio
async def test_pr_to_po_rounds_in_the_project_currency(client: AsyncClient, admin_auth) -> None:
    _, h = admin_auth
    item = await _item(client, h)
    for currency, expect_line in (("JPY", "31"), ("AED", "31.20")):
        project = await _project(client, h, currency)
        vendor = await _vendor(client, h, currency, "JP" if currency == "JPY" else "AE")
        r = await client.post(
            f"{BASE}/prs",
            json={
                "project_id": project,
                "lines": [
                    {
                        "catalog_item_id": item["id"],
                        "description": "Rebar",
                        "quantity": "3",
                        "estimated_unit_price": "10.4",
                    }
                ],
            },
            headers=h,
        )
        assert r.status_code == 201, r.text
        pr = r.json()
        assert pr["currency"] == currency  # inherited from the project, never a hard-coded EUR
        assert Decimal(pr["total_estimate"]) == Decimal(expect_line)
        assert Decimal(pr["lines"][0]["estimated_total"]) == Decimal(expect_line)
        assert (
            await client.post(f"{BASE}/prs/{pr['id']}/convert-to-po", params={"vendor_id": vendor["id"]}, headers=h)
        ).status_code == 400
        await client.post(f"{BASE}/prs/{pr['id']}/submit", headers=h)
        assert (await client.post(f"{BASE}/prs/{pr['id']}/approve", headers=h)).status_code == 200
        r = await client.post(f"{BASE}/prs/{pr['id']}/convert-to-po", params={"vendor_id": vendor["id"]}, headers=h)
        assert r.status_code == 200, r.text
        po = r.json()
        assert po["currency"] == currency and Decimal(po["subtotal"]) == Decimal(expect_line)
        # a converted requisition cannot be converted twice
        assert (
            await client.post(f"{BASE}/prs/{pr['id']}/convert-to-po", params={"vendor_id": vendor["id"]}, headers=h)
        ).status_code == 400
    assert (await client.post(f"{BASE}/prs/{uuid.uuid4()}/submit", headers=h)).status_code == 404
    assert (await client.post(f"{BASE}/prs/{uuid.uuid4()}/approve", headers=h)).status_code == 404
    assert (await client.post(f"{BASE}/prs/{uuid.uuid4()}/reject", headers=h)).status_code == 404


@pytest.mark.asyncio
async def test_pr_reject_and_validation(client: AsyncClient, admin_auth, project_id) -> None:
    _, h = admin_auth
    bad = [
        {"project_id": project_id, "currency": "XX"},
        {"project_id": project_id, "lines": [{"description": "x", "quantity": "0"}]},
        {"project_id": project_id, "lines": [{"description": "x", "quantity": "1", "estimated_unit_price": "-1"}]},
        {"project_id": str(uuid.uuid4())},
    ]
    for body in bad:
        r = await client.post(f"{BASE}/prs", json=body, headers=h)
        assert r.status_code in (404, 422), (body, r.status_code)
    pr = (
        await client.post(
            f"{BASE}/prs",
            json={
                "project_id": project_id,
                "lines": [{"description": "Nails", "quantity": "5", "estimated_unit_price": "1"}],
            },
            headers=h,
        )
    ).json()
    assert (await client.post(f"{BASE}/prs/{pr['id']}/approve", headers=h)).status_code == 400  # not submitted
    await client.post(f"{BASE}/prs/{pr['id']}/submit", headers=h)
    r = await client.post(f"{BASE}/prs/{pr['id']}/reject", params={"reason": "no budget"}, headers=h)
    assert r.status_code == 200 and r.json()["status"] == "rejected"


@pytest.mark.asyncio
async def test_po_lifecycle_receipt_invoice_and_stock(client: AsyncClient, admin_auth) -> None:
    _, h = admin_auth
    project = await _project(client, h, "JPY", "Flow")
    vendor = await _vendor(client, h, "JPY", "JP")
    item = await _item(client, h)
    r = await client.post(
        f"{BASE}/pos",
        json={
            "project_id": project,
            "vendor_id": vendor["id"],
            "tax": "10.6",
            "lines": [
                {"catalog_item_id": item["id"], "description": "Rebar", "ordered_qty": "3", "unit_price": "10.4"}
            ],
        },
        headers=h,
    )
    assert r.status_code == 201, r.text
    po = r.json()
    assert po["currency"] == "JPY"
    assert (Decimal(po["subtotal"]), Decimal(po["tax"]), Decimal(po["total"])) == (
        Decimal("31"),
        Decimal("11"),
        Decimal("42"),
    )
    assert Decimal(po["lines"][0]["line_total"]) == Decimal("31")

    # validation
    for body in (
        {"project_id": project, "vendor_id": vendor["id"], "currency": "JP"},
        {"project_id": project, "vendor_id": str(uuid.uuid4())},
        {
            "project_id": project,
            "vendor_id": vendor["id"],
            "lines": [{"description": "x", "ordered_qty": "1"}],
        },  # no price source
    ):
        assert (await client.post(f"{BASE}/pos", json=body, headers=h)).status_code in (404, 422), body

    # lifecycle order is enforced
    assert (await client.post(f"{BASE}/pos/{po['id']}/acknowledge", headers=h)).status_code == 400
    assert (await client.post(f"{BASE}/pos/{po['id']}/send", headers=h)).status_code == 200
    assert (await client.post(f"{BASE}/pos/{po['id']}/acknowledge", headers=h)).status_code == 200

    wh_code = _code("WH")
    wh = await client.post(
        f"{BASE}/warehouses", json={"code": wh_code, "name": "Main yard", "project_id": project}, headers=h
    )
    assert wh.status_code == 201, wh.text
    wh = wh.json()
    assert (
        await client.post(f"{BASE}/warehouses", json={"code": wh_code, "name": "dup"}, headers=h)
    ).status_code == 409
    line_id = po["lines"][0]["id"]
    r = await client.post(
        f"{BASE}/goods-receipts",
        json={"po_id": po["id"], "warehouse_id": wh["id"], "lines": [{"po_line_id": line_id, "received_qty": "2"}]},
        headers=h,
    )
    assert r.status_code == 201, r.text
    bal = (await client.get(f"{BASE}/warehouses/{wh['id']}/balances", headers=h)).json()
    assert [Decimal(b["quantity_on_hand"]) for b in bal] == [Decimal("2")]
    assert bal[0]["currency"] == "JPY"
    # more than ordered, rejected > received and a foreign warehouse are refused
    bad_gr = {
        "po_id": po["id"],
        "warehouse_id": wh["id"],
        "lines": [{"po_line_id": line_id, "received_qty": "1", "rejected_qty": "2"}],
    }
    assert (await client.post(f"{BASE}/goods-receipts", json=bad_gr, headers=h)).status_code == 422
    assert (
        await client.post(
            f"{BASE}/goods-receipts", json={**bad_gr, "warehouse_id": str(uuid.uuid4()), "lines": []}, headers=h
        )
    ).status_code == 404

    # stock moves
    stock = {"catalog_item_id": item["id"], "warehouse_id": wh["id"]}
    assert (await client.post(f"{BASE}/stock/reserve", json={**stock, "quantity": "5"}, headers=h)).status_code == 400
    assert (await client.post(f"{BASE}/stock/reserve", json={**stock, "quantity": "1"}, headers=h)).status_code == 200
    assert (await client.post(f"{BASE}/stock/issue", json={**stock, "quantity": "9"}, headers=h)).status_code == 400
    assert (await client.post(f"{BASE}/stock/issue", json={**stock, "quantity": "1"}, headers=h)).status_code == 200
    assert (await client.post(f"{BASE}/stock/reserve", json={**stock, "quantity": "0"}, headers=h)).status_code == 422
    ghost = {"catalog_item_id": str(uuid.uuid4()), "warehouse_id": wh["id"], "quantity": "1"}
    assert (await client.post(f"{BASE}/stock/reserve", json=ghost, headers=h)).status_code == 404
    assert (await client.post(f"{BASE}/stock/issue", json=ghost, headers=h)).status_code == 404
    r = await client.post(
        f"{BASE}/stock/stocktake/{wh['id']}",
        json={"counts": [{"catalog_item_id": item["id"], "counted_qty": "4"}]},
        headers=h,
    )
    assert r.status_code == 200 and Decimal(r.json()[0]["quantity"]) == Decimal("3")
    assert (
        await client.post(
            f"{BASE}/stock/stocktake/{wh['id']}",
            json={"counts": [{"catalog_item_id": item["id"], "counted_qty": "-1"}]},
            headers=h,
        )
    ).status_code == 422
    assert (
        await client.post(f"{BASE}/stock/stocktake/{uuid.uuid4()}", json={"counts": []}, headers=h)
    ).status_code == 404
    assert (await client.get(f"{BASE}/warehouses/{uuid.uuid4()}/balances", headers=h)).status_code == 404

    # warehouse maintenance
    assert (await client.patch(f"{BASE}/warehouses/{wh['id']}", json={"name": None}, headers=h)).status_code == 422
    assert (await client.patch(f"{BASE}/warehouses/{wh['id']}", json={"name": "Yard 2"}, headers=h)).json()[
        "name"
    ] == "Yard 2"
    assert (await client.delete(f"{BASE}/warehouses/{wh['id']}", headers=h)).status_code == 409  # stock on hand
    empty = (await client.post(f"{BASE}/warehouses", json={"code": _code("WH"), "name": "Empty"}, headers=h)).json()
    assert any(w["id"] == empty["id"] for w in (await client.get(f"{BASE}/warehouses", headers=h)).json())
    assert (await client.delete(f"{BASE}/warehouses/{empty['id']}", headers=h)).status_code == 204

    # invoice: currency comes from the PO, totals round to whole yen
    r = await client.post(
        f"{BASE}/invoices",
        json={"number": _code("INV"), "vendor_id": vendor["id"], "po_id": po["id"], "subtotal": "31.4", "tax": "3.4"},
        headers=h,
    )
    assert r.status_code == 201, r.text
    inv = r.json()
    assert inv["currency"] == "JPY" and (Decimal(inv["subtotal"]), Decimal(inv["tax"]), Decimal(inv["total"])) == (
        Decimal("31"),
        Decimal("3"),
        Decimal("34"),
    )
    assert (
        await client.post(
            f"{BASE}/invoices",
            json={"number": "x", "vendor_id": vendor["id"], "po_id": str(uuid.uuid4()), "subtotal": "1"},
            headers=h,
        )
    ).status_code == 400
    assert (
        await client.post(
            f"{BASE}/invoices", json={"number": "x", "vendor_id": vendor["id"], "subtotal": "-1"}, headers=h
        )
    ).status_code == 422
    r = await client.post(f"{BASE}/invoices/{inv['id']}/match", headers=h)
    assert r.status_code == 200, r.text
    assert (
        await client.post(f"{BASE}/invoices/{inv['id']}/match", params={"tolerance_pct": 150}, headers=h)
    ).status_code == 422
    assert (await client.post(f"{BASE}/invoices/{uuid.uuid4()}/match", headers=h)).status_code == 404

    assert (await client.post(f"{BASE}/pos/{po['id']}/close", headers=h)).status_code in (200, 400)
    assert (await client.post(f"{BASE}/pos/{uuid.uuid4()}/send", headers=h)).status_code == 404


@pytest.mark.asyncio
async def test_foreign_project_documents_are_404(
    client: AsyncClient, admin_auth, project_id, editor_auth, editor_project_id
) -> None:
    _, h = admin_auth
    _, ed = editor_auth
    vendor = await _vendor(client, h, "AED", "AE")
    # an editor cannot raise a PR, an order or a warehouse against someone else's project
    assert (await client.post(f"{BASE}/prs", json={"project_id": project_id}, headers=ed)).status_code == 404
    po_body = {"project_id": project_id, "vendor_id": vendor["id"]}
    assert (await client.post(f"{BASE}/pos", json=po_body, headers=ed)).status_code == 404
    assert (
        await client.post(
            f"{BASE}/warehouses", json={"code": _code("WH"), "name": "x", "project_id": project_id}, headers=ed
        )
    ).status_code == 404
    assert (
        await client.get(f"{BASE}/migration/preview", params={"project_id": project_id}, headers=ed)
    ).status_code == 404
    # nor read or touch the admin's order, requisition or warehouse
    pr = (await client.post(f"{BASE}/prs", json={"project_id": project_id}, headers=h)).json()
    po = (await client.post(f"{BASE}/pos", json=po_body, headers=h)).json()
    wh = (
        await client.post(
            f"{BASE}/warehouses", json={"code": _code("WH"), "name": "x", "project_id": project_id}, headers=h
        )
    ).json()
    for url in (
        f"/prs/{pr['id']}/submit",
        f"/prs/{pr['id']}/approve",
        f"/prs/{pr['id']}/reject",
        f"/pos/{po['id']}/send",
        f"/pos/{po['id']}/acknowledge",
        f"/pos/{po['id']}/close",
    ):
        assert (await client.post(f"{BASE}{url}", headers=ed)).status_code == 404, url
    assert (await client.patch(f"{BASE}/warehouses/{wh['id']}", json={"name": "y"}, headers=ed)).status_code == 404
    assert (await client.delete(f"{BASE}/warehouses/{wh['id']}", headers=ed)).status_code == 404
    assert (await client.get(f"{BASE}/warehouses/{wh['id']}/balances", headers=ed)).status_code == 404
    assert wh["id"] not in {w["id"] for w in (await client.get(f"{BASE}/warehouses", headers=ed)).json()}
    inv = (
        await client.post(
            f"{BASE}/invoices",
            json={"number": _code("I"), "vendor_id": vendor["id"], "po_id": po["id"], "subtotal": "1"},
            headers=h,
        )
    ).json()
    assert (await client.post(f"{BASE}/invoices/{inv['id']}/match", headers=ed)).status_code == 404


# -- tolerance profiles, KYC, scorecards, codes, peppol -----------------------


@pytest.mark.asyncio
async def test_tolerance_profiles(client: AsyncClient, admin_auth) -> None:
    _, h = admin_auth
    url = f"{BASE}/tolerance-profiles"
    name = _code("TP")
    r = await client.post(url, json={"name": name, "price_tolerance_abs": "50", "currency": "AED"}, headers=h)
    assert r.status_code == 201, r.text
    prof = r.json()
    assert prof["currency"] == "AED"
    # a floor without its currency is not a number anybody can read
    assert (
        await client.post(url, json={"name": _code("TP"), "price_tolerance_abs": "50"}, headers=h)
    ).status_code == 422
    assert (
        await client.post(url, json={"name": _code("TP"), "price_tolerance_pct": "101"}, headers=h)
    ).status_code == 422
    assert name in {p["name"] for p in (await client.get(url, headers=h)).json()}
    assert (await client.patch(f"{url}/{prof['id']}", json={"price_tolerance_pct": None}, headers=h)).status_code == 422
    r = await client.patch(f"{url}/{prof['id']}", json={"qty_tolerance_pct": "3"}, headers=h)
    assert r.status_code == 200 and Decimal(r.json()["qty_tolerance_pct"]) == Decimal("3")
    assert (await client.patch(f"{url}/{uuid.uuid4()}", json={"qty_tolerance_pct": "3"}, headers=h)).status_code == 404
    v = await _vendor(client, h, "AED", "AE", tolerance_profile_name=name)
    assert (await client.delete(f"{url}/{prof['id']}", headers=h)).status_code == 409  # a vendor uses it
    await client.patch(f"{BASE}/vendors/{v['id']}", json={"tolerance_profile_name": "default"}, headers=h)
    assert (await client.delete(f"{url}/{prof['id']}", headers=h)).status_code == 204
    assert (await client.delete(f"{url}/{prof['id']}", headers=h)).status_code == 404


@pytest.mark.asyncio
async def test_kyc_scorecards_codes_peppol(client: AsyncClient, admin_auth) -> None:
    _, h = admin_auth
    v = await _vendor(client, h, "EUR", "DE")
    kyc = f"{BASE}/vendors/{v['id']}/kyc"
    assert (await client.get(kyc, headers=h)).json() == []
    r = await client.post(
        kyc, json={"doc_type": "vat_cert", "issuing_country": "DE", "expires_on": "2020-01-01"}, headers=h
    )
    assert r.status_code == 201, r.text
    assert len((await client.get(kyc, headers=h)).json()) == 1
    assert (
        await client.post(f"{BASE}/vendors/{uuid.uuid4()}/kyc", json={"doc_type": "x"}, headers=h)
    ).status_code == 404
    r = await client.post(f"{BASE}/kyc/check-expiry", params={"days_ahead": 30}, headers=h)
    assert r.status_code == 200 and isinstance(r.json(), dict)
    assert (await client.post(f"{BASE}/kyc/check-expiry", params={"days_ahead": 0}, headers=h)).status_code == 422

    sc = f"{BASE}/vendors/{v['id']}/scorecard/recompute"
    r = await client.post(sc, json={"period_start": "2026-01-01", "period_end": "2026-03-31"}, headers=h)
    assert r.status_code == 200, r.text
    assert (await client.post(sc, json={"period_start": "2026-01-01"}, headers=h)).status_code == 422
    assert (
        await client.post(
            f"{BASE}/vendors/{uuid.uuid4()}/scorecard/recompute",
            json={"period_start": "2026-01-01", "period_end": "2026-03-31"},
            headers=h,
        )
    ).status_code == 404
    cards = (await client.get(f"{BASE}/vendors/{v['id']}/scorecards", params={"limit": 5}, headers=h)).json()
    assert len(cards) >= 1
    assert (await client.get(f"{BASE}/vendors/{v['id']}/scorecards", params={"limit": 0}, headers=h)).status_code == 422

    seeded = await client.post(f"{BASE}/commodity-codes/seed", headers=h)
    assert seeded.status_code == 200
    codes = await client.get(f"{BASE}/commodity-codes", params={"scheme": "cpv", "limit": 3}, headers=h)
    assert codes.status_code == 200 and len(codes.json()) <= 3
    assert (await client.get(f"{BASE}/commodity-codes", params={"level": 99}, headers=h)).status_code == 422

    bad = {"file": ("inv.xml", io.BytesIO(b"<not-ubl/>"), "application/xml")}
    r = await client.post(f"{BASE}/invoices/peppol", files=bad, headers=h)
    assert 400 <= r.status_code < 500
    big = {"file": ("inv.xml", io.BytesIO(b"x" * (25 * 1024 * 1024 + 10)), "application/xml")}
    assert (await client.post(f"{BASE}/invoices/peppol", files=big, headers=h)).status_code == 413
    # the legacy import ceiling is the same
    big = {"file": ("p.csv", io.BytesIO(b"x" * (25 * 1024 * 1024 + 10)), "text/csv")}
    assert (await client.post(f"{BASE}/price-lists/{v['id']}/import", files=big, headers=h)).status_code == 413
