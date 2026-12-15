"""Unified all-regions CWICR collection: ids, ingest, routing and the reindex CLI."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.config import get_settings
from app.modules.costs import cwicr_unified, qdrant_adapter, qdrant_snapshot_loader
from app.modules.costs.qdrant_adapter import QdrantHit

UNIFIED = "cwicr_all_v4"
SNAP = "{}_workitems_costs_resources_EMBEDDINGS_BGEM3_V3_DDC_CWICR.snapshot"


@pytest.fixture(autouse=True)
def _fresh_settings(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("CWICR_COLLECTION_LAYOUT", raising=False)
    get_settings.cache_clear()
    qdrant_adapter._country_presence_cache.clear()
    yield
    get_settings.cache_clear()
    qdrant_adapter._country_presence_cache.clear()


class FakeQdrant:
    """Just enough of the Qdrant REST API for ingest, kept in memory."""

    def __init__(self) -> None:
        self.collections: dict[str, dict[str, Any]] = {}
        self.calls: list[tuple[str, str]] = []

    def add(self, name: str, points: list[dict[str, Any]]) -> None:
        self.collections[name] = {
            "config": {
                "params": {"vectors": {"dense": {"size": 3, "distance": "Cosine"}}, "sparse_vectors": {"sparse": {}}}
            },
            "points": {str(p["id"]): p for p in points},
            "indexes": [],
        }

    def handler(self, request: httpx.Request) -> httpx.Response:
        method, path = request.method, request.url.path
        self.calls.append((method, path))
        body = json.loads(request.content) if request.content else {}
        m = re.match(r"^/collections/([^/]+)(/.*)?$", path)
        assert m, path
        name, rest = m.group(1), m.group(2) or ""
        col = self.collections.get(name)
        if rest == "" and method == "GET":
            if col is None:
                return httpx.Response(404, json={"status": {"error": "not found"}})
            return httpx.Response(
                200, json={"result": {"config": col["config"], "status": "green", "optimizer_status": "ok"}}
            )
        if rest == "" and method == "PUT":
            self.collections[name] = {"config": {"params": body}, "points": {}, "indexes": []}
            return httpx.Response(200, json={"result": True})
        if rest == "" and method == "DELETE":
            self.collections.pop(name, None)
            return httpx.Response(200, json={"result": True})
        if col is None:
            return httpx.Response(404, json={"status": {"error": "not found"}})
        if rest == "" and method == "PATCH":
            col["config"]["optimizers"] = body["optimizers_config"]
            return httpx.Response(200, json={"result": True})
        if rest.startswith("/index"):
            col["indexes"].append(body["field_name"])
            return httpx.Response(200, json={"result": {}})
        if rest.startswith("/points/delete"):
            ((cond,),) = [body["filter"]["must"]]
            col["points"] = {
                k: p for k, p in col["points"].items() if p["payload"].get(cond["key"]) != cond["match"]["value"]
            }
            return httpx.Response(200, json={"result": {}})
        if rest.startswith("/points/count"):
            must = (body.get("filter") or {}).get("must") or []
            n = sum(
                all(p["payload"].get(c["key"]) == c["match"]["value"] for c in must) for p in col["points"].values()
            )
            return httpx.Response(200, json={"result": {"count": n}})
        if rest.startswith("/points/scroll"):
            pts = sorted(col["points"].values(), key=lambda p: str(p["id"]))
            start = int(body.get("offset") or 0)
            page = pts[start : start + body["limit"]]
            nxt = start + len(page) if start + len(page) < len(pts) else None
            return httpx.Response(200, json={"result": {"points": page, "next_page_offset": nxt}})
        if rest.startswith("/points") and method == "PUT":
            for p in body["points"]:
                col["points"][str(p["id"])] = p
            return httpx.Response(200, json={"result": {}})
        if rest.startswith("/facet"):
            counts: dict[str, int] = {}
            for p in col["points"].values():
                v = p["payload"].get(body["key"])
                counts[v] = counts.get(v, 0) + 1
            return httpx.Response(200, json={"result": {"hits": [{"value": k, "count": c} for k, c in counts.items()]}})
        if rest == "/snapshots" and method == "POST":
            return httpx.Response(200, json={"result": {"name": "s1.snapshot"}})
        if rest == "/snapshots/s1.snapshot" and method == "GET":
            return httpx.Response(200, content=b"SNAPSHOT-BYTES")
        if rest == "/snapshots/s1.snapshot" and method == "DELETE":
            return httpx.Response(200, json={"result": True})
        raise AssertionError(f"unhandled {method} {path}")

    def rest(self) -> cwicr_unified.QdrantRest:
        return cwicr_unified.QdrantRest("http://q", http=httpx.Client(transport=httpx.MockTransport(self.handler)))


def _ddc_points(codes: list[str], country: str) -> list[dict[str, Any]]:
    return [
        {"id": i + 1, "vector": {"dense": [0.1, 0.2, 0.3]}, "payload": {"rate_code": c, "country": country}}
        for i, c in enumerate(codes)
    ]


def _restore_from(fake: FakeQdrant, points: list[dict[str, Any]]):
    def _restore(*, collection_name: str, **_: Any) -> bool:
        fake.add(collection_name, points)
        return True

    return _restore


# ── Ids and schema ───────────────────────────────────────────────────────


def test_point_id_is_deterministic_and_unique_per_region() -> None:
    assert cwicr_unified.point_id("USA_USD", "A-1") == cwicr_unified.point_id("usa_usd", "A-1")
    assert cwicr_unified.point_id("USA_USD", "A-1") != cwicr_unified.point_id("GB_LONDON", "A-1")


def test_reindex_script_shares_the_id_namespace() -> None:
    from app.scripts import reindex_cwicr_vectors as script

    assert script._ID_NAMESPACE == cwicr_unified.POINT_ID_NAMESPACE


def test_collection_body_keeps_vectors_payload_and_quantization_on_disk() -> None:
    dense, sparse = cwicr_unified.default_vector_schema()
    body = cwicr_unified.unified_collection_body(dense, sparse)
    assert body["vectors"]["dense"] == {"size": 1024, "distance": "Cosine", "on_disk": True}
    assert body["sparse_vectors"]["sparse"]["index"]["on_disk"] is True
    assert body["hnsw_config"]["on_disk"] is True
    assert body["on_disk_payload"] is True
    assert body["quantization_config"]["scalar"]["always_ram"] is False


def test_layout_setting_defaults_to_auto(monkeypatch: pytest.MonkeyPatch) -> None:
    assert cwicr_unified.collection_layout() == "auto"
    monkeypatch.setenv("CWICR_COLLECTION_LAYOUT", "bogus")
    get_settings.cache_clear()
    assert cwicr_unified.collection_layout() == "auto"
    monkeypatch.setenv("CWICR_COLLECTION_LAYOUT", "legacy")
    get_settings.cache_clear()
    assert not cwicr_unified.writes_unified()


# ── Ingest ───────────────────────────────────────────────────────────────


def test_same_language_regions_coexist_and_reinstall_replaces_one(tmp_path: Path) -> None:
    fake = FakeQdrant()
    rest = fake.rest()
    snap = tmp_path / "x.snapshot"
    snap.write_bytes(b"x")

    def install(region: str, codes: list[str], country: str) -> int:
        return cwicr_unified.install_region_snapshot(
            qdrant_url="http://q",
            region=region,
            snapshot_path=snap,
            rest=rest,
            restore=_restore_from(fake, _ddc_points(codes, country)),
        )

    assert install("USA_USD", ["A-1", "A-2"], "US") == 2
    assert install("GB_LONDON", ["A-1"], "GB") == 1
    col = fake.collections[UNIFIED]
    assert len(col["points"]) == 3
    assert set(col["indexes"]) >= {"region", "country", "language", "currency", "rate_code"}
    gb = next(p for p in col["points"].values() if p["payload"]["region"] == "GB_LONDON")
    assert (gb["payload"]["country"], gb["payload"]["language"], gb["payload"]["currency"]) == ("GB", "en", "GBP")
    assert gb["id"] == cwicr_unified.point_id("GB_LONDON", "A-1")
    assert not any(n.startswith("cwicr_tmp_") for n in fake.collections)

    assert install("USA_USD", ["A-9"], "US") == 1
    regions = sorted((p["payload"]["region"], p["payload"]["rate_code"]) for p in col["points"].values())
    assert regions == [("GB_LONDON", "A-1"), ("USA_USD", "A-9")]
    assert cwicr_unified.regions_present(rest) == {"GB_LONDON", "USA_USD"}


def test_failed_restore_still_drops_the_temp_collection(tmp_path: Path) -> None:
    fake = FakeQdrant()
    snap = tmp_path / "x.snapshot"
    snap.write_bytes(b"x")

    def _bad(*, collection_name: str, **_: Any) -> bool:
        fake.add(collection_name, [])
        return False

    with pytest.raises(RuntimeError):
        cwicr_unified.install_region_snapshot(
            qdrant_url="http://q", region="DE_BERLIN", snapshot_path=snap, rest=fake.rest(), restore=_bad
        )
    assert "cwicr_tmp_de_berlin" not in fake.collections


def test_export_snapshot_downloads_the_combined_file(tmp_path: Path) -> None:
    fake = FakeQdrant()
    fake.add(UNIFIED, [])
    dest = cwicr_unified.export_snapshot(fake.rest(), tmp_path)
    assert dest.name == cwicr_unified.COMBINED_SNAPSHOT_NAME
    assert dest.read_bytes() == b"SNAPSHOT-BYTES"
    assert cwicr_unified.is_combined_snapshot(dest)


def test_dir_loader_merges_regions_and_restores_combined_first(tmp_path: Path, monkeypatch) -> None:
    for name in (SNAP.format("USA_USD"), SNAP.format("GB_LONDON"), cwicr_unified.COMBINED_SNAPSHOT_NAME):
        (tmp_path / name).write_bytes(b"x")
    order: list[str] = []

    def _install(*, region: str, **_: Any) -> int:
        order.append(region)
        return 5

    def _restore(*, collection_name: str, snapshot_path: Path, **_: Any) -> bool:
        order.append(f"combined->{collection_name}")
        return True

    monkeypatch.setattr(cwicr_unified, "install_region_snapshot", _install)
    monkeypatch.setattr(qdrant_snapshot_loader, "restore_snapshot_file", _restore)
    summary = qdrant_snapshot_loader.load_ddc_snapshot_dir(tmp_path, qdrant_url="http://q")
    assert summary.ok, summary.errors
    assert order == [f"combined->{UNIFIED}", "GB_LONDON", "USA_USD"]


# ── Routing ──────────────────────────────────────────────────────────────


@pytest.fixture
def _unified_holds(monkeypatch: pytest.MonkeyPatch):
    """Live set: unified + legacy English; unified holds GB_LONDON only."""
    monkeypatch.setattr(qdrant_adapter, "_available_cwicr_collections", lambda: frozenset({UNIFIED, "cwicr_en_v3"}))
    held = {("region", "GB_LONDON"), ("language", "en")}
    monkeypatch.setattr(qdrant_adapter, "_payload_value_present", lambda c, k, v: (k, v) in held)


def test_auto_layout_reads_unified_only_for_held_regions(_unified_holds) -> None:
    assert qdrant_adapter.country_to_collection("GB_LONDON") == UNIFIED
    assert qdrant_adapter.scope_filters_for("GB_LONDON") == {"region": "GB_LONDON"}
    assert qdrant_adapter.scope_filters_for("GB_LONDON", all_regions=True) == {}
    assert qdrant_adapter.country_to_collection("USA_USD") == "cwicr_en_v3"


def test_unified_is_never_the_language_fallback(_unified_holds) -> None:
    assert qdrant_adapter.country_to_collection("DE_BERLIN") == "cwicr_en_v3"


def test_bare_code_scopes_by_language_in_unified(_unified_holds) -> None:
    assert qdrant_adapter.scope_filters_for("GB") == {"language": "en"}


def test_legacy_layout_ignores_unified(_unified_holds, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CWICR_COLLECTION_LAYOUT", "legacy")
    get_settings.cache_clear()
    assert qdrant_adapter.country_to_collection("GB_LONDON") == "cwicr_en_v3"


def test_unified_layout_without_probe_still_routes_to_unified(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CWICR_COLLECTION_LAYOUT", "unified")
    monkeypatch.setattr(qdrant_adapter, "_available_cwicr_collections", lambda: frozenset())
    get_settings.cache_clear()
    assert qdrant_adapter.country_to_collection("MX_MEXICO") == UNIFIED
    assert qdrant_adapter.scope_filters_for("MX_MEXICO") == {"region": "MX_MEXICO"}


def test_country_pin_survives_unified_routing(_unified_holds) -> None:
    assert qdrant_adapter._language_fallback_active("GB_LONDON") is False


def test_dedup_keeps_same_code_from_two_regions() -> None:
    hits = [
        QdrantHit(rate_code="A-1", country="US", score=0.9, payload={"region": "USA_USD"}),
        QdrantHit(rate_code="A-1", country="GB", score=0.8, payload={"region": "GB_LONDON"}),
        QdrantHit(rate_code="A-1", country="GB", score=0.7, payload={"region": "GB_LONDON"}),
    ]
    assert [h.score for h in qdrant_adapter._dedup_hits(hits)] == [0.9, 0.8]


# ── Reindex CLI ──────────────────────────────────────────────────────────


def test_reindex_unified_writes_bge_points_and_exports(tmp_path: Path) -> None:
    pd = pytest.importorskip("pandas")
    pytest.importorskip("pyarrow")
    from app.scripts import reindex_cwicr_vectors as script

    parquet = tmp_path / "GB_LONDON_workitems_costs_resources_DDC_CWICR.parquet"
    pd.DataFrame(
        {
            "rate_code": ["A-1", "A-1", "A-2"],
            "rate_final_name": ["Concrete wall", "Concrete wall", "Brick wall"],
            "rate_unit": ["m3", "m3", "m2"],
        }
    ).to_parquet(parquet)
    fake = FakeQdrant()

    def _encode(texts: list[str]) -> dict[str, Any]:
        return {"dense": [[0.1, 0.2, 0.3]] * len(texts), "sparse": [{"indices": [1], "values": [0.5]}] * len(texts)}

    args = script._build_parser().parse_args(
        ["--unified", "--parquet", str(parquet), "--region", "GB_LONDON", "--export-snapshot", str(tmp_path)]
    )
    assert script._unified_main(args, rest=fake.rest(), encode=_encode) == 0
    points = list(fake.collections[UNIFIED]["points"].values())
    assert sorted(p["payload"]["rate_code"] for p in points) == ["A-1", "A-2"]
    p = points[0]
    assert p["id"] == cwicr_unified.point_id("GB_LONDON", p["payload"]["rate_code"])
    assert set(p["vector"]) == {"dense", "sparse"}
    assert p["payload"]["currency"] == "GBP"
    assert (tmp_path / cwicr_unified.COMBINED_SNAPSHOT_NAME).read_bytes() == b"SNAPSHOT-BYTES"


def test_legacy_3072_snapshot_is_refused_by_the_unified_collection(tmp_path: Path) -> None:
    fake = FakeQdrant()
    rest = fake.rest()
    cwicr_unified.ensure_unified_collection(rest)
    snap = tmp_path / "x.snapshot"
    snap.write_bytes(b"x")

    def _restore(*, collection_name: str, **_: Any) -> bool:
        fake.collections[collection_name] = {
            "config": {"params": {"vectors": {"size": 3072, "distance": "Cosine"}}},
            "points": {},
            "indexes": [],
        }
        return True

    with pytest.raises(cwicr_unified.SchemaMismatchError):
        cwicr_unified.install_region_snapshot(
            qdrant_url="http://q", region="DE_BERLIN", snapshot_path=snap, rest=rest, restore=_restore
        )
    assert "cwicr_tmp_de_berlin" not in fake.collections


# ── HTTP endpoints ───────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_install_and_list_endpoints_use_the_unified_collection(monkeypatch, tmp_path: Path) -> None:
    from fastapi import FastAPI

    from app.modules.costs import router

    fake = FakeQdrant()
    restored: list[str] = []

    def _restore_from_url(*, collection_name: str, snapshot_url: str, **_: Any) -> bool:
        restored.append(snapshot_url)
        country = "GB" if "GB_LONDON" in snapshot_url else "US"
        fake.add(collection_name, _ddc_points(["A-1", "A-2"], country))
        return True

    rest = fake.rest()
    monkeypatch.setattr(cwicr_unified, "QdrantRest", lambda *a, **k: rest)
    monkeypatch.setattr(qdrant_snapshot_loader, "restore_snapshot_from_url", _restore_from_url)
    monkeypatch.setattr(qdrant_snapshot_loader, "server_collections", lambda **k: list(fake.collections))
    monkeypatch.setattr(router, "_v3_qdrant_url", lambda: "http://q")
    monkeypatch.setattr(router, "_v3_snapshot_cache_path", lambda region: tmp_path / region)
    monkeypatch.setattr(router, "_demo_mode_enabled", lambda: False)

    app = FastAPI()
    app.get("/catalogues")(router.list_v3_catalogues)
    app.post("/catalogues/{region}/install")(router.install_v3_catalogue)
    from app.dependencies import get_current_user_id

    app.dependency_overrides[get_current_user_id] = lambda: "u1"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
        for region in ("USA_USD", "GB_LONDON"):
            resp = await client.post(f"/catalogues/{region}/install")
            assert resp.status_code == 200, resp.text
            assert resp.json()["collection"] == UNIFIED
            assert resp.json()["points"] == 2
        listing = (await client.get("/catalogues")).json()

    assert len(restored) == 2
    assert len(fake.collections[UNIFIED]["points"]) == 4
    by_region = {c["region"]: c for c in listing["catalogues"]}
    for region in ("USA_USD", "GB_LONDON"):
        assert by_region[region]["install_status"] == "loaded"
        assert by_region[region]["collection"] == UNIFIED
    assert by_region["DE_BERLIN"]["install_status"] != "loaded"


def test_reindex_batch_is_resumable_and_logs_one_line_per_region(tmp_path: Path) -> None:
    pd = pytest.importorskip("pandas")
    pytest.importorskip("pyarrow")
    from app.scripts import reindex_cwicr_vectors as script

    for region, codes in (("USA_USD", ["A-1", "A-2"]), ("GB_LONDON", ["A-1"])):
        pd.DataFrame({"rate_code": codes, "rate_final_name": [f"item {c}" for c in codes]}).to_parquet(
            tmp_path / f"{region}_workitems_costs_resources_DDC_CWICR.parquet"
        )
    fake = FakeQdrant()
    rest = fake.rest()
    calls: list[int] = []

    def _encode(texts: list[str]) -> dict[str, Any]:
        calls.append(len(texts))
        return {"dense": [[0.1, 0.2, 0.3]] * len(texts), "sparse": [{"indices": [1], "values": [0.5]}] * len(texts)}

    ledger = tmp_path / "ledger.jsonl"
    argv = ["--unified", "--source-dir", str(tmp_path), "--ledger", str(ledger)]
    assert script._unified_main(script._build_parser().parse_args(argv), rest=rest, encode=_encode) == 0
    lines = [json.loads(x) for x in ledger.read_text(encoding="utf-8").splitlines()]
    assert sorted((r["region"], r["status"], r["points"]) for r in lines) == [
        ("GB_LONDON", "done", 1),
        ("USA_USD", "done", 2),
    ]
    assert len(fake.collections[UNIFIED]["points"]) == 3

    calls.clear()
    assert script._unified_main(script._build_parser().parse_args(argv), rest=rest, encode=_encode) == 0
    assert calls == []
    assert len(ledger.read_text(encoding="utf-8").splitlines()) == 2
