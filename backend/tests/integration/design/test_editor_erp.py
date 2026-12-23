"""Editor chat ERP topics over HTTP: what the ERP offers, the draft priced read-only, rule findings, the chain tip."""

from __future__ import annotations

from decimal import Decimal

import pytest

from .conftest import make_user
from .ddcrev import example_rows, package
from .test_design_revisions import BASE, WALL, _rev2_rows
from .test_drafts import _member, _project_with_estimate, _put

pytestmark = pytest.mark.asyncio


async def test_the_editor_reads_estimate_rules_and_revision(client, monkeypatch):
    # The estimate prices from whatever cost database is loaded; rows other tests leave there are not the subject.
    async def _no_cost_item(*args, **kwargs):
        return None

    monkeypatch.setattr("app.modules.design.estimate.resolve_cost_rate", _no_cost_item)
    owner, h, pid, rev1 = await _project_with_estimate(client)
    erp = f"{BASE}/projects/{pid}/editor/erp"
    assert (await client.get(erp, headers=h)).json() == {"read": ["estimate", "rules", "revision"]}

    # the estimate as it stands: the ERP's own positions, element keys per position
    r = await client.post(f"{erp}/query", json={"topics": ["estimate", "revision"]}, headers=h)
    assert r.status_code == 200, r.text
    got = r.json()
    summary = (await client.get(f"{BASE}/projects/{pid}/estimate", headers=h)).json()
    est = got["estimate"]
    assert est["currency"] == "EUR" and Decimal(str(est["total"])) == Decimal(summary["total"])
    assert [p["code"] for p in est["positions"]] == [p["ordinal"] for p in summary["positions"]]
    assert all(len(p["elements"]) <= 20 for p in est["positions"])
    assert all(p["rate"] is None for p in est["positions"])  # the starter rules carry no rates: none invented
    assert got["revision"] == {"number": 1, "status": "published", "approval": "accepted"}
    assert "rules" not in got

    # a member's draft, priced without writing anything
    member, hm = await make_user(client)
    await _member(pid, member)
    data, manifest = package(pid, _rev2_rows(), parent_id=rev1["revision_id"], parent_rows=example_rows())
    stored = (await _put(client, pid, hm, data)).json()
    q = {"topics": ["estimate"], "draft_revision_id": manifest["revision_id"]}
    draft = (await client.post(f"{erp}/query", json=q, headers=hm)).json()["estimate"]
    assert draft["draft_revision_id"] == manifest["revision_id"]
    wall_line = next(ln for ln in stored["estimate"]["lines"] if ln["rule"] == "wall_ext")
    wall = next(p for p in draft["positions"] if p["name"] == wall_line["description"])
    assert Decimal(str(wall["qty"])) == Decimal(wall_line["quantity"]) and WALL in wall["elements"]
    assert wall["rate"] is None and wall["amount"] == 0 and draft["total"] == 0
    assert (await client.get(f"{BASE}/projects/{pid}/draft", headers=hm)).json()["package_sha256"] == stored[
        "package_sha256"
    ]
    # a draft the ERP does not hold (another id, or the owner who has none) is not priced
    other = {"topics": ["estimate"], "draft_revision_id": rev1["revision_id"]}
    assert (await client.post(f"{erp}/query", json=other, headers=hm)).json() == {}
    assert (await client.post(f"{erp}/query", json=q, headers=h)).json() == {}

    # open findings of the design rule set: unpriced positions, named with their elements
    rules = (await client.post(f"{erp}/query", json={"topics": ["rules"]}, headers=h)).json()["rules"]
    unpriced = [f for f in rules if f["id"].startswith("design.estimate_unpriced:")]
    assert unpriced and all(f["status"] == "open" and f["severity"] == "warning" for f in unpriced)
    assert any(WALL in f["elements"] for f in unpriced)


async def test_refusals(client):
    owner, h, pid, _ = await _project_with_estimate(client)
    stranger, hs = await make_user(client)
    erp = f"{BASE}/projects/{pid}/editor/erp"
    assert (await client.get(erp, headers=hs)).status_code in (403, 404)
    assert (await client.post(f"{erp}/query", json={"topics": ["estimate"]}, headers=hs)).status_code in (403, 404)
    for bad in ({"topics": []}, {"topics": ["money"]}, {"topics": ["rules", "rules"]}):
        assert (await client.post(f"{erp}/query", json=bad, headers=h)).status_code == 422
