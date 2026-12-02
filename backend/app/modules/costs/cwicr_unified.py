# DDC-CWICR-OE: DataDrivenConstruction / OpenConstructionERP
"""One Qdrant collection for every CWICR cost-rate region.

The v3 layout keys collections by language (``cwicr_en_v3``), so restoring a
second same-language snapshot (``GB_LONDON`` after ``USA_USD``) replaced the
first. The unified layout keeps every region in one collection
(``cwicr_all_v4`` by default) and tells them apart by payload:
``region``, ``country``, ``language`` and ``currency``, each with a keyword
index. Point ids are ``uuid5(region:rate_code)`` so regions never overwrite
each other.

Layout selection (``settings.cwicr_collection_layout``):

* ``auto`` (default) - read a region from the unified collection when it
  holds that region, otherwise from the legacy language collection; new
  installs write into the unified collection.
* ``unified`` - read and write only the unified collection.
* ``legacy`` - the per-language v3 behaviour, untouched.

A per-region DDC snapshot cannot be restored into a shared collection
directly (snapshot recovery replaces the whole collection), so it is
restored into a temporary collection and its points are copied over with a
region stamp. Everything here talks to a Qdrant server over REST with
``httpx``; ``qdrant-client`` is not needed for ingest.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from app.config import get_settings

logger = logging.getLogger(__name__)

LAYOUTS = ("auto", "unified", "legacy")
DEFAULT_UNIFIED_COLLECTION = "cwicr_all_v4"
# Same namespace the parquet reindex script has always used, so a point built
# from a parquet and one copied from a snapshot share an id.
POINT_ID_NAMESPACE = uuid.uuid5(uuid.NAMESPACE_URL, "openconstructionerp/cwicr/work-item")
SCOPE_KEYS: tuple[str, ...] = ("region", "country", "language", "currency")
INDEXED_KEYWORDS: tuple[str, ...] = (*SCOPE_KEYS, "rate_code")
COMBINED_SNAPSHOT_PREFIX = "CWICR_ALL_"
COMBINED_SNAPSHOT_NAME = f"{COMBINED_SNAPSHOT_PREFIX}workitems_costs_resources_EMBEDDINGS_BGEM3_V4_DDC_CWICR.snapshot"
_TMP_PREFIX = "cwicr_tmp_"
_COPY_BATCH = 256


# ── Settings ─────────────────────────────────────────────────────────────


def collection_layout(settings: Any = None) -> str:
    """Return the configured layout, ``auto`` for anything unrecognised."""
    s = settings if settings is not None else get_settings()
    value = str(getattr(s, "cwicr_collection_layout", "auto") or "auto").strip().lower()
    return value if value in LAYOUTS else "auto"


def unified_collection_name(settings: Any = None) -> str:
    """Return the name of the unified collection."""
    s = settings if settings is not None else get_settings()
    name = str(getattr(s, "cwicr_unified_collection", "") or "").strip()
    return name or DEFAULT_UNIFIED_COLLECTION


def is_unified_collection(name: str | None) -> bool:
    """True when ``name`` is the unified collection."""
    return bool(name) and name == unified_collection_name()


def writes_unified(settings: Any = None) -> bool:
    """True when snapshot installs should land in the unified collection."""
    return collection_layout(settings) != "legacy"


def is_combined_snapshot(filename: str | Path) -> bool:
    """True for a snapshot of the whole unified collection."""
    return Path(str(filename)).name.upper().startswith(COMBINED_SNAPSHOT_PREFIX)


# ── Point identity and region payload ────────────────────────────────────


def point_id(region: str, rate_code: str) -> str:
    """Deterministic point id, unique across regions."""
    return str(uuid.uuid5(POINT_ID_NAMESPACE, f"{region.strip().upper()}:{rate_code}"))


def region_payload(region: str, existing: dict[str, Any] | None = None) -> dict[str, str]:
    """Return the ``region/country/language/currency`` stamp for ``region``.

    The catalogue registry wins; for a region it does not list, values
    already in the snapshot payload are kept and the language falls back to
    the routing table.
    """
    from app.core.match_service.region_language import language_for
    from app.modules.costs.cwicr_v3_catalogue import get_catalogue

    existing = existing or {}
    key = region.strip().upper()
    cat = get_catalogue(key)
    if cat is not None:
        return {"region": key, "country": cat.country_iso, "language": cat.language, "currency": cat.currency}
    return {
        "region": key,
        "country": str(existing.get("country") or key.split("_", 1)[0]),
        "language": str(existing.get("language") or language_for(key)),
        "currency": str(existing.get("currency") or ""),
    }


# ── Collection schema ────────────────────────────────────────────────────


def unified_collection_body(
    dense: dict[str, dict[str, Any]],
    sparse_names: list[str],
) -> dict[str, Any]:
    """Create-collection body sized for a 3 GB server.

    Full vectors, HNSW graph and payload stay on disk; int8 scalar
    quantization is kept on disk too, because ~1 KB per point across all
    regions would not fit in RAM next to the app and PostgreSQL.
    """
    vectors = {
        name: {"size": int(spec["size"]), "distance": spec.get("distance", "Cosine"), "on_disk": True}
        for name, spec in dense.items()
    }
    return {
        "vectors": vectors,
        "sparse_vectors": {name: {"index": {"on_disk": True}} for name in sparse_names},
        "hnsw_config": {"on_disk": True},
        "on_disk_payload": True,
        "quantization_config": {"scalar": {"type": "int8", "quantile": 0.99, "always_ram": False}},
    }


def default_vector_schema(dim: int = 1024) -> tuple[dict[str, dict[str, Any]], list[str]]:
    """The BGE-M3 schema the match path reads: ``dense`` + ``sparse``."""
    return {"dense": {"size": dim, "distance": "Cosine"}}, ["sparse"]


# ── REST client ──────────────────────────────────────────────────────────


class QdrantRest:
    """Minimal Qdrant REST client over ``httpx`` for ingest work."""

    def __init__(self, url: str, *, api_key: str | None = None, http: Any = None, timeout_s: float = 600.0) -> None:
        import httpx

        self._base = url.rstrip("/")
        headers = {"api-key": api_key} if api_key else {}
        self._http = http or httpx.Client(headers=headers, timeout=httpx.Timeout(timeout_s, connect=10.0))

    def request(self, method: str, path: str, *, json: Any = None, ok_404: bool = False) -> Any:
        resp = self._http.request(method, self._base + path, json=json)
        if ok_404 and resp.status_code == 404:
            return None
        if not resp.is_success:
            raise RuntimeError(f"Qdrant {method} {path} -> HTTP {resp.status_code}: {resp.text[:300]}")
        body = resp.json() if resp.content else {}
        return body.get("result") if isinstance(body, dict) else body

    def collection_info(self, name: str) -> dict[str, Any] | None:
        return self.request("GET", f"/collections/{name}", ok_404=True)

    def delete_collection(self, name: str) -> None:
        self.request("DELETE", f"/collections/{name}", ok_404=True)

    def count(self, name: str, flt: dict[str, Any] | None = None) -> int:
        body: dict[str, Any] = {"exact": True}
        if flt:
            body["filter"] = flt
        result = self.request("POST", f"/collections/{name}/points/count", json=body, ok_404=True)
        return int((result or {}).get("count") or 0)

    def scroll(self, name: str, *, batch: int = _COPY_BATCH) -> Iterator[list[dict[str, Any]]]:
        offset: Any = None
        while True:
            body: dict[str, Any] = {"limit": batch, "with_payload": True, "with_vector": True}
            if offset is not None:
                body["offset"] = offset
            result = self.request("POST", f"/collections/{name}/points/scroll", json=body) or {}
            points = result.get("points") or []
            if points:
                yield points
            offset = result.get("next_page_offset")
            if offset is None or not points:
                return

    def upsert(self, name: str, points: list[dict[str, Any]]) -> None:
        self.request("PUT", f"/collections/{name}/points?wait=true", json={"points": points})


def region_filter(region: str) -> dict[str, Any]:
    """REST filter selecting one region."""
    return {"must": [{"key": "region", "match": {"value": region.strip().upper()}}]}


def _schema_from_info(info: dict[str, Any]) -> tuple[dict[str, dict[str, Any]], list[str]]:
    params = ((info or {}).get("config") or {}).get("params") or {}
    vectors = params.get("vectors") or {}
    if "size" in vectors:  # single unnamed vector
        dense = {"": {"size": vectors["size"], "distance": vectors.get("distance", "Cosine")}}
    else:
        dense = {k: {"size": v["size"], "distance": v.get("distance", "Cosine")} for k, v in vectors.items()}
    return dense, sorted((params.get("sparse_vectors") or {}).keys())


class SchemaMismatchError(RuntimeError):
    """The source vectors do not fit the unified collection (e.g. a 3072-dim legacy snapshot)."""


def _check_schema(
    rest: QdrantRest, target: str, schema: tuple[dict[str, dict[str, Any]], list[str]], source: str
) -> None:
    have = _schema_from_info(rest.collection_info(target) or {})
    want_dense = {k: int(v["size"]) for k, v in schema[0].items()}
    have_dense = {k: int(v["size"]) for k, v in have[0].items()}
    if want_dense != have_dense or set(schema[1]) - set(have[1]):
        raise SchemaMismatchError(
            f"{source} vectors {want_dense}/{schema[1]} do not match {target} {have_dense}/{have[1]}"
        )


def ensure_unified_collection(
    rest: QdrantRest,
    *,
    name: str | None = None,
    schema: tuple[dict[str, dict[str, Any]], list[str]] | None = None,
) -> bool:
    """Create the unified collection and its keyword indexes if missing.

    Returns ``True`` when it was created by this call.
    """
    name = name or unified_collection_name()
    if rest.collection_info(name) is not None:
        return False
    dense, sparse = schema or default_vector_schema()
    rest.request("PUT", f"/collections/{name}", json=unified_collection_body(dense, sparse))
    for key in INDEXED_KEYWORDS:
        rest.request("PUT", f"/collections/{name}/index?wait=true", json={"field_name": key, "field_schema": "keyword"})
    logger.info("cwicr_unified: created %s", name)
    return True


def copy_region_points(rest: QdrantRest, *, source: str, region: str, target: str | None = None) -> int:
    """Replace ``region`` in the unified collection with the points of ``source``.

    Deletes the region first, so a re-install never leaves stale rates, and
    leaves every other region untouched.
    """
    target = target or unified_collection_name()
    info = rest.collection_info(source)
    if info is None:
        raise RuntimeError(f"source collection {source!r} not found")
    schema = _schema_from_info(info)
    ensure_unified_collection(rest, name=target, schema=schema)
    _check_schema(rest, target, schema, source)
    rest.request("POST", f"/collections/{target}/points/delete?wait=true", json={"filter": region_filter(region)})

    copied = 0
    for batch in rest.scroll(source):
        out: list[dict[str, Any]] = []
        for p in batch:
            payload = dict(p.get("payload") or {})
            payload.update(region_payload(region, payload))
            code = str(payload.get("rate_code") or p.get("id"))
            payload.setdefault("rate_code", code)
            out.append({"id": point_id(region, code), "vector": p.get("vector"), "payload": payload})
        rest.upsert(target, out)
        copied += len(out)
    logger.info("cwicr_unified: copied %d points of %s from %s into %s", copied, region, source, target)
    return copied


def install_region_snapshot(
    *,
    qdrant_url: str,
    region: str,
    snapshot_path: Path | None = None,
    snapshot_url: str | None = None,
    api_key: str | None = None,
    rest: QdrantRest | None = None,
    restore: Callable[..., bool] | None = None,
    timeout_s: int = 1800,
) -> int:
    """Install one per-region DDC snapshot into the unified collection.

    Restores into a temporary collection, copies its points with a region
    stamp, and always drops the temporary collection. Returns the number of
    points copied.
    """
    from app.modules.costs import qdrant_snapshot_loader as loader

    if (snapshot_path is None) == (snapshot_url is None):
        raise ValueError("pass exactly one of snapshot_path or snapshot_url")
    rest = rest or QdrantRest(qdrant_url, api_key=api_key)
    tmp = f"{_TMP_PREFIX}{region.strip().lower()}"
    try:
        if snapshot_url is not None:
            fn = restore or loader.restore_snapshot_from_url
            ok = fn(
                qdrant_url=qdrant_url,
                collection_name=tmp,
                snapshot_url=snapshot_url,
                api_key=api_key,
                timeout_s=timeout_s,
            )
        else:
            fn = restore or loader.restore_snapshot_file
            ok = fn(
                qdrant_url=qdrant_url,
                collection_name=tmp,
                snapshot_path=snapshot_path,
                api_key=api_key,
                timeout_s=timeout_s,
            )
        if not ok:
            raise RuntimeError(f"snapshot restore into {tmp} failed (see ERROR log)")
        return copy_region_points(rest, source=tmp, region=region)
    finally:
        try:
            rest.delete_collection(tmp)
        except Exception as exc:  # noqa: BLE001 - cleanup must not mask the real error
            logger.warning("cwicr_unified: could not drop %s: %s", tmp, exc)
        _forget(unified_collection_name())


def regions_present(rest: QdrantRest, name: str | None = None) -> set[str]:
    """Regions the unified collection holds, via the facet API; empty on failure."""
    name = name or unified_collection_name()
    try:
        result = rest.request("POST", f"/collections/{name}/facet", json={"key": "region", "limit": 1000}, ok_404=True)
    except Exception as exc:  # noqa: BLE001 - older servers have no facet endpoint
        logger.debug("cwicr_unified: facet failed on %s: %s", name, exc)
        return set()
    return {str(h.get("value")) for h in (result or {}).get("hits") or [] if h.get("count")}


def export_snapshot(rest: QdrantRest, dest: Path, *, name: str | None = None) -> Path:
    """Create a snapshot of the unified collection on the server and download it."""
    name = name or unified_collection_name()
    created = rest.request("POST", f"/collections/{name}/snapshots?wait=true") or {}
    snap = created.get("name")
    if not snap:
        raise RuntimeError(f"Qdrant did not return a snapshot name for {name}")
    dest = Path(dest)
    if dest.is_dir():
        dest = dest / COMBINED_SNAPSHOT_NAME
    with rest._http.stream("GET", f"{rest._base}/collections/{name}/snapshots/{snap}") as resp:
        if not resp.is_success:
            raise RuntimeError(f"snapshot download failed: HTTP {resp.status_code}")
        with dest.open("wb") as fh:
            for chunk in resp.iter_bytes():
                fh.write(chunk)
    rest.request("DELETE", f"/collections/{name}/snapshots/{snap}", ok_404=True)
    return dest


def _forget(name: str) -> None:
    try:
        from app.modules.costs.qdrant_adapter import forget_collection

        forget_collection(name)
    except Exception:  # noqa: BLE001 - cache hygiene only
        pass


__all__ = [
    "COMBINED_SNAPSHOT_NAME",
    "DEFAULT_UNIFIED_COLLECTION",
    "LAYOUTS",
    "POINT_ID_NAMESPACE",
    "QdrantRest",
    "SchemaMismatchError",
    "collection_layout",
    "copy_region_points",
    "ensure_unified_collection",
    "export_snapshot",
    "install_region_snapshot",
    "is_combined_snapshot",
    "is_unified_collection",
    "point_id",
    "region_filter",
    "region_payload",
    "regions_present",
    "unified_collection_body",
    "unified_collection_name",
    "writes_unified",
]
