# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Route handlers called directly: access gate, caching, overrides, and applying proposals to a bill."""

from __future__ import annotations

import uuid
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException

from app.modules.takeoff.schedules import router as sr
from app.modules.takeoff.schedules import service as svc
from tests.modules.takeoff.schedules import sheetgen as g

PROJECT = uuid.uuid4()


class _Session:
    def __init__(self) -> None:
        self.flushed = 0

    async def flush(self) -> None:
        self.flushed += 1


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    path = tmp_path / "set.pdf"
    g.project_set(path)
    doc = SimpleNamespace(id=uuid.uuid4(), metadata_={}, project_id=PROJECT, filename="set.pdf", file_path=str(path))
    gate: dict[str, Any] = {"calls": 0, "deny": False}

    async def doc_and_pdf(doc_id: str, user_id: Any, session: Any, request: Any) -> tuple[Any, Path]:
        gate["calls"] += 1
        if gate["deny"]:
            raise HTTPException(status_code=404, detail="Document not found")
        return doc, path

    monkeypatch.setattr(sr, "_doc_and_pdf", doc_and_pdf)
    monkeypatch.setattr(svc, "cache_path", lambda doc_id: tmp_path / "cache" / f"{doc_id}.json")
    monkeypatch.setenv("OE_DESKTOP", "1")  # run the analysis in-process
    return SimpleNamespace(doc=doc, gate=gate, session=_Session(), id="doc1", request=None)


async def _call(fn: Any, env: SimpleNamespace, *args: Any) -> Any:
    return await fn("doc1", *args, request=None, user_id=str(uuid.uuid4()), session=env.session)


async def test_every_route_runs_the_access_gate(env: SimpleNamespace) -> None:
    env.gate["deny"] = True
    body_o = sr.OverrideRequest(schedule_id="p2-t0", kind="window")
    body_a = sr.ApplyRequest(boq_id=uuid.uuid4(), items=[sr.ApplyItem(proposal_id="abcd")])
    for fn, args in (
        (sr.get_schedules, ()),
        (sr.analyze_schedules, ()),
        (sr.set_override, (body_o,)),
        (sr.apply_proposals, (body_a,)),
    ):
        with pytest.raises(HTTPException) as e:
            await _call(fn, env, *args)
        assert e.value.status_code == 404
    assert env.gate["calls"] == 4


async def test_analyze_caches_and_get_returns_it(env: SimpleNamespace) -> None:
    assert (await _call(sr.get_schedules, env)) == {"status": "none"}
    r = await _call(sr.analyze_schedules, env)
    assert r["status"] == "ready" and len(r["schedules"]) == 2 and r["overrides"] == {}
    again = await _call(sr.get_schedules, env)
    assert again["status"] == "ready" and again["schedules"] == r["schedules"]


async def test_override_rebuilds_and_is_kept_per_schedule(env: SimpleNamespace) -> None:
    await _call(sr.analyze_schedules, env)
    body = sr.OverrideRequest(schedule_id="p2-t0", kind="window", columns={"4": "glazing"}, units={"2": "cm"})
    r = await _call(sr.set_override, env, body)
    s = next(x for x in r["schedules"] if x["id"] == "p2-t0")
    assert s["kind"] == "window" and s["kind_confidence"] == 1.0 and s["columns"][4]["role"] == "glazing"
    assert svc.state_of(env.doc)["overrides"]["p2-t0"]["kind"] == "window"
    r = await _call(sr.set_override, env, sr.OverrideRequest(schedule_id="p2-t0", reset=True))
    assert next(x for x in r["schedules"] if x["id"] == "p2-t0")["kind"] == "door"
    assert svc.state_of(env.doc)["overrides"] == {}


def test_override_shape_is_validated() -> None:
    with pytest.raises(ValueError):
        sr.OverrideRequest(schedule_id="../etc")
    assert svc.clean_override(
        {"kind": "nonsense", "columns": {"1": "width", "x": "width", "2": "nope"}, "units": {"1": "yd"}}
    ) == {
        "columns": {"1": "width", "2": ""},
        "units": {},
    }


class _FakeBoq:
    created: list[Any] = []

    def __init__(self, session: Any) -> None:
        self.position_repo = SimpleNamespace(get_by_id=self._get)

    async def get_boq(self, boq_id: Any) -> Any:
        return SimpleNamespace(id=boq_id, project_id=_FakeBoq.project)

    async def _get(self, _id: Any) -> None:
        return None

    async def add_position(self, data: Any) -> Any:
        _FakeBoq.created.append(data)
        return SimpleNamespace(id=uuid.uuid4(), ordinal=data.ordinal, boq_id=data.boq_id)

    project: Any = PROJECT


@pytest.fixture
def boq(monkeypatch: pytest.MonkeyPatch) -> type[_FakeBoq]:
    import app.core.audit as audit
    import app.modules.boq.service as boq_service
    import app.modules.takeoff.router as takeoff_router

    _FakeBoq.created = []
    _FakeBoq.project = PROJECT
    audits: list[dict[str, Any]] = []

    async def fake_audit(session: Any, **kw: Any) -> None:
        audits.append(kw)

    class _Svc:
        async def _next_position_ordinal(self, *_a: Any) -> str:
            return f"{len(_FakeBoq.created) + 1:04d}"

    monkeypatch.setattr(boq_service, "BOQService", _FakeBoq)
    monkeypatch.setattr(audit, "audit_log", fake_audit)
    monkeypatch.setattr(takeoff_router, "_get_service", lambda session: _Svc())
    _FakeBoq.audits = audits  # type: ignore[attr-defined]
    return _FakeBoq


async def test_apply_takes_quantities_from_the_analysis_not_the_caller(
    env: SimpleNamespace, boq: type[_FakeBoq]
) -> None:
    r = await _call(sr.analyze_schedules, env)
    d1 = next(p for p in r["proposals"] if p.get("mark") == "D01")
    body = sr.ApplyRequest(boq_id=uuid.uuid4(), items=[sr.ApplyItem(proposal_id=d1["id"])])
    out = await _call(sr.apply_proposals, env, body)
    assert len(out["created"]) == 1 and out["skipped"] == []
    (pos,) = boq.created
    assert pos.quantity == Decimal("3") and pos.unit == "pcs" and pos.source == "takeoff"
    assert pos.metadata["schedule_proposal_id"] == d1["id"] and pos.metadata["schedule_citations"]
    assert boq.audits[0]["action"] == "create" and boq.audits[0]["details"]["document_id"] == "doc1"  # type: ignore[attr-defined]
    # applying the same proposal again does not add a second line
    with pytest.raises(HTTPException) as e:
        await _call(sr.apply_proposals, env, body)
    assert e.value.status_code == 422 and e.value.detail["problems"][0]["reason"] == "already_applied"
    assert len(boq.created) == 1


async def test_apply_refuses_unknown_proposals_missing_quantities_and_foreign_bills(
    env: SimpleNamespace, boq: type[_FakeBoq]
) -> None:
    r = await _call(sr.analyze_schedules, env)
    needs = [p for p in r["proposals"] if p.get("quantity") is None and p["type"] != "note"]
    ok = next(p for p in r["proposals"] if p.get("mark") == "D02")
    items = [sr.ApplyItem(proposal_id="nope-nope"), sr.ApplyItem(proposal_id=ok["id"], quantity=Decimal("7"))]
    if needs:
        items.append(sr.ApplyItem(proposal_id=needs[0]["id"]))
    out = await _call(sr.apply_proposals, env, sr.ApplyRequest(boq_id=uuid.uuid4(), items=items))
    assert [c["proposal_id"] for c in out["created"]] == [ok["id"]]
    assert boq.created[0].quantity == Decimal("7")  # an explicit figure from the person wins
    assert {s["reason"] for s in out["skipped"]} >= {"unknown_proposal"}
    boq.project = uuid.uuid4()  # the bill belongs to another project
    with pytest.raises(HTTPException) as e:
        await _call(
            sr.apply_proposals, env, sr.ApplyRequest(boq_id=uuid.uuid4(), items=[sr.ApplyItem(proposal_id=ok["id"])])
        )
    assert e.value.status_code == 404


async def test_apply_needs_an_analysis_first(env: SimpleNamespace, boq: type[_FakeBoq]) -> None:
    with pytest.raises(HTTPException) as e:
        await _call(
            sr.apply_proposals, env, sr.ApplyRequest(boq_id=uuid.uuid4(), items=[sr.ApplyItem(proposal_id="abcd")])
        )
    assert e.value.status_code == 409


def test_routes_are_mounted_on_the_takeoff_router_with_permissions() -> None:
    from app.modules.takeoff.router import router

    def flat(node: Any, prefix: str = "") -> set[tuple[str, str]]:
        # An included router is one lazy entry in .routes; open it to reach its own routes.
        out: set[tuple[str, str]] = set()
        for r in node.routes:
            inner = getattr(r, "original_router", None)
            if inner is not None:
                out |= flat(inner, prefix + (getattr(r.include_context, "prefix", "") or ""))
            else:
                out |= {(m, prefix + r.path) for m in getattr(r, "methods", ())}
        return out

    paths = flat(router)
    for m, p in (
        ("GET", "/documents/{doc_id}/schedules/"),
        ("POST", "/documents/{doc_id}/schedules/analyze/"),
        ("PUT", "/documents/{doc_id}/schedules/overrides/"),
        ("POST", "/documents/{doc_id}/schedules/apply/"),
    ):
        assert (m, p) in paths
