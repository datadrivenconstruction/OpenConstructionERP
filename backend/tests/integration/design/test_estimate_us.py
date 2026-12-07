"""US starter rules: UniFormat/MasterFormat codes, and an honest state when no US price base is loaded."""

from __future__ import annotations

import copy

import pytest

from .ddcrev import example_rows
from .test_design_revisions import BASE, _linked_project
from .test_estimate_edges import _publish

pytestmark = pytest.mark.asyncio


async def test_us_set_matches_de_coverage_and_invents_no_rate():
    from app.modules.design import rules

    us, de = rules.starter_set("US"), rules.starter_set("DE")
    assert us["classification"] == "uniformat" and rules.scheme_of(de) == "din276"
    assert {r["id"] for r in us["rules"]} == {r["id"] for r in de["rules"]}
    assert set(us["aggregates"]) == set(de["aggregates"])
    for r in us["rules"]:
        assert r.get("rate") is None
        assert rules.SCHEMES["masterformat"].match(r["classifications"]["masterformat"])


@pytest.mark.parametrize(
    ("scheme", "good", "bad"),
    [("din276", "330", "03 30 00"), ("masterformat", "03 30 00", "330"), ("uniformat", "B2010", "03 30 00")],
)
async def test_codes_are_checked_against_the_declared_scheme(scheme, good, bad):
    from app.modules.design import rules

    doc = copy.deepcopy(rules.starter_set("DE"))
    doc["classification"] = scheme
    for r in doc["rules"]:
        r["cost_group"] = good
    rules.validate_document(doc)
    doc["rules"][0]["cost_group"] = bad
    with pytest.raises(rules.RulesError, match="cost_group"):
        rules.validate_document(doc)
    doc["classification"] = "nope"
    with pytest.raises(rules.RulesError, match="classification"):
        rules.validate_document(doc)


async def test_us_regions_are_found_under_their_usa_prefix():
    from app.modules.design import estimate

    assert "USA_USD" in estimate.installable_regions("US")
    assert "USA" in estimate._region_prefixes("US")


async def test_us_run_installs_and_says_no_price_base_instead_of_zero(client):
    uid, h, pid, tok = await _linked_project(client)
    await _publish(client, h, tok, pid, example_rows())
    est = f"{BASE}/projects/{pid}/estimate"
    r = await client.post(f"{est}/rules/starter", json={"country": "us"}, headers=h)
    assert r.status_code == 201 and r.json()["country"] == "US"
    run = await client.post(f"{est}/run", headers=h)
    assert run.status_code == 200
    pb = run.json()["price_base"]
    if not pb["loaded"]:  # a fresh database: the state names what to install
        assert pb["regions"] == [] and any(i["db_id"] == "USA_USD" for i in pb["install"])
        assert "USA_USD" in pb["message"]
    s = (await client.get(est, headers=h)).json()
    assert s["price_base"] == pb
    wall = next(p for p in s["positions"] if p["rule"] == "wall_ext")
    assert wall["provenance"] is not None
    from app.database import async_session_factory
    from app.modules.boq.repository import PositionRepository

    async with async_session_factory() as session:
        import uuid

        pos = await PositionRepository(session).get_by_id(uuid.UUID(wall["position_id"]))
        assert pos.classification == {"uniformat": "B2010", "masterformat": "04 20 00"}
