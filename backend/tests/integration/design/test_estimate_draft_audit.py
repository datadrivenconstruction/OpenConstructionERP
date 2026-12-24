"""Unit multipliers, element phase, draft conflicts and impact, stale draft estimates, honest matching, project
number."""

from __future__ import annotations

import json
import uuid
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from .ddcrev import diff_doc, example_rows, package, sha
from .test_design_revisions import BASE, WALL, _linked_project, _rev2_rows, _upload
from .test_drafts import _project_with_estimate, _put
from .test_estimate_costdb import _install, _seed, _set_project_region, _set_rate
from .test_estimate_edges import _publish, _summary

pytestmark = pytest.mark.asyncio


# ── 1. unit multipliers ─────────────────────────────────────────────────────


def test_unit_factor_reads_the_catalogue_multiplier():
    from app.modules.design.estimate import converted_rate, unit_factor

    assert unit_factor("100 m2", "m2") == 100
    assert unit_factor("m²", "m2") == 1
    assert unit_factor("10 pcs", "Stk") == 10
    assert unit_factor("100 m3", "m2") is None
    rate, conv = converted_rate("1234.5", "100 m2", "m2", "EUR")
    assert rate == D("12.345") and conv["factor"] == "100" and "/ 100 m2 =" in conv["text"]
    assert converted_rate("5", "m2", "m2", "EUR") == (D("5"), None)


async def test_item_priced_per_100_m2_prices_the_m2_position_and_shows_the_conversion(client):
    uid, h, pid, tok = await _linked_project(client)
    region, token = f"DE_T{uuid.uuid4().hex[:6]}", f"zq{uuid.uuid4().hex[:8]}"
    await _set_project_region(pid, region)
    await _seed(region, token, unit="100 m2", rate="12345")
    await _publish(client, h, tok, pid, example_rows())
    est = await _install(client, h, pid, token)
    assert (await client.post(f"{est}/run", headers=h)).status_code == 200
    w = (await _summary(client, h, pid))["wall_ext"]
    assert D(w["unit_rate"]) == D("123.45")
    conv = w["provenance"]["cost_item"]["unit_conversion"]
    assert conv["from_unit"] == "100 m2" and conv["to_unit"] == "m2" and conv["factor"] == "100"


# ── 2. element phase ────────────────────────────────────────────────────────


def _el(key: str, phase: str | None):
    from app.modules.design import rules

    props = {"ifc_class": "IfcWall", "type_key": "wall/int"} | ({"phase": phase} if phase else {})
    return rules.Element(key, "Wall", "s00", props, {"area_m2": 10})


def test_existing_elements_need_no_work_and_demolished_only_demolition():
    from app.modules.design import rules

    els = [_el("n", None), _el("n2", "new"), _el("x", "existing"), _el("d", "demolished"), _el("d2", "demolish")]
    assert [e.key for e in rules.select(els, {"ifc_class": ["IfcWall"]})] == ["n", "n2"]
    demo = {"ifc_class": ["IfcWall"], "phase": ["demolished"]}
    rules.validate_rule(
        {
            "id": "demolition",
            "kind": "model",
            "cost_group": "212",
            "label": "Abbruch",
            "unit": "m2",
            "select": demo,
            "quantity": {"field": "area_m2", "aggregation": "sum"},
        }
    )
    assert [e.key for e in rules.select(els, demo)] == ["d", "d2"]
    assert [e.key for e in rules.select(els, {"any_of": [{"phase": ["existing"]}]})] == ["x"]
    with pytest.raises(rules.RulesError):
        rules.validate_rule(
            {
                "id": "bad",
                "kind": "model",
                "cost_group": "212",
                "label": "x",
                "unit": "m2",
                "select": {"phase": ["someday"]},
                "quantity": {"field": "area_m2", "aggregation": "sum"},
            }
        )


# ── 3-5. drafts ─────────────────────────────────────────────────────────────


async def _put_base(client, pid, headers, data: bytes, base: str | None):
    return await client.put(
        f"{BASE}/projects/{pid}/draft",
        headers=headers,
        files={"package": ("draft.ddcrev", data, "application/zip")},
        data={"base_sha256": base} if base else {},
    )


async def test_draft_save_from_a_stale_base_is_a_conflict(client):
    owner, h, pid, rev1 = await _project_with_estimate(client)
    a, _ = package(pid, _rev2_rows(), parent_id=rev1["revision_id"], parent_rows=example_rows())
    b, _ = package(pid, _rev2_rows(), parent_id=rev1["revision_id"], parent_rows=example_rows())
    c, _ = package(pid, example_rows(), parent_id=rev1["revision_id"], parent_rows=example_rows())
    assert (await _put_base(client, pid, h, a, None)).status_code == 200
    assert (await _put_base(client, pid, h, b, sha(a))).json()["package_sha256"] == sha(b)
    r = await _put_base(client, pid, h, c, sha(a))  # a second tab still on draft a
    assert r.status_code == 409 and r.json()["detail"]["code"] == "draft_changed"
    assert r.json()["detail"]["package_sha256"] == sha(b)
    same = await _put_base(client, pid, h, b, sha(a))  # identical bytes: nothing to overwrite
    assert same.status_code == 200 and same.json()["package_sha256"] == sha(b)


async def test_draft_impact_reads_the_draft_and_writes_nothing(client):
    owner, h, pid, rev1 = await _project_with_estimate(client)
    assert (await client.get(f"{BASE}/projects/{pid}/draft/impact", headers=h)).status_code == 404
    # The per-type deltas are the editor's own; the ERP passes them on from the package's diff.
    rid = str(uuid.uuid4())
    diff = diff_doc(rid, rev1["revision_id"], example_rows(), _rev2_rows())
    diff["by_type"] = [{"type_key": "wall/ext", "ifc_class": "IfcWall", "count_delta": 1}]
    data, m = package(
        pid,
        _rev2_rows(),
        parent_id=rev1["revision_id"],
        parent_rows=example_rows(),
        revision_id=rid,
        files={"diff.json": json.dumps(diff).encode("utf-8")},
    )
    assert (await _put(client, pid, h, data)).status_code == 200
    before = (await client.get(f"{BASE}/projects/{pid}/estimate", headers=h)).json()
    r = await client.get(f"{BASE}/projects/{pid}/draft/impact", headers=h)
    assert r.status_code == 200, r.text
    imp = r.json()
    assert imp["schema"] == "ddc-impact/1" and imp["revision_id"] == m["revision_id"] and imp["estimate"] is True
    assert {"current", "after", "delta", "unpriced_positions"} <= set(imp["totals"])
    wall = next(x for x in imp["rows"] if x["rule"] == "wall_ext")
    assert WALL in wall["elements"]["added"] or wall["elements"]["after"] >= 1
    assert D(wall["model_quantity_new"]) != D(wall["current_quantity"])
    assert [(d["type_key"], d["count_delta"]) for d in imp["model_delta_by_type"]] == [("wall/ext", 1)]
    assert (await client.get(f"{BASE}/projects/{pid}/estimate", headers=h)).json() == before


async def test_draft_estimate_follows_a_rate_set_after_the_save(client):
    owner, h, pid, rev1 = await _project_with_estimate(client)
    data, _ = package(pid, _rev2_rows(), parent_id=rev1["revision_id"], parent_rows=example_rows())
    saved = (await _put(client, pid, h, data)).json()
    assert next(ln for ln in saved["estimate"]["lines"] if ln["rule"] == "wall_ext")["total"] is None
    pos = (await _summary(client, h, pid))["wall_ext"]["position_id"]
    await _set_rate(pos, "10")
    got = (await client.get(f"{BASE}/projects/{pid}/draft", headers=h)).json()
    wall = next(ln for ln in got["estimate"]["lines"] if ln["rule"] == "wall_ext")
    assert D(wall["unit_rate"]) == 10 and wall["total"] is not None and "rate_missing" not in wall["flags"]
    assert got["estimate"]["stamp"] != saved["estimate"]["stamp"]


# ── 6. matching honesty ─────────────────────────────────────────────────────


def test_unknown_unit_never_reaches_high_confidence():
    from app.modules.cost_match.matcher import HIGH_CONFIDENCE, score_match

    s = score_match("Wandbekleidung Gipskarton", "Wandbekleidung Gipskarton", query_unit="m2", candidate_unit="")
    assert "unit_unknown" in s.reasons and s.confidence < HIGH_CONFIDENCE


def test_fragments_of_words_are_not_a_match():
    from types import SimpleNamespace

    from app.modules.costs.matcher import _Candidate, _score_lexical

    def cand(desc):
        return _Candidate(item=SimpleNamespace(description=desc, descriptions=None, code="X1", unit="m2"))

    frag, whole = _score_lexical(
        [cand("Kipplaster 10 t"), cand("Putz ausbessern plaster repair")],
        query="repair cracks in plaster",
        unit="m2",
        lang=None,
    )
    assert frag.lexical < 0.5 <= whole.lexical


async def test_keyword_fallback_when_cost_match_cannot_run(client, monkeypatch):
    from app.modules.cost_match.service import CostMatchService

    async def no_index(*a, **k):
        raise RuntimeError("search client missing")

    monkeypatch.setattr(CostMatchService, "create_run", no_index)
    owner, h, pid, rev1 = await _project_with_estimate(client)
    region = f"DE_T{uuid.uuid4().hex[:6]}"
    await _set_project_region(pid, region)
    await _seed(region, "Außenwände", unit="m2")
    pos = await _summary(client, h, pid)
    url = f"{BASE}/projects/{pid}/estimate/positions/{{}}/suggestions"
    cm = (await client.post(url.format(pos["wall_ext"]["position_id"]), headers=h)).json()["cost_match"]
    assert cm["tier"] == "keyword" and cm["fallback_reason"] and cm["run_id"] is None
    assert cm["candidates"] and cm["candidates"][0]["reason_codes"] == ["keyword_match"]
    none = (await client.post(url.format(pos["door"]["position_id"]), headers=h)).json()["cost_match"]
    assert none["candidates"] == [] and none["hint"] == "not_found"


def test_query_words_are_unicode_and_never_empty_scan():
    from app.modules.costs.matcher import _query_tokens

    assert _query_tokens("Демонтаж чугунной ванны") == ["демонтаж", "чугунной", "ванны"]
    assert _query_tokens("Außenwand 365") == ["aussenwand", "365"]


async def test_sharp_s_query_finds_the_sharp_s_row():
    from app.database import async_session_factory
    from app.modules.costs.matcher import match_cwicr_items

    region = f"DE_T{uuid.uuid4().hex[:6]}"
    await _seed(region, "Straße")
    async with async_session_factory() as s:
        for q in ("Straße", "Strasse", "STRASSE"):
            hits = await match_cwicr_items(s, q, region=region, source=None)
            assert hits and "Straße" in hits[0].description, q


async def test_keyword_matcher_answers_lexical_without_a_vector_index():
    from app.database import async_session_factory
    from app.modules.match_elements.matchers.keyword import KeywordMatcher
    from app.modules.match_elements.service import MatchElementsService

    region = f"DE_T{uuid.uuid4().hex[:6]}"
    await _seed(region, "Außenwände", unit="m2")
    async with async_session_factory() as s:
        m = MatchElementsService()._matcher("lexical", s)
        assert isinstance(m, KeywordMatcher)
        env = SimpleNamespace(
            description="Außenwände",
            category="",
            unit_hint="m2",
            source_lang="de",
            project_region=region,
            project_currency="EUR",
        )
        hits = await m.rank(envelope=env, project_id=uuid.uuid4())
        assert hits and hits[0].source == "keyword" and hits[0].confidence_band != "high"
        env.description = "Kipplaster"
        assert await m.rank(envelope=env, project_id=uuid.uuid4()) == []


# ── 7. project number ───────────────────────────────────────────────────────


def _ddc(rows, uid: str) -> dict[str, bytes]:
    return {"model.ddc": b"DDC-SOURCE\n" + json.dumps({"meta": {"project_uid": uid}, "rows": len(rows)}).encode()}


async def test_project_number_binds_the_project(client):
    uid, h, pid, tok = await _linked_project(client)
    rows = example_rows()
    data, m1 = package(pid, rows, files=_ddc(rows, "P-1"))
    assert (await _upload(client, pid, tok, data)).status_code == 201
    ctx = (await client.get(f"{BASE}/projects/{pid}/context", headers=tok)).json()
    assert ctx["project"]["project_uid"] == "P-1"
    other, _ = package(pid, rows, parent_id=m1["revision_id"], parent_rows=rows, files=_ddc(rows, "P-2"))
    r = await _upload(client, pid, tok, other)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "project_uid_mismatch"
    same, _ = package(pid, rows, parent_id=m1["revision_id"], parent_rows=rows, files=_ddc(rows, "P-1"))
    assert (await _upload(client, pid, tok, same)).status_code == 201
