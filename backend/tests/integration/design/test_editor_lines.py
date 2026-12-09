"""Editor hand-over: prices back (lines), shared intents, save problems, parent-moved options, imported revisions,
the scope compare and the reasons of empty values."""

from __future__ import annotations

import json
import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.modules.design import editor_api, scope
from app.modules.design.models import DesignSaveProblem
from app.modules.design.revisions import empty_reasons

from .conftest import make_user
from .ddcrev import example_rows, package, sha
from .test_design_revisions import BASE, WALL, _rev2_rows
from .test_drafts import _member, _project_with_estimate, _put
from .test_imported_revisions import _converter_model

pytestmark = pytest.mark.asyncio


def _w(total, rate="10"):
    return {"position_id": "p", "text": "t", "quantity": "1", "unit": "m", "unit_rate": rate, "total": total}


async def test_share_rule_and_null_totals():
    rows = editor_api.build_rows(
        [(_w("50"), ["b", "a"]), (_w("7"), ["a"]), (_w(None, None), ["c"])],
    )
    by = {r["element_key"]: r for r in rows}
    assert [r["element_key"] for r in rows] == ["a", "b", "c"]
    a_shared = by["a"]["works"][0]
    assert a_shared["shared_by"] == 2 and a_shared["total"] == "50" and a_shared["share"] == "25.00"
    assert by["a"]["state"] == "priced" and by["a"]["total"] == "32.00"  # 25 share + 7 alone
    assert by["b"]["total"] == "25.00"
    assert by["c"]["state"] == "unpriced" and by["c"]["total"] is None and by["c"]["works"][0]["share"] is None
    alone = editor_api.build_rows([(_w("7"), ["x"]), (_w("3"), ["x"])])
    assert alone[0]["total"] == "10.00"
    mixed = editor_api.build_rows([(_w("7"), ["x"]), (_w(None, None), ["x"])])
    assert mixed[0]["state"] == "unpriced" and mixed[0]["total"] is None  # one unpriced work: no partial sum
    assert editor_api._money(0) is None and editor_api._money("0.00") is None and editor_api._money(None) is None
    assert editor_api.work({"unit_rate": 0, "total": 0, "quantity": 2})["total"] is None


@pytest.mark.parametrize(
    ("total", "n"),
    [("100", 3), ("0.01", 3), ("0.02", 5), ("10.0001", 2), ("1234.5678", 7), ("-10", 3), ("99.99", 1), ("5", 5000)],
)
async def test_shares_of_a_line_add_up_to_its_total(total, n):
    from decimal import Decimal

    keys = [f"e{i:05d}" for i in range(n)]
    rows = editor_api.build_rows([(_w(total), list(reversed(keys)))])
    shares = [r["works"][0]["share"] for r in rows]
    assert sum(Decimal(x) for x in shares) == Decimal(total)
    assert max(Decimal(x) for x in shares) - min(Decimal(x) for x in shares) <= Decimal("0.01")
    assert all(r["works"][0]["total"] == total and r["works"][0]["shared_by"] == n for r in rows)
    assert editor_api.split(None, n) == [None] * n
    assert editor_api.split(total, 0) == [] and editor_api.build_rows([(_w(total), [])]) == []


def _rows(n):
    return [{"element_key": f"k{i:05d}"} for i in range(n)]


@pytest.mark.parametrize(("n", "parts", "last"), [(0, 1, 0), (1, 1, 1), (5000, 1, 5000), (5001, 2, 1)])
async def test_paging_boundaries(n, parts, last):
    from fastapi import HTTPException

    rows = _rows(n)
    pages = [editor_api.page(rows, i, package_sha256="s", currency="EUR") for i in range(1, parts + 1)]
    assert all(p["parts"] == parts and p["schema"] == "ddc-lines/1" for p in pages)
    assert len(pages[-1]["rows"]) == last and all(len(p["rows"]) <= editor_api.MAX_ROWS for p in pages)
    assert [r for p in pages for r in p["rows"]] == rows  # nothing lost or repeated across parts
    with pytest.raises(HTTPException) as exc:
        editor_api.page(rows, parts + 1, package_sha256="s", currency="EUR")
    assert exc.value.status_code == 404 and exc.value.detail == {"code": "no_such_part", "parts": parts}


async def test_scope_compare():
    a = scope.parse(
        {
            "schema": "ddc-scope/1",
            "intents": [{"uid": "i1", "text": "paint walls", "lang": "en"}, {"uid": "i2", "text": "x"}],
            "places": [{"uid": "p1", "label": "Kitchen"}],
        }
    )
    b = scope.parse(
        json.dumps(
            {
                "schema": "ddc-scope/1",
                "intents": [{"uid": "i1", "text": "paint all walls", "lang": "en"}, {"uid": "i3", "text": "y"}],
                "facts": [
                    {"uid": "f1", "subject": {"kind": "place", "key": "p1"}, "name": "height", "source": "assumed"}
                ],
                "places": [{"uid": "p1", "label": "Kitchen"}],
            }
        )
    )
    d = scope.compare(a, b)
    assert d["intents"] == {"added": ["i3"], "removed": ["i2"], "changed": ["i1"]}
    assert d["facts"]["added"] == ["f1"] and d["places"] == {"added": [], "removed": [], "changed": []}
    assert scope.compare(None, a)["intents"]["added"] == ["i1", "i2"]
    with pytest.raises(scope.ScopeRejected):
        scope.parse({"schema": "ddc-scope/2"})
    with pytest.raises(scope.ScopeRejected):
        scope.parse({"schema": "ddc-scope/1", "places": [{"uid": "p"}, {"uid": "p"}]})


async def test_empty_reasons():
    assert empty_reasons({"DDC_Empty": {"volume_m3": "no body"}}) == {"volume_m3": "no body"}
    assert empty_reasons({"DDC_Empty": '{"area_m2": "open edge"}'}) == {"area_m2": "open edge"}
    assert empty_reasons({"DDC_Empty": "not json"}) == {} and empty_reasons(None) == {}


async def test_lines_of_revision_and_draft(client):
    owner, h, pid, rev1 = await _project_with_estimate(client)
    r = await client.get(f"{BASE}/revisions/{rev1['revision_id']}/lines", headers=h)
    assert r.status_code == 200, r.text
    doc = r.json()
    assert doc["package_sha256"] == rev1["package_sha256"] and doc["part"] == doc["parts"] == 1
    keys = [x["element_key"] for x in doc["rows"]]
    assert keys == sorted(keys) and WALL in keys
    wall = next(x for x in doc["rows"] if x["element_key"] == WALL)
    assert wall["state"] == "unpriced" and wall["total"] is None
    assert all(w["total"] is None and w["unit_rate"] is None for w in wall["works"])  # never 0
    assert {w["origin"] for w in wall["works"]} <= {"base", "ai_draft", "manual"}
    assert (await client.get(f"{BASE}/revisions/{rev1['revision_id']}/lines?part=2", headers=h)).status_code == 404

    member, hm = await make_user(client)
    await _member(pid, member)
    data, _ = package(pid, _rev2_rows(), parent_id=rev1["revision_id"], parent_rows=example_rows())
    assert (await _put(client, pid, hm, data)).status_code == 200
    dl = (await client.get(f"{BASE}/projects/{pid}/draft/lines", headers=hm)).json()
    assert dl["package_sha256"] == sha(data) and dl["rows"] and {x["state"] for x in dl["rows"]} == {"draft"}
    assert (await client.get(f"{BASE}/projects/{pid}/draft/lines", headers=h)).status_code == 404

    rev2 = (await client.post(f"{BASE}/projects/{pid}/draft/revision", headers=hm)).json()
    changed = (await client.get(f"{BASE}/revisions/{rev2['revision_id']}/lines", headers=h)).json()
    assert changed["package_sha256"] == rev1["package_sha256"]  # prices still follow revision 1
    assert {x["state"] for x in changed["rows"]} == {"changed"}


async def test_intents_versioned_with_conflict_and_replay(client):
    owner, h, pid, _ = await _project_with_estimate(client)
    url = f"{BASE}/projects/{pid}/intents"
    body = {
        "request_id": "r1",
        "uid": "i1",
        "base_version": 0,
        "text": "Paint",
        "lang": "en",
        "subject": {"kind": "project"},
    }
    first = await client.post(url, json=body, headers=h)
    assert first.status_code == 200 and first.json()["ok"] and first.json()["record"]["version"] == 1
    again = await client.post(url, json=body, headers=h)
    assert again.json()["record"] == first.json()["record"]  # replay: same answer, no new version
    upd = await client.post(url, json={**body, "request_id": "r2", "base_version": 1, "text": "Paint twice"}, headers=h)
    assert upd.json()["record"]["version"] == 2
    stale = await client.post(url, json={**body, "request_id": "r3", "base_version": 1, "text": "Mine"}, headers=h)
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "conflict" and stale.json()["record"]["text"] == "Paint twice"
    dup = await client.post(url, json={**body, "request_id": "r4", "text": "Other"}, headers=h)
    assert dup.status_code == 409 and dup.json()["record"]["version"] == 2
    listed = (await client.get(url, headers=h)).json()["intents"]
    assert [(i["uid"], i["version"]) for i in listed] == [("i1", 2)]


async def test_save_problem_and_parent_moved_options(client):
    owner, h, pid, rev1 = await _project_with_estimate(client)
    url = f"{BASE}/projects/{pid}/draft/problem"
    assert (await client.get(url, headers=h)).json() is None
    assert (await client.put(url, json={"code": "other"}, headers=h)).status_code == 422
    p = await client.put(url, json={"code": "too_large", "message": "Model over the limit"}, headers=h)
    assert p.status_code == 200 and (await client.get(url, headers=h)).json()["code"] == "too_large"

    stale, _ = package(pid, _rev2_rows())  # no parent although revision 1 exists
    assert (await _put(client, pid, h, stale)).status_code == 200
    assert (await client.get(url, headers=h)).json() is None  # a saved draft clears the problem
    moved = await client.post(f"{BASE}/projects/{pid}/draft/revision", headers=h)
    assert moved.status_code == 409
    detail = moved.json()["detail"]
    assert detail["options"] == ["keep_draft", "open_new"] and detail["latest_number"] == rev1["number"]


async def test_imported_revisions_are_marked(client):
    owner, h, pid, rev1 = await _project_with_estimate(client)
    mid = await _converter_model(pid)
    r = await client.post(f"{BASE}/projects/{pid}/revisions/import", json={"bim_model_id": str(mid)}, headers=h)
    assert r.status_code in (200, 201), r.text
    assert r.json()["imported"] is True
    items = (await client.get(f"{BASE}/projects/{pid}/revisions", headers=h)).json()["items"]
    assert [i["imported"] for i in items] == [True, False]
    ctx = (await client.get(f"{BASE}/projects/{pid}/context", headers=h)).json()
    assert ctx["latest_revision"]["imported"] is True


async def test_lines_part_must_be_positive(client):
    owner, h, pid, rev1 = await _project_with_estimate(client)
    for bad in ("0", "-1", "x"):
        r = await client.get(f"{BASE}/revisions/{rev1['revision_id']}/lines?part={bad}", headers=h)
        assert r.status_code == 422
    stranger, hs = await make_user(client)
    assert (await client.get(f"{BASE}/revisions/{rev1['revision_id']}/lines", headers=hs)).status_code in (403, 404)


def _intent(**kw):
    return {"request_id": "r", "uid": "i1", "base_version": 0, "text": "Paint", "subject": {"kind": "project"}, **kw}


async def test_intent_concurrent_writers_one_wins(client):
    import asyncio

    owner, h, pid, _ = await _project_with_estimate(client)
    url = f"{BASE}/projects/{pid}/intents"
    assert (await client.post(url, json=_intent(), headers=h)).status_code == 200
    a, b = await asyncio.gather(
        client.post(url, json=_intent(request_id="a", base_version=1, text="From CAD"), headers=h),
        client.post(url, json=_intent(request_id="b", base_version=1, text="From ERP"), headers=h),
    )
    assert sorted([a.status_code, b.status_code]) == [200, 409]
    win, lose = (a, b) if a.status_code == 200 else (b, a)
    assert lose.json()["error"]["code"] == "conflict" and lose.json()["record"]["version"] == 2
    assert lose.json()["request_id"] != win.json()["request_id"]
    stored = (await client.get(url, headers=h)).json()["intents"]
    assert stored == [win.json()["record"]]  # the loser's words did not overwrite the winner's


async def test_intent_first_write_race_and_stale_base(client):
    import asyncio

    owner, h, pid, _ = await _project_with_estimate(client)
    url = f"{BASE}/projects/{pid}/intents"
    a, b = await asyncio.gather(
        client.post(url, json=_intent(request_id="a", text="One"), headers=h),
        client.post(url, json=_intent(request_id="b", text="Two"), headers=h),
    )
    assert sorted([a.status_code, b.status_code]) == [200, 409]
    ahead = await client.post(url, json=_intent(base_version=5, text="Future"), headers=h)
    assert ahead.status_code == 409 and ahead.json()["record"]["version"] == 1
    none_yet = await client.post(url, json=_intent(uid="i2", base_version=1, text="No such"), headers=h)
    assert none_yet.status_code == 409 and none_yet.json()["record"] is None
    for bad in (_intent(base_version=-1), _intent(uid=""), _intent(uid="u" * 65), {"uid": "i9"}):
        assert (await client.post(url, json=bad, headers=h)).status_code == 422


async def test_viewer_reads_but_cannot_write_intents_or_problems(client):
    owner, h, pid, _ = await _project_with_estimate(client)
    url = f"{BASE}/projects/{pid}/intents"
    assert (await client.post(url, json=_intent(), headers=h)).status_code == 200
    viewer, hv = await make_user(client, role="viewer")
    await _member(pid, viewer)
    assert (await client.get(url, headers=hv)).json()["intents"][0]["text"] == "Paint"
    denied = await client.post(url, json=_intent(base_version=1, text="Viewer text"), headers=hv)
    assert denied.status_code == 403
    assert (await client.get(url, headers=h)).json()["intents"][0]["version"] == 1
    prob = f"{BASE}/projects/{pid}/draft/problem"
    assert (await client.put(prob, json={"code": "checks"}, headers=hv)).status_code == 403
    outsider, ho = await make_user(client)
    assert (await client.post(url, json=_intent(uid="i2"), headers=ho)).status_code in (403, 404)
    assert (await client.get(url, headers=ho)).status_code in (403, 404)


async def test_save_problem_codes_and_per_person(client):
    owner, h, pid, _ = await _project_with_estimate(client)
    member, hm = await make_user(client)
    await _member(pid, member)
    url = f"{BASE}/projects/{pid}/draft/problem"
    for code in ("checks", "too_large", "build"):
        r = await client.put(url, json={"code": code, "message": code}, headers=h)
        assert r.status_code == 200 and r.json()["code"] == code
    assert (await client.get(url, headers=hm)).json() is None  # one person's problem is not another's
    assert (await client.put(url, json={"code": "checks", "message": "m" * 2001}, headers=h)).status_code == 422
    assert (await client.put(url, json={}, headers=h)).status_code == 422


async def _with_scope(rev_id, body) -> None:
    from app.core.storage import get_storage_backend
    from app.database import async_session_factory
    from app.modules.design.models import DesignRevision
    from app.modules.design.revisions import file_key

    async with async_session_factory() as s:
        rev = await s.get(DesignRevision, rev_id)
        files = [f for f in rev.manifest.get("files", []) if f.get("path") != "scope.json"]
        if body is not None:
            raw = body if isinstance(body, bytes) else json.dumps(body).encode()
            await get_storage_backend().put(file_key(rev.storage_prefix, "scope.json"), raw)
            files.append({"path": "scope.json", "role": "scope"})
        rev.manifest = {**rev.manifest, "files": files}
        await s.commit()


async def test_scope_diff_endpoint(client):
    import uuid

    owner, h, pid, rev1 = await _project_with_estimate(client)
    member, hm = await make_user(client)
    await _member(pid, member)
    data, _ = package(pid, _rev2_rows(), parent_id=rev1["revision_id"], parent_rows=example_rows())
    assert (await _put(client, pid, hm, data)).status_code == 200
    rev2 = (await client.post(f"{BASE}/projects/{pid}/draft/revision", headers=hm)).json()
    r1, r2 = uuid.UUID(rev1["revision_id"]), uuid.UUID(rev2["revision_id"])
    url = f"{BASE}/revisions/{rev2['revision_id']}/scope-diff"

    none = (await client.get(url, headers=h)).json()
    assert none["scope"] is None and none["errors"] == {} and none["parent_revision_id"] == rev1["revision_id"]

    old = {
        "schema": "ddc-scope/1",
        "intents": [{"uid": "keep", "text": "a"}, {"uid": "edit", "text": "b"}, {"uid": "gone", "text": "c"}],
        "places": [{"uid": "p1", "label": "Kitchen"}],
    }
    new = {
        "schema": "ddc-scope/1",
        "intents": [{"uid": "keep", "text": "a"}, {"uid": "edit", "text": "B"}, {"uid": "new", "text": "d"}],
        "places": [{"uid": "p1", "label": "Kitchen", "future_field": 1}],
        "unknown_section": [],
    }
    await _with_scope(r2, new)
    only_child = (await client.get(url, headers=h)).json()
    assert only_child["scope"]["intents"]["added"] == ["edit", "keep", "new"]

    await _with_scope(r1, old)
    d = (await client.get(url, headers=h)).json()
    assert d["errors"] == {}
    assert d["scope"]["intents"] == {"added": ["new"], "removed": ["gone"], "changed": ["edit"]}
    assert d["scope"]["places"] == {"added": [], "removed": [], "changed": ["p1"]}  # an added field is a change
    assert d["scope"]["facts"] == {"added": [], "removed": [], "changed": []}

    await _with_scope(r1, b"{not json")
    bad_parent = (await client.get(url, headers=h)).json()
    assert bad_parent["scope"] is None and bad_parent["errors"]["parent"].startswith("malformed")
    await _with_scope(r1, old)
    await _with_scope(r2, {"schema": "ddc-scope/1", "intents": [{"uid": "x"}, {"uid": "x"}]})
    bad_child = (await client.get(url, headers=h)).json()
    assert bad_child["scope"] is None and "duplicate uid" in bad_child["errors"]["revision"]
    await _with_scope(r2, {"schema": "ddc-scope/2"})
    assert (await client.get(url, headers=h)).json()["errors"]["revision"].startswith("malformed")

    first = (await client.get(f"{BASE}/revisions/{rev1['revision_id']}/scope-diff", headers=h)).json()
    assert first["parent_revision_id"] is None and first["scope"]["intents"]["added"] == ["edit", "gone", "keep"]
    outsider, ho = await make_user(client)
    assert (await client.get(url, headers=ho)).status_code in (403, 404)


@pytest.mark.parametrize(
    "bad",
    [
        b"",
        b"[]",
        b"\xff\xfe",
        {"intents": []},
        {"schema": "ddc-scope/1", "intents": [{"text": "no uid"}]},
        {"schema": "ddc-scope/1", "facts": [{"uid": "f", "subject": {"kind": "x"}, "name": "n", "source": "guess"}]},
        {"schema": "ddc-scope/1", "facts": [{"uid": "f", "name": "n", "source": "entered"}]},
        {"schema": "ddc-scope/1", "intents": "not a list"},
        {"schema": "ddc-scope/1", "places": [{"uid": "u" * 65}]},
    ],
)
async def test_malformed_scope_is_refused(bad):
    with pytest.raises(scope.ScopeRejected):
        scope.parse(bad)


async def test_scope_path_by_role_or_name():
    assert scope.scope_path({"files": [{"path": "w/s.json", "role": "scope"}]}) == "w/s.json"
    assert scope.scope_path({"files": [{"path": "scope.json", "role": "x"}]}) == "scope.json"
    assert scope.scope_path({"files": [{"path": "diff.json", "role": "diff"}]}) is None
    assert scope.scope_path(None) is None


async def test_empty_reasons_in_element_context():
    from types import SimpleNamespace

    from app.modules.design.element_context import empty

    els = [
        SimpleNamespace(properties={"DDC_Empty": {"volume_m3": "no body", "area_m2": ""}}, quantities={}),
        SimpleNamespace(properties={"DDC_Empty": '{"volume_m3": "no body"}'}, quantities={"volume_m3": None}),
        SimpleNamespace(properties={"DDC_Empty": {"volume_m3": "no body"}}, quantities={"volume_m3": 2}),  # has one
        SimpleNamespace(properties={"DDC_Empty": ["bad"]}, quantities={}),
        SimpleNamespace(properties=None, quantities=None),
    ]
    assert empty(els) == [{"kind": "volume_m3", "reason": "no body", "elements": 2}]


async def test_first_problem_write_race_updates_instead_of_failing(client):
    from app.database import async_session_factory

    owner, h, pid, _ = await _project_with_estimate(client)
    url = f"{BASE}/projects/{pid}/draft/problem"
    assert (await client.put(url, json={"code": "checks", "message": "one"}, headers=h)).status_code == 200
    async with async_session_factory() as s:
        row = (
            await s.execute(select(DesignSaveProblem).where(DesignSaveProblem.project_id == uuid.UUID(str(pid))))
        ).scalar_one()
        uid = row.user_id
        real, seen = s.execute, []

        async def blind_once(*a, **k):  # the first look finds nothing, as a parallel first write would
            res = await real(*a, **k)
            if not seen:
                seen.append(1)
                return SimpleNamespace(scalar_one_or_none=lambda: None)
            return res

        s.execute = blind_once
        out = await editor_api.store_problem(
            s,
            pid if isinstance(pid, uuid.UUID) else uuid.UUID(pid),
            uid,
            editor_api.SaveProblem(code="build", message="two"),
        )
    assert out.code == "build"
    assert (await client.get(url, headers=h)).json()["message"] == "two"


async def test_draft_lines_paging_unpacks_the_package_once(client, monkeypatch):
    from app.modules.design import intake

    owner, h, pid, rev1 = await _project_with_estimate(client)
    member, hm = await make_user(client)
    await _member(pid, member)
    data, _ = package(pid, _rev2_rows(), parent_id=rev1["revision_id"], parent_rows=example_rows())
    assert (await _put(client, pid, hm, data)).status_code == 200
    editor_api._DRAFT_ELEMENTS.clear()
    calls = []
    real = intake.verify_package
    monkeypatch.setattr(intake, "verify_package", lambda *a, **k: (calls.append(1), real(*a, **k))[1])
    for part in (1, 1, 1):
        assert (await client.get(f"{BASE}/projects/{pid}/draft/lines?part={part}", headers=hm)).status_code == 200
    assert len(calls) == 1
