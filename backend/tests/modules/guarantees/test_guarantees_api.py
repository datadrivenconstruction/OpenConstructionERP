"""Guarantees register HTTP API: every endpoint, two currency/country setups, foreign ids as 404."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from httpx import AsyncClient

BASE = "/api/v1/guarantees"


def _today() -> date:
    return datetime.now(UTC).date()


def D(value) -> Decimal:
    return Decimal(str(value))


def _ep(project_id: str, tail: str = "") -> str:
    return f"{BASE}/projects/{project_id}/guarantees{tail}"


async def _make(client, header, project_id, **kw) -> dict:
    body = {"guarantee_type": "performance_bond", "amount": "1000.00", "currency": "AED", **kw}
    r = await client.post(_ep(project_id), json=body, headers=header)
    assert r.status_code == 201, r.text
    return r.json()


async def _contract(project_id: str, currency: str, value: str = "5000000") -> str:
    from app.database import async_session_factory
    from app.modules.contracts.models import Contract

    async with async_session_factory() as session:
        row = Contract(
            code=f"C-{uuid.uuid4().hex[:6]}",
            title="Main",
            project_id=uuid.UUID(project_id),
            total_value=Decimal(value),
            currency=currency,
        )
        session.add(row)
        await session.commit()
        return str(row.id)


# -- create / money rounding -------------------------------------------------


@pytest.mark.asyncio
async def test_create_rounds_to_the_currency_minor_unit(client: AsyncClient, admin_auth, project_id) -> None:
    _, h = admin_auth
    jpy = await _make(client, h, project_id, amount="1000000.6", currency="jpy")
    assert (D(jpy["amount"]), jpy["currency"], D(jpy["original_amount"])) == (D(1000001), "JPY", D(1000001))
    kwd = await _make(client, h, project_id, amount="1000.1239", currency="KWD", advance_amount="50.0005")
    assert D(kwd["amount"]) == D("1000.124")
    assert D(kwd["advance_amount"]) == D("50.001")
    aed = await _make(client, h, project_id, amount="1000.005", currency="AED")
    assert D(aed["amount"]) == D("1000.01")
    assert aed["reference"].startswith("PB-")


@pytest.mark.asyncio
async def test_create_validation(client: AsyncClient, admin_auth, project_id) -> None:
    _, h = admin_auth
    bad = [
        {"currency": "EURO"},
        {"currency": "12"},
        {"amount": "-1"},
        {"percent_of_contract": "101"},
        {"guarantee_type": "nope"},
        {"issue_date": "2026-05-01", "expiry_date": "2026-04-01"},
        {"subcontractor_id": str(uuid.uuid4())},
        {"contract_id": str(uuid.uuid4())},
        {"facility_id": str(uuid.uuid4())},
    ]
    for extra in bad:
        r = await client.post(_ep(project_id), json={"guarantee_type": "bid_bond", "amount": "1", **extra}, headers=h)
        want = 404 if ("contract_id" in extra or "facility_id" in extra) else 422
        assert r.status_code == want, (extra, r.text)
    dup = await _make(client, h, project_id, reference="DUP-1")
    r = await client.post(
        _ep(project_id), json={"guarantee_type": "bid_bond", "reference": dup["reference"]}, headers=h
    )
    assert r.status_code == 409


@pytest.mark.asyncio
async def test_create_issued_stamps_issue_date(client: AsyncClient, admin_auth, project_id) -> None:
    _, h = admin_auth
    row = await _make(client, h, project_id, status="issued")
    assert row["status"] == "issued" and row["issue_date"] == _today().isoformat()


@pytest.mark.asyncio
async def test_contract_currency_is_taken_and_foreign_contract_is_404(
    client: AsyncClient, admin_auth, project_id, editor_auth, editor_project_id
) -> None:
    _, h = admin_auth
    cid = await _contract(project_id, "EUR")
    row = await _make(client, h, project_id, currency="", contract_id=cid)
    assert row["currency"] == "EUR" and Decimal(row["contract_value"]) == Decimal("5000000")
    foreign = await _contract(editor_project_id, "EUR")
    r = await client.post(_ep(project_id), json={"guarantee_type": "bid_bond", "contract_id": foreign}, headers=h)
    assert r.status_code == 404


# -- list / get / pagination / ownership -------------------------------------


@pytest.mark.asyncio
async def test_list_filters_and_pagination(client: AsyncClient, admin_auth) -> None:
    _, h = admin_auth
    p = (await client.post("/api/v1/projects/", json={"name": "Guarantees list"}, headers=h)).json()["id"]
    for i in range(3):
        await _make(client, h, p, guarantee_type="bid_bond", reference=f"B{i}")
    await _make(client, h, p, guarantee_type="retention_bond", direction="received")
    r = await client.get(_ep(p), params={"limit": 2, "offset": 1}, headers=h)
    body = r.json()
    assert (body["total"], len(body["items"]), body["offset"], body["limit"]) == (4, 2, 1, 2)
    assert (await client.get(_ep(p), params={"guarantee_type": "bid_bond"}, headers=h)).json()["total"] == 3
    assert (await client.get(_ep(p), params={"direction": "received"}, headers=h)).json()["total"] == 1
    assert (await client.get(_ep(p), params={"status": "issued"}, headers=h)).json()["total"] == 0
    for params in ({"status": "bogus"}, {"direction": "x"}, {"guarantee_type": "x"}, {"limit": 0}, {"offset": -1}):
        assert (await client.get(_ep(p), params=params, headers=h)).status_code == 422, params


@pytest.mark.asyncio
async def test_foreign_project_and_guarantee_are_404(
    client: AsyncClient, admin_auth, project_id, editor_auth, editor_project_id
) -> None:
    _, admin = admin_auth
    _, ed = editor_auth
    mine = await _make(client, ed, editor_project_id, currency="EUR")
    theirs = await _make(client, admin, project_id)
    gid = theirs["id"]
    calls = [
        ("get", _ep(project_id)),
        ("post", _ep(project_id)),
        ("get", _ep(project_id, f"/{gid}")),
        ("patch", _ep(project_id, f"/{gid}")),
        ("delete", _ep(project_id, f"/{gid}")),
        ("post", _ep(project_id, f"/{gid}/transition")),
        ("post", _ep(project_id, f"/{gid}/advance-recovery")),
        ("post", _ep(project_id, f"/{gid}/commission?period_end=2026-12-31")),
        ("post", _ep(project_id, f"/{gid}/documents")),
        ("delete", _ep(project_id, f"/{gid}/documents/{uuid.uuid4()}")),
        ("get", f"{BASE}/projects/{project_id}/exposure"),
        ("get", f"{BASE}/projects/{project_id}/summary"),
        ("get", f"{BASE}/projects/{project_id}/validation"),
    ]
    payloads = {
        "post": {
            "status": "issued",
            "guarantee_type": "bid_bond",
            "recovered_amount": "1",
            "document_id": str(uuid.uuid4()),
        },
        "patch": {"notes": "x"},
    }
    for method, url in calls:
        r = await client.request(method, url, json=payloads.get(method), headers=ed)
        assert r.status_code == 404, (method, url, r.status_code, r.text)
    # the same guarantee id under the caller's own project is also 404
    r = await client.get(_ep(editor_project_id, f"/{gid}"), headers=ed)
    assert r.status_code == 404
    assert (await client.get(_ep(editor_project_id, f"/{mine['id']}"), headers=ed)).status_code == 200
    # the contract of another project is 404 on the payment gate
    cid = await _contract(project_id, "AED")
    assert (await client.get(f"{BASE}/contracts/{cid}/payment-gate", headers=ed)).status_code == 404
    assert (await client.get(f"{BASE}/contracts/{uuid.uuid4()}/payment-gate", headers=ed)).status_code == 404


@pytest.mark.asyncio
async def test_viewer_reads_but_cannot_write(client: AsyncClient, admin_auth, project_id, viewer_auth) -> None:
    _, admin = admin_auth
    _, v = viewer_auth
    row = await _make(client, admin, project_id)
    # the permission gate answers before the project is looked at
    r = await client.patch(_ep(project_id, f"/{row['id']}"), json={"notes": "x"}, headers=v)
    assert r.status_code == 403
    r = await client.post(
        f"{BASE}/facilities", json={"name": "n", "bank_name": "b", "currency": "AED", "limit_amount": "1"}, headers=v
    )
    assert r.status_code == 403
    assert (await client.get(f"{BASE}/facilities", headers=v)).status_code == 200
    assert (await client.get(f"{BASE}/facilities")).status_code in (401, 403)


# -- update ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_patch_rules(client: AsyncClient, admin_auth, project_id) -> None:
    _, h = admin_auth
    row = await _make(client, h, project_id, currency="JPY", amount="1000")
    url = _ep(project_id, f"/{row['id']}")
    for field in ("amount", "issuer_bank", "beneficiary", "applicant", "auto_extend"):
        r = await client.patch(url, json={field: None}, headers=h)
        assert r.status_code == 422, field
    r = await client.patch(url, json={"amount": "2500.4", "issuer_bank": "Mizuho"}, headers=h)
    assert r.status_code == 200 and D(r.json()["amount"]) == D(2500)
    assert D(r.json()["original_amount"]) == D(2500)  # still a draft
    assert (await client.patch(url, json={"currency": "bad!"}, headers=h)).status_code == 422
    assert (await client.patch(url, json={"subcontractor_id": str(uuid.uuid4())}, headers=h)).status_code == 422
    assert (await client.patch(url, json={"reference": "X-1"}, headers=h)).json()["reference"] == "X-1"
    other = await _make(client, h, project_id, reference="X-2")
    assert (
        await client.patch(_ep(project_id, f"/{other['id']}"), json={"reference": "X-1"}, headers=h)
    ).status_code == 409
    # the audit trail records the change
    detail = (await client.get(url, headers=h)).json()
    assert {e["action"] for e in detail["events"]} >= {"created", "updated"}


@pytest.mark.asyncio
async def test_delete_only_draft_and_requested(client: AsyncClient, admin_auth, project_id) -> None:
    _, h = admin_auth
    draft = await _make(client, h, project_id)
    assert (await client.delete(_ep(project_id, f"/{draft['id']}"), headers=h)).status_code == 204
    assert (await client.get(_ep(project_id, f"/{draft['id']}"), headers=h)).status_code == 404
    live = await _make(client, h, project_id, status="issued")
    assert (await client.delete(_ep(project_id, f"/{live['id']}"), headers=h)).status_code == 409


# -- lifecycle ---------------------------------------------------------------


@pytest.mark.asyncio
async def test_transitions_for_two_currencies(client: AsyncClient, admin_auth, project_id) -> None:
    _, h = admin_auth
    for currency, amount, reduced, expect in (
        ("AED", "1000", "400.555", "400.56"),
        ("JPY", "100000", "40000.5", "40001"),
    ):
        row = await _make(client, h, project_id, amount=amount, currency=currency, expiry_date="2030-01-01")
        url = _ep(project_id, f"/{row['id']}/transition")
        r = await client.post(url, json={"status": "issued"}, headers=h)
        assert r.status_code == 200 and r.json()["status"] == "issued"
        assert (await client.post(url, json={"status": "draft"}, headers=h)).status_code == 409
        assert (await client.post(url, json={"status": "reduced", "new_amount": amount}, headers=h)).status_code == 422
        assert (await client.post(url, json={"status": "reduced"}, headers=h)).status_code == 422
        r = await client.post(url, json={"status": "reduced", "new_amount": reduced}, headers=h)
        assert r.status_code == 200 and D(r.json()["amount"]) == D(expect)
        assert (await client.post(url, json={"status": "extended"}, headers=h)).status_code == 422
        assert (
            await client.post(url, json={"status": "extended", "new_expiry_date": "2029-01-01"}, headers=h)
        ).status_code == 422
        r = await client.post(url, json={"status": "extended", "new_expiry_date": "2031-01-01"}, headers=h)
        assert r.json()["expiry_date"] == "2031-01-01"
        assert (await client.post(url, json={"status": "released"}, headers=h)).json()["status"] == "released"
        assert (
            await client.post(url, json={"status": "extended", "new_expiry_date": "2032-01-01"}, headers=h)
        ).status_code == 409
        assert (await client.patch(_ep(project_id, f"/{row['id']}"), json={"notes": "x"}, headers=h)).status_code == 409
    assert (await client.post(url, json={"status": "bogus"}, headers=h)).status_code == 422


@pytest.mark.asyncio
async def test_advance_recovery_reduces_and_releases(client: AsyncClient, admin_auth, project_id) -> None:
    _, h = admin_auth
    row = await _make(
        client, h, project_id, guarantee_type="advance_payment", amount="1000", advance_amount="1000", status="issued"
    )
    url = _ep(project_id, f"/{row['id']}/advance-recovery")
    assert (await client.post(url, json={"recovered_amount": "0"}, headers=h)).status_code == 422
    r = await client.post(url, json={"recovered_amount": "250.50"}, headers=h)
    assert r.status_code == 200
    assert (D(r.json()["amount"]), r.json()["status"], D(r.json()["outstanding_advance"])) == (
        D("749.50"),
        "reduced",
        D("749.50"),
    )
    r = await client.post(url, json={"recovered_amount": "5000"}, headers=h)  # more than outstanding: capped
    assert r.json()["status"] == "released" and D(r.json()["amount"]) == 0
    plain = await _make(client, h, project_id, guarantee_type="bid_bond", status="issued")
    r = await client.post(
        _ep(project_id, f"/{plain['id']}/advance-recovery"), json={"recovered_amount": "1"}, headers=h
    )
    assert r.status_code == 422
    jpy = await _make(
        client,
        h,
        project_id,
        guarantee_type="advance_payment",
        amount="1000",
        advance_amount="1000",
        currency="JPY",
        status="issued",
    )
    r = await client.post(
        _ep(project_id, f"/{jpy['id']}/advance-recovery"), json={"recovered_amount": "100.4"}, headers=h
    )
    assert D(r.json()["amount"]) == D(900)


@pytest.mark.asyncio
async def test_commission_rules_and_running_total(client: AsyncClient, admin_auth, project_id) -> None:
    _, h = admin_auth
    start = _today() - timedelta(days=100)
    row = await _make(
        client,
        h,
        project_id,
        amount="100000",
        currency="AED",
        commission_rate_pct="1.5",
        issue_date=start.isoformat(),
        expiry_date=(_today() + timedelta(days=300)).isoformat(),
    )
    url = _ep(project_id, f"/{row['id']}/commission")
    assert (await client.post(url, params={"period_end": _today().isoformat()}, headers=h)).status_code == 409  # draft
    await client.post(_ep(project_id, f"/{row['id']}/transition"), json={"status": "issued"}, headers=h)
    assert (await client.post(url, headers=h)).status_code == 422  # period_end required
    mid = (start + timedelta(days=73)).isoformat()
    r = await client.post(url, params={"period_end": mid}, headers=h)
    assert r.status_code == 200, r.text
    assert (r.json()["posted"], D(r.json()["amount"]), r.json()["days"]) == (True, D("300.00"), 73)
    again = await client.post(url, params={"period_end": mid}, headers=h)
    assert again.json()["posted"] is False  # idempotent per period
    r = await client.post(url, params={"period_end": _today().isoformat()}, headers=h)
    assert r.json()["posted"] is True and r.json()["days"] == 27
    meta = (await client.get(_ep(project_id, f"/{row['id']}"), headers=h)).json()["metadata"]
    assert Decimal(meta["commission_posted_total"]) == Decimal("300.00") + Decimal(r.json()["amount"])
    held = await _make(
        client, h, project_id, direction="received", commission_rate_pct="1", issue_date=start.isoformat()
    )
    assert (
        await client.post(_ep(project_id, f"/{held['id']}/commission"), params={"period_end": mid}, headers=h)
    ).status_code == 422


@pytest.mark.asyncio
async def test_documents_link_and_unlink(client: AsyncClient, admin_auth, project_id) -> None:
    _, h = admin_auth
    from app.database import async_session_factory
    from app.modules.documents.models import Document

    async with async_session_factory() as session:
        doc = Document(project_id=uuid.UUID(project_id), name="Bond.pdf", uploaded_by=admin_auth[0])
        session.add(doc)
        await session.commit()
        doc_id = str(doc.id)
    row = await _make(client, h, project_id)
    url = _ep(project_id, f"/{row['id']}/documents")
    r = await client.post(url, json={"document_id": doc_id, "kind": "amendment"}, headers=h)
    assert r.status_code == 201 and r.json()["title"] == "Bond.pdf"
    assert (await client.post(url, json={"document_id": doc_id}, headers=h)).status_code == 409
    assert (await client.post(url, json={"document_id": str(uuid.uuid4())}, headers=h)).status_code == 404
    assert (await client.post(url, json={"document_id": doc_id, "kind": "weird"}, headers=h)).status_code == 422
    detail = (await client.get(_ep(project_id, f"/{row['id']}"), headers=h)).json()
    assert [d["document_id"] for d in detail["documents"]] == [doc_id]
    assert (await client.delete(f"{url}/{doc_id}", headers=h)).status_code == 204
    assert (await client.delete(f"{url}/{doc_id}", headers=h)).status_code == 404


# -- credit lines, exposure, summary, portfolio ------------------------------


@pytest.mark.asyncio
async def test_facilities_crud_and_currency_guard(client: AsyncClient, admin_auth, project_id) -> None:
    _, h = admin_auth
    tag = uuid.uuid4().hex[:6]
    body = {"name": f"Line {tag}", "bank_name": "Emirates NBD", "currency": "aed", "limit_amount": "1000000.456"}
    r = await client.post(f"{BASE}/facilities", json=body, headers=h)
    assert r.status_code == 201 and (r.json()["currency"], D(r.json()["limit_amount"])) == ("AED", D("1000000.46"))
    fid = r.json()["id"]
    dup = await client.post(f"{BASE}/facilities", json=body, headers=h)
    assert dup.status_code == 409 and dup.json()["detail"] == "This credit line already exists"
    dup_de = await client.post(f"{BASE}/facilities", json=body, headers={**h, "Accept-Language": "de"})
    assert dup_de.json()["detail"] == "Diese Kreditlinie existiert bereits"
    assert (await client.post(f"{BASE}/facilities", json={**body, "currency": "AE"}, headers=h)).status_code == 422
    jp = await client.post(
        f"{BASE}/facilities",
        json={**body, "name": f"Line J {tag}", "bank_name": "MUFG", "currency": "JPY", "limit_amount": "5000.5"},
        headers=h,
    )
    assert D(jp.json()["limit_amount"]) == D(5001)
    for field in ("name", "bank_name", "limit_amount"):
        assert (await client.patch(f"{BASE}/facilities/{fid}", json={field: None}, headers=h)).status_code == 422
    assert (await client.patch(f"{BASE}/facilities/{fid}", json={"limit_amount": "-1"}, headers=h)).status_code == 422
    r = await client.patch(f"{BASE}/facilities/{fid}", json={"limit_amount": "2000000"}, headers=h)
    assert D(r.json()["limit_amount"]) == D(2000000)
    page = (await client.get(f"{BASE}/facilities", params={"limit": 1}, headers=h)).json()
    assert len(page["items"]) == 1 and page["total"] >= 2

    # a guarantee only joins a line in its own currency
    r = await client.post(
        _ep(project_id), json={"guarantee_type": "bid_bond", "currency": "EUR", "facility_id": fid}, headers=h
    )
    assert r.status_code == 422
    ok = await _make(client, h, project_id, status="issued", amount="250000", currency="AED", facility_id=fid)
    exp = (await client.get(f"{BASE}/projects/{project_id}/exposure", headers=h)).json()
    line = next(c for c in exp["credit_lines"] if c["facility_id"] == fid)
    assert Decimal(line["used_amount"]) >= Decimal("250000")
    # deleting a line keeps the guarantees and only releases them from it
    assert (await client.delete(f"{BASE}/facilities/{fid}", headers=h)).status_code == 204
    assert (await client.get(_ep(project_id, f"/{ok['id']}"), headers=h)).json()["facility_id"] is None
    assert (await client.delete(f"{BASE}/facilities/{jp.json()['id']}", headers=h)).status_code == 204
    assert (await client.delete(f"{BASE}/facilities/{jp.json()['id']}", headers=h)).status_code == 404
    assert (await client.delete(f"{BASE}/facilities/{fid}", headers=h)).status_code == 404
    assert (await client.patch(f"{BASE}/facilities/{uuid.uuid4()}", json={"notes": "x"}, headers=h)).status_code == 404
    assert ok["facility_id"] == fid


@pytest.mark.asyncio
async def test_exposure_summary_validation_portfolio(
    client: AsyncClient, admin_auth, editor_auth, editor_project_id
) -> None:
    _, h = admin_auth
    _, ed = editor_auth
    p = (await client.post("/api/v1/projects/", json={"name": "Guarantees exposure"}, headers=h)).json()["id"]
    soon = (_today() + timedelta(days=10)).isoformat()
    await _make(client, h, p, status="issued", amount="1000", currency="AED", issuer_bank="Bank A", expiry_date=soon)
    await _make(client, h, p, status="issued", amount="9000", currency="JPY", issuer_bank="Bank B")
    await _make(
        client,
        h,
        p,
        guarantee_type="retention_bond",
        direction="received",
        status="issued",
        amount="70",
        currency="AED",
    )
    await _make(client, h, p, status="draft", amount="123456", currency="AED")
    exp = (await client.get(f"{BASE}/projects/{p}/exposure", headers=h)).json()
    assert exp["live_count"] == 3
    assert {(t["currency"], D(t["amount"])) for t in exp["totals"]} == {("AED", D(1000)), ("JPY", D(9000))}
    assert [(x["currency"], D(x["amount"])) for x in exp["held"]] == [("AED", D(70))]
    assert len(exp["expiring"]) == 1 and exp["expiring"][0]["alert_band"] == 14
    assert (await client.get(f"{BASE}/projects/{p}/exposure", params={"as_of": "2020-01-01"}, headers=h)).json()[
        "expiring"
    ] == []
    s = (await client.get(f"{BASE}/projects/{p}/summary", headers=h)).json()
    assert (s["live_count"], s["expiring_count"], s["next_expiry"]) == (3, 1, soon)
    v = (await client.get(f"{BASE}/projects/{p}/validation", headers=h)).json()
    assert v["project_id"] == p and isinstance(v["findings"], list)
    # company figures are shared (credit lines are), the list of expiring guarantees is not
    await _make(client, ed, editor_project_id, status="issued", amount="777", currency="EUR", expiry_date=soon)
    mine = (await client.get(f"{BASE}/exposure", headers=ed)).json()
    full = (await client.get(f"{BASE}/exposure", headers=h)).json()
    assert mine["live_count"] == full["live_count"] >= 4
    assert {x["project_id"] for x in mine["expiring"]} == {editor_project_id}
    assert {x["project_id"] for x in full["expiring"]} >= {p, editor_project_id}
    port = (await client.get(f"{BASE}/portfolio", headers=ed)).json()
    assert {i["project_id"] for i in port["items"]} == {editor_project_id} and port["total"] == 1
    assert (await client.get(f"{BASE}/portfolio", params={"limit": 1, "offset": 1}, headers=h)).json()[
        "items"
    ].__len__() <= 1
    assert (await client.get(f"{BASE}/portfolio", params={"limit": 0}, headers=h)).status_code == 422


@pytest.mark.asyncio
async def test_subcontractor_guarantees_only_visible_projects(
    client: AsyncClient, admin_auth, project_id, editor_auth, editor_project_id
) -> None:
    _, h = admin_auth
    _, ed = editor_auth
    sub = str(uuid.uuid4())
    await _make(client, h, project_id, direction="received", subcontractor_id=sub)
    await _make(client, ed, editor_project_id, direction="received", subcontractor_id=sub, currency="EUR")
    url = f"{BASE}/subcontractors/{sub}/guarantees"
    assert (await client.get(url, headers=ed)).json()["total"] == 1
    assert (await client.get(url, headers=h)).json()["total"] == 2
    assert (await client.get(url, params={"limit": 1}, headers=h)).json()["items"].__len__() == 1
    assert (await client.get(f"{BASE}/subcontractors/{uuid.uuid4()}/guarantees", headers=h)).json()["total"] == 0


@pytest.mark.asyncio
async def test_payment_gate(client: AsyncClient, admin_auth, project_id) -> None:
    _, h = admin_auth
    cid = await _contract(project_id, "AED")
    assert (await client.get(f"{BASE}/contracts/{cid}/payment-gate", headers=h)).json()["allowed"] is True
    pb = await _make(client, h, project_id, contract_id=cid)
    gate = (await client.get(f"{BASE}/contracts/{cid}/payment-gate", headers=h)).json()
    assert gate["allowed"] is False and gate["reason"] == "performance_bond_missing"
    await client.post(_ep(project_id, f"/{pb['id']}/transition"), json={"status": "issued"}, headers=h)
    gate = (await client.get(f"{BASE}/contracts/{cid}/payment-gate", headers=h)).json()
    assert gate["allowed"] is True and gate["performance_bond_id"] == pb["id"]


@pytest.mark.asyncio
async def test_moving_a_bond_to_no_contract_drops_the_projection(client: AsyncClient, admin_auth, project_id) -> None:
    _, h = admin_auth
    cid = await _contract(project_id, "EUR")
    row = await _make(client, h, project_id, contract_id=cid, currency="EUR")
    assert row["contract_security_id"]
    r = await client.patch(_ep(project_id, f"/{row['id']}"), json={"contract_id": None}, headers=h)
    assert r.status_code == 200 and r.json()["contract_security_id"] is None
    from app.database import async_session_factory
    from app.modules.contracts.models import ContractSecurity

    async with async_session_factory() as session:
        assert await session.get(ContractSecurity, uuid.UUID(row["contract_security_id"])) is None


@pytest.mark.asyncio
async def test_defaults_and_daily_job(client: AsyncClient, admin_auth, project_id) -> None:
    _, h = admin_auth
    ae = (await client.get(f"{BASE}/defaults", params={"country": "ae"}, headers=h)).json()
    de = (await client.get(f"{BASE}/defaults", params={"country": "DE"}, headers=h)).json()
    none = (await client.get(f"{BASE}/defaults", headers=h)).json()
    assert ae["country"] == "AE" and ae["types"]["bid_bond"].get("form_code") == "AE-BID-ONDEMAND"
    assert de["country"] == "DE" and de["origin"] == "FIDIC 2017" and "form_code" not in de["types"]["bid_bond"]
    assert none["country"] is None and set(none["types"]) == set(ae["types"])
    row = await _make(client, h, project_id, status="issued", expiry_date=(_today() - timedelta(days=3)).isoformat())
    r = await client.post(f"{BASE}/alerts/run", headers=h)
    assert r.status_code == 200 and {"alerts", "extended", "expired"} <= set(r.json())
    got = (await client.get(_ep(project_id, f"/{row['id']}"), headers=h)).json()
    assert got["status"] == "expired"
